using System.Diagnostics;

namespace ViraNet.Desktop;

/// <summary>
/// On-link default routes (0.0.0.0/1 and 128.0.0.0/1) on the ViraNet Wintun adapter. The MikroTik servers push a
/// route-gateway outside the client's subnet, which Windows will not route through, so the service adds the
/// routes itself with no next hop once OpenVPN reports CONNECTED, and removes them on disconnect.
/// </summary>
public static class TunnelRoutes
{
    static readonly string[] Prefixes = { "0.0.0.0/1", "128.0.0.0/1" };
    static int _index = -1;
    static readonly object Gate = new();

    public static void Add(int ifIndex, Action<string> log)
    {
        lock (Gate)
        {
            RemoveLocked(log);
            foreach (var p in Prefixes)
                Netsh($"interface ipv4 add route prefix={p} interface={ifIndex} nexthop=0.0.0.0 metric=1 store=active", log);
            _index = ifIndex;
        }
    }

    public static void Remove(Action<string> log)
    {
        lock (Gate) RemoveLocked(log);
    }

    static void RemoveLocked(Action<string> log)
    {
        if (_index < 0) return;
        foreach (var p in Prefixes)
            Netsh($"interface ipv4 delete route prefix={p} interface={_index} nexthop=0.0.0.0 store=active", log, quiet: true);
        _index = -1;
    }

    static void Netsh(string args, Action<string> log, bool quiet = false)
    {
        try
        {
            var psi = new ProcessStartInfo(Path.Combine(Environment.SystemDirectory, "netsh.exe"), args)
            {
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true
            };
            using var p = Process.Start(psi)!;
            var output = (p.StandardOutput.ReadToEnd() + " " + p.StandardError.ReadToEnd()).Trim();
            p.WaitForExit(10000);
            if (!quiet || p.ExitCode != 0)
                log("route: netsh " + args.Split(' ')[2] + " " + args.Split(' ')[3] + " → " + (p.ExitCode == 0 ? "ok" : "exit " + p.ExitCode + " " + output));
        }
        catch (Exception ex)
        {
            log("route: netsh failed: " + ex.Message);
        }
    }
}
