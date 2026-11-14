package ir.viranet

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.os.Looper
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.TextView
import androidx.test.core.app.ApplicationProvider
import de.blinkt.openvpn.core.ConnectionStatus
import de.blinkt.openvpn.core.OpenVPNService
import de.blinkt.openvpn.VpnProfile
import ir.viranet.ConnectText.Fail
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config as RConfig
import org.robolectric.shadows.ShadowVpnService
import java.time.Duration

@RunWith(RobolectricTestRunner::class)
@RConfig(sdk = [34])
class MainActivityTest {
    private val app: Context = ApplicationProvider.getApplicationContext()
    private val prefs get() = app.getSharedPreferences("vira", Context.MODE_PRIVATE)

    private val crypto = TestCrypto()

    @Before fun clean() {
        CredStore.crypto = crypto
        prefs.edit().clear().commit(); ShadowVpnService.setPrepareResult(null)
        useConfig("https://vpn.example.com")
    }
    @After fun done() { Config.frozen = false; Config.loadJson("{}"); CredStore.crypto = CredStore.KeystoreCrypto }

    /** Dummy key passphrase only; the activity keeps this config instead of the baked asset. */
    private fun useConfig(backend: String) {
        Config.loadJson(JSONObject().put("backend_url", backend).put("server_group", "s1s7").put("key_passphrase", "dummy-key-pass").toString())
        Config.frozen = true
    }

    private fun idle() = shadowOf(Looper.getMainLooper()).idle()
    private fun texts(v: View, out: MutableList<String> = ArrayList()): List<String> {
        if (v is TextView && v.visibility == View.VISIBLE) out.add(v.text.toString())
        if (v is ViewGroup) for (i in 0 until v.childCount) if (v.getChildAt(i).visibility == View.VISIBLE) texts(v.getChildAt(i), out)
        return out
    }
    private fun all(a: Activity) = texts(a.window.decorView)
    private fun byDesc(a: Activity, d: String): View {
        val l = ArrayList<View>(); a.window.decorView.findViewsWithText(l, d, View.FIND_VIEWS_WITH_CONTENT_DESCRIPTION)
        return l.first { it.isClickable }
    }
    private fun clickText(a: Activity, t: String) {
        val l = ArrayList<View>(); a.window.decorView.findViewsWithText(l, t, View.FIND_VIEWS_WITH_TEXT)
        l.first { it.isClickable && (it as TextView).text.toString() == t }.performClick()
    }
    private fun waitFor(what: String, cond: () -> Boolean) {
        val end = System.currentTimeMillis() + 10_000
        while (System.currentTimeMillis() < end) { idle(); if (cond()) return; Thread.sleep(20) }
        throw AssertionError("timeout waiting for $what")
    }
    private fun loggedIn(): MainActivity {
        CredStore.save(app, "user1", "p")
        prefs.edit().putString("cache", JSONObject().put("group", "old").put("status", "فعال").toString()).commit()
        return Robolectric.buildActivity(MainActivity::class.java).setup().get().also { idle() }
    }

    @Test fun loginScreenHasOnePrimaryActionAndInFieldEye() {
        val a = Robolectric.buildActivity(MainActivity::class.java).setup().get()
        val t = all(a)
        assertTrue(t.contains("ورود به حساب")); assertTrue(t.contains("ورود")); assertTrue(t.contains("خرید اشتراک"))
        assertFalse("no big navy About button", t.contains("درباره"))
        assertFalse("no separate show button", t.contains("نمایش"))
        assertNotNull(byDesc(a, "نمایش رمز")); assertNotNull(byDesc(a, "درباره و به‌روزرسانی"))
    }

    @Test fun eyeTogglesPasswordVisibility() {
        val a = Robolectric.buildActivity(MainActivity::class.java).setup().get()
        val l = ArrayList<View>(); a.window.decorView.findViewsWithText(l, "رمز عبور", View.FIND_VIEWS_WITH_CONTENT_DESCRIPTION)
        val pass = l.filterIsInstance<EditText>().first()
        val variation = { pass.inputType and android.text.InputType.TYPE_MASK_VARIATION }
        assertEquals(android.text.InputType.TYPE_TEXT_VARIATION_PASSWORD, variation())
        byDesc(a, "نمایش رمز").performClick()
        assertEquals(android.text.InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD, variation())
        byDesc(a, "پنهان کردن رمز").performClick()
        assertEquals(android.text.InputType.TYPE_TEXT_VARIATION_PASSWORD, variation())
    }

