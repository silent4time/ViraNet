"""Login against NV Panel with a mocked gateway. No real panel, no /create, no /renew."""
import os, tempfile, json, unittest
os.environ["VIRANET_DATA_DIR"] = tempfile.mkdtemp(prefix="viranet-login-")
os.environ["NV_GATEWAY_TOKEN"] = "TESTTOKEN-must-never-leak-0123456789abcdef0123"
from unittest import mock
import httpx
from fastapi.testclient import TestClient
from app import main, gateway, bot, login, orders

bot.start = lambda: None
PANEL_PW = "PanelPw-9f3c"
TOKEN = os.environ["NV_GATEWAY_TOKEN"]


def rec(product_id="19", **kw):
    r = {"ok": True, "_http": 200, "service_id": 77, "status": "فعال", "expire_at": "2026-12-01T00:00:00",
         "expire_at_jalali": "1405-09-10", "remaining_days": 21, "product": "یک ماهه", "product_id": product_id,
         "password": PANEL_PW}
    r.update(kw)
    return r


class LoginTests(unittest.TestCase):
    def setUp(self):
        login.reset()
        self.c = TestClient(main.app)
        self.cr = mock.patch.object(gateway, "create", side_effect=AssertionError("create must not be called")).start()
        self.rn = mock.patch.object(gateway, "renew", side_effect=AssertionError("renew must not be called")).start()
        # TestClient's peer is not a loopback proxy, so emulate Apache's X-Forwarded-For hop explicitly.
        mock.patch.object(main.updateguard, "client_ip",
                          lambda req: req.headers.get("x-forwarded-for") or "testclient").start()

    def tearDown(self):
        mock.patch.stopall()

    def post(self, u, p, ip=None):
        h = {"x-forwarded-for": ip} if ip else {}
        return self.c.post("/api/login", json={"username": u, "password": p}, headers=h)

    def assertNoSecret(self, r):
        body = r.text
        self.assertNotIn(PANEL_PW, body)
        self.assertNotIn(TOKEN, body)
        self.assertNotIn("password", body)
        self.assertNotIn("ovpn", body)

    def test_right_password_mr(self):
        with mock.patch.object(gateway, "user", return_value=rec("19")) as g:
            r = self.post("user1", PANEL_PW)
        self.assertEqual(r.status_code, 200, r.text)
        j = r.json()
        self.assertEqual(j["group"], "mr"); self.assertEqual(j["product_id"], "19")
        self.assertEqual(j["username"], "user1"); self.assertEqual(j["remaining_days"], 21)
        self.assertEqual(j["expire_at"], "2026-12-01T00:00:00"); self.assertNotIn("servers", j)
        self.assertNoSecret(r)
        g.assert_called_once_with("user1", True)

    def test_other_products_are_s1s7(self):
        for pid in ("11", "7", 11, None):
            login.reset()
            with mock.patch.object(gateway, "user", return_value=rec(pid)):
                r = self.post("user1", PANEL_PW)
            self.assertEqual(r.json()["group"], "s1s7", pid)

    def test_wrong_password(self):
        with mock.patch.object(gateway, "user", return_value=rec()):
            r = self.post("user1", "anything-else")
        self.assertEqual(r.status_code, 401); self.assertNoSecret(r)

    def test_empty_password_and_empty_panel_password(self):
        with mock.patch.object(gateway, "user", return_value=rec(password="")):
            self.assertEqual(self.post("user1", "").status_code, 401)
            self.assertEqual(self.post("user1", "x").status_code, 401)

    def test_unknown_user(self):
        nf = {"ok": False, "code": "not_found", "_http": 404}
        with mock.patch.object(gateway, "user", return_value=nf):
            r = self.post("nobody", "x")
        self.assertEqual(r.status_code, 401); self.assertNoSecret(r)

    def test_username_mismatch_rejected(self):
        with mock.patch.object(gateway, "user", return_value=rec(username="User1")):
            self.assertEqual(self.post("user1", PANEL_PW).status_code, 401)

    def test_bad_username_shape(self):
        with mock.patch.object(gateway, "user") as g:
            self.assertEqual(self.post("../balance", "x").status_code, 401)
            g.assert_not_called()

    def test_upstream_errors_are_503(self):
        for code in (401, 500, 502, 504):
            login.reset()
            with mock.patch.object(gateway, "user", return_value={"ok": False, "_http": code, "code": "x"}):
                r = self.post("user1", PANEL_PW)
            self.assertEqual(r.status_code, 503, code); self.assertNoSecret(r)
        login.reset()
        with mock.patch.object(gateway, "user", side_effect=httpx.ReadTimeout("t")):
            self.assertEqual(self.post("user1", PANEL_PW).status_code, 503)
        # Upstream trouble is not counted as a wrong password.
        self.assertEqual(login.limiter.blocked("u:user1"), 0)

    def test_ambiguous_is_409(self):
        with mock.patch.object(gateway, "user", return_value={"ok": False, "_http": 409, "code": "ambiguous"}):
            self.assertEqual(self.post("user1", PANEL_PW).status_code, 409)

    def test_rate_limit_per_username(self):
        with mock.patch.object(gateway, "user", return_value=rec()) as g:
            for i in range(login.FAIL_MAX):
                self.assertEqual(self.post("user1", "bad%d" % i, ip="203.0.113.%d" % i).status_code, 401)
            r = self.post("user1", PANEL_PW, ip="198.51.100.1")
            self.assertEqual(r.status_code, 429); self.assertIn("retry-after", r.headers)
            self.assertEqual(g.call_count, login.FAIL_MAX)   # blocked attempts never reach the panel

    def test_rate_limit_per_ip(self):
        with mock.patch.object(gateway, "user", return_value=rec()):
            for i in range(login.FAIL_MAX):
                self.post("user%d" % i, "bad", ip="203.0.113.50")
            self.assertEqual(self.post("other", PANEL_PW, ip="203.0.113.50").status_code, 429)
            self.assertEqual(self.post("other", PANEL_PW, ip="203.0.113.51").status_code, 200)

    def test_success_is_cached(self):
        with mock.patch.object(gateway, "user", return_value=rec()) as g:
            for _ in range(3):
                self.assertEqual(self.post("user1", PANEL_PW).status_code, 200)
            self.assertEqual(g.call_count, 1)
            # A wrong password never succeeds from the cache.
            self.assertEqual(self.post("user1", "nope").status_code, 401)

    def test_limiter_window_expires(self):
        t = {"now": 0.0}
        lim = login.FailureLimiter(window=600, max_fail=5, clock=lambda: t["now"])
        for _ in range(5): lim.fail("k")
        self.assertTrue(lim.blocked("k"))
        t["now"] = 601
        self.assertFalse(lim.blocked("k"))

    def test_orders_disabled(self):
        r = self.c.post("/api/orders", json={"kind": "renew", "plan_id": 1, "tracking": "123456",
                                             "username": "user1", "password": PANEL_PW})
        self.assertEqual(r.status_code, 503)
        self.assertIn("غیرفعال", orders.approve(1))

    def test_config_and_health_have_no_secret(self):
        for path in ("/health", "/api/config"):
            r = self.c.get(path)
            self.assertEqual(r.status_code, 200)
            self.assertNotIn(TOKEN, r.text)

    def test_public_admin_first_run_refused(self):
        r = self.c.post("/admin/login", data={"username": "a", "password": "longenough1"},
                        headers={"x-forwarded-for": "203.0.113.9"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertIn("/admin/login", r.headers["location"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
