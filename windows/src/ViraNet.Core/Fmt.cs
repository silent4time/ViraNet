using System.Globalization;
using System.Text;

namespace ViraNet;

/// <summary>Persian digits and the formats the Android app shows. Kept identical so the screens match.</summary>
public static class Fmt
{
    public static string Fa(object? n)
    {
        var s = n?.ToString() ?? "";
        var b = new StringBuilder(s.Length);
        foreach (var ch in s)
            b.Append(ch is >= '0' and <= '9' ? (char)('۰' + (ch - '0')) : ch);
        return b.ToString();
    }

    public static string JalaliDate(string raw)
    {
        var ascii = new StringBuilder(raw.Length);
        foreach (var ch in raw)
        {
            ascii.Append(ch switch
            {
                >= '۰' and <= '۹' => (char)('0' + (ch - '۰')),
                >= '٠' and <= '٩' => (char)('0' + (ch - '٠')),
                _ => ch
            });
        }
        var text = ascii.ToString();
        var m = System.Text.RegularExpressions.Regex.Match(text, @"(\d{4})\D+(\d{1,2})\D+(\d{1,2})");
        if (!m.Success) return Fa(raw);
        return Fa($"{m.Groups[1].Value}/{m.Groups[2].Value.PadLeft(2, '0')}/{m.Groups[3].Value.PadLeft(2, '0')}");
    }

    /// <summary>Toman amounts with Persian digits and the Arabic thousands separator, as Android Fmt.money.</summary>
    public static string Money(long n) => Fa(n.ToString("#,0", CultureInfo.InvariantCulture)).Replace(',', '٬');

    public static string Dec(string s) => Fa(s).Replace('.', '٫');

    public static (string Value, string Unit) Rate(double bps)
    {
        if (bps < 0 || double.IsNaN(bps)) return ("—", "");
        if (bps >= 1024 * 1024)
            return (Dec(string.Format(CultureInfo.InvariantCulture, "{0:0.0}", bps / (1024 * 1024))), "مگابایت/ثانیه");
        if (bps >= 1024)
            return (Fa(string.Format(CultureInfo.InvariantCulture, "{0:0}", bps / 1024)), "کیلوبایت/ثانیه");
        return (Fa(string.Format(CultureInfo.InvariantCulture, "{0:0}", bps)), "بایت/ثانیه");
    }

    public static string Total(long n)
    {
        if (n < 0) return "—";
        if (n >= 1024L * 1024 * 1024)
            return Dec(string.Format(CultureInfo.InvariantCulture, "{0:0.00}", n / (1024.0 * 1024 * 1024))) + " گیگابایت";
        if (n >= 1024L * 1024)
            return Dec(string.Format(CultureInfo.InvariantCulture, "{0:0.0}", n / (1024.0 * 1024))) + " مگابایت";
        if (n >= 1024)
            return Fa(string.Format(CultureInfo.InvariantCulture, "{0:0}", n / 1024.0)) + " کیلوبایت";
        return Fa(n) + " بایت";
    }

    public static string? Flag(string? code)
    {
        var c = code?.Trim().ToUpperInvariant();
        if (c is null || c.Length != 2 || c[0] is < 'A' or > 'Z' || c[1] is < 'A' or > 'Z') return null;
        return char.ConvertFromUtf32(0x1F1E6 + c[0] - 'A') + char.ConvertFromUtf32(0x1F1E6 + c[1] - 'A');
    }

    public static bool LooksLikeIp(string s)
    {
        var v4 = System.Text.RegularExpressions.Regex.Match(s, @"^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$");
        if (v4.Success)
            return v4.Groups.Cast<System.Text.RegularExpressions.Group>().Skip(1).All(g => int.TryParse(g.Value, out var n) && n is >= 0 and <= 255);
        return s.Count(ch => ch == ':') >= 2 && s.All(ch => char.IsDigit(ch) || ch is >= 'a' and <= 'f' || ch is >= 'A' and <= 'F' || ch == ':');
    }

    /// <summary>Local tunnel address from an OpenVPN CONNECTED detail ("SUCCESS,10.8.0.6,...").</summary>
    public static string? TunnelFromState(string? state, string? msg)
    {
        if (!string.Equals(state, "CONNECTED", StringComparison.Ordinal)) return null;
        var parts = (msg ?? "").Split(',');
        if (parts.Length < 2) return null;
        var local = parts[1].Trim();
        return LooksLikeIp(local) ? local : null;
    }
}
