"""Local ViraCard-style card-to-card matching for ViraNet.

Port of the core logic from ViraCard-plugin-wp (amount allocation + deposit matching).
Cards are stored locally. Webhook from ViraPay is verified with HMAC-SHA256.

Matching is primarily by original invoice amount + time window.
Unique amount is optional. Receipt presence forces review status.
"""
import hashlib, hmac, json, re, secrets, sqlite3, time
from typing import Any

from . import db

# ---------------------------------------------------------------------------
# Amount allocation (unique toman/rial offset so two open orders never share amount)
# Optional — can be disabled
# ---------------------------------------------------------------------------

def allocate_amount(base_rial: int, used_rials: list[int], unique: bool,
                    min_offset: int = 1, max_offset: int = 99, unit: str = "toman") -> dict:
    if base_rial <= 0:
        return {"ok": False, "expected": 0, "offset": 0}
    if not unique:
        return {"ok": True, "expected": base_rial, "offset": 0}

    scale = 1 if unit == "rial" else 10
    lo = max(1, min_offset) * scale
    hi = max(lo, max_offset) * scale
    used = {int(r) for r in used_rials}

    for _ in range(40):
        offset = secrets.randbelow(hi - lo + 1) + lo
        expected = base_rial + offset
        if expected not in used:
            return {"ok": True, "expected": expected, "offset": offset}

    for offset in range(lo, hi + 1, scale):
        expected = base_rial + offset
        if expected not in used:
            return {"ok": True, "expected": expected, "offset": offset}
    return {"ok": False, "expected": 0, "offset": 0}


# ---------------------------------------------------------------------------
# Smart card selection: prefer card with fewest open orders of the same amount
# ---------------------------------------------------------------------------

def select_card(amount_rial: int, cards: list[dict] | None = None) -> dict | None:
    """Return the best card for a new order of this amount (least occupied)."""
    if cards is None:
        cards = [c for c in list_cards() if c.get("enabled")]
    if not cards:
        return None
    # Count open orders per card last4
    open_orders = db.q("SELECT card_last4, COUNT(*) as cnt FROM orders WHERE status IN ('pending','review') AND amount=? GROUP BY card_last4", (amount_rial,))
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


# ---------------------------------------------------------------------------
# Deposit matching (ported and extended from viracard_match_deposit)
# Works with original amount + time window + optional receipt
# ---------------------------------------------------------------------------

def _digits(s: Any) -> str:
    return "".join(c for c in str(s or "") if c.isdigit())


def _last4(s: Any) -> str:
    d = _digits(s)
    return d[-4:] if len(d) >= 4 else ""


def _clean_id(value: Any) -> str | None:
    text = str(value or "").strip()
    if not text or len(text) > 80:
        return None
    return text


def _payer_last4s(order: dict) -> list[str]:
    """Last4 the customer is known by. The shop card on the invoice is not one of these."""
    found = []
    for key in ("payer_last4", "receipt_last4", "customer_last4"):
        value = _last4(order.get(key))
        if value and value not in found:
            found.append(value)
    return found


def _order_receipt(order: dict) -> bool:
    try:
        if int(order.get("receipt") or 0):
            return True
    except (TypeError, ValueError):
        if order.get("receipt"):
            return True
    return bool(order.get("receipt_url") or order.get("has_receipt"))


def _annotate_customer_last4(orders: list[dict]) -> list[dict]:
    """Copy a customer's known card onto their other open invoices."""
    known = {}
    for order in orders:
        user = str(order.get("username") or "").strip()
        lasts = _payer_last4s(order)
        if user and lasts and user not in known:
            known[user] = lasts[0]
    if not known:
        return list(orders)
    out = []
    for order in orders:
        user = str(order.get("username") or "").strip()
        if user and user in known and not _payer_last4s(order):
            order = dict(order)
            order["customer_last4"] = known[user]
        out.append(order)
    return out


def _newest_strict(orders: list[dict]) -> list[dict]:
    ordered = sorted(orders, key=lambda order: (float(order.get("created") or 0), int(order.get("id") or 0)), reverse=True)
    if len(ordered) <= 1:
        return ordered
    if float(ordered[0].get("created") or 0) > float(ordered[1].get("created") or 0):
        return [ordered[0]]
    return ordered


