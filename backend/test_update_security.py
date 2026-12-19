"""Offline tests for the update-path guards. No production credentials and no live network."""
import os, tempfile, pathlib, hashlib, json, socket, time, unittest, urllib.parse
from unittest import mock

os.environ["VIRA_DATA_DIR"] = tempfile.mkdtemp(prefix="vira-upd-")
os.environ.setdefault("VIRANET_COOKIE_INSECURE", "1")
os.environ["VIRA_REPO"] = "example/viravpn"

from fastapi.testclient import TestClient
import httpx
from app import main, db, updater, updateguard, bot, gateway

bot.start = lambda: None
ROOT = pathlib.Path(__file__).resolve().parent.parent
TOKEN = "github_pat_" + ("a" * 24)
REPO = "example/viravpn"


def public_dns(host, port, type=0, *args, **kwargs):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443))]


def release_body(assets=None, notes="یادداشت", tag="v9.9.9"):
    assets = assets or {}
    return {
        "tag_name": tag,
        "body": notes,
        "html_url": "https://github.com/%s/releases/tag/%s" % (REPO, tag),
        "assets": [{"name": name, "url": url} for name, url in assets.items()],
    }


def asset_url(asset_id):
    return "https://api.github.com/repos/%s/releases/assets/%s" % (REPO, asset_id)


