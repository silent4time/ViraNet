using System.Text;
using System.Text.Json;

namespace ViraNet;

public sealed class ApiClient : IDisposable
{
    /// <summary>Fixed origin sent with every purchase from this Windows build.</summary>
    public const string PayClient = "viranet-windows";

    readonly HttpClient _http;
    readonly Uri _base;
    readonly bool _owns;

    public ApiClient(string baseUrl, HttpMessageHandler? handler = null)
    {
        if (!AppConfig.IsRealBackend(baseUrl))
            throw new ApiException(ApiException.MsgNotConfigured, ApiException.NotConfigured);
        _base = new Uri(baseUrl.TrimEnd('/') + "/");
        if (handler == null)
        {
            _http = new HttpClient { Timeout = TimeSpan.FromSeconds(35) };
            _owns = true;
        }
        else
        {
            _http = new HttpClient(handler, disposeHandler: false) { Timeout = TimeSpan.FromSeconds(35) };
            _owns = true;
        }
    }

    /// <summary>Timeout of the background checks at startup (subscription sync, update check).</summary>
    public static readonly TimeSpan BackgroundTimeout = TimeSpan.FromSeconds(8);

    public async Task<string> LoginAsync(string user, string pass, CancellationToken ct = default, bool background = false)
    {
        var body = JsonSerializer.Serialize(new Dictionary<string, string> { ["username"] = user, ["password"] = pass });
        return await SendAsync(HttpMethod.Post, "api/login", body, background ? BackgroundTimeout : TimeSpan.FromSeconds(30), ct).ConfigureAwait(false);
    }

    public async Task<string> VersionAsync(CancellationToken ct = default, bool background = false) =>
        await SendAsync(HttpMethod.Get, "app/version?platform=windows", null, background ? BackgroundTimeout : TimeSpan.FromSeconds(20), ct).ConfigureAwait(false);

    /// <summary>Sell offers, payment methods and the card to pay to (public; no account needed).</summary>
    public async Task<string> ConfigAsync(CancellationToken ct = default) =>
        await SendAsync(HttpMethod.Get, "api/config", null, TimeSpan.FromSeconds(20), ct).ConfigureAwait(false);

    /// <summary>Registers a payment with the viranet backend (same body as Android Api.order).</summary>
    public async Task<string> PreviewCouponAsync(string code, int planId, string kind, long amount = 0, CancellationToken ct = default)
    {
        var body = JsonSerializer.Serialize(new Dictionary<string, object>
        {
            ["code"] = code, ["plan_id"] = planId, ["kind"] = kind, ["amount"] = amount
        });
        return await SendAsync(HttpMethod.Post, "api/coupon/preview", body, TimeSpan.FromSeconds(20), ct).ConfigureAwait(false);
    }

    public async Task<string> OrderAsync(string kind, int planId, string tracking, string last4, string user, string pass,
        string method, long amount, string couponCode = "", CancellationToken ct = default)
    {
        var payload = new Dictionary<string, object>
        {
            ["kind"] = kind, ["plan_id"] = planId, ["tracking"] = tracking, ["card_last4"] = last4,
            ["username"] = user, ["password"] = pass, ["method"] = method, ["amount"] = amount,
            ["client"] = PayClient
        };
        if (!string.IsNullOrWhiteSpace(couponCode)) payload["coupon_code"] = couponCode.Trim();
        var body = JsonSerializer.Serialize(payload);
        return await SendAsync(HttpMethod.Post, "api/orders", body, TimeSpan.FromSeconds(30), ct).ConfigureAwait(false);
    }

    public async Task<string> OrderStatusAsync(int id, string token, CancellationToken ct = default) =>
        await SendAsync(HttpMethod.Get, "api/orders/" + id + "?token=" + Uri.EscapeDataString(token), null, TimeSpan.FromSeconds(20), ct).ConfigureAwait(false);

    public async Task SendReceiptAsync(int id, string token, byte[] photo)
    {
        try
        {
            using var body = new ByteArrayContent(photo);
            using var resp = await _http.PostAsync(new Uri(_base, "api/orders/" + id + "/receipt?token=" + Uri.EscapeDataString(token)), body).ConfigureAwait(false);
            if (resp.IsSuccessStatusCode) return;
            var detail = "خطای سرور (" + (int)resp.StatusCode + ")";
            try
            {
                using var doc = JsonDocument.Parse(await resp.Content.ReadAsStringAsync().ConfigureAwait(false));
                var d = JsonOpt.Str(doc.RootElement, "detail");
                if (!string.IsNullOrWhiteSpace(d)) detail = d;
            }
            catch (JsonException) { }
            throw new ApiException(detail, (int)resp.StatusCode);
        }
        catch (HttpRequestException) { throw new ApiException(ApiException.MsgUnreachable); }
        catch (OperationCanceledException) { throw new ApiException(ApiException.MsgUnreachable); }
    }

