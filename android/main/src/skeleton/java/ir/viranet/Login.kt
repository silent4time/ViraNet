package ir.viranet

import org.json.JSONObject

/** Login decision, kept out of the activity so it is unit tested. */
object Login {
    sealed class Outcome {
        /** [account] is the backend reply. [offline] is always false: a new session needs backend confirmation. */
        data class Ok(val account: JSONObject, val offline: Boolean = false) : Outcome()
        data class Rejected(val message: String) : Outcome()
    }

    const val MSG_WRONG = "نام کاربری یا رمز عبور اشتباه است."
    const val MSG_UNREACHABLE = "سرور مدیریت viranet پاسخ نداد، پس رمز عبور بررسی نشد و ورود انجام نشد. اینترنت را بررسی کنید و چند دقیقهٔ دیگر دوباره تلاش کنید."
    const val MSG_NO_BACKEND = "ورود در این نسخه فعال نیست، چون نشانی سرور مدیریت تنظیم نشده است. نسخهٔ درست را از پشتیبانی viranet بگیرید."
    /** Shown on the button while the backend checks the password with the panel (can take up to about a minute). */
    const val MSG_CHECKING = "در حال بررسی رمز با سرور…"
    const val MSG_CHECKING_HINT = "بررسی حساب معمولاً چند ثانیه طول می‌کشد."
    const val MSG_STORE_BROKEN = "اطلاعات ورود ذخیره‌شده روی این گوشی دیگر باز نمی‌شود (مثلاً بعد از انتقال به گوشی دیگر یا بازنشانی امنیتی گوشی). لطفاً یک بار دیگر وارد شوید."
    const val MSG_NOT_SAVED = "ورود انجام شد، ولی ذخیرهٔ امن رمز روی این گوشی ممکن نشد؛ دفعهٔ بعد که برنامه را باز کنید باید دوباره وارد شوید."
    const val MSG_REJECTED_TITLE = "حساب شما دیگر تأیید نمی‌شود"
    const val RELOGIN = "ورود دوباره"
    const val LOGOUT = "خروج"
    /** Unified build: the backend confirmed the password but did not say which servers belong to the account. */
    const val MSG_UNKNOWN_GROUP = "رمز شما درست است، ولی نوع سرویس این حساب (سرورهای mr یا s1 تا s7) از سرور مدیریت مشخص نشد، پس سروری نشان داده نمی‌شود. لطفاً با پشتیبانی viranet تماس بگیرید."
    const val MSG_UNKNOWN_GROUP_TITLE = "سرورهای این حساب مشخص نیست"
    const val MSG_WIREGUARD = "این حساب سرویس WireGuard است، نه OpenVPN. برنامهٔ viranet فقط سرویس‌های OpenVPN را وصل می‌کند؛ برای WireGuard از برنامهٔ WireGuard استفاده کنید یا با پشتیبانی تماس بگیرید."
    const val MSG_WIREGUARD_TITLE = "سرویس WireGuard با viranet کار نمی‌کند"
    const val LOGOUT_TITLE = "خروج از حساب؟"
    const val LOGOUT_BODY = "اگر وصل باشید اتصال قطع می‌شود و نام کاربری و رمز ذخیره‌شده از این گوشی پاک می‌شود. برای استفادهٔ دوباره باید دوباره وارد شوید."

    private const val FA_DIGITS = "۰۱۲۳۴۵۶۷۸۹"
    private const val AR_DIGITS = "٠١٢٣٤٥٦٧٨٩"
    /** Persian and Arabic-Indic digits to ASCII (the panel stores ASCII digits). */
    fun asciiDigits(t: String): String = buildString(t.length) {
        for (ch in t) {
            val i = FA_DIGITS.indexOf(ch).takeIf { it >= 0 } ?: AR_DIGITS.indexOf(ch)
            append(if (i >= 0) '0' + i else ch)
        }
    }
    /** Username as sent to the backend: trimmed, inner spaces/ZWNJ removed, ASCII digits, lowercase. */
    fun normalizeUser(u: String): String =
        asciiDigits(u).replace(Regex("[\\s\\u200c\\u200f\\u200e\\u00a0]+"), "").lowercase(java.util.Locale.ROOT)
    /** Password as sent: only digits converted (and stray line ends removed); everything else is kept as typed. */
    fun normalizePass(p: String): String = asciiDigits(p).trimEnd('\n', '\r')

