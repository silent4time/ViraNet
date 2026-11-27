using System.Text.Json;

namespace ViraNet;

/// <summary>
/// Same keys as the Android <c>assets/config.json</c>: backend_url, app_name, server_group, key_passphrase.
/// A template keeps the URL and the key passphrase empty. Real values are never committed.
/// </summary>
public sealed class AppConfig
{
    public string BackendUrl { get; }
    public string AppName { get; }
    public string ServerGroupRaw { get; }
    public string KeyPassphrase { get; }

    public AppConfig(string? backendUrl, string? appName, string? serverGroup, string? keyPassphrase)
    {
        BackendUrl = (backendUrl ?? "").Trim().TrimEnd('/');
        AppName = string.IsNullOrWhiteSpace(appName) ? "viranet" : appName.Trim();
        ServerGroupRaw = (serverGroup ?? "").Trim().ToLowerInvariant();
        KeyPassphrase = (keyPassphrase ?? "").TrimEnd('\n', '\r');
    }

    public bool Unified => ServerGroupRaw == Servers.Auto;

    /// <summary>Pinned group. "auto" is not a pack name; callers must check <see cref="Unified"/> first.</summary>
    public string ServerGroup => Servers.NormalizeGroup(ServerGroupRaw);

    public bool HasBackend => IsRealBackend(BackendUrl);

    public static bool IsRealBackend(string? url)
    {
        var u = (url ?? "").Trim().TrimEnd('/');
        if (!u.StartsWith("https://", StringComparison.OrdinalIgnoreCase) &&
            !u.StartsWith("http://", StringComparison.OrdinalIgnoreCase)) return false;
        var rest = u[(u.IndexOf("://", StringComparison.Ordinal) + 3)..];
        var host = rest.Split('/')[0].Split(':')[0].ToLowerInvariant();
        return host.Length > 0 && host != "example.com" && !host.EndsWith(".example.com", StringComparison.Ordinal);
    }

    public static AppConfig Parse(string json)
    {
        try
        {
            using var doc = JsonDocument.Parse(string.IsNullOrWhiteSpace(json) ? "{}" : json);
            var o = doc.RootElement;
            return new AppConfig(JsonOpt.Str(o, "backend_url"), JsonOpt.Str(o, "app_name"),
                JsonOpt.Str(o, "server_group"), JsonOpt.Str(o, "key_passphrase"));
        }
        catch (JsonException)
        {
            return new AppConfig("", "viranet", "", "");
        }
    }

    /// <summary>Search order: machine config, then the folder of the executable, then an empty template.</summary>
    public static AppConfig Load(string programDataFile, string besideExeFile)
    {
        foreach (var path in new[] { programDataFile, besideExeFile })
        {
            try
            {
                if (!string.IsNullOrEmpty(path) && File.Exists(path))
                    return Parse(File.ReadAllText(path));
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }
        return new AppConfig("", "viranet", "auto", "");
    }
}
