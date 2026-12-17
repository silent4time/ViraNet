"""ViraNet admin mirror of the NV Panel session pill, dashboard, operations and tools.

These tests never call the live gateway. Money routes (create/renew) must stay unused.
"""
import os, tempfile, unittest
from unittest import mock
from urllib.parse import unquote

os.environ.setdefault("VIRANET_DATA_DIR", tempfile.mkdtemp(prefix="viranet-mirror-"))
os.environ.setdefault("VIRANET_COOKIE_INSECURE", "1")

from fastapi.testclient import TestClient

from admintest import headers, login
from app import gateway, main


def _op(**kw):
    base = {
        "id": 23, "created_at": 1732500000, "kind": "renew", "stage": "done",
        "params": {"username": "nasrollah", "password": "must-not-show", "product_id": "19"},
        "status": "success", "error": "", "resolved_note": "",
        "result": {"username": "nasrollah", "password": "must-not-show", "expire_at": "2026-12-01",
                   "order_id": "900"},
        "can_recheck": False,
    }
    base.update(kw)
    return base


class PanelMirrorTests(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(main.app)
        main._admin_fail.reset()
        main._panel_cache.update(t=0, view=None)
        main._shop_cache.update(t=0, shop=None, err=None)
        login(self.c, "panel", "secret12345")
        # Login reads a fresh CSRF page while already signed, which fills the pill cache.
        main._panel_cache.update(t=0, view=None)

    def _pages(self, health, ops_body):
        return mock.patch.multiple(
            gateway,
            url=mock.Mock(return_value="http://gw"),
            token=mock.Mock(return_value="t"),
            health=mock.Mock(return_value=health),
            ops=mock.Mock(return_value=ops_body),
        )

    def test_login_page_does_not_call_the_gateway(self):
        self.c.post("/admin/logout", headers=headers(self.c), follow_redirects=False)
        with mock.patch.object(gateway, "health", side_effect=AssertionError("health")):
            page = self.c.get("/admin/login")
        self.assertEqual(page.status_code, 200)
        self.assertNotIn("pill sess", page.text)

    def test_dashboard_shows_balance_session_and_hides_passwords(self):
        body = {"ok": True, "balance_toman": 5440000, "login_blocked": False,
                "counts": {"success": 20, "failed": 3, "needs_review": 2},
                "ops": [_op()]}
        with self._pages({"ok": True, "session": "ok"}, body):
            page = self.c.get("/admin")
        self.assertEqual(page.status_code, 200)
        self.assertIn("5,440,000", page.text)
        self.assertIn("نشست فعال", page.text)
        self.assertIn("20 موفق", page.text)
        self.assertIn("3 ناموفق", page.text)
        self.assertIn("2 عملیات نیاز به بررسی", page.text)
        self.assertIn("/admin/ops?status=needs_review", page.text)
        self.assertIn("nasrollah", page.text)
        self.assertNotIn("must-not-show", page.text)
        self.assertIn("تمدید با موفقیت انجام شد", page.text)

    def test_logged_out_session_is_not_painted_as_a_hard_failure(self):
        body = {"ok": True, "balance_toman": 0, "login_blocked": False, "counts": {}, "ops": []}
        with self._pages({"ok": True, "session": "logged_out"}, body):
            page = self.c.get("/admin")
        self.assertIn("pill sess mid", page.text)
        self.assertIn("نشست خارج‌شده", page.text)

    def test_ops_filter_marks_the_current_one_and_recheck_is_read_only(self):
        review = _op(id=7, status="needs_review", can_recheck=True, stage="order")
        body = {"ok": True, "counts": {"needs_review": 1}, "ops": [review], "balance_toman": 1}
        with self._pages({"ok": True, "session": "ok"}, body) as patched:
            page = self.c.get("/admin/ops?status=needs_review")
            self.assertIn("بررسی دوباره", page.text)
            self.assertIn('name="back" value="needs_review"', page.text)
            self.assertIn('class="on"', page.text)
            with mock.patch.object(gateway, "recheck", return_value={"ok": True, "status": "success", "order_status": "activated"}) as recheck:
                with mock.patch.object(gateway, "create", side_effect=AssertionError("bought")):
                    with mock.patch.object(gateway, "renew", side_effect=AssertionError("bought")):
                        done = self.c.post("/admin/ops/7/recheck", data={"back": "needs_review"},
                                           headers=headers(self.c), follow_redirects=False)
            recheck.assert_called_once_with(7)
            self.assertNotIn("bought", str(patched))
        self.assertEqual(done.status_code, 303)
        self.assertIn("/admin/ops?status=needs_review", done.headers["location"])
        self.assertIn("موفق شد", unquote(done.headers["location"]))

    def test_success_row_has_no_recheck_button(self):
        body = {"ok": True, "counts": {}, "ops": [_op(can_recheck=True)], "balance_toman": 1}
        with self._pages({"ok": True, "session": "ok"}, body):
            page = self.c.get("/admin/ops")
        self.assertNotIn("/recheck", page.text)

    def test_tools_lookup_and_balance_do_not_buy(self):
        with mock.patch.object(gateway, "url", return_value="http://gw"), \
             mock.patch.object(gateway, "token", return_value="t"), \
             mock.patch.object(gateway, "health", return_value={"ok": True, "session": "ok"}), \
             mock.patch.object(gateway, "captcha_image", return_value=(404, b"")), \
             mock.patch.object(gateway, "create", side_effect=AssertionError("bought")), \
             mock.patch.object(gateway, "renew", side_effect=AssertionError("bought")), \
             mock.patch.object(gateway, "panel_tool", return_value={
                 "ok": True, "username": "nasrollah", "product": "یک ماهه", "status": "active",
                 "service_id": 15, "expire_at": "2026-12-01", "password": "must-not-show"}) as tool:
            found = self.c.post("/admin/tools", data={"do": "lookup", "username": "nasrollah"},
                                headers=headers(self.c), follow_redirects=False)
        tool.assert_called_once_with("lookup", {"username": "nasrollah"})
        loc = unquote(found.headers["location"])
        self.assertIn("پیدا شد", loc)
        self.assertIn("سرویس 15", loc)
        self.assertNotIn("must-not-show", loc)

    def test_failed_test_login_still_names_the_session(self):
        with mock.patch.object(gateway, "url", return_value="http://gw"), \
             mock.patch.object(gateway, "token", return_value="t"), \
             mock.patch.object(gateway, "health", return_value={"ok": True, "session": "wrong_credentials"}), \
             mock.patch.object(gateway, "captcha_image", return_value=(404, b"")), \
             mock.patch.object(gateway, "panel_tool", return_value={"ok": False, "session": "wrong_credentials"}):
            page = self.c.get("/admin/tools")
            done = self.c.post("/admin/tools", data={"do": "test"}, headers=headers(self.c), follow_redirects=False)
        self.assertEqual(page.status_code, 200)
        self.assertIn("گرفتن کپچا", page.text)
        self.assertNotIn("captcha.jpg", page.text)
        self.assertIn("ورود برقرار نیست", unquote(done.headers["location"]))
        self.assertIn("رمز پنل نادرست", unquote(done.headers["location"]))


if __name__ == "__main__":
    unittest.main()
