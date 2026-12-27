using System.Net;
using System.Text;
using System.Text.Json;
using ViraNet;
using Xunit;

namespace ViraNet.Tests;

public class ConfigTests
{
    [Fact]
    public void Template_has_no_backend_and_no_passphrase()
    {
        var cfg = AppConfig.Parse("""
            {"backend_url":"","app_name":"viranet","server_group":"auto","key_passphrase":""}
            """);
        Assert.False(cfg.HasBackend);
        Assert.True(cfg.Unified);
        Assert.Equal("", cfg.KeyPassphrase);
        Assert.Equal("viranet", cfg.AppName);
    }

    [Theory]
    [InlineData("https://example.com")]
    [InlineData("https://vpn.example.com")]
    [InlineData("")]
    [InlineData("not a url")]
    public void Placeholder_hosts_are_not_a_backend(string url) =>
        Assert.False(AppConfig.IsRealBackend(url));

    [Fact]
    public void Real_https_backend_and_pinned_group()
    {
        var cfg = AppConfig.Parse("""{"backend_url":"https://app.example.net/","server_group":"mr","key_passphrase":"secret-key"}""");
        Assert.True(cfg.HasBackend);
        Assert.Equal("https://app.example.net", cfg.BackendUrl);
        Assert.False(cfg.Unified);
        Assert.Equal("mr", cfg.ServerGroup);
        Assert.Equal("secret-key", cfg.KeyPassphrase);
    }

    [Fact]
    public void Broken_json_is_an_empty_config()
    {
        var cfg = AppConfig.Parse("{");
        Assert.False(cfg.HasBackend);
        Assert.Equal("", cfg.KeyPassphrase);
    }
}

public class LoginTests
{
    [Fact]
    public void Digits_and_user_are_normalised()
    {
        Assert.Equal("user12", LoginLogic.NormalizeUser("  User۱۲\u200c "));
        Assert.Equal("p12", LoginLogic.NormalizePass("p۱۲\n"));
    }

    [Fact]
    public void Missing_fields_are_rejected_before_the_network()
    {
        var calls = 0;
        var o = LoginLogic.Attempt(" ", "", true, (_, _) => { calls++; return "{}"; });
        var rejected = Assert.IsType<LoginLogic.Outcome.Rejected>(o);
        Assert.Equal("نام کاربری و رمز عبور را وارد کنید.", rejected.Message);
        Assert.Equal(0, calls);
    }

    [Fact]
    public void No_backend_never_calls()
    {
        var o = LoginLogic.Attempt("ali", "secret", false, (_, _) => throw new Exception("called"));
        Assert.Equal(LoginLogic.MsgNoBackend, Assert.IsType<LoginLogic.Outcome.Rejected>(o).Message);
    }

    [Fact]
    public void Wrong_password_and_offline_map_to_persian()
    {
        var wrong = LoginLogic.Attempt("ali", "secret", true, (_, _) => throw new ApiException("ignored", 401));
        Assert.Equal(LoginLogic.MsgWrong, Assert.IsType<LoginLogic.Outcome.Rejected>(wrong).Message);
        var down = LoginLogic.Attempt("ali", "secret", true, (_, _) => throw new ApiException(ApiException.MsgUnreachable, 0));
        Assert.Equal(LoginLogic.MsgUnreachable, Assert.IsType<LoginLogic.Outcome.Rejected>(down).Message);
    }

    [Fact]
    public void Success_strips_offline_and_sends_normalised_pair()
    {
        string? sentU = null, sentP = null;
        var o = LoginLogic.Attempt("Ali۱۲", "pw۳", true, (u, p) =>
        {
            sentU = u; sentP = p;
            return """{"ok":true,"username":"ali12","offline":true,"group":"old"}""";
        });
        var ok = Assert.IsType<LoginLogic.Outcome.Ok>(o);
        Assert.Equal("ali12", sentU);
        Assert.Equal("pw3", sentP);
        Assert.DoesNotContain("offline", ok.AccountJson);
        Assert.True(LoginLogic.IsConfirmedSession(ok.AccountJson));
    }

    [Fact]
    public void Cred_key_matches_the_same_pair_only()
    {
        var key = LoginLogic.CredKey("Ali", "secret");
        Assert.Equal(64, key.Length);
        Assert.Equal(key, LoginLogic.CredKey(" ali ", "secret"));
        var account = """{"ok":true,"username":"ali"}""";
        Assert.Equal(account, LoginLogic.QuickAccount(key, account, "Ali", "secret"));
        Assert.Null(LoginLogic.QuickAccount(key, account, "Ali", "other"));
        Assert.Null(LoginLogic.QuickAccount(key, """{"offline":true,"group":"mr"}""", "Ali", "secret"));
    }

    [Fact]
    public void Hints_read_expiry_and_status()
    {
        Assert.True(LoginLogic.ReadHints("""{"expired":true,"status":"فعال"}""").Expired);
        Assert.True(LoginLogic.ReadHints("""{"status":"غیرفعال"}""").Inactive);
        Assert.False(LoginLogic.ReadHints("""{"remaining_days":0}""").Expired);
        Assert.True(LoginLogic.ReadHints("""{"remaining_days":-1}""").Expired);
    }

    [Fact]
    public void Redact_hides_the_password() =>
        Assert.Equal("user ***", LoginLogic.Redact("user secret", "secret"));
}

public class ServerTests
{
    const string Mr = """
        {"format":"viranet-servers-v1","group":"mr","servers":[
          {"id":1,"name":"سرور ۱","country":"","ovpns":["client\nremote mr.example 1370 tcp\n"]}
        ]}
        """;
    const string Old = """
        {"format":"viranet-servers-v1","group":"s1s7","servers":[
          {"id":1,"name":"سرور ۱","ovpn":"client\nremote s1.example 1370 tcp\n"}
        ]}
        """;