    private fun typeLogin(a: Activity, user: String, pass: String) {
        val edits = ArrayList<View>()
        a.window.decorView.findViewsWithText(edits, "نام کاربری", View.FIND_VIEWS_WITH_CONTENT_DESCRIPTION)
        (edits.filterIsInstance<EditText>().first()).setText(user)
        edits.clear(); a.window.decorView.findViewsWithText(edits, "رمز عبور", View.FIND_VIEWS_WITH_CONTENT_DESCRIPTION)
        (edits.filterIsInstance<EditText>().first()).setText(pass)
    }

    /** Local stand-in for the viranet backend: user1/right is valid; [gate] holds the reply to observe "checking". */
    private fun backend(gate: java.util.concurrent.CountDownLatch? = null, status: Int = 0): com.sun.net.httpserver.HttpServer {
        val srv = com.sun.net.httpserver.HttpServer.create(java.net.InetSocketAddress("127.0.0.1", 0), 0)
        srv.createContext("/api/login") { ex ->
            val body = JSONObject(ex.requestBody.bufferedReader().readText())
            gate?.await(10, java.util.concurrent.TimeUnit.SECONDS)
            val ok = body.optString("username") == "user1" && body.optString("password") == "right"
            val code = if (status != 0) status else if (ok) 200 else 401
            val out = (if (code == 200) JSONObject().put("username", "user1").put("group", "old").put("status", "فعال") else JSONObject().put("detail", "no")).toString().toByteArray()
            ex.sendResponseHeaders(code, out.size.toLong()); ex.responseBody.use { it.write(out) }
        }
        srv.executor = java.util.concurrent.Executors.newCachedThreadPool()
        srv.start(); useConfig("http://127.0.0.1:${srv.address.port}")
        return srv
    }

    @Test fun placeholderBackendDoesNotLogIn() {
        val a = Robolectric.buildActivity(MainActivity::class.java).setup().get()
        assertFalse(Config.hasBackend)
        typeLogin(a, "user1", "any-password"); clickText(a, "ورود")
        waitFor("error") { all(a).contains(Login.MSG_NO_BACKEND) }
        assertEquals("login", a.screen); assertFalse(prefs.contains("cache"))
    }

    @Test fun backendConfirmedLoginShowsCheckingThenHome() {
        val gate = java.util.concurrent.CountDownLatch(1)
        val srv = backend(gate)
        try {
            val a = Robolectric.buildActivity(MainActivity::class.java).setup().get()
            typeLogin(a, "user1", "right"); clickText(a, "ورود")
            idle()
            assertTrue(all(a).contains(Login.MSG_CHECKING)); assertTrue(all(a).contains(Login.MSG_CHECKING_HINT))
            assertEquals("login", a.screen)
            gate.countDown()
            waitFor("home") { a.screen == "home" }
            assertEquals("user1", (CredStore.load(app) as CredStore.Loaded.Ok).creds.user)
            assertFalse("no plain password in preferences", prefs.all.values.any { it == "right" })
            assertFalse(JSONObject(prefs.getString("cache", "{}")!!).optBoolean("offline"))
            val t = all(a)
            assertTrue(t.contains("سرورها"))
            assertEquals(7, (1..7).count { n -> t.any { it.endsWith("سرور " + Fmt.fa(n)) } })
        } finally { srv.stop(0) }
    }

    @Test fun wrongPasswordIsRefused() {
        val srv = backend()
        try {
            val a = Robolectric.buildActivity(MainActivity::class.java).setup().get()
            typeLogin(a, "user1", "wrong"); clickText(a, "ورود")
            waitFor("error") { all(a).contains("نام کاربری یا رمز عبور اشتباه است.") }
            assertEquals("login", a.screen); assertFalse(prefs.contains("cache"))
            assertTrue(all(a).contains("ورود"))
        } finally { srv.stop(0) }
    }

