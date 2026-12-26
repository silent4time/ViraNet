"""Pay time, receipt grace time and automatic cancel."""
import os
import tempfile
import time
import unittest

os.environ["VIRANET_DATA_DIR"] = tempfile.mkdtemp(prefix="viranet-timer-")
os.environ.setdefault("VIRANET_COOKIE_INSECURE", "1")

from fastapi.testclient import TestClient
from app import bot, db, main, orders

sent = []
bot.start = lambda: None
bot.notify_rejected = lambda o, reason="": sent.append(reason)
bot.ask_admin = lambda o: True


class PayTimerTests(unittest.TestCase):
    def setUp(self):
        db.init()
        sent.clear()

    def order(self, age, receipt=0, status="pending"):
        now = time.time()
        return db.q(
            "INSERT INTO orders(token,kind,plan_id,plan_title,amount,status,created,updated,expires,receipt) "
            "VALUES('t','new',1,'p',1000,?,?,?,?,?)",
            (status, now - age, now - age, now - age + orders.PAY_SECONDS, receipt))

    def get(self, oid):
        return TestClient(main.app).get(f"/api/orders/{oid}?token=t").json()

    def test_timers(self):
        v = self.get(self.order(60))
        self.assertTrue(1700 < v["pay_left"] <= 1740)
        self.assertEqual(v["grace_left"], 300)
        v = self.get(self.order(1900))
        self.assertEqual(v["pay_left"], 0)
        self.assertTrue(190 <= v["grace_left"] <= 200)

    def test_cancel_after_grace(self):
        oid = self.order(2101)
        self.assertEqual(self.get(oid)["status"], "cancelled")
        self.get(oid)
        self.assertEqual(len(sent), 1)

    def test_sweeper_cancels(self):
        oid = self.order(2101)
        bot.sweep_deadlines()
        self.assertEqual(db.q("SELECT status FROM orders WHERE id=?", (oid,), one=True)["status"], "cancelled")

    def test_receipt_or_payment_is_never_cancelled(self):
        for oid in (self.order(2101, receipt=1), self.order(2101, status="review")):
            bot.sweep_deadlines()
            self.assertNotEqual(self.get(oid)["status"], "cancelled")

    def test_upload_refused_after_cancel(self):
        oid = self.order(2101)
        r = TestClient(main.app).post(f"/api/orders/{oid}/receipt?token=t", content=b"\x89PNG\r\n\x1a\nx")
        self.assertEqual(r.status_code, 409)

    def test_customer_cancel(self):
        client = TestClient(main.app)
        oid = self.order(60)
        self.assertEqual(client.post(f"/api/orders/{oid}/cancel?token=x").status_code, 404)
        self.assertEqual(client.post(f"/api/orders/{oid}/cancel?token=t").status_code, 200)
        self.assertEqual(self.get(oid)["status"], "cancelled")
        paid = self.order(60, receipt=1)
        self.assertEqual(client.post(f"/api/orders/{paid}/cancel?token=t").status_code, 409)

    def test_reject_only_once(self):
        oid = self.order(60)
        self.assertTrue(main.orders.reject(oid))
        self.assertFalse(main.orders.reject(oid))
        self.assertEqual(self.get(oid)["status"], "rejected")


if __name__ == "__main__":
    unittest.main()