    [Fact]
    public void Unified_account_picks_the_group_and_ignores_reply_servers()
    {
        var cfg = AppConfig.Parse("""{"backend_url":"https://app.example.net","server_group":"auto"}""");
        var baked = new Dictionary<string, IReadOnlyList<ServerRow>>
        {
            ["mr"] = Servers.ParsePack(Mr),
            ["s1s7"] = Servers.ParsePack(Old)
        };
        using var doc = JsonDocument.Parse("""
            {"ok":true,"account_group":"mr","product_id":"19",
             "servers":[{"id":9,"name":"x","ovpn":"client\nremote evil.example 1 tcp\n"}]}
            """);
        var rows = Servers.RowsFor(cfg, doc.RootElement, null, baked);
        Assert.Single(rows);
        Assert.Contains("mr.example", rows[0].Profiles[0]);
        Assert.DoesNotContain("evil.example", rows[0].Profiles[0]);
    }

    [Fact]
    public void Pinned_build_ignores_the_other_group()
    {
        var cfg = AppConfig.Parse("""{"server_group":"s1s7"}""");
        var baked = new Dictionary<string, IReadOnlyList<ServerRow>>
        {
            ["mr"] = Servers.ParsePack(Mr),
            ["s1s7"] = Servers.ParsePack(Old)
        };
        using var doc = JsonDocument.Parse("""{"account_group":"mr","group":"mr"}""");
        var rows = Servers.RowsFor(cfg, doc.RootElement, null, baked);
        Assert.Contains("s1.example", rows[0].Profiles[0]);
        Assert.False(Servers.BackendMatches("new", cfg.ServerGroup, cfg.Unified));
    }

    [Theory]
    [InlineData("""{"account_group":"wireguard"}""")]
    [InlineData("""{"product_id":"59"}""")]
    public void WireGuard_has_no_group(string json)
    {
        using var doc = JsonDocument.Parse(json);
        Assert.True(Servers.IsWireGuard(doc.RootElement));
        Assert.Null(Servers.AccountGroup(doc.RootElement));
    }

    [Fact]
    public void Empty_product_is_unknown_even_with_legacy_group()
    {
        using var doc = JsonDocument.Parse("""{"product_id":"","group":"old"}""");
        Assert.Null(Servers.AccountGroup(doc.RootElement));
    }
}

public class OvpnTests
{
    [Fact]
    public void Merge_folds_two_transports_and_sets_timeout()
    {
        var a = "client\nremote s7.example 71 udp\ncipher AES-128-CBC\n<ca>\nCA\n</ca>\n";
        var b = "client\nremote s7.example 70 tcp\ncipher AES-128-CBC\n<ca>\nCA\n</ca>\n";
        var merged = OvpnMerge.Merge(new[] { a, b });
        Assert.NotNull(merged);
        Assert.Contains("connect-timeout 15", merged);
        Assert.Equal(new[] { "s7.example:71/udp", "s7.example:70/tcp" }, OvpnMerge.RemotesOf(merged!));
    }

    [Fact]
    public void Different_bodies_are_not_merged()
    {
        var a = "remote a.example 1 udp\n<ca>\nA\n</ca>\n";
        var b = "remote b.example 2 tcp\n<ca>\nB\n</ca>\n";
        Assert.Null(OvpnMerge.Merge(new[] { a, b }));
    }

    [Fact]
    public void Profile_keeps_cipher_fallback_and_hides_secrets()
    {
        var ovpn = """
            client
            remote s2.example 1360 udp
            cipher AES-128-GCM
            auth-user-pass
            <auth-user-pass>
            the-user
            account-secret
            </auth-user-pass>
            askpass
            redirect-gateway def1
            <key>
            -----BEGIN ENCRYPTED PRIVATE KEY-----
            AABB
            -----END ENCRYPTED PRIVATE KEY-----
            </key>
            """;
        var built = ProfileBuilder.Build(ovpn, SplitMode.All);
        Assert.Contains("data-ciphers-fallback AES-128-GCM", built.Text);
        Assert.Contains("data-ciphers AES-256-GCM:AES-128-GCM:CHACHA20-POLY1305", built.Text);
        Assert.Contains("route remote_host 255.255.255.255 net_gateway", built.Text);
        Assert.Contains("pull-filter ignore \"route-gateway\"", built.Text);
        Assert.DoesNotContain("redirect-gateway def1", built.Text);
        Assert.Contains("block-outside-dns", built.Text);
        Assert.Contains("dhcp-option DNS 1.1.1.1", built.Text);
        Assert.Contains("ENCRYPTED PRIVATE KEY", built.Text);
        Assert.DoesNotContain("account-secret", built.Text);
        Assert.DoesNotContain("askpass", built.Text);
        Assert.DoesNotContain("key-passphrase-value", built.Text);
        ProfileBuilder.EnsureSecretsAbsent(built.Text, "account-secret", "key-passphrase-value");
        Assert.True(built.NeedsKeyPassphrase);
        Assert.Contains("connect-timeout 15", built.Text);
    }

    [Fact]
    public void Only_mode_does_not_take_the_default_route()
    {
        var ovpn = "client\ndev tun\nremote s1.example 1 tcp\ncipher AES-128-CBC\nauth-user-pass\nredirect-gateway def1\n";
        var built = ProfileBuilder.Build(ovpn, SplitMode.Only);
        Assert.Contains("route-nopull", built.Text);
        Assert.Contains("pull-filter ignore \"redirect-gateway\"", built.Text);
        Assert.DoesNotContain("redirect-gateway def1", built.Text);
        Assert.DoesNotContain("block-outside-dns", built.Text);
    }

    [Fact]
    public void Existing_fallback_is_not_duplicated()
    {
        var ovpn = "client\nremote h 1 udp\ncipher AES-128-GCM\ndata-ciphers-fallback AES-128-GCM\nauth-user-pass\n";
        var built = ProfileBuilder.Build(ovpn, SplitMode.Except);
        Assert.Equal(1, Count(built.Text, "data-ciphers-fallback"));
    }

    static int Count(string text, string needle)
    {
        var n = 0;
        var i = 0;
        while ((i = text.IndexOf(needle, i, StringComparison.Ordinal)) >= 0) { n++; i += needle.Length; }
        return n;
    }
}

public class SplitTests
{
    static SplitRules.Selection Sel(SplitMode mode, params string[] exes) =>
        new SplitRules.Selection(mode, new HashSet<string>(exes, StringComparer.OrdinalIgnoreCase));

