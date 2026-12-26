package ir.viranet

import de.blinkt.openvpn.BuildConfig
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

/** [code] is the HTTP status, or 0 when the backend could not be reached at all. */
class ApiError(msg: String, val code: Int = 0) : Exception(msg) {
    /** Backend missing, unreachable or failing upstream (no definite answer about the account). */
    val offline: Boolean get() = code <= 0 || code >= 500
    /** This build has no real backend address (empty or the example.com placeholder). */
    val notConfigured: Boolean get() = code == NOT_CONFIGURED

    companion object {
        const val NOT_CONFIGURED = -1
        const val MSG_NOT_CONFIGURED = "خرید و تمدید از داخل این نسخهٔ برنامه هنوز فعال نشده است. برای خرید یا تمدید اشتراک با پشتیبانی viranet تماس بگیرید."
        const val MSG_UNREACHABLE = "سرور مدیریت viranet در دسترس نیست. اینترنت را بررسی کنید و کمی بعد دوباره تلاش کنید."
    }
}

/** Talks only to the viranet backend (URL baked in at build time). No gateway token in the app. */
object Api {
    private val base get() = Config.backendUrl

    private fun req(method: String, path: String, body: JSONObject? = null, readMs: Int = 150000): JSONObject {
        if (!Config.hasBackend) throw ApiError(ApiError.MSG_NOT_CONFIGURED, ApiError.NOT_CONFIGURED)
        val c = try { URL(base + path).openConnection() as HttpURLConnection } catch (e: Exception) { throw ApiError(ApiError.MSG_UNREACHABLE) }
        c.requestMethod = method; c.connectTimeout = CONNECT_TIMEOUT_MS; c.readTimeout = readMs
        c.setRequestProperty("Accept", "application/json")
        val code = try {
            if (body != null) {
                c.doOutput = true; c.setRequestProperty("Content-Type", "application/json; charset=utf-8")
                c.outputStream.use { it.write(body.toString().toByteArray()) }
            }
            c.responseCode
        } catch (e: Exception) { throw ApiError(ApiError.MSG_UNREACHABLE) }
        val txt = try { (if (code < 400) c.inputStream else c.errorStream)?.bufferedReader()?.readText() } catch (e: Exception) { null } ?: "{}"
        val j = try { JSONObject(txt) } catch (e: Exception) { JSONObject() }
        if (code >= 400) throw ApiError(j.optString("detail", "خطای سرور ($code)"), code)
        return j
    }

    const val CONNECT_TIMEOUT_MS = 10_000
    fun config() = req("GET", "/api/config")
    /**
     * Opens DNS + TCP + TLS to the backend while the user is still typing, so the login request reuses the
     * kept-alive connection (measured: TLS setup is about 0.4 s on a fast link, much more on mobile networks).
     */
    fun warm() { try { req("GET", "/api/config", null, 5_000) } catch (_: Exception) {} }
    /** The backend answers in a few seconds (cached: well under one); login gives up after 30 s. */
    const val LOGIN_READ_TIMEOUT_MS = 30_000
    fun login(u: String, p: String) = req("POST", "/api/login", JSONObject().put("username", u).put("password", p), LOGIN_READ_TIMEOUT_MS)
    /** Fixed origin. ViraPay confirmations for this build are labeled viranet-android. */
    const val CLIENT = "viranet-android"

    fun previewCoupon(code: String, planId: Int, kind: String, amount: Long = 0) =
        req("POST", "/api/coupon/preview", JSONObject().put("code", code).put("plan_id", planId)
            .put("kind", kind).put("amount", amount))

    fun order(kind: String, planId: Int, tracking: String, last4: String, u: String, p: String,
              method: String = "card", amount: Long = 0, couponCode: String = "") =
        req("POST", "/api/orders", JSONObject().put("kind", kind).put("plan_id", planId).put("tracking", tracking)
            .put("card_last4", last4).put("username", u).put("password", p)
            .put("method", method).put("amount", amount).put("client", CLIENT).apply {
                if (couponCode.isNotBlank()) put("coupon_code", couponCode.trim())
            })
    fun sendReceipt(id: Int, token: String, photo: ByteArray) {
        if (!Config.hasBackend) throw ApiError(ApiError.MSG_NOT_CONFIGURED, ApiError.NOT_CONFIGURED)
        val (code, txt) = try {
            val c = URL(base + "/api/orders/$id/receipt?token=" + java.net.URLEncoder.encode(token, "UTF-8")).openConnection() as HttpURLConnection
            c.requestMethod = "POST"; c.connectTimeout = CONNECT_TIMEOUT_MS; c.readTimeout = 60_000; c.doOutput = true
            c.setRequestProperty("Content-Type", "application/octet-stream")
            c.outputStream.use { it.write(photo) }
            val code = c.responseCode
            code to ((if (code < 400) c.inputStream else c.errorStream)?.bufferedReader()?.readText() ?: "")
        } catch (e: Exception) { throw ApiError(ApiError.MSG_UNREACHABLE) }
        if (code >= 400) throw ApiError(try { JSONObject(txt).optString("detail") } catch (e: Exception) { "" }.ifBlank { "خطای سرور ($code)" }, code)
    }
    fun cancelOrder(id: Int, token: String) = req("POST", "/api/orders/$id/cancel?token=" + java.net.URLEncoder.encode(token, "UTF-8"), JSONObject(), 30_000)
    fun orderStatus(id: Int, token: String) = req("GET", "/api/orders/$id?token=" + java.net.URLEncoder.encode(token, "UTF-8"))
}
