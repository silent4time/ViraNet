using System.IO.Pipes;
using System.Net;
using System.Text;
using System.Text.Json;

namespace ViraNet.Desktop;

public static class HelperServer
{
    static readonly JsonSerializerOptions Json = new() { PropertyNamingPolicy = JsonNamingPolicy.CamelCase };

    public static int Run(string[] args)
    {
        var pipeName = Arg(args, "--pipe");
        if (string.IsNullOrEmpty(pipeName)) return 2;
        try
        {
            using var pipe = new NamedPipeClientStream(".", pipeName, PipeDirection.InOut, PipeOptions.Asynchronous);
            pipe.Connect(90_000);
            using var reader = new StreamReader(pipe, Encoding.UTF8, false, 1024, leaveOpen: true);
            using var writer = new StreamWriter(pipe, new UTF8Encoding(false), 1024, leaveOpen: true) { AutoFlush = true };
            var writeLock = new object();
            void Emit(TunnelEvent ev)
            {
                var line = JsonSerializer.Serialize(ev, Json);
                lock (writeLock)
                {
                    writer.WriteLine(line);
                }
            }
            Emit(new TunnelEvent { Ev = "ready" });
            OpenVpnSession? session = null;
            WinDivertSplit? split = null;
            void StopAll()
            {
                split?.Dispose();
                split = null;
                session?.Stop();
                session = null;
            }
            string? line;
            while ((line = reader.ReadLine()) != null)
            {
                TunnelCommand? cmd;
                try { cmd = JsonSerializer.Deserialize<TunnelCommand>(line, Json); }
                catch (JsonException) { continue; }
                if (cmd == null) continue;
                if (cmd.Cmd == "disconnect") break;
                if (cmd.Cmd != "connect") continue;
                StopAll();
                try
                {
                    var physical = NetInfo.DefaultIpv4();
                    session = new OpenVpnSession();
                    var connected = false;
                    var mode = SplitRules.ModeOf(cmd.Mode);
                    var exes = cmd.Exes.ToList();
                    var self = cmd.SelfExe;
                    var host = cmd.ServerHost;
                    var serverPort = cmd.ServerPort;
                    session.StateChanged += (name, detail) =>
                    {
                        Emit(new TunnelEvent { Ev = "state", State = name, Detail = detail });
                        if (!name.Equals("CONNECTED", StringComparison.OrdinalIgnoreCase) || connected) return;
                        connected = true;
                        if (mode == SplitMode.All) return;
                        try
                        {
                            NicAddress? tunnel = null;
                            for (var i = 0; i < 40 && tunnel == null; i++)
                            {
                                tunnel = NetInfo.Named("ViraNet");
                                if (tunnel == null) Thread.Sleep(100);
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
                            Emit(new TunnelEvent { Ev = "split", Message = "تقسیم برنامه‌ها روشن شد" });
                        }
                        catch (Exception ex)
                        {
                            Emit(new TunnelEvent { Ev = "error", Kind = FailKind.Service.ToString(), Message = ex.Message });
                            StopAll();
                        }
                    };
                    session.Bytes += (inn, outb) => Emit(new TunnelEvent { Ev = "bytes", In = inn, Out = outb });
                    session.LogLine += text => Emit(new TunnelEvent { Ev = "log", Line = text });
                    session.Exited += () =>
                    {
                        split?.Dispose();
                        split = null;
                        Emit(new TunnelEvent { Ev = "state", State = "EXITING", Detail = "process exited" });
                    };
                    if (profileNeedsKey(cmd.Profile) && cmd.KeyPass.Length == 0)
                        throw new ProfileException(FailKind.Key);
                    session.Start(cmd.Profile, cmd.User, cmd.Pass, cmd.KeyPass);
                }
                catch (ProfileException ex)
                {
                    Emit(new TunnelEvent { Ev = "error", Kind = ex.Kind.ToString(), Message = ex.Message });
                    StopAll();
                }
                catch (Exception ex)
                {
                    Emit(new TunnelEvent { Ev = "error", Kind = FailKind.Service.ToString(), Message = ex.Message });
                    StopAll();
                }
            }
            StopAll();
            return 0;
        }
        catch (Exception ex)
        {
            TryLog(ex.Message);
            return 1;
        }
    }

    static bool profileNeedsKey(string profile) =>
        profile.Contains("ENCRYPTED PRIVATE KEY", StringComparison.Ordinal);

    static string? Arg(string[] args, string name)
    {
        for (var i = 0; i < args.Length - 1; i++)
            if (args[i] == name) return args[i + 1];
        return null;
    }

    static void TryLog(string message)
    {
        try
        {
            Directory.CreateDirectory(AppPaths.LocalData);
            File.AppendAllText(Path.Combine(AppPaths.LocalData, "helper.log"), DateTime.Now.ToString("s") + " " + message + "\n");
        }
        catch (IOException) { }
    }
}
