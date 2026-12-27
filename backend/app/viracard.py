"""Local ViraCard-style card-to-card matching for ViraNet.

Supports:
- Amount allocation with unique_direction ("subtract" default, never raises price; or "add")
- Deposit storage (viracard_deposits) so one transfer never settles two invoices
- Strict 10x rial matching (expected_rial or toman * 10)
- ViraPay 2.5.3+ HMAC-SHA256 webhook & read-only inquiry verification
"""
import hashlib, hmac, json, re, secrets, time
from typing import Any

from . import db

# ---------------------------------------------------------------------------
# Amount allocation (unique toman/rial offset so two open orders never share amount)
# Default direction is "subtract" so customer never pays more than base price.
# ---------------------------------------------------------------------------

def allocate_amount(
    base_rial: int,
    used_rials: list[int],
    unique: bool,
    min_offset: int = 1,
    max_offset: int = 99,
    unit: str = "toman",
    direction: str = "subtract",
) -> dict:
    norm_dir = "add" if str(direction or "").strip().lower() == "add" else "subtract"
    if base_rial <= 0:
        return {"ok": False, "expected": 0, "offset": 0, "unique_amount": False, "unique_direction": norm_dir}
    if not unique:
        return {"ok": True, "expected": int(base_rial), "offset": 0, "unique_amount": False, "unique_direction": norm_dir}

    scale = 1 if unit == "rial" else 10
    lo = max(1, int(min_offset)) * scale
    hi = max(lo, int(max_offset)) * scale
    used = {int(r) for r in used_rials}

    def _candidate(off: int) -> int:
        return (int(base_rial) - off) if norm_dir == "subtract" else (int(base_rial) + off)

    for _ in range(40):
        step = secrets.randbelow(((hi - lo) // scale) + 1)
        off = lo + step * scale
        expected = _candidate(off)
        if expected > 0 and expected not in used:
            return {
                "ok": True,
                "expected": expected,
                "offset": -off if norm_dir == "subtract" else off,
                "unique_amount": True,
                "unique_direction": norm_dir,
            }

    for off in range(lo, hi + 1, scale):
        expected = _candidate(off)
        if expected > 0 and expected not in used:
            return {
                "ok": True,
                "expected": expected,
                "offset": -off if norm_dir == "subtract" else off,
                "unique_amount": True,
                "unique_direction": norm_dir,
            }
    return {"ok": False, "expected": 0, "offset": 0, "unique_amount": True, "unique_direction": norm_dir}


# ---------------------------------------------------------------------------
# Smart card selection: prefer card with fewest open orders of the same amount
# ---------------------------------------------------------------------------

def select_card(amount_toman: int, cards: list[dict] | None = None) -> dict | None:
    """Return the best card for a new order of this amount (least occupied)."""
    if cards is None:
        cards = [c for c in list_cards() if c.get("enabled")]
    if not cards:
        return None
    open_orders = db.q(
        "SELECT card_last4, COUNT(*) as cnt FROM orders WHERE status IN ('pending','review') AND amount=? GROUP BY card_last4",
        (int(amount_toman),),
    )
    counts = {str(o.get("card_last4") or ""): int(o.get("cnt") or 0) for o in open_orders}
    best = None
    best_count = 10**9
    for c in cards:
        last4 = _last4(c.get("number"))
        cnt = counts.get(last4, 0)
        if cnt < best_count:
            best = c
            best_count = cnt
    return best


def card_by_last4(last4: str) -> dict | None:
    want = _last4(last4)
    cards = [c for c in list_cards() if c.get("enabled")]
    if want:
        matches = [c for c in cards if _last4(c.get("number")) == want]
        return matches[0] if len(matches) == 1 else None
    if cards:
        return cards[0]
    num = _digits(db.get("card_number") or "")
    if num:
        return {
            "number": num,
            "holder": str(db.get("card_holder") or ""),
            "bank": str(db.get("card_bank") or ""),
        }
    return None


# Optional merchant transfer identifiers. Keep digit strings, including
# leading zeroes; do not use these fields for reconciliation or matching.
_TRANSFER_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def normalize_account(value: str, *, allow_legacy_suffix: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError("شماره حساب باید متن باشد.")
    clean = re.sub(r"[\s-]+", "", value.translate(_TRANSFER_DIGITS))
    minimum = 1 if allow_legacy_suffix else 5
    if clean and not re.fullmatch(r"[0-9]{%d,40}" % minimum, clean):
        raise ValueError("شماره حساب کامل را وارد کنید (۵ تا ۴۰ رقم).")
    return clean


def normalize_iban(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("شماره شبا باید متن باشد.")
    clean = re.sub(r"[\s-]+", "", value.translate(_TRANSFER_DIGITS)).upper()
    if clean:
        if re.fullmatch(r"[0-9]{24}", clean):
            clean = "IR" + clean
        if not re.fullmatch(r"IR[0-9]{24}", clean):
            raise ValueError("شماره شبا باید با IR شروع شود و ۲۴ رقم داشته باشد.")
        if not (2 <= int(clean[2:4]) <= 98) or int(clean[4:] + "1827" + clean[2:4]) % 97 != 1:
            raise ValueError("شماره شبا معتبر نیست (رقم کنترل اشتباه است).")
    return clean


def payment_details(card: dict) -> dict:
    """Canonical optional invoice fields; invalid legacy values stay hidden."""
    out = {}
    for key, field, normalize in (("account_number", "account", normalize_account),
                                  ("iban", "iban", normalize_iban)):
        try:
            out[key] = normalize(card.get(field) or "")
        except ValueError:
            out[key] = ""
    return out


# ---------------------------------------------------------------------------
# Deposit matching
# Strict rial matching: expected_rial (if set) or toman * 10. Never toman == rial.
# ---------------------------------------------------------------------------

def _digits(s: Any) -> str:
    return "".join(c for c in str(s or "") if c.isdigit())


def _last4(s: Any) -> str:
    d = _digits(s)
    return d[-4:] if len(d) >= 4 else ""


def _clean_id(s: Any) -> str:
    return str(s or "").strip()[:80]


def order_expected_rial(order: dict) -> int:
    exp = int(order.get("expected_rial") or 0)
    if exp > 0:
        return exp
    toman = int(order.get("amount") or 0)
    return toman * 10 if toman > 0 else 0


def format_payable(order: dict) -> str:
    """Show the exact invoice in rial and toman, without rounding fractional toman."""
    rial = order_expected_rial(order)
    whole, tenth = divmod(rial, 10)
    toman = f"{whole:,}" + (f".{tenth}" if tenth else "")
    return f"{rial:,} ریال ({toman} تومان)"


def match_deposit(deposit: dict, orders: list[dict], now: float | None = None, skew: int = 180) -> dict:
    """Return {status: matched|ambiguous|none, order, orders, reason}.

    Strictly matches rial against order expected_rial (or amount * 10).
    A rial amount equal to the toman price (1/10th) NEVER matches.
    """
    now = now or time.time()
    rial = int(deposit.get("rial") or 0)
    if rial <= 0:
        return {"status": "none", "order": None, "orders": [], "reason": ""}
    when = int(deposit.get("occurred_at") or deposit.get("received_at") or now)
    dest = _last4(deposit.get("sms_card_last4") or deposit.get("card_last4"))
    track = str(deposit.get("tracking") or "").strip()

    found = []
    for o in orders:
        if o.get("status") not in ("pending", "review"):
            continue
        expected = order_expected_rial(o)
        if expected <= 0 or rial != expected:
            continue
        created = float(o.get("created") or 0)
        if when < created - skew:
            continue
        expires = float(o.get("expires") or (created + 1800))
        if when > expires:
            continue
        o_track = str(o.get("tracking") or "").strip()
        found.append((o, bool(track and o_track and track == o_track)))

    if dest:
        # A reliable destination-card suffix must agree with the invoice. The
        # payer's card and destination-account suffix are different identifiers.
        found = [pair for pair in found if _last4(pair[0].get("card_last4")) == dest]

    orders_only = [o for o, _hit in found]
    if len(found) == 1:
        return {"status": "matched", "order": orders_only[0], "orders": orders_only, "reason": ""}
    if len(found) > 1:
        hits = [o for o, hit in found if hit]
        if len(hits) == 1:
            return {"status": "matched", "order": hits[0], "orders": hits, "reason": ""}
        return {
            "status": "ambiguous",
            "order": None,
            "orders": orders_only,
            "reason": "چند سفارش با همین مبلغ باز است.",
        }
    return {"status": "none", "order": None, "orders": [], "reason": ""}


# ---------------------------------------------------------------------------
# Webhook signature (HMAC-SHA256 of "timestamp.id.raw_body")
# ---------------------------------------------------------------------------

def verify_webhook(
    token: str,
    auth: str,
    timestamp: str,
    event_id: str,
    signature: str,
    raw_body: str,
    now: float | None = None,
    max_skew: int = 300,
) -> dict:
    now = now or time.time()
    if not token or len(token) < 16:
        return {"ok": False, "error": "no_token"}
    if not auth.startswith("Bearer ") or not hmac.compare_digest(auth[7:].strip(), token):
        return {"ok": False, "error": "auth"}
    try:
        ts = int(timestamp)
    except (TypeError, ValueError):
        return {"ok": False, "error": "timestamp"}
    if abs(now - ts) > max_skew:
        return {"ok": False, "error": "skew"}
    if not event_id or not signature.startswith("sha256="):
        return {"ok": False, "error": "header"}
    expected = "sha256=" + hmac.new(
        token.encode(), f"{timestamp}.{event_id}.{raw_body}".encode(), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(signature, expected):
        return {"ok": False, "error": "signature"}
    return {"ok": True}


_VP1 = re.compile(
    r"VP1 ([A-Z0-9]{2,8}) ([1-9][0-9]{3,12}) ([1-9][0-9]{9}) ([A-Z0-9]{2,6}) ([0-9]{4}|-) ([A-Z2-7]{4}) ([A-Z2-7]{8,12})"
)


def parse_vp1(text: str) -> dict | None:
    cleaned = str(text or "").translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
    cleaned = re.sub(r"[​-‏‪-‮⁦-⁩﻿]", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip().upper()
    found = _VP1.search(cleaned)
    if not found:
        return None
    return {
        "store": found[1], "rial": int(found[2]), "ts": int(found[3]), "bank": found[4],
        "last4": "" if found[5] == "-" else found[5], "nonce": found[6], "mac": found[7],
    }


def vp1_valid(parsed: dict, secret: str, store: str, mac_len: int = 8) -> bool:
    import base64
    if not parsed or not secret or parsed.get("store") != store:
        return False
    if int(mac_len) not in (8, 10) or len(parsed.get("mac") or "") != int(mac_len):
        return False
    material = hmac.new(secret.encode("ascii"), b"viracard-sms-v1", hashlib.sha256).digest()
    canonical = "VP1|%s|%d|%d|%s|%s|%s" % (
        parsed["store"], parsed["rial"], parsed["ts"], parsed["bank"], parsed["last4"], parsed["nonce"]
    )
    raw = hmac.new(material, canonical.encode("ascii"), hashlib.sha256).digest()
    expect = base64.b32encode(raw).decode("ascii").rstrip("=")[: int(mac_len)]
    return hmac.compare_digest(expect, parsed["mac"])


# ---------------------------------------------------------------------------
# Local cards & deposits storage helpers
# ---------------------------------------------------------------------------

def ensure_tables():
    db.q("""CREATE TABLE IF NOT EXISTS viracard_cards(
        id INTEGER PRIMARY KEY,
        number TEXT UNIQUE,
        holder TEXT,
        bank TEXT,
        account TEXT,
        iban TEXT DEFAULT '',
        sms_sender TEXT,
        sms_sample TEXT,
        enabled INTEGER DEFAULT 1,
        created REAL
    )""")
    # Old databases already have account; only add the optional IBAN column.
    if "iban" not in {r["name"] for r in db.q("PRAGMA table_info(viracard_cards)")}:
        c = db.conn()
        try:
            with c:
                c.execute("BEGIN IMMEDIATE")
                if "iban" not in {r["name"] for r in c.execute("PRAGMA table_info(viracard_cards)")}:
                    c.execute("ALTER TABLE viracard_cards ADD COLUMN iban TEXT DEFAULT ''")
        finally:
            c.close()
    db.q("""CREATE TABLE IF NOT EXISTS viracard_events(
        id INTEGER PRIMARY KEY,
        event_id TEXT UNIQUE,
        kind TEXT,
        payload TEXT,
        created REAL
    )""")
    db.q("""CREATE TABLE IF NOT EXISTS viracard_deposits(
        id INTEGER PRIMARY KEY,
        sms_id TEXT,
        event_id TEXT,
        rial INTEGER,
        occurred_at INTEGER,
        received_at REAL,
        tracking TEXT,
        card_last4 TEXT,
        sms_card_last4 TEXT,
        sms_account_last4 TEXT,
        payer_last4 TEXT,
        consumed INTEGER DEFAULT 0,
        order_id INTEGER,
        result TEXT DEFAULT '',
        created REAL
    )""")


def find_deposit(sms_id: str = "", event_id: str = "", rial: int = 0, occurred_at: int = 0) -> dict | None:
    ensure_tables()
    sms = _clean_id(sms_id)
    eid = _clean_id(event_id)
    if sms:
        row = db.q("SELECT * FROM viracard_deposits WHERE sms_id=? ORDER BY id ASC LIMIT 1", (sms,), one=True)
        if row:
            return row
    if eid:
        row = db.q("SELECT * FROM viracard_deposits WHERE event_id=? ORDER BY id ASC LIMIT 1", (eid,), one=True)
        if row:
            return row
    return None


def remember_deposit(deposit: dict, event_id: str = "") -> dict:
    """Deduplicate stable IDs; quarantine ambiguous same-second transfers.

    HTTP and VP1 can report the same transfer with different identifiers.
    Amount/time alone cannot prove identity, and two genuine deposits can share
    the same amount and timestamp. Preserve the second report for review rather
    than auto-credit it twice or silently discard the evidence.
    """
    ensure_tables()
    sms = _clean_id(deposit.get("sms_id"))
    eid = _clean_id(event_id)
    rial = int(deposit.get("rial") or 0)
    occurred = int(deposit.get("occurred_at") or 0)
    tracking = str(deposit.get("tracking") or "")[:64]
    card = _last4(deposit.get("sms_card_last4") or deposit.get("card_last4"))
    now = float(deposit.get("received_at") or time.time())
    c = db.conn()
    try:
        with c:
            c.execute("BEGIN IMMEDIATE")
            existing = c.execute("SELECT * FROM viracard_deposits WHERE (?<>'' AND sms_id=?) OR (?<>'' AND event_id=?) ORDER BY id LIMIT 1", (sms,sms,eid,eid)).fetchone()
            if existing:
                return dict(existing)
            collision = False
            if rial > 0 and occurred > 0:
                for row in c.execute("SELECT * FROM viracard_deposits WHERE rial=? AND occurred_at=?", (rial,occurred)):
                    old_tracking = str(row["tracking"] or "")
                    old_card = _last4(row["sms_card_last4"] or row["card_last4"])
                    if card and old_card and card != old_card:
                        continue
                    if tracking and old_tracking:
                        if tracking == old_tracking:
                            return dict(row)
                        continue
                    collision = True
            did = c.execute(
                "INSERT INTO viracard_deposits(sms_id,event_id,rial,occurred_at,received_at,tracking,"
                "card_last4,sms_card_last4,sms_account_last4,payer_last4,consumed,order_id,result,created) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,0,NULL,?,?)",
                (sms,eid,rial,occurred,now,tracking,_last4(deposit.get("card_last4")),card,
                 _last4(deposit.get("sms_account_last4")),_last4(deposit.get("payer_last4")),
                 "collision" if collision else "",time.time()),
            ).lastrowid
            return dict(c.execute("SELECT * FROM viracard_deposits WHERE id=?", (did,)).fetchone())
    finally:
        c.close()


def unmatched_deposits(limit: int = 50) -> list[dict]:
    ensure_tables()
    return db.q(
        "SELECT * FROM viracard_deposits WHERE COALESCE(consumed,0)=0 AND COALESCE(result,'')<>'collision' ORDER BY id DESC LIMIT ?",
        (int(limit),),
    )


def list_cards():
    ensure_tables()
    rows = db.q("SELECT * FROM viracard_cards ORDER BY id")
    for row in rows:
        row["account_number"] = str(row.get("account") or "")
        row["iban"] = str(row.get("iban") or "")
    return rows


def save_card(number: str, holder: str = "", bank: str = "", account: str | None = None,
              sms_sender: str = "", sms_sample: str = "", enabled: int = 1,
              *, account_number: str | None = None, iban: str | None = None):
    ensure_tables()
    number = _digits(number)
    if len(number) < 16:
        raise ValueError("شماره کارت نامعتبر")
    # Existing callers may pass the old account argument; an omitted field
    # preserves existing details, while an explicit empty string clears it.
    incoming = account_number if account_number is not None else account
    new_account = normalize_account(incoming, allow_legacy_suffix=account_number is None) if incoming is not None else None
    new_iban = normalize_iban(iban) if iban is not None else None
    c = db.conn()
    try:
        with c:
            c.execute("BEGIN IMMEDIATE")
            existing = c.execute("SELECT id,account,iban FROM viracard_cards WHERE number=?", (number,)).fetchone()
            if existing:
                c.execute("UPDATE viracard_cards SET holder=?, bank=?, account=?, iban=?, sms_sender=?, sms_sample=?, enabled=? WHERE id=?",
                          (holder, bank, existing["account"] if new_account is None else new_account,
                           existing["iban"] if new_iban is None else new_iban,
                           sms_sender, sms_sample, enabled, existing["id"]))
                return existing["id"]
            return c.execute("INSERT INTO viracard_cards(number,holder,bank,account,iban,sms_sender,sms_sample,enabled,created) VALUES(?,?,?,?,?,?,?,?,?)",
                             (number, holder, bank, new_account or "", new_iban or "", sms_sender, sms_sample, enabled, time.time())).lastrowid
    finally:
        c.close()


def update_payment_details(cid: int, account_number: str | None, iban: str | None) -> None:
    """Edit only the chosen card's optional identifiers; omitted fields are preserved."""
    ensure_tables()
    c = db.conn()
    try:
        with c:
            c.execute("BEGIN IMMEDIATE")
            current = c.execute("SELECT account,iban FROM viracard_cards WHERE id=?", (cid,)).fetchone()
            if not current:
                raise ValueError("کارت پیدا نشد.")
            old = str(current["account"] or "")
            # Preserve an untouched legacy value even if it is a masked suffix.
            account = old if account_number is None or account_number == old else normalize_account(account_number)
            sheba = current["iban"] if iban is None else normalize_iban(iban)
            c.execute("UPDATE viracard_cards SET account=?,iban=? WHERE id=?", (account,sheba,cid))
    finally:
        c.close()


def delete_card(cid: int):
    ensure_tables()
    db.q("DELETE FROM viracard_cards WHERE id=?", (cid,))


# ---------------------------------------------------------------------------
# Webhook response helpers
# ---------------------------------------------------------------------------

def webhook_result(status: str, order_id: int | None = None, client: str = "") -> dict:
    """Map internal status to ViraPay-compatible response."""
    mapping = {
        "matched": "paid",
        "review": "review",
        "ambiguous": "ambiguous",
        "none": "waiting",
        "busy": "busy",
    }
    out = {
        "ok": True,
        "event": "payment",
        "result": mapping.get(status, "waiting"),
        "order_id": order_id,
    }
    if client:
        out["client"] = client
    return out
