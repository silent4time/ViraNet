"""Admin panel: CSRF is required, login is rate-limited, uploads stay inside the data dir."""
import io, os, struct, tempfile, unittest, zlib
from unittest import mock
from urllib.parse import unquote

from fastapi.testclient import TestClient

os.environ.setdefault("VIRANET_DATA_DIR", tempfile.mkdtemp(prefix="viranet-admin-"))
os.environ.setdefault("VIRANET_COOKIE_INSECURE", "1")

from admintest import headers, login, token
from app import db, gateway, main, orders, updater


def png(w, h, color=b"\x11\x22\x33"):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + color * w for _ in range(h))
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


class AdminPanelTests(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(main.app)
        main._admin_fail.reset()
        main._invalidate_shop()

    def test_post_without_csrf_is_refused(self):
        login(self.c, "admin", "secret12345")
        db.put("app_name", "viranet")
        r = self.c.post("/admin/settings", data={"app_name": "changed"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertIn("نشست", unquote(r.headers["location"]))
        self.assertEqual(db.get("app_name"), "viranet")

    def test_login_is_rate_limited_without_sleeping_the_worker(self):
        if not db.get("_admin_user"):
            salt = "zz"
            db.put("_admin_user", "panel")
            db.put("_admin_salt", salt)
            db.put("_admin_hash", main.pw_hash("secret12345", salt))
        tok = token(self.c)
        for _ in range(5):
            r = self.c.post("/admin/login", data={"username": "panel", "password": "wrong-pass"},
                            headers={"X-CSRF-Token": tok}, follow_redirects=False)
            self.assertIn("اشتباه", unquote(r.headers["location"]))
        blocked = self.c.post("/admin/login", data={"username": "panel", "password": "secret12345"},
                              headers={"X-CSRF-Token": tok}, follow_redirects=False)
        self.assertIn("تلاش", unquote(blocked.headers["location"]))
        self.assertNotEqual(self.c.get("/admin", follow_redirects=False).status_code, 200)
        main._admin_fail.reset()
        ok = login(self.c, "panel", "secret12345")
        self.assertTrue(ok.headers["location"].endswith("/admin"))

    def test_desk_does_not_call_github(self):
        login(self.c, "panel", "secret12345")
        with mock.patch.object(updater, "latest", side_effect=AssertionError("github")):
            page = self.c.get("/admin")
        self.assertEqual(page.status_code, 200)
        self.assertIn("میز کار", page.text)

    def test_ovpn_upload_is_capped_and_ignores_the_filename(self):
        login(self.c, "panel", "secret12345")
        big = b"remote evil.example 1194 udp\n" + b"a" * 200_000
        rej = self.c.post("/admin/servers", data={"group_code": "old", "name": "x", "sort": "1"},
                          files={"file": ("../../etc/passwd", io.BytesIO(big), "text/plain")},
                          headers=headers(self.c), follow_redirects=False)
        self.assertIn("معتبر نیست", unquote(rej.headers["location"]))
        self.assertFalse((db.DATA_DIR / "passwd").exists())
        self.assertFalse((db.DATA_DIR / ".." / "passwd").exists())
        rows = db.q("SELECT id FROM servers WHERE name=?", ("x",))
        self.assertEqual(rows, [])

    def test_icon_must_be_a_small_png(self):
        login(self.c, "panel", "secret12345")
        bad = self.c.post("/admin/settings", data={"app_name": "viranet"},
                          files={"app_icon": ("../../x.png", io.BytesIO(b"\x89PNG\r\n\x1a\nnot-really"), "image/png")},
                          headers=headers(self.c), follow_redirects=False)
        self.assertIn("PNG", unquote(bad.headers["location"]))
        self.assertFalse((db.DATA_DIR / "app_icon.png").exists())
        self.assertFalse((db.DATA_DIR / "x.png").exists())
        ok = self.c.post("/admin/settings", data={"app_name": "viranet"},
                         files={"app_icon": ("a.png", io.BytesIO(png(32, 32)), "image/png")},
                         headers=headers(self.c), follow_redirects=False)
        self.assertIn("ذخیره", unquote(ok.headers["location"]))
        icon = db.DATA_DIR / "app_icon.png"
        self.assertTrue(icon.is_file() and not icon.is_symlink())
        self.assertTrue(icon.read_bytes().startswith(b"\x89PNG"))

    def test_sale_rev_is_local_and_moves_for_an_order_or_manual_sale(self):
        login(self.c, "panel", "secret12345")
        quiet = mock.patch.multiple(
            gateway,
            health=mock.Mock(side_effect=AssertionError("health")),
            ops=mock.Mock(side_effect=AssertionError("ops")),
            create=mock.Mock(side_effect=AssertionError("create")),
            renew=mock.Mock(side_effect=AssertionError("renew")),
            place_order=mock.Mock(side_effect=AssertionError("place")),
            services=mock.Mock(side_effect=AssertionError("services")),
            balance=mock.Mock(side_effect=AssertionError("balance")),
        )
        with quiet:
            anon = TestClient(main.app).get("/admin/api/sale-rev", follow_redirects=False)
            self.assertEqual(anon.status_code, 303)
            self.assertIn("/admin/login", anon.headers.get("location", ""))
            first = self.c.get("/admin/api/sale-rev")
            self.assertEqual(first.status_code, 200)
            before = first.json()["rev"]
            self.assertIsInstance(before, str)
            plan = db.q("SELECT id FROM plans WHERE enabled=1", one=True)
            orders.create("new", plan["id"], "", "123456", "1234")
            after_order = self.c.get("/admin/api/sale-rev").json()["rev"]
            self.assertNotEqual(after_order, before)
            main._note_manual_sale()
            after_manual = self.c.get("/admin/api/sale-rev").json()["rev"]
            self.assertNotEqual(after_manual, after_order)


if __name__ == "__main__":
    unittest.main()
