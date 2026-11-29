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
            // Switch path: first server, second server, back to the first. The window does the same on a server
            // change: a new connect command over the same pipe, no disconnect first from the user's side.
            var order = picks.Count >= 2 ? new List<ServerRow> { picks[0], picks[1], picks[0] } : picks;
            var hop = 0;
            string? lastExitIp = null;
            foreach (var row in order)
            {
                hop++;
                var built = ProfileBuilder.Build(OvpnMerge.Merge(row.Profiles) ?? row.Profiles[0], SplitMode.All);
                Say("hop " + hop + ": server " + row.Id + " → " + string.Join(", ", built.Remotes));
                var hopStart = DateTime.UtcNow;
                var inUse = 0;
                var transport = 0;
                var connected = false;
                if (hop > 1) client.Send(new TunnelCommand { Cmd = "disconnect", Seq = seq }); // as the window: disconnect, then connect
                while (!connected)
                {
                    seq++;
                    client.Send(new TunnelCommand
                    {
                        Cmd = "connect", Seq = seq, Profile = built.Text, User = LoginLogic.NormalizeUser(user), Pass = LoginLogic.NormalizePass(pass),
                        KeyPass = config.KeyPassphrase, Mode = "all", SelfExe = Environment.ProcessPath ?? ""
                    });
                    if (seq == 1) Say("identity: " + ServiceClient.LastIdentity);
                    var deadline = DateTime.UtcNow.AddSeconds(75);
                    FailKind? failed = null;
                    var online = false;
                    while (DateTime.UtcNow < deadline && !connected && failed == null)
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
                            failed = ConnectText.RefineAuth(kind, true, false, false);
                            Say("  APP WOULD FAIL (" + failed + ") and disconnect because of this log line: " + Clean(ev.Line));
                            try { client.Send(new TunnelCommand { Cmd = "disconnect", Seq = seq }); } catch (Exception) { }
                            break;
                        }
                        if (ev.Ev == "state" && ev.State == "CONNECTED") connected = true;
                        if (ev.Ev is "error" or "closed" || (ev.Ev == "state" && ev.State == "EXITING")) { failed ??= FailKind.Exited; break; }
                    }
                    if (connected) break;
                    if (failed is { } f && Reconnect.IsInUse(f) && hop > 1 && DateTime.UtcNow - hopStart < Reconnect.Window)
                    {
                        inUse++;
                        Say("  server still counts the previous session (" + f + "); the window waits " + (int)Reconnect.Pause.TotalSeconds + " s and tries again (retry " + inUse + ", " + (int)(DateTime.UtcNow - hopStart).TotalSeconds + " s since the switch)");
                        Thread.Sleep(Reconnect.Pause);
                        continue;
                    }
                    if (failed is FailKind.Unreachable or FailKind.Exited or FailKind.Timeout && transport < 2 && DateTime.UtcNow - hopStart < TimeSpan.FromSeconds(150))
                    {
                        transport++;
                        Say("  the GitHub runner could not reach this server (" + failed + "); trying again (" + transport + "/2). Not a client problem.");
                        try { client.Send(new TunnelCommand { Cmd = "disconnect", Seq = seq }); } catch (Exception) { }
                        Thread.Sleep(3000);
                        continue;
                    }
                    break;
                }
                if (!connected)
                {
                    Say("hop " + hop + ": server " + row.Id + ": NOT connected");
                    try
                    {
                        var svc = Path.Combine(AppPaths.ProgramData, "logs", "service.log");
                        foreach (var l in File.ReadAllLines(svc).Where(l => l.Contains("[" + seq + "] mgmt<") || l.Contains("[" + seq + "] management")))
                            Say("  svc " + Clean(l));
                    }
                    catch (Exception ex) { Say("  service.log unreadable: " + ex.Message); }
                    continue;
                }
                var took = (DateTime.UtcNow - hopStart).TotalSeconds;
                Say("hop " + hop + ": CONNECTED " + took.ToString("0.0") + " s after the connect command" + (hop > 1 ? " (switch; in-use retries: " + inUse + ")" : ""));
                // Exit place, with the same code the window runs. The routes of the tunnel come a moment after CONNECTED.
                var onlineSeen = false;
                var waitUntil = DateTime.UtcNow.AddSeconds(10);
                while (!onlineSeen && DateTime.UtcNow < waitUntil)
                {
                    if (!events.TryTake(out var ev2, 1000)) continue;
                    if (ev2.Seq != 0 && ev2.Seq != seq) continue;
                    if (ev2.Ev == "online") onlineSeen = true;
                }
                Say("  service reported the tunnel routes: " + (onlineSeen ? "yes" : "no (the window starts the lookup after 6 s anyway)"));
                var lookupStart = DateTime.UtcNow;
                var place = ExitLookup.FindAsync(() => true, t => Say("  " + t), CancellationToken.None, 6).GetAwaiter().GetResult();
                var flag = false;
                if (place is { } pl)
                {
                    try { flag = System.Windows.Application.GetResourceStream(new Uri("pack://application:,,,/Assets/Flags/" + pl.Country.ToLowerInvariant() + ".png", UriKind.Absolute)) != null; } catch (Exception) { }
                    Say("  exit address equals the runner's own address: " + (before != null && pl.Ip == before) + "; (CI diagnostic)");
                    Say("  exit place after " + (DateTime.UtcNow - lookupStart).TotalSeconds.ToString("0.0") + " s: country " + pl.Country + ", city " + (pl.City.Length == 0 ? "(none)" : pl.City) + ", flag picture " + (flag ? "present" : "MISSING") + (lastExitIp != null && lastExitIp != pl.Ip ? ", address differs from the previous server" : ""));
                }
                else Say("  exit place: NOT found");
                // CI diagnostic: ipwho.is bound to the tunnel adapter and not bound, and what each says about the runner's own address.
                foreach (var bind in new[] { true, false })
                {
                    ExitLookup.BindToTunnel = bind;
                    try
                    {
                        using var cts = new CancellationTokenSource(9000);
                        var d = ExitLookup.OnceAsync(ExitLookup.Endpoints[0], cts.Token).GetAwaiter().GetResult();
                        Say("  diagnostic ipwho.is " + (bind ? "bound to tunnel" : "not bound") + ": ok, runner's own address: " + (before != null && d.Ip == before) + ", same as lookup result: " + (place is { } pq && pq.Ip == d.Ip));
                    }
                    catch (Exception ex) { Say("  diagnostic ipwho.is " + (bind ? "bound to tunnel" : "not bound") + ": " + ex.GetType().Name + " " + (ex.InnerException?.GetType().Name ?? "")); }
                    finally { ExitLookup.BindToTunnel = true; }
                }
                string? after = null;
                for (var i = 0; i < 4 && (after == null || after == before); i++)
                {
                    if (i > 0) Thread.Sleep(3000);
                    after = PublicIp();
                }
                var moved = after != null && before != null && after != before;
                var same = place is { } p2 && after != null && p2.Ip == after;
                Say("hop " + hop + ": server " + row.Id + ": public IP " + (after == null ? "unreadable" : moved ? "changed (traffic goes through the tunnel)" : "unchanged") +
                    "; exit lookup address " + (place == null ? "none" : same ? "matches it" : "DIFFERS from it"));
                if (place is { } p3) lastExitIp = p3.Ip;
                if (moved && place is { } pp && same && pp.Country.Length == 2 && flag) ok++;
            }
            picks = order;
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
