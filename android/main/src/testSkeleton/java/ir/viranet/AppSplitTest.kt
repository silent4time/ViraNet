package ir.viranet

import android.app.Activity
import android.content.Context
import android.content.pm.ApplicationInfo
import android.content.pm.PackageInfo
import android.os.Looper
import android.view.View
import android.view.ViewGroup
import android.widget.CheckBox
import android.widget.EditText
import androidx.test.core.app.ApplicationProvider
import de.blinkt.openvpn.VpnProfile
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config as RConfig
import org.robolectric.shadows.ShadowVpnService

@RunWith(RobolectricTestRunner::class)
@RConfig(sdk = [34])
class AppSplitTest {
    private val ctx: Context = ApplicationProvider.getApplicationContext()
    private val prefs get() = ctx.getSharedPreferences(AppSplit.PREFS, Context.MODE_PRIVATE)
    private val self = "ir.viravpn.app"

    @Before fun clean() {
        CredStore.crypto = TestCrypto()
        prefs.edit().clear().commit()
        Config.loadJson(JSONObject().put("backend_url", "https://vpn.example.com").put("server_group", "s1s7").put("key_passphrase", "dummy-key-pass").toString())
        Config.frozen = true
    }

    @After fun done() {
        Config.frozen = false
        Config.loadJson("{}")
        CredStore.crypto = CredStore.KeystoreCrypto
        prefs.edit().clear().commit()
    }

    @Test fun applyRules() {
        assertEquals(AppSplit.Applied(true, emptySet()), AppSplit.applyTo(AppSplit.Selection.ALL, self))
        assertEquals(AppSplit.Applied(true, emptySet()),
            AppSplit.applyTo(AppSplit.Selection(AppSplit.Mode.ALL, setOf("com.a")), self))
        assertEquals(AppSplit.Applied(false, setOf("com.a", self)),
            AppSplit.applyTo(AppSplit.Selection(AppSplit.Mode.ONLY, setOf("com.a", "  ", self)), self))
        assertEquals(AppSplit.Applied(true, setOf("com.a")),
            AppSplit.applyTo(AppSplit.Selection(AppSplit.Mode.EXCEPT, setOf(" com.a ", self, "")), self))
        assertEquals(AppSplit.Applied(false, setOf("com.a")),
            AppSplit.applyTo(AppSplit.Selection(AppSplit.Mode.ONLY, setOf("com.a")), ""))
    }

    @Test fun fingerprintIgnoresOrderAndTreatsEmptyExceptAsAll() {
        val a = AppSplit.Selection(AppSplit.Mode.EXCEPT, setOf("b.pkg", "a.pkg"))
        val b = AppSplit.Selection(AppSplit.Mode.EXCEPT, setOf("a.pkg", "b.pkg"))
        assertEquals(AppSplit.fingerprint(a, self), AppSplit.fingerprint(b, self))
        assertEquals("d:", AppSplit.fingerprint(AppSplit.Selection.ALL, self))
        assertEquals("d:", AppSplit.fingerprint(AppSplit.Selection(AppSplit.Mode.EXCEPT, setOf(self)), self))
        assertEquals(
            AppSplit.fingerprint(AppSplit.Selection(AppSplit.Mode.ONLY, setOf(self, "com.a")), self),
            AppSplit.fingerprint(AppSplit.Selection(AppSplit.Mode.ONLY, setOf("com.a")), self))
        assertTrue(AppSplit.fingerprint(AppSplit.Selection(AppSplit.Mode.ONLY, emptySet()), self).startsWith("a:$self"))
    }

    @Test fun summaryCountsOtherAppsOnly() {
        assertEquals("همهٔ برنامه‌ها از تونل می‌روند.", AppSplit.summary(AppSplit.Selection.ALL, self))
        assertEquals("فقط خود ویرا‌نت از تونل می‌رود.",
            AppSplit.summary(AppSplit.Selection(AppSplit.Mode.ONLY, emptySet()), self))
        assertEquals("فقط ${Fmt.fa(2)} برنامه، به‌علاوهٔ خود ویرا‌نت، از تونل می‌روند.",
            AppSplit.summary(AppSplit.Selection(AppSplit.Mode.ONLY, setOf("com.a", "com.b", self)), self))
        assertEquals("${Fmt.fa(1)} برنامه مستقیم می‌روند و بقیه از تونل.",
            AppSplit.summary(AppSplit.Selection(AppSplit.Mode.EXCEPT, setOf("com.a", self)), self))
    }

    @Test fun prefsRoundTripDropsBlanksAndUnknownMode() {
        prefs.edit().putString("split_mode", "nope").putStringSet("split_pkgs", setOf("com.a", " ", "")).commit()
        val loaded = AppSplit.load(prefs)
        assertEquals(AppSplit.Mode.ALL, loaded.mode)
        assertEquals(setOf("com.a"), loaded.packages)
        AppSplit.save(prefs, AppSplit.Selection(AppSplit.Mode.EXCEPT, setOf("com.z", "com.z", "  ")))
        assertEquals(AppSplit.Selection(AppSplit.Mode.EXCEPT, setOf("com.z")), AppSplit.load(ctx))
        assertFalse(AppSplit.showSystem(prefs))
        AppSplit.saveShowSystem(prefs, true)
        assertTrue(AppSplit.showSystem(prefs))
    }

