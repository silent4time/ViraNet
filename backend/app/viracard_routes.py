"""ViraCard webhook and admin routes for ViraNet.

To enable, add to main.py after other imports:
    from . import viracard_routes
    viracard_routes.register(app)

The webhook is public (signature-verified). Admin routes require existing session.
"""
import json, logging, time
from fastapi import Request
from fastapi.responses import JSONResponse

from . import db, viracard, jalali, orders as ordmod

log = logging.getLogger("viracard")


def open_orders_for_virapay(now=None):
    """Unpaid invoices inside the pay window, including those with no receipt photo yet.

    The response fields stay the ones ViraPay already reads.
    """
    items = []
    for order in viracard.payable_orders(now):
        created = float(order.get("created") or 0)
        expires = float(order.get("expires") or (created + viracard.PAY_WINDOW))
        amount = int(order.get("amount") or 0)
        items.append({
            "id": int(order["id"]),
            "amount": amount,
            "rial": amount * 10,
            "created": int(created),
            "expires": int(expires),
            "card_last4": str(order.get("card_last4") or ""),
            "kind": str(order.get("kind") or ""),
            "plan": str(order.get("plan_title") or ""),
        })
    return items


def _orders_auth_ok(request: Request) -> bool:
    import hmac
    token = str(db.get("viracard_token") or "").strip()
    auth = request.headers.get("authorization", "")
    return bool(token) and auth.startswith("Bearer ") and hmac.compare_digest(auth[7:].strip(), token)


def _restore_unapproved(oid, before):
    target = "review" if int((before or {}).get("receipt") or 0) else "pending"
    db.q(
        "UPDATE orders SET status=?, updated=? WHERE id=? AND status='processing'",
        (target, time.time(), oid),
    )
    return target


def finish_approval(oid):
    """Run orders.approve. If it does not approve, do not leave the invoice in processing."""
    fresh = db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True)
    if not fresh or fresh.get("status") not in ("pending", "review"):
        return bool(fresh and fresh.get("status") == "done")
    if not int(fresh.get("receipt") or 0):
        if fresh.get("status") == "pending":
            db.q("UPDATE orders SET status='review', updated=? WHERE id=? AND status='pending'", (time.time(), oid))
        return True
    db.q(
        "UPDATE orders SET status='processing', updated=? WHERE id=? AND status IN ('pending','review')",
        (time.time(), oid),
    )
    msg = ""
    try:
        msg = ordmod.approve(oid) or ""
    except Exception:
        log.exception("viracard approve raised for order %s", oid)
        _restore_unapproved(oid, fresh)
        return False
    after = db.q("SELECT status FROM orders WHERE id=?", (oid,), one=True) or {}
    if after.get("status") == "done":
        return True
    if after.get("status") == "processing":
        target = _restore_unapproved(oid, fresh)
        log.warning("viracard approve did not approve order %s (%s); status returned to %s", oid, msg, target)
        return False
    log.warning("viracard approve left order %s as %s (%s)", oid, after.get("status"), msg)
    return False


def _remember_payer(oid, deposit_row):
    payer = viracard._last4((deposit_row or {}).get("payer_last4"))
    if not payer:
        return
    db.q(
        "UPDATE orders SET payer_last4=? WHERE id=? AND (payer_last4 IS NULL OR payer_last4='')",
        (payer, oid),
    )


def settle_matched(order, deposit_row=None):
    """Bind a matched deposit to one invoice, then build the account once a receipt is in."""
    oid = order["id"]
    if deposit_row is not None and not ordmod.claim_saved_deposit(deposit_row["id"], oid):
        log.warning("viracard deposit %s already bound; skipped order %s", deposit_row.get("id"), oid)
        return False
    if deposit_row is not None:
        _remember_payer(oid, deposit_row)
    fresh = db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True) or order
    if fresh.get("status") not in ("pending", "review"):
        return False
    if not int(fresh.get("receipt") or 0):
        db.q("UPDATE orders SET status='review', updated=? WHERE id=? AND status='pending'", (time.time(), oid))
        return True
    finish_approval(oid)
    return True


