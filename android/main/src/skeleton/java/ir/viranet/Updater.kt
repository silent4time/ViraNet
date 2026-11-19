package ir.viranet

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.core.content.FileProvider
import de.blinkt.openvpn.R
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest

/** In-app update for viranet. The GitHub token is never in the app; downloads stay on the configured backend. */
object Updater {
    data class Info(val code: Long, val name: String, val notes: String, val url: String, val sha256: String)
    private const val TTL = 6 * 3600 * 1000L
    private const val MAX_APK = 100L * 1024 * 1024
    private const val MAX_META = 64 * 1024
    /** «بعداً» hides this version's notice until the next day, then the next check may show it again. */
    internal const val SNOOZE_MS = 24L * 3600 * 1000
    internal const val NOTIFY_ID = 4711
    internal const val EXTRA_CODE = "code"
    internal const val ACTION_LATER = "ir.viravpn.app.UPDATE_LATER"

    /**
     * True only while this exact versionCode is inside its snooze window.
     * A stored `upd_notified` value does not count: that used to hide the version forever.
     */
    internal fun snoozed(now: Long, version: Long, snoozeCode: Long, snoozeUntil: Long): Boolean =
        version > 0 && snoozeCode == version && now < snoozeUntil

    fun currentCode(c: Context): Long { val p = c.packageManager.getPackageInfo(c.packageName, 0)
        return if (Build.VERSION.SDK_INT >= 28) p.longVersionCode else @Suppress("DEPRECATION") p.versionCode.toLong() }
    fun currentName(c: Context): String = c.packageManager.getPackageInfo(c.packageName, 0).versionName ?: ""

    /** Returns update info if the backend has a newer versionCode; cached 6h unless force. */
    fun check(c: Context, force: Boolean = false): Info? {
        val sp = c.getSharedPreferences("vira", 0)
        var txt = sp.getString("upd_json", null)
        if (force || txt == null || System.currentTimeMillis() - sp.getLong("upd_at", 0) > TTL) {
            txt = try { readVersion() } catch (e: Exception) { if (force) throw e; return null }
            sp.edit().putString("upd_json", txt).putLong("upd_at", System.currentTimeMillis()).apply()
        }
        val j = try { JSONObject(txt!!) } catch (e: Exception) {
            sp.edit().remove("upd_json").remove("upd_at").apply()
            if (force) throw Exception("پاسخ نسخه نامعتبر است")
            return null
        }
        val i = Info(j.optLong("version_code"), j.optString("version_name"), j.optString("notes"),
            j.optString("url"), j.optString("sha256"))
        return if (i.code > currentCode(c)) i else null
    }