def _disambiguate_same_price(found: list[dict], deposit: dict) -> list[dict]:
    """Separate equal toman prices by the payer card, then a receipt, then recency.

    Recency is used only after the payer card has already narrowed the set.
    Anything still tied stays ambiguous so the deposit can wait for a receipt.
    """
    payer = _last4(deposit.get("payer_last4"))
    pool = list(found)
    narrowed_by_last4 = False
    if payer:
        positive = [order for order in pool if payer in _payer_last4s(order)]
        if positive:
            pool = positive
            narrowed_by_last4 = True
        else:
            known = [order for order in pool if _payer_last4s(order)]
            if known and len(known) == len(pool):
                pool = []
            # A payer card that matches nobody must not settle the leftover invoice
            # that has no card on file. Leave the whole set ambiguous.
    if len(pool) > 1:
        with_receipt = [order for order in pool if _order_receipt(order)]
        if with_receipt and len(with_receipt) < len(pool):
            pool = with_receipt
    if len(pool) > 1 and narrowed_by_last4:
        pool = _newest_strict(pool)
    return pool


def match_deposit(deposit: dict, orders: list[dict], now: float | None = None, skew: int = 180) -> dict:
    """Return {status: matched|ambiguous|none|review, order, orders, reason}.

    Invoice amounts are toman. A deposit matches only when its rial value is
    exactly ten times that price. A shop-card last4 narrows the set when it
    hits; it does not hide the only invoice. Several invoices at the same
    price are separated by the payer's last4, a receipt photo, then recency.
    """
    now = now or time.time()
    orders = _annotate_customer_last4(orders)
    rial = int(deposit.get("rial") or 0)
    when = int(deposit.get("occurred_at") or deposit.get("received_at") or now)
    dest = _last4(deposit.get("sms_card_last4") or deposit.get("card_last4") or deposit.get("sms_account_last4"))
    track = str(deposit.get("tracking") or "").strip()

    found = []
    for o in orders:
        if o.get("status") not in ("pending", "review"):
            continue
        toman = int(o.get("amount") or 0)
        if toman <= 0 or rial != toman * 10:
            continue
        created = float(o.get("created") or 0)
        if when < created - skew:
            continue
        # Expiry window (default 30 min if not set)
        expires = float(o.get("expires") or (created + 1800))
        if when > expires:
            continue
        o_track = str(o.get("tracking") or "").strip()
        if track and o_track and track != o_track:
            continue
        found.append(o)

    if dest:
        exact = [o for o in found if _last4(o.get("card_last4")) == dest]
        # A sender-card last4 must not hide the only invoice with this amount.
        if exact:
            found = exact

    if len(found) > 1:
        found = _disambiguate_same_price(found, deposit)

    if len(found) == 1:
        return {"status": "matched", "order": found[0], "orders": found, "reason": ""}
    if len(found) > 1:
        return {"status": "ambiguous", "order": None, "orders": found,
                "reason": "چند سفارش با همین مبلغ باز است."}
    return {"status": "none", "order": None, "orders": [], "reason": ""}


PAY_WINDOW = 1800


def payable_orders(now: float | None = None, limit: int = 50) -> list[dict]:
    """Unpaid invoices still inside the pay window, receipt photo or not."""
    now = time.time() if now is None else now
    rows = db.q(
        "SELECT * FROM orders WHERE status IN ('pending','review') ORDER BY created DESC LIMIT 200"
    )
    out = []
    for order in rows:
        created = float(order.get("created") or 0)
        expires = float(order.get("expires") or (created + PAY_WINDOW))
        if expires < now:
            continue
        if int(order.get("amount") or 0) <= 0:
            continue
        out.append(order)
        if len(out) >= limit:
            break
    return out


# ---------------------------------------------------------------------------
# Webhook signature (HMAC-SHA256 of "timestamp.id.raw_body")
# ---------------------------------------------------------------------------

def verify_webhook(token: str, auth: str, timestamp: str, event_id: str,
                   signature: str, raw_body: str, now: float | None = None,
                   max_skew: int = 300) -> dict:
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
    cleaned = re.sub(r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]", "", cleaned)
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
# Local cards storage helpers (extended with account number)
# ---------------------------------------------------------------------------