    [Fact]
    public void Self_is_always_tunneled_and_never_excluded()
    {
        var self = @"C:\Program\ViraNet.exe";
        var other = @"C:\Apps\Chrome.exe";
        Assert.True(SplitRules.ShouldTunnel(Sel(SplitMode.All, other), other, self));
        Assert.True(SplitRules.ShouldTunnel(Sel(SplitMode.Only), self, self));
        Assert.False(SplitRules.ShouldTunnel(Sel(SplitMode.Only), other, self));
        Assert.True(SplitRules.ShouldTunnel(Sel(SplitMode.Only, other), other, self));
        Assert.True(SplitRules.ShouldTunnel(Sel(SplitMode.Except, self), self, self));
        Assert.False(SplitRules.ShouldTunnel(Sel(SplitMode.Except, other), other, self));
        Assert.True(SplitRules.ShouldTunnel(Sel(SplitMode.Except, other), @"C:\Apps\Other.exe", self));
    }

    [Fact]
    public void Fingerprint_ignores_order_and_all_matches_empty_except()
    {
        var self = @"C:\ViraNet.exe";
        var a = Sel(SplitMode.Only, @"C:\B.exe", @"C:\A.exe");
        var b = Sel(SplitMode.Only, @"c:\a.exe", @"c:\b.exe");
        Assert.Equal(SplitRules.Fingerprint(a, self), SplitRules.Fingerprint(b, self));
        Assert.Equal(SplitRules.Fingerprint(SplitRules.Selection.All, self),
            SplitRules.Fingerprint(Sel(SplitMode.Except), self));
    }

    [Fact]
    public void Reconnect_is_owed_only_after_a_stored_fingerprint_changes()
    {
        var self = @"C:\ViraNet.exe";
        var sel = Sel(SplitMode.Only, @"C:\A.exe");
        Assert.False(SplitRules.NeedsReconnect(null, sel, self));
        var fp = SplitRules.Fingerprint(sel, self);
        Assert.False(SplitRules.NeedsReconnect(fp, sel, self));
        Assert.True(SplitRules.NeedsReconnect(fp, Sel(SplitMode.All), self));
    }

    [Fact]
    public void Uninstalled_paths_are_dropped_and_unknown_list_is_kept()
    {
        var sel = Sel(SplitMode.Except, @"C:\Gone.exe", @"C:\Keep.exe");
        var kept = SplitRules.RetainInstalled(sel, new HashSet<string>(StringComparer.OrdinalIgnoreCase) { @"c:\keep.exe" });
        Assert.Single(kept.Exes);
        Assert.Equal(2, SplitRules.RetainInstalled(sel, null).Exes.Count);
    }

    [Fact]
    public void Summary_and_filter_match_the_android_wording()
    {
        var self = @"C:\ViraNet.exe";
        Assert.Equal("همهٔ برنامه‌ها از تونل می‌روند.", SplitRules.Summary(SplitRules.Selection.All, self));
        Assert.Equal("فقط خود ویرا‌نت از تونل می‌رود.", SplitRules.Summary(Sel(SplitMode.Only), self));
        Assert.Contains("به‌علاوهٔ خود ویرا‌نت", SplitRules.Summary(Sel(SplitMode.Only, @"C:\A.exe", @"C:\B.exe"), self));
        var selfApp = new SplitRules.AppEntry("viranet", self, true, true);
        var sys = new SplitRules.AppEntry("میزبان", @"C:\Windows\System32\svchost.exe", true, false);
        Assert.True(SplitRules.Shown(selfApp, "", false));
        Assert.False(SplitRules.Shown(sys, "", false));
        Assert.True(SplitRules.Shown(sys, "svchost", true));
        Assert.False(SplitRules.Shown(sys, "chrome", true));
    }

    [Fact]
    public void Unknown_owner_and_openvpn_follow_the_mode()
    {
        var self = @"C:\ViraNet.exe";
        var ovpn = @"C:\vpn\openvpn.exe";
        Assert.False(SplitRules.WantTunnel(Sel(SplitMode.Only, @"C:\A.exe"), null, self, ovpn));
        Assert.True(SplitRules.WantTunnel(Sel(SplitMode.Except, @"C:\A.exe"), null, self, ovpn));
        Assert.False(SplitRules.WantTunnel(Sel(SplitMode.All), ovpn, self, ovpn));
        Assert.True(SplitRules.WantTunnel(Sel(SplitMode.Only), self, self, ovpn));
    }
}

public class PacketTests
{
    [Fact]
    public void Rewrite_updates_addresses_and_ip_checksum()
    {
        var packet = SampleTcp(0x0A000002, 0x08080808);
        Assert.True(Ipv4Packet.TryParse(packet, out var view));
        Assert.Equal(6, view.Protocol);
        Assert.Equal((ushort)40000, view.SrcPort);
        var rewritten = Ipv4Packet.Rewrite(packet, 0x0A080001, null);
        Assert.NotNull(rewritten);
        Assert.True(Ipv4Packet.TryParse(rewritten, out var after));
        Assert.Equal(0x0A080001u, after.Src);
        Assert.Equal(0x08080808u, after.Dst);
        Assert.True(Ipv4Packet.ChecksumOk(rewritten.AsSpan(0, after.HeaderLength)));
        Assert.Null(Ipv4Packet.Rewrite(Fragment(packet), 1, null));
    }

    [Fact]
    public void Flow_table_remembers_the_return_path_until_it_expires()
    {
        var table = new FlowTable();
        table.Remember(6, 0x0A000002, 40000, 0x08080808, 443, 0x0A080001, nowMs: 1_000, ttlMs: 500);
        Assert.True(table.TryOriginalSrc(6, 0x08080808, 443, 0x0A080001, 40000, 1_200, out var src));
        Assert.Equal(0x0A000002u, src);
        Assert.False(table.TryOriginalSrc(6, 0x08080808, 443, 0x0A080001, 40000, 2_000, out _));
    }

