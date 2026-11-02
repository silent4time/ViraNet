package ir.viravpn

import android.content.Context
import de.blinkt.openvpn.BuildConfig
import org.json.JSONObject

/** Runtime config read from assets/config.json (patched by the offline APK builder). */
object Config {
    @Volatile private var j: JSONObject = JSONObject()
    fun load(ctx: Context) {
        j = try { JSONObject(ctx.assets.open("config.json").bufferedReader().readText()) } catch (e: Exception) { JSONObject() }
    }
    val backendUrl: String get() = j.optString("backend_url").ifBlank { BuildConfig.VIRA_BACKEND }.trimEnd('/')
    val appName: String get() = j.optString("app_name")
}
