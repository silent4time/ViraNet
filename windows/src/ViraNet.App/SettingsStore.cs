using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace ViraNet.Desktop;

public sealed class SettingsStore
{
    public string SplitMode { get; set; } = "all";
    public List<string> SplitExes { get; set; } = new();
    public bool ShowSystem { get; set; }
    public string? AppliedFingerprint { get; set; }
    public int? LastServerId { get; set; }
    public long UpdateSnoozeCode { get; set; }
    public long UpdateSnoozeUntil { get; set; }
    public string? SessionUser { get; set; }
    public string? SessionSecret { get; set; }
    public string? SessionAccount { get; set; }
    public string? SessionCredKey { get; set; }
    public string? SessionGroup { get; set; }
    public bool TrayHintShown { get; set; }
    /// <summary>Last registered order (id and its lookup token), like Android prefs order_id / order_token.</summary>
    public int? OrderId { get; set; }
    public string? OrderToken { get; set; }

    static readonly JsonSerializerOptions Json = new() { WriteIndented = true };

    public static SettingsStore Load()
    {
        try
        {
            if (File.Exists(AppPaths.SettingsFile))
                return JsonSerializer.Deserialize<SettingsStore>(File.ReadAllText(AppPaths.SettingsFile)) ?? new SettingsStore();
        }
        catch (Exception ex) when (ex is IOException or JsonException or UnauthorizedAccessException)
        {
        }
        return new SettingsStore();
    }

    public void Save()
    {
        AppPaths.EnsureLocal();
        var tmp = AppPaths.SettingsFile + ".tmp";
        File.WriteAllText(tmp, JsonSerializer.Serialize(this, Json));
        File.Move(tmp, AppPaths.SettingsFile, true);
    }

    public void SaveSecret(string password)
    {
        var bytes = Encoding.UTF8.GetBytes(password);
        SessionSecret = Convert.ToBase64String(ProtectedData.Protect(bytes, null, DataProtectionScope.CurrentUser));
    }

    public string? ReadSecret()
    {
        if (string.IsNullOrEmpty(SessionSecret)) return null;
        try
        {
            var raw = ProtectedData.Unprotect(Convert.FromBase64String(SessionSecret), null, DataProtectionScope.CurrentUser);
            return Encoding.UTF8.GetString(raw);
        }
        catch (Exception ex) when (ex is CryptographicException or FormatException)
        {
            return null;
        }
    }

    public void ClearSession()
    {
        SessionUser = null;
        SessionSecret = null;
        SessionAccount = null;
        SessionCredKey = null;
        SessionGroup = null;
    }

    public SplitRules.Selection Selection() =>
        new(SplitRules.ModeOf(SplitMode), new HashSet<string>(SplitExes, StringComparer.OrdinalIgnoreCase));

    public void Remember(SplitRules.Selection selection)
    {
        var n = selection.Normalized();
        SplitMode = SplitRules.ModeName(n.Mode);
        SplitExes = n.Exes.ToList();
    }
}
