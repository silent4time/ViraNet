package ir.viranet

import org.json.JSONObject

/** Login decision, kept out of the activity so it is unit tested. */
object Login {
    sealed class Outcome {
        /** [account] is the backend reply, or a local offline account that lists the pinned baked servers. */
        data class Ok(val account: JSONObject, val offline: Boolean) : Outcome()
        data class Rejected(val message: String) : Outcome()
    }

    fun inputProblem(user: String, pass: String): String? = when {
        user.isBlank() && pass.isEmpty() -> "نام کاربری و رمز عبور را وارد کنید."
        user.isBlank() -> "نام کاربری را وارد کنید."
        pass.isEmpty() -> "رمز عبور را وارد کنید."
        else -> null
    }

    fun offlineAccount(): JSONObject = JSONObject().put("offline", true).put("group", Config.serverGroup)

    /**
     * Backend missing (placeholder URL), unreachable or failing: continue offline with the baked servers, OpenVPN
     * checks the password itself. Only a definite backend answer (wrong password, expired, ...) blocks login.
     */
    fun attempt(user: String, pass: String, call: (String, String) -> JSONObject = Api::login): Outcome {
        inputProblem(user, pass)?.let { return Outcome.Rejected(it) }
        if (!Config.hasBackend) return Outcome.Ok(offlineAccount(), true)
        return try {
            Outcome.Ok(call(user.trim(), pass), false)
        } catch (e: ApiError) {
            if (e.offline) Outcome.Ok(offlineAccount(), true) else Outcome.Rejected(e.message ?: "ورود ناموفق بود.")
        } catch (e: Exception) {
            Outcome.Ok(offlineAccount(), true)
        }
    }
}
