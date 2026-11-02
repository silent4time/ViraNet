package ir.viravpn

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.core.content.FileProvider
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest

/** In-app update: the backend publishes the APK (GitHub token never in the app). */
object Updater {
    data class Info(val code: Long, val name: String, val notes: String, val url: String, val sha256: String)
    private const val TTL = 6 * 3600 * 1000L

    fun currentCode(c: Context): Long { val p = c.packageManager.getPackageInfo(c.packageName, 0)
        return if (Build.VERSION.SDK_INT >= 28) p.longVersionCode else @Suppress("DEPRECATION") p.versionCode.toLong() }
    fun currentName(c: Context): String = c.packageManager.getPackageInfo(c.packageName, 0).versionName ?: ""

    /** Returns update info if the backend has a newer versionCode; cached 6h unless force. */
    fun check(c: Context, force: Boolean = false): Info? {
        val sp = c.getSharedPreferences("vira", 0)
        var txt = sp.getString("upd_json", null)
        if (force || txt == null || System.currentTimeMillis() - sp.getLong("upd_at", 0) > TTL) {
            txt = try { val h = URL(Config.backendUrl + "/app/version").openConnection() as HttpURLConnection
                h.connectTimeout = 15000; h.readTimeout = 20000
                if (h.responseCode != 200) return null; h.inputStream.bufferedReader().readText() } catch (e: Exception) { if (force) throw e; return null }
            sp.edit().putString("upd_json", txt).putLong("upd_at", System.currentTimeMillis()).apply()
        }
        val j = JSONObject(txt!!)
        val i = Info(j.optLong("version_code"), j.optString("version_name"), j.optString("notes"),
            j.optString("url").let { if (it.startsWith("http")) it else Config.backendUrl + it }, j.optString("sha256"))
        return if (i.code > currentCode(c)) i else null
    }

    fun notify(c: Context, u: Info) {
        val sp = c.getSharedPreferences("vira", 0)
        if (sp.getLong("upd_notified", 0) == u.code) return
        val nm = c.getSystemService(NotificationManager::class.java)
        if (Build.VERSION.SDK_INT >= 26) nm.createNotificationChannel(NotificationChannel("vira_update", "به‌روزرسانی", NotificationManager.IMPORTANCE_DEFAULT))
        val pi = PendingIntent.getActivity(c, 7, Intent(c, MainActivity::class.java).putExtra("vira_about", true)
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val b = (if (Build.VERSION.SDK_INT >= 26) android.app.Notification.Builder(c, "vira_update") else @Suppress("DEPRECATION") android.app.Notification.Builder(c))
            .setSmallIcon(android.R.drawable.stat_sys_download_done).setContentTitle("نسخه جدید " + u.name)
            .setContentText("برای به‌روزرسانی بزنید").setContentIntent(pi).setAutoCancel(true)
        try { nm.notify(4711, b.build()) } catch (_: SecurityException) {}
        sp.edit().putLong("upd_notified", u.code).apply()
    }

    fun downloadAndInstall(c: Context, u: Info) {
        if (Build.VERSION.SDK_INT >= 26 && !c.packageManager.canRequestPackageInstalls()) {
            c.startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + c.packageName)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            throw Exception("اجازه نصب از این برنامه را بدهید و دوباره «به‌روزرسانی» را بزنید")
        }
        val dir = File(c.cacheDir, "updates").apply { mkdirs() }; val f = File(dir, "update.apk")
        val h = URL(u.url).openConnection() as HttpURLConnection; h.connectTimeout = 15000; h.readTimeout = 60000
        if (h.responseCode != 200) throw Exception("دانلود ناموفق بود (${h.responseCode})")
        val md = MessageDigest.getInstance("SHA-256")
        h.inputStream.use { i -> f.outputStream().use { o -> val buf = ByteArray(65536)
            while (true) { val n = i.read(buf); if (n < 0) break; md.update(buf, 0, n); o.write(buf, 0, n) } } }
        val got = md.digest().joinToString("") { "%02x".format(it) }
        if (u.sha256.isNotBlank() && !got.equals(u.sha256, true)) { f.delete(); throw Exception("فایل دانلودشده سالم نیست (checksum)") }
        val uri = FileProvider.getUriForFile(c, c.packageName + ".viraupdate", f)
        c.startActivity(Intent(Intent.ACTION_VIEW).setDataAndType(uri, "application/vnd.android.package-archive")
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK))
    }
}