def ensure_tables():
    db.q("""CREATE TABLE IF NOT EXISTS viracard_cards(
        id INTEGER PRIMARY KEY,
        number TEXT UNIQUE,
        holder TEXT,
        bank TEXT,
        account TEXT,
        sms_sender TEXT,
        sms_sample TEXT,
        enabled INTEGER DEFAULT 1,
        created REAL
    )""")
    db.q("""CREATE TABLE IF NOT EXISTS viracard_events(
        id INTEGER PRIMARY KEY,
        event_id TEXT UNIQUE,
        kind TEXT,
        payload TEXT,
        created REAL
    )""")
    db.q("""CREATE TABLE IF NOT EXISTS viracard_deposits(
        id INTEGER PRIMARY KEY,
        sms_id TEXT UNIQUE,
        event_id TEXT UNIQUE,
        rial INTEGER,
        occurred_at REAL,
        received_at REAL,
        tracking TEXT,
        card_last4 TEXT,
        sms_card_last4 TEXT,
        sms_account_last4 TEXT,
        payer_last4 TEXT,
        payload TEXT,
        consumed INTEGER DEFAULT 0,
        order_id INTEGER,
        result TEXT,
        created REAL
    )""")


def _transfer_dest(row: dict) -> str:
    return _last4(row.get("sms_card_last4") or row.get("card_last4") or row.get("sms_account_last4"))


def find_deposit(sms_id: str | None = None, event_id: str | None = None):
    ensure_tables()
    if sms_id:
        row = db.q("SELECT * FROM viracard_deposits WHERE sms_id=?", (sms_id,), one=True)
        if row:
            return row
    if event_id:
        return db.q("SELECT * FROM viracard_deposits WHERE event_id=?", (event_id,), one=True)
    return None


def find_same_transfer(deposit: dict):
    """One bank transfer can arrive from ViraPay and from the SMS forwarder under different ids.

    Same rial and the same SMS timestamp are the same transfer, unless tracking or a
    card last4 on both sides disagrees.
    """
    rial = int(deposit.get("rial") or 0)
    when = int(deposit.get("occurred_at") or 0)
    if rial <= 0 or when <= 0:
        return None
    rows = db.q(
        "SELECT * FROM viracard_deposits WHERE rial=? AND occurred_at=? ORDER BY id",
        (rial, when),
    )
    incoming_track = str(deposit.get("tracking") or "").strip()
    incoming_payer = _last4(deposit.get("payer_last4"))
    incoming_dest = _transfer_dest(deposit)
    for row in rows:
        track = str(row.get("tracking") or "").strip()
        if incoming_track and track and incoming_track != track:
            continue
        payer = _last4(row.get("payer_last4"))
        if incoming_payer and payer and incoming_payer != payer:
            continue
        dest = _transfer_dest(row)
        if incoming_dest and dest and incoming_dest != dest:
            continue
        return row
    return None


def remember_deposit(deposit: dict, event_id: str = "") -> dict | None:
    """Store a bank deposit once.

    The same ViraPay sms id, event id, or rial-and-timestamp transfer returns the first row.
    """
    ensure_tables()
    sms_id = _clean_id(deposit.get("sms_id"))
    eid = _clean_id(event_id or deposit.get("event_id"))
    existing = find_deposit(sms_id, eid) or find_same_transfer(deposit)
    if existing:
        return existing
    payload = json.dumps({
        "rial": int(deposit.get("rial") or 0),
        "sms_id": sms_id or "",
        "payer_last4": _last4(deposit.get("payer_last4")),
        "tracking": str(deposit.get("tracking") or ""),
    }, ensure_ascii=False)
    try:
        did = db.q(
            "INSERT INTO viracard_deposits(sms_id,event_id,rial,occurred_at,received_at,tracking,"
            "card_last4,sms_card_last4,sms_account_last4,payer_last4,payload,consumed,order_id,result,created) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,0,NULL,'',?)",
            (sms_id, eid, int(deposit.get("rial") or 0),
             int(deposit.get("occurred_at") or 0),
             float(deposit.get("received_at") or time.time()),
             str(deposit.get("tracking") or ""),
             _last4(deposit.get("card_last4")),
             _last4(deposit.get("sms_card_last4") or deposit.get("card_last4")),
             _last4(deposit.get("sms_account_last4")),
             _last4(deposit.get("payer_last4")),
             payload, time.time()),
        )
    except sqlite3.IntegrityError:
        existing = find_deposit(sms_id, eid)
        if existing:
            return existing
        raise
    return db.q("SELECT * FROM viracard_deposits WHERE id=?", (did,), one=True)


def set_deposit_result(deposit_id: int, status: str):
    db.q(
        "UPDATE viracard_deposits SET result=? WHERE id=? AND COALESCE(consumed,0)=0",
        (status, int(deposit_id)),
    )


