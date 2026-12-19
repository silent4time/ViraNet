"""Login against NV Panel with a mocked gateway. No real panel, no /create, no /renew."""
import os, tempfile, json, time, unittest
os.environ["VIRANET_DATA_DIR"] = tempfile.mkdtemp(prefix="viranet-login-")
os.environ.setdefault("VIRANET_COOKIE_INSECURE", "1")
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

    def test_drop_forgets_expiry_after_renewal(self):
        with mock.patch.object(gateway, "user", return_value=rec(remaining_days=77, expire_at_jalali="1405/12/14")):
            first = self.post("nasrollah", PANEL_PW)
        self.assertEqual(first.json()["remaining_days"], 77)
        login.drop("Nasrollah")
        with mock.patch.object(gateway, "user", return_value=rec(remaining_days=107, expire_at_jalali="1406/01/14")) as g:
            second = self.post("nasrollah", PANEL_PW)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json()["remaining_days"], 107)
        self.assertEqual(second.json()["expire_at_jalali"], "1406/01/14")
        g.assert_called()

    def test_shown_expire_fills_a_blank_jalali(self):
        self.assertEqual(orders._shown_expire({"expire_at_jalali": "1405/12/14"}), "1405/12/14")
        self.assertIsNone(orders._shown_expire({}))
        shown = orders._shown_expire({"expire_at": "2026-12-01T00:00:00"})
        self.assertTrue(shown and shown.startswith("1405/"), shown)

    def test_other_products_are_s1s7(self):
        for pid in ("11", "7", 11):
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
            # A wrong password never succeeds from the memo; it is checked live (and rate limited).
            self.assertEqual(self.post("user1", "nope").status_code, 401)
            self.assertEqual(g.call_count, 2)

    def test_memo_refreshes_in_background_and_drops_changed_password(self):
        with mock.patch.object(gateway, "user", return_value=rec()) as g:
            self.assertEqual(self.post("user1", PANEL_PW).status_code, 200)
        with login._memo_lock:
            login._memo["user1"]["at"] -= login.REFRESH_AFTER + 1
        changed = rec(password="NewPw-1")
        with mock.patch.object(gateway, "user", return_value=changed) as g:
            self.assertEqual(self.post("user1", PANEL_PW).status_code, 200)   # instant, stale entry
            for _ in range(50):
                if g.call_count and "user1" not in login._memo:
                    break
                time.sleep(0.02)
            self.assertNotIn("user1", login._memo)
            self.assertEqual(self.post("user1", PANEL_PW).status_code, 401)
            self.assertEqual(self.post("user1", "NewPw-1").status_code, 200)

    def test_memo_expires(self):
        with mock.patch.object(gateway, "user", return_value=rec()) as g:
            self.post("user1", PANEL_PW)
            with login._memo_lock:
                login._memo["user1"]["at"] -= login.VERIFIED_TTL + 1
            self.assertEqual(self.post("user1", PANEL_PW).status_code, 200)
            self.assertEqual(g.call_count, 2)

    def test_persian_digits_and_spaces_match(self):
        digits = rec(password="123456")
        with mock.patch.object(gateway, "user", return_value=digits):
            for typed in ("۱۲۳۴۵۶", "١٢٣٤٥٦", "123456 ", " 123456", "\u200f123456", "１２３４５６"):
                login.reset()
                self.assertEqual(self.post("user1", typed).status_code, 200, repr(typed))
            login.reset()
            self.assertEqual(self.post("user1", "12345").status_code, 401)
            self.assertEqual(self.post("user1", "۱۲۳۴۵۷").status_code, 401)

    def test_panel_password_with_space_is_normalised(self):
        with mock.patch.object(gateway, "user", return_value=rec(password=" 123456 ")):
            self.assertEqual(self.post("user1", "123456").status_code, 200)

    def test_capitalised_username_retried_lower(self):
        def fake(u, wp=True):
            return rec(username="nasrollah") if u == "nasrollah" else {"ok": False, "_http": 404, "code": "not_found"}
        with mock.patch.object(gateway, "user", side_effect=fake) as g:
            r = self.post("Nasrollah", PANEL_PW)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()["username"], "nasrollah")
            self.assertEqual([c.args[0] for c in g.call_args_list], ["Nasrollah", "nasrollah"])

    def test_concurrent_logins_share_one_lookup(self):
        import threading as th
        def slow(u, wp=True):
            time.sleep(0.3); return rec()
        with mock.patch.object(gateway, "user", side_effect=slow) as g:
            res = []
            ts = [th.Thread(target=lambda: res.append(login.verify("user1", PANEL_PW, "1.2.3.4"))) for _ in range(4)]
            [t.start() for t in ts]; [t.join() for t in ts]
            self.assertEqual(len(res), 4); self.assertEqual(g.call_count, 1)

    def test_status_fields_passed_through(self):
        with mock.patch.object(gateway, "user", return_value=rec("11", status="منقضی", expired=True, remaining_days=0,
                                                                 status_badges=["منقضی"])):
            j = self.post("user1", PANEL_PW).json()
        self.assertEqual(j["status"], "منقضی"); self.assertTrue(j["expired"]); self.assertEqual(j["remaining_days"], 0)
        self.assertEqual(j["status_badges"], ["منقضی"]); self.assertEqual(j["group"], "s1s7")

    def test_unknown_product_has_no_group(self):
        for i, pid in enumerate((None, "", [])):
            login.reset()
            with mock.patch.object(gateway, "user", return_value=rec(pid, username="fresh%d" % i)):
                j = self.post("fresh%d" % i, PANEL_PW).json()
            self.assertEqual(j["account_group"], "", pid); self.assertEqual(j["account_product_id"], "", pid)
            self.assertEqual((j["group"], j["product_id"]), ("s1s7", ""), "0.4.x fields unchanged")
            self.assertNotIn("group_cached", j)

    def test_null_product_keeps_last_known_group(self):
        with mock.patch.object(gateway, "user", return_value=rec("19", username="keep1")):
            self.assertEqual(self.post("keep1", PANEL_PW).json()["account_group"], "mr")
        login.reset()
        with mock.patch.object(gateway, "user", return_value=rec(None, username="keep1")):
            j = self.post("keep1", PANEL_PW).json()
        self.assertEqual((j["account_group"], j["account_product_id"], j["group_cached"]), ("mr", "19", True))
        self.assertEqual((j["group"], j["product_id"]), ("s1s7", ""), "0.4.x fields unchanged")
        self.assertFalse(any("keep1" in str(v) for v in main.db.all_settings()), "username not stored in clear")

    def test_legacy_fields_unchanged_for_04x_apps(self):
        for i, (pid, legacy) in enumerate([("19", ("19", "mr")), ("11", ("11", "s1s7")), ("59", ("59", "s1s7")),
                                           (["19"], ("19", "mr")), (["19", "11"], ("", "s1s7")), (None, ("", "s1s7"))]):
            login.reset()
            with mock.patch.object(gateway, "user", return_value=rec(pid, username="old%d" % i)):
                j = self.post("old%d" % i, PANEL_PW).json()
            self.assertEqual((j["product_id"], j["group"]), legacy, pid)
        self.assertEqual(j["account_group"], "")

    def test_product_lists_and_wireguard(self):
        cases = {("19",): ("19", "mr"), ("19", "11"): ("19", "mr"), ("11", "19"): ("11", "s1s7"),
                 ("59", "19"): ("19", "mr"), ("59", "61"): ("59", "wireguard"), ("73",): ("73", "wireguard"),
                 ("12",): ("12", "s1s7"), ("50", "19"): ("50", "s1s7")}
        for ids, want in cases.items():
            self.assertEqual(login.resolve_product(list(ids)), want, ids)
        self.assertEqual(login.resolve_product("59"), ("59", "wireguard"))
        self.assertEqual(login.resolve_product(19), ("19", "mr"))

    def test_product_id_list(self):
        with mock.patch.object(gateway, "user", return_value=rec(["19"])):
            self.assertEqual(self.post("user1", PANEL_PW).json()["group"], "mr")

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
        from admintest import token
        from urllib.parse import unquote
        tok = token(self.c)
        r = self.c.post("/admin/login", data={"username": "a", "password": "longenough1"},
                        headers={"x-forwarded-for": "203.0.113.9", "X-CSRF-Token": tok},
                        follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertIn("/admin/login", r.headers["location"])
        self.assertIn("خود سرور", unquote(r.headers["location"]))


if __name__ == "__main__":
    unittest.main(verbosity=1)
