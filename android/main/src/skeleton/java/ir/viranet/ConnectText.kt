package ir.viranet

/**
 * Persian status and failure text for the connection screen. Pure Kotlin (no Android types) so every message is
 * unit tested on the JVM. OpenVPN log lines are only matched against known patterns; nothing secret is kept.
 */
object ConnectText {
    enum class Fail {
        PERMISSION, AUTH, KEY, NO_NETWORK, TIMEOUT, HANDSHAKE, CIPHER, PARSE, NO_CREDENTIALS, NO_PROFILE, SERVICE, EXITED,
        /** Server rejected the login although the backend confirmed the password: concurrent session or inactive account. */
        REJECTED,
        /** MikroTik "AUTH_FAILED, user X is already active": the PPP secret is in use (only-one / session limit). */
        CONCURRENT,
        /** Account expired (server reason text, or the backend login said expired / no days left). */
        EXPIRED,
        /** Account disabled (server reason text, or backend status). */
        INACTIVE,
        /** No answer before TLS on every transport: TCP connect timed out/refused, UDP server poll timeout. */
        UNREACHABLE,
        /** The account belongs to the other server group (mr vs s1–s7) than this installed version. */
        WRONG_VERSION
    }

    private fun groupLabel(g: String?): String = when (g?.trim()?.lowercase()) {
        "mr", "new", "19" -> "mr (محصول ۱۹)"
        "s1s7", "old" -> "s1 تا s7"
        else -> "دیگری"
    }

    /** Which version to install when the login reply's group differs from this APK's pinned group. */
    fun wrongVersion(accountGroup: String?, appGroup: String): String =
        "این اکانت برای نسخهٔ سرورهای " + groupLabel(accountGroup) + " است، ولی این برنامه نسخهٔ سرورهای " +
            groupLabel(appGroup) + " است و با آن وصل نمی‌شود. لطفاً نسخهٔ viranet مخصوص " + groupLabel(accountGroup) +
            " را از پشتیبانی بگیرید و نصب کنید (قبل از نصب، این نسخه را حذف کنید)."

    /** Failures where picking another server is the useful next step; the card offers the server list. */
    fun suggestsOtherServer(f: Fail): Boolean = f == Fail.UNREACHABLE || f == Fail.TIMEOUT || f == Fail.HANDSHAKE || f == Fail.EXITED

