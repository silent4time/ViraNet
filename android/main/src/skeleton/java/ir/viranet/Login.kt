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
    const val MSG_CHECKING_HINT = "بررسی حساب ممکن است تا یک دقیقه طول بکشد. لطفاً صبر کنید."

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
            val r = call(user.trim(), pass)
            r.remove("offline")
            Outcome.Ok(r, false)
        } catch (e: ApiError) {
            Outcome.Rejected(rejection(e))
        } catch (e: Exception) {
            Outcome.Rejected(MSG_UNREACHABLE)
        }
    }
}
