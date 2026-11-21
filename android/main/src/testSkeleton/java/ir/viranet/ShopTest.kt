package ir.viranet

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config as RConfig

@RunWith(RobolectricTestRunner::class)
@RConfig(sdk = [34])
class ShopTest {
    private fun plans() = JSONArray()
        .put(JSONObject().put("id", 11).put("title", "قدیمی").put("kind", "renew").put("product_id", "11"))
        .put(JSONObject().put("id", 19).put("title", "جدید").put("kind", "both").put("product_id", "19"))

    private fun ids(kind: String, account: JSONObject) =
        Shop.visible(plans(), kind, account).map { it.getInt("id") }

    @Test fun renewKeepsOnlyTheAccountProduct() {
        assertEquals(listOf(19), ids("renew", JSONObject().put("account_product_id", "19").put("account_group", "mr")))
        assertEquals(listOf(11), ids("renew", JSONObject().put("account_product_id", "11").put("account_group", "s1s7")))
    }

    @Test fun legacyOpenVpnRenewsOnTheOldPlan() {
        assertEquals(listOf(11), ids("renew", JSONObject().put("account_product_id", "12").put("account_group", "s1s7")))
    }

    @Test fun purchaseStillListsEveryNewOffer() {
        assertEquals(listOf(19), ids("new", JSONObject().put("account_product_id", "11").put("account_group", "s1s7")))
    }

    @Test fun unknownAccountSeesNoRenewGuess() {
        assertEquals(emptyList<Int>(), ids("renew", JSONObject()))
    }
}
