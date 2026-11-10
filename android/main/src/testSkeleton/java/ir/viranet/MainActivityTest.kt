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

    @Before fun clean() { prefs.edit().clear().commit(); ShadowVpnService.setPrepareResult(null) }
    @After fun done() { Config.loadJson("{}") }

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
        prefs.edit().putString("user", "user1").putString("pass", "p").putString("cache", Login.offlineAccount().toString()).commit()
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

    @Test fun offlineLoginWithPlaceholderBackendOpensHomeWithBakedServers() {
        val a = Robolectric.buildActivity(MainActivity::class.java).setup().get()
        assertFalse(Config.hasBackend) // shipped config.json has the example.com placeholder
        val edits = ArrayList<View>()
        a.window.decorView.findViewsWithText(edits, "نام کاربری", View.FIND_VIEWS_WITH_CONTENT_DESCRIPTION)
        (edits.filterIsInstance<EditText>().first()).setText("user1")
        edits.clear(); a.window.decorView.findViewsWithText(edits, "رمز عبور", View.FIND_VIEWS_WITH_CONTENT_DESCRIPTION)
        (edits.filterIsInstance<EditText>().first()).setText("secret")
        clickText(a, "ورود")
        waitFor("home") { a.screen == "home" }
        assertEquals("user1", prefs.getString("user", null))
        assertTrue(JSONObject(prefs.getString("cache", "{}")!!).optBoolean("offline"))
        val t = all(a)
        assertTrue(t.contains("سرورها"))
        assertEquals(7, (1..7).count { n -> t.any { it.endsWith("سرور " + Fmt.fa(n)) } })
        assertTrue(t.contains("برای اتصال، دکمه را بزنید."))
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

    @Test fun authFailureIsExplained() {
        val a = loggedIn()
        byDesc(a, "اتصال").performClick(); idle()
        a.onVpnState("AUTH_FAILED", "", ConnectionStatus.LEVEL_AUTH_FAILED)
        assertEquals(MainActivity.Phase.FAILED, a.phase); assertEquals(Fail.AUTH, a.failKind)
        val t = all(a)
        assertTrue(t.contains(ConnectText.headline(Fail.AUTH))); assertTrue(t.contains(ConnectText.failure(Fail.AUTH)))
        assertTrue(t.contains("اتصال"))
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
}