    fun notify(c: Context, u: Info, now: Long = System.currentTimeMillis()) {
        val sp = c.getSharedPreferences("vira", 0)
        if (snoozed(now, u.code, sp.getLong("upd_snooze_code", 0), sp.getLong("upd_snooze_until", 0))) return
        if (Build.VERSION.SDK_INT >= 33 &&
            c.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) return
        val nm = c.getSystemService(NotificationManager::class.java)
        if (Build.VERSION.SDK_INT >= 26) nm.createNotificationChannel(NotificationChannel("vira_update", "به‌روزرسانی", NotificationManager.IMPORTANCE_DEFAULT))
        val flags = PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        val open = PendingIntent.getActivity(c, 7, Intent(c, MainActivity::class.java).putExtra("vira_about", true)
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_NEW_TASK), flags)
        val update = PendingIntent.getActivity(c, 8, Intent(c, MainActivity::class.java).putExtra("vira_update", true)
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_NEW_TASK), flags)
        val later = PendingIntent.getBroadcast(c, 9, Intent(c, UpdateSnoozeReceiver::class.java)
            .setAction(ACTION_LATER).putExtra(EXTRA_CODE, u.code), flags)
        val b = (if (Build.VERSION.SDK_INT >= 26) android.app.Notification.Builder(c, "vira_update") else @Suppress("DEPRECATION") android.app.Notification.Builder(c))
            .setSmallIcon(R.drawable.ic_stat_vpn).setContentTitle("نسخه جدید " + u.name)
            .setContentText("برای به‌روزرسانی بزنید").setContentIntent(open).setAutoCancel(true)
            .addAction(0, "به‌روزرسانی", update).addAction(0, "بعداً", later)
        try { nm.notify(NOTIFY_ID, b.build()) } catch (_: SecurityException) { return }
        // Shown once per day for this version. «بعداً» dismisses it and keeps the same window.
        // After the window, the next check may post it again. upd_notified is not a permanent block.
        sp.edit().putLong("upd_snooze_code", u.code).putLong("upd_snooze_until", now + SNOOZE_MS).remove("upd_notified").apply()
    }

    /** «بعداً»: drop the notice and hide this versionCode until [SNOOZE_MS] has passed. */
    fun snooze(c: Context, code: Long, now: Long = System.currentTimeMillis()) {
        c.getSharedPreferences("vira", 0).edit()
            .putLong("upd_snooze_code", code).putLong("upd_snooze_until", now + SNOOZE_MS).remove("upd_notified").apply()
        try { c.getSystemService(NotificationManager::class.java).cancel(NOTIFY_ID) } catch (_: Exception) {}
    }

    fun downloadAndInstall(c: Context, u: Info, onProgress: (done: Long, total: Long) -> Unit = { _, _ -> }) {
        if (Build.VERSION.SDK_INT >= 26 && !c.packageManager.canRequestPackageInstalls()) {
            c.startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + c.packageName)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            throw Exception("اجازه نصب از این برنامه را بدهید و دوباره «به‌روزرسانی» را بزنید")
        }
        if (!u.sha256.matches(Regex("^[0-9a-fA-F]{64}$"))) throw Exception("اطلاعات به‌روزرسانی ناقص است")
        val dir = File(c.cacheDir, "updates").apply { mkdirs() }
        val f = File(dir, "update.apk")
        var conn: HttpURLConnection? = null
        try {
            var current = safeUrl(u.url, "/download/")
            var redirects = 0
            while (true) {
                val h = current.openConnection() as HttpURLConnection
                conn = h
                h.instanceFollowRedirects = false
                h.connectTimeout = 15000
                h.readTimeout = 60000
                h.setRequestProperty("Accept", "application/vnd.android.package-archive")
                val code = h.responseCode
                if (code in 300..399) {
                    val loc = h.getHeaderField("Location") ?: throw Exception("دانلود ناموفق بود")
                    h.disconnect()
                    if (++redirects > 3) throw Exception("دانلود ناموفق بود")
                    current = safeUrl(resolve(current, loc), "/download/")
                    continue
                }
                if (code != 200) throw Exception("دانلود ناموفق بود ($code)")
                val md = MessageDigest.getInstance("SHA-256")
                var total = 0L
                val length = h.contentLengthLong
                var reported = 0L
                onProgress(0, length)
                h.inputStream.use { i -> f.outputStream().use { o ->
                    val buf = ByteArray(65536)
                    while (true) {
                        val n = i.read(buf)
                        if (n < 0) break
                        total += n
                        if (total > MAX_APK) throw Exception("فایل به‌روزرسانی بیش از حد بزرگ است")
                        md.update(buf, 0, n)
                        o.write(buf, 0, n)
                        if (total - reported >= 256 * 1024) {
                            reported = total
                            onProgress(total, length)
                        }
                    }
                } }
                onProgress(total, if (length > 0) length else total)
                val got = md.digest().joinToString("") { "%02x".format(it) }
                if (!got.equals(u.sha256, true)) throw Exception("فایل دانلودشده سالم نیست (checksum)")
                break
            }
        } catch (e: Exception) {
            f.delete()
            throw e
        } finally { conn?.disconnect() }
        val uri = FileProvider.getUriForFile(c, c.packageName + ".viraupdate", f)
        c.startActivity(Intent(Intent.ACTION_VIEW).setDataAndType(uri, "application/vnd.android.package-archive")
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK))
    }

    private fun readVersion(): String {
        var current = safeUrl("/app/version", "/app/version")
        var conn: HttpURLConnection? = null
        var redirects = 0
        try {
            while (true) {
                val h = current.openConnection() as HttpURLConnection
                conn = h
                h.instanceFollowRedirects = false
                h.connectTimeout = 15000
                h.readTimeout = 20000
                h.setRequestProperty("Accept", "application/json")
                val code = h.responseCode
                if (code in 300..399) {
                    val loc = h.getHeaderField("Location") ?: throw Exception("بررسی نسخه ناموفق بود")
                    h.disconnect()
                    if (++redirects > 2) throw Exception("بررسی نسخه ناموفق بود")
                    current = safeUrl(resolve(current, loc), "/app/version")
                    continue
                }
                if (code != 200) throw Exception("بررسی نسخه ناموفق بود ($code)")
                val out = java.io.ByteArrayOutputStream()
                h.inputStream.use { i ->
                    val buf = ByteArray(4096)
                    while (out.size() <= MAX_META) {
                        val n = i.read(buf)
                        if (n < 0) break
                        if (out.size() + n > MAX_META) throw Exception("پاسخ نسخه بیش از حد بزرگ است")
                        out.write(buf, 0, n)
                    }
                }
                return out.toString(Charsets.UTF_8.name())
            }
        } finally { conn?.disconnect() }
    }

    /** Same host as the baked-in backend. http may upgrade to https; the reverse is rejected. */
    private fun safeUrl(raw: String, pathNeed: String): URL {
        val base = URL(Config.backendUrl.trimEnd('/') + "/")
        val abs = if (raw.startsWith("https://") || raw.startsWith("http://")) URL(raw) else URL(base, raw)
        if (abs.userInfo != null) throw Exception("آدرس دانلود نامعتبر است")
        val upgrade = base.protocol == "http" && abs.protocol == "https"
        if (!abs.host.equals(base.host, true) || !(abs.protocol.equals(base.protocol, true) || upgrade))
            throw Exception("آدرس دانلود نامعتبر است")
        val port = if (abs.port == -1) abs.defaultPort else abs.port
        val bport = if (base.port == -1) base.defaultPort else base.port
        if (port != bport && !(upgrade && port == 443)) throw Exception("آدرس دانلود نامعتبر است")
        val path = abs.path ?: ""
        val low = path.lowercase()
        if (pathNeed == "/app/version") {
            val basePath = base.path.trimEnd('/')
            if (path.trimEnd('/') != basePath + "/app/version") throw Exception("آدرس دانلود نامعتبر است")
        } else if (!path.startsWith(base.path.trimEnd('/') + "/download/")) {
            throw Exception("آدرس دانلود نامعتبر است")
        }
        if (low.contains("..") || low.contains("%2e") || low.contains("\\") || low.contains("%5c"))
            throw Exception("آدرس دانلود نامعتبر است")
        return abs
    }

    private fun resolve(base: URL, loc: String): String {
        return if (loc.startsWith("https://") || loc.startsWith("http://") || loc.startsWith("/")) loc else URL(base, loc).toString()
    }
}
