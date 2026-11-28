using System.Net.Http;
using System.Text.Json;

namespace ViraNet.Desktop;

/// <summary>
/// "ViraNet.exe --selftest &lt;report&gt;" (CI only): signs in with VIRANET_TEST_USER / VIRANET_TEST_PASS, then
/// connects through the installed tunnel service exactly like the app (same profile builder, same pipe), switches
/// to a second server over the same pipe, and writes a report without the password or key passphrase.
/// </summary>
public static class SelfTest
{
    public static int Run(string report, string? credsFile = null)
    {
        var lines = new List<string>();
        void Say(string s) { lines.Add(DateTime.UtcNow.ToString("HH:mm:ss") + " " + s); try { File.WriteAllLines(report, lines); } catch (Exception) { } }
        var user = Environment.GetEnvironmentVariable("VIRANET_TEST_USER") ?? "";
        var pass = Environment.GetEnvironmentVariable("VIRANET_TEST_PASS") ?? "";
        // CI standard-user run: the logon gets its own environment, so the account comes from a file only
        // that user can read; it is deleted right after reading.
        if (!string.IsNullOrEmpty(credsFile))
        {
            try
            {
                var two = File.ReadAllLines(credsFile);
                if (two.Length >= 2) { user = two[0].Trim(); pass = two[1].Trim(); }
            }
            catch (Exception) { }
            try { File.Delete(credsFile); } catch (Exception) { }
        }
        var config = AppConfig.Load(AppPaths.MachineConfig, AppPaths.BesideConfig);
        string Clean(string s)
        {
            if (pass.Length > 0) s = s.Replace(pass, "***");
            if (config.KeyPassphrase.Length > 0) s = s.Replace(config.KeyPassphrase, "***");
            return s;
        }
        try
        {
            Say("windows account: " + WhoAmI());
            if (user.Length == 0 || pass.Length == 0) { Say("no test credentials"); return 3; }
            if (!config.HasBackend) { Say("config has no backend"); return 3; }
            string account;
            using (var api = new ApiClient(config.BackendUrl)) account = api.LoginAsync(LoginLogic.NormalizeUser(user), LoginLogic.NormalizePass(pass)).GetAwaiter().GetResult();
            using var doc = JsonDocument.Parse(account);
            var group = Servers.GroupForAccount(doc.RootElement, null);
            Say("login ok, group " + (group ?? "?"));
            var rows = Servers.RowsFor(config, doc.RootElement, group, Servers.LoadPacks(AppPaths.ServerDir())).Where(r => r.Connectable).ToList();
            Say("servers: " + string.Join(", ", rows.Select(r => r.Id)));
            var before = PublicIp();
            Say("public IP before: " + (before == null ? "?" : "read"));
            using var client = new ServiceClient();
            var events = new System.Collections.Concurrent.BlockingCollection<TunnelEvent>();
            client.Event += ev => events.Add(ev);
            var picks = rows.Take(2).ToList();
            var ok = 0;
            var seq = 0;
            foreach (var row in picks)
            {
                seq++;
                var built = ProfileBuilder.Build(OvpnMerge.Merge(row.Profiles) ?? row.Profiles[0], SplitMode.All);
                Say("server " + row.Id + " → " + string.Join(", ", built.Remotes));
                client.Send(new TunnelCommand
                {
                    Cmd = "connect", Seq = seq, Profile = built.Text, User = LoginLogic.NormalizeUser(user), Pass = LoginLogic.NormalizePass(pass),
                    KeyPass = config.KeyPassphrase, Mode = "all", SelfExe = Environment.ProcessPath ?? ""
                });
                if (seq == 1) Say("identity: " + ServiceClient.LastIdentity);
                var deadline = DateTime.UtcNow.AddSeconds(75);
                var connected = false;
                while (DateTime.UtcNow < deadline && !connected)
                {
                    if (!events.TryTake(out var ev, 15000)) { Say("  (no event for 15 s)"); continue; }
                    if (ev.Seq != 0 && ev.Seq != seq) continue;
                    var text = ev.Ev switch
                    {
                        "log" or "note" => ev.Line,
                        "state" => "STATE " + ev.State + " " + ev.Detail,
                        "error" => "ERROR " + ev.Kind + " " + ev.Message,
                        "bytes" => null,
                        _ => ev.Ev
                    };
                    if (text != null) Say("  " + Clean(text));
                    // The window classifies every log line the same way (ConnectText.Classify) and tears the tunnel
                    // down on a hit. Mirror that here, otherwise a status line that merely sounds like an error
                    // passes CI and breaks on a real PC.
                    if (ev.Ev == "log" && !string.IsNullOrWhiteSpace(ev.Line) && ConnectText.Classify(ev.Line) is { } kind)
                    {
                        Say("  APP WOULD FAIL (" + kind + ") and disconnect because of this log line: " + Clean(ev.Line));
                        try { client.Send(new TunnelCommand { Cmd = "disconnect", Seq = seq }); } catch (Exception) { }
                        break;
                    }
                    if (ev.Ev == "state" && ev.State == "CONNECTED") connected = true;
                    if (ev.Ev == "log" && (ev.Line ?? "").Contains("Verification Failed", StringComparison.Ordinal))
                    {
                        Say("  the server refused the account (auth-failure: wrong password, expired, or another device already connected)");
                        break;
                    }
                    if (ev.Ev is "error" or "closed" || (ev.Ev == "state" && ev.State == "EXITING")) break;
                }
                if (!connected)
                {
                    Say("server " + row.Id + ": NOT connected");
                    try
                    {
                        var svc = Path.Combine(AppPaths.ProgramData, "logs", "service.log");
                        foreach (var l in File.ReadAllLines(svc).Where(l => l.Contains("[" + seq + "] mgmt<") || l.Contains("[" + seq + "] management")))
                            Say("  svc " + Clean(l));
                    }
                    catch (Exception ex) { Say("  service.log unreadable: " + ex.Message); }
                    continue;
                }
                string? after = null;
                for (var i = 0; i < 4 && (after == null || after == before); i++)
                {
                    Thread.Sleep(3000);
                    after = PublicIp();
                }
                var moved = after != null && before != null && after != before;
                Say("server " + row.Id + ": CONNECTED; public IP " + (after == null ? "unreadable" : moved ? "changed (traffic goes through the tunnel)" : "unchanged"));
                if (moved) ok++;
            }
            client.Send(new TunnelCommand { Cmd = "disconnect", Seq = ++seq });
            Thread.Sleep(2000);
            var back = PublicIp();
            Say("after disconnect public IP " + (back != null && back == before ? "is the runner's again" : "differs/unreadable"));
            Say(ok == picks.Count && picks.Count > 0 ? "RESULT PASS" : "RESULT FAIL");
            return ok == picks.Count && picks.Count > 0 ? 0 : 1;
        }
        catch (Exception ex)
        {
            Say("exception " + ex.GetType().Name + ": " + Clean(ex.Message));
            if (!string.IsNullOrEmpty(PipePeer.LastReason)) Say("identity: " + Clean(PipePeer.LastReason));
            return 2;
        }
    }

