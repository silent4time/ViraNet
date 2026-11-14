package ir.viranet

import android.app.Activity
import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.os.Looper
import android.view.View
import android.view.ViewGroup
import android.widget.EditText
import android.widget.ScrollView
import androidx.test.core.app.ApplicationProvider
import ir.viranet.ConnectText.Fail
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config as RConfig
import org.robolectric.annotation.GraphicsMode
import java.io.File
import org.json.JSONObject

/**
 * Layout captures (Robolectric native rendering, not a real device) of the redesigned screens.
 * Written to build/viranet-shots/; nothing is drawn from a VPN session, states are injected via previewHome().
 */
@RunWith(RobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@RConfig(sdk = [34], qualifiers = "w393dp-h852dp-xhdpi")
class LayoutCaptureTest {
    private val app: Context = ApplicationProvider.getApplicationContext()
    private val out = File("build/viranet-shots").apply { mkdirs() }

    @Before fun clean() { app.getSharedPreferences("vira", Context.MODE_PRIVATE).edit().clear().commit() }

    private fun idle() = shadowOf(Looper.getMainLooper()).idle()

    private fun save(bmp: Bitmap, name: String) {
        File(out, "$name.png").outputStream().use { bmp.compress(Bitmap.CompressFormat.PNG, 100, it) }
    }

    /** Phone-sized frame (what is visible without scrolling) and the full scroll length. */
    private fun capture(a: Activity, name: String) {
        idle()
        val dm = a.resources.displayMetrics
        val w = dm.widthPixels; val h = dm.heightPixels
        val root = a.findViewById<ViewGroup>(android.R.id.content).getChildAt(0)
        root.measure(View.MeasureSpec.makeMeasureSpec(w, View.MeasureSpec.EXACTLY), View.MeasureSpec.makeMeasureSpec(h, View.MeasureSpec.EXACTLY))
        root.layout(0, 0, w, h)
        val screen = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        root.draw(Canvas(screen)); save(screen, "$name-screen")
        val inner = (root as? ScrollView)?.getChildAt(0) ?: return
        inner.measure(View.MeasureSpec.makeMeasureSpec(w, View.MeasureSpec.EXACTLY), View.MeasureSpec.makeMeasureSpec(0, View.MeasureSpec.UNSPECIFIED))
        val fh = maxOf(inner.measuredHeight, h)
        inner.layout(0, 0, w, fh)
        val full = Bitmap.createBitmap(w, fh, Bitmap.Config.ARGB_8888)
        val c = Canvas(full); c.drawColor(Palette.paper); inner.draw(c); save(full, "$name-full")
    }

    private fun home(): MainActivity {
        CredStore.crypto = TestCrypto(); CredStore.save(app, "ali.rezaei", "x")
        app.getSharedPreferences("vira", Context.MODE_PRIVATE).edit()
            .putString("cache", JSONObject().put("username", "ali.rezaei").put("group", "s1s7").put("status", "فعال").put("expire_at_jalali", "1405/09/30").toString()).commit()
        return Robolectric.buildActivity(MainActivity::class.java).setup().get().also { idle() }
    }

    @Test fun login() {
        val a = Robolectric.buildActivity(MainActivity::class.java).setup().get()
        capture(a, "01-login")
        val l = ArrayList<View>(); a.window.decorView.findViewsWithText(l, "نام کاربری", View.FIND_VIEWS_WITH_CONTENT_DESCRIPTION)
        l.filterIsInstance<EditText>().first().setText("ali.rezaei")
        l.clear(); a.window.decorView.findViewsWithText(l, "رمز عبور", View.FIND_VIEWS_WITH_CONTENT_DESCRIPTION)
        l.filterIsInstance<EditText>().first().setText("secret-pass")
        a.showLogin("نام کاربری یا رمز عبور اشتباه است.")
        capture(a, "02-login-error")
        assertTrue(File(out, "01-login-screen.png").length() > 10_000)
    }

    @Test fun homeStates() {
        val a = home()
        a.previewHome(MainActivity.Phase.IDLE); capture(a, "03-home-idle")
        a.previewHome(MainActivity.Phase.CONNECTING, progress = "AUTH"); capture(a, "04-home-connecting")
        a.previewHome(MainActivity.Phase.CONNECTED, down = 2.4 * 1024 * 1024, up = 310.0 * 1024,
            tin = 486L * 1024 * 1024, tout = 37L * 1024 * 1024, ip = "10.8.0.6"); capture(a, "05-home-connected")
        a.previewHome(MainActivity.Phase.FAILED, Fail.HANDSHAKE,
            "TLS Error: TLS key negotiation failed to occur within 60 seconds (check your network connectivity)")
        capture(a, "06-home-failed-handshake")
        a.previewHome(MainActivity.Phase.FAILED, Fail.PERMISSION); capture(a, "07-home-failed-permission")
        assertTrue(File(out, "05-home-connected-screen.png").length() > 10_000)
    }

    @Test fun purchaseWithoutBackend() {
        val a = home()
        a.showBuy("renew")
        val end = System.currentTimeMillis() + 10_000
        while (System.currentTimeMillis() < end) { idle(); if (a.window.decorView.findViewsWithTextList(ApiError.MSG_NOT_CONFIGURED)) break; Thread.sleep(20) }
        capture(a, "08-renew-not-configured")
        a.showAbout(); capture(a, "09-about")
    }

    @Test fun persistentLogin() {
        val a = home()
        a.previewHome(MainActivity.Phase.IDLE); capture(a, "10-home-saved-login")
        a.confirmLogout(); idle()
        val d = org.robolectric.shadows.ShadowDialog.getLatestDialog()
        val dm = a.resources.displayMetrics
        val v = d.window!!.decorView
        v.measure(View.MeasureSpec.makeMeasureSpec((dm.widthPixels * 0.88).toInt(), View.MeasureSpec.EXACTLY), View.MeasureSpec.makeMeasureSpec(0, View.MeasureSpec.UNSPECIFIED))
        v.layout(0, 0, v.measuredWidth, v.measuredHeight)
        val bmp = Bitmap.createBitmap(dm.widthPixels, dm.heightPixels, Bitmap.Config.ARGB_8888)
        val c = Canvas(bmp)
        val root = a.findViewById<ViewGroup>(android.R.id.content).getChildAt(0)
        root.draw(c); c.drawColor(0x99000000.toInt())
        c.save(); c.translate(((dm.widthPixels - v.measuredWidth) / 2).toFloat(), ((dm.heightPixels - v.measuredHeight) / 2).toFloat()); v.draw(c); c.restore()
        save(bmp, "11-logout-confirm")
        d.dismiss()
        app.getSharedPreferences("vira", Context.MODE_PRIVATE).edit().putString("acct_rejected", Login.MSG_WRONG).commit()
        a.previewHome(MainActivity.Phase.IDLE); capture(a, "12-home-account-rejected")
    }

    /** 0.5.0 unified app: the same APK shows only the servers of the logged-in account. */
    private fun unifiedHome(pid: String, group: String): MainActivity {
        CredStore.crypto = TestCrypto(); CredStore.save(app, "ali.rezaei", "x", group)
        app.getSharedPreferences("vira", Context.MODE_PRIVATE).edit()
            .putString("cache", JSONObject().put("username", "ali.rezaei").put("product_id", pid).put("group", group)
                .put("account_group", group).put("account_product_id", pid).put("status", "فعال")
                .put("expire_at_jalali", "1405/09/30").put("remaining_days", 16).toString()).commit()
        return Robolectric.buildActivity(MainActivity::class.java).setup().get().also { idle() }
    }

    @Test fun unified050() {
        assertTrue("debug template is unified", ir.viranet.Config.unified)
        val mr = unifiedHome("19", "mr"); mr.previewHome(MainActivity.Phase.IDLE); capture(mr, "20-unified-mr-2-servers")
        mr.finish(); app.getSharedPreferences("vira", Context.MODE_PRIVATE).edit().clear().commit()
        val s = unifiedHome("11", "s1s7"); s.previewHome(MainActivity.Phase.IDLE); capture(s, "21-unified-s1s7-7-servers")
        s.finish(); app.getSharedPreferences("vira", Context.MODE_PRIVATE).edit().clear().commit(); CredStore.clear(app)
        val a = Robolectric.buildActivity(MainActivity::class.java).setup().get()
        val l = ArrayList<View>(); a.window.decorView.findViewsWithText(l, "نام کاربری", View.FIND_VIEWS_WITH_CONTENT_DESCRIPTION)
        l.filterIsInstance<EditText>().first().setText("wg.user")
        a.showLogin(Login.MSG_WIREGUARD, prefillUser = "wg.user")
        capture(a, "22-unified-wireguard-refused")
        assertTrue(a.window.decorView.findViewsWithTextList(Login.MSG_WIREGUARD))
    }

    private fun View.findViewsWithTextList(t: String): Boolean {
        val l = ArrayList<View>(); findViewsWithText(l, t, View.FIND_VIEWS_WITH_TEXT); return l.isNotEmpty()
    }
}
