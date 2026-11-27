using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace ViraNet;

public sealed class ApiException : Exception
{
    public const int NotConfigured = -1;
    public const string MsgNotConfigured = "خرید و تمدید از داخل این نسخهٔ برنامه هنوز فعال نشده است. برای خرید یا تمدید اشتراک با پشتیبانی viranet تماس بگیرید.";
    public const string MsgUnreachable = "سرور مدیریت viranet در دسترس نیست. اینترنت را بررسی کنید و کمی بعد دوباره تلاش کنید.";

    public int Code { get; }
    public bool Offline => Code <= 0 || Code >= 500;
    public bool IsNotConfigured => Code == NotConfigured;

    public ApiException(string message, int code = 0) : base(message) => Code = code;
}

/// <summary>Login decisions copied from the Android client so the messages and the session rules match.</summary>
public static class LoginLogic
{
    public const string MsgWrong = "نام کاربری یا رمز عبور اشتباه است.";
    public const string MsgUnreachable = "سرور مدیریت viranet پاسخ نداد، پس رمز عبور بررسی نشد و ورود انجام نشد. اینترنت را بررسی کنید و چند دقیقهٔ دیگر دوباره تلاش کنید.";
    public const string MsgNoBackend = "ورود در این نسخه فعال نیست، چون نشانی سرور مدیریت تنظیم نشده است. نسخهٔ درست را از پشتیبانی viranet بگیرید.";
    public const string MsgChecking = "در حال بررسی رمز با سرور…";
    public const string MsgCheckingHint = "بررسی حساب معمولاً چند ثانیه طول می‌کشد.";
    public const string MsgStoreBroken = "اطلاعات ورود ذخیره‌شده روی این رایانه دیگر باز نمی‌شود. لطفاً یک بار دیگر وارد شوید.";
    public const string MsgRejectedTitle = "حساب شما دیگر تأیید نمی‌شود";
    public const string Relogin = "ورود دوباره";
    public const string Logout = "خروج";
    public const string MsgUnknownGroup = "رمز شما درست است، ولی نوع سرویس این حساب (سرورهای mr یا s1 تا s7) از سرور مدیریت مشخص نشد، پس سروری نشان داده نمی‌شود. لطفاً با پشتیبانی viranet تماس بگیرید.";
    public const string MsgWireGuard = "این حساب سرویس WireGuard است، نه OpenVPN. برنامهٔ viranet فقط سرویس‌های OpenVPN را وصل می‌کند؛ برای WireGuard از برنامهٔ WireGuard استفاده کنید یا با پشتیبانی تماس بگیرید.";
    public const string LogoutTitle = "خروج از حساب؟";
    public const string LogoutBody = "اگر وصل باشید اتصال قطع می‌شود و نام کاربری و رمز ذخیره‌شده از این رایانه پاک می‌شود. برای استفادهٔ دوباره باید دوباره وارد شوید.";

    const string FaDigits = "۰۱۲۳۴۵۶۷۸۹";
    const string ArDigits = "٠١٢٣٤٥٦٧٨٩";

    public abstract record Outcome
    {
        public sealed record Ok(string AccountJson) : Outcome;
        public sealed record Rejected(string Message) : Outcome;
    }

    public readonly record struct Hints(bool Expired, bool Inactive);

    public static string AsciiDigits(string t)
    {
        var b = new StringBuilder(t.Length);
        foreach (var ch in t)
        {
            var i = FaDigits.IndexOf(ch);
            if (i < 0) i = ArDigits.IndexOf(ch);
            b.Append(i >= 0 ? (char)('0' + i) : ch);
        }
        return b.ToString();
    }

    public static string NormalizeUser(string u) =>
        System.Text.RegularExpressions.Regex.Replace(AsciiDigits(u), @"[\s\u200c\u200f\u200e\u00a0]+", "").ToLowerInvariant();

    public static string NormalizePass(string p) => AsciiDigits(p).TrimEnd('\n', '\r');

    public static string? InputProblem(string user, string pass) => (user, pass) switch
    {
        ("", _) when string.IsNullOrWhiteSpace(user) && pass.Length == 0 => "نام کاربری و رمز عبور را وارد کنید.",
        _ when string.IsNullOrWhiteSpace(user) && pass.Length == 0 => "نام کاربری و رمز عبور را وارد کنید.",
        _ when string.IsNullOrWhiteSpace(user) => "نام کاربری را وارد کنید.",
        _ when pass.Length == 0 => "رمز عبور را وارد کنید.",
        _ => null
    };

