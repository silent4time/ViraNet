"""Customer shop (/shop): served only on the configured shop domain, assets public, no secrets on the page."""
import json, os, tempfile, time, unittest
from unittest import mock
os.environ["VIRA_DATA_DIR"] = tempfile.mkdtemp()
os.environ.setdefault("VIRANET_COOKIE_INSECURE", "1")
from fastapi.testclient import TestClient
from app import main, bot, db, mailer, mail_template, orders
bot.start = lambda: None


class ShopTests(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(main.app)
        db.put("shop_public_host", "shop.test")

    def test_other_hosts_get_404(self):
        self.assertEqual(self.c.get("/shop", headers={"host": "evil.test"}).status_code, 404)

    def test_shop_domain_serves_the_page(self):
        r = self.c.get("/shop", headers={"host": "shop.test"})
        self.assertEqual(r.status_code, 200, r.text[:200])
        self.assertIn('dir="rtl"', r.text)
        self.assertIn("shop.js", r.text)

    def test_page_has_no_server_secrets(self):
        db.put("gateway_token", "nv-panel-secret-value"); db.put("github_token", "ghp_" + "x" * 36)
        os.environ["RESEND_API_KEY"] = "re_test_secret_value"
        try:
            r = self.c.get("/shop", headers={"host": "shop.test"})
            d = self.c.get("/shop/data", headers={"host": "shop.test"})
            for body in (r.text, d.text):
                self.assertNotIn("nv-panel-secret-value", body)
                self.assertNotIn("ghp_", body)
                self.assertNotIn("re_test_secret_value", body)
        finally:
            os.environ.pop("RESEND_API_KEY", None)

    def test_silentping_is_not_a_valid_shop_host(self):
        self.assertIs(main._clean_shop_host("x.silentping.site"), False)
        self.assertEqual(main._clean_shop_host("1.2.3.4"), "ip")
        self.assertEqual(main._clean_shop_host("https://NVLshop.site/shop"), "nvlshop.site")

    def test_assets_are_public(self):
        for p in ("/static/shop.css", "/static/shop.js", "/static/site.webmanifest"):
            self.assertEqual(self.c.get(p).status_code, 200, p)


class ShopMailTests(unittest.TestCase):
    def test_html_escapes_values(self):
        html = mail_template.render(
            kind="new",
            plan='یک‌ماهه <script>alert(1)</script>',
            username='user"onclick=x',
            password="Ab<>&'\"",
            download_url="https://app.viranet.test/download/latest.apk",
            support_links=[{"label": "تلگرام <b>x</b>", "url": "https://t.me/sample"}],
            support_text='توضیح <img src=x>',
            logo_url='https://nvlshop.site/static/apple-touch-icon.png" onerror="x',
            app_name="ویرانت",
        )
        self.assertIn("اکانت جدید ویرانت", html)
        self.assertIn('dir="rtl"', html)
        self.assertIn('lang="fa"', html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("user&quot;onclick=x", html)
        self.assertIn("Ab&lt;&gt;&amp;", html)
        self.assertIn("تلگرام &lt;b&gt;x&lt;/b&gt;", html)
        self.assertIn("توضیح &lt;img src=x&gt;", html)
        self.assertNotIn("onerror=", html)
        self.assertIn("دانلود برنامه", html)
        self.assertIn("https://app.viranet.test/download/latest.apk", html)
        self.assertIn("اعتبار اکانت از اولین اتصال ۳۰ روز است.", html)
        self.assertNotIn("انقضا", html)

    def test_renew_heading_and_missing_fields(self):
        html = mail_template.render(kind="renew", plan="یک‌ماهه", username="user12345")
        self.assertIn("تمدید اکانت ویرانت", html)
        self.assertIn("user12345", html)
        self.assertNotIn(">رمز عبور<", html)
        self.assertNotIn("انقضا", html)
        self.assertIn("اعتبار اکانت از اولین اتصال ۳۰ روز است.", html)
        self.assertNotIn("دانلود برنامه", html)
        self.assertNotIn("پشتیبانی", html)
        self.assertNotIn("javascript:", html)

    def test_support_only_https_and_configured(self):
        html = mail_template.render(
            kind="new",
            plan="یک‌ماهه",
            username="user12345",
            support_links=[
                {"label": "تلگرام", "url": "https://t.me/sample"},
                {"label": "بد", "url": "javascript:alert(1)"},
                {"label": "http", "url": "http://example.test/x"},
                {"label": "خالی", "url": ""},
            ],
        )
        self.assertIn("https://t.me/sample", html)
        self.assertIn("تلگرام", html)
        self.assertNotIn("javascript:", html)
        self.assertNotIn("http://example.test/x", html)
        self.assertNotIn(">بد<", html)

    def test_version_uses_persian_digits(self):
        html = mail_template.render(
            kind="new", plan="یک‌ماهه", username="u",
            download_url="https://app.viranet.test/download/latest.apk",
            app_version="0.6.11",
        )
        self.assertIn("دانلود برنامه ۰.۶.۱۱", html)
        self.assertNotIn("دانلود برنامه 0.6.11", html)

    def test_send_multipart_alternative(self):
        captured = {}

        class FakeSMTP:
            def __init__(self, *a, **k):
                pass
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False
            def starttls(self):
                pass
            def login(self, user, password):
                captured["login_user"] = user
            def send_message(self, msg):
                captured["msg"] = msg

        os.environ["RESEND_API_KEY"] = "re_test_secret_value"
        try:
            with mock.patch("app.mailer.smtplib.SMTP", FakeSMTP):
                ok = mailer.send("buyer@example.test", "اکانت جدید ویرانت", "پلن: یک‌ماهه", html="<p>نمونه</p>")
            self.assertTrue(ok)
            msg = captured["msg"]
            self.assertEqual(msg.get_content_type(), "multipart/alternative")
            parts = list(msg.iter_parts())
            kinds = {p.get_content_type(): p.get_content() for p in parts}
            self.assertIn("text/plain", kinds)
            self.assertIn("text/html", kinds)
            self.assertIn("پلن: یک‌ماهه", kinds["text/plain"])
            self.assertIn("<p>نمونه</p>", kinds["text/html"])
            self.assertEqual(captured["login_user"], "resend")
        finally:
            os.environ.pop("RESEND_API_KEY", None)

    def test_send_without_html_is_plain(self):
        captured = {}

        class FakeSMTP:
            def __init__(self, *a, **k):
                pass
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False
            def starttls(self):
                pass
            def login(self, user, password):
                pass
            def send_message(self, msg):
                captured["msg"] = msg

        os.environ["RESEND_API_KEY"] = "re_test_secret_value"
        try:
            with mock.patch("app.mailer.smtplib.SMTP", FakeSMTP):
                ok = mailer.send("buyer@example.test", "عنوان", "متن ساده")
            self.assertTrue(ok)
            self.assertEqual(captured["msg"].get_content_type(), "text/plain")
            self.assertFalse(captured["msg"].is_multipart())
        finally:
            os.environ.pop("RESEND_API_KEY", None)

    def test_maybe_mail_passes_html_and_marks_sent(self):
        db.put("shop_public_host", "nvlshop.site")
        db.put("backend_public_url", "https://app.viranet.test")
        db.put("app_name", "ویرانت")
        db.put("shop_support", [{"kind": "telegram", "label": "تلگرام", "url": "https://t.me/sample"}])
        now = time.time()
        result = json.dumps({
            "username": "user12345",
            "password": "Ab12cd34",
            "expire_at_jalali": "۱۴۰۵/۰۹/۳۰",
        }, ensure_ascii=False)
        oid = db.q(
            "INSERT INTO orders(token,kind,plan_id,plan_title,amount,product,username,tracking,card_last4,"
            "status,created,updated,customer_email,result,mailed) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("tok", "new", 1, "یک‌ماهه", 10000, "1", "user12345", "", "", "done", now, now,
             "buyer@example.test", result, 0),
        )
        captured = {}

        def fake_send(to, subject, text, html=None):
            captured["to"] = to
            captured["subject"] = subject
            captured["text"] = text
            captured["html"] = html
            return True

        with mock.patch("app.mailer.send", fake_send):
            orders.maybe_mail(db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True))
        row = db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True)
        self.assertEqual(int(row["mailed"]), 1)
        self.assertEqual(captured["to"], "buyer@example.test")
        self.assertEqual(captured["subject"], "اکانت جدید ویرانت")
        self.assertIn("پلن: یک‌ماهه", captured["text"])
        self.assertIn("نام کاربری: user12345", captured["text"])
        self.assertIn("رمز: Ab12cd34", captured["text"])
        self.assertIn("اعتبار اکانت از اولین اتصال ۳۰ روز است.", captured["text"])
        self.assertNotIn("انقضا", captured["text"])
        self.assertNotIn("۱۴۰۵/۰۹/۳۰", captured["text"])
        self.assertIn("<!DOCTYPE html>", captured["html"])
        self.assertIn("user12345", captured["html"])
        self.assertIn("Ab12cd34", captured["html"])
        self.assertIn("اعتبار اکانت از اولین اتصال ۳۰ روز است.", captured["html"])
        self.assertNotIn("انقضا", captured["html"])
        self.assertNotIn("۱۴۰۵/۰۹/۳۰", captured["html"])
        self.assertIn("دانلود برنامه", captured["html"])
        self.assertIn("https://app.viranet.test/download/latest.apk", captured["html"])
        self.assertIn("https://t.me/sample", captured["html"])
        self.assertIn("https://nvlshop.site/static/apple-touch-icon.png", captured["html"])

    def test_validity_note_uses_given_days(self):
        html = mail_template.render(kind="new", plan="سه‌ماهه", username="user12345", days=90)
        self.assertIn("اعتبار اکانت از اولین اتصال ۹۰ روز است.", html)
        self.assertNotIn("۳۰ روز", html)
        self.assertEqual(
            mail_template.validity_note(),
            "اعتبار اکانت از اولین اتصال ۳۰ روز است.",
        )

    def test_maybe_mail_skips_when_already_mailed(self):
        now = time.time()
        oid = db.q(
            "INSERT INTO orders(token,kind,plan_id,plan_title,amount,product,username,tracking,card_last4,"
            "status,created,updated,customer_email,result,mailed) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("tok2", "renew", 1, "یک‌ماهه", 10000, "1", "user12345", "", "", "done", now, now,
             "buyer@example.test", json.dumps({"username": "user12345", "password": "x"}, ensure_ascii=False), 1),
        )
        with mock.patch("app.mailer.send", side_effect=AssertionError("should not send")):
            orders.maybe_mail(db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True))



    def test_maybe_mail_sends_without_expiry_if_username_present(self):
        now = time.time()
        oid = db.q(
            "INSERT INTO orders(token,kind,plan_id,plan_title,amount,product,username,tracking,card_last4,"
            "status,created,updated,customer_email,result,mailed) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("tok3", "renew", 1, "یک‌ماهه", 10000, "1", "user12345", "", "", "done", now, now,
             "buyer@example.test", json.dumps({"username": "user12345", "password": "Ab12cd34"}, ensure_ascii=False), 0),
        )
        captured = {}
        with mock.patch("app.mailer.send", lambda to, subject, text, html=None: captured.update(text=text, html=html, subject=subject) or True):
            orders.maybe_mail(db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True))
        self.assertEqual(captured["subject"], "تمدید اکانت ویرانت")
        self.assertIn("اعتبار اکانت از اولین اتصال ۳۰ روز است.", captured["text"])
        self.assertNotIn("انقضا", captured["text"])
        self.assertNotIn("انقضا", captured["html"])
        self.assertEqual(int(db.q("SELECT mailed FROM orders WHERE id=?", (oid,), one=True)["mailed"]), 1)

    def test_maybe_mail_skips_without_username_or_password(self):
        now = time.time()
        oid = db.q(
            "INSERT INTO orders(token,kind,plan_id,plan_title,amount,product,username,tracking,card_last4,"
            "status,created,updated,customer_email,result,mailed) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("tok4", "new", 1, "یک‌ماهه", 10000, "1", "", "", "", "done", now, now,
             "buyer@example.test", json.dumps({"expire_at_jalali": "۱۴۰۵/۰۹/۳۰"}, ensure_ascii=False), 0),
        )
        with mock.patch("app.mailer.send", side_effect=AssertionError("should not send")):
            orders.maybe_mail(db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True))
        self.assertEqual(int(db.q("SELECT mailed FROM orders WHERE id=?", (oid,), one=True)["mailed"]), 0)


if __name__ == "__main__":
    unittest.main()
