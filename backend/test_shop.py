"""Customer shop (/shop): served only on the configured shop domain, assets public, no secrets on the page."""
import json, os, secrets, tempfile, time, unittest
from pathlib import Path
from unittest import mock
os.environ["VIRA_DATA_DIR"] = tempfile.mkdtemp()
os.environ.setdefault("VIRANET_COOKIE_INSECURE", "1")
from fastapi.testclient import TestClient
from app import main, bot, db, mailer, mail_template, orders, profiles
bot.start = lambda: None


class ShopTests(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(main.app)
        db.put("shop_public_host", "shop.test")
        db.put("shop_support", [])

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

    def test_client_links_come_from_the_panel(self):
        cat = main.public_catalog()
        self.assertEqual(cat["user_panel_url"], "https://nvlshop.site/shop")
        self.assertEqual(cat["support_email"], "vira.apps.official@gmail.com")
        self.assertEqual(cat["support_telegram"], "https://t.me/silentpingvpn")
        db.put("user_panel_url", "https://shop.example.test/account")
        db.put("support_email", "Support@Example.test")
        db.put("shop_support", [{"kind": "telegram", "label": "تلگرام", "url": "https://t.me/sample"}])
        saved = main.public_catalog()
        self.assertEqual(saved["user_panel_url"], "https://shop.example.test/account")
        self.assertEqual(saved["support_email"], "support@example.test")
        self.assertEqual(saved["support_telegram"], "https://t.me/sample")
        self.assertIsNone(main._clean_user_panel_url("http://nvlshop.site/shop"))
        self.assertIsNone(main._clean_support_email("not-an-email"))
        self.assertEqual(main._clean_user_panel_url(""), main.DEFAULT_USER_PANEL_URL)
        page = Path(main.__file__).resolve().parent.joinpath("templates", "store.html").read_text(encoding="utf-8")
        self.assertIn('name="user_panel_url"', page)
        self.assertIn('name="support_email"', page)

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
        self.assertIn("اندروید", html)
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
        self.assertNotIn(">اندروید<", html)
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
        self.assertIn("اندروید ۰.۶.۱۱", html)
        self.assertNotIn("اندروید 0.6.11", html)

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

        def fake_send(to, subject, text, html=None, attachments=None):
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
        self.assertIn("اندروید", captured["html"])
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
        with mock.patch("app.mailer.send", lambda to, subject, text, html=None, attachments=None: captured.update(text=text, html=html, subject=subject) or True):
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



def _fake_profile(name="example.test"):
    return (
        "client\n"
        "remote %s 1194 udp\n"
        "auth-user-pass\n"
        "<ca>\n-----BEGIN CERTIFICATE-----\nMIIBTESTCA\n-----END CERTIFICATE-----\n</ca>\n"
        "<cert>\n-----BEGIN CERTIFICATE-----\nMIIBTESTCERT\n-----END CERTIFICATE-----\n</cert>\n"
        "<key>\n-----BEGIN PRIVATE KEY-----\nMIIBTESTKEY\n-----END PRIVATE KEY-----\n</key>\n"
    ) % name


def _write_fake_profiles(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    for name in ("new-1", "new-2"):
        (root / (name + ".ovpn")).write_text(_fake_profile("mr.example.test"), encoding="utf-8")
    for i in range(1, 8):
        (root / ("old-%d.ovpn" % i)).write_text(_fake_profile("s%d.example.test" % i), encoding="utf-8")


def _insert_order(product="19", status="done", token=None, completed_at=None, mailed=0,
                  username="user12345", password="Ab12cd34", result=None):
    now = time.time()
    token = token or secrets.token_urlsafe(16)
    if completed_at is None and status == "done":
        completed_at = now
    if result is None:
        payload = {}
        if username is not None:
            payload["username"] = username
        if password is not None:
            payload["password"] = password
        result = json.dumps(payload, ensure_ascii=False)
    oid = db.q(
        "INSERT INTO orders(token,kind,plan_id,plan_title,amount,product,username,tracking,card_last4,"
        "status,created,updated,customer_email,result,mailed,completed_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (token, "new", 1, "یک‌ماهه", 10000, product, username, "", "", status, now, now,
         "buyer@example.test", result, mailed, completed_at),
    )
    return oid, token


class ShopProfileTests(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(main.app)
        db.put("shop_public_host", "shop.test")
        db.put("backend_public_url", "https://app.viranet.test")
        self.prof = Path(tempfile.mkdtemp())
        _write_fake_profiles(self.prof)
        os.environ["VIRANET_CLIENT_PROFILES_DIR"] = str(self.prof)
        profiles.reset_limiters()
        self.headers = {"host": "shop.test"}

    def tearDown(self):
        os.environ.pop("VIRANET_CLIENT_PROFILES_DIR", None)

    def test_group_attachment_counts(self):
        def files(product):
            oid, _ = _insert_order(product)
            return profiles.order_attachments(db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True))
        f19, f11, fwg, f61 = files("19"), files("11"), files("59"), files("61")
        self.assertEqual([f["filename"] for f in f19], ["viranet-s1-user12345.ovpn", "viranet-s2-user12345.ovpn"])
        self.assertEqual([f["filename"] for f in f11], ["viranet-s%d-user12345.ovpn" % i for i in range(1, 8)])
        self.assertEqual(fwg, [])
        self.assertEqual(f61, [])
        html19 = mail_template.render(kind="new", plan="یک‌ماهه", username="u", server_files=f19)
        html11 = mail_template.render(kind="new", plan="یک‌ماهه", username="u", server_files=f11)
        htmlwg = mail_template.render(kind="new", plan="یک‌ماهه", username="u", server_files=fwg)
        self.assertEqual(html19.count("viranet-s"), 2)
        self.assertEqual(html11.count("viranet-s"), 7)
        self.assertNotIn("viranet-s", htmlwg)
        self.assertNotIn("/c/", html19 + html11)

    def test_attachments_match_route_and_disk_stays_clean(self):
        oid, token = _insert_order("11")
        order = db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True)
        files = profiles.order_attachments(order)
        self.assertEqual(len(files), 7)
        for f in files:
            self.assertEqual(f["content_type"], "application/x-openvpn-profile")
            body = f["content"].decode("utf-8")
            self.assertIn("<auth-user-pass>\nuser12345\nAb12cd34\n</auth-user-pass>", body)
            self.assertNotRegex(body, r"(?m)^[ \t]*auth-user-pass[ \t]*$")
            self.assertNotIn("auth-nocache", body)
            self.assertNotIn("BEGIN ENCRYPTED PRIVATE KEY", body)
            served = self.c.get("/c/%s/%s.ovpn" % (token, f["slug"]), headers=self.headers)
            self.assertEqual(served.status_code, 200)
            # Email attachments add an OpenVPN Connect friendly-name comment;
            # the /c download is the same profile without that line.
            name = f["filename"][:-5] if f["filename"].endswith(".ovpn") else f["filename"]
            prefix = "# OVPN_ACCESS_SERVER_FRIENDLY_NAME=%s\n" % name
            self.assertTrue(body.startswith(prefix), f["filename"])
            self.assertEqual(served.content, body[len(prefix):].encode("utf-8"))
        self.assertIn("remote s7.example.test", files[6]["content"].decode())
        for p in self.prof.iterdir():
            disk = p.read_text(encoding="utf-8")
            self.assertNotIn("user12345", disk)
            self.assertNotIn("<auth-user-pass>", disk)

    def test_no_attachments_for_bad_orders(self):
        for kw in ({"status": "pending"}, {"password": ""}, {"password": "Ab12\ncd34"},
                   {"username": "user\r123"}):
            oid, _ = _insert_order("19", **kw)
            order = db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True)
            self.assertEqual(profiles.order_attachments(order), [], kw)
        os.environ.pop("VIRANET_CLIENT_PROFILES_DIR", None)
        oid, _ = _insert_order("19")
        self.assertEqual(profiles.order_attachments(db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True)), [])

    def test_filename_username_is_sanitized(self):
        f = profiles.attachment_filename
        self.assertEqual(f("s1", "user12345"), "viranet-s1-user12345.ovpn")
        self.assertEqual(f("s3", "Ali.Reza_9-x"), "viranet-s3-Ali.Reza_9-x.ovpn")
        self.assertEqual(f("s2", 'a/b\\c"d e;f'), "viranet-s2-abcdef.ovpn")
        self.assertEqual(f("s1", "../..//x"), "viranet-s1-x.ovpn")
        self.assertEqual(f("s1", "علی"), "viranet-s1.ovpn")
        self.assertEqual(f("s1", "..--.."), "viranet-s1.ovpn")
        self.assertEqual(f("s1", ""), "viranet-s1.ovpn")
        self.assertEqual(f("s1", None), "viranet-s1.ovpn")
        self.assertEqual(f("s1", "u" * 100), "viranet-s1-%s.ovpn" % ("u" * 40))
        self.assertEqual(f("s9", "user12345"), "")
        self.assertEqual(f("../s1", "user12345"), "")


    def test_with_friendly_name(self):
        body = "client\nremote s1.example.test 1194\n"
        self.assertEqual(
            profiles.with_friendly_name(body, "viranet-s1-user12345"),
            "# OVPN_ACCESS_SERVER_FRIENDLY_NAME=viranet-s1-user12345\n" + body,
        )
        already = "# OVPN_ACCESS_SERVER_FRIENDLY_NAME=keep-me\n" + body
        self.assertEqual(profiles.with_friendly_name(already, "viranet-s1-other"), already)
        self.assertEqual(
            profiles.with_friendly_name(body, "viranet-s1-a/b c"),
            "# OVPN_ACCESS_SERVER_FRIENDLY_NAME=viranet-s1-abc\n" + body,
        )
        self.assertEqual(profiles.with_friendly_name(body, ""), body)
        self.assertEqual(profiles.with_friendly_name(body, None), body)
        self.assertEqual(profiles.with_friendly_name("", "viranet-s1-user12345"), "")
        self.assertEqual(profiles.with_friendly_name(None, "viranet-s1-user12345"), None)

    def test_attachments_include_connect_friendly_name(self):
        oid, _ = _insert_order("19")
        files = profiles.order_attachments(db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True))
        self.assertEqual(len(files), 2)
        for f in files:
            body = f["content"].decode("utf-8")
            name = f["filename"][:-5]
            self.assertEqual(name, "viranet-%s-user12345" % f["slug"])
            self.assertTrue(body.startswith("# OVPN_ACCESS_SERVER_FRIENDLY_NAME=%s\n" % name))
        oid, _ = _insert_order("19", username="کاربر")
        files = profiles.order_attachments(db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True))
        for f in files:
            body = f["content"].decode("utf-8")
            name = f["filename"][:-5]
            self.assertEqual(name, "viranet-%s" % f["slug"])
            self.assertTrue(body.startswith("# OVPN_ACCESS_SERVER_FRIENDLY_NAME=%s\n" % name))

    def test_non_ascii_username_falls_back_everywhere(self):
        oid, token = _insert_order("19", username="کاربر")
        files = profiles.order_attachments(db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True))
        self.assertEqual([x["filename"] for x in files], ["viranet-s1.ovpn", "viranet-s2.ovpn"])
        r = self.c.get("/c/%s/s1.ovpn" % token, headers=self.headers)
        self.assertEqual(r.status_code, 200)
        self.assertIn('filename="viranet-s1.ovpn"', r.headers.get("content-disposition", ""))

    def test_bad_template_slot_is_skipped(self):
        (self.prof / "new-2.ovpn").write_text("client\nremote x 1194\n", encoding="utf-8")
        oid, _ = _insert_order("19")
        files = profiles.order_attachments(db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True))
        self.assertEqual([f["slug"] for f in files], ["s1"])

    def test_landing_and_ovpn_headers(self):
        _, token = _insert_order("19")
        landing = self.c.get("/c/%s/s1" % token, headers=self.headers)
        self.assertEqual(landing.status_code, 200, landing.text[:200])
        self.assertIn("text/html", landing.headers.get("content-type", ""))
        self.assertIn("افزودن به OpenVPN Connect", landing.text)
        self.assertIn("دانلود فایل کانفیگ", landing.text)
        self.assertIn("openvpn://import-profile/https://shop.test/c/%s/s1.ovpn" % token, landing.text)
        self.assertIn("این فایل شخصی است", landing.text)
        self.assertIn("به‌اشتراک نگذارید", landing.text)
        self.assertNotIn("را در OpenVPN وارد کنید", landing.text)
        self.assertNotIn("user12345", landing.text)
        self.assertNotIn("Ab12cd34", landing.text)
        self.assertNotIn("passphrase", landing.text.lower())
        self.assertNotIn("VIRANET_OVPN", landing.text)
        ovpn = self.c.get("/c/%s/s1.ovpn" % token, headers=self.headers)
        self.assertEqual(ovpn.status_code, 200)
        self.assertEqual(ovpn.headers.get("content-type", "").split(";")[0], "application/x-openvpn-profile")
        self.assertIn("attachment", ovpn.headers.get("content-disposition", ""))
        self.assertIn('filename="viranet-s1-user12345.ovpn"', ovpn.headers.get("content-disposition", ""))
        self.assertEqual(ovpn.headers.get("cache-control"), "no-store")
        body = ovpn.text
        self.assertIn("remote mr.example.test 1194 udp", body)
        self.assertIn("BEGIN CERTIFICATE", body)
        self.assertIn("<auth-user-pass>\nuser12345\nAb12cd34\n</auth-user-pass>", body)
        self.assertNotRegex(body, r"(?m)^[ \t]*auth-user-pass[ \t]*$")
        self.assertNotIn("auth-nocache", body)
        self.assertNotIn("BEGIN ENCRYPTED PRIVATE KEY", body)
        self.assertNotIn("askpass", body)
        self.assertNotIn("passphrase", body.lower())
        disk = (self.prof / "new-1.ovpn").read_text(encoding="utf-8")
        self.assertIn("auth-user-pass\n", disk)
        self.assertNotIn("<auth-user-pass>", disk)
        self.assertNotIn("user12345", disk)
        self.assertNotIn("Ab12cd34", disk)

    def test_wrong_token_is_404(self):
        _insert_order("19")
        r = self.c.get("/c/%s/s1" % secrets.token_urlsafe(16), headers=self.headers)
        self.assertEqual(r.status_code, 404)

    def test_non_done_order_is_404(self):
        _, token = _insert_order("19", status="pending")
        self.assertEqual(self.c.get("/c/%s/s1" % token, headers=self.headers).status_code, 404)

    def test_old_order_still_works(self):
        # Links have no TTL: a long-completed order, and one with no completed_at, must still serve.
        _, token = _insert_order("19", completed_at=time.time() - 400 * 86400)
        r = self.c.get("/c/%s/s1.ovpn" % token, headers=self.headers)
        self.assertEqual(r.status_code, 200)
        self.assertIn("<auth-user-pass>", r.text)
        _, token2 = _insert_order("19", completed_at=None)
        self.assertEqual(self.c.get("/c/%s/s1.ovpn" % token2, headers=self.headers).status_code, 200)

    def test_server_allowlist(self):
        _, token = _insert_order("19")
        self.assertEqual(self.c.get("/c/%s/s3" % token, headers=self.headers).status_code, 404)
        self.assertEqual(self.c.get("/c/%s/s7" % token, headers=self.headers).status_code, 404)
        self.assertEqual(self.c.get("/c/%s/../old-1" % token, headers=self.headers).status_code, 404)
        _, tok7 = _insert_order("11")
        self.assertEqual(self.c.get("/c/%s/s7.ovpn" % tok7, headers=self.headers).status_code, 200)
        self.assertEqual(self.c.get("/c/%s/s8" % tok7, headers=self.headers).status_code, 404)
        _, tok_wg = _insert_order("59")
        self.assertEqual(self.c.get("/c/%s/s1" % tok_wg, headers=self.headers).status_code, 404)

    def test_other_host_is_404(self):
        _, token = _insert_order("19")
        self.assertEqual(self.c.get("/c/%s/s1" % token, headers={"host": "evil.test"}).status_code, 404)

    def test_mail_attaches_profiles_and_has_no_profile_links(self):
        oid, token = _insert_order("19")
        captured = {}

        def fake_send(to, subject, text, html=None, attachments=None):
            captured.update(text=text, html=html, attachments=attachments)
            return True

        with mock.patch("app.mailer.send", fake_send):
            orders.maybe_mail(db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True))
        self.assertEqual(int(db.q("SELECT mailed FROM orders WHERE id=?", (oid,), one=True)["mailed"]), 1)
        att = captured["attachments"]
        self.assertEqual([a["filename"] for a in att], ["viranet-s1-user12345.ovpn", "viranet-s2-user12345.ovpn"])
        for a in att:
            self.assertEqual(a["content_type"], "application/x-openvpn-profile")
            self.assertIn(b"<auth-user-pass>\nuser12345\nAb12cd34\n</auth-user-pass>", a["content"])
        self.assertIn("نرم‌افزار ویرانت", captured["text"])
        self.assertIn("نسخهٔ سیستم‌عامل‌های دیگر به‌زودی.", captured["text"])
        self.assertIn("OpenVPN رسمی", captured["text"])
        self.assertIn("https://openvpn.net/client/", captured["text"])
        self.assertIn("https://play.google.com/store/apps/details?id=net.openvpn.openvpn", captured["text"])
        self.assertIn("id590379981", captured["text"])
        self.assertIn("de.blinkt.openvpn", captured["text"])
        for body in (captured["text"], captured["html"]):
            self.assertNotIn("/c/", body)
            self.assertNotIn(token, body)
            self.assertIn("viranet-s1-user12345.ovpn", body)
            self.assertIn("viranet-s2-user12345.ovpn", body)
            self.assertNotIn("viranet-s3", body)
            self.assertIn("پیوست همین نامه", body)
            self.assertIn("OpenVPN Connect", body)
            self.assertIn("شخصی هستند", body)
            self.assertIn("اعتبار اکانت از اولین اتصال ۳۰ روز است.", body)
            self.assertIn("user12345", body)
            self.assertIn("Ab12cd34", body)
            self.assertNotIn("VIRANET_OVPN", body)
            self.assertNotIn("passphrase", body.lower())
        self.assertIn("لینوکس (خط فرمان)", captured["html"])
        note = "همچنین می‌توانید از نام کاربری و پسورد، جهت اتصال از طریق نرم‌افزار اختصاصی ویرانت استفاده کنید"
        for body in (captured["text"], captured["html"]):
            self.assertEqual(body.count(note), 1)
            self.assertNotIn("وارد کنید", body)
            self.assertNotIn("دکمه‌های سرور", body)
            self.assertNotIn("آن‌ها را از قبل در خود دارند", body)

    def test_wireguard_mail_has_no_attachments(self):
        oid, _ = _insert_order("59")
        captured = {}
        with mock.patch("app.mailer.send", lambda to, subject, text, html=None, attachments=None:
                        captured.update(text=text, html=html, attachments=attachments) or True):
            orders.maybe_mail(db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True))
        self.assertEqual(captured["attachments"], [])
        self.assertNotIn(".ovpn", captured["html"])
        self.assertNotIn(".ovpn", captured["text"])

    def test_mailer_builds_mixed_message_with_ovpn_parts(self):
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

        oid, _ = _insert_order("11")
        files = profiles.order_attachments(db.q("SELECT * FROM orders WHERE id=?", (oid,), one=True))
        os.environ["RESEND_API_KEY"] = "re_test_secret_value"
        try:
            with mock.patch("app.mailer.smtplib.SMTP", FakeSMTP):
                ok = mailer.send("buyer@example.test", "اکانت جدید ویرانت", "متن", html="<p>x</p>",
                                 attachments=[{k: f[k] for k in ("filename", "content", "content_type")}
                                              for f in files])
        finally:
            os.environ.pop("RESEND_API_KEY", None)
        self.assertTrue(ok)
        msg = captured["msg"]
        self.assertEqual(msg.get_content_type(), "multipart/mixed")
        self.assertTrue(msg["Date"])
        self.assertTrue(msg["Message-ID"])
        parts = list(msg.iter_parts())
        self.assertEqual(parts[0].get_content_type(), "multipart/alternative")
        atts = list(msg.iter_attachments())
        self.assertEqual(len(atts), 7)
        for a, f in zip(atts, files):
            self.assertEqual(a.get_content_type(), "application/x-openvpn-profile")
            self.assertEqual(a.get_filename(), f["filename"])
            self.assertEqual(a.get_content(), f["content"])
        self.assertLess(len(msg.as_bytes()), 200 * 1024)

    def test_mailer_rejects_bad_attachment(self):
        os.environ["RESEND_API_KEY"] = "re_test_secret_value"
        try:
            with mock.patch("app.mailer.smtplib.SMTP", side_effect=AssertionError("no send")):
                self.assertFalse(mailer.send("a@b.test", "s", "t", attachments=[
                    {"filename": "../x.ovpn", "content": b"x", "content_type": "application/x-openvpn-profile"}]))
                self.assertFalse(mailer.send("a@b.test", "s", "t", attachments=[
                    {"filename": "x.ovpn", "content": "str", "content_type": "application/x-openvpn-profile"}]))
        finally:
            os.environ.pop("RESEND_API_KEY", None)

    def test_newline_in_credentials_is_404(self):
        _, token = _insert_order("19", password="Ab12\ncd34")
        self.assertEqual(self.c.get("/c/%s/s1.ovpn" % token, headers=self.headers).status_code, 404)
        self.assertEqual(self.c.get("/c/%s/s1" % token, headers=self.headers).status_code, 404)
        _, token2 = _insert_order("19", username="user\r123")
        self.assertEqual(self.c.get("/c/%s/s1.ovpn" % token2, headers=self.headers).status_code, 404)

    def test_empty_credentials_are_404(self):
        _, token = _insert_order("19", password="")
        self.assertEqual(self.c.get("/c/%s/s1.ovpn" % token, headers=self.headers).status_code, 404)
        _, token2 = _insert_order("19", result=json.dumps({"username": "user12345"}, ensure_ascii=False))
        self.assertEqual(self.c.get("/c/%s/s1.ovpn" % token2, headers=self.headers).status_code, 404)
        # Username column alone is not enough when result has no password.
        _, token3 = _insert_order("19", result=json.dumps({}, ensure_ascii=False))
        self.assertEqual(self.c.get("/c/%s/s1.ovpn" % token3, headers=self.headers).status_code, 404)

    def test_embed_requires_single_bare_auth_line(self):
        (self.prof / "new-1.ovpn").write_text(
            _fake_profile("mr.example.test").replace("auth-user-pass\n", ""),
            encoding="utf-8",
        )
        _, token = _insert_order("19")
        self.assertEqual(self.c.get("/c/%s/s1.ovpn" % token, headers=self.headers).status_code, 404)


if __name__ == "__main__":
    unittest.main()
