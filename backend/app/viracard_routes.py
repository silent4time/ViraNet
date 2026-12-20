"""ViraCard webhook, read-only inquiry, and admin routes for ViraNet.

Implements the ViraPay 2.5.3+ contract:
- POST /api/viracard/hook (ping returns {"ok": true, "event": "ping", "features": ["inquiry"]})
  A signed ping with amount_mode "unique" or "fixed" sets viracard_unique_amount. Direction stays subtract.
- POST /api/viracard/inquiry (strictly read-only, returns {"ok": true, "match": "yes"|"no"|"ambiguous"} or 503 busy)
- Automatic settlement on matched bank deposit without requiring receipt upload.
"""
import json, logging, threading, time
from fastapi import Request
from fastapi.responses import JSONResponse

from . import db, viracard, jalali

log = logging.getLogger("viranet.viracard")

# Shared lock: /hook acquires it while matching & settling; /inquiry checks non-blocking and returns 503 busy if held.
_MATCH_LOCK = threading.Lock()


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
        rial = viracard.order_expected_rial(order)
        if rial <= 0:
            continue
        items.append({
            "id": int(order["id"]),
            "amount": amount,
            "rial": rial,
            "created": int(created),
            "expires": int(expires),
            "card_last4": str(order.get("card_last4") or ""),
            "kind": str(order.get("kind") or ""),
            "plan": str(order.get("plan_title") or ""),
            "client": str(order.get("client") or ""),
            "unique_amount": bool(order.get("unique_amount")),
            "unique_direction": str(order.get("unique_direction") or "subtract"),
        })
    return items


def _orders_auth_ok(request: Request) -> bool:
    import hmac
    token = str(db.get("viracard_token") or "").strip()
    auth = request.headers.get("authorization", "")
    return bool(token) and auth.startswith("Bearer ") and hmac.compare_digest(auth[7:].strip(), token)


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
        log.exception("order approve failed for %s", oid)
        db.q("UPDATE orders SET status='review', updated=? WHERE id=? AND status='processing'", (time.time(), oid))
    fresh = db.q("SELECT status FROM orders WHERE id=?", (oid,), one=True) or {}
    return fresh.get("status") == "done"


def settle_saved_payment(order):
    """Match an unconsumed saved deposit against this open order and confirm automatically."""
    from . import orders as ordmod
    if not order or order.get("status") not in ("pending", "review"):
        return False
    viracard.ensure_tables()
    if not _MATCH_LOCK.acquire(timeout=2.0):
        return False
    try:
        for dep in viracard.unmatched_deposits(50):
            res = viracard.match_deposit(dep, [order])
            if res["status"] != "matched":
                continue
            if not ordmod.claim_saved_deposit(dep["id"], order["id"]):
                continue
            return _finish_order(order["id"])
    finally:
        _MATCH_LOCK.release()
    return False


def _settle_deposit(dep_row, open_orders, sync_finish=False):
    """Match and claim a saved deposit against open orders. Runs under _MATCH_LOCK."""
    from . import orders as ordmod
    if int(dep_row.get("consumed") or 0) == 1 and dep_row.get("order_id"):
        oid = int(dep_row["order_id"])
        return "matched", oid

    result = viracard.match_deposit(dep_row, open_orders)
    if result["status"] != "matched" or not result.get("order"):
        return result["status"], None

    order = result["order"]
    oid = int(order["id"])
    if not ordmod.claim_saved_deposit(dep_row["id"], oid):
        return "none", None

    fresh = db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True) or {}
    if fresh.get("status") in ("done", "processing"):
        return "matched", oid

    db.q("UPDATE orders SET status='processing', updated=? WHERE id=? AND status IN ('pending','review')",
         (time.time(), oid))
    if sync_finish:
        _finish_order(oid)
    else:
        threading.Thread(target=_finish_order, args=(oid,), daemon=True).start()
    return "matched", oid


def _verify_virapay_request(request: Request, raw: str) -> dict:
    headers = request.headers
    token = str(db.get("viracard_token") or "").strip()
    return viracard.verify_webhook(
        token,
        headers.get("authorization", ""),
        headers.get("x-virapay-timestamp", ""),
        headers.get("x-virapay-id", ""),
        headers.get("x-virapay-signature", ""),
        raw,
    )


def _deposit_from_payload(data: dict) -> dict:
    return {
        "sms_id": str(data.get("sms_id") or ""),
        "rial": int(data.get("rial") or 0),
        "occurred_at": int(data.get("occurred_at") or 0),
        "received_at": time.time(),
        "tracking": str(data.get("tracking") or ""),
        "card_last4": str(data.get("card_last4") or ""),
        "sms_card_last4": str(data.get("sms_card_last4") or data.get("card_last4") or ""),
        "sms_account_last4": str(data.get("sms_account_last4") or ""),
        "payer_last4": str(data.get("payer_last4") or ""),
        "receipt_url": data.get("receipt_url") or "",
        "has_receipt": bool(data.get("receipt_url") or data.get("has_receipt")),
    }


