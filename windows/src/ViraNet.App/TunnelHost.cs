using System.IO.Pipes;
using System.Net;
using System.Text;
using System.Text.Json;

namespace ViraNet.Desktop;

/// <summary>
/// Runs inside the ViraNet tunnel service (LocalSystem): one connected app at a time sends connect/disconnect
/// commands as JSON lines and gets tunnel events back. A new connect replaces the running tunnel, so switching
/// servers needs no new elevation.
/// </summary>
public static class TunnelHost
{
    static readonly JsonSerializerOptions Json = new() { PropertyNamingPolicy = JsonNamingPolicy.CamelCase };

    public static void Serve(Stream pipe, Action<string> trace)
    {
        using var reader = new StreamReader(pipe, Encoding.UTF8, false, 1024, leaveOpen: true);
        using var writer = new StreamWriter(pipe, new UTF8Encoding(false), 1024, leaveOpen: true) { AutoFlush = true };
        var writeLock = new object();
        var seq = 0;
        void Emit(TunnelEvent ev)
        {
            if (ev.Seq == 0) ev.Seq = seq;
            var line = JsonSerializer.Serialize(ev, Json);
            // service.log doubles as the connection log a user can send to support (no passwords ever reach events).
            if (ev.Ev is "log" or "note") trace("[" + ev.Seq + "] " + ev.Line);
            else if (ev.Ev is "state" or "error") trace("[" + ev.Seq + "] " + ev.Ev + " " + ev.State + ev.Kind + " " + (ev.Detail ?? ev.Message));
            var watch = System.Diagnostics.Stopwatch.StartNew();
            try
            {
                lock (writeLock) writer.WriteLine(line);
            }
            catch (Exception ex) { trace("pipe write failed: " + ex.Message); }
            if (watch.ElapsedMilliseconds > 2000) trace("pipe write took " + watch.ElapsedMilliseconds + " ms (" + ev.Ev + ")");
        }
        OpenVpnSession? session = null;
        WinDivertSplit? split = null;
        void StopAll()
        {
            // The old OpenVPN process must close its connection to the server as early as possible (the server
            // frees the account when it sees the connection close), so it is stopped first and the route and
            // packet-filter cleanup runs next to it, not before it.
            var old = session;
            session = null;
            var clock = System.Diagnostics.Stopwatch.StartNew();
            var stopping = old == null ? Task.CompletedTask : Task.Run(() => old.Stop());
            TunnelRoutes.Remove(trace);
            split?.Dispose();
            split = null;
            stopping.Wait();
            if (old != null) trace("tunnel closed in " + clock.ElapsedMilliseconds + " ms (OpenVPN stopped, routes and filter removed)");
        }
        try
        {
            Emit(new TunnelEvent { Ev = "ready" });
                string? line;
                while ((line = reader.ReadLine()) != null)
                {
                    TunnelCommand? cmd;
                    try { cmd = JsonSerializer.Deserialize<TunnelCommand>(line, Json); }
                    catch (JsonException) { continue; }
                    if (cmd == null) continue;
                    if (cmd.Cmd == "disconnect")
                    {
                        StopAll();
                        Emit(new TunnelEvent { Ev = "stopped", Seq = cmd.Seq });
                        continue;
                    }
                    if (cmd.Cmd != "connect") continue;
                    seq = cmd.Seq;
                    var mySeq = cmd.Seq;
                    void E(TunnelEvent ev) { ev.Seq = mySeq; Emit(ev); }
                    StopAll();
                    try
                    {
                        var physical = NetInfo.DefaultIpv4();
                        session = new OpenVpnSession();
                        var current = session;
                        var connected = false;
                        var mode = SplitRules.ModeOf(cmd.Mode);
                        var exes = cmd.Exes.ToList();
                        var self = cmd.SelfExe;
                        var host = cmd.ServerHost;
                        var serverPort = cmd.ServerPort;
                        session.StateChanged += (name, detail) =>
                        {
                            E(new TunnelEvent { Ev = "state", State = name, Detail = detail });
                            if (!name.Equals("CONNECTED", StringComparison.OrdinalIgnoreCase) || connected) return;
                            connected = true;
                            try
                            {
                                NicAddress? tunnel = null;
                                for (var i = 0; i < 40 && tunnel == null; i++)
                                {
                                    tunnel = NetInfo.Named("ViraNet");
                                    if (tunnel == null) Thread.Sleep(100);
                                }
                                if (mode != SplitMode.Only)
                                {
                                    var nic = tunnel ?? throw new InvalidOperationException("کارت شبکهٔ ViraNet پیدا نشد");
                                    TunnelRoutes.Add((int)nic.IfIndex, text => E(new TunnelEvent { Ev = "log", Line = text }));
                                }
                                if (mode == SplitMode.All)
                                {
                                    E(new TunnelEvent { Ev = "online" });
                                    return;
                                }
                                var phys = physical ?? throw new InvalidOperationException("کارت شبکه برای تقسیم برنامه‌ها پیدا نشد");
                                var tun = tunnel ?? throw new InvalidOperationException("کارت شبکه برای تقسیم برنامه‌ها پیدا نشد");
                                IPAddress? server = null;
                                if (!string.IsNullOrWhiteSpace(host))
                                {
                                    var ips = Dns.GetHostAddresses(host);
                                    server = ips.FirstOrDefault(a => a.AddressFamily == System.Net.Sockets.AddressFamily.InterNetwork);
                                }
                                split = new WinDivertSplit();
                                split.Start(mode, new SplitRules.Selection(mode, new HashSet<string>(exes, StringComparer.OrdinalIgnoreCase)),
                                    self, AppPaths.OpenVpnExe, phys, tun, server, serverPort);
                                E(new TunnelEvent { Ev = "split", Message = "تقسیم برنامه‌ها روشن شد" });
                                E(new TunnelEvent { Ev = "online" });
                            }
                            catch (Exception ex)
                            {
                                E(new TunnelEvent { Ev = "error", Kind = FailKind.Service.ToString(), Message = ex.Message });
                                if (session == current) StopAll();
                            }
                        };
                        session.Raw += text => trace("[" + mySeq + "] " + text);
                        session.Bytes += (inn, outb) => E(new TunnelEvent { Ev = "bytes", In = inn, Out = outb });
                        session.LogLine += text => E(new TunnelEvent { Ev = "log", Line = text });
                        session.Note += text => E(new TunnelEvent { Ev = "note", Line = text });
                        session.Exited += () =>
                        {
                            TunnelRoutes.Remove(trace);
                            split?.Dispose();
                            split = null;
                            var why = current.LastLines();
                            E(new TunnelEvent { Ev = "state", State = "EXITING", Detail = why.Length > 0 ? why : "process exited" });
                        };
                        if (ProfileGuard.Problem(cmd.Profile) is { } problem)
                            throw new ProfileException(FailKind.Parse, "این پروفایل گزینه‌ای دارد که سرویس اجرا نمی‌کند (" + problem + ")");
                        if (profileNeedsKey(cmd.Profile) && cmd.KeyPass.Length == 0)
                            throw new ProfileException(FailKind.Key);
                        Wintun.Ensure(text => E(new TunnelEvent { Ev = "log", Line = text }));
                        session.Start(cmd.Profile, cmd.User, cmd.Pass, cmd.KeyPass);
                    }
                    catch (ProfileException ex)
                    {
                        E(new TunnelEvent { Ev = "error", Kind = ex.Kind.ToString(), Message = ex.Message });
                        StopAll();
                    }
                    catch (Exception ex)
                    {
                        E(new TunnelEvent { Ev = "error", Kind = FailKind.Service.ToString(), Message = ex.Message });
                        StopAll();
                    }
                }
        }
        catch (IOException) { }
        finally
        {
            StopAll();
        }
    }

    static bool profileNeedsKey(string profile) =>
        profile.Contains("ENCRYPTED PRIVATE KEY", StringComparison.Ordinal);
}
