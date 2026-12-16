"""ViraCard webhook and admin routes for ViraNet.

To enable, add to main.py after other imports:
    from . import viracard_routes
    viracard_routes.register(app)

The webhook is public (signature-verified). Admin routes require existing session.
"""
import json, threading, time
from fastapi import Request
from fastapi.responses import JSONResponse

from . import db, viracard, jalali


def open_orders_for_virapay():
    """Open invoices ViraPay can match. A receipt photo is not required."""
    now = time.time()
    rows = db.q("SELECT * FROM orders WHERE status IN ('pending','review') ORDER BY created DESC LIMIT 50")
    items = []
    for order in rows:
        created = float(order.get("created") or 0)
        expires = float(order.get("expires") or (created + 1800))
        if expires < now:
            continue
        amount = int(order.get("amount") or 0)
        if amount <= 0:
            continue
        items.append({
            "id": int(order["id"]),
            "amount": amount,
            "rial": amount * 10,
            "created": int(created),
            "expires": int(expires),
            "card_last4": str(order.get("card_last4") or ""),
            "kind": str(order.get("kind") or ""),
            "plan": str(order.get("plan_title") or ""),
            "client": str(order.get("client") or ""),
        })
    return items


def _orders_auth_ok(request: Request) -> bool:
    import hmac
    token = str(db.get("viracard_token") or "").strip()
    auth = request.headers.get("authorization", "")
    return bool(token) and auth.startswith("Bearer ") and hmac.compare_digest(auth[7:].strip(), token)


def settle_saved_payment(order):
    """A stored bank deposit only holds the invoice. The account is built after the receipt arrives."""
    if not order or order.get("status") not in ("pending", "review"):
        return False
    viracard.ensure_tables()
    rows = db.q("SELECT payload FROM viracard_events WHERE kind='payment' ORDER BY id DESC LIMIT 30")
    for row in rows:
        try:
            data = json.loads(row["payload"] or "{}")
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        deposit = {
            "rial": int(data.get("rial") or 0),
            "occurred_at": int(data.get("occurred_at") or 0),
            "received_at": time.time(),
            "tracking": str(data.get("tracking") or ""),
            "sms_card_last4": str(data.get("sms_card_last4") or data.get("card_last4") or ""),
            "sms_account_last4": str(data.get("sms_account_last4") or ""),
        }
        result = viracard.match_deposit(deposit, [order])
        if result["status"] != "matched":
            continue
        if not order.get("receipt"):
            if order.get("status") == "pending":
                db.q("UPDATE orders SET status='review', updated=? WHERE id=? AND status='pending'",
                     (time.time(), order["id"]))
            return False
        return _finish_order(order["id"])
    return False


def _finish_order(oid):
    """Buy or renew as soon as the bank deposit matches. Returns True only when the order is done."""
    from . import orders as ordmod
    fresh = db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True)
    if not fresh or fresh.get("status") not in ("pending", "review", "processing"):
        return bool(fresh and fresh.get("status") == "done")
    if fresh.get("status") != "processing":
        db.q("UPDATE orders SET status='processing', updated=? WHERE id=? AND status IN ('pending','review')",
             (time.time(), oid))
    try:
        ordmod.approve(oid)
    except Exception:
        db.q("UPDATE orders SET status='review', updated=? WHERE id=? AND status='processing'", (time.time(), oid))
    fresh = db.q("SELECT status FROM orders WHERE id=?", (oid,), one=True) or {}
    return fresh.get("status") == "done"


def _remember_sms(sms_id, oid):
    """First delivery of this bank SMS owns the order. A retry sees the same id."""
    sms_id = str(sms_id or "").strip()[:80]
    if not sms_id:
        return int(oid)
    viracard.ensure_tables()
    key = "smsid-" + sms_id
    db.q("INSERT OR IGNORE INTO viracard_events(event_id,kind,payload,created) VALUES(?,?,?,?)",
         (key, "deposit", json.dumps({"order_id": int(oid)}), time.time()))
    row = db.q("SELECT payload FROM viracard_events WHERE event_id=?", (key,), one=True)
    try:
        saved = int(json.loads((row or {}).get("payload") or "{}").get("order_id") or 0)
    except Exception:
        saved = 0
    return saved or int(oid)


def _order_for_sms(sms_id):
    sms_id = str(sms_id or "").strip()[:80]
    if not sms_id:
        return None
    viracard.ensure_tables()
    row = db.q("SELECT payload FROM viracard_events WHERE event_id=?", ("smsid-" + sms_id,), one=True)
    if not row:
        return None
    try:
        oid = int(json.loads(row.get("payload") or "{}").get("order_id") or 0)
    except Exception:
        return None
    return oid or None


