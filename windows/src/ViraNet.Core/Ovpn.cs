using System.Text.RegularExpressions;

namespace ViraNet;

public sealed class ProfileException : Exception
{
    public FailKind Kind { get; }
    public ProfileException(FailKind kind, string? detail = null) : base(detail ?? kind.ToString()) => Kind = kind;
}

/// <summary>
/// Folds several transports of one server into one OpenVPN profile. Same rules as the Android client.
/// </summary>
public static class OvpnMerge
{
    public const int PerRemoteTimeout = 15;

    static readonly Regex RemoteRe = new(@"^\s*remote\s+(\S+)(?:\s+(\S+))?(?:\s+(\S+))?\s*$", RegexOptions.Compiled);
    static readonly Regex ProtoRe = new(@"^\s*proto\s+(\S+)\s*$", RegexOptions.Compiled);
    static readonly Regex TimeoutRe = new(@"^\s*(connect-timeout|server-poll-timeout)\s+\S+\s*$", RegexOptions.Compiled);

    sealed class Parsed
    {
        public required List<string> Remotes { get; init; }
        public required List<string> Rest { get; init; }
        public int FirstRemoteAt { get; init; }
    }

    static Parsed? Parse(string text)
    {
        var lines = text.Replace("\r\n", "\n").Replace('\r', '\n').Split('\n');
        string? proto = null;
        foreach (var l in lines)
        {
            var pm = ProtoRe.Match(l);
            if (pm.Success) proto = pm.Groups[1].Value;
        }
        var remotes = new List<string>();
        var rest = new List<string>();
        var first = -1;
        foreach (var l in lines)
        {
            var m = RemoteRe.Match(l);
            if (m.Success)
            {
                if (first < 0) first = rest.Count;
                var host = m.Groups[1].Value;
                var port = m.Groups[2].Success && m.Groups[2].Value.Length > 0 ? m.Groups[2].Value : "1194";
                var p = m.Groups[3].Success && m.Groups[3].Value.Length > 0 ? m.Groups[3].Value : proto ?? "";
                remotes.Add(string.Join(" ", new[] { "remote", host, port, p }.Where(s => s.Length > 0)));
                continue;
            }
            if (ProtoRe.IsMatch(l) || TimeoutRe.IsMatch(l)) continue;
            rest.Add(l.TrimEnd());
        }
        if (remotes.Count == 0) return null;
        return new Parsed { Remotes = remotes, Rest = rest, FirstRemoteAt = first < 0 ? 0 : first };
    }

    static List<string> Body(Parsed p) => p.Rest
        .Where(l => l.Length > 0 && !l.TrimStart().StartsWith('#') && !l.TrimStart().StartsWith(';'))
        .ToList();

    public static string? Merge(IReadOnlyList<string> texts)
    {
        var list = texts.Where(t => !string.IsNullOrWhiteSpace(t)).ToList();
        if (list.Count == 0) return null;
        if (list.Count == 1) return list[0];
        var parsed = new List<Parsed>();
        foreach (var t in list)
        {
            var p = Parse(t);
            if (p == null) return null;
            parsed.Add(p);
        }
        var baseBody = Body(parsed[0]);
        if (parsed.Any(p => !Body(p).SequenceEqual(baseBody))) return null;
        var remotes = new List<string>();
        foreach (var p in parsed)
            foreach (var r in p.Remotes)
                if (!remotes.Contains(r)) remotes.Add(r);
        if (remotes.Count == 1) return list[0];
        var head = parsed[0];
        var outLines = new List<string>();
        outLines.AddRange(head.Rest.Take(head.FirstRemoteAt));
        outLines.AddRange(remotes);
        outLines.Add("connect-timeout " + PerRemoteTimeout);
        outLines.AddRange(head.Rest.Skip(head.FirstRemoteAt));
        return string.Join("\n", outLines);
    }

    public static IReadOnlyList<string> RemotesOf(string text) =>
        Parse(text)?.Remotes.Select(r =>
        {
            var p = r.Split(' ');
            return p[1] + ":" + p[2] + (p.Length > 3 ? "/" + p[3] : "");
        }).ToList() ?? (IReadOnlyList<string>)Array.Empty<string>();
}

/// <summary>
/// Prepares one .ovpn for OpenVPN 2.6 on Windows. Account password and key passphrase are NOT written
/// into the file; the management interface supplies them.
/// </summary>
public static class ProfileBuilder
{
    public static readonly string[] ModernCiphers = ["AES-256-GCM", "AES-128-GCM", "CHACHA20-POLY1305"];
    public static readonly string[] TunnelDns = ["1.1.1.1", "8.8.8.8"];

    public sealed record Built(string Text, IReadOnlyList<string> Remotes, bool NeedsKeyPassphrase);

    public static Built Build(string ovpn, SplitMode mode)
    {
        if (string.IsNullOrWhiteSpace(ovpn)) throw new ProfileException(FailKind.NoProfile);
        var text = ovpn.Replace("\r\n", "\n").Replace('\r', '\n');
        text = StripInlineAuth(text);
        text = StripAskpass(text);
        if (!HasDirective(text, "auth-user-pass"))
            text = "auth-user-pass\n" + text;
        if (!HasDirective(text, "client"))
            text = "client\n" + text;
        if (!HasDirective(text, "dev"))
            text = "dev tun\n" + text;
        text = ApplyCipher(text);
        text = ApplyTimeout(text);
        text = ApplyRoutes(text, mode);
        var needsKey = text.Contains("ENCRYPTED PRIVATE KEY", StringComparison.Ordinal);
        return new Built(text.TrimEnd() + "\n", OvpnMerge.RemotesOf(text), needsKey);
    }

