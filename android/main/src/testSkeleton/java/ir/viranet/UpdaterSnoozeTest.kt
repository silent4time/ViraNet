package ir.viranet

import android.Manifest
import android.app.Application
import android.app.NotificationManager
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import androidx.test.core.app.ApplicationProvider
import de.blinkt.openvpn.R
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config as RConfig

@RunWith(RobolectricTestRunner::class)
@RConfig(sdk = [34])
class UpdaterSnoozeTest {
    private val app: Application = ApplicationProvider.getApplicationContext()
    private val prefs get() = app.getSharedPreferences("vira", Context.MODE_PRIVATE)
    private val info = Updater.Info(700, "0.7.0", "", "/download/latest.apk", "ab".repeat(32))

    @Before fun clean() { prefs.edit().clear().commit(); shadowOf(app).denyPermissions(Manifest.permission.POST_NOTIFICATIONS) }

    @Test fun snoozeHidesOnlyThatVersionUntilTheWindowEnds() {
        val t0 = 1_700_000_000_000L
        assertFalse(Updater.snoozed(t0, 700, 0, 0))
        assertFalse("a different version is not hidden", Updater.snoozed(t0, 701, 700, t0 + Updater.SNOOZE_MS))
        assertTrue(Updater.snoozed(t0 + Updater.SNOOZE_MS - 1, 700, 700, t0 + Updater.SNOOZE_MS))
        assertFalse("the window is open again at the deadline", Updater.snoozed(t0 + Updater.SNOOZE_MS, 700, 700, t0 + Updater.SNOOZE_MS))
        assertEquals(Updater.SNOOZE_MS, 24L * 3600 * 1000)
    }

    @Test fun legacyPermanentFlagDoesNotBlockTheNotice() {
        prefs.edit().putLong("upd_notified", 700).commit()
        shadowOf(app).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        Updater.notify(app, info)
        val n = nm().getNotification(Updater.NOTIFY_ID)
        assertNotNull(n)
        assertFalse(prefs.contains("upd_notified"))
    }

    @Test fun laterDismissesAndTheSameVersionWaitsADay() {
        shadowOf(app).grantPermissions(Manifest.permission.POST_NOTIFICATIONS)
        Updater.notify(app, info)
        val n = nm().getNotification(Updater.NOTIFY_ID)!!
        assertEquals(R.drawable.ic_stat_vpn, n.smallIcon.resId)
        assertEquals(listOf("به‌روزرسانی", "بعداً"), n.actions.map { it.title.toString() })
        UpdateSnoozeReceiver().onReceive(app, Intent(app, UpdateSnoozeReceiver::class.java)
            .setAction(Updater.ACTION_LATER).putExtra(Updater.EXTRA_CODE, info.code))
        assertNull(nm().getNotification(Updater.NOTIFY_ID))
        Updater.notify(app, info)
        assertNull("still inside the snooze", nm().getNotification(Updater.NOTIFY_ID))
        prefs.edit().putLong("upd_snooze_until", System.currentTimeMillis() - 1).commit()
        Updater.notify(app, info)
        assertNotNull("the next check after the window may show it again", nm().getNotification(Updater.NOTIFY_ID))
    }

    @Test fun missingNotificationPermissionDoesNotThrowOrSnooze() {
        Updater.notify(app, info)
        assertNull(nm().getNotification(Updater.NOTIFY_ID))
        assertEquals(0L, prefs.getLong("upd_snooze_until", 0))
    }

    @Test fun laterReceiverIsNotExported() {
        val info = app.packageManager.getReceiverInfo(ComponentName(app, UpdateSnoozeReceiver::class.java), 0)
        assertFalse(info.exported)
    }

    private fun nm() = shadowOf(app.getSystemService(NotificationManager::class.java))
}