    @Test fun reconnectOnlyAfterADifferentAppliedChoice() {
        val all = AppSplit.Selection.ALL
        assertFalse(AppSplit.needsReconnect(prefs, all, self))
        AppSplit.markApplied(ctx, all)
        assertFalse(AppSplit.needsReconnect(prefs, all, self))
        val only = AppSplit.Selection(AppSplit.Mode.ONLY, setOf("com.a"))
        assertTrue(AppSplit.needsReconnect(prefs, only, self))
        assertFalse(AppSplit.needsReconnect(prefs, AppSplit.Selection(AppSplit.Mode.EXCEPT, setOf(self)), self))
        AppSplit.markApplied(ctx, only)
        assertFalse(AppSplit.needsReconnect(prefs, only, self))
        assertTrue(AppSplit.needsReconnect(prefs, all, self))
    }

    @Test fun shownFiltersSystemAndSearch() {
        val user = AppSplit.AppEntry("com.chrome", "کروم", system = false)
        val system = AppSplit.AppEntry("com.android.phone", "تلفن", system = true)
        val mine = AppSplit.AppEntry(self, "viranet", system = true, self = true)
        assertTrue(AppSplit.shown(user, "", false))
        assertFalse(AppSplit.shown(system, "", false))
        assertTrue(AppSplit.shown(system, "", true))
        assertTrue(AppSplit.shown(mine, "", false))
        assertTrue(AppSplit.shown(user, "chro", false))
        assertTrue(AppSplit.shown(user, "کروم", false))
        assertFalse(AppSplit.shown(user, "تلگرام", false))
        assertFalse(AppSplit.shown(system, "تلفن", false))
    }

    @Test fun uninstalledPackagesAreNotApplied() {
        val kept = AppSplit.retainInstalled(
            AppSplit.Selection(AppSplit.Mode.EXCEPT, setOf("com.gone", "com.keep", "  ")),
            setOf("com.keep", self))
        assertEquals(AppSplit.Selection(AppSplit.Mode.EXCEPT, setOf("com.keep")), kept)
        val untouched = AppSplit.retainInstalled(AppSplit.Selection(AppSplit.Mode.ONLY, setOf("com.gone")), null)
        assertEquals(setOf("com.gone"), untouched.packages)
        installPkg("com.keep")
        AppSplit.save(ctx, AppSplit.Selection(AppSplit.Mode.EXCEPT, setOf("com.gone", "com.keep")))
        val eff = AppSplit.effective(ctx)
        assertEquals(setOf("com.keep"), eff.packages)
        val p = VpnProfile("t")
        AppSplit.apply(p, eff, self)
        assertEquals(setOf("com.keep"), p.mAllowedAppsVpn)
    }

    @Test fun applyWritesProfileFieldsTheEngineReads() {
        val p = VpnProfile("t")
        AppSplit.apply(p, AppSplit.Selection(AppSplit.Mode.EXCEPT, setOf("com.maps", self)), self)
        assertTrue(p.mAllowedAppsVpnAreDisallowed)
        assertEquals(setOf("com.maps"), p.mAllowedAppsVpn)
        assertFalse(p.mAllowAppVpnBypass)
        AppSplit.apply(p, AppSplit.Selection(AppSplit.Mode.ONLY, setOf("com.maps")), self)
        assertFalse(p.mAllowedAppsVpnAreDisallowed)
        assertEquals(setOf("com.maps", self), p.mAllowedAppsVpn)
    }

    @Test fun installedListKeepsSelf() {
        val apps = AppSplit.loadApps(ctx.packageManager, ctx.packageName)
        assertTrue(apps.firstOrNull()?.self == true || apps.any { it.self })
        assertTrue(apps.all { it.self || it.packageName.isNotBlank() })
    }

    private fun idle() = shadowOf(Looper.getMainLooper()).idle()

    private fun texts(v: View, out: MutableList<String> = ArrayList()): List<String> {
        if (v is android.widget.TextView && v.visibility == View.VISIBLE) out.add(v.text.toString())
        if (v is ViewGroup) for (i in 0 until v.childCount) if (v.getChildAt(i).visibility == View.VISIBLE) texts(v.getChildAt(i), out)
        return out
    }

    private fun all(a: Activity) = texts(a.window.decorView)

    private fun byDesc(a: Activity, d: String): View {
        val l = ArrayList<View>()
        a.window.decorView.findViewsWithText(l, d, View.FIND_VIEWS_WITH_CONTENT_DESCRIPTION)
        return l.first { it.isClickable }
    }