    public static void EnsureSecretsAbsent(string text, string accountPassword, string keyPassphrase)
    {
        if (accountPassword.Length >= 3 && text.Contains(accountPassword, StringComparison.Ordinal))
            throw new ProfileException(FailKind.Parse, "profile contains the account password");
        if (keyPassphrase.Length >= 3 && text.Contains(keyPassphrase, StringComparison.Ordinal))
            throw new ProfileException(FailKind.Parse, "profile contains the key passphrase");
    }

    static bool HasDirective(string text, string name) =>
        text.Split('\n').Any(l => l.TrimStart().StartsWith(name, StringComparison.Ordinal) &&
                                  (l.TrimStart().Length == name.Length || char.IsWhiteSpace(l.TrimStart()[name.Length])));

    static string StripInlineAuth(string text)
    {
        var re = new Regex(@"<auth-user-pass>.*?</auth-user-pass>\s*", RegexOptions.Singleline);
        var stripped = re.Replace(text, "");
        if (stripped == text) return text;
        return HasDirective(stripped, "auth-user-pass") ? stripped : "auth-user-pass\n" + stripped;
    }

    static string StripAskpass(string text) =>
        string.Join("\n", text.Split('\n').Where(l => !l.TrimStart().StartsWith("askpass", StringComparison.OrdinalIgnoreCase)));

    static string ApplyCipher(string text)
    {
        string? cipher = null;
        foreach (var line in text.Split('\n'))
        {
            var t = line.Trim();
            if (t.StartsWith("cipher ", StringComparison.OrdinalIgnoreCase))
                cipher = t["cipher ".Length..].Trim();
        }
        if (string.IsNullOrEmpty(cipher)) return text;
        if (text.Contains("data-ciphers ", StringComparison.OrdinalIgnoreCase) ||
            text.Contains("data-ciphers\t", StringComparison.OrdinalIgnoreCase))
            return EnsureFallback(text, cipher);
        var list = ModernCiphers.Append(cipher.ToUpperInvariant()).Distinct(StringComparer.OrdinalIgnoreCase);
        var extra = "data-ciphers " + string.Join(":", list);
        text = text.TrimEnd() + "\n" + extra + "\n";
        return EnsureFallback(text, cipher);
    }

    static string EnsureFallback(string text, string cipher)
    {
        if (cipher.Equals("none", StringComparison.OrdinalIgnoreCase)) return text;
        if (text.Contains("data-ciphers-fallback", StringComparison.OrdinalIgnoreCase)) return text;
        return text.TrimEnd() + "\ndata-ciphers-fallback " + cipher.ToUpperInvariant() + "\n";
    }

    static string ApplyTimeout(string text)
    {
        var kept = text.Split('\n').Where(l =>
        {
            var t = l.Trim();
            return !t.StartsWith("connect-timeout ", StringComparison.OrdinalIgnoreCase) &&
                   !t.StartsWith("server-poll-timeout ", StringComparison.OrdinalIgnoreCase);
        });
        return string.Join("\n", kept).TrimEnd() + "\nconnect-timeout " + OvpnMerge.PerRemoteTimeout + "\n";
    }

    static string ApplyRoutes(string text, SplitMode mode)
    {
        var lines = new List<string>();
        foreach (var line in text.Split('\n'))
        {
            var t = line.Trim();
            if (t.StartsWith("redirect-gateway", StringComparison.OrdinalIgnoreCase)) continue;
            if (mode == SplitMode.Only && t.StartsWith("dhcp-option ", StringComparison.OrdinalIgnoreCase)) continue;
            lines.Add(line);
        }
        var full = mode != SplitMode.Only;
        var add = full
            ? new[]
            {
                "pull-filter ignore \"redirect-gateway\"",
                "pull-filter ignore \"ifconfig-ipv6\"",
                "pull-filter ignore \"route-ipv6\"",
                // MikroTik pushes a route-gateway outside the client's subnet (same quirk Android works around), so
                // Windows refuses OpenVPN's 0/1 and 128/1 routes and traffic stays off the tunnel. OpenVPN only keeps
                // the server reachable outside the tunnel; the tunnel service adds on-link default routes on the
                // ViraNet adapter once CONNECTED (TunnelRoutes).
                "pull-filter ignore \"route-gateway\"",
                "route remote_host 255.255.255.255 net_gateway",
                // The servers now push DNS 8.8.8.8/1.1.1.1 too; on Windows OpenVPN then runs "netsh add dns" for an
                // address already set, netsh fails and OpenVPN exits fatally. Keep only our own pair.
                "pull-filter ignore \"dhcp-option DNS\"",
                "block-outside-dns",
                "dhcp-option DNS " + TunnelDns[0],
                "dhcp-option DNS " + TunnelDns[1],
                "sndbuf 524288",
                "rcvbuf 524288",
                "ignore-unknown-option block-ipv6",
                "block-ipv6"
            }
            : new[]
            {
                "pull-filter ignore \"redirect-gateway\"",
                "pull-filter ignore \"ifconfig-ipv6\"",
                "pull-filter ignore \"route-ipv6\"",
                "pull-filter ignore \"dhcp-option\"",
                "route-nopull",
                "sndbuf 524288",
                "rcvbuf 524288"
            };
        foreach (var o in add)
            if (!lines.Any(l => l.Trim() == o)) lines.Add(o);
        return string.Join("\n", lines.Where(l => l.Length > 0));
    }
}