    [Fact]
    public void Owner_pid_rows_start_after_the_count()
    {
        Assert.Equal(4, IpHelperLayout.RowStart(0, IpHelperLayout.TcpRowBytes));
        Assert.Equal(28, IpHelperLayout.RowStart(1, IpHelperLayout.TcpRowBytes));
        Assert.Equal(4, IpHelperLayout.RowStart(0, IpHelperLayout.UdpRowBytes));
        Assert.Equal(16, IpHelperLayout.RowStart(1, IpHelperLayout.UdpRowBytes));
    }

    [Fact]
    public void Divert_address_bits_round_trip()
    {
        var addr = new byte[DivertAddress.Size];
        DivertAddress.SetIfIdx(addr, 42);
        DivertAddress.SetOutbound(addr, true);
        Assert.Equal(42u, DivertAddress.IfIdx(addr));
        Assert.True(DivertAddress.Outbound(addr));
        DivertAddress.SetOutbound(addr, false);
        Assert.False(DivertAddress.Outbound(addr));
        Assert.Equal(42u, DivertAddress.IfIdx(addr));
    }

    static byte[] SampleTcp(uint src, uint dst)
    {
        var packet = new byte[40];
        packet[0] = 0x45;
        packet[2] = 0;
        packet[3] = 40;
        packet[8] = 64;
        packet[9] = 6;
        Write32(packet, 12, src);
        Write32(packet, 16, dst);
        packet[20] = 0x9C;
        packet[21] = 0x40;
        packet[22] = 0x01;
        packet[23] = 0xBB;
        var fixedSum = Ipv4Packet.Rewrite(packet, null, null)!;
        return fixedSum;
    }

    static byte[] Fragment(byte[] packet)
    {
        var copy = (byte[])packet.Clone();
        copy[6] = 0x20;
        return copy;
    }

    static void Write32(byte[] buf, int offset, uint value)
    {
        buf[offset] = (byte)(value >> 24);
        buf[offset + 1] = (byte)(value >> 16);
        buf[offset + 2] = (byte)(value >> 8);
        buf[offset + 3] = (byte)value;
    }
}

public class UpdateAndApiTests
{
    [Fact]
    public void Version_url_must_stay_on_the_backend()
    {
        var backend = new Uri("https://app.example.net/");
        var ok = UpdateLogic.RequireSameHost(backend, "/app/version?platform=windows", "/app/version");
        Assert.Equal("/app/version", ok.AbsolutePath);
        var file = UpdateLogic.RequireSameHost(backend, "/download/latest-windows.exe", "/download/");
        Assert.EndsWith("/download/latest-windows.exe", file.AbsolutePath);
        Assert.Throws<InvalidDataException>(() => UpdateLogic.RequireSameHost(backend, "https://evil.example/download/x", "/download/"));
        Assert.Throws<InvalidDataException>(() => UpdateLogic.RequireSameHost(backend, "http://app.example.net/base/download/x", "/download/"));
        Assert.Throws<InvalidDataException>(() => UpdateLogic.RequireSameHost(backend, "/download/../secret", "/download/"));
        var upgraded = UpdateLogic.RequireSameHost(new Uri("http://app.example.net/"), "https://app.example.net/download/latest-windows.exe", "/download/");
        Assert.Equal("https", upgraded.Scheme);
    }

    [Fact]
    public void Newer_windows_payload_is_accepted_and_snoozed()
    {
        // Relative to AppVersion.Code on purpose: a hardcoded absolute "newer" code
        // breaks every time the app's own version catches up to it.
        var newerCode = AppVersion.Code + 1;
        var json = "{\"version_code\":" + newerCode + ",\"version_name\":\"1.0.99\",\"notes\":\"تازه\",\"sha256\":\"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\",\"url\":\"/download/latest-windows.exe\",\"platform\":\"windows\"}";
        var info = UpdateLogic.ParseNewer(json, AppVersion.Code);
        Assert.NotNull(info);
        Assert.Equal(newerCode, info!.Code);
        Assert.Equal("تازه", UpdateLogic.ReleaseNotes(json));
        Assert.Equal("", UpdateLogic.ReleaseNotes(json.Replace("تازه", "   ")));
        Assert.Null(UpdateLogic.ParseNewer(json.Replace(newerCode.ToString(), AppVersion.Code.ToString()), AppVersion.Code));
        var android = """{"version_code":700,"version_name":"0.7.0","notes":"","sha256":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","url":"/download/latest.apk"}""";
        var ex = Assert.Throws<InvalidDataException>(() => UpdateLogic.ParseNewer(android, 0));
        Assert.Equal(UpdateLogic.MsgNotPublished, ex.Message);
        Assert.False(UpdateLogic.IsWindowsOffer("/download/latest.apk", ""));
        Assert.True(UpdateLogic.IsWindowsOffer("/download/latest-windows.exe", ""));
        var now = 1_000_000L;
        Assert.True(UpdateLogic.Snoozed(now, 702, 702, now + 10));
        Assert.False(UpdateLogic.Snoozed(now, 703, 702, now + 10));
    }