    private fun checkboxes(v: View, out: MutableList<CheckBox> = ArrayList()): List<CheckBox> {
        if (v is CheckBox && v.visibility == View.VISIBLE) out.add(v)
        if (v is ViewGroup) for (i in 0 until v.childCount) if (v.getChildAt(i).visibility == View.VISIBLE) checkboxes(v.getChildAt(i), out)
        return out
    }

    private fun installPkg(name: String) {
        val ai = ApplicationInfo()
        ai.packageName = name
        val pi = PackageInfo()
        pi.packageName = name
        pi.applicationInfo = ai
        shadowOf(ctx.packageManager).installPackage(pi)
    }

    private fun loggedIn(): MainActivity {
        CredStore.save(ctx, "user1", "p")
        prefs.edit().putString("cache", JSONObject().put("group", "s1s7").put("status", "فعال").toString()).commit()
        return Robolectric.buildActivity(MainActivity::class.java).setup().get().also { idle() }
    }

    @Test fun appsScreenDropsUninstalledPackagesFromTheSavedSet() {
        installPkg("com.keep")
        val a = loggedIn()
        AppSplit.save(a, AppSplit.Selection(AppSplit.Mode.EXCEPT, setOf("com.gone", "com.keep")))
        byDesc(a, AppSplit.TITLE).performClick()
        idle()
        assertEquals(setOf("com.keep"), AppSplit.load(a).packages)
        assertEquals(AppSplit.Mode.EXCEPT, AppSplit.load(a).mode)
    }

    @Test fun homeOpensAppsAndPersistsMode() {
        val a = loggedIn()
        assertTrue(all(a).contains(AppSplit.TITLE))
        assertTrue(all(a).contains("همهٔ برنامه‌ها از تونل می‌روند."))
        byDesc(a, AppSplit.TITLE).performClick()
        idle()
        assertEquals("apps", a.screen)
        assertTrue(all(a).contains(AppSplit.MODE_ALL))
        assertTrue(all(a).contains(AppSplit.MODE_ONLY))
        assertTrue(all(a).contains(AppSplit.MODE_EXCEPT))
        assertTrue(all(a).contains(AppSplit.SELF_REASON))
        val selfBox = checkboxes(a.window.decorView).first { !it.isEnabled }
        assertTrue(selfBox.isChecked)
        byDesc(a, AppSplit.MODE_ONLY).performClick()
        idle()
        assertEquals(AppSplit.Mode.ONLY, AppSplit.load(a).mode)
        assertTrue(all(a).contains(AppSplit.listHint(AppSplit.Mode.ONLY)))
        byDesc(a, AppSplit.MODE_EXCEPT).performClick()
        idle()
        assertFalse("self cannot be marked for bypass", selfBox.isChecked)
        byDesc(a, AppSplit.SHOW_SYSTEM).performClick()
        idle()
        assertTrue(AppSplit.showSystem(prefs))
        val pick = checkboxes(a.window.decorView).firstOrNull {
            it.isEnabled && it.contentDescription?.startsWith("انتخاب ") == true
        }
        if (pick != null) {
            pick.performClick()
            idle()
            assertTrue(AppSplit.load(a).packages.isNotEmpty())
        }
        val search = ArrayList<View>()
        a.window.decorView.findViewsWithText(search, AppSplit.SEARCH_DESC, View.FIND_VIEWS_WITH_CONTENT_DESCRIPTION)
        (search.filterIsInstance<EditText>().first()).setText("zzz-no-such-app")
        idle()
        assertTrue(all(a).contains(AppSplit.EMPTY_SEARCH))
        byDesc(a, "بازگشت").performClick()
        idle()
        assertEquals("home", a.screen)
        assertTrue(all(a).contains(AppSplit.summary(AppSplit.load(a), a.packageName)))
    }

    @Test fun connectedEditAsksForReconnect() {
        installPkg("com.example.browser")
        val a = loggedIn()
        AppSplit.markApplied(a, AppSplit.Selection.ALL)
        AppSplit.save(a, AppSplit.Selection(AppSplit.Mode.ONLY, setOf("com.example.browser")))
        a.previewHome(MainActivity.Phase.CONNECTED)
        idle()
        assertTrue(all(a).contains(AppSplit.RECONNECT_HINT))
        assertTrue(all(a).contains("فقط ${Fmt.fa(1)} برنامه، به‌علاوهٔ خود ویرا‌نت، از تونل می‌روند."))
        byDesc(a, AppSplit.TITLE).performClick()
        idle()
        assertTrue(all(a).contains(AppSplit.RECONNECT_ACTION))
        ShadowVpnService.setPrepareResult(null)
        byDesc(a, AppSplit.RECONNECT_BUTTON_DESC).performClick()
        idle()
        assertEquals(MainActivity.Phase.CONNECTING, a.phase)
        assertEquals("home", a.screen)
        assertFalse(AppSplit.needsReconnect(prefs, AppSplit.effective(a), a.packageName))
        assertFalse(all(a).contains(AppSplit.RECONNECT_HINT))
        assertFalse(all(a).contains(AppSplit.RECONNECT_ACTION))
    }
}
