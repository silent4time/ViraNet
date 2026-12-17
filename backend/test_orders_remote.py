"""Remote buy/renew stays on nvpanel. ViraNet never calls /create or /renew for that path."""
import io
import json
import os
import tempfile
import unittest
from unittest import mock
from urllib.parse import unquote

os.environ["VIRANET_DATA_DIR"] = tempfile.mkdtemp(prefix="viranet-orders-")
os.environ.setdefault("VIRANET_COOKIE_INSECURE", "1")
os.environ["VIRANET_ORDERS_ENABLED"] = "1"
os.environ["NV_GATEWAY_URL"] = "http://gateway.test"
os.environ["NV_GATEWAY_TOKEN"] = "login-readonly-token"
os.environ["NV_GATEWAY_ORDERS_TOKEN"] = "orders-token-value"

from fastapi.testclient import TestClient
from app import bot, db, gateway, main, orders, viracard

bot.start = lambda: None
LOGIN = os.environ["NV_GATEWAY_TOKEN"]
ORDERS = os.environ["NV_GATEWAY_ORDERS_TOKEN"]


class RemoteOrderTests(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(main.app)
        # Buyers pay only ViraCard cards; the gateway card list is not shown.
        if not viracard.list_cards():
            viracard.save_card("6037990011112222", "نمونه", "ملی")
        self.create = mock.patch.object(gateway, "create", side_effect=AssertionError("create")).start()
        self.renew = mock.patch.object(gateway, "renew", side_effect=AssertionError("renew")).start()
        self.addCleanup(mock.patch.stopall)

    def test_config_uses_nvpanel_prices_and_hides_tokens(self):
        remote = {
            "ok": True,
            "offers": [{"product_id": "19", "title": "یک ماهه", "sell_toman": 200000, "renew_toman": 180000}],
            "methods": {"card": True, "bale": True, "bank": False},
            "cards": [{"number": "6037990011112222", "holder": "نمونه", "bank": "ملی", "last4": "2222"}],
        }
        with mock.patch.object(gateway, "catalog", return_value=remote):
            cfg = self.c.get("/api/config")
        self.assertEqual(cfg.status_code, 200)
        body = cfg.json()
        self.assertEqual(body["price_source"], "nvpanel")
        self.assertEqual(body["plans"][0]["id"], 19)
        self.assertEqual(body["plans"][0]["price_toman"], 200000)
        self.assertEqual(body["plans"][0]["renew_toman"], 180000)
        self.assertEqual(body["cards"][0]["number"], "6037990011112222")
        self.assertTrue(body["methods"]["bale"])
        self.assertNotIn("gateway", body)
        self.assertNotIn(LOGIN, cfg.text)
        self.assertNotIn(ORDERS, cfg.text)

    def test_order_confirm_and_poll_do_not_spend_directly(self):
        placed = {
            "ok": True, "id": "ord-1", "created": True, "status": "pending",
            "title": "یک ماهه", "amount_toman": 200000, "product_id": "19",
        }
        catalog = {"ok": True, "offers": [{"product_id": "19", "sell_toman": 200000, "renew_toman": 180000}]}
        # The server takes the price from the catalog, not from the request.
        with mock.patch.object(gateway, "catalog", return_value=catalog), \
                mock.patch.object(gateway, "place_order", return_value=placed) as place:
            made = self.c.post("/api/orders", json={
                "kind": "new", "plan_id": 19, "tracking": "AB۱۲", "card_last4": "2222",
                "method": "card", "amount": 200000,
            })
        self.assertEqual(made.status_code, 200, made.text)
        sent = place.call_args.args[0]
        self.assertEqual(sent["product_id"], "19")
        self.assertEqual(sent["method"], "card")
        self.assertEqual(sent["tracking"], "AB۱۲")
        self.assertEqual(sent["amount_toman"], 200000)
        self.assertEqual(made.json()["pay_ref"], "ord-1")
        self.assertIsNone(made.json()["password"])
        again_body = dict(placed, created=False)
        with mock.patch.object(gateway, "place_order", return_value=again_body):
            again = self.c.post("/api/orders", json={
                "kind": "new", "plan_id": 19, "tracking": "ab12", "card_last4": "2222",
                "method": "card", "amount": 200000,
            })
        self.assertEqual(again.json()["id"], made.json()["id"])
        done = {
            "ok": True, "id": "ord-1", "status": "done", "username": "user9",
            "password": "Pw9", "expire_at_jalali": "1405-10-01",
        }
        with mock.patch.object(gateway, "order_remote", return_value=done):
            polled = self.c.get("/api/orders/%s" % made.json()["id"], params={"token": made.json()["token"]})
        self.assertEqual(polled.json()["status"], "done")
        self.assertEqual(polled.json()["password"], "Pw9")
        self.assertFalse(self.create.called)
        self.assertFalse(self.renew.called)

    def test_admin_confirm_uses_nvpanel_confirm(self):
        placed = {
            "ok": True, "id": "ord-2", "created": True, "status": "pending",
            "title": "یک ماهه", "amount_toman": 180000, "product_id": "19",
        }
        with mock.patch.object(gateway, "place_order", return_value=placed), \
                mock.patch("app.login.verify", return_value={"ok": True}):
            made = self.c.post("/api/orders", json={
                "kind": "renew", "plan_id": 19, "tracking": "track9", "method": "card",
                "amount": 180000, "username": "user1", "password": "x",
            })
        self.assertEqual(made.status_code, 200, made.text)
        confirmed = {"ok": True, "status": "done", "username": "user1", "expire_at_jalali": "1405-11-01"}
        with mock.patch.object(gateway, "confirm_order", return_value=confirmed) as confirm:
            msg = orders.approve(made.json()["id"])
        self.assertIn("user1", msg)
        self.assertEqual(confirm.call_args.args[0], "ord-2")
        self.assertFalse(self.create.called)
        self.assertFalse(self.renew.called)

    def test_amount_mismatch_is_rejected(self):
        with mock.patch.object(gateway, "place_order", return_value={"ok": False, "error_fa": "مبلغ سفارش با قیمت پنل یکی نیست"}):
            bad = self.c.post("/api/orders", json={
                "kind": "new", "plan_id": 19, "tracking": "zzzz", "method": "card", "amount": 1,
            })
        self.assertEqual(bad.status_code, 400)
        self.assertFalse(self.create.called)

    def test_switch_off_does_not_place_an_order(self):
        os.environ.pop("VIRANET_ORDERS_ENABLED", None)
        try:
            with mock.patch.object(gateway, "place_order", side_effect=AssertionError("placed")):
                off = self.c.post("/api/orders", json={
                    "kind": "new", "plan_id": 19, "tracking": "123456", "method": "card", "amount": 200000,
                })
            self.assertEqual(off.status_code, 503)
        finally:
            os.environ["VIRANET_ORDERS_ENABLED"] = "1"

    def test_orders_token_is_not_imported_or_echoed(self):
        from admintest import login, headers
        login(self.c, "admin", "secret123")
        bad = {"format": "viranet-setup-v1", "gateway_orders_token": "secret-value", "profiles": [], "plans": []}
        rej = self.c.post("/admin/setup", files={
            "file": ("s.json", io.BytesIO(json.dumps(bad).encode()), "application/json"),
        }, headers=headers(self.c), follow_redirects=False)
        self.assertEqual(rej.status_code, 303)
        self.assertIn("پذیرفته", unquote(rej.headers.get("location", "")))
        db.put("gateway_orders_token", "orders-secret-value")
        page = self.c.get("/admin/settings")
        self.assertNotIn("orders-secret-value", page.text)
        saved = self.c.post("/admin/settings", data={"gateway_orders_token": "next-secret-value", "app_name": "viranet"},
                            headers=headers(self.c), follow_redirects=False)
        self.assertEqual(saved.status_code, 303)
        self.assertEqual(db.get("gateway_orders_token"), "next-secret-value")
        self.assertNotIn("next-secret-value", self.c.get("/admin/settings").text)


if __name__ == "__main__":
    unittest.main(verbosity=1)