def deposit_for_match(row: dict, now: float | None = None) -> dict:
    return {
        "rial": int(row.get("rial") or 0),
        "occurred_at": int(row.get("occurred_at") or 0),
        "received_at": float(row.get("received_at") or now or time.time()),
        "tracking": row.get("tracking") or "",
        "sms_card_last4": row.get("sms_card_last4") or "",
        "card_last4": row.get("card_last4") or "",
        "sms_account_last4": row.get("sms_account_last4") or "",
        "payer_last4": row.get("payer_last4") or "",
        "sms_id": row.get("sms_id") or "",
    }


def unconsumed_deposits() -> list[dict]:
    ensure_tables()
    return db.q(
        "SELECT * FROM viracard_deposits WHERE COALESCE(consumed,0)=0 ORDER BY created, id"
    )


def bound_order_ids() -> set[int]:
    ensure_tables()
    rows = db.q("SELECT order_id FROM viracard_deposits WHERE consumed=1 AND order_id IS NOT NULL")
    return {int(row["order_id"]) for row in rows if row.get("order_id")}


def deposit_by_id(deposit_id: int):
    ensure_tables()
    return db.q("SELECT * FROM viracard_deposits WHERE id=?", (int(deposit_id),), one=True)


def backfill_deposits_from_events(limit: int = 50):
    """Turn payment events saved before the deposit table existed into unconsumed deposits."""
    ensure_tables()
    rows = db.q(
        "SELECT event_id, payload, created FROM viracard_events WHERE kind='payment' ORDER BY id DESC LIMIT ?",
        (int(limit),),
    )
    for row in rows:
        eid = _clean_id(row.get("event_id"))
        try:
            data = json.loads(row.get("payload") or "{}")
        except (TypeError, ValueError):
            continue
        if not isinstance(data, dict) or data.get("event") not in (None, "", "payment"):
            continue
        try:
            rial = int(data.get("rial") or 0)
        except (TypeError, ValueError):
            continue
        if rial <= 0:
            continue
        sms = _clean_id(data.get("sms_id"))
        if find_deposit(sms, eid):
            continue
        try:
            occurred = int(data.get("occurred_at") or 0)
        except (TypeError, ValueError):
            occurred = 0
        remember_deposit({
            "sms_id": sms or "",
            "rial": rial,
            "occurred_at": occurred,
            "received_at": float(row.get("created") or time.time()),
            "tracking": str(data.get("tracking") or ""),
            "card_last4": str(data.get("card_last4") or ""),
            "sms_card_last4": str(data.get("sms_card_last4") or data.get("card_last4") or ""),
            "sms_account_last4": str(data.get("sms_account_last4") or ""),
            "payer_last4": _last4(data.get("payer_last4")),
        }, eid or "")


def list_cards():
    ensure_tables()
    return db.q("SELECT * FROM viracard_cards ORDER BY id")


def save_card(number: str, holder: str = "", bank: str = "", account: str = "",
              sms_sender: str = "", sms_sample: str = "", enabled: int = 1):
    ensure_tables()
    number = _digits(number)
    if len(number) < 16:
        raise ValueError("شماره کارت نامعتبر")
    now = time.time()
    existing = db.q("SELECT id FROM viracard_cards WHERE number=?", (number,), one=True)
    if existing:
        db.q("UPDATE viracard_cards SET holder=?, bank=?, account=?, sms_sender=?, sms_sample=?, enabled=? WHERE id=?",
             (holder, bank, account, sms_sender, sms_sample, enabled, existing["id"]))
        return existing["id"]
    return db.q("INSERT INTO viracard_cards(number,holder,bank,account,sms_sender,sms_sample,enabled,created) VALUES(?,?,?,?,?,?,?,?)",
                (number, holder, bank, account, sms_sender, sms_sample, enabled, now))


def delete_card(cid: int):
    ensure_tables()
    db.q("DELETE FROM viracard_cards WHERE id=?", (cid,))


# ---------------------------------------------------------------------------
# Webhook response helpers (aligned with test7)
# ---------------------------------------------------------------------------

def webhook_result(status: str, order_id: int | None = None) -> dict:
    """Map internal status to ViraPay-compatible response."""
    mapping = {
        "matched": "paid",
        "review": "review",
        "ambiguous": "ambiguous",
        "none": "waiting",
        "busy": "busy",
    }
    return {
        "ok": True,
        "event": "payment",
        "result": mapping.get(status, "waiting"),
        "order_id": order_id,
    }