    [Fact]
    public void Download_checks_sha_and_rejects_a_foreign_redirect()
    {
        var body = Encoding.UTF8.GetBytes("windows-setup");
        var sha = Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(body)).ToLowerInvariant();
        var handler = new ScriptedHandler(req =>
        {
            if (req.RequestUri!.Host == "evil.example") throw new InvalidOperationException("followed a foreign host");
            if (req.RequestUri.AbsolutePath.EndsWith("/download/latest-windows.exe", StringComparison.Ordinal))
                return new HttpResponseMessage(HttpStatusCode.Redirect) { Headers = { Location = new Uri("https://evil.example/download/latest-windows.exe") } };
            return new HttpResponseMessage(HttpStatusCode.OK) { Content = new ByteArrayContent(body) };
        });
        var info = new UpdateInfo(701, "0.7.1", "", "/download/latest-windows.exe", sha);
        var dest = Path.Combine(Path.GetTempPath(), "viranet-upd-" + Guid.NewGuid().ToString("n"), "setup.exe");
        Assert.Throws<InvalidDataException>(() =>
            UpdateLogic.DownloadAsync(handler, new Uri("https://app.example.net/"), info, dest, null, CancellationToken.None).GetAwaiter().GetResult());
    }

    [Fact]
    public void Download_writes_a_matching_file()
    {
        var body = Encoding.UTF8.GetBytes("windows-setup");
        var sha = Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(body)).ToLowerInvariant();
        var handler = new ScriptedHandler(_ =>
            new HttpResponseMessage(HttpStatusCode.OK) { Content = new ByteArrayContent(body) });
        var info = new UpdateInfo(701, "0.7.1", "", "/download/latest-windows.exe", sha);
        var dest = Path.Combine(Path.GetTempPath(), "viranet-upd-" + Guid.NewGuid().ToString("n"), "setup.exe");
        UpdateLogic.DownloadAsync(handler, new Uri("https://app.example.net/"), info, dest, null, CancellationToken.None).GetAwaiter().GetResult();
        Assert.Equal(sha, UpdateLogic.Sha256File(dest));
        Assert.Equal("1", File.ReadAllText(dest + ".meta").Split('\n')[2]);
    }

    [Fact]
    public void Download_reports_progress_before_the_file_is_complete()
    {
        var body = new byte[400_000];
        body[0] = 1;
        body[^1] = 2;
        var sha = Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(body)).ToLowerInvariant();
        var handler = new ScriptedHandler(_ =>
            new HttpResponseMessage(HttpStatusCode.OK) { Content = new ByteArrayContent(body) });
        var info = new UpdateInfo(701, "0.7.1", "", "/download/latest-windows.exe", sha);
        var dest = Path.Combine(Path.GetTempPath(), "viranet-upd-" + Guid.NewGuid().ToString("n"), "setup.exe");
        var seen = new List<UpdateProgress>();
        UpdateLogic.DownloadAsync(handler, new Uri("https://app.example.net/"), info, dest,
            new SyncProgress(seen), CancellationToken.None).GetAwaiter().GetResult();
        Assert.Contains(seen, p => p.Total == body.Length && p.Done > 0 && p.Done < body.Length);
        Assert.Equal(body.Length, seen[^1].Done);
    }

    [Fact]
    public void Api_login_posts_json_and_version_stays_on_the_windows_query()
    {
        string? body = null;
        Uri? uri = null;
        var handler = new ScriptedHandler(req =>
        {
            uri = req.RequestUri;
            body = req.Content == null ? null : req.Content.ReadAsStringAsync().GetAwaiter().GetResult();
            var json = req.RequestUri!.AbsolutePath.Contains("login", StringComparison.Ordinal)
                ? """{"ok":true,"username":"ali","account_group":"s1s7"}"""
                : """{"version_code":700,"version_name":"0.7.0","notes":"","sha256":"ab","url":"/download/latest-windows.exe"}""";
            return new HttpResponseMessage(HttpStatusCode.OK) { Content = new StringContent(json, Encoding.UTF8, "application/json") };
        });
        using var api = new ApiClient("https://app.example.net", handler);
        var login = api.LoginAsync("ali", "pw").GetAwaiter().GetResult();
        Assert.Contains("\"username\":\"ali\"", body);
        Assert.Contains("s1s7", login);
        var version = api.VersionAsync().GetAwaiter().GetResult();
        Assert.Contains("platform=windows", uri!.Query);
        Assert.Contains("latest-windows", version);
    }

    [Fact]
    public void Api_maps_401_and_unreachable()
    {
        var handler = new ScriptedHandler(_ => new HttpResponseMessage(HttpStatusCode.Unauthorized)
        {
            Content = new StringContent("""{"detail":"نام کاربری یا رمز عبور اشتباه است"}""", Encoding.UTF8, "application/json")
        });
        using var api = new ApiClient("https://app.example.net", handler);
        var ex = Assert.Throws<ApiException>(() => api.LoginAsync("a", "b").GetAwaiter().GetResult());
        Assert.Equal(401, ex.Code);
        Assert.Contains("رمز", ex.Message);
        Assert.Throws<ApiException>(() => new ApiClient("https://example.com"));
    }

    sealed class SyncProgress(List<UpdateProgress> items) : IProgress<UpdateProgress>
    {
        public void Report(UpdateProgress value) => items.Add(value);
    }

    sealed class ScriptedHandler : HttpMessageHandler
    {
        readonly Func<HttpRequestMessage, HttpResponseMessage> _next;
        public ScriptedHandler(Func<HttpRequestMessage, HttpResponseMessage> next) => _next = next;
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken) =>
            Task.FromResult(_next(request));
    }
}

public class ManagementAndExitTests
{
    [Fact]
    public void Management_quotes_and_parses_state()
    {
        Assert.Equal("password \"Auth\" \"a\\\\b\\\"c\"", Management.PasswordAuth("a\\b\"c"));
        Assert.Throws<ProfileException>(() => Management.Quote("a\nb"));
        Assert.True(Management.TryState(">STATE:10,CONNECTED,SUCCESS,10.8.0.6,1.2.3.4,1194,,", out var name, out var detail));
        Assert.Equal("CONNECTED", name);
        Assert.Equal("10.8.0.6", Fmt.TunnelFromState(name, detail));
        Assert.True(Management.TryByteCount(">BYTECOUNT:15,40", out var inn, out var outb));
        Assert.Equal(15, inn);
        Assert.Equal(40, outb);
        Assert.Equal("Auth", Management.PasswordNeed(">PASSWORD:Need 'Auth' username/password"));
        Assert.Equal("Private Key", Management.PasswordNeed(">PASSWORD:Need 'Private Key' password"));
        Assert.Contains("AUTH_FAILED", Management.LogText(">LOG:1,N,AUTH_FAILED") ?? "");
    }

    [Fact]
    public void Log_lines_classify_like_the_phone()
    {
        Assert.Equal(FailKind.Concurrent, ConnectText.Classify("AUTH_FAILED: user 'a' is already active"));
        Assert.Equal(FailKind.Key, ConnectText.Classify("Bad decrypt of private key"));
        Assert.Equal(FailKind.Unreachable, ConnectText.Classify("TCP: connect to [AF_INET]1.2.3.4:1370 failed: Connection timed out"));
        Assert.Equal(FailKind.Rejected, ConnectText.RefineAuth(FailKind.Auth, confirmedLogin: true, expired: false, inactive: false));
        Assert.Equal(FailKind.Expired, ConnectText.RefineAuth(FailKind.Auth, true, true, false));
    }