def _candidate_orders(now=None):
    bound = viracard.bound_order_ids()
    return [order for order in viracard.payable_orders(now) if int(order["id"]) not in bound]


def settle_saved_payment(order):
    """After a receipt arrives, bind one saved deposit to this invoice and try to approve it.

    The deposit is marked consumed so it cannot confirm a second order. If several
    invoices still fit, the deposit stays unconsumed.
    """
    if not order or order.get("status") not in ("pending", "review"):
        return False
    fresh = db.q("SELECT * FROM orders WHERE id=?", (order["id"],), one=True) or order
    if fresh.get("status") not in ("pending", "review"):
        return False
    if not int(fresh.get("receipt") or 0):
        return False
    viracard.backfill_deposits_from_events()
    if int(fresh["id"]) in viracard.bound_order_ids():
        return finish_approval(fresh["id"]) if fresh.get("status") == "review" else False
    candidates = _candidate_orders()
    if not any(int(item["id"]) == int(fresh["id"]) for item in candidates):
        candidates.insert(0, fresh)
    for dep in viracard.unconsumed_deposits():
        result = viracard.match_deposit(viracard.deposit_for_match(dep), candidates)
        if result["status"] == "matched" and result.get("order") and int(result["order"]["id"]) == int(fresh["id"]):
            return settle_matched(fresh, dep)
    if fresh.get("status") == "review":
        return finish_approval(fresh["id"])
    return False


def _apply_hook_result(result, deposit_row):
    if deposit_row is not None:
        viracard.set_deposit_result(deposit_row["id"], result["status"])
    if result["status"] != "matched" or not result.get("order") or deposit_row is None:
        return result
    if settle_matched(result["order"], deposit_row):
        return result
    rebound = viracard.deposit_by_id(deposit_row["id"])
    if rebound and int(rebound.get("order_id") or 0) == int(result["order"]["id"]):
        return result
    viracard.set_deposit_result(deposit_row["id"], "ambiguous")
    return {"status": "ambiguous", "order": None, "orders": [], "reason": "واریز قبلاً به فاکتور دیگری بسته شده است."}


def register(app):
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

        event_id = headers.get("x-virapay-id", "")
        deposit = {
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

        viracard.backfill_deposits_from_events()
        saved = viracard.remember_deposit(deposit, event_id)
        if event_id:
            db.q("INSERT OR IGNORE INTO viracard_events(event_id,kind,payload,created) VALUES(?,?,?,?)",
                 (event_id, "payment", raw[:2000], time.time()))
        if saved and int(saved.get("consumed") or 0):
            return JSONResponse(viracard.webhook_result(saved.get("result") or "matched", saved.get("order_id")))

        orders = _candidate_orders()
        result = viracard.match_deposit(deposit, orders)
        result = _apply_hook_result(result, saved)
        matched = result.get("order") or {}
        return JSONResponse(viracard.webhook_result(result["status"], matched.get("id")))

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
        sms_key = "sms-" + parsed["nonce"] + str(parsed["ts"])
        deposit = {
            "sms_id": sms_key,
            "rial": parsed["rial"],
            "occurred_at": parsed["ts"],
            "received_at": time.time(),
            "tracking": "",
            "sms_card_last4": parsed["last4"],
            "sms_account_last4": "",
            "payer_last4": "",
            "has_receipt": False,
        }
        saved = viracard.remember_deposit(deposit, sms_key)
        db.q("INSERT OR IGNORE INTO viracard_events(event_id,kind,payload,created) VALUES(?,?,?,?)",
             (sms_key, "sms", json.dumps(deposit, ensure_ascii=False)[:500], time.time()))
        if saved and int(saved.get("consumed") or 0):
            return {"ok": True, "status": saved.get("result") or "matched"}
        orders = _candidate_orders()
        result = viracard.match_deposit(deposit, orders)
        result = _apply_hook_result(result, saved)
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
