package ir.viranet

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject

/**
 * Server rows for the pinned group. Profiles for each group are baked into assets/servers/<group>.json at build
 * time (from backend/seed). The app lists and connects only the pinned group, even when the backend is down.
 */
object Servers {
    const val MR = "mr"
    const val S1S7 = "s1s7"
    /** config.json server_group of the unified build: the account decides. */
    const val AUTO = "auto"

    fun normalizeGroup(v: String?): String = when (v?.trim()?.lowercase()) {
        MR, "new", "19" -> MR
        else -> S1S7
    }

    /** Backend group codes are "new" (mr) and "old" (s1..s7). A unified build matches every account. */
    fun backendMatches(backendGroup: String?, pinned: String): Boolean = if (Config.unified) true else when (backendGroup?.trim()?.lowercase()) {
        "new", MR -> pinned == MR
        "old", S1S7 -> pinned == S1S7
        else -> false
    }

    @Volatile private var cache: Pair<String, JSONArray>? = null

    fun baked(ctx: Context, group: String = Config.serverGroup): JSONArray {
        cache?.let { if (it.first == group) return it.second }
        val arr = try {
            JSONObject(ctx.assets.open("servers/$group.json").bufferedReader().readText()).optJSONArray("servers")
        } catch (e: Exception) { null } ?: JSONArray()
        cache = group to arr
        return arr
    }

    /** All profile texts of a row: "ovpns" (several transports of one server) or the single "ovpn". */
    fun profilesOf(row: JSONObject?): List<String> {
        if (row == null) return emptyList()
        val out = ArrayList<String>()
        row.optJSONArray("ovpns")?.let { a -> for (i in 0 until a.length()) a.optString(i).takeIf { it.isNotBlank() }?.let(out::add) }
        if (out.isEmpty()) row.optString("ovpn").takeIf { it.isNotBlank() }?.let(out::add)
        return out
    }

    fun connectable(row: JSONObject?) = profilesOf(row).isNotEmpty()

    /**
     * Rows to show and connect. Always the baked profiles of this build's pinned group: the VPN goes straight to the
     * main servers and never depends on the backend. Any "servers" list in the backend login reply is ignored; the
     * backend is only for account identity/info (password check, product/group, expiry).
     */
    fun rowsFor(ctx: Context, account: JSONObject, savedGroup: String? = null): JSONArray {
        if (!Config.unified) return baked(ctx, Config.serverGroup)
        val g = groupForAccount(account, savedGroup) ?: return JSONArray()
        return baked(ctx, g)
    }

    /** Known group code or null: "mr"/"new"/"19" -> mr, "s1s7"/"old" -> s1s7, anything else -> null. */
    fun knownGroup(v: String?): String? = when (v?.trim()?.lowercase()) {
        MR, "new", "19" -> MR
        S1S7, "old" -> S1S7
        else -> null
    }

    /**
     * Server group of the account in the backend login reply (server-authoritative: the backend maps NV Panel
     * product 19 to mr and every other product to s1s7). Unknown when the reply has no group, an unknown code, or
     * an empty product_id (the panel gave no single product, so the backend's fallback group is not trusted).
     */
    fun accountGroup(account: JSONObject?): String? {
        if (account == null || account.optBoolean("offline") || isWireGuard(account)) return null
        // 0.5.0 backend: "account_group" is the server-authoritative answer ("" = unknown); "group" stays the 0.4.x rule.
        if (account.has("account_group")) return knownGroup(account.optString("account_group"))
        if (account.has("product_id") && account.optString("product_id").isBlank()) return null
        return knownGroup(account.optString("group"))
    }

    /** NV Panel category 5 (WireGuard) products: not OpenVPN, viranet cannot connect them. */
    val WIREGUARD_PRODUCTS = setOf("59", "61", "66", "67", "68", "69", "73")
    const val WIREGUARD = "wireguard"

    /** 0.5.0 backend says account_group "wireguard"; an older backend only gives a WireGuard product id. */
    fun isWireGuard(account: JSONObject?): Boolean = account != null &&
        (account.optString("account_group").trim().lowercase() == WIREGUARD ||
            (!account.has("account_group") && account.optString("product_id").trim() in WIREGUARD_PRODUCTS))

    /** Unified build: the fresh login reply wins, else the group saved with the encrypted login (offline reopen). */
    fun groupForAccount(account: JSONObject?, savedGroup: String?): String? = accountGroup(account) ?: knownGroup(savedGroup)
}
