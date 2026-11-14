package ir.viranet

import de.blinkt.openvpn.BuildConfig
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

/** [code] is the HTTP status, or 0 when the backend could not be reached at all. */
class ApiError(msg: String, val code: Int = 0) : Exception(msg) {
    /** Backend missing, unreachable or failing upstream: the pinned baked servers still work offline. */
    val offline: Boolean get() = code == 0 || code >= 500
}

/** Talks only to the viranet backend (URL baked in at build time). No gateway token in the app. */
object Api {
    private val base get() = Config.backendUrl

    private fun req(method: String, path: String, body: JSONObject? = null): JSONObject {
        if (!Config.hasBackend) throw ApiError("اتصال به سرور برقرار نشد")
        val c = try { URL(base + path).openConnection() as HttpURLConnection } catch (e: Exception) { throw ApiError("اتصال به سرور برقرار نشد") }
        c.requestMethod = method; c.connectTimeout = 15000; c.readTimeout = 150000
        c.setRequestProperty("Accept", "application/json")
        val code = try {
            if (body != null) {
                c.doOutput = true; c.setRequestProperty("Content-Type", "application/json; charset=utf-8")
                c.outputStream.use { it.write(body.toString().toByteArray()) }
            }
            c.responseCode
        } catch (e: Exception) { throw ApiError("اتصال به سرور برقرار نشد") }
        val txt = try { (if (code < 400) c.inputStream else c.errorStream)?.bufferedReader()?.readText() } catch (e: Exception) { null } ?: "{}"
        val j = try { JSONObject(txt) } catch (e: Exception) { JSONObject() }
        if (code >= 400) throw ApiError(j.optString("detail", "خطای سرور ($code)"), code)
        return j
    }

    fun config() = req("GET", "/api/config")
    fun login(u: String, p: String) = req("POST", "/api/login", JSONObject().put("username", u).put("password", p))
    fun order(kind: String, planId: Int, tracking: String, last4: String, u: String, p: String) =
        req("POST", "/api/orders", JSONObject().put("kind", kind).put("plan_id", planId).put("tracking", tracking)
            .put("card_last4", last4).put("username", u).put("password", p))
    fun orderStatus(id: Int, token: String) = req("GET", "/api/orders/$id?token=" + java.net.URLEncoder.encode(token, "UTF-8"))
}
