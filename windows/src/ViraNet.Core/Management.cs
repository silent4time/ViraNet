using System.Text;

namespace ViraNet;

public static class Management
{
    public static string Quote(string value)
    {
        if (value.Contains('\n') || value.Contains('\r'))
            throw new ProfileException(FailKind.Parse, "رمز نباید چندخطی باشد");
        return value.Replace("\\", "\\\\", StringComparison.Ordinal).Replace("\"", "\\\"", StringComparison.Ordinal);
    }

    public static string Username(string user) => "username \"Auth\" \"" + Quote(user) + "\"";
    public static string PasswordAuth(string pass) => "password \"Auth\" \"" + Quote(pass) + "\"";
    public static string PasswordKey(string pass) => "password \"Private Key\" \"" + Quote(pass) + "\"";

    public static bool TryState(string line, out string name, out string detail)
    {
        name = "";
        detail = "";
        const string prefix = ">STATE:";
        if (!line.StartsWith(prefix, StringComparison.Ordinal)) return false;
        var rest = line[prefix.Length..];
        var comma = rest.IndexOf(',');
        if (comma < 0) return false;
        var after = rest[(comma + 1)..];
        var comma2 = after.IndexOf(',');
        name = (comma2 < 0 ? after : after[..comma2]).Trim();
        detail = comma2 < 0 ? "" : after[(comma2 + 1)..];
        return name.Length > 0;
    }

    public static bool TryByteCount(string line, out long inbound, out long outbound)
    {
        inbound = outbound = 0;
        const string prefix = ">BYTECOUNT:";
        if (!line.StartsWith(prefix, StringComparison.Ordinal)) return false;
        var parts = line[prefix.Length..].Split(',');
        return parts.Length >= 2 && long.TryParse(parts[0], out inbound) && long.TryParse(parts[1], out outbound);
    }

    /// <summary>Returns "Auth" or "Private Key" when OpenVPN is asking, otherwise null.</summary>
    public static string? PasswordNeed(string line)
    {
        if (!line.StartsWith(">PASSWORD:Need ", StringComparison.Ordinal)) return null;
        if (line.Contains("'Private Key'", StringComparison.Ordinal)) return "Private Key";
        if (line.Contains("'Auth'", StringComparison.Ordinal)) return "Auth";
        return null;
    }

    public static string? LogText(string line)
    {
        const string prefix = ">LOG:";
        if (!line.StartsWith(prefix, StringComparison.Ordinal)) return null;
        var rest = line[prefix.Length..];
        var first = rest.IndexOf(',');
        if (first < 0) return rest;
        var second = rest.IndexOf(',', first + 1);
        return second < 0 ? rest[(first + 1)..] : rest[(second + 1)..];
    }
}
