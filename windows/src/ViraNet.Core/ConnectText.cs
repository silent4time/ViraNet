namespace ViraNet;

public enum FailKind
{
    Permission, Auth, Key, NoNetwork, Timeout, Handshake, Cipher, Parse, NoCredentials, NoProfile, Service, Exited,
    Rejected, Concurrent, Expired, Inactive, Unreachable, WrongVersion
}

/// <summary>Persian status and failure text. Patterns match OpenVPN 2.6 log lines and the Android client.</summary>
public static class ConnectText
{
    public static string GroupLabel(string? g) => (g ?? "").Trim().ToLowerInvariant() switch
    {
        "mr" or "new" or "19" => "mr (محصول ۱۹)",
        "s1s7" or "old" => "s1 تا s7",
        _ => "دیگری"
    };

    public static string WrongVersion(string? accountGroup, string appGroup) =>
        "این اکانت برای نسخهٔ سرورهای " + GroupLabel(accountGroup) + " است، ولی این برنامه نسخهٔ سرورهای " +
        GroupLabel(appGroup) + " است و با آن وصل نمی‌شود. لطفاً نسخهٔ viranet مخصوص " + GroupLabel(accountGroup) +
        " را از پشتیبانی بگیرید و نصب کنید (قبل از نصب، این نسخه را حذف کنید).";

    public static bool SuggestsOtherServer(FailKind f) =>
        f is FailKind.Unreachable or FailKind.Timeout or FailKind.Handshake or FailKind.Exited;

    public static string Failure(FailKind f) => f switch
    {
        FailKind.Permission => "اجازهٔ مدیر داده نشد. برای ساخت تونل، پنجرهٔ ویندوز را تأیید کنید. اگر برنامهٔ VPN دیگری روشن است، اول آن را خاموش کنید.",
        FailKind.Auth => "نام کاربری یا رمز عبور برای این سرور پذیرفته نشد. اگر رمز را تازه عوض کرده‌اید، از حساب خارج شوید و دوباره وارد شوید.",
        FailKind.Rejected => "اتصال توسط سرور رد شد. رمز شما هنگام ورود تأیید شده بود، پس احتمالاً این اکانت هم‌اکنون روی دستگاه دیگری متصل است (محدودیت کاربر همزمان) یا سرویس غیرفعال یا منقضی شده است. اتصال دستگاه دیگر را قطع کنید و چند دقیقهٔ دیگر دوباره تلاش کنید؛ اگر باز هم رد شد، با پشتیبانی تماس بگیرید.",
        FailKind.Concurrent => "این اکانت هم‌اکنون روی دستگاه دیگری وصل است (محدودیت کاربر همزمان). ابتدا آن اتصال را قطع کنید و بعد دوباره تلاش کنید. اگر اتصال قبلی تازه قطع شده، سرور ممکن است چند دقیقه طول بکشد تا آن را آزاد کند.",
        FailKind.Expired => "اشتراک این اکانت منقضی شده یا زمان/حجم آن تمام شده است و سرور اتصال را نپذیرفت. برای ادامه، اشتراک را تمدید کنید.",
        FailKind.Inactive => "این اکانت غیرفعال است و سرور اتصال را نپذیرفت. برای فعال‌سازی با پشتیبانی viranet تماس بگیرید.",
        FailKind.Unreachable => "ارتباط با این سرور برقرار نشد؛ سرور پاسخ نمی‌دهد یا در دسترس نیست. لطفاً سرور دیگری را انتخاب کنید.",
        FailKind.WrongVersion => "این اکانت برای نسخهٔ دیگری از viranet (گروه سرور دیگر) است و با این نسخه وصل نمی‌شود. نسخهٔ مناسب را از پشتیبانی بگیرید.",
        FailKind.Key => "کلید امنیتی این سرور باز نشد. این ربطی به رمز حساب شما ندارد؛ لطفاً این پیام را برای پشتیبانی بفرستید.",
        FailKind.NoNetwork => "اینترنت در دسترس نیست. اتصال شبکه را بررسی کنید.",
        FailKind.Timeout => "سرور در زمان مقرر پاسخ نداد. اینترنت را بررسی کنید یا سرور دیگری را امتحان کنید.",
        FailKind.Handshake => "ارتباط امن با سرور کامل نشد. ممکن است این مسیر در شبکهٔ شما محدود باشد؛ سرور دیگری را امتحان کنید.",
        FailKind.Cipher => "رمزنگاری سرور با این نسخه هماهنگ نشد. لطفاً این پیام را برای پشتیبانی بفرستید.",
        FailKind.Parse => "پیکربندی این سرور خوانده نشد. لطفاً این پیام را برای پشتیبانی بفرستید.",
        FailKind.NoCredentials => "نام کاربری یا رمز عبور ذخیره نشده است. از حساب خارج شوید و دوباره وارد شوید.",
        FailKind.NoProfile => "برای این سرور پیکربندی اتصال وجود ندارد. سرور دیگری را انتخاب کنید.",
        FailKind.Service => "سرویس OpenVPN شروع نشد. فایل‌های موتور را بررسی کنید، برنامه را ببندید و دوباره تلاش کنید.",
        FailKind.Exited => "اتصال برقرار نشد و موتور VPN متوقف شد. دوباره تلاش کنید یا سرور دیگری را امتحان کنید.",
        _ => "اتصال برقرار نشد."
    };

