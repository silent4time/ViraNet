"""Customer shop (/shop): served only on the configured shop domain, assets public, no secrets on the page."""
import os, tempfile, unittest
os.environ["VIRA_DATA_DIR"] = tempfile.mkdtemp()
os.environ.setdefault("VIRANET_COOKIE_INSECURE", "1")
from fastapi.testclient import TestClient
from app import main, bot, db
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


if __name__ == "__main__":
    unittest.main()