def _accept_order(order, sms_id):
    """Accept the bank SMS at once. The account stays held until the receipt reaches Telegram or Bale."""
    if not order:
        return "none", None
    oid = int(order["id"])
    owner = _remember_sms(sms_id, oid)
    if owner != oid:
        return _held_word(owner)
    fresh = db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True) or {}
    status = fresh.get("status")
    if status in ("done", "processing"):
        return "matched", oid
    if fresh.get("receipt") and status in ("pending", "review"):
        db.q("UPDATE orders SET status='processing', updated=? WHERE id=? AND status IN ('pending','review')",
             (time.time(), oid))
        threading.Thread(target=_finish_order, args=(oid,), daemon=True).start()
        return "matched", oid
    if status == "pending":
        db.q("UPDATE orders SET status='review', updated=? WHERE id=? AND status='pending'",
             (time.time(), oid))
    return "review", oid


def _held_word(oid):
    fresh = db.q("SELECT status, receipt FROM orders WHERE id=?", (oid,), one=True) or {}
    if fresh.get("status") in ("done", "processing"):
        return "matched", oid
    return "review", oid


def register(app):
    def _settle_matched(order, sms_id=""):
        if not order:
            return "none", None
        return _accept_order(order, sms_id)

    @app.get("/api/viracard/orders")
    @app.get("/api/viracard/hook")
    async def viracard_orders(request: Request):
        """Open invoices for the ViraPay phone. Same token as the destination QR."""
        if not _orders_auth_ok(request):
            return JSONResponse({"ok": False, "error": "auth"}, status_code=401)
        return {"ok": True, "event": "orders", "orders": open_orders_for_virapay()}

    @app.post("/api/viracard/hook")
    async def viracard_hook(request: Request):
        """ViraPay webhook endpoint. Signature is verified."""
        raw = (await request.body()).decode("utf-8", errors="replace")
        headers = request.headers
        token = str(db.get("viracard_token") or "").strip()
        check = viracard.verify_webhook(
            token,
            headers.get("authorization", ""),
            headers.get("x-virapay-timestamp", ""),
            headers.get("x-virapay-id", ""),
            headers.get("x-virapay-signature", ""),
            raw,
        )
        if not check["ok"]:
            return JSONResponse({"ok": False, "error": check["error"]}, status_code=401)

        try:
            data = json.loads(raw)
        except Exception:
            return JSONResponse({"ok": False, "error": "json"}, status_code=400)

        event = data.get("event") or ""
        if event == "ping":
            return JSONResponse({"ok": True, "event": "ping"})

        if event != "payment":
            return JSONResponse({"ok": False, "error": "event"}, status_code=400)

        # Build deposit dict
        deposit = {
            "rial": int(data.get("rial") or 0),
            "occurred_at": int(data.get("occurred_at") or 0),
            "received_at": time.time(),
            "tracking": str(data.get("tracking") or ""),
            "sms_card_last4": str(data.get("sms_card_last4") or data.get("card_last4") or ""),
            "sms_account_last4": str(data.get("sms_account_last4") or ""),
            "receipt_url": data.get("receipt_url") or "",
            "has_receipt": bool(data.get("receipt_url") or data.get("has_receipt")),
        }

        # Open orders (pending/review)
        orders = db.q("SELECT * FROM orders WHERE status IN ('pending','review') ORDER BY created DESC LIMIT 50")
        result = viracard.match_deposit(deposit, orders)

        # Log event
        viracard.ensure_tables()
        event_id = headers.get("x-virapay-id", "")
        if event_id:
            db.q("INSERT OR IGNORE INTO viracard_events(event_id,kind,payload,created) VALUES(?,?,?,?)",
                 (event_id, "payment", raw[:2000], time.time()))

        # The phone is answered at once. The account is built only after the receipt arrives.
        sms_id = str(data.get("sms_id") or "")
        if result["status"] == "matched" and result.get("order"):
            word, order_id = _settle_matched(result["order"], sms_id)
        else:
            order_id = _order_for_sms(sms_id)
            word, order_id = _held_word(order_id) if order_id else (result["status"], None)
        client = ""
        if order_id:
            row = db.q("SELECT client FROM orders WHERE id=?", (int(order_id),), one=True) or {}
            client = str(row.get("client") or "")
        return JSONResponse(viracard.webhook_result(word, order_id, client))

    @app.api_route("/api/viracard/sms-in/{key}", methods=["GET", "POST"])
    async def viracard_sms_in(key: str, request: Request):
        """Inbound SMS from a panel forwarder. The key is the secret in the URL."""
        import hmac as _hmac
        expect = str(db.get("sms_hook_key") or "")
        if not expect or not _hmac.compare_digest(key, expect):
            return JSONResponse({"ok": False}, status_code=404)
        if str(db.get("sms_panel_on") or "") != "1":
            return JSONResponse({"ok": False, "error": "off"}, status_code=403)
        text = request.query_params.get("text") or request.query_params.get("message") or ""
        if request.method == "POST":
            raw = (await request.body()).decode("utf-8", errors="replace")
            try:
                body = json.loads(raw) if raw.startswith("{") else {}
            except Exception:
                body = {}
            if isinstance(body, dict):
                text = text or body.get("text") or body.get("message") or body.get("body") or ""
            if not text:
                text = raw
        parsed = viracard.parse_vp1(text)
        secret = str(db.get("viracard_sms_secret") or "")
        store = str(db.get("viracard_store") or "")
        viracard.ensure_tables()
        if not parsed or not viracard.vp1_valid(parsed, secret, store):
            db.q("INSERT OR IGNORE INTO viracard_events(event_id,kind,payload,created) VALUES(?,?,?,?)",
                 ("sms-" + str(time.time()), "sms-ignored", str(text)[:300], time.time()))
            return {"ok": True, "stored": False}
        deposit = {
            "rial": parsed["rial"],
            "occurred_at": parsed["ts"],
            "received_at": time.time(),
            "tracking": "",
            "sms_card_last4": parsed["last4"],
            "sms_account_last4": "",
            "has_receipt": False,
        }
        orders = db.q("SELECT * FROM orders WHERE status IN ('pending','review') ORDER BY created DESC LIMIT 50")
        result = viracard.match_deposit(deposit, orders)
        db.q("INSERT OR IGNORE INTO viracard_events(event_id,kind,payload,created) VALUES(?,?,?,?)",
             ("sms-" + parsed["nonce"] + str(parsed["ts"]), "sms", json.dumps(deposit, ensure_ascii=False)[:500], time.time()))
        if result["status"] in ("matched", "review") and result.get("order"):
            _settle_matched(result["order"])
        return {"ok": True, "status": result["status"]}

    @app.get("/admin/viracard/cards")
    async def admin_cards(request: Request):
        """Simple JSON list of local cards (for future UI)."""
        if not request.session.get("admin"):
            return JSONResponse({"ok": False, "error": "auth"}, status_code=403)
        return {"ok": True, "cards": viracard.list_cards()}

    @app.post("/admin/viracard/cards")
    async def admin_add_card(request: Request):
        """Add a local ViraCard card."""
        if not request.session.get("admin"):
            return JSONResponse({"ok": False, "error": "auth"}, status_code=403)
        try:
            body = await request.json()
            cid = viracard.save_card(
                number=body.get("number", ""),
                holder=body.get("holder", ""),
                bank=body.get("bank", ""),
                account=body.get("account", ""),
                sms_sender=body.get("sms_sender", ""),
                sms_sample=body.get("sms_sample", ""),
            )
            return {"ok": True, "id": cid}
        except Exception as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=400)

    @app.get("/admin/viracard/events")
    async def admin_events(request: Request):
        """List recent webhook events for admin."""
        if not request.session.get("admin"):
            return JSONResponse({"ok": False, "error": "auth"}, status_code=403)
        viracard.ensure_tables()
        events = db.q("SELECT event_id, kind, payload, created FROM viracard_events ORDER BY created DESC LIMIT 30")
        for e in events:
            e["shamsi"] = jalali.to_shamsi(e.get("created") or 0)
            e["when"] = jalali.to_gregorian(e.get("created") or 0)
        return {"ok": True, "events": events}

    @app.get("/api/viracard/recommend")
    async def recommend_card(request: Request, amount: int = 0):
        """Recommend a card for a new purchase (smart selection). Public for app/panel."""
        if amount <= 0:
            return {"ok": False, "error": "amount"}
        card = viracard.select_card(amount)
        if not card:
            return {"ok": False, "error": "no_cards"}
        return {
            "ok": True,
            "card": {
                "number": card.get("number"),
                "holder": card.get("holder"),
                "bank": card.get("bank"),
                "last4": viracard._last4(card.get("number")),
            }
        }
