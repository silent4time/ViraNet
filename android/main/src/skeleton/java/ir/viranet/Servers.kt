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

    fun normalizeGroup(v: String?): String = when (v?.trim()?.lowercase()) {
        MR, "new", "19" -> MR
        else -> S1S7
    }

    /** Backend group codes are "new" (mr) and "old" (s1..s7). */
    fun backendMatches(backendGroup: String?, pinned: String): Boolean = when (backendGroup?.trim()?.lowercase()) {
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
     * Rows to show for an account response. Backend rows are used only when the backend says the account belongs
     * to this build's group; otherwise (backend missing, down, or another group) the baked rows of the pinned group.
     */
    fun rowsFor(ctx: Context, r: JSONObject): JSONArray {
        val pinned = Config.serverGroup
        val live = r.optJSONArray("servers")
        if (live != null && live.length() > 0 && backendMatches(r.optString("group"), pinned)) {
            var usable = false
            for (i in 0 until live.length()) if (connectable(live.optJSONObject(i))) usable = true
            if (usable) return live
        }
        return baked(ctx, pinned)
    }
}
