using System.Text.Json;

namespace ViraNet;

/// <summary>Which sell offers the buy and renew screens may show. Same rules as Android Shop.kt.</summary>
public static class Shop
{
    public const string New = "new";
    public const string Renew = "renew";

    public static string PlanProduct(JsonElement plan)
    {
        var id = JsonOpt.Str(plan, "product_id").Trim();
        return id.Length > 0 ? id : JsonOpt.Str(plan, "product").Trim();
    }

    public static string AccountProduct(JsonElement account)
    {
        var id = JsonOpt.Str(account, "account_product_id").Trim();
        return id.Length > 0 ? id : JsonOpt.Str(account, "product_id").Trim();
    }

    /// <summary>
    /// Purchase lists every offer of that kind. Renewal lists only the offer of this account:
    /// the same product id, or when the account is an older OpenVPN product, the one offer of its group.
    /// An unknown account is not guessed at.
    /// </summary>
    public static List<JsonElement> Visible(JsonElement plans, string kind, JsonElement? account)
    {
        var all = new List<JsonElement>();
        if (plans.ValueKind == JsonValueKind.Array)
            foreach (var p in plans.EnumerateArray())
                if (p.ValueKind == JsonValueKind.Object && Offers(p, kind)) all.Add(p.Clone());
        if (kind != Renew) return all;
        if (account is not { ValueKind: JsonValueKind.Object } acc) return new();
        var pid = AccountProduct(acc);
        var group = Servers.AccountGroup(acc);
        if (pid.Length == 0 && group == null) return new();
        if (pid.Length > 0)
        {
            var exact = all.Where(p => PlanProduct(p) == pid).ToList();
            if (exact.Count > 0) return exact;
        }
        if (group == null) return new();
        var mr = group == Servers.Mr;
        return all.Where(p =>
        {
            var pp = PlanProduct(p);
            return pp.Length > 0 && (pp == "19") == mr;
        }).ToList();
    }

    /// <summary>Price shown for the plan: the renewal price when renewing and the plan has one.</summary>
    public static long Price(JsonElement plan, string kind) =>
        kind == Renew && JsonOpt.Has(plan, "renew_toman") ? JsonOpt.Long(plan, "renew_toman") : JsonOpt.Long(plan, "price_toman");

    static bool Offers(JsonElement plan, string kind)
    {
        var k = JsonOpt.Str(plan, "kind");
        if (k.Length == 0) k = "both";
        return k == "both" || k == kind;
    }
}
