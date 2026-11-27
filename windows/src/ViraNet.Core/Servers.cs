using System.Text.Json;

namespace ViraNet;

public sealed record ServerRow(int Id, string Name, string Country, IReadOnlyList<string> Profiles)
{
    public bool Connectable => Profiles.Count > 0;
}

/// <summary>
/// Server packs baked beside the app (servers/mr.json and servers/s1s7.json), the same files the APK assets use.
/// The login reply's "servers" list is ignored: the VPN goes straight to the baked profiles.
/// </summary>
public static class Servers
{
    public const string Mr = "mr";
    public const string S1S7 = "s1s7";
    public const string Auto = "auto";
    public const string WireGuard = "wireguard";
    public static readonly HashSet<string> WireGuardProducts = new(StringComparer.Ordinal) { "59", "61", "66", "67", "68", "69", "73" };

    public static string NormalizeGroup(string? v) => (v ?? "").Trim().ToLowerInvariant() switch
    {
        Mr or "new" or "19" => Mr,
        _ => S1S7
    };

    public static string? KnownGroup(string? v) => (v ?? "").Trim().ToLowerInvariant() switch
    {
        Mr or "new" or "19" => Mr,
        S1S7 or "old" => S1S7,
        _ => null
    };

    public static bool BackendMatches(string? backendGroup, string pinned, bool unified) =>
        unified || (backendGroup ?? "").Trim().ToLowerInvariant() switch
        {
            "new" or Mr => pinned == Mr,
            "old" or S1S7 => pinned == S1S7,
            _ => false
        };

    public static bool IsWireGuard(JsonElement account)
    {
        if (account.ValueKind != JsonValueKind.Object) return false;
        if (JsonOpt.Has(account, "account_group") &&
            string.Equals(JsonOpt.Str(account, "account_group").Trim(), WireGuard, StringComparison.OrdinalIgnoreCase))
            return true;
        return !JsonOpt.Has(account, "account_group") &&
               WireGuardProducts.Contains(JsonOpt.Str(account, "product_id").Trim());
    }

    public static string? AccountGroup(JsonElement account)
    {
        if (account.ValueKind != JsonValueKind.Object) return null;
        if (JsonOpt.Bool(account, "offline") || IsWireGuard(account)) return null;
        if (JsonOpt.Has(account, "account_group")) return KnownGroup(JsonOpt.Str(account, "account_group"));
        if (JsonOpt.Has(account, "product_id") && string.IsNullOrWhiteSpace(JsonOpt.Str(account, "product_id"))) return null;
        return KnownGroup(JsonOpt.Str(account, "group"));
    }

    public static string? GroupForAccount(JsonElement? account, string? savedGroup) =>
        account is { } a ? AccountGroup(a) ?? KnownGroup(savedGroup) : KnownGroup(savedGroup);

    public static IReadOnlyList<ServerRow> ParsePack(string json)
    {
        using var doc = JsonDocument.Parse(json);
        if (!doc.RootElement.TryGetProperty("servers", out var arr) || arr.ValueKind != JsonValueKind.Array)
            return Array.Empty<ServerRow>();
        var list = new List<ServerRow>();
        foreach (var row in arr.EnumerateArray())
        {
            if (row.ValueKind != JsonValueKind.Object) continue;
            var id = 0;
            if (row.TryGetProperty("id", out var idEl) && idEl.TryGetInt32(out var n)) id = n;
            list.Add(new ServerRow(id, JsonOpt.Str(row, "name"), JsonOpt.Str(row, "country"), ProfilesOf(row)));
        }
        return list;
    }

    public static IReadOnlyList<string> ProfilesOf(JsonElement row)
    {
        var list = new List<string>();
        if (row.TryGetProperty("ovpns", out var arr) && arr.ValueKind == JsonValueKind.Array)
        {
            foreach (var item in arr.EnumerateArray())
            {
                var text = item.ValueKind == JsonValueKind.String ? item.GetString() : null;
                if (!string.IsNullOrWhiteSpace(text)) list.Add(text);
            }
        }
        if (list.Count == 0)
        {
            var one = JsonOpt.Str(row, "ovpn");
            if (!string.IsNullOrWhiteSpace(one)) list.Add(one);
        }
        return list;
    }

    public static IReadOnlyList<ServerRow> RowsFor(
        AppConfig config,
        JsonElement? account,
        string? savedGroup,
        IReadOnlyDictionary<string, IReadOnlyList<ServerRow>> baked)
    {
        if (!config.Unified)
            return baked.TryGetValue(config.ServerGroup, out var pinned) ? pinned : Array.Empty<ServerRow>();
        var g = GroupForAccount(account, savedGroup);
        if (g == null) return Array.Empty<ServerRow>();
        return baked.TryGetValue(g, out var rows) ? rows : Array.Empty<ServerRow>();
    }

    public static IReadOnlyDictionary<string, IReadOnlyList<ServerRow>> LoadPacks(string directory)
    {
        var map = new Dictionary<string, IReadOnlyList<ServerRow>>(StringComparer.OrdinalIgnoreCase);
        foreach (var group in new[] { Mr, S1S7 })
        {
            var path = Path.Combine(directory, group + ".json");
            try
            {
                if (File.Exists(path)) map[group] = ParsePack(File.ReadAllText(path));
            }
            catch (IOException) { }
            catch (JsonException) { }
            catch (UnauthorizedAccessException) { }
        }
        return map;
    }
}
