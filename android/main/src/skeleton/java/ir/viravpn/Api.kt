package ir.viravpn

import de.blinkt.openvpn.BuildConfig
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

class ApiError(msg: String) : Exception(msg)

/** Talks only to the ViraVPN backend (URL baked in at build time). No gateway token in the app. */
object Api {
    private val base get() = BuildConfig.VIRA_BACKEND.trimEnd('/')

    private fun req(method: String, path: String, body: JSONObject? = null): JSONObject {
        val c = URL(base + path).openConnection() as HttpURLConnection
        c.requestMethod = method; c.connectTimeout = 15000; c.readTimeout = 150000
        c.setRequestProperty("Accept", "application/json")
        if (body != null) {
            c.doOutput = true; c.setRequestProperty("Content-Type", "application/json; charset=utf-8")
            c.outputStream.use { it.write(body.toString().toByteArray()) }
        }
        val code = try { c.responseCode } catch (e: Exception) { throw ApiError("اتصال به سرور برقرار نشد") }
        val txt = (if (code < 400) c.inputStream else c.errorStream)?.bufferedReader()?.readText() ?: "{}"
        val j = try { JSONObject(txt) } catch (e: Exception) { JSONObject() }
        if (code >= 400) throw ApiError(j.optString("detail", "خطای سرور ($code)"))
        return j
    }

    fun config() = req("GET", "/api/config")
    fun login(u: String, p: String) = req("POST", "/api/login", JSONObject().put("username", u).put("password", p))
    fun order(kind: String, planId: Int, tracking: String, last4: String, u: String, p: String) =
        req("POST", "/api/orders", JSONObject().put("kind", kind).put("plan_id", planId).put("tracking", tracking)
            .put("card_last4", last4).put("username", u).put("password", p))
    fun orderStatus(id: Int, token: String) = req("GET", "/api/orders/$id?token=" + java.net.URLEncoder.encode(token, "UTF-8"))
}