def register(app):
    @app.get("/api/viracard/orders")
    @app.get("/api/viracard/hook")
    async def viracard_orders(request: Request):
        """Open invoices for the ViraPay phone. Same token as the destination QR."""
        if not _orders_auth_ok(request):
            return JSONResponse({"ok": False, "error": "auth"}, status_code=401)
        return {"ok": True, "event": "orders", "orders": open_orders_for_virapay()}

    @app.post("/api/viracard/inquiry")
    async def viracard_inquiry(request: Request):
        """Strictly read-only ViraPay inquiry endpoint.

        Does NOT modify orders, does NOT record sms_id or events.
        Returns 200 {"ok": true, "match": "yes"|"no"|"ambiguous"} or 503 {"ok": false, "error": "busy"}.
        """
        raw = (await request.body()).decode("utf-8", errors="replace")
        check = _verify_virapay_request(request, raw)
        if not check["ok"]:
            return JSONResponse({"ok": False, "error": check["error"]}, status_code=401)
        try:
            data = json.loads(raw)
        except Exception:
            return JSONResponse({"ok": False, "error": "json"}, status_code=400)
        if not isinstance(data, dict):
            return JSONResponse({"ok": False, "error": "json"}, status_code=400)

        if not _MATCH_LOCK.acquire(blocking=False):
            return JSONResponse({"ok": False, "error": "busy"}, status_code=503)
        try:
            deposit = _deposit_from_payload(data)
            open_orders = db.q("SELECT * FROM orders WHERE status IN ('pending','review') ORDER BY created DESC LIMIT 50")
            result = viracard.match_deposit(deposit, open_orders)
            status = result["status"]
            match_word = "yes" if status == "matched" else ("ambiguous" if status == "ambiguous" else "no")
            return JSONResponse({"ok": True, "match": match_word})
        finally:
            _MATCH_LOCK.release()

    @app.post("/api/viracard/hook")
    async def viracard_hook(request: Request):
        """ViraPay webhook endpoint. Signature is verified."""
        raw = (await request.body()).decode("utf-8", errors="replace")
        check = _verify_virapay_request(request, raw)
        if not check["ok"]:
            return JSONResponse({"ok": False, "error": check["error"]}, status_code=401)

        try:
            data = json.loads(raw)
        except Exception:
            return JSONResponse({"ok": False, "error": "json"}, status_code=400)
        if not isinstance(data, dict):
            return JSONResponse({"ok": False, "error": "json"}, status_code=400)

        event = data.get("event") or ""
        if event == "ping":
            # ViraPay tells the shop whether invoices should use a unique tail.
            # Only a signed ping may change the flag. Direction stays subtract
            # so the customer never pays more than the product price.
            mode = str(data.get("amount_mode") or "").strip().lower()
            if mode in ("unique", "fixed"):
                db.put("viracard_unique_amount", "1" if mode == "unique" else "0")
                db.put("viracard_unique_direction", "subtract")
            applied = str(db.get("viracard_unique_amount") or "0")
            return JSONResponse({
                "ok": True, "event": "ping", "features": ["inquiry"],
                "amount_mode": "unique" if applied == "1" else "fixed",
            })

        if event != "payment":
            return JSONResponse({"ok": False, "error": "event"}, status_code=400)

        deposit = _deposit_from_payload(data)
        event_id = request.headers.get("x-virapay-id", "")

        if not _MATCH_LOCK.acquire(timeout=2.0):
            return JSONResponse({"ok": False, "error": "busy"}, status_code=503)
        try:
            viracard.ensure_tables()
            if event_id:
                db.q("INSERT OR IGNORE INTO viracard_events(event_id,kind,payload,created) VALUES(?,?,?,?)",
                     (event_id, "payment", raw[:2000], time.time()))
            dep_row = viracard.remember_deposit(deposit, event_id)
            open_orders = db.q("SELECT * FROM orders WHERE status IN ('pending','review') ORDER BY created DESC LIMIT 50")
            word, order_id = _settle_deposit(dep_row, open_orders, sync_finish=False)
        finally:
            _MATCH_LOCK.release()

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
            "sms_id": f"vp1-{parsed['ts']}-{parsed['nonce']}",
            "rial": parsed["rial"],
            "occurred_at": parsed["ts"],
            "received_at": time.time(),
            "tracking": "",
            "card_last4": parsed["last4"],
            "sms_card_last4": parsed["last4"],
            "sms_account_last4": "",
        }
        if not _MATCH_LOCK.acquire(timeout=2.0):
            return JSONResponse({"ok": False, "error": "busy"}, status_code=503)
        try:
            dep_row = viracard.remember_deposit(deposit, "vp1-" + parsed["nonce"] + "-" + str(parsed["ts"]))
            open_orders = db.q("SELECT * FROM orders WHERE status IN ('pending','review') ORDER BY created DESC LIMIT 50")
            word, order_id = _settle_deposit(dep_row, open_orders, sync_finish=False)
        finally:
            _MATCH_LOCK.release()
        return {"ok": True, "stored": True, "result": word, "order_id": order_id}

    @app.get("/admin/viracard/cards")
    async def admin_cards(request: Request):
        if not request.session.get("admin"):
            return JSONResponse({"ok": False, "error": "auth"}, status_code=403)
        return {"ok": True, "cards": viracard.list_cards()}

    @app.post("/admin/viracard/cards")
    async def admin_save_card(request: Request):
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
            },
        }
