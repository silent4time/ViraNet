"""ViraPay card-to-card matching: rial is toman×10, same-price deposits stay until one invoice fits."""
import hashlib, hmac, json, os, time, unittest
from unittest import mock

os.environ.setdefault("VIRANET_COOKIE_INSECURE", "1")

from app import bot
bot.start = lambda: None

from fastapi.testclient import TestClient
from app import db, main, orders, viracard, viracard_routes

NOW = 1_700_000_000
TOKEN = "viracard-test-token"
AMOUNT = 975311


def _order(oid, amount=AMOUNT, created=None, **kw):
    row = {
        "id": oid,
        "amount": amount,
        "status": "pending",
        "created": NOW - 120 if created is None else created,
        "card_last4": "",
        "tracking": "",
        "receipt": 0,
        "username": "",
    }
    row.update(kw)
    return row


def _deposit(rial=None, payer="", dest="", when=None, tracking=""):
    return {
        "rial": AMOUNT * 10 if rial is None else rial,
        "occurred_at": NOW if when is None else when,
        "payer_last4": payer,
        "sms_card_last4": dest,
        "card_last4": dest,
        "tracking": tracking,
    }


class MatchDepositTests(unittest.TestCase):
    def test_rial_must_be_ten_times_toman(self):
        invoice = _order(1, amount=400000)
        same_number = viracard.match_deposit(_deposit(rial=400000), [invoice], now=NOW)
        self.assertEqual(same_number["status"], "none")
        scaled = viracard.match_deposit(_deposit(rial=4000000), [invoice], now=NOW)
        self.assertEqual(scaled["status"], "matched")
        self.assertEqual(scaled["order"]["id"], 1)

    def test_shop_last4_does_not_hide_the_only_invoice(self):
        invoice = _order(1, card_last4="1111")
        result = viracard.match_deposit(_deposit(dest="2222"), [invoice], now=NOW)
        self.assertEqual(result["status"], "matched")

    def test_shop_last4_picks_the_shown_card_when_several_match(self):
        rows = [_order(1, card_last4="1111"), _order(2, card_last4="2222", created=NOW - 60)]
        result = viracard.match_deposit(_deposit(dest="2222"), rows, now=NOW)
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["order"]["id"], 2)

    def test_same_price_without_payer_stays_ambiguous(self):
        rows = [_order(1, created=NOW - 200), _order(2, created=NOW - 30)]
        result = viracard.match_deposit(_deposit(), rows, now=NOW)
        self.assertEqual(result["status"], "ambiguous")
        self.assertIsNone(result["order"])

    def test_payer_last4_picks_the_known_card(self):
        rows = [
            _order(1, payer_last4="1111"),
            _order(2, receipt_last4="4321", created=NOW - 40),
        ]
        result = viracard.match_deposit(_deposit(payer="4321"), rows, now=NOW)
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["order"]["id"], 2)

    def test_customer_last4_is_reused_and_recency_breaks_the_tie(self):
        rows = [
            _order(1, username="buyer", payer_last4="4321", created=NOW - 200),
            _order(2, username="buyer", created=NOW - 40),
        ]
        result = viracard.match_deposit(_deposit(payer="4321"), rows, now=NOW)
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["order"]["id"], 2)

    def test_same_payer_and_same_time_stays_ambiguous(self):
        rows = [
            _order(1, payer_last4="4321", created=NOW - 40),
            _order(2, payer_last4="4321", created=NOW - 40),
        ]
        result = viracard.match_deposit(_deposit(payer="4321"), rows, now=NOW)
        self.assertEqual(result["status"], "ambiguous")

    def test_conflicting_payer_cards_match_nothing(self):
        rows = [_order(1, payer_last4="1111"), _order(2, receipt_last4="2222")]
        result = viracard.match_deposit(_deposit(payer="4321"), rows, now=NOW)
        self.assertEqual(result["status"], "none")

    def test_unknown_payer_does_not_settle_a_blank_invoice(self):
        rows = [_order(1, payer_last4="1111"), _order(2)]
        result = viracard.match_deposit(_deposit(payer="4321"), rows, now=NOW)
        self.assertEqual(result["status"], "ambiguous")
        self.assertIsNone(result["order"])

    def test_receipt_photo_breaks_a_same_price_tie(self):
        rows = [_order(1, receipt=0), _order(2, receipt=1, created=NOW - 40)]
        result = viracard.match_deposit(_deposit(), rows, now=NOW)
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["order"]["id"], 2)