    @Test fun backendDownRefusesFirstLogin() {
        val srv = backend(status = 502)
        try {
            val a = Robolectric.buildActivity(MainActivity::class.java).setup().get()
            typeLogin(a, "user1", "right"); clickText(a, "ورود")
            waitFor("error") { all(a).contains(Login.MSG_UNREACHABLE) }
            assertEquals("login", a.screen); assertFalse(prefs.contains("cache"))
        } finally { srv.stop(0) }
    }

    @Test fun oldOfflineSessionMustLogInAgain() {
        prefs.edit().putString("user", "user1").putString("pass", "p").putString("cache", Login.offlineAccount().toString()).commit()
        val a = Robolectric.buildActivity(MainActivity::class.java).setup().get(); idle()
        assertEquals("login", a.screen)
    }

    @Test fun confirmedSessionConnectsWhileBackendIsDown() {
        useConfig("http://127.0.0.1:1") // backend configured but nothing listens
        val a = loggedIn()
        assertEquals("home", a.screen)
        byDesc(a, "اتصال").performClick(); idle()
        assertEquals(MainActivity.Phase.CONNECTING, a.phase)
        assertNotNull(shadowOf(a.application).nextStartedService)
        Thread.sleep(300); idle()
        assertEquals("cached session survives an unreachable backend", "home", a.screen)
    }

    @Test fun emptyLoginShowsPersianError() {
        val a = Robolectric.buildActivity(MainActivity::class.java).setup().get()
        clickText(a, "ورود")
        assertTrue(all(a).contains("نام کاربری و رمز عبور را وارد کنید."))
        assertEquals("login", a.screen)
    }

    @Test fun homeHasNoDeveloperPlaceholderCopy() {
        val a = loggedIn()
        val joined = all(a).joinToString("\n")
        for (bad in listOf("خوانده نمی‌شود", "آی‌پی عمومی", "کشور ثبت نشده", "کشور از تنظیم مدیر", "🌐", "نامشخص"))
            assertFalse("found «$bad»", joined.contains(bad))
    }

    @Test fun connectStartsServiceWithoutRacingStop() {
        val a = loggedIn()
        byDesc(a, "اتصال").performClick(); idle()
        assertEquals(MainActivity.Phase.CONNECTING, a.phase)
        val started = shadowOf(a.application).nextStartedService
        assertNotNull("OpenVPNService started", started)
        assertEquals(OpenVPNService::class.java.name, started.component!!.className)
        assertNotNull(started.getStringExtra(VpnProfile.EXTRA_PROFILEUUID))
        assertTrue("no stop bound before start (it could kill the new session)", shadowOf(a.application).boundServiceConnections.isEmpty())
    }

