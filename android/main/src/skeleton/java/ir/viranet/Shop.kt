package ir.viranet

import org.json.JSONArray
import org.json.JSONObject

/** Which sell offers the buy and renew screens may show. */
object Shop {
    fun planProduct(plan: JSONObject): String =
        plan.optString("product_id").trim().ifBlank { plan.optString("product").trim() }

    fun accountProduct(account: JSONObject): String =
        account.optString("account_product_id").trim().ifBlank { account.optString("product_id").trim() }

    /**
     * Purchase lists every offer of that kind. Renewal lists only the offer of this account:
     * the same product id, or when the account is an older OpenVPN product, the one offer of its group.
     * An unknown account is not guessed at.
     */
    fun visible(plans: JSONArray, kind: String, account: JSONObject): List<JSONObject> {
        val all = (0 until plans.length()).mapNotNull { plans.optJSONObject(it) }.filter { offers(it, kind) }
        if (kind != "renew") return all
        val pid = accountProduct(account)
        val group = Servers.accountGroup(account)
        if (pid.isBlank() && group == null) return emptyList()
        if (pid.isNotBlank()) {
            val exact = all.filter { planProduct(it) == pid }
            if (exact.isNotEmpty()) return exact
        }
        if (group == null) return emptyList()
        val mr = group == Servers.MR
        return all.filter { p ->
            val pp = planProduct(p)
            pp.isNotBlank() && (pp == "19") == mr
        }
    }

    private fun offers(plan: JSONObject, kind: String): Boolean {
        val k = plan.optString("kind").ifBlank { "both" }
        return k == "both" || k == kind
    }
}