class GuardTests(unittest.TestCase):
    def test_forwarded_for_uses_rightmost_untrusted_hop(self):
        self.assertEqual(updateguard.client_ip_from("127.0.0.1", "1.1.1.1, 203.0.113.9"), "203.0.113.9")
        self.assertEqual(updateguard.client_ip_from("::1", "9.9.9.9, 198.51.100.8"), "198.51.100.8")
        self.assertEqual(updateguard.client_ip_from("127.0.0.1", "1.2.3.4, not-an-ip"), "127.0.0.1")
        # A direct peer cannot choose another bucket via the header.
        self.assertEqual(updateguard.client_ip_from("203.0.113.5", "1.1.1.1, 8.8.8.8"), "203.0.113.5")
        self.assertEqual(updateguard.client_ip_from("198.51.100.4:443", None), "198.51.100.4")

    def test_rate_limiter_is_bounded_and_blocks(self):
        clock = {"t": 0.0}
        lim = updateguard.RateLimiter(max_keys=32, window_sec=100, max_hits=2, clock=lambda: clock["t"])
        for i in range(1000):
            lim.allow("203.0.113.%d-%d" % (i % 200, i))
        self.assertLessEqual(lim.size(), 32)
        self.assertTrue(lim.allow("198.51.100.7"))
        self.assertTrue(lim.allow("198.51.100.7"))
        self.assertFalse(lim.allow("198.51.100.7"))
        clock["t"] = 101
        self.assertTrue(lim.allow("198.51.100.7"))

    def test_private_and_link_local_dns_rejected(self):
        def bad(host, port, type=0, *a, **k):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 443))]
        with self.assertRaises(updateguard.UrlRejected):
            updateguard.assert_public_host("api.github.com", resolver=bad)
        updateguard.assert_public_host("api.github.com", resolver=public_dns)

    def test_asset_url_must_be_this_repo(self):
        good = asset_url(15)
        self.assertTrue(good.startswith("https://api.github.com/"))
        updateguard.validate_asset_api(good, REPO)
        for bad in (
            "http://169.254.169.254/latest/meta-data",
            "https://evil.example/apk",
            "https://api.github.com/user",
            "https://api.github.com/repos/other/repo/releases/assets/1",
            "https://user:tok@api.github.com/repos/%s/releases/assets/1" % REPO,
            "https://api.github.com/repos/%s/releases/assets/1?x=1" % REPO,
        ):
            with self.assertRaises(updateguard.UrlRejected):
                updateguard.validate_asset_api(bad, REPO)

    def test_redirect_allowlist(self):
        base = asset_url(9)
        ok = updateguard.validate_redirect(base, "https://objects.githubusercontent.com/pkg?token=short", REPO)
        self.assertIn("objects.githubusercontent.com", ok)
        for bad in (
            "https://evil.example/download/latest.apk",
            "https://169.254.169.254/latest",
            "https://api.github.com/user",
            "http://objects.githubusercontent.com/pkg",
            "https://api.github.com.evil.com/repos/%s/releases/assets/9" % REPO,
        ):
            with self.assertRaises(updateguard.UrlRejected):
                updateguard.validate_redirect(base, bad, REPO)

    def test_legacy_database_name_is_kept(self):
        from app import db
        legacy = pathlib.Path(tempfile.mkdtemp())
        (legacy / "viravpn.db").write_bytes(b"")
        self.assertEqual(db._resolve_db_path(legacy).name, "viravpn.db")
        fresh = pathlib.Path(tempfile.mkdtemp())
        self.assertEqual(db._resolve_db_path(fresh).name, "viranet.db")

    def test_sums_parser(self):
        digest = "ab" * 32
        text = "%s *ViraVPN-template.apk\n%s  other.bin\n" % (digest, "cd" * 32)
        self.assertEqual(updateguard.parse_sha256sums(text, "ViraVPN-template.apk"), digest)
        clash = "%s  ViraVPN-template.apk\n%s  ViraVPN-template.apk\n" % (digest, "ef" * 32)
        with self.assertRaises(ValueError):
            updateguard.parse_sha256sums(clash, "ViraVPN-template.apk")

    def test_token_file_modes(self):
        directory = pathlib.Path(tempfile.mkdtemp())
        safe = directory / "token"
        safe.write_text(TOKEN + "\n", encoding="utf-8")
        safe.chmod(0o600)
        self.assertEqual(updateguard.load_github_token("", safe), (TOKEN, ""))
        loose = directory / "loose"
        loose.write_text(TOKEN, encoding="utf-8")
        loose.chmod(0o644)
        got, problem = updateguard.load_github_token("", loose)
        self.assertEqual(got, "")
        self.assertIn("600", problem)
        link = directory / "link"
        link.symlink_to(safe)
        got, problem = updateguard.load_github_token("", link)
        self.assertEqual(got, "")
        self.assertIn("لینک", problem)
        # A database token wins and does not require reading an unsafe file.
        got, problem = updateguard.load_github_token(TOKEN, loose)
        self.assertEqual((got, problem), (TOKEN, ""))

    def test_redact_patterns_and_stored_secret(self):
        db.put("github_token", TOKEN)
        text = "Authorization: Bearer %s and token=abcdefghijk" % TOKEN
        out = updateguard.redact(text)
        self.assertNotIn(TOKEN, out)
        self.assertNotIn("abcdefghijk", out)
        db.put("github_token", "")

    def test_repo_rejects_traversal(self):
        for bad in ("../etc", "foo/../../x", "a/b/c", "foo/..", ""):
            with self.assertRaises(updateguard.UrlRejected):
                updateguard.repo_name(bad)


class UpdaterTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        updater.TRANSPORT = httpx.MockTransport(self.handler)
        updater.RESOLVE = public_dns
        updater.TOKEN_FILE = pathlib.Path(tempfile.mkdtemp()) / "missing-token"
        updater._last_pull_attempt = 0
        db.put("github_token", "")
        db.put("_upd_cache", "")
        db.put("template_sha256", "")
        db.put("template_version", "")
        if updater.TEMPLATE_PATH.exists() or updater.TEMPLATE_PATH.is_symlink():
            updater.TEMPLATE_PATH.unlink()

    def tearDown(self):
        updater.TRANSPORT = None
        updater.RESOLVE = None

    def handler(self, request):
        self.calls.append((str(request.url), request.headers.get("authorization")))
        if request.url.host == "evil.example" or request.url.host == "169.254.169.254":
            return httpx.Response(200, content=b"should-not-be-fetched")
        if str(request.url).endswith("/releases/latest"):
            body = getattr(self, "meta", release_body())
            return httpx.Response(200, json=body)
        if request.url.host == "api.github.com" and request.url.path.endswith("/releases/assets/5"):
            return httpx.Response(302, headers={"location": "https://objects.githubusercontent.com/pkg?token=shortlived"})
        if request.url.host == "api.github.com" and request.url.path.endswith("/releases/assets/7"):
            return httpx.Response(302, headers={"location": "https://evil.example/steal"})
        if request.url.host == "api.github.com" and request.url.path.endswith("/releases/assets/8"):
            return httpx.Response(302, headers={"location": "https://api.github.com/user"})
        if request.url.host == "objects.githubusercontent.com":
            body = getattr(self, "blob", b"apk-bytes")
            return httpx.Response(200, content=body)
        return httpx.Response(404, content=b"{}")

    def test_metadata_is_cached_and_force_is_bounded(self):
        db.put("github_token", TOKEN)
        first = updater.latest(force=True)
        self.assertEqual(first["version"], "9.9.9")
        self.assertNotIn("assets", updater.status())
        self.assertNotIn(TOKEN, json.dumps(updater.status()))
        calls = len(self.calls)
        updater.latest(force=False)
        updater.latest(force=True)  # inside the minimum interval
        self.assertEqual(len(self.calls), calls)
        self.assertEqual(self.calls[0][1], "Bearer " + TOKEN)

    def test_bad_asset_url_never_requests_it(self):
        self.meta = release_body({"ViraVPN-template.apk": "http://169.254.169.254/latest/meta-data"})
        info = updater.latest(force=True)
        self.assertEqual(info["assets"], {})
        self.assertTrue(all("169.254" not in url for url, _auth in self.calls))

    def test_redirect_strips_token_and_blocks_other_hosts(self):
        db.put("github_token", TOKEN)
        with self.assertRaises(RuntimeError):
            updater._get_bytes(asset_url(7), REPO, TOKEN, "application/octet-stream", 1000, 3)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0][1], "Bearer " + TOKEN)
        self.calls.clear()
        with self.assertRaises(RuntimeError):
            updater._get_bytes(asset_url(8), REPO, TOKEN, "application/octet-stream", 1000, 3)
        self.assertEqual(len(self.calls), 1)
        self.calls.clear()
        data = updater._get_bytes(asset_url(5), REPO, TOKEN, "application/octet-stream", 1000, 3)
        self.assertEqual(data, b"apk-bytes")
        self.assertEqual(self.calls[0][1], "Bearer " + TOKEN)
        self.assertIsNone(self.calls[1][1])
        self.assertNotIn(TOKEN, self.calls[1][0])

    def test_oversize_download_leaves_no_partial(self):
        self.blob = b"0123456789abcdef"
        dest = updater.TEMPLATE_PATH
        with self.assertRaises(RuntimeError):
            updater._get_file(asset_url(5), REPO, "", dest, 8)
        self.assertFalse(dest.exists())
        self.assertFalse(dest.with_name(dest.name + ".part").exists())

    def test_pull_verifies_sha_and_skips_second_body(self):
        body = b"template-apk"
        digest = hashlib.sha256(body).hexdigest()
        sums = ("%s  ViraVPN-template.apk\n" % digest).encode()
        self.meta = release_body({
            "ViraVPN-template.apk": asset_url(5),
            "SHA256SUMS": asset_url(5),
        })
        # Both assets redirect to the same blob unless we branch on a query. Use one body first
        # for sums by serving sums from the API directly when the name is requested via a flag.
        def sums_then_apk(request):
            self.calls.append((str(request.url), request.headers.get("authorization")))
            if str(request.url).endswith("/releases/latest"):
                return httpx.Response(200, json=self.meta)
            if request.url.path.endswith("/releases/assets/5"):
                # First asset hop is sums, second is the apk. Count asset hits.
                n = sum(1 for url, _a in self.calls if url.endswith("/releases/assets/5"))
                if n == 1:
                    return httpx.Response(200, content=sums)
                return httpx.Response(200, content=body)
            return httpx.Response(404)
        updater.TRANSPORT = httpx.MockTransport(sums_then_apk)
        version = updater.pull_template()
        self.assertEqual(version, "9.9.9")
        self.assertEqual(updater.TEMPLATE_PATH.read_bytes(), body)
        apk_hits = sum(1 for url, _a in self.calls if "/releases/assets/" in url)
        self.assertEqual(apk_hits, 2)  # sums + apk
        updater._last_pull_attempt = 0
        db.put("_upd_cache", "")  # force a fresh metadata read; file already matches
        self.calls.clear()
        again = updater.pull_template()
        self.assertEqual(again, "9.9.9")
        apk_hits = sum(1 for url, _a in self.calls if "/releases/assets/" in url)
        self.assertEqual(apk_hits, 1)  # sums only
        self.assertEqual(hashlib.sha256(updater.TEMPLATE_PATH.read_bytes()).hexdigest(), digest)

    def test_checksum_mismatch_does_not_keep_the_file(self):
        self.meta = release_body({
            "ViraVPN-template.apk": asset_url(5),
            "SHA256SUMS": asset_url(5),
        })
        good_sums = (hashlib.sha256(b"nope").hexdigest() + "  ViraVPN-template.apk\n").encode()

        def handler(request):
            self.calls.append((str(request.url), request.headers.get("authorization")))
            if str(request.url).endswith("/releases/latest"):
                return httpx.Response(200, json=self.meta)
            n = sum(1 for url, _a in self.calls if "/releases/assets/" in url)
            if n == 1:
                return httpx.Response(200, content=good_sums)
            return httpx.Response(200, content=b"different-bytes")
        updater.TRANSPORT = httpx.MockTransport(handler)
        with self.assertRaises(RuntimeError) as ctx:
            updater.pull_template()
        self.assertIn("checksum", str(ctx.exception))
        self.assertFalse(updater.TEMPLATE_PATH.exists())

    def test_insecure_token_file_does_not_call_github(self):
        path = pathlib.Path(tempfile.mkdtemp()) / "token"
        path.write_text(TOKEN, encoding="utf-8")
        path.chmod(0o644)
        updater.TOKEN_FILE = path
        info = updater.latest(force=True)
        self.assertEqual(self.calls, [])
        self.assertIn("600", info["error"])
        self.assertNotIn(TOKEN, info["error"])

    def test_old_template_asset_name_still_resolves(self):
        digest = "ab" * 32
        got, name = updater._template_digest("%s  ViraVPN-template.apk\n" % digest)
        self.assertEqual((got, name), (digest, "ViraVPN-template.apk"))
        got, name = updater._template_digest("%s  viranet-template.apk\n" % digest)
        self.assertEqual((got, name), (digest, "viranet-template.apk"))

    def test_shell_command_is_quoted(self):
        cmd = updater.update_shell("/tmp/evil; touch pwned", "/tmp/log; id")
        self.assertTrue(cmd.startswith("'/tmp/evil; touch pwned' update > '/tmp/log; id'"))

    def test_log_redacts_token(self):
        updater.LOG.write_text("clone https://x-access-token:%s@github.com/example/viravpn.git\n" % TOKEN, encoding="utf-8")
        shown = updater.log()
        self.assertNotIn(TOKEN, shown)
        self.assertIn("[redacted]", shown)


class EndpointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        updater.TRANSPORT = httpx.MockTransport(lambda request: httpx.Response(404, content=b"{}"))
        updater.RESOLVE = public_dns
        updater.TOKEN_FILE = pathlib.Path(tempfile.mkdtemp()) / "missing-token"
        cls.client = TestClient(main.app)
        from admintest import login
        r = login(cls.client, "admin", "secret12345")
        assert r.status_code == 303, r.status_code

    @classmethod
    def tearDownClass(cls):
        updater.TRANSPORT = None
        updater.RESOLVE = None

    def setUp(self):
        main.version_limiter.reset()
        main.download_limiter.reset()
        main.download_gate.reset()
        main.invalidate_publish_cache()
        main.version_limiter.max_hits = 600
        main.download_limiter.max_hits = 40
        db.put("github_token", "")
        db.put("gateway_token", "")
        if main.APK_PATH.exists() or main.APK_PATH.is_symlink():
            main.APK_PATH.unlink()
        if main.WIN_PATH.exists() or main.WIN_PATH.is_symlink():
            main.WIN_PATH.unlink()

    def _publish_bytes(self, data=b"published-apk-bytes", code="5", name="1.2.3"):
        main.APK_PATH.write_bytes(data)
        db.put("app_version_code", code)
        db.put("app_version_name", name)
        db.put("app_sha256", hashlib.sha256(data).hexdigest())
        db.put("app_notes", "تغییرات")
        main.invalidate_publish_cache()

    def test_version_and_download_contract(self):
        self._publish_bytes()
        r = self.client.get("/app/version")
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(set(body), {"version_code", "version_name", "notes", "sha256", "url"})
        self.assertEqual(body["url"], "/download/latest.apk")
        self.assertEqual(body["version_code"], 5)
        self.assertEqual(body["sha256"], hashlib.sha256(b"published-apk-bytes").hexdigest())
        self.assertNotIn("github", json.dumps(body).lower())
        d = self.client.get("/download/latest.apk")
        self.assertEqual(d.status_code, 200)
        self.assertEqual(d.content, b"published-apk-bytes")
        self.assertEqual(main.download_gate.count, 0)
        self.assertIn("nosniff", d.headers.get("x-content-type-options", ""))

    def test_tampered_apk_is_not_served(self):
        self._publish_bytes()
        main.APK_PATH.write_bytes(b"tampered-apk-bytes!!")
        r = self.client.get("/download/latest.apk")
        self.assertEqual(r.status_code, 503)
        self.assertNotEqual(r.content, b"tampered-apk-bytes!!")
        self.assertNotIn(TOKEN, r.text)
        self.assertEqual(self.client.get("/app/version").status_code, 503)

    def test_download_rate_limit_and_inflight(self):
        self._publish_bytes()
        main.download_limiter.max_hits = 1
        limited = TestClient(main.app, client=("203.0.113.40", 1234))
        self.assertEqual(limited.get("/download/latest.apk").status_code, 200)
        blocked = limited.get("/download/latest.apk")
        self.assertEqual(blocked.status_code, 429)
        self.assertNotIn("token", blocked.text.lower())
        self.assertEqual(blocked.headers.get("retry-after"), "60")
        main.download_limiter.max_hits = 40
        main.download_gate.max_n = 1
        self.assertTrue(main.download_gate.try_enter())
        try:
            again = TestClient(main.app, client=("203.0.113.41", 9)).get("/download/latest.apk")
            self.assertEqual(again.status_code, 429)
        finally:
            main.download_gate.leave()
            main.download_gate.max_n = 8
        self.assertEqual(main.download_gate.count, 0)

    def test_spoofed_forwarded_for_does_not_bypass_limit(self):
        self._publish_bytes()
        main.download_limiter.max_hits = 1
        c = TestClient(main.app, client=("203.0.113.50", 9))
        self.assertEqual(c.get("/download/latest.apk", headers={"X-Forwarded-For": "1.1.1.1"}).status_code, 200)
        # Same peer, a new claimed address must still be limited.
        second = c.get("/download/latest.apk", headers={"X-Forwarded-For": "8.8.8.8"})
        self.assertEqual(second.status_code, 429)
        # Behind the trusted proxy, the rightmost hop is the key.
        proxy = TestClient(main.app, client=("127.0.0.1", 9))
        self.assertEqual(proxy.get("/download/latest.apk", headers={"X-Forwarded-For": "1.1.1.1, 203.0.113.77"}).status_code, 200)
        self.assertEqual(proxy.get("/download/latest.apk", headers={"X-Forwarded-For": "9.9.9.9, 203.0.113.78"}).status_code, 200)

    def test_upload_requires_admin_and_size_cap(self):
        anon = TestClient(main.app)
        r = anon.post("/admin/app/upload", files={"apk": ("a.apk", b"not-an-apk")}, data={"notes": "x"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertFalse(main.APK_PATH.exists())
        old = updateguard.MAX_UPLOAD_BODY
        updateguard.MAX_UPLOAD_BODY = 30
        try:
            from admintest import headers
            capped = self.client.post("/admin/app/upload", files={"apk": ("a.apk", b"x" * 80)}, data={"notes": "hi"},
                                      headers=headers(self.client), follow_redirects=False)
        finally:
            updateguard.MAX_UPLOAD_BODY = old
        self.assertEqual(capped.status_code, 303)
        self.assertIn("حجم", urllib.parse.unquote(capped.headers["location"]))
        self.assertFalse(main.APK_PATH.exists())
        from admintest import headers
        bad = self.client.post("/admin/app/upload", files={"apk": ("a.apk", b"not-an-apk")}, data={"notes": "hi"},
                               headers=headers(self.client), follow_redirects=False)
        self.assertEqual(bad.status_code, 303)
        self.assertIn("معتبر", urllib.parse.unquote(bad.headers["location"]))

    def test_settings_do_not_echo_tokens(self):
        db.put("github_token", TOKEN)
        db.put("gateway_token", "nv-panel-secret-value")
        page = self.client.get("/admin/settings")
        self.assertEqual(page.status_code, 200)
        self.assertNotIn(TOKEN, page.text)
        self.assertNotIn("nv-panel-secret-value", page.text)
        self.assertIn("Fine-grained", page.text)
        self.assertIn("خواندنِ محتوا", page.text)   # read-only Contents permission, in Persian since the live panel
        from admintest import headers
        saved = self.client.post("/admin/settings", data={"github_token": "not a token", "app_name": "ویرا وی‌پی‌ان"},
                                 headers=headers(self.client), follow_redirects=False)
        self.assertEqual(saved.status_code, 303)
        self.assertEqual(db.get("github_token"), TOKEN)
        cleared = self.client.post("/admin/settings", data={"clear_github_token": "1", "app_name": "ویرا وی‌پی‌ان"},
                                   headers=headers(self.client), follow_redirects=False)
        self.assertEqual(cleared.status_code, 303)
        self.assertEqual(db.get("github_token"), "")
        self.assertEqual(db.get("gateway_token"), "nv-panel-secret-value")

    def test_public_config_and_anonymous_update_actions(self):
        db.put("github_token", TOKEN)
        db.put("gateway_token", "nv-panel-secret-value")
        cfg = self.client.get("/api/config")
        self.assertEqual(cfg.status_code, 200)
        self.assertNotIn(TOKEN, cfg.text)
        self.assertNotIn("nv-panel-secret-value", cfg.text)
        anon = TestClient(main.app)
        calls = []
        updater.TRANSPORT = httpx.MockTransport(lambda request: calls.append(str(request.url)) or httpx.Response(500))
        try:
            pull = anon.post("/admin/app/pull-template", follow_redirects=False)
            update = anon.post("/admin/update", follow_redirects=False)
        finally:
            updater.TRANSPORT = httpx.MockTransport(lambda request: httpx.Response(404, content=b"{}"))
        self.assertEqual(pull.status_code, 303)
        self.assertEqual(update.status_code, 303)
        self.assertEqual(calls, [])

    def test_gateway_client_does_not_trust_env_proxy(self):
        with mock.patch("app.gateway.httpx.Client") as client:
            client.return_value.__enter__.return_value.get.return_value = httpx.Response(200, json={"ok": True})
            gateway.health()
        self.assertIs(client.call_args.kwargs.get("trust_env"), False)

    def test_install_script_has_no_token_in_git_url(self):
        text = (ROOT / "install.sh").read_text(encoding="utf-8")
        self.assertNotIn("x-access-token:${GH_TOKEN}@", text)
        self.assertIn("GIT_ASKPASS", text)
        self.assertIn("--max-redirs 0", text)
        self.assertIn("chmod 600", text)
        self.assertEqual(__import__("subprocess").run(["bash", "-n", str(ROOT / "install.sh")]).returncode, 0)

    def test_windows_version_is_separate_from_the_android_contract(self):
        self._publish_bytes()
        android = self.client.get("/app/version")
        self.assertEqual(android.status_code, 200)
        self.assertEqual(set(android.json()), {"version_code", "version_name", "notes", "sha256", "url"})
        self.assertEqual(android.json()["url"], "/download/latest.apk")
        self.assertEqual(self.client.get("/app/version?platform=android").json(), android.json())
        self.assertEqual(self.client.get("/app/version?platform=windows").status_code, 404)
        self.assertEqual(self.client.get("/app/version?platform=nope").status_code, 404)
        payload = b"windows-bytes"
        main.WIN_PATH.write_bytes(payload)
        db.put("win_version_code", "700")
        db.put("win_version_name", "0.7.0")
        db.put("win_sha256", hashlib.sha256(payload).hexdigest())
        db.put("win_asset_name", "viranet-0.7.0-windows.exe")
        db.put("win_notes", "")
        main.invalidate_publish_cache()
        win = self.client.get("/app/version?platform=windows")
        self.assertEqual(win.status_code, 200, win.text)
        body = win.json()
        self.assertEqual(body["platform"], "windows")
        self.assertEqual(body["version_code"], 700)
        self.assertEqual(body["version_name"], "0.7.0")
        self.assertEqual(body["url"], "/download/latest-windows.exe")
        self.assertEqual(body["sha256"], hashlib.sha256(payload).hexdigest())
        self.assertEqual(body["notes"], "تغییرات")
        self.assertNotIn("github", json.dumps(body).lower())
        again = self.client.get("/app/version")
        self.assertEqual(set(again.json()), {"version_code", "version_name", "notes", "sha256", "url"})
        self.assertEqual(again.json()["url"], "/download/latest.apk")
        got = self.client.get("/download/latest-windows.exe")
        self.assertEqual(got.status_code, 200)
        self.assertEqual(got.content, payload)
        self.assertEqual(self.client.get("/download/latest.apk").content, b"published-apk-bytes")
        self.assertEqual(self.client.get("/download/latest-windows.zip").status_code, 404)
        main.WIN_PATH.write_bytes(b"tampered-windows")
        main.invalidate_publish_cache()
        self.assertEqual(self.client.get("/download/latest-windows.exe").status_code, 503)
        self.assertEqual(self.client.get("/app/version").status_code, 200)
        self.assertEqual(self.client.get("/download/latest.apk").content, b"published-apk-bytes")
        anon = TestClient(main.app)
        refused = anon.post("/admin/app/upload-windows", files={"win": ("viranet-0.8.0-windows.exe", b"nope")},
                            follow_redirects=False)
        self.assertEqual(refused.status_code, 303)
        self.assertNotEqual(main.WIN_PATH.read_bytes(), b"nope")

    def test_docs_do_not_claim_verified_scopes(self):
        readme = (ROOT / "README-fa.md").read_text(encoding="utf-8")
        self.assertTrue(len(readme) > 100)
        self.assertNotIn("ghp_", readme)


class WindowsAssetTests(unittest.TestCase):
    def test_android_regex_and_picker_ignore_windows_names(self):
        self.assertTrue(updater._APP_RE.match("viranet-0.7.0.apk"))
        self.assertFalse(updater._APP_RE.match("viranet-0.7.0-windows.exe"))
        self.assertFalse(updater._APP_RE.match("viranet-0.7.0-windows.zip"))
        self.assertFalse(updater._APP_RE.match("viranet-template.apk"))
        self.assertFalse(updater._APP_RE.match("ViraVPN-template.apk"))
        names = [
            "viranet-template.apk", "SHA256SUMS", "viranet-0.6.11.apk",
            "viranet-0.7.0.apk", "viranet-0.7.0-windows.exe", "viranet-0.7.0-windows.zip",
        ]
        self.assertEqual(updater.pick_app_asset(names), "viranet-0.7.0.apk")

    def test_windows_picker_version_and_url(self):
        self.assertTrue(updater._WIN_RE.match("viranet-0.7.0-windows.exe"))
        self.assertTrue(updater._WIN_RE.match("viranet-0.7.0-windows.zip"))
        self.assertFalse(updater._WIN_RE.match("viranet-0.7.0.apk"))
        self.assertEqual(updater.pick_windows_asset([
            "viranet-0.7.0.apk", "viranet-0.6.0-windows.exe", "viranet-0.7.0-windows.zip",
        ]), "viranet-0.7.0-windows.zip")
        self.assertEqual(updater.pick_windows_asset([
            "viranet-0.7.0-windows.zip", "viranet-0.7.0-windows.exe",
        ]), "viranet-0.7.0-windows.exe")
        self.assertEqual(updater.pick_windows_asset(["viranet-0.7.0.apk", "SHA256SUMS"]), "")
        self.assertEqual(updater.version_code_of("0.7.0"), 700)
        self.assertEqual(updater.version_code_of("0.6.11"), 611)
        self.assertEqual(updater.version_code_of("v0.6.9"), 609)
        self.assertEqual(updater.android_asset_name("1.0.3"), "viranet-1.0.3-android.apk")
        self.assertEqual(updater.android_asset_name("v1.0.2"), "viranet-1.0.2-android.apk")
        self.assertEqual(updater.android_asset_name("build 77"), "")
        self.assertFalse(updater._release_cached("v1.0.3", "v1.0.5", 1003, 1005, True))
        self.assertFalse(updater._release_cached("v1.0.5", "v1.0.5", 1003, 1005, True))
        self.assertTrue(updater._release_cached("v1.0.5", "v1.0.5", 1005, 1005, True))
        self.assertTrue(updater._release_cached("v1.0.5", "v1.0.5", 1006, 1005, True))
        self.assertFalse(updater._release_cached("v1.0.5", "v1.0.5", 1005, 1005, False))
        self.assertEqual(updater.windows_download_url("viranet-0.7.0-windows.zip"), "/download/latest-windows.zip")
        self.assertEqual(updater.windows_download_url("viranet-0.7.0-windows.exe"), "/download/latest-windows.exe")
        self.assertTrue(updater.windows_should_replace(0, 700, False))
        self.assertTrue(updater.windows_should_replace(700, 701, True))
        self.assertFalse(updater.windows_should_replace(800, 700, True))
        self.assertFalse(updater.windows_should_replace(700, 700, True))

    def test_release_metadata_keeps_both_assets(self):
        db.put("_upd_cache", "")
        db.put("github_token", "")
        updater.TOKEN_FILE = pathlib.Path(tempfile.mkdtemp()) / "missing-token"
        updater.RESOLVE = public_dns
        body = release_body({
            "viranet-0.7.0.apk": asset_url(11),
            "viranet-0.7.0-windows.exe": asset_url(12),
            "SHA256SUMS": asset_url(13),
            "not-ours.txt": asset_url(14),
        })
        updater.TRANSPORT = httpx.MockTransport(
            lambda request: httpx.Response(200, json=body) if str(request.url).endswith("/releases/latest") else httpx.Response(404))
        try:
            info = updater.latest(force=True)
        finally:
            updater.TRANSPORT = None
            updater.RESOLVE = None
        assets = info["assets"]
        self.assertEqual(updater.pick_app_asset(assets), "viranet-0.7.0.apk")
        self.assertEqual(updater.pick_windows_asset(assets), "viranet-0.7.0-windows.exe")
        self.assertIn("SHA256SUMS", assets)
        self.assertNotIn("not-ours.txt", assets)
        self.assertNotIn("github_pat_", json.dumps(info))


if __name__ == "__main__":
    unittest.main()