    public async Task CancelOrderAsync(int id, string token, CancellationToken ct = default) =>
        await SendAsync(HttpMethod.Post, "api/orders/" + id + "/cancel?token=" + Uri.EscapeDataString(token), "{}", TimeSpan.FromSeconds(30), ct).ConfigureAwait(false);

    async Task<string> SendAsync(HttpMethod method, string path, string? json, TimeSpan read, CancellationToken ct)
    {
        using var cts = CancellationTokenSource.CreateLinkedTokenSource(ct);
        cts.CancelAfter(read);
        try
        {
            using var req = new HttpRequestMessage(method, new Uri(_base, path));
            req.Headers.TryAddWithoutValidation("Accept", "application/json");
            if (json != null)
                req.Content = new StringContent(json, Encoding.UTF8, "application/json");
            using var resp = await _http.SendAsync(req, cts.Token).ConfigureAwait(false);
            var text = await resp.Content.ReadAsStringAsync(cts.Token).ConfigureAwait(false);
            if (text.Length > UpdateLogic.MaxMetaBytes && path.StartsWith("app/version", StringComparison.Ordinal))
                throw new ApiException("پاسخ نسخه بیش از حد بزرگ است");
            if (!resp.IsSuccessStatusCode)
            {
                var detail = "خطای سرور (" + (int)resp.StatusCode + ")";
                try
                {
                    using var doc = JsonDocument.Parse(string.IsNullOrWhiteSpace(text) ? "{}" : text);
                    var d = JsonOpt.Str(doc.RootElement, "detail");
                    if (!string.IsNullOrWhiteSpace(d)) detail = d;
                }
                catch (JsonException) { }
                throw new ApiException(detail, (int)resp.StatusCode);
            }
            return text;
        }
        catch (ApiException)
        {
            throw;
        }
        catch (OperationCanceledException) when (!ct.IsCancellationRequested)
        {
            throw new ApiException(ApiException.MsgUnreachable);
        }
        catch (HttpRequestException)
        {
            throw new ApiException(ApiException.MsgUnreachable);
        }
    }

    public void Dispose()
    {
        if (_owns) _http.Dispose();
    }
}

public static class ExitPlace
{
    /// <summary>
    /// One line "flag  city  ·  ip" from the reply of any of the lookup services. Field names differ between them:
    /// ip / query, country_code / countryCode / country_iso, and ipinfo.io / country.is put the two-letter code in "country".
    /// </summary>
    public static string Line(string json)
    {
        var p = Parse(json);
        return string.Join("  ·  ", new[] { Fmt.Flag(p.Country), string.IsNullOrWhiteSpace(p.City) ? null : p.City, p.Ip }.Where(s => !string.IsNullOrEmpty(s)));
    }

    public readonly record struct Place(string Ip, string Country, string City);

    public static Place Parse(string json)
    {
        using var doc = JsonDocument.Parse(json);
        var o = doc.RootElement;
        if (o.ValueKind != JsonValueKind.Object) throw new InvalidDataException("پاسخ مکان معتبر نیست");
        if (o.TryGetProperty("success", out var ok) && ok.ValueKind == JsonValueKind.False)
            throw new InvalidDataException(string.IsNullOrWhiteSpace(JsonOpt.Str(o, "message")) ? "مکان سرور خروجی مشخص نشد" : JsonOpt.Str(o, "message"));
        if (o.TryGetProperty("error", out var err) && err.ValueKind == JsonValueKind.True)
            throw new InvalidDataException(string.IsNullOrWhiteSpace(JsonOpt.Str(o, "reason")) ? "مکان سرور خروجی مشخص نشد" : JsonOpt.Str(o, "reason"));
        var ip = JsonOpt.Str(o, "ip");
        if (ip.Length == 0) ip = JsonOpt.Str(o, "query");
        var cc = JsonOpt.Str(o, "country_code");
        if (cc.Length == 0) cc = JsonOpt.Str(o, "countryCode");
        if (cc.Length == 0) cc = JsonOpt.Str(o, "country_iso");
        if (cc.Length == 0) { var c = JsonOpt.Str(o, "country"); if (c.Length == 2) cc = c; }
        var city = JsonOpt.Str(o, "city");
        if (!Fmt.LooksLikeIp(ip)) throw new InvalidDataException("آی‌پی خروجی نامعتبر است");
        return new Place(ip, cc, city);
    }
}
