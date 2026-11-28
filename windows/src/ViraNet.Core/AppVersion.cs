namespace ViraNet;

/// <summary>
/// Windows client version. 0.7.1 (701): new look, installer, signature. 0.7.2 (702): tunnel service (no UAC per
/// connect), Wintun adapter, no-scroll home screen. Both are Windows-only on top of the Android 0.7.0 feature level.
/// Feature level is the same as Android 0.7.0 (versionCode 700). The repository VERSION file is the server version and stays 0.7.0.
/// </summary>
public static class AppVersion
{
    public const string Name = "0.7.2";
    public const long Code = 702;

    /// <summary>Same numbering as the Android app and the backend: 0.7.0 → 700, 0.6.11 → 611.</summary>
    public static long CodeOf(string? version)
    {
        if (string.IsNullOrWhiteSpace(version)) return 0;
        var text = version.Trim();
        if (text.Length > 0 && (text[0] == 'v' || text[0] == 'V')) text = text[1..];
        var parts = text.Split('.');
        if (parts.Length < 3) return 0;
        if (!int.TryParse(parts[0], out var major) || !int.TryParse(parts[1], out var minor) || !int.TryParse(parts[2], out var patch))
            return 0;
        if (major is < 0 or > 99 || minor is < 0 or > 99 || patch is < 0 or > 99) return 0;
        return major * 1000L + minor * 100L + patch;
    }
}
