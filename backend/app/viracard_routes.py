"""ViraCard webhook and admin routes for ViraNet.

To enable, add to main.py after other imports:
    from . import viracard_routes
    viracard_routes.register(app)

The webhook is public (signature-verified). Admin routes require existing session.
"""
import json, time
from fastapi import Request
from fastapi.responses import JSONResponse

from . import db, viracard, jalali


def register(app):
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

        # Auto-approve if matched and no receipt
        if result["status"] == "matched" and result.get("order"):
            oid = result["order"]["id"]
            # Call existing approve logic if available
            try:
                from . import orders as ordmod
                ordmod.approve(oid)
            except Exception:
                db.q("UPDATE orders SET status='done', updated=? WHERE id=?", (time.time(), oid))

        return JSONResponse(viracard.webhook_result(result["status"], result.get("order", {}).get("id")))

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
        return {"ok": True, "events": events}

    @app.get("/admin/viracard/update")
    async def admin_update_check(request: Request):
        """Check for ViraCard updates from GitHub."""
        if not request.session.get("admin"):
            return JSONResponse({"ok": False, "error": "auth"}, status_code=403)
        from . import viracard_update
        return viracard_update.check_update()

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
