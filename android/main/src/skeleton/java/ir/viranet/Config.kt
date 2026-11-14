package ir.viranet

import android.content.Context
import de.blinkt.openvpn.BuildConfig
import org.json.JSONObject

/** Runtime config read from assets/config.json (patched by the offline APK builder). */
object Config {
    @Volatile private var j: JSONObject = JSONObject()
    /** Tests only: when true, [load] keeps the JSON given to [loadJson] instead of reading the APK asset. */
    @Volatile internal var frozen = false
    fun load(ctx: Context) {
        if (frozen) return
        j = try { JSONObject(ctx.assets.open("config.json").bufferedReader().readText()) } catch (e: Exception) { JSONObject() }
    }
    /** Same as [load] from a JSON text (tests and the offline builder use the identical format). */
    fun loadJson(text: String) {
        j = try { JSONObject(text) } catch (e: Exception) { JSONObject() }
    }
    val backendUrl: String get() = j.optString("backend_url").ifBlank { BuildConfig.VIRA_BACKEND }.trimEnd('/')
    val appName: String get() = j.optString("app_name")

    /**
     * Passphrase of the encrypted PKCS#8 client keys inside the .ovpn profiles (one value for all servers). Set at
     * build time (-PviranetKeyPassphrase or env VIRANET_OVPN_KEY_PASSPHRASE) or by the offline builder; never in git.
     * Unrelated to the service account password. Empty when not configured.
     */
    val keyPassphrase: String get() = j.optString("key_passphrase")

    /** Pinned server pack of a single-group build: "mr" (product 19, two connections) or "s1s7" (all other products). */
    val serverGroup: String get() = Servers.normalizeGroup(j.optString("server_group"))

    /**
     * 0.5.0 unified build (server_group "auto"): every server pack is baked and the account's group from the
     * backend login reply decides which servers are shown. Old templates ("", "mr", "s1s7") stay pinned.
     */
    val unified: Boolean get() = j.optString("server_group").trim().lowercase() == Servers.AUTO

    /** False while the backend URL is empty or still the template placeholder; the app then works from baked servers. */
    val hasBackend: Boolean get() {
        val u = backendUrl
        if (!u.startsWith("https://") && !u.startsWith("http://")) return false
        val host = u.substringAfter("://").substringBefore('/').substringBefore(':').lowercase()
        return host.isNotBlank() && host != "example.com" && !host.endsWith(".example.com")
    }
}
