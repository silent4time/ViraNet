"""Comprehensive tests for ViraNet v1.0.0:
- ViraPay 2.5.3+ webhook (ping with features:["inquiry"], HMAC-SHA256, auto-settle without receipt)
- Read-only /api/viracard/inquiry (yes/no/ambiguous + 503 busy lock)
- unique_direction="subtract" (never raises price) and unique_amount flag
- Strict 10x rial matching & one deposit never settling two invoices
- Third-party partner support via X-ViraNet-Partner
- Discount codes (coupons): admin CRUD, preview API, order creation & ViraPay matching
- PR #23 sidebar wallet balance API
"""
import hashlib
import hmac
import json
import os
import tempfile
import threading
import time
import unittest
from unittest import mock

os.environ["VIRANET_DATA_DIR"] = tempfile.mkdtemp(prefix="viranet-v1-")
os.environ.setdefault("VIRANET_COOKIE_INSECURE", "1")
os.environ["VIRANET_ORDERS_ENABLED"] = "1"
os.environ["VIRANET_PARTNER_TOKENS"] = "carunit:partner-secret-carunit-1234"

from fastapi.testclient import TestClient
from app import bot, coupons, db, gateway, main, orders, viracard, viracard_routes

_notify_order = bot.notify_order
bot.start = lambda: None
bot.notify_order = lambda o: None


def _sign(token: str, raw_body: str, event_id: str = "evt-1", ts: int | None = None) -> dict:
    ts_str = str(int(ts if ts is not None else time.time()))
    sig = "sha256=" + hmac.new(
        token.encode(), f"{ts_str}.{event_id}.{raw_body}".encode(), hashlib.sha256
    ).hexdigest()
    return {
        "Authorization": f"Bearer {token}",
        "X-ViraPay-Timestamp": ts_str,
        "X-ViraPay-Id": event_id,
        "X-ViraPay-Signature": sig,
        "Content-Type": "application/json",
    }