def _sign(body: bytes, token, event_id, stamp):
    sig = hmac.new(token.encode(), f"{stamp}.{event_id}.".encode() + body, hashlib.sha256).hexdigest()
    return {
        "Authorization": "Bearer " + token,
        "X-ViraPay-Timestamp": stamp,
        "X-ViraPay-Id": event_id,
        "X-ViraPay-Signature": "sha256=" + sig,
        "Content-Type": "application/json",
    }


class HookTests(unittest.TestCase):
    def setUp(self):
        db.migrate()
        viracard.ensure_tables()
        bot.start = lambda: None
        self.client = TestClient(main.app)
        self._orders_flag = db.get("orders_enabled")
        self._token = db.get("viracard_token")
        db.put("orders_enabled", "0")
        db.put("viracard_token", TOKEN)
        self.order_ids = []
        self.sms_ids = []

    def tearDown(self):
        for oid in self.order_ids:
            db.q("DELETE FROM orders WHERE id=?", (oid,))
        for sms in self.sms_ids:
            db.q("DELETE FROM viracard_deposits WHERE sms_id=?", (sms,))
            db.q("DELETE FROM viracard_events WHERE event_id=?", (sms,))
        db.put("orders_enabled", self._orders_flag if self._orders_flag is not None else "")
        db.put("viracard_token", self._token if self._token is not None else "")

    def _insert(self, amount=AMOUNT, created=None, status="pending", receipt=0, **kw):
        created = time.time() - 30 if created is None else created
        oid = db.q(
            "INSERT INTO orders(token,kind,plan_id,plan_title,amount,product,username,tracking,card_last4,"
            "status,created,updated,receipt) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("tok-%s" % time.time_ns(), "new", 1, "تست", amount, "19",
             kw.get("username") or "", kw.get("tracking") or "", kw.get("card_last4") or "",
             status, created, created, receipt),
        )
        db.q(
            "UPDATE orders SET payer_last4=?, receipt_last4=? WHERE id=?",
            (kw.get("payer_last4") or "", kw.get("receipt_last4") or "", oid),
        )
        self.order_ids.append(oid)
        return oid

    def _post(self, rial, sms, event_id=None, payer="", when=None):
        self.sms_ids.append(sms)
        body = {
            "event": "payment",
            "rial": rial,
            "sms_id": sms,
            "occurred_at": int(when if when is not None else time.time()),
            "payer_last4": payer,
        }
        raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        stamp = str(int(time.time()))
        headers = _sign(raw, TOKEN, event_id or sms, stamp)
        return self.client.post("/api/viracard/hook", content=raw, headers=headers)

    def _deposit(self, sms):
        return db.q("SELECT * FROM viracard_deposits WHERE sms_id=?", (sms,), one=True)

    def test_open_orders_include_invoices_without_a_receipt(self):
        now = time.time()
        fresh = self._insert(receipt=0, created=now - 20)
        with_photo = self._insert(receipt=1, created=now - 10, amount=AMOUNT + 1)
        expired = self._insert(created=now - 10000, amount=AMOUNT + 2)
        done = self._insert(status="done", created=now - 15, amount=AMOUNT + 3)
        listed = {item["id"]: item for item in viracard_routes.open_orders_for_virapay(now)}
        self.assertIn(fresh, listed)
        self.assertIn(with_photo, listed)
        self.assertNotIn(expired, listed)
        self.assertNotIn(done, listed)
        row = listed[fresh]
        self.assertEqual(row["amount"], AMOUNT)
        self.assertEqual(row["rial"], AMOUNT * 10)
        for key in ("id", "amount", "rial", "created", "expires", "card_last4", "kind", "plan"):
            self.assertIn(key, row)
        bare = self.client.get("/api/viracard/orders")
        self.assertEqual(bare.status_code, 401)
        headers = {"Authorization": "Bearer " + TOKEN}
        for path in ("/api/viracard/orders", "/api/viracard/hook"):
            response = self.client.get(path, headers=headers)
            self.assertEqual(response.status_code, 200, path)
            body = response.json()
            self.assertEqual(body["event"], "orders")
            ids = [item["id"] for item in body["orders"]]
            self.assertIn(fresh, ids)
            self.assertNotIn(expired, ids)

    def test_toman_sized_rial_does_not_confirm(self):
        oid = self._insert(amount=400000)
        response = self._post(400000, "t-small-rial")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["result"], "waiting")
        status = db.q("SELECT status FROM orders WHERE id=?", (oid,), one=True)["status"]
        self.assertEqual(status, "pending")

    def test_exact_rial_marks_review_until_the_receipt(self):
        oid = self._insert()
        response = self._post(AMOUNT * 10, "t-exact")
        self.assertEqual(response.json()["result"], "paid")
        self.assertEqual(response.json()["order_id"], oid)
        row = db.q("SELECT status FROM orders WHERE id=?", (oid,), one=True)
        self.assertEqual(row["status"], "review")
        saved = self._deposit("t-exact")
        self.assertEqual(int(saved["consumed"]), 1)
        self.assertEqual(int(saved["order_id"]), oid)

    def test_ambiguous_deposit_is_kept_until_a_receipt(self):
        older = self._insert(created=time.time() - 80)
        newer = self._insert(created=time.time() - 20)
        response = self._post(AMOUNT * 10, "t-ambig")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["result"], "ambiguous")
        self.assertIsNone(response.json()["order_id"])
        saved = self._deposit("t-ambig")
        self.assertEqual(int(saved["consumed"] or 0), 0)
        self.assertIsNone(saved["order_id"])
        for oid in (older, newer):
            self.assertEqual(db.q("SELECT status FROM orders WHERE id=?", (oid,), one=True)["status"], "pending")
        again = self._post(AMOUNT * 10, "t-ambig", event_id="t-ambig")
        self.assertEqual(again.json()["result"], "ambiguous")
        count = db.q("SELECT COUNT(*) AS n FROM viracard_deposits WHERE sms_id=?", ("t-ambig",), one=True)
        self.assertEqual(count["n"], 1)
        db.q("UPDATE orders SET receipt=1 WHERE id=?", (newer,))
        viracard_routes.settle_saved_payment(db.q("SELECT * FROM orders WHERE id=?", (newer,), one=True))
        saved = self._deposit("t-ambig")
        self.assertEqual(int(saved["consumed"]), 1)
        self.assertEqual(int(saved["order_id"]), newer)
        self.assertEqual(db.q("SELECT status FROM orders WHERE id=?", (newer,), one=True)["status"], "review")
        self.assertEqual(db.q("SELECT status FROM orders WHERE id=?", (older,), one=True)["status"], "pending")

    def test_replay_cannot_confirm_a_second_order(self):
        first = self._insert()
        raw_response = self._post(AMOUNT * 10, "t-once")
        self.assertEqual(raw_response.json()["order_id"], first)
        second = self._insert()
        replay = self._post(AMOUNT * 10, "t-once", event_id="t-once")
        self.assertEqual(replay.json()["order_id"], first)
        self.assertEqual(db.q("SELECT status FROM orders WHERE id=?", (second,), one=True)["status"], "pending")
        saved = self._deposit("t-once")
        self.assertEqual(int(saved["order_id"]), first)
        self.assertFalse(orders.claim_saved_deposit(saved["id"], second))
        self.assertEqual(int(self._deposit("t-once")["order_id"]), first)
        count = db.q("SELECT COUNT(*) AS n FROM viracard_deposits WHERE sms_id=?", ("t-once",), one=True)
        self.assertEqual(count["n"], 1)

    def test_payer_last4_on_the_hook_binds_one_invoice(self):
        other = self._insert(payer_last4="1111")
        wanted = self._insert(receipt_last4="4321")
        response = self._post(AMOUNT * 10, "t-payer", payer="4321")
        self.assertEqual(response.json()["result"], "paid")
        self.assertEqual(response.json()["order_id"], wanted)
        self.assertEqual(db.q("SELECT status FROM orders WHERE id=?", (other,), one=True)["status"], "pending")
        self.assertEqual(int(self._deposit("t-payer")["order_id"]), wanted)

    def test_failed_approve_leaves_review_and_is_logged(self):
        oid = self._insert(receipt=1)
        with self.assertLogs("viracard", level="WARNING") as captured:
            response = self._post(AMOUNT * 10, "t-approve")
        self.assertEqual(response.json()["order_id"], oid)
        row = db.q("SELECT status FROM orders WHERE id=?", (oid,), one=True)
        self.assertEqual(row["status"], "review")
        self.assertNotEqual(row["status"], "processing")
        self.assertTrue(any("غیرفعال" in line for line in captured.output))
        self.assertEqual(int(self._deposit("t-approve")["consumed"]), 1)

    def test_approve_exception_restores_review(self):
        oid = self._insert(receipt=1)
        with mock.patch("app.orders.approve", side_effect=RuntimeError("approve-broke")):
            with self.assertLogs("viracard", level="ERROR"):
                viracard_routes.finish_approval(oid)
        self.assertEqual(db.q("SELECT status FROM orders WHERE id=?", (oid,), one=True)["status"], "review")

    def test_saved_event_is_matched_when_the_receipt_arrives(self):
        oid = self._insert(receipt=1)
        payload = json.dumps({
            "event": "payment",
            "rial": AMOUNT * 10,
            "sms_id": "t-old-event",
            "occurred_at": int(time.time()),
        })
        self.sms_ids.append("t-old-event")
        db.q(
            "INSERT INTO viracard_events(event_id,kind,payload,created) VALUES(?,?,?,?)",
            ("t-old-event", "payment", payload, time.time()),
        )
        viracard_routes.settle_saved_payment(db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True))
        saved = self._deposit("t-old-event")
        self.assertIsNotNone(saved)
        self.assertEqual(int(saved["consumed"]), 1)
        self.assertEqual(int(saved["order_id"]), oid)

    def test_webhook_and_sms_channel_share_one_deposit(self):
        first = self._insert()
        when = int(time.time())
        response = self._post(AMOUNT * 10, "t-hook-once", payer="4321", when=when)
        self.assertEqual(response.json()["order_id"], first)
        second = self._insert()
        self.sms_ids.append("sms-NONCE%d" % when)
        again = viracard.remember_deposit({
            "sms_id": "sms-NONCE%d" % when,
            "rial": AMOUNT * 10,
            "occurred_at": when,
            "sms_card_last4": "",
        }, "sms-NONCE%d" % when)
        self.assertEqual(int(again["id"]), int(self._deposit("t-hook-once")["id"]))
        self.assertEqual(int(again["order_id"]), first)
        self.assertFalse(orders.claim_saved_deposit(again["id"], second))
        self.assertEqual(db.q("SELECT status FROM orders WHERE id=?", (second,), one=True)["status"], "pending")
        other = viracard.remember_deposit({
            "sms_id": "t-other-payer",
            "rial": AMOUNT * 10,
            "occurred_at": when,
            "payer_last4": "9999",
        }, "t-other-payer")
        self.sms_ids.append("t-other-payer")
        self.assertNotEqual(int(other["id"]), int(again["id"]))

    def test_register_failure_is_logged(self):
        with mock.patch("app.viracard_routes.register", side_effect=RuntimeError("register-boom")):
            with self.assertLogs("viranet", level="ERROR") as captured:
                main.install_viracard()
        self.assertTrue(any("register-boom" in line for line in captured.output))


if __name__ == "__main__":
    unittest.main()
