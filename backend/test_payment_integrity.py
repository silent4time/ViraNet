"""Synthetic payment regressions; no production calls or user records."""
import hashlib
import hmac
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

os.environ["VIRANET_DATA_DIR"] = tempfile.mkdtemp(prefix="viranet-integrity-")
os.environ["VIRANET_COOKIE_INSECURE"] = "1"
os.environ["VIRANET_ORDERS_ENABLED"] = "1"
from fastapi.testclient import TestClient
from app import bot, db, gateway, main, orders, viracard, viracard_routes


class IntegrityTests(unittest.TestCase):
    def setUp(self):
        db.init()
        viracard.ensure_tables()
        for table in ("orders", "bot_notices", "viracard_deposits", "viracard_cards"):
            db.q("DELETE FROM " + table)
        db.put("tg_bot_token", "test-token")
        db.put("tg_chat_id", "123")
        db.put("bale_bot_token", "")
        db.put("bale_chat_id", "")
        db.put("deadline_sweep_ready", "1")
        db.put("paid_notice_ready", "1")
        db.put("viracard_unique_amount", "0")
        self.token = "synthetic-test-token-123456"
        db.put("viracard_token", self.token)
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(gateway, "orders_ready", return_value=False).start()
        self.sends = mock.patch.object(bot, "call_ep", return_value={"ok": True, "result": {"message_id": 7}}).start()
        self.client = TestClient(main.app)

    def invoice(self, amount=400000, card="1234", unique=False):
        return orders.create("renew", 1, "synthetic-user", "", card, amount=amount, unique_amount=unique)

    def signed(self, path, data, eid="synthetic-event"):
        raw = json.dumps(data)
        ts = str(int(time.time()))
        auth = "sha256=" + hmac.new(self.token.encode(), f"{ts}.{eid}.{raw}".encode(), hashlib.sha256).hexdigest()
        headers = {"Authorization": "Bearer " + self.token, "X-ViraPay-Timestamp": ts,
                   "X-ViraPay-Id": eid, "X-ViraPay-Signature": auth}
        return self.client.post(path, content=raw, headers=headers)

    def test_timeout_notice_concurrent_sweeps(self):
        o = self.invoice()
        orders._set(o["id"], expires=time.time()-30)
        def send(*args, **kwargs):
            time.sleep(.05)
            return {"ok": True, "result": {"message_id": 1}}
        self.sends.side_effect = send
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(lambda _: bot.sweep_deadlines(), range(8)))
        self.assertEqual(self.sends.call_count, 1)
        bot.sweep_deadlines()
        self.assertEqual(self.sends.call_count, 1)

    def test_two_separate_workers_share_durable_claim(self):
        o = self.invoice()
        dest = os.path.join(os.environ["VIRANET_DATA_DIR"], "wire.log")
        script = """
import sys,time
from app import bot,db
o=db.q("SELECT * FROM orders WHERE id=?", (int(sys.argv[1]),), one=True)
def fake(*args, **kwargs):
    with open(sys.argv[2], "a") as f:
        f.write("sent" + chr(10))
    time.sleep(.1)
    return {"ok":True}
bot.call_ep=fake
bot.ask_admin(o)
"""
        workers = [subprocess.Popen([sys.executable, "-c", script, str(o["id"]), dest]) for _ in range(2)]
        for worker in workers:
            self.assertEqual(worker.wait(timeout=15), 0)
        with open(dest) as f:
            self.assertEqual(f.readlines(), ["sent\n"])

    def test_paid_and_registered_concurrent(self):
        o = self.invoice()
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(lambda _: bot.notify_order(o), range(8)))
        self.assertEqual(self.sends.call_count, 1)
        orders._set(o["id"], status="done")
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(lambda _: bot.announce_paid(o), range(8)))
        self.assertEqual(self.sends.call_count, 2)

    def test_partial_failure_retries_only_missing_recipient(self):
        db.put("bale_bot_token", "test-bale")
        db.put("bale_chat_id", "456")
        o = self.invoice()
        self.sends.side_effect = [{"ok": True}, {"ok": False}, {"ok": True}]
        self.assertFalse(bot.ask_admin(o))
        self.assertTrue(bot.ask_admin(o))
        self.assertTrue(bot.ask_admin(o))
        self.assertEqual([c.args[0]["platform"] for c in self.sends.call_args_list],
                         ["telegram", "bale", "bale"])

    def test_uncertain_transport_never_automatically_resends(self):
        o = self.invoice()
        self.sends.return_value = None
        bot.ask_admin(o)
        bot.ask_admin(o)
        self.assertEqual(self.sends.call_count, 1)
        self.assertEqual(db.q("SELECT state FROM bot_notices WHERE order_id=?", (o["id"],), one=True)["state"], "uncertain")

    def test_receipt_photo_duplicate(self):
        o = self.invoice()
        response = mock.Mock()
        response.json.return_value = {"ok": True}
        with mock.patch.object(bot.httpx, "post", return_value=response) as post:
            self.assertTrue(bot.notify_receipt(o,b"photo","image/png")[0])
            self.assertTrue(bot.notify_receipt(o,b"photo","image/png")[0])
        self.assertEqual(post.call_count, 1)

    def test_exact_amount_shared_with_dashboard(self):
        o = self.invoice()
        db.q("UPDATE orders SET expected_rial=3999870 WHERE id=?", (o["id"],))
        o = db.q("SELECT * FROM orders WHERE id=?", (o["id"],), one=True)
        expected = "3,999,870 ریال (399,987 تومان)"
        self.assertIn(expected, bot._facts(o)[2])
        self.assertEqual(main._order_rows([o])[0]["payable"], expected)
        self.assertEqual(main._order_rows([o])[0]["username"], "synthetic-user")
        self.assertEqual(viracard.format_payable({"expected_rial":3999871}), "3,999,871 ریال (399,987.1 تومان)")

    def test_customer_cancel_concurrent_one_notice(self):
        o = self.invoice()
        target = f"/api/orders/{o['id']}/cancel?token={o['token']}"
        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(lambda _: TestClient(main.app).post(target).status_code, range(8)))
        self.assertEqual(results.count(200), 1)
        self.assertEqual(results.count(409), 7)
        self.assertEqual(self.sends.call_count, 1)

    def test_cardless_pol_account_payment_signed_webhook(self):
        o = self.invoice()
        payload = {"event":"payment","sms_id":"pol-1","rial":4000000,
                   "occurred_at":int(time.time()),"sms_account_last4":"9876"}
        inquiry = self.signed("/api/viracard/inquiry",payload)
        self.assertEqual(inquiry.json()["match"],"yes")
        with mock.patch.object(gateway,"renew",return_value={"ok":True,"username":"synthetic-user"}):
            r = self.signed("/api/viracard/hook",payload)
            self.assertEqual(r.json()["order_id"],o["id"])
            for _ in range(100):
                fresh = db.q("SELECT status,paid_notified FROM orders WHERE id=?", (o["id"],), one=True)
                if fresh["status"]=="done" and fresh["paid_notified"]:
                    break
                time.sleep(.02)
            self.assertEqual(db.q("SELECT status FROM orders WHERE id=?", (o["id"],), one=True)["status"],"done")

    def test_saved_deposit_cannot_bypass_ambiguity(self):
        a,b = self.invoice(),self.invoice(card="5678")
        d=viracard.remember_deposit({"sms_id":"amb","rial":4000000,"occurred_at":int(time.time()),"payer_last4":"5678"},"amb")
        self.assertFalse(viracard_routes.settle_saved_payment(a))
        self.assertFalse(viracard_routes.settle_saved_payment(b))
        self.assertEqual(db.q("SELECT consumed FROM viracard_deposits WHERE id=?", (d["id"],),one=True)["consumed"],0)

    def test_card_conflict_and_no_payer_card_fallback(self):
        a,b = self.invoice(),self.invoice(card="5678")
        dep = {"rial":4000000,"occurred_at":int(time.time()),"card_last4":"9999"}
        self.assertEqual(viracard.match_deposit(dep,[a,b])["status"],"none")
        dep.pop("card_last4"); dep["payer_last4"]="5678"
        self.assertEqual(viracard.match_deposit(dep,[a,b])["status"],"ambiguous")
        dep["card_last4"]="1234"
        self.assertEqual(viracard.match_deposit(dep,[a,b])["order"]["id"],a["id"])

    def test_inquiry_searches_all_candidates_not_last_50(self):
        self.invoice()
        for i in range(52):
            self.invoice(amount=500000)
        self.invoice()
        r=self.signed("/api/viracard/inquiry",{"rial":4000000,"occurred_at":int(time.time())})
        self.assertEqual(r.json()["match"],"ambiguous")

    def test_amount_mismatch_not_rounded(self):
        o=self.invoice()
        o["expected_rial"]=3999870
        self.assertEqual(viracard.match_deposit({"rial":4000000},[o])["status"],"none")
        self.assertEqual(viracard.match_deposit({"rial":3999870},[o])["status"],"matched")

    def test_duplicate_same_second_preserves_evidence(self):
        now=int(time.time())
        a=viracard.remember_deposit({"sms_id":"first","rial":4000000,"occurred_at":now},"evt1")
        replay=viracard.remember_deposit({"sms_id":"first","rial":4000000,"occurred_at":now},"evt2")
        b=viracard.remember_deposit({"sms_id":"other","rial":4000000,"occurred_at":now},"evt3")
        self.assertEqual(a["id"],replay["id"])
        self.assertNotEqual(a["id"],b["id"])
        self.assertEqual(b["result"],"collision")
        self.assertNotIn(b["id"],[d["id"] for d in viracard.unmatched_deposits()])

    def test_two_distinct_tracking_codes_same_second_not_conflated(self):
        now=int(time.time())
        a=viracard.remember_deposit({"sms_id":"first","rial":4000000,"occurred_at":now,"tracking":"abc"},"evt1")
        b=viracard.remember_deposit({"sms_id":"second","rial":4000000,"occurred_at":now,"tracking":"xyz"},"evt2")
        self.assertNotEqual(a["id"],b["id"])
        self.assertEqual(b["result"],"")

    def test_one_order_cannot_consume_two_deposits(self):
        o=self.invoice()
        a=viracard.remember_deposit({"sms_id":"a","rial":4000000,"occurred_at":int(time.time())},"a")
        b=viracard.remember_deposit({"sms_id":"b","rial":4000000,"occurred_at":int(time.time())+1},"b")
        with ThreadPoolExecutor(2) as pool:
            results=list(pool.map(lambda x:orders.claim_saved_deposit(x["id"],o["id"]),[a,b]))
        self.assertEqual(results.count(True),1)
        self.assertEqual(db.q("SELECT COUNT(*) n FROM viracard_deposits WHERE consumed=1",one=True)["n"],1)

    def test_unique_invoice_amounts_are_atomic(self):
        with ThreadPoolExecutor(16) as pool:
            invoices=list(pool.map(lambda _:self.invoice(unique=True),range(30)))
        amounts=[o["expected_rial"] for o in invoices]
        self.assertEqual(len(set(amounts)),30)
        self.assertTrue(all(a<4000000 and a>3999000 for a in amounts))


if __name__=="__main__":
    unittest.main()
