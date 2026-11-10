package ir.viranet

/**
 * Persian status and failure text for the connection screen. Pure Kotlin (no Android types) so every message is
 * unit tested on the JVM. OpenVPN log lines are only matched against known patterns; nothing secret is kept.
 */
object ConnectText {
    enum class Fail { PERMISSION, AUTH, KEY, NO_NETWORK, TIMEOUT, HANDSHAKE, CIPHER, PARSE, NO_CREDENTIALS, NO_PROFILE, SERVICE, EXITED }

    fun failure(f: Fail): String = when (f) {
        Fail.PERMISSION -> "اجازهٔ VPN داده نشد. دوباره «اتصال» را بزنید و در پنجرهٔ اندروید «تأیید» را انتخاب کنید. اگر برنامهٔ VPN دیگری «همیشه روشن» است، اول آن را خاموش کنید."
        Fail.AUTH -> "نام کاربری یا رمز عبور برای این سرور پذیرفته نشد. اگر رمز را تازه عوض کرده‌اید، از حساب خارج شوید و دوباره وارد شوید."
        Fail.KEY -> "کلید امنیتی این سرور با رمز حساب باز نشد. رمز عبور را بررسی کنید؛ اگر درست است، این پیام را برای پشتیبانی بفرستید."
        Fail.NO_NETWORK -> "اینترنت گوشی در دسترس نیست. وای‌فای یا دادهٔ همراه را بررسی کنید."
        Fail.TIMEOUT -> "سرور در زمان مقرر پاسخ نداد. اینترنت را بررسی کنید یا سرور دیگری را امتحان کنید."
        Fail.HANDSHAKE -> "ارتباط امن با سرور کامل نشد. ممکن است این مسیر در شبکهٔ شما محدود باشد؛ سرور دیگری را امتحان کنید."
        Fail.CIPHER -> "رمزنگاری سرور با این نسخه هماهنگ نشد. لطفاً این پیام را برای پشتیبانی بفرستید."
        Fail.PARSE -> "پیکربندی این سرور خوانده نشد. لطفاً این پیام را برای پشتیبانی بفرستید."
        Fail.NO_CREDENTIALS -> "نام کاربری یا رمز عبور ذخیره نشده است. از حساب خارج شوید و دوباره وارد شوید."
        Fail.NO_PROFILE -> "برای این سرور پیکربندی اتصال وجود ندارد. سرور دیگری را انتخاب کنید."
        Fail.SERVICE -> "سرویس VPN اندروید شروع نشد. برنامه را ببندید، دوباره باز کنید و دوباره تلاش کنید."
        Fail.EXITED -> "اتصال برقرار نشد و موتور VPN متوقف شد. دوباره تلاش کنید یا سرور دیگری را امتحان کنید."
    }

    /** Short headline for the failure card. */
    fun headline(f: Fail): String = when (f) {
        Fail.PERMISSION -> "اجازهٔ VPN لازم است"
        Fail.AUTH -> "ورود به سرور پذیرفته نشد"
        Fail.KEY -> "کلید امنیتی سرور باز نشد"
        Fail.NO_NETWORK -> "اینترنت در دسترس نیست"
        Fail.TIMEOUT -> "سرور پاسخ نداد"
        Fail.HANDSHAKE -> "ارتباط امن برقرار نشد"
        Fail.CIPHER, Fail.PARSE, Fail.NO_PROFILE -> "پیکربندی سرور مشکل دارد"
        Fail.NO_CREDENTIALS -> "حساب ناقص است"
        Fail.SERVICE -> "سرویس VPN شروع نشد"
        Fail.EXITED -> "اتصال برقرار نشد"
    }

    /** Progress line for an OpenVPN management state while connecting. */
    fun progress(state: String?): String = when (state?.uppercase()) {
        "RESOLVE" -> "در حال یافتن نشانی سرور…"
        "TCP_CONNECT", "CONNECTING", "WAIT" -> "در حال تماس با سرور…"
        "AUTH" -> "در حال بررسی نام کاربری و رمز…"
        "AUTH_PENDING" -> "در انتظار تأیید سرور…"
        "GET_CONFIG", "ASSIGN_IP", "ADD_ROUTES" -> "در حال آماده‌سازی تونل…"
        "RECONNECTING" -> "در حال تلاش دوباره…"
        "NONETWORK" -> "در انتظار اینترنت…"
        else -> "در حال اتصال…"
    }

    /** Classifies one OpenVPN log line; null when the line says nothing useful about a failure. */
    fun classify(line: String?): Fail? {
        val l = line?.lowercase() ?: return null
        return when {
            "private key" in l || "bad decrypt" in l || "cannot load private key" in l -> Fail.KEY
            "auth_failed" in l || "auth-failure" in l || "auth failed" in l -> Fail.AUTH
            "failed to negotiate cipher" in l || "data-ciphers" in l && "error" in l -> Fail.CIPHER
            "options error" in l || "option error" in l || "error parsing" in l -> Fail.PARSE
            "network is unreachable" in l || "no route to host" in l || "cannot resolve host" in l ||
                "resolve: cannot" in l || "temporary failure in name resolution" in l -> Fail.NO_NETWORK
            "tls key negotiation failed" in l || "tls error" in l || "tls handshake failed" in l ||
                "certificate verify failed" in l || "verify error" in l -> Fail.HANDSHAKE
            "connection refused" in l || "connection timed out" in l || "connection reset" in l -> Fail.TIMEOUT
            else -> null
        }
    }

    /** True when a log line is worth showing as "last error" (errors and connection problems only). */
    fun worthShowing(line: String?, isError: Boolean): Boolean {
        if (line.isNullOrBlank()) return false
        return isError || classify(line) != null
    }

    /** Single-line, length-limited copy of an OpenVPN log line for the screen. */
    fun clip(line: String, max: Int = 160): String {
        val one = line.replace(Regex("\\s+"), " ").trim()
        return if (one.length <= max) one else one.take(max - 1) + "…"
    }
}
