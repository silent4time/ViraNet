"""Local ViraCard-style card-to-card matching for ViraNet.

Port of the core logic from ViraCard-plugin-wp (amount allocation + deposit matching).
Cards are stored locally. Webhook from ViraPay is verified with HMAC-SHA256.

Matching is primarily by original invoice amount + time window.
Unique amount is optional. Receipt presence forces review status.
"""
import hashlib, hmac, json, re, secrets, time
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


def match_deposit(deposit: dict, orders: list[dict], now: float | None = None, skew: int = 180) -> dict:
    """Return {status: matched|ambiguous|none|review, order, orders, reason}.

    Matching is by the invoice amount and the time window.
    A card last4 is used only when it matches; a different last4 does not reject the only invoice.
    """
    now = now or time.time()
    rial = int(deposit.get("rial") or 0)
    when = int(deposit.get("occurred_at") or deposit.get("received_at") or now)
    dest = _last4(deposit.get("sms_card_last4") or deposit.get("card_last4") or deposit.get("sms_account_last4"))
    track = str(deposit.get("tracking") or "").strip()

    found = []
    for o in orders:
        if o.get("status") not in ("pending", "review"):
            continue
        toman = int(o.get("amount") or 0)
        if toman <= 0 or rial not in (toman, toman * 10):
            continue
        created = float(o.get("created") or 0)
        if when < created - skew:
            continue
        # Expiry window (default 30 min if not set)
        expires = float(o.get("expires") or (created + 1800))
        if when > expires:
            continue
        o_track = str(o.get("tracking") or "").strip()
        # A typed tracking code often is not the bank reference. It must not
        # hide the only invoice with this amount (that was the Android mismatch).
        # It only picks one invoice when several share the amount.
        found.append((o, bool(track and o_track and track == o_track)))

    if dest:
        exact = [pair for pair in found if _last4(pair[0].get("card_last4")) == dest]
        # A sender-card last4 must not hide the only invoice with this amount.
        if exact:
            found = exact

    orders_only = [o for o, _hit in found]
    if len(found) == 1:
        return {"status": "matched", "order": orders_only[0], "orders": orders_only, "reason": ""}
    if len(found) > 1:
        hits = [o for o, hit in found if hit]
        if len(hits) == 1:
            return {"status": "matched", "order": hits[0], "orders": hits, "reason": ""}
        return {"status": "ambiguous", "order": None, "orders": orders_only,
                "reason": "چند سفارش با همین مبلغ باز است."}
    return {"status": "none", "order": None, "orders": [], "reason": ""}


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

def webhook_result(status: str, order_id: int | None = None, client: str = "") -> dict:
    """Map internal status to ViraPay-compatible response.

    `client` is the origin that opened the invoice (viranet-android, viranet-windows,
    viranet-web, or partner-<name>) so the confirmation can be sent back there.
    """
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