    public static string Headline(FailKind f) => f switch
    {
        FailKind.Permission => "اجازهٔ مدیر لازم است",
        FailKind.Auth => "ورود به سرور پذیرفته نشد",
        FailKind.Rejected => "اتصال توسط سرور رد شد",
        FailKind.Concurrent => "محدودیت کاربر همزمان",
        FailKind.Expired => "اشتراک منقضی شده است",
        FailKind.Inactive => "اکانت غیرفعال است",
        FailKind.Unreachable => "سرور در دسترس نیست",
        FailKind.WrongVersion => "نسخهٔ برنامه با اکانت جور نیست",
        FailKind.Key => "کلید امنیتی سرور باز نشد",
        FailKind.NoNetwork => "اینترنت در دسترس نیست",
        FailKind.Timeout => "سرور پاسخ نداد",
        FailKind.Handshake => "ارتباط امن برقرار نشد",
        FailKind.Cipher or FailKind.Parse or FailKind.NoProfile => "پیکربندی سرور مشکل دارد",
        FailKind.NoCredentials => "حساب ناقص است",
        FailKind.Service => "سرویس VPN شروع نشد",
        FailKind.Exited => "اتصال برقرار نشد",
        _ => "اتصال ناموفق"
    };

    public static string Progress(string? state) => (state ?? "").ToUpperInvariant() switch
    {
        "RESOLVE" => "در حال یافتن نشانی سرور…",
        "TCP_CONNECT" or "CONNECTING" or "WAIT" => "در حال تماس با سرور…",
        "AUTH" => "در حال بررسی نام کاربری و رمز…",
        "AUTH_PENDING" => "در انتظار تأیید سرور…",
        "GET_CONFIG" or "ASSIGN_IP" or "ADD_ROUTES" => "در حال آماده‌سازی تونل…",
        "RECONNECTING" => "در حال تلاش دوباره…",
        "NONETWORK" => "در انتظار اینترنت…",
        "CONNECTED" => "متصل",
        _ => "در حال اتصال…"
    };

    public static string PhaseTitle(string phase) => phase switch
    {
        "connected" => "متصل",
        "connecting" => "در حال اتصال",
        "stopping" => "در حال قطع",
        "failed" => "اتصال ناموفق",
        _ => "قطع"
    };