    fun failure(f: Fail): String = when (f) {
        Fail.PERMISSION -> "اجازهٔ VPN داده نشد. دوباره «اتصال» را بزنید و در پنجرهٔ اندروید «تأیید» را انتخاب کنید. اگر برنامهٔ VPN دیگری «همیشه روشن» است، اول آن را خاموش کنید."
        Fail.AUTH -> "نام کاربری یا رمز عبور برای این سرور پذیرفته نشد. اگر رمز را تازه عوض کرده‌اید، از حساب خارج شوید و دوباره وارد شوید."
        Fail.REJECTED -> "اتصال توسط سرور رد شد. رمز شما هنگام ورود تأیید شده بود، پس احتمالاً این اکانت هم‌اکنون روی دستگاه دیگری متصل است (محدودیت کاربر همزمان) یا سرویس غیرفعال یا منقضی شده است. اتصال دستگاه دیگر را قطع کنید و چند دقیقهٔ دیگر دوباره تلاش کنید؛ اگر باز هم رد شد، با پشتیبانی تماس بگیرید."
        Fail.CONCURRENT -> "این اکانت هم‌اکنون روی دستگاه دیگری وصل است (محدودیت کاربر همزمان). ابتدا آن اتصال را قطع کنید و بعد دوباره تلاش کنید. اگر اتصال قبلی تازه قطع شده، سرور ممکن است چند دقیقه طول بکشد تا آن را آزاد کند."
        Fail.EXPIRED -> "اشتراک این اکانت منقضی شده یا زمان/حجم آن تمام شده است و سرور اتصال را نپذیرفت. برای ادامه، اشتراک را تمدید کنید."
        Fail.INACTIVE -> "این اکانت غیرفعال است و سرور اتصال را نپذیرفت. برای فعال‌سازی با پشتیبانی viranet تماس بگیرید."
        Fail.UNREACHABLE -> "ارتباط با این سرور برقرار نشد؛ سرور پاسخ نمی‌دهد یا در دسترس نیست. لطفاً سرور دیگری را انتخاب کنید."
        Fail.WRONG_VERSION -> "این اکانت برای نسخهٔ دیگری از viranet (گروه سرور دیگر) است و با این نسخه وصل نمی‌شود. نسخهٔ مناسب را از پشتیبانی بگیرید."
        Fail.KEY -> "کلید امنیتی این سرور باز نشد. این ربطی به رمز حساب شما ندارد؛ لطفاً این پیام را برای پشتیبانی بفرستید."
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
        Fail.REJECTED -> "اتصال توسط سرور رد شد"
        Fail.CONCURRENT -> "محدودیت کاربر همزمان"
        Fail.EXPIRED -> "اشتراک منقضی شده است"
        Fail.INACTIVE -> "اکانت غیرفعال است"
        Fail.UNREACHABLE -> "سرور در دسترس نیست"
        Fail.WRONG_VERSION -> "نسخهٔ برنامه با اکانت جور نیست"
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

    /**
     * Classifies one OpenVPN log line; null when the line says nothing useful about a failure. Lines are the real
     * OpenVPN 2.6/2.7 texts (socket.c, forward.c, push.c, ssl.c) and the MikroTik AUTH_FAILED reasons.
     */
    fun classify(line: String?): Fail? {
        val l = line?.lowercase() ?: return null
        return when {
            "private key" in l || "bad decrypt" in l || "cannot load private key" in l -> Fail.KEY
            "auth_failed" in l || "auth-failure" in l || "auth failed" in l || "verification failed" in l -> authReason(line)
            "failed to negotiate cipher" in l || "data-ciphers" in l && "error" in l -> Fail.CIPHER
            "options error" in l || "option error" in l || "error parsing" in l -> Fail.PARSE
            "network is unreachable" in l || "cannot resolve host" in l ||
                "resolve: cannot" in l || "temporary failure in name resolution" in l -> Fail.NO_NETWORK
            "server poll timeout" in l || "server_poll" in l || "connection-failed" in l ||
                "connection refused" in l || "connection timed out" in l || "no route to host" in l ||
                "host is unreachable" in l -> Fail.UNREACHABLE
            "tls key negotiation failed" in l || "tls error" in l || "tls handshake failed" in l ||
                "certificate verify failed" in l || "verify error" in l || "connection reset" in l -> Fail.HANDSHAKE
            else -> null
        }
    }

    /**
     * The reason text of an AUTH_FAILED. OpenVPN passes "AUTH_FAILED,<reason>" from the server through the
     * management interface as ">PASSWORD:Verification Failed: 'Auth' ['<reason>']" (manage.c), which ics-openvpn
     * reports as the AUTH_FAILED state message "Auth ['<reason>']". MikroTik RouterOS (7.4+ sends AUTH_FAILED)
     * uses "user X is already active" for a PPP secret already in use and "user X authentication failed" for a
     * wrong password or unknown user (measured against our servers).
     */
    fun authReason(text: String?): Fail {
        val l = text?.lowercase().orEmpty()
        return when {
            "already active" in l || "already connected" in l || "already logged" in l || "simultaneous" in l ||
                "too many" in l || "shared-users" in l || "concurrent" in l ||
                "limit" in l && ("session" in l || "login" in l) -> Fail.CONCURRENT
            "expire" in l || "limit reached" in l || "quota" in l -> Fail.EXPIRED
            "disabled" in l || "inactive" in l || "suspend" in l || "blocked" in l -> Fail.INACTIVE
            else -> Fail.AUTH
        }
    }

    /**
     * A plain AUTH_FAILED (MikroTik: "authentication failed") right after the backend confirmed the password is not
     * a wrong password: refine it with what the login reply said about the account.
     */
    fun refineAuth(kind: Fail, confirmedLogin: Boolean, expired: Boolean, inactive: Boolean): Fail {
        if (kind != Fail.AUTH) return kind
        return when {
            expired -> Fail.EXPIRED
            inactive -> Fail.INACTIVE
            confirmedLogin -> Fail.REJECTED
            else -> Fail.AUTH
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