    @Test fun progressThenConnectedShowsTunnelIpAndSpeeds() {
        val a = loggedIn()
        byDesc(a, "اتصال").performClick(); idle()
        a.onVpnState("AUTH", "", ConnectionStatus.LEVEL_CONNECTING_SERVER_REPLIED)
        assertTrue(all(a).contains("در حال بررسی نام کاربری و رمز…"))
        a.onVpnState("CONNECTED", "SUCCESS,10.8.0.6,5.202.161.125,70", ConnectionStatus.LEVEL_CONNECTED)
        assertEquals(MainActivity.Phase.CONNECTED, a.phase)
        assertTrue(all(a).contains("10.8.0.6"))
        a.updateByteCount(1000, 500, 0, 0); idle()
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofSeconds(2))
        android.os.SystemClock.sleep(1000)
        a.updateByteCount(1000 + 12L * 1024 * 1024, 500 + 300 * 1024, 0, 0); idle()
        assertTrue(a.downBps > 0); assertTrue(a.upBps > 0)
        val t = all(a)
        assertTrue("download in MB/s: $t", t.any { it.contains("مگابایت/ثانیه") })
        assertTrue("upload in KB/s", t.any { it.contains("کیلوبایت/ثانیه") })
        assertTrue("totals shown", t.any { it.startsWith("مجموع: ") && it != "مجموع: —" })
        assertTrue(all(a).contains("قطع اتصال"))
    }

    @Test fun plainRejectionAfterConfirmedLoginMentionsConcurrentUseOrInactiveService() {
        val a = loggedIn()
        byDesc(a, "اتصال").performClick(); idle()
        a.onVpnState("AUTH_FAILED", "Auth [' user user1 authentication failed']", ConnectionStatus.LEVEL_AUTH_FAILED)
        assertEquals(MainActivity.Phase.FAILED, a.phase); assertEquals(Fail.REJECTED, a.failKind)
        val t = all(a)
        assertTrue(t.contains(ConnectText.headline(Fail.REJECTED))); assertTrue(t.contains(ConnectText.failure(Fail.REJECTED)))
        assertTrue(t.contains("اتصال"))
    }

    @Test fun alreadyActiveIsConcurrentLimit() {
        val a = loggedIn()
        byDesc(a, "اتصال").performClick(); idle()
        a.onVpnState("AUTH_FAILED", "Auth [' user user1 is already active']", ConnectionStatus.LEVEL_AUTH_FAILED)
        assertEquals(Fail.CONCURRENT, a.failKind)
        assertTrue(all(a).contains(ConnectText.failure(Fail.CONCURRENT)))
    }

    @Test fun rejectionOfExpiredAccountSaysExpired() {
        CredStore.save(app, "user1", "p")
        prefs.edit()
            .putString("cache", JSONObject().put("group", "old").put("status", "منقضی").put("expired", true).toString()).commit()
        val a = Robolectric.buildActivity(MainActivity::class.java).setup().get().also { idle() }
        byDesc(a, "اتصال").performClick(); idle()
        a.onVpnState("AUTH_FAILED", "Auth [' user user1 authentication failed']", ConnectionStatus.LEVEL_AUTH_FAILED)
        assertEquals(Fail.EXPIRED, a.failKind)
    }

    @Test fun accountOfOtherGroupSaysWhichVersionToInstall() {
        CredStore.save(app, "user1", "p")
        prefs.edit()
            .putString("cache", JSONObject().put("group", "mr").put("status", "فعال").toString()).commit()
        val a = Robolectric.buildActivity(MainActivity::class.java).setup().get().also { idle() }
        val msg = ConnectText.wrongVersion("mr", "s1s7")
        assertTrue(all(a).contains(msg))
        byDesc(a, "اتصال").performClick(); idle()
        a.onVpnState("AUTH_FAILED", "Auth [' user user1 authentication failed']", ConnectionStatus.LEVEL_AUTH_FAILED)
        assertEquals(Fail.WRONG_VERSION, a.failKind)
    }

    @Test fun deadServerFailsFastWithServerListButton() {
        val a = loggedIn()
        // First baked s1s7 row (s1) has one TCP remote: one connection-failed restart means the server is down.
        byDesc(a, "اتصال").performClick(); idle()
        a.onVpnState("RECONNECTING", "connection-failed,,,,,", ConnectionStatus.LEVEL_CONNECTING_NO_SERVER_REPLY_YET)
        assertEquals(MainActivity.Phase.FAILED, a.phase); assertEquals(Fail.UNREACHABLE, a.failKind)
        val t = all(a)
        assertTrue(t.contains(ConnectText.failure(Fail.UNREACHABLE)))
        assertTrue(t.contains("انتخاب سرور دیگر"))
        clickText(a, "انتخاب سرور دیگر"); idle()
    }

    @Test fun s7TriesUdpThenTcpBeforeCallingItDown() {
        prefs.edit().putInt("sel_id", 7).commit()
        val a = loggedIn()
        byDesc(a, "اتصال").performClick(); idle()
        a.onVpnState("RECONNECTING", "server_poll,,,,,", ConnectionStatus.LEVEL_CONNECTING_NO_SERVER_REPLY_YET)
        assertEquals("UDP 71 failed, TCP 70 still to try", MainActivity.Phase.CONNECTING, a.phase)
        a.onVpnState("RECONNECTING", "connection-failed,,,,,", ConnectionStatus.LEVEL_CONNECTING_NO_SERVER_REPLY_YET)
        assertEquals(Fail.UNREACHABLE, a.failKind)
    }

    @Test fun rejectedKeyPasswordIsNotReportedAsWrongLogin() {
        val a = loggedIn()
        byDesc(a, "اتصال").performClick(); idle()
        a.onVpnState("AUTH_FAILED", "Private Key password verification failed", ConnectionStatus.LEVEL_AUTH_FAILED)
        assertEquals(Fail.KEY, a.failKind)
        assertTrue(all(a).contains(ConnectText.failure(Fail.KEY)))
    }

    @Test fun silentHangEndsInTimeoutMessage() {
        val a = loggedIn()
        byDesc(a, "اتصال").performClick(); idle()
        a.onVpnState("WAIT", "", ConnectionStatus.LEVEL_CONNECTING_NO_SERVER_REPLY_YET)
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(MainActivity.CONNECT_TIMEOUT_MS + 1000))
        assertEquals(MainActivity.Phase.FAILED, a.phase); assertEquals(Fail.TIMEOUT, a.failKind)
        assertTrue(all(a).contains(ConnectText.failure(Fail.TIMEOUT)))
    }

    @Test fun engineExitWhileConnectingIsReportedButReplacedSessionIsNot() {
        val a = loggedIn()
        byDesc(a, "اتصال").performClick(); idle()
        // The replaced session may report NOTCONNECTED right after the start; a newer state cancels the check.
        a.onVpnState("EXITING", "", ConnectionStatus.LEVEL_NOTCONNECTED)
        a.onVpnState("TCP_CONNECT", "", ConnectionStatus.LEVEL_CONNECTING_NO_SERVER_REPLY_YET)
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(MainActivity.EXIT_RECHECK_MS + 500))
        assertEquals(MainActivity.Phase.CONNECTING, a.phase)
        a.onVpnState("NOPROCESS", "No process running.", ConnectionStatus.LEVEL_NOTCONNECTED)
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(MainActivity.EXIT_RECHECK_MS + 500))
        assertEquals(MainActivity.Phase.FAILED, a.phase); assertEquals(Fail.EXITED, a.failKind)
    }

    @Test fun deniedVpnPermissionIsExplained() {
        ShadowVpnService.setPrepareResult(Intent("android.net.vpn.SETUP_VPN"))
        val a = loggedIn()
        byDesc(a, "اتصال").performClick(); idle()
        val req = shadowOf(a).nextStartedActivityForResult
        assertNotNull(req)
        shadowOf(a).receiveResult(req.intent, Activity.RESULT_CANCELED, null); idle()
        assertEquals(Fail.PERMISSION, a.failKind)
        assertTrue(all(a).contains(ConnectText.failure(Fail.PERMISSION)))
        assertNull("no VPN start without permission", shadowOf(a.application).nextStartedService)
    }

    @Test fun disconnectGoesBackToIdle() {
        val a = loggedIn()
        byDesc(a, "اتصال").performClick(); idle()
        a.onVpnState("CONNECTED", "SUCCESS,10.8.0.6,x,70", ConnectionStatus.LEVEL_CONNECTED)
        byDesc(a, "قطع اتصال").performClick(); idle()
        assertEquals(MainActivity.Phase.STOPPING, a.phase)
        a.onVpnState("NOPROCESS", "", ConnectionStatus.LEVEL_NOTCONNECTED)
        assertEquals(MainActivity.Phase.IDLE, a.phase)
        assertTrue(all(a).contains("برای اتصال، دکمه را بزنید."))
    }

    @Test fun purchaseWithoutBackendExplainsInsteadOfDeadScreen() {
        val a = loggedIn()
        a.showBuy("renew")
        waitFor("buy message") { all(a).contains(ApiError.MSG_NOT_CONFIGURED) }
        assertTrue(all(a).contains("تمدید اشتراک"))
    }

    // ---------------------------------------------------------------- 0.4.9 persistent login

    private fun relaunch() = Robolectric.buildActivity(MainActivity::class.java).setup().get().also { idle() }

    @Test fun loginIsRememberedAcrossRestartsUntilLogout() {
        val srv = backend()
        try {
            val a = Robolectric.buildActivity(MainActivity::class.java).setup().get()
            typeLogin(a, "user1", "right"); clickText(a, "ورود")
            waitFor("home") { a.screen == "home" }
            a.finish()
            val b = relaunch()
            assertEquals("reopened app skips the login screen", "home", b.screen)
            assertTrue("username shown", all(b).contains("user1"))
            assertNotNull(byDesc(b, Login.LOGOUT))
            // «خروج» asks first; «انصراف» keeps everything.
            byDesc(b, Login.LOGOUT).performClick(); idle()
            val d1 = org.robolectric.shadows.ShadowDialog.getLatestDialog()
            assertTrue(d1.isShowing)
            assertTrue(texts(d1.window!!.decorView).contains(Login.LOGOUT_BODY))
            clickIn(d1, "انصراف"); idle()
            assertEquals("home", b.screen); assertTrue(CredStore.has(app))
            byDesc(b, Login.LOGOUT).performClick(); idle()
            clickIn(org.robolectric.shadows.ShadowDialog.getLatestDialog(), Login.LOGOUT); idle()
            assertEquals("login", b.screen)
            assertFalse(CredStore.has(app)); assertEquals(CredStore.Loaded.None, CredStore.load(app))
            assertFalse(prefs.contains("cache")); assertFalse(prefs.contains("cred"))
            b.finish()
            assertEquals("after logout the login screen asks again", "login", relaunch().screen)
        } finally { srv.stop(0) }
    }

    private fun clickIn(d: android.app.Dialog, t: String) {
        val l = ArrayList<View>(); d.window!!.decorView.findViewsWithText(l, t, View.FIND_VIEWS_WITH_TEXT)
        l.first { it.isClickable && (it as TextView).text.toString() == t }.performClick()
    }

    @Test fun logoutWhileConnectedStopsVpn() {
        val a = loggedIn()
        byDesc(a, "اتصال").performClick(); idle()
        a.onVpnState("CONNECTED", "SUCCESS,10.8.0.6,x,70", ConnectionStatus.LEVEL_CONNECTED)
        a.confirmLogout(); idle()
        clickIn(org.robolectric.shadows.ShadowDialog.getLatestDialog(), Login.LOGOUT); idle()
        assertEquals("login", a.screen); assertEquals(MainActivity.Phase.IDLE, a.phase)
        assertFalse(CredStore.has(app))
    }

    @Test fun backendDownDoesNotKickOutSavedLogin() {
        val srv = backend(status = 503)
        try {
            val a = loggedIn()
            Thread.sleep(400); idle()
            assertEquals("home", a.screen); assertFalse(prefs.contains("acct_rejected")); assertTrue(CredStore.has(app))
        } finally { srv.stop(0) }
    }

    @Test fun definiteRejectIsShownOnConnectScreenWithRelogin() {
        val srv = backend(status = 401)
        try {
            val a = loggedIn()
            waitFor("rejected banner") { all(a).contains(Login.MSG_REJECTED_TITLE) }
            assertEquals("not thrown out", "home", a.screen)
            assertTrue(all(a).contains(Login.MSG_WRONG))
            clickText(a, Login.RELOGIN); idle()
            assertEquals("login", a.screen); assertFalse(CredStore.has(app))
            assertTrue(all(a).contains(Login.MSG_WRONG))
        } finally { srv.stop(0) }
    }

    @Test fun unreadableSavedLoginFallsBackToLogin() {
        val a0 = loggedIn(); a0.finish()
        crypto.key = null // keystore key invalidated
        val a = relaunch()
        assertEquals("login", a.screen)
        assertTrue(all(a).contains(Login.MSG_STORE_BROKEN))
        assertFalse(CredStore.has(app)); assertFalse(prefs.contains("cache"))
    }

    @Test fun legacyPlainSessionIsMigratedAndStillOpensHome() {
        prefs.edit().putString("user", "user1").putString("pass", "p").putString("cache", JSONObject().put("group", "old").put("status", "فعال").toString()).commit()
        val a = relaunch()
        assertEquals("home", a.screen)
        assertFalse("plain password removed", prefs.contains("pass"))
        assertEquals(CredStore.Loaded.Ok(CredStore.Creds("user1", "p")), CredStore.load(app))
    }
}