    public static FailKind? Classify(string? line)
    {
        var l = line?.ToLowerInvariant();
        if (l == null) return null;
        if (l.Contains("private key", StringComparison.Ordinal) || l.Contains("bad decrypt", StringComparison.Ordinal) ||
            l.Contains("cannot load private key", StringComparison.Ordinal)) return FailKind.Key;
        if (l.Contains("auth_failed", StringComparison.Ordinal) || l.Contains("auth-failure", StringComparison.Ordinal) ||
            l.Contains("auth failed", StringComparison.Ordinal) || l.Contains("verification failed", StringComparison.Ordinal))
            return AuthReason(line);
        if (l.Contains("failed to negotiate cipher", StringComparison.Ordinal) ||
            (l.Contains("data-ciphers", StringComparison.Ordinal) && l.Contains("error", StringComparison.Ordinal)))
            return FailKind.Cipher;
        if (l.Contains("options error", StringComparison.Ordinal) || l.Contains("option error", StringComparison.Ordinal) ||
            l.Contains("error parsing", StringComparison.Ordinal)) return FailKind.Parse;
        if (l.Contains("network is unreachable", StringComparison.Ordinal) || l.Contains("cannot resolve host", StringComparison.Ordinal) ||
            l.Contains("resolve: cannot", StringComparison.Ordinal) || l.Contains("temporary failure in name resolution", StringComparison.Ordinal))
            return FailKind.NoNetwork;
        if (l.Contains("server poll timeout", StringComparison.Ordinal) || l.Contains("server_poll", StringComparison.Ordinal) ||
            l.Contains("connection-failed", StringComparison.Ordinal) || l.Contains("connection refused", StringComparison.Ordinal) ||
            l.Contains("connection timed out", StringComparison.Ordinal) || l.Contains("no route to host", StringComparison.Ordinal) ||
            l.Contains("host is unreachable", StringComparison.Ordinal))
            return FailKind.Unreachable;
        if (l.Contains("tls key negotiation failed", StringComparison.Ordinal) || l.Contains("tls error", StringComparison.Ordinal) ||
            l.Contains("tls handshake failed", StringComparison.Ordinal) || l.Contains("certificate verify failed", StringComparison.Ordinal) ||
            l.Contains("verify error", StringComparison.Ordinal) || l.Contains("connection reset", StringComparison.Ordinal))
            return FailKind.Handshake;
        return null;
    }

    public static FailKind AuthReason(string? text)
    {
        var l = (text ?? "").ToLowerInvariant();
        if (l.Contains("already active", StringComparison.Ordinal) || l.Contains("already connected", StringComparison.Ordinal) ||
            l.Contains("already logged", StringComparison.Ordinal) || l.Contains("simultaneous", StringComparison.Ordinal) ||
            l.Contains("too many", StringComparison.Ordinal) || l.Contains("shared-users", StringComparison.Ordinal) ||
            l.Contains("concurrent", StringComparison.Ordinal) ||
            (l.Contains("limit", StringComparison.Ordinal) && (l.Contains("session", StringComparison.Ordinal) || l.Contains("login", StringComparison.Ordinal))))
            return FailKind.Concurrent;
        if (l.Contains("expire", StringComparison.Ordinal) || l.Contains("limit reached", StringComparison.Ordinal) ||
            l.Contains("quota", StringComparison.Ordinal))
            return FailKind.Expired;
        if (l.Contains("disabled", StringComparison.Ordinal) || l.Contains("inactive", StringComparison.Ordinal) ||
            l.Contains("suspend", StringComparison.Ordinal) || l.Contains("blocked", StringComparison.Ordinal))
            return FailKind.Inactive;
        return FailKind.Auth;
    }

    public static FailKind RefineAuth(FailKind kind, bool confirmedLogin, bool expired, bool inactive)
    {
        if (kind != FailKind.Auth) return kind;
        if (expired) return FailKind.Expired;
        if (inactive) return FailKind.Inactive;
        return confirmedLogin ? FailKind.Rejected : FailKind.Auth;
    }

    public static bool WorthShowing(string? line) => !string.IsNullOrWhiteSpace(line) && Classify(line) != null;

    public static string Clip(string line, int max = 160)
    {
        var one = System.Text.RegularExpressions.Regex.Replace(line, @"\s+", " ").Trim();
        return one.Length <= max ? one : one[..(max - 1)] + "…";
    }
}