    /// <summary>Who runs this process: name, admin, INTERACTIVE, session. Used to prove CI ran as a standard user.</summary>
    public static string WhoAmI()
    {
        using var id = System.Security.Principal.WindowsIdentity.GetCurrent();
        var principal = new System.Security.Principal.WindowsPrincipal(id);
        var admin = principal.IsInRole(System.Security.Principal.WindowsBuiltInRole.Administrator);
        var interactive = id.Groups?.Any(g => g.Value == "S-1-5-4") == true;
        var adminSidPresent = id.Groups?.Any(g => g.Value == "S-1-5-32-544") == true;
        return id.Name + " admin=" + admin + " adminSidInToken=" + adminSidPresent + " interactive=" + interactive +
               " session=" + System.Diagnostics.Process.GetCurrentProcess().SessionId;
    }

    /// <summary>
    /// "ViraNet.exe --identity-probe &lt;report&gt;": only the app-side pipe identity check and the service's
    /// acceptance of this client. No account, no network. Exit 0 = the app would talk to the service.
    /// </summary>
    public static int Probe(string report)
    {
        var lines = new List<string>();
        void Say(string s) { lines.Add(s); try { File.WriteAllLines(report, lines); } catch (Exception) { } }
        try
        {
            Say("windows account: " + WhoAmI());
            using var pipe = new System.IO.Pipes.NamedPipeClientStream(".", PipePeer.PipeName, System.IO.Pipes.PipeDirection.InOut, System.IO.Pipes.PipeOptions.Asynchronous);
            pipe.Connect(8000);
            var ok = PipePeer.ServerIsOurService(pipe);
            Say("identity " + (ok ? "PASS" : "FAIL " + PipePeer.LastReason));
            Say("values: " + PipePeer.LastDiag);
            if (!ok) return 1;
            using var reader = new StreamReader(pipe, System.Text.Encoding.UTF8, false, 1024, leaveOpen: true);
            var hello = reader.ReadLine();
            Say("service accepted this client: " + (hello != null));
            Say(hello != null ? "PROBE PASS" : "PROBE FAIL (service closed the pipe; see service.log)");
            return hello != null ? 0 : 1;
        }
        catch (Exception ex)
        {
            Say("exception " + ex.GetType().Name + ": " + ex.Message);
            Say("PROBE FAIL");
            return 2;
        }
    }

    static string? PublicIp()
    {
        try
        {
            using var http = new HttpClient { Timeout = TimeSpan.FromSeconds(10) };
            return http.GetStringAsync("https://api.ipify.org").GetAwaiter().GetResult().Trim();
        }
        catch (Exception) { return null; }
    }
}
