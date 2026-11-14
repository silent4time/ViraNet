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

    @Test fun placeholderBackendNeverLogsIn() {
        cfg("https://vpn.example.com", "mr")
        val r = Login.attempt("user1", "secret") { _, _ -> fail("backend must not be called"); JSONObject() }
        assertEquals(Login.Outcome.Rejected(Login.MSG_NO_BACKEND), r)
    }

    @Test fun unreachableOrBrokenBackendDoesNotLogIn() {
        cfg("https://panel.viranet.test")
        for (e in listOf(ApiError(ApiError.MSG_UNREACHABLE), ApiError("bad gateway", 502), ApiError("x", 503), RuntimeException("x"),
                java.net.SocketTimeoutException("read timed out"))) {
            val r = Login.attempt("u", "p") { _, _ -> throw e }
            assertEquals("$e", Login.Outcome.Rejected(Login.MSG_UNREACHABLE), r)
        }
    }

    @Test fun wrongPasswordIsRejectedWithFixedMessage() {
        cfg("https://panel.viranet.test")
        val r = Login.attempt("u", "any-password") { _, _ -> throw ApiError("whatever the backend said", 401) }
        assertEquals(Login.Outcome.Rejected("نام کاربری یا رمز عبور اشتباه است."), r)
        val other = Login.attempt("u", "p") { _, _ -> throw ApiError("اشتراک منقضی شده است", 403) }
        assertEquals(Login.Outcome.Rejected("اشتراک منقضی شده است"), other)
    }

    @Test fun confirmedLoginReturnsBackendAccount() {
        cfg("https://panel.viranet.test")
        val ok = Login.attempt(" u ", "p") { user, _ -> assertEquals("u", user); JSONObject().put("status", "فعال").put("offline", true) }
        assertTrue(ok is Login.Outcome.Ok && !ok.offline)
        ok as Login.Outcome.Ok
        assertFalse("backend reply can not mark itself offline", ok.account.optBoolean("offline"))
        assertTrue(Login.isConfirmedSession(ok.account))
        assertFalse("old 0.4.4 offline session is not reused", Login.isConfirmedSession(Login.offlineAccount()))
        assertFalse(Login.isConfirmedSession(JSONObject()))
    }

    /** The real HTTP contract: POST /api/login {"username","password"} -> 200 account JSON / 401 {"detail"}. */
    @Test fun loginContractOverHttp() {
        val seen = java.util.concurrent.atomic.AtomicReference<JSONObject>()
        val srv = com.sun.net.httpserver.HttpServer.create(java.net.InetSocketAddress("127.0.0.1", 0), 0)
        srv.createContext("/api/login") { ex ->
            val body = JSONObject(ex.requestBody.bufferedReader().readText()); seen.set(body)
            val okUser = ex.requestMethod == "POST" && body.optString("username") == "user1" && body.optString("password") == "right"
            val out = (if (okUser) JSONObject().put("username", "user1").put("group", "old").put("status", "فعال").put("expire_at_jalali", "1405/09/01")
                       else JSONObject().put("detail", "invalid")).toString().toByteArray()
            ex.responseHeaders.add("Content-Type", "application/json")
            ex.sendResponseHeaders(if (okUser) 200 else 401, out.size.toLong()); ex.responseBody.use { it.write(out) }
        }
        srv.createContext("/down") { ex -> ex.sendResponseHeaders(502, -1); ex.close() }
        srv.start()
        try {
            cfg("http://127.0.0.1:${srv.address.port}")
            val ok = Login.attempt("user1", "right")
            assertTrue(ok is Login.Outcome.Ok)
            assertEquals("user1", seen.get().getString("username")); assertEquals("right", seen.get().getString("password"))
            assertEquals("فعال", (ok as Login.Outcome.Ok).account.optString("status"))
            assertEquals(Login.Outcome.Rejected(Login.MSG_WRONG), Login.attempt("user1", "wrong"))
            cfg("http://127.0.0.1:${srv.address.port}/down")
            assertEquals(Login.Outcome.Rejected(Login.MSG_UNREACHABLE), Login.attempt("user1", "right"))
        } finally { srv.stop(0) }
        cfg("http://127.0.0.1:1") // nothing listens
        assertEquals(Login.Outcome.Rejected(Login.MSG_UNREACHABLE), Login.attempt("user1", "right"))
    }

    /** Optional live check (VIRANET_LIVE_BACKEND=https://...): an unknown user is refused by the real backend. */
    @Test fun liveBackendRejectsUnknownUser() {
        val url = System.getenv("VIRANET_LIVE_BACKEND")
        org.junit.Assume.assumeTrue(!url.isNullOrBlank())
        cfg(url!!)
        assertTrue(Config.hasBackend)
        val user = "zz-viranet-nouser-" + (1000..9999).random()
        val r = Login.attempt(user, "probe-invalid")
        println("live login $user -> $r")
        assertEquals(Login.Outcome.Rejected(Login.MSG_WRONG), r)
        val raw = try { Api.login(user, "probe-invalid"); null } catch (e: ApiError) { e }
        assertEquals(401, raw?.code)
    }

    @Test fun loginWaitsLongEnoughForNvPanel() {
        assertTrue(Api.LOGIN_READ_TIMEOUT_MS in 25_000..35_000)
        assertFalse(Login.MSG_CHECKING_HINT.contains("دقیقه"))
    }

    @Test fun inputIsNormalizedBeforeSending() {
        assertEquals("ali123", Login.normalizeUser("  Ali۱۲۳ "))
        assertEquals("ali123", Login.normalizeUser("ALI١٢٣"))
        assertEquals("ab", Login.normalizeUser("a\u200cb"))
        assertEquals("Pa55-۲x".replace("۲", "2"), Login.normalizePass("Pa۵۵-۲x"))
        assertEquals(" keep Case ", Login.normalizePass(" keep Case \n"))
        cfg("https://panel.viranet.test")
        var sent: Pair<String, String>? = null
        Login.attempt(" Ali۱۲ ", "۱۲۳") { u, p -> sent = u to p; JSONObject().put("ok", true) }
        assertEquals("ali12" to "123", sent)
    }

    @Test fun accountHintsReadExpiredStatusAndBadges() {
        assertEquals(Login.Hints(true, false), Login.hints(JSONObject().put("expired", true)))
        assertEquals(Login.Hints(false, false), Login.hints(JSONObject().put("expired", false).put("remaining_days", 0)))
        assertEquals(Login.Hints(true, false), Login.hints(JSONObject().put("remaining_days", -2)))
        assertEquals(Login.Hints(false, false), Login.hints(JSONObject().put("status", "فعال").put("remaining_days", 12)))
        assertEquals(Login.Hints(false, true), Login.hints(JSONObject().put("status", "غیرفعال")))
        assertEquals(Login.Hints(true, false), Login.hints(JSONObject().put("status", "active").put("status_badges", org.json.JSONArray().put("منقضی شده"))))
        assertEquals(Login.Hints(false, false), Login.hints(null))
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