    [Fact]
    public void Exit_line_is_flag_city_and_ip()
    {
        var line = ExitPlace.Line("""{"ip":"203.0.113.8","country_code":"DE","city":"Frankfurt"}""");
        Assert.Contains("Frankfurt", line);
        Assert.Contains("203.0.113.8", line);
        Assert.Contains(Fmt.Flag("DE")!, line);
        Assert.Throws<InvalidDataException>(() => ExitPlace.Line("""{"success":false,"message":"no"}"""));
    }

    [Fact]
    public void Peer_path_normalizes_and_parses_a_service_binpath()
    {
        Assert.Equal(@"C:\Program Files\ViraNet\ViraNet.exe", PeerPath.Normalize(@"\\?\C:\Program Files\ViraNet\ViraNet.exe"));
        Assert.True(PeerPath.SameFile(@"C:\Program Files\ViraNet\\ViraNet.exe", @"c:/program files/viranet/viranet.exe"));
        Assert.True(PeerPath.Under(@"C:\Program Files\ViraNet\ViraNet.exe", @"C:\Program Files\ViraNet"));
        Assert.False(PeerPath.Under(@"C:\Program Files\ViraNetEvil\ViraNet.exe", @"C:\Program Files\ViraNet"));
        Assert.Equal(@"C:\Program Files\ViraNet\ViraNet.exe", PeerPath.ExeFromBinPath(@"""C:\Program Files\ViraNet\ViraNet.exe"" --service"));
        Assert.True(PeerPath.ThumbprintEquals("d5f79091772cc74299bf6f2ccfbf9cb07f52aa97", PeerPath.SignedThumbprint));
        Assert.False(PeerPath.ThumbprintEquals("AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA", PeerPath.SignedThumbprint));
    }

    const string NeedAuth = ">PASSWORD:Need 'Auth' username/password";
    const string NeedKey = ">PASSWORD:Need 'Private Key' password";
    const string OkAuthUser = "SUCCESS: 'Auth' username entered, but not yet verified";
    const string OkAuthPass = "SUCCESS: 'Auth' password entered, but not yet verified";
    const string OkKeyPass = "SUCCESS: 'Private Key' password entered, but not yet verified";

    static List<string> Sent(IEnumerable<PromptDriver.Step> steps) => steps.Where(s => s.Send != null).Select(s => s.Send!).ToList();

    /// <summary>Plays management lines into the driver, like OpenVPN would answer them, and returns every command sent.</summary>
    static List<string> Play(PromptDriver d, params string[] lines)
    {
        var all = new List<string>();
        foreach (var l in lines) all.AddRange(Sent(d.OnLine(l)));
        return all;
    }

    [Fact]
    public void Prompts_auth_then_key_are_answered_in_order_one_at_a_time()
    {
        var d = new PromptDriver("ali", "pw", "kp");
        Assert.Equal(new[] { "username \"Auth\" \"ali\"" }, Play(d, NeedAuth));
        // Key prompt arrives while the username is still unconfirmed: queued, not sent.
        Assert.Empty(Play(d, NeedKey));
        Assert.Equal(new[] { "password \"Auth\" \"pw\"" }, Play(d, OkAuthUser));
        Assert.Equal(new[] { "password \"Private Key\" \"kp\"" }, Play(d, OkAuthPass));
        Assert.Empty(Play(d, OkKeyPass));
    }

    [Fact]
    public void Prompts_key_before_auth_and_key_between_auth_steps()
    {
        var d = new PromptDriver("ali", "pw", "kp");
        Assert.Equal(new[] { "password \"Private Key\" \"kp\"" }, Play(d, NeedKey));
        Assert.Empty(Play(d, NeedAuth));
        Assert.Equal(new[] { "username \"Auth\" \"ali\"" }, Play(d, OkKeyPass));
        Assert.Equal(new[] { "password \"Auth\" \"pw\"" }, Play(d, OkAuthUser));
        Assert.Empty(Play(d, OkAuthPass));

        // Auth username confirmed, then the key prompt shows up before the Auth password goes out.
        var e = new PromptDriver("ali", "pw", "kp");
        Play(e, NeedAuth);
        Assert.Equal(new[] { "password \"Auth\" \"pw\"" }, Play(e, OkAuthUser, NeedKey));
        Assert.Equal(new[] { "password \"Private Key\" \"kp\"" }, Play(e, OkAuthPass));
    }

    [Fact]
    public void Prompts_key_only_auth_only_error_and_timeout_keep_going()
    {
        var k = new PromptDriver("ali", "pw", "kp");
        Assert.Equal(new[] { "password \"Private Key\" \"kp\"" }, Play(k, NeedKey));

        // OpenVPN refuses a step: the next queued answer still goes out.
        var e = new PromptDriver("ali", "pw", "kp");
        Play(e, NeedAuth, NeedKey);
        Assert.Equal(new[] { "password \"Auth\" \"pw\"" }, Play(e, "ERROR: unknown"));

        // No confirmation at all: after the timeout the next answer is sent.
        var t = new PromptDriver("ali", "pw", "kp");
        var first = t.OnLine(NeedAuth);
        var id = first.Single(s => s.Send != null).Id;
        Play(t, NeedKey);
        Assert.Empty(t.OnTimeout(id + 99));
        Assert.Equal(new[] { "password \"Auth\" \"pw\"" }, Sent(t.OnTimeout(id)));

        var missing = new PromptDriver("ali", "pw", "").OnLine(NeedKey);
        Assert.Contains(missing, s => s.Error == "private key password missing");
        Assert.DoesNotContain(missing, s => s.Send != null);
    }

    [Fact]
    public void Prompt_notes_name_the_prompt_hide_secrets_and_never_classify_as_errors()
    {
        var d = new PromptDriver("ali", "S3cretPw", "K3yPass");
        var notes = new List<string>();
        foreach (var l in new[] { NeedAuth, NeedKey, OkAuthUser, OkAuthPass, OkKeyPass, "ERROR: x" })
            notes.AddRange(d.OnLine(l).Where(s => s.Note != null).Select(s => s.Note!));
        Assert.Contains(notes, n => n.Contains("account login") && n.Contains("username sent"));
        Assert.Contains(notes, n => n.Contains("key-file") && n.Contains("password sent"));
        foreach (var n in notes)
        {
            Assert.DoesNotContain("S3cretPw", n);
            Assert.DoesNotContain("K3yPass", n);
            Assert.DoesNotContain("ali\"", n);
            // 0.7.4: "OpenVPN asked for the private key password; answered" was taken for a failure and tore the tunnel down.
            Assert.Null(ConnectText.Classify(n));
        }
    }

    [Fact]
    public void Line_splitter_handles_several_lines_per_read_and_split_lines()
    {
        var s = new LineSplitter();
        var all = new List<string>();
        // two prompts and a state line in one chunk
        all.AddRange(s.Feed(">PASSWORD:Need 'Auth' username/password\r\n>PASSWORD:Need 'Private Key' password\n>STATE:1,AUTH,,,,,,\n"));
        Assert.Equal(3, all.Count);
        Assert.Equal(NeedKey, all[1]);
        // one line split across reads, even in the middle of a quoted name and between CR and LF
        all.Clear();
        all.AddRange(s.Feed(">PASSWORD:Need 'Pri"));
        all.AddRange(s.Feed("vate Key' pass"));
        Assert.Empty(all);
        all.AddRange(s.Feed("word\r"));
        Assert.Empty(all);
        all.AddRange(s.Feed("\nSUCCESS: x\n"));
        Assert.Equal(new[] { NeedKey, "SUCCESS: x" }, all);
        // the password prompt has no newline
        var p = new LineSplitter();
        Assert.Empty(p.Feed("ENTER PASSWORD:"));
        Assert.False(p.TakePendingIf("ENTER"));
        Assert.True(p.TakePendingIf("ENTER PASSWORD:"));
        Assert.Equal("", p.Pending);

        // The same prompts through chunks of every size give the same answers.
        const string wire = ">PASSWORD:Need 'Auth' username/password\n>PASSWORD:Need 'Private Key' password\n" +
            "SUCCESS: 'Auth' username entered, but not yet verified\nSUCCESS: 'Auth' password entered, but not yet verified\n" +
            "SUCCESS: 'Private Key' password entered, but not yet verified\n";
        for (var size = 1; size <= wire.Length; size += 7)
        {
            var d = new PromptDriver("ali", "pw", "kp");
            var sp = new LineSplitter();
            var sent = new List<string>();
            for (var i = 0; i < wire.Length; i += size)
                foreach (var line in sp.Feed(wire.AsSpan(i, Math.Min(size, wire.Length - i)))) sent.AddRange(Sent(d.OnLine(line)));
            Assert.Equal(new[] { "username \"Auth\" \"ali\"", "password \"Auth\" \"pw\"", "password \"Private Key\" \"kp\"" }, sent);
        }
    }

    [Fact]
    public void Bidi_embeds_persian_lines_only()
    {
        const string fa = "برنامهٔ دیگری به‌جای سرویس ViraNet پاسخ داد";
        Assert.True(Bidi.HasRtl(fa));
        Assert.False(Bidi.HasRtl("TLS Error: TLS key negotiation failed"));
        Assert.Equal('\u202B' + fa + '\u202C', Bidi.EmbedRtl(fa));
        Assert.Equal("OpenVPN 2.6.23", Bidi.EmbedRtl("OpenVPN 2.6.23"));
        Assert.Equal(Bidi.EmbedRtl(fa), Bidi.EmbedRtl(Bidi.EmbedRtl(fa)));
    }

    [Fact]
    public void Version_code_matches_android()
    {
        // Read Android's real version and the repository release number.
        // A hardcoded prior version made this test fail on every version bump.
        DirectoryInfo? root = new DirectoryInfo(AppContext.BaseDirectory);
        while (root is not null && !File.Exists(Path.Combine(root.FullName, "android", "main", "build.gradle.kts")))
            root = root.Parent;
        Assert.NotNull(root);
        var gradle = File.ReadAllText(Path.Combine(root!.FullName, "android", "main", "build.gradle.kts"));
        var code = System.Text.RegularExpressions.Regex.Match(gradle, @"(?m)^\s*versionCode\s*=\s*(\d+)\s*$");
        var name = System.Text.RegularExpressions.Regex.Match(gradle, @"(?m)^\s*versionName\s*=\s*""([^""]+)""\s*$");
        Assert.True(code.Success);
        Assert.True(name.Success);
        Assert.Equal(long.Parse(code.Groups[1].Value), AppVersion.Code);
        Assert.Equal(name.Groups[1].Value, AppVersion.Name);
        Assert.Equal(File.ReadAllText(Path.Combine(root.FullName, "VERSION")).Trim(), AppVersion.Name);
        Assert.Equal(AppVersion.Code, AppVersion.CodeOf(AppVersion.Name));
        Assert.Equal(700, AppVersion.CodeOf("0.7.0"));
        Assert.Equal(611, AppVersion.CodeOf("v0.6.11"));
    }

    [Fact]
    public void Persian_rate_uses_persian_digits()
    {
        var (value, unit) = Fmt.Rate(2048);
        Assert.Equal("۲", value);
        Assert.Equal("کیلوبایت/ثانیه", unit);
        Assert.Equal("۱۴۰۵/۰۸/۱۱", Fmt.JalaliDate("1405/8/11 23:10"));
    }
}

public class ShopTests
{
    static JsonElement J(string s) { using var d = JsonDocument.Parse(s); return d.RootElement.Clone(); }

    const string Plans = """
        [{"id":1,"title":"a","price_toman":500000,"renew_toman":400000,"kind":"both","product_id":"11"},
         {"id":2,"title":"b","price_toman":900000,"kind":"new","product_id":"12"},
         {"id":3,"title":"c","price_toman":300000,"kind":"renew","product_id":"19"},
         {"id":4,"title":"d","price_toman":100000}]
        """;

    [Fact]
    public void Purchase_lists_every_offer_of_its_kind()
    {
        var ids = Shop.Visible(J(Plans), Shop.New, null).Select(p => JsonOpt.Long(p, "id")).ToArray();
        Assert.Equal(new long[] { 1, 2, 4 }, ids);
    }

    [Fact]
    public void Renewal_shows_only_the_account_offer()
    {
        var exact = Shop.Visible(J(Plans), Shop.Renew, J("""{"account_product_id":"19","account_group":"mr"}"""));
        Assert.Equal(3, JsonOpt.Long(Assert.Single(exact), "id"));
        var byGroup = Shop.Visible(J(Plans), Shop.Renew, J("""{"account_group":"s1s7"}""")).Select(p => JsonOpt.Long(p, "id")).ToArray();
        Assert.Equal(new long[] { 1 }, byGroup);
        Assert.Empty(Shop.Visible(J(Plans), Shop.Renew, J("""{"product_id":""}""")));
        Assert.Empty(Shop.Visible(J(Plans), Shop.Renew, null));
    }

    [Fact]
    public void Renewal_price_and_money_format()
    {
        var p = J(Plans)[0];
        Assert.Equal(400000, Shop.Price(p, Shop.Renew));
        Assert.Equal(500000, Shop.Price(p, Shop.New));
        Assert.Equal(900000, Shop.Price(J(Plans)[1], Shop.Renew));
        Assert.Equal("۵۰۰٬۰۰۰", Fmt.Money(500000));
        Assert.Equal(7, JsonOpt.Long(J("""{"n":"7"}"""), "n"));
    }
}

public class ProfileGuardTests
{
    [Fact]
    public void Built_seed_profiles_are_accepted()
    {
        var seed = Path.GetFullPath(Path.Combine(AppContext.BaseDirectory, "../../../../../../backend/seed"));
        var files = Directory.Exists(seed) ? Directory.GetFiles(seed, "*.ovpn") : Array.Empty<string>();
        foreach (var f in files)
            foreach (var mode in new[] { SplitMode.All, SplitMode.Only, SplitMode.Except })
                Assert.Null(ProfileGuard.Problem(ProfileBuilder.Build(File.ReadAllText(f), mode).Text));
        var sample = "client\nremote a.example 1194 tcp\ncipher AES-128-CBC\nauth SHA1\nauth-user-pass\n<ca>\nX\n</ca>\n<key>\nY\n</key>\n";
        Assert.Null(ProfileGuard.Problem(ProfileBuilder.Build(sample, SplitMode.All).Text));
    }

    [Theory]
    [InlineData("up C:\\x.bat")]
    [InlineData("script-security 2")]
    [InlineData("plugin x.dll")]
    [InlineData("log C:\\Windows\\x.txt")]
    [InlineData("auth-user-pass C:\\secret.txt")]
    [InlineData("ca C:\\ca.crt")]
    [InlineData("management 0.0.0.0 1")]
    [InlineData("setenv PATH x")]
    [InlineData("ignore-unknown-option up")]
    [InlineData("<connection>")]
    public void Dangerous_options_are_refused(string line)
    {
        Assert.NotNull(ProfileGuard.Problem("client\nremote a 1\n" + line + "\n"));
    }
}

public class ExitReplyTests
{
    [Theory]
    [InlineData("""{"ip":"203.0.113.8","country_code":"DE","city":"Frankfurt"}""", "203.0.113.8", "DE", "Frankfurt")]            // ipwho.is, geojs, ip.sb
    [InlineData("""{"ip":"203.0.113.8","country_code":"NL","city":"Amsterdam","error":false}""", "203.0.113.8", "NL", "Amsterdam")]
    [InlineData("""{"query":"203.0.113.8","countryCode":"FR","city":"Paris"}""", "203.0.113.8", "FR", "Paris")]                    // ip-api style
    [InlineData("""{"ip":"203.0.113.8","country":"TR","city":"Istanbul","region":"x"}""", "203.0.113.8", "TR", "Istanbul")]     // ipinfo.io
    [InlineData("""{"ip":"203.0.113.8","country_iso":"GB","city":"London"}""", "203.0.113.8", "GB", "London")]                    // ifconfig.co
    [InlineData("""{"ip":"203.0.113.8","country":"FI"}""", "203.0.113.8", "FI", "")]                                               // country.is
    public void Every_service_reply_shape_gives_ip_country_and_city(string json, string ip, string cc, string city)
    {
        var p = ExitPlace.Parse(json);
        Assert.Equal((ip, cc, city), (p.Ip, p.Country, p.City));
    }

    [Fact]
    public void A_full_country_name_is_not_taken_for_a_code() =>
        Assert.Equal("", ExitPlace.Parse("""{"ip":"203.0.113.8","country":"Germany","city":"Berlin"}""").Country);

    [Theory]
    [InlineData("""{"error":true,"reason":"RateLimited"}""")]
    [InlineData("""{"ip":"not-an-ip","country_code":"DE"}""")]
    [InlineData("[]")]
    public void Bad_replies_are_rejected(string json) =>
        Assert.Throws<InvalidDataException>(() => ExitPlace.Parse(json));
}

public class ReconnectTests
{
    static readonly DateTime T = new(2026, 11, 29, 8, 0, 0, DateTimeKind.Utc);

    [Fact]
    public void Retries_when_the_old_session_just_ended() =>
        Assert.True(Reconnect.ShouldRetry(FailKind.Concurrent, T, T, T.AddSeconds(10)));

    [Fact]
    public void Does_not_retry_on_a_first_connect_or_other_failures()
    {
        Assert.False(Reconnect.ShouldRetry(FailKind.Concurrent, default, T, T.AddSeconds(1)));
        Assert.False(Reconnect.ShouldRetry(FailKind.Auth, T, T, T.AddSeconds(1)));
        Assert.False(Reconnect.ShouldRetry(FailKind.Expired, T, T, T.AddSeconds(1)));
    }

    [Fact]
    public void Gives_up_after_the_window() =>
        Assert.False(Reconnect.ShouldRetry(FailKind.Rejected, T.AddSeconds(150), T, T.AddSeconds(151)));
}
