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
        app.getSharedPreferences("vira", Context.MODE_PRIVATE).edit().putString("user", "ali.rezaei").putString("pass", "x")
            .putString("cache", Login.offlineAccount().toString()).commit()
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

    private fun View.findViewsWithTextList(t: String): Boolean {
        val l = ArrayList<View>(); findViewsWithText(l, t, View.FIND_VIEWS_WITH_TEXT); return l.isNotEmpty()
    }
}