class V1FeatureTests(unittest.TestCase):
    def setUp(self):
        db.init()
        viracard.ensure_tables()
        coupons.ensure_table()
        db.q("DELETE FROM orders")
        db.q("DELETE FROM coupons")
        db.q("DELETE FROM viracard_events")
        db.q("DELETE FROM viracard_deposits")
        db.q("DELETE FROM viracard_cards")
        db.q("DELETE FROM plans")
        db.q("INSERT INTO plans(id,title,price_toman,product,kind,enabled,sort) VALUES(1,'یک ماهه',150000,'19','both',1,1)")
        db.q("INSERT INTO plans(id,title,price_toman,product,kind,enabled,sort) VALUES(2,'سه ماهه',400000,'20','both',1,2)")
        viracard.save_card("6037991122223333", "نصراله ولی‌زاده", "ملی")
        self.token = "virapay-webhook-token-1234567890"
        db.put("viracard_token", self.token)
        db.put("viracard_unique_amount", "0")
        db.put("viracard_unique_direction", "subtract")
        db.put("orders_enabled", "1")
        self.c = TestClient(main.app)
        mock.patch.object(gateway, "orders_ready", return_value=False).start()
        self.addCleanup(mock.patch.stopall)

    def test_virapay_ping_advertises_inquiry_feature(self):
        raw = json.dumps({"event": "ping"})
        r = self.c.post("/api/viracard/hook", content=raw, headers=_sign(self.token, raw, "ping-1"))
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["features"], ["inquiry"])

    def test_virapay_ping_syncs_unique_amount_and_keeps_subtract(self):
        raw = json.dumps({"event": "ping", "source": "virapay", "amount_mode": "unique"})
        r = self.c.post("/api/viracard/hook", content=raw, headers=_sign(self.token, raw, "ping-unique"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(db.get("viracard_unique_amount"), "1")
        self.assertEqual(db.get("viracard_unique_direction"), "subtract")
        order = self.c.post("/api/orders", json={"kind": "new", "plan_id": 1, "client": "viranet-web"})
        self.assertEqual(order.status_code, 200, order.text)
        body = order.json()
        self.assertTrue(body["unique_amount"])
        self.assertLess(body["rial"], 150000 * 10)
        self.assertGreater(body["rial"], 150000 * 10 - 1000)

        raw_fixed = json.dumps({"event": "ping", "amount_mode": "fixed"})
        r2 = self.c.post("/api/viracard/hook", content=raw_fixed, headers=_sign(self.token, raw_fixed, "ping-fixed"))
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(db.get("viracard_unique_amount"), "0")
        order2 = self.c.post("/api/orders", json={"kind": "new", "plan_id": 1, "client": "viranet-web"})
        self.assertEqual(order2.status_code, 200, order2.text)
        self.assertEqual(order2.json()["rial"], 150000 * 10)

    def test_unique_direction_subtract_never_raises_price(self):
        db.put("viracard_unique_amount", "1")
        db.put("viracard_unique_direction", "subtract")
        r = self.c.post("/api/orders", json={"kind": "new", "plan_id": 1, "client": "viranet-android"})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertTrue(body["unique_amount"])
        self.assertEqual(body["unique_direction"], "subtract")
        self.assertLess(body["rial"], 150000 * 10)
        self.assertGreater(body["rial"], 150000 * 10 - 1000)
        self.assertEqual(body["card"], "6037991122223333")
        self.assertTrue(body["status_url"].startswith("/api/orders/"))
        self.assertGreater(body["expires"], int(time.time()))

    def test_fixed_amount_sets_unique_amount_false(self):
        db.put("viracard_unique_amount", "0")
        r = self.c.post("/api/orders", json={"kind": "new", "plan_id": 1, "client": "viranet-windows"})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertFalse(body["unique_amount"])
        self.assertEqual(body["rial"], 150000 * 10)

    def test_inquiry_is_read_only_and_returns_busy_when_locked(self):
        o = orders.create("new", 1, "", "", "3333", "card", 150000, "viranet-web")
        rial = viracard.order_expected_rial(o)

        # Match -> yes, strictly read-only
        raw_yes = json.dumps({"rial": rial, "occurred_at": int(time.time()), "sms_id": "sms-inq-1"})
        r_yes = self.c.post("/api/viracard/inquiry", content=raw_yes, headers=_sign(self.token, raw_yes, "inq-1"))
        self.assertEqual(r_yes.status_code, 200)
        self.assertEqual(r_yes.json(), {"ok": True, "match": "yes"})

        # Verify read-only: order still pending, no deposit/event saved
        fresh = db.q("SELECT status FROM orders WHERE id=?", (o["id"],), one=True)
        self.assertEqual(fresh["status"], "pending")
        self.assertEqual(db.q("SELECT COUNT(*) n FROM viracard_deposits", one=True)["n"], 0)
        self.assertEqual(db.q("SELECT COUNT(*) n FROM viracard_events", one=True)["n"], 0)

        # 1/10th toman amount must NOT match -> no
        raw_no = json.dumps({"rial": 150000, "occurred_at": int(time.time())})
        r_no = self.c.post("/api/viracard/inquiry", content=raw_no, headers=_sign(self.token, raw_no, "inq-2"))
        self.assertEqual(r_no.status_code, 200)
        self.assertEqual(r_no.json(), {"ok": True, "match": "no"})

        # Second identical open order -> ambiguous
        orders.create("new", 1, "", "", "3333", "card", 150000, "viranet-web")
        r_amb = self.c.post("/api/viracard/inquiry", content=raw_yes, headers=_sign(self.token, raw_yes, "inq-3"))
        self.assertEqual(r_amb.status_code, 200)
        self.assertEqual(r_amb.json(), {"ok": True, "match": "ambiguous"})

        # Busy lock -> 503 {"ok": False, "error": "busy"}
        acquired = viracard_routes._MATCH_LOCK.acquire(blocking=False)
        self.assertTrue(acquired)
        try:
            r_busy = self.c.post("/api/viracard/inquiry", content=raw_yes, headers=_sign(self.token, raw_yes, "inq-4"))
            self.assertEqual(r_busy.status_code, 503)
            self.assertEqual(r_busy.json(), {"ok": False, "error": "busy"})
        finally:
            viracard_routes._MATCH_LOCK.release()

    def test_hook_auto_settles_without_receipt_and_one_sms_never_settles_two_orders(self):
        o1 = orders.create("new", 1, "", "", "3333", "card", 150000, "viranet-android")
        rial = viracard.order_expected_rial(o1)
        with mock.patch.object(gateway, "create", return_value={"ok": True, "username": "u100", "password": "p1", "expire_at_jalali": "1405-10-20"}):
            raw = json.dumps({"event": "payment", "sms_id": "sms-auto-1", "rial": rial, "occurred_at": int(time.time()), "card_last4": "3333"})
            r = self.c.post("/api/viracard/hook", content=raw, headers=_sign(self.token, raw, "pay-1"))
            self.assertEqual(r.status_code, 200)
            body = r.json()
            self.assertEqual(body["result"], "paid")
            self.assertEqual(body["order_id"], o1["id"])
            self.assertEqual(body["client"], "viranet-android")
            # Wait briefly for background _finish_order thread
            for _ in range(30):
                st = db.q("SELECT status FROM orders WHERE id=?", (o1["id"],), one=True)["status"]
                if st == "done":
                    break
                time.sleep(0.05)
            self.assertEqual(st, "done")

            # Create a second order with same amount; replaying same sms_id must NOT settle o2
            o2 = orders.create("new", 1, "", "", "3333", "card", 150000, "viranet-android")
            r2 = self.c.post("/api/viracard/hook", content=raw, headers=_sign(self.token, raw, "pay-2"))
            self.assertEqual(r2.status_code, 200)
            self.assertEqual(r2.json()["order_id"], o1["id"])
            self.assertEqual(db.q("SELECT status FROM orders WHERE id=?", (o2["id"],), one=True)["status"], "pending")

    def test_partner_header_for_third_party_site(self):
        r = self.c.post(
            "/api/orders",
            json={"kind": "new", "plan_id": 1},
            headers={"X-ViraNet-Partner": "partner-secret-carunit-1234"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["client"], "partner-carunit")

        bad = self.c.post(
            "/api/orders",
            json={"kind": "new", "plan_id": 1},
            headers={"X-ViraNet-Partner": "wrong-token"},
        )
        self.assertEqual(bad.status_code, 401)

    def test_coupons_preview_order_consumption_and_virapay_match(self):
        coupons.save_coupon("OFF20", kind="percent", value=20, max_uses=1, order_kind="new")
        coupons.save_coupon("FLAT30K", kind="amount", value=30000, max_uses=0)
        coupons.save_coupon("EXPIRED", kind="percent", value=50, expires_at=time.time() - 60)

        # Preview percent
        p1 = self.c.post("/api/coupon/preview", json={"code": "off20", "plan_id": 1, "kind": "new"})
        self.assertEqual(p1.status_code, 200)
        b1 = p1.json()
        self.assertTrue(b1["ok"])
        self.assertEqual(b1["base_toman"], 150000)
        self.assertEqual(b1["discount_toman"], 30000)
        self.assertEqual(b1["final_toman"], 120000)

        # Expired rejected
        p_exp = self.c.post("/api/coupon/preview", json={"code": "EXPIRED", "plan_id": 1, "kind": "new"})
        self.assertFalse(p_exp.json()["ok"])

        # Order with OFF20 -> discounted final amount 120,000 toman = 1,200,000 rial
        r = self.c.post("/api/orders", json={"kind": "new", "plan_id": 1, "coupon_code": "OFF20", "client": "viranet-web"})
        self.assertEqual(r.status_code, 200, r.text)
        ob = r.json()
        self.assertEqual(ob["base_amount"], 150000)
        self.assertEqual(ob["discount_toman"], 30000)
        self.assertEqual(ob["amount"], 120000)
        self.assertEqual(ob["rial"], 1200000)
        self.assertEqual(ob["coupon_code"], "OFF20")

        # Inquiry matches discounted rial (1,200,000), not base rial (1,500,000)
        raw_disc = json.dumps({"rial": 1200000, "occurred_at": int(time.time())})
        inq = self.c.post("/api/viracard/inquiry", content=raw_disc, headers=_sign(self.token, raw_disc, "inq-c1"))
        self.assertEqual(inq.json()["match"], "yes")

        # Max uses (1) exhausted on second use
        r2 = self.c.post("/api/orders", json={"kind": "new", "plan_id": 1, "coupon_code": "OFF20"})
        self.assertEqual(r2.status_code, 400)

        # Amount coupon FLAT30K works on plan 2 (400k -> 370k)
        r3 = self.c.post("/api/orders", json={"kind": "new", "plan_id": 2, "coupon_code": "FLAT30K"})
        self.assertEqual(r3.status_code, 200)
        self.assertEqual(r3.json()["amount"], 370000)
        self.assertEqual(r3.json()["rial"], 3700000)


class PaymentNoticeTests(unittest.TestCase):
    def setUp(self):
        db.init()
        if not db.q("SELECT id FROM plans WHERE id=1", one=True):
            db.q("INSERT INTO plans(id,title,price_toman,product,kind,enabled,sort) VALUES(1,'یک ماهه',150000,'19','both',1,1)")
        db.put("orders_enabled", "1")
        db.put("tg_bot_token", "123:token")
        db.put("tg_chat_id", "111")
        db.put("tg_channel_id", "-100999")
        db.put("bale_channel_id", "-100888")
        db.put("deadline_sweep_ready", "1")
        self.sent = []
        self.ready = mock.patch.object(gateway, "orders_ready", return_value=False)
        self.ready.start()
        self.patch = mock.patch.object(bot, "call_ep", side_effect=self._send)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.ready.stop()
        for key in ("tg_bot_token", "tg_chat_id", "bale_bot_token", "bale_chat_id",
                    "bot_token", "admin_chat_id", "tg_channel_id", "bale_channel_id"):
            db.put(key, "")

    def _send(self, ep, method, **data):
        self.sent.append({
            "chat": str(ep["chat"]),
            "method": method,
            "text": data.get("text") or "",
            "markup": data.get("reply_markup"),
            "message_id": data.get("message_id"),
        })
        return {"ok": True, "result": {"message_id": 7}}

    def _paid(self):
        return [item for item in self.sent if item["text"].startswith("سفارش تأیید شد")]

    def test_confirmed_renewal_reaches_the_bot_once(self):
        made = orders.create("renew", 1, "ali", "", "2222", amount=180000)
        with mock.patch.object(gateway, "renew", return_value={
            "ok": True, "username": "ali", "expire_at_jalali": "1405/03/03",
        }):
            orders.approve(made["id"])
        paid = self._paid()
        self.assertEqual([item["chat"] for item in paid], ["111"])
        self.assertNotIn("-100999", [item["chat"] for item in self.sent])
        self.assertIn("تمدید اکانت ali", paid[0]["text"])
        self.assertIn("نام کاربری: ali", paid[0]["text"])
        self.assertIn("1405/03/03", paid[0]["text"])
        self.assertEqual(db.q("SELECT paid_notified FROM orders WHERE id=?", (made["id"],), one=True)["paid_notified"], 1)
        with mock.patch.object(gateway, "renew", return_value={"ok": True, "username": "ali"}):
            orders.approve(made["id"])
        self.assertEqual(len(self._paid()), 1)

    def test_registered_order_tells_the_bot_and_ignores_a_saved_channel(self):
        made = orders.create("renew", 1, "ali", "", "2222", amount=180000)
        _notify_order(made)
        notes = [item for item in self.sent if item["text"].startswith("سفارش ثبت شد")]
        self.assertEqual([item["chat"] for item in notes], ["111"])
        self.assertIn("منتظر پیامک واریز هستیم.", notes[0]["text"])
        self.assertIsNone(notes[0]["markup"])

    def test_a_recent_missed_confirmation_is_sent_once_and_old_ones_stay_quiet(self):
        db.put("paid_notice_ready", "")
        db.q("UPDATE orders SET paid_notified=1 WHERE status='done'")
        recent = orders.create("renew", 1, "sara", "", "2222", amount=90000)
        old = orders.create("renew", 1, "old", "", "2222", amount=90000)
        db.q(
            "UPDATE orders SET status='done', paid_notified=0, completed_at=?, result=? WHERE id=?",
            (time.time() - 3600, json.dumps({"expire_at_jalali": "1405/05/05"}), recent["id"]),
        )
        db.q(
            "UPDATE orders SET status='done', paid_notified=0, completed_at=? WHERE id=?",
            (time.time() - 5 * 3600, old["id"]),
        )
        bot.catch_up_paid()
        paid = self._paid()
        self.assertEqual([item["chat"] for item in paid], ["111"])
        self.assertIn("تمدید اکانت sara", paid[0]["text"])
        self.assertNotIn("تمدید اکانت old", paid[0]["text"])
        self.assertEqual(db.q("SELECT paid_notified FROM orders WHERE id=?", (recent["id"],), one=True)["paid_notified"], 1)
        self.assertEqual(db.q("SELECT paid_notified FROM orders WHERE id=?", (old["id"],), one=True)["paid_notified"], 1)
        self.sent.clear()
        bot.catch_up_paid()
        self.assertEqual(self._paid(), [])

    def test_sms_window_asks_once_and_does_not_expire(self):
        db.put("deadline_sweep_ready", "")
        old = orders.create("renew", 1, "old", "", "2222", amount=1000)
        recent = orders.create("renew", 1, "new", "", "2222", amount=1000)
        rejected = orders.create("new", 1, "", "", "2222", amount=1000)
        orders._set(old["id"], expires=time.time() - 8 * 24 * 3600)
        orders._set(recent["id"], expires=time.time() - 60)
        orders._set(rejected["id"], status="rejected", error="دستی", expires=time.time() - 30)
        bot.sweep_deadlines()
        notes = [item for item in self.sent if item["text"].startswith("مهلت رسیدن پیامک تمام شد")]
        self.assertEqual([item["chat"] for item in notes], ["111"])
        self.assertIn("تمدید اکانت new", notes[0]["text"])
        self.assertNotIn("تمدید اکانت old", notes[0]["text"])
        labels = [btn["text"] for row in notes[0]["markup"]["inline_keyboard"] for btn in row]
        self.assertEqual(labels, ["تایید سفارش", "رد سفارش"])
        data = [btn["callback_data"] for row in notes[0]["markup"]["inline_keyboard"] for btn in row]
        self.assertEqual(data, [f"ok:{recent['id']}", f"no:{recent['id']}"])
        self.assertEqual(db.q("SELECT status FROM orders WHERE id=?", (recent["id"],), one=True)["status"], "pending")
        self.assertEqual(db.q("SELECT deadline_alerted FROM orders WHERE id=?", (old["id"],), one=True)["deadline_alerted"], 1)
        self.sent.clear()
        bot.sweep_deadlines()
        self.assertEqual(self.sent, [])

    def test_a_payment_still_finishing_waits_then_asks(self):
        made = orders.create("renew", 1, "ali", "", "2222", amount=1000)
        orders._set(made["id"], status="processing", expires=time.time() - 30)
        bot.sweep_deadlines()
        self.assertEqual(self.sent, [])
        orders._set(made["id"], expires=time.time() - 400)
        bot.sweep_deadlines()
        notes = [item for item in self.sent if "مهلت رسیدن پیامک تمام شد" in item["text"]]
        self.assertEqual(len(notes), 1)
        self.assertEqual(db.q("SELECT status FROM orders WHERE id=?", (made["id"],), one=True)["status"], "processing")

    def test_confirm_button_deletes_the_ask_and_posts_the_result(self):
        made = orders.create("renew", 1, "ali", "", "2222", amount=180000)
        ep = {"platform": "telegram", "token": "123:token", "chat": "111"}
        with mock.patch.object(gateway, "renew", return_value={
            "ok": True, "username": "ali", "expire_at_jalali": "1405/03/03",
        }):
            bot._handle(ep, {
                "id": "cb1",
                "data": f"ok:{made['id']}",
                "message": {"message_id": 42, "chat": {"id": 111}},
            })
        self.assertTrue(any(item["method"] == "deleteMessage" and item["message_id"] == 42 for item in self.sent))
        paid = [item for item in self._paid() if item["method"] == "sendMessage"]
        self.assertEqual(len(paid), 1)
        self.assertFalse(any(item["text"].startswith("تأیید سفارش انجام نشد") for item in self.sent))

    def test_reject_button_deletes_the_ask_and_posts_the_result(self):
        made = orders.create("renew", 1, "ali", "", "2222", amount=180000)
        ep = {"platform": "telegram", "token": "123:token", "chat": "111"}
        bot._handle(ep, {
            "id": "cb2",
            "data": f"no:{made['id']}",
            "message": {"message_id": 43, "chat": {"id": 111}},
        })
        self.assertTrue(any(item["method"] == "deleteMessage" and item["message_id"] == 43 for item in self.sent))
        rejected = [item for item in self.sent if item["method"] == "sendMessage" and item["text"].startswith("سفارش رد شد")]
        self.assertEqual([item["chat"] for item in rejected], ["111"])
        self.assertEqual(db.q("SELECT status FROM orders WHERE id=?", (made["id"],), one=True)["status"], "rejected")

    def test_settings_page_has_no_channel_field(self):
        from pathlib import Path
        page = Path(main.__file__).resolve().parent.joinpath("templates", "settings.html").read_text(encoding="utf-8")
        self.assertNotIn('name="tg_channel_id"', page)
        self.assertNotIn('name="bale_channel_id"', page)
        self.assertNotIn("شناسه کانال", page)
        self.assertFalse(hasattr(main, "_clean_channel_id"))


if __name__ == "__main__":
    unittest.main()
