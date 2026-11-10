package ir.viranet

import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config as RConfig

@RunWith(RobolectricTestRunner::class)
@RConfig(sdk = [34])
class ConfigLoginTest {
    @After fun reset() = Config.loadJson("{}")

    private fun cfg(url: String, group: String = "s1s7") =
        Config.loadJson(JSONObject().put("backend_url", url).put("server_group", group).toString())

    @Test fun placeholderOrEmptyBackendMeansNoBackend() {
        cfg("https://vpn.example.com"); assertFalse(Config.hasBackend)
        cfg("https://example.com/"); assertFalse(Config.hasBackend)
        cfg("ftp://panel.viranet.test"); assertFalse(Config.hasBackend)
        Config.loadJson("{}"); assertFalse(Config.hasBackend) // BuildConfig default is the placeholder too
        cfg("https://panel.viranet.test"); assertTrue(Config.hasBackend)
        cfg("http://10.0.0.2:8080/"); assertTrue(Config.hasBackend)
    }

    @Test fun serverGroupIsPinned() {
        cfg("https://vpn.example.com", "mr"); assertEquals("mr", Config.serverGroup)
        cfg("https://vpn.example.com", "19"); assertEquals("mr", Config.serverGroup)
        cfg("https://vpn.example.com", ""); assertEquals("s1s7", Config.serverGroup)
    }

    @Test fun offlineLoginWithPlaceholderNeverCallsBackend() {
        cfg("https://vpn.example.com", "mr")
        val r = Login.attempt("user1", "secret") { _, _ -> fail("backend must not be called"); JSONObject() }
        assertTrue(r is Login.Outcome.Ok)
        r as Login.Outcome.Ok
        assertTrue(r.offline)
        assertTrue(r.account.optBoolean("offline"))
        assertEquals("mr", r.account.optString("group"))
    }

    @Test fun unreachableOrBrokenBackendFallsBackOffline() {
        cfg("https://panel.viranet.test")
        for (e in listOf(ApiError(ApiError.MSG_UNREACHABLE), ApiError("bad gateway", 502), RuntimeException("x"))) {
            val r = Login.attempt("u", "p") { _, _ -> throw e }
            assertTrue("$e", r is Login.Outcome.Ok && r.offline)
        }
    }

    @Test fun definiteBackendRejectionBlocksLogin() {
        cfg("https://panel.viranet.test")
        val r = Login.attempt("u", "p") { _, _ -> throw ApiError("نام کاربری یا رمز اشتباه است", 401) }
        assertEquals(Login.Outcome.Rejected("نام کاربری یا رمز اشتباه است"), r)
        val ok = Login.attempt(" u ", "p") { user, _ -> assertEquals("u", user); JSONObject().put("status", "فعال") }
        assertTrue(ok is Login.Outcome.Ok && !ok.offline)
    }

    @Test fun emptyInputIsExplained() {
        assertTrue(Login.attempt("", "") is Login.Outcome.Rejected)
        assertEquals("رمز عبور را وارد کنید.", Login.inputProblem("u", ""))
        assertEquals("نام کاربری را وارد کنید.", Login.inputProblem(" ", "p"))
    }

    @Test fun apiWithoutBackendSaysPurchaseIsNotActiveYet() {
        cfg("https://vpn.example.com")
        try { Api.config(); fail("expected ApiError") } catch (e: ApiError) {
            assertTrue(e.notConfigured); assertTrue(e.offline)
            assertEquals(ApiError.MSG_NOT_CONFIGURED, e.message)
            assertTrue(e.message!!.contains("پشتیبانی"))
        }
    }
}