    fun inputProblem(user: String, pass: String): String? = when {
        user.isBlank() && pass.isEmpty() -> "نام کاربری و رمز عبور را وارد کنید."
        user.isBlank() -> "نام کاربری را وارد کنید."
        pass.isEmpty() -> "رمز عبور را وارد کنید."
        else -> null
    }

    /** Old 0.4.4 builds created this local account without asking any backend. It is no longer a valid session. */
    fun offlineAccount(): JSONObject = JSONObject().put("offline", true).put("group", Config.serverGroup)

    /** A cached session is kept only when it came from a backend-confirmed login (not an old offline account). */
    fun isConfirmedSession(cache: JSONObject): Boolean = cache.length() > 0 && !cache.optBoolean("offline")

    /**
     * The backend definitely refused the saved pair (wrong password / account not allowed). Anything else —
     * unreachable, timeout, 5xx, 409 ambiguous, 429 rate limit — is no answer about the account.
     */
    fun definiteReject(e: ApiError): Boolean = e.code == 401 || e.code == 403

    /** Message for a backend answer to POST /api/login that is not a success. */
    fun rejection(e: ApiError): String = when {
        e.notConfigured -> MSG_NO_BACKEND
        e.code == 401 -> MSG_WRONG
        e.offline -> MSG_UNREACHABLE
        else -> e.message?.takeIf { it.isNotBlank() } ?: "ورود ناموفق بود."
    }

    /**
     * Login succeeds only when the backend confirms the password against NV Panel. No backend, unreachable,
     * timeout or 5xx: rejected with a clear message; a session is never created locally.
     */
    fun attempt(user: String, pass: String, call: (String, String) -> JSONObject = Api::login): Outcome {
        inputProblem(user, pass)?.let { return Outcome.Rejected(it) }
        if (!Config.hasBackend) return Outcome.Rejected(MSG_NO_BACKEND)
        return try {
            val r = call(normalizeUser(user), normalizePass(pass))
            r.remove("offline")
            Outcome.Ok(r, false)
        } catch (e: ApiError) {
            Outcome.Rejected(rejection(e))
        } catch (e: Exception) {
            Outcome.Rejected(MSG_UNREACHABLE)
        }
    }

    /**
     * Local fingerprint of the last backend-confirmed username/password (SHA-256, never the password itself).
     * Re-entering the same pair opens the dashboard at once; the backend check then runs in the background.
     */
    fun credKey(user: String, pass: String): String {
        val d = java.security.MessageDigest.getInstance("SHA-256")
            .digest(("viranet-cred-v1\n" + normalizeUser(user) + "\n" + normalizePass(pass)).toByteArray(Charsets.UTF_8))
        return d.joinToString("") { "%02x".format(it) }
    }

    /** The account saved with [storedKey] when [user]/[pass] are exactly the last confirmed pair, else null. */
    fun quickAccount(storedKey: String?, storedAccount: String?, user: String, pass: String): JSONObject? {
        if (storedKey.isNullOrBlank() || storedAccount.isNullOrBlank() || inputProblem(user, pass) != null) return null
        if (storedKey != credKey(user, pass)) return null
        val a = try { JSONObject(storedAccount) } catch (_: Exception) { return null }
        return if (isConfirmedSession(a)) a else null
    }

    /** Removes the account password from text that leaves the app (copied log). */
    fun redact(text: String, pass: String): String = if (pass.length < 3) text else text.replace(pass, "***")

    /** What the backend login reply says about the account (fields: expired, remaining_days, status). */
    data class Hints(val expired: Boolean, val inactive: Boolean)

    fun hints(account: JSONObject?): Hints {
        if (account == null) return Hints(false, false)
        val badges = account.optJSONArray("status_badges")
        val st = (listOf(account.optString("status")) + (0 until (badges?.length() ?: 0)).map { badges!!.optString(it) })
            .joinToString(" ").trim().lowercase()
        val inactive = listOf("غیرفعال", "غیر فعال", "مسدود", "disable", "inactive", "suspend", "block").any { it in st }
        val days = account.opt("remaining_days")?.toString()?.trim()?.toDoubleOrNull()
        // "expired" from the backend wins; remaining_days is only used when it is missing (0 may mean "ends today").
        val flag = if (account.has("expired")) account.optBoolean("expired", false) else days != null && days < 0
        val expired = flag ||
            listOf("منقضی", "expire", "پایان").any { it in st }
        return Hints(expired, inactive)
    }
}
