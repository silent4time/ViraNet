namespace ViraNet;

/// <summary>
/// The tunnel service runs OpenVPN as LocalSystem, so it only accepts profiles made of plain client options.
/// Anything that runs programs, loads plugins, writes or reads files, or changes where OpenVPN keeps its state is
/// refused (the same idea as the OpenVPN interactive service, which validates options for non-admin users).
/// Key material must be inline (&lt;ca&gt;, &lt;cert&gt;, &lt;key&gt;, ...), never a file path.
/// </summary>
public static class ProfileGuard
{
    static readonly HashSet<string> Allowed = new(StringComparer.OrdinalIgnoreCase)
    {
        "client", "tls-client", "pull", "dev", "dev-type", "proto", "remote", "remote-random", "remote-random-hostname",
        "resolv-retry", "nobind", "bind", "lport", "float", "persist-key", "persist-tun", "persist-remote-ip",
        "remote-cert-tls", "remote-cert-ku", "remote-cert-eku", "ns-cert-type", "verify-x509-name",
        "cipher", "data-ciphers", "data-ciphers-fallback", "ncp-ciphers", "ncp-disable", "auth", "auth-nocache",
        "auth-retry", "auth-user-pass", "key-direction", "tls-version-min", "tls-version-max", "tls-cipher",
        "tls-ciphersuites", "tls-groups", "tls-cert-profile", "tls-timeout", "hand-window", "tran-window",
        "reneg-sec", "reneg-bytes", "reneg-pkts", "keepalive", "ping", "ping-restart", "ping-exit", "ping-timer-rem",
        "inactive", "explicit-exit-notify", "connect-retry", "connect-retry-max", "connect-timeout",
        "server-poll-timeout", "redirect-gateway", "redirect-private", "route", "route-nopull", "route-delay",
        "route-method", "route-metric", "pull-filter", "dhcp-option", "block-outside-dns", "block-ipv6",
        "ignore-unknown-option", "sndbuf", "rcvbuf", "fast-io", "tun-mtu", "tun-mtu-extra", "link-mtu", "mssfix",
        "fragment", "mtu-disc", "comp-lzo", "compress", "allow-compression", "comp-noadapt", "topology",
        "ip-win32", "register-dns", "verb", "mute", "mute-replay-warnings", "replay-window", "push-peer-info",
        "setenv", "setenv-safe", "providers", "allow-pull-fqdn", "allow-recursive-routing", "tun-ipv6",
        "ifconfig-nowarn", "machine-readable-output", "suppress-timestamps", "windows-driver",
        "disable-dco", "server-poll-timeout", "socket-flags", "passtos", "max-routes", "route-ipv6", "ifconfig-ipv6"
    };

    /// <summary>Inline blocks that may hold key material.</summary>
    static readonly HashSet<string> Blocks = new(StringComparer.OrdinalIgnoreCase)
    {
        "ca", "cert", "key", "tls-auth", "tls-crypt", "tls-crypt-v2", "extra-certs", "dh", "secret", "crl-verify"
    };

    /// <summary>Returns null when the profile may run as LocalSystem, else the first problem.</summary>
    public static string? Problem(string text)
    {
        string? block = null;
        var n = 0;
        foreach (var raw in text.Replace("\r\n", "\n").Replace('\r', '\n').Split('\n'))
        {
            n++;
            var line = raw.Trim();
            if (block != null)
            {
                if (line.Equals("</" + block + ">", StringComparison.OrdinalIgnoreCase)) block = null;
                continue;
            }
            if (line.Length == 0 || line[0] == '#' || line[0] == ';') continue;
            if (line[0] == '<')
            {
                var name = line.Trim('<', '>');
                if (line.EndsWith('>') && !name.StartsWith('/') && Blocks.Contains(name)) { block = name; continue; }
                return "line " + n + ": block <" + name + "> is not allowed";
            }
            var parts = line.Split((char[])[' ', '\t'], StringSplitOptions.RemoveEmptyEntries);
            var opt = parts[0].TrimStart('-');
            if (!Allowed.Contains(opt)) return "line " + n + ": option '" + opt + "' is not allowed";
            switch (opt.ToLowerInvariant())
            {
                // A file argument would make SYSTEM read a file (or, for setenv, feed a script).
                case "auth-user-pass" when parts.Length > 1:
                    return "line " + n + ": auth-user-pass must not name a file";
                case "setenv" or "setenv-safe":
                    var ok = parts.Length > 2 && parts[1].Equals("opt", StringComparison.OrdinalIgnoreCase)
                        ? Allowed.Contains(parts[2].TrimStart('-'))
                        : parts.Length > 1 && (parts[1].Equals("CLIENT_CERT", StringComparison.OrdinalIgnoreCase) ||
                                               parts[1].StartsWith("UV_", StringComparison.OrdinalIgnoreCase));
                    if (!ok) return "line " + n + ": this setenv is not allowed";
                    break;
                case "providers" when parts.Skip(1).Any(p => p is not ("legacy" or "default")):
                    return "line " + n + ": only the legacy and default providers are allowed";
                case "windows-driver" when parts.Length > 1 && !parts[1].Equals("wintun", StringComparison.OrdinalIgnoreCase):
                    return "line " + n + ": only the wintun driver is supported";
                case "ignore-unknown-option" when parts.Skip(1).Any(p => !Allowed.Contains(p)):
                    return "line " + n + ": ignore-unknown-option may only list allowed options";
            }
        }
        return block != null ? "block <" + block + "> is not closed" : null;
    }
}
