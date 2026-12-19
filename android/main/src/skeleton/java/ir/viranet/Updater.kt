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
import java.io.FileInputStream
import java.io.FileOutputStream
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

    /** Admin «توضیح به‌روزرسانی». Empty when the panel left it blank, so the about page can hide the field. */
    fun releaseNotes(): String {
        val txt = try { readVersion() } catch (_: Exception) { return "" }
        return try { JSONObject(txt).optString("notes").trim() } catch (_: Exception) { "" }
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

    /** Drops a saved file once its version (or a newer one) is installed. */
    fun discardInstalled(c: Context) {
        val s = readSaved(c) ?: return
        if (currentCode(c) >= s.code) clearFile(c)
    }

    /** True when the whole file for [u] is on disk and its SHA-256 matches. */
    fun ready(c: Context, u: Info): Boolean {
        val s = readSaved(c) ?: return false
        val f = apkFile(c)
        return s.complete && s.code == u.code && s.sha.equals(u.sha256, true) &&
            f.isFile && f.length() > 0 && sha256(f).equals(u.sha256, true)
    }

    /** True when part of the file for [u] is saved and the next download can continue from it. */
    fun hasPartial(c: Context, u: Info): Boolean {
        val s = readSaved(c) ?: return false
        val f = apkFile(c)
        return !s.complete && s.code == u.code && s.sha.equals(u.sha256, true) && f.isFile && f.length() > 0
    }

    fun partialBytes(c: Context, u: Info): Long = if (hasPartial(c, u)) apkFile(c).length() else 0L

    /**
     * Downloads the update into the cache. A cut download is kept and continued with an HTTP Range
     * request next time; it is checked against the SHA-256 before it counts as ready.
     * This only downloads. The screen starts [install] itself when the file is complete.
     */
    fun download(c: Context, u: Info, onProgress: (done: Long, total: Long) -> Unit = { _, _ -> }) {
        if (!u.sha256.matches(SHA_RE)) throw Exception("اطلاعات به‌روزرسانی ناقص است")
        val f = apkFile(c)
        val saved = readSaved(c)
        var start = 0L
        if (saved != null && saved.code == u.code && saved.sha.equals(u.sha256, true) && f.isFile) {
            if (saved.complete && sha256(f).equals(u.sha256, true)) { onProgress(f.length(), f.length()); return }
            if (saved.complete) f.delete()
            start = if (f.isFile) f.length().coerceAtLeast(0) else 0L
            if (start > MAX_APK) { f.delete(); start = 0L }
        } else {
            clearFile(c)
        }
        writeMeta(c, u.code, u.sha256, false)
        var attempt = 0
        while (attempt < 2) {
            attempt++
            val resume = start > 0
            var conn: HttpURLConnection? = null
            try {
                var current = safeUrl(u.url, "/download/")
                var redirects = 0
                var h: HttpURLConnection
                while (true) {
                    h = current.openConnection() as HttpURLConnection
                    conn = h
                    h.instanceFollowRedirects = false
                    h.connectTimeout = 15000
                    h.readTimeout = 60000
                    h.setRequestProperty("Accept", "application/vnd.android.package-archive")
                    if (resume) h.setRequestProperty("Range", "bytes=$start-")
                    val code = h.responseCode
                    if (code !in 300..399) break
                    val loc = h.getHeaderField("Location") ?: throw Exception("دانلود ناموفق بود")
                    h.disconnect()
                    if (++redirects > 3) throw Exception("دانلود ناموفق بود")
                    current = safeUrl(resolve(current, loc), "/download/")
                }
                val code = h.responseCode
                if (code == 416) {
                    // The server says the saved part already covers the whole file.
                    h.disconnect()
                    if (f.isFile && sha256(f).equals(u.sha256, true)) {
                        writeMeta(c, u.code, u.sha256, true)
                        onProgress(f.length(), f.length())
                        return
                    }
                    f.delete()
                    if (attempt >= 2) throw Exception("دانلود ناقص ماند؛ دوباره تلاش کنید")
                    start = 0L
                    continue
                }
                if (code != 200 && code != 206) throw Exception("دانلود ناموفق بود ($code)")
                val range = contentRange(h)
                val append = code == 206 && resume && range != null && range.start == start
                if (code == 206 && !append) {
                    // A partial answer that does not start where our file ends: start over.
                    h.disconnect()
                    f.delete()
                    if (attempt >= 2) throw Exception("دانلود ناموفق بود")
                    start = 0L
                    continue
                }
                var done = if (append) start else 0L
                val total = when {
                    range != null && range.total > 0 -> range.total
                    !append && h.contentLengthLong > 0 -> h.contentLengthLong
                    else -> -1L
                }
                if (!append && f.exists()) f.delete()
                var reported = done
                onProgress(done, total)
                h.inputStream.use { i -> FileOutputStream(f, append).use { o ->
                    val buf = ByteArray(65536)
                    while (true) {
                        val n = i.read(buf)
                        if (n < 0) break
                        done += n
                        if (done > MAX_APK) throw Exception(MSG_TOO_BIG)
                        o.write(buf, 0, n)
                        if (done - reported >= 256 * 1024) {
                            reported = done
                            onProgress(done, total)
                        }
                    }
                } }
                onProgress(done, if (total > 0) total else done)
                if (!sha256(f).equals(u.sha256, true)) throw Exception(MSG_BAD_FILE)
                writeMeta(c, u.code, u.sha256, true)
                return
            } catch (e: Exception) {
                // A broken or oversized file is thrown away; a cut connection keeps the part for «ادامه دانلود».
                if (e.message == MSG_BAD_FILE || e.message == MSG_TOO_BIG) clearFile(c)
                throw e
            } finally { conn?.disconnect() }
        }
    }

    /** Opens the system installer for a file that [ready] has confirmed. */
    fun install(c: Context, u: Info) {
        if (!ready(c, u)) throw Exception("فایل نصب آماده نیست")
        if (Build.VERSION.SDK_INT >= 26 && !c.packageManager.canRequestPackageInstalls()) {
            c.startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + c.packageName)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            throw Exception("اجازه نصب از این برنامه را بدهید و دوباره «نصب» را بزنید")
        }
        val uri = FileProvider.getUriForFile(c, c.packageName + ".viraupdate", apkFile(c))
        c.startActivity(Intent(Intent.ACTION_VIEW).setDataAndType(uri, "application/vnd.android.package-archive")
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK))
    }

    private const val MSG_BAD_FILE = "فایل دانلودشده سالم نیست"
    private const val MSG_TOO_BIG = "فایل به‌روزرسانی بیش از حد بزرگ است"
    private val SHA_RE = Regex("^[0-9a-fA-F]{64}$")

    /** update.meta holds three lines: versionCode, SHA-256 and 1 when the file is complete. */
    private data class Saved(val code: Long, val sha: String, val complete: Boolean)
    private data class Slice(val start: Long, val total: Long)

    private fun apkFile(c: Context) = File(File(c.cacheDir, "updates").apply { mkdirs() }, "update.apk")
    private fun metaFile(c: Context) = File(File(c.cacheDir, "updates").apply { mkdirs() }, "update.meta")

    private fun readSaved(c: Context): Saved? {
        val m = metaFile(c)
        if (!m.isFile) return null
        val parts = m.readText().split('\n')
        if (parts.size < 3) return null
        val code = parts[0].toLongOrNull() ?: return null
        if (!parts[1].matches(SHA_RE)) return null
        return Saved(code, parts[1], parts[2] == "1")
    }

    private fun writeMeta(c: Context, code: Long, sha: String, complete: Boolean) {
        metaFile(c).writeText(code.toString() + "\n" + sha + "\n" + (if (complete) "1" else "0") + "\n")
    }

    private fun clearFile(c: Context) { apkFile(c).delete(); metaFile(c).delete() }

    private fun sha256(f: File): String {
        val md = MessageDigest.getInstance("SHA-256")
        FileInputStream(f).use { i ->
            val buf = ByteArray(65536)
            while (true) { val n = i.read(buf); if (n < 0) break; md.update(buf, 0, n) }
        }
        return md.digest().joinToString("") { "%02x".format(it) }
    }

    /** Reads `Content-Range: bytes 100-199/200`; total is -1 when the server sends `*`. */
    private fun contentRange(h: HttpURLConnection): Slice? {
        val m = Regex("bytes (\\d+)-\\d+/(\\d+|\\*)").find(h.getHeaderField("Content-Range") ?: return null) ?: return null
        val start = m.groupValues[1].toLongOrNull() ?: return null
        return Slice(start, m.groupValues[2].toLongOrNull() ?: -1L)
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