    public static bool IsConfirmedSession(string? accountJson)
    {
        if (string.IsNullOrWhiteSpace(accountJson)) return false;
        try
        {
            using var doc = JsonDocument.Parse(accountJson);
            if (doc.RootElement.ValueKind != JsonValueKind.Object) return false;
            if (!doc.RootElement.EnumerateObject().Any()) return false;
            return !(doc.RootElement.TryGetProperty("offline", out var off) && off.ValueKind == JsonValueKind.True);
        }
        catch (JsonException)
        {
            return false;
        }
    }

    public static bool DefiniteReject(ApiException e) => e.Code is 401 or 403;

    public static string Rejection(ApiException e) => e switch
    {
        { IsNotConfigured: true } => MsgNoBackend,
        { Code: 401 } => MsgWrong,
        { Offline: true } => MsgUnreachable,
        _ => string.IsNullOrWhiteSpace(e.Message) ? "ورود ناموفق بود." : e.Message
    };

    public static Outcome Attempt(string user, string pass, bool hasBackend, Func<string, string, string> call)
    {
        var problem = InputProblem(user, pass);
        if (problem != null) return new Outcome.Rejected(problem);
        if (!hasBackend) return new Outcome.Rejected(MsgNoBackend);
        try
        {
            var raw = call(NormalizeUser(user), NormalizePass(pass));
            return new Outcome.Ok(StripOffline(raw));
        }
        catch (ApiException e)
        {
            return new Outcome.Rejected(Rejection(e));
        }
        catch (Exception)
        {
            return new Outcome.Rejected(MsgUnreachable);
        }
    }

    public static string CredKey(string user, string pass)
    {
        var material = "viranet-cred-v1\n" + NormalizeUser(user) + "\n" + NormalizePass(pass);
        return Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(material))).ToLowerInvariant();
    }

    public static string? QuickAccount(string? storedKey, string? storedAccount, string user, string pass)
    {
        if (string.IsNullOrWhiteSpace(storedKey) || string.IsNullOrWhiteSpace(storedAccount)) return null;
        if (InputProblem(user, pass) != null) return null;
        if (!string.Equals(storedKey, CredKey(user, pass), StringComparison.Ordinal)) return null;
        return IsConfirmedSession(storedAccount) ? storedAccount : null;
    }

    public static string Redact(string text, string pass) =>
        pass.Length < 3 ? text : text.Replace(pass, "***", StringComparison.Ordinal);

    public static Hints ReadHints(string? accountJson)
    {
        if (string.IsNullOrWhiteSpace(accountJson)) return new Hints(false, false);
        try
        {
            using var doc = JsonDocument.Parse(accountJson);
            return ReadHints(doc.RootElement);
        }
        catch (JsonException)
        {
            return new Hints(false, false);
        }
    }

    public static Hints ReadHints(JsonElement account)
    {
        if (account.ValueKind != JsonValueKind.Object) return new Hints(false, false);
        var parts = new List<string> { JsonOpt.Str(account, "status") };
        if (account.TryGetProperty("status_badges", out var badges) && badges.ValueKind == JsonValueKind.Array)
        {
            foreach (var item in badges.EnumerateArray())
                if (item.ValueKind == JsonValueKind.String) parts.Add(item.GetString() ?? "");
        }
        var st = string.Join(" ", parts).Trim().ToLowerInvariant();
        var inactive = new[] { "غیرفعال", "غیر فعال", "مسدود", "disable", "inactive", "suspend", "block" }.Any(w => st.Contains(w, StringComparison.Ordinal));
        double? days = null;
        if (account.TryGetProperty("remaining_days", out var rd))
        {
            var text = rd.ValueKind == JsonValueKind.String ? rd.GetString() : rd.GetRawText();
            if (double.TryParse(text, System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out var n))
                days = n;
        }
        var flag = account.TryGetProperty("expired", out _)
            ? JsonOpt.Bool(account, "expired")
            : days != null && days < 0;
        var expired = flag || new[] { "منقضی", "expire", "پایان" }.Any(w => st.Contains(w, StringComparison.Ordinal));
        return new Hints(expired, inactive);
    }

    static string StripOffline(string json)
    {
        using var doc = JsonDocument.Parse(json);
        if (doc.RootElement.ValueKind != JsonValueKind.Object) return json;
        using var stream = new MemoryStream();
        using (var w = new Utf8JsonWriter(stream))
        {
            w.WriteStartObject();
            foreach (var p in doc.RootElement.EnumerateObject())
            {
                if (p.NameEquals("offline")) continue;
                p.WriteTo(w);
            }
            w.WriteEndObject();
        }
        return Encoding.UTF8.GetString(stream.ToArray());
    }
}
