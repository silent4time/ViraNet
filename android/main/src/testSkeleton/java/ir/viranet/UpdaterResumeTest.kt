package ir.viranet

import android.app.Application
import androidx.test.core.app.ApplicationProvider
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import com.sun.net.httpserver.HttpServer
import org.junit.After
import org.junit.Assert.assertNull
import org.junit.Assert.fail
import java.io.File
import java.net.InetSocketAddress
import java.security.MessageDigest
import org.robolectric.annotation.Config as RConfig

/** The saved update file: a cut download can continue, a full one is installed only after its SHA-256 matches. */
@RunWith(RobolectricTestRunner::class)
@RConfig(sdk = [34])
class UpdaterResumeTest {
    private val app: Application = ApplicationProvider.getApplicationContext()
    private val body = ByteArray(300_000) { (it % 251).toByte() }
    private val sha = MessageDigest.getInstance("SHA-256").digest(body).joinToString("") { "%02x".format(it) }
    private val info = Updater.Info(999_999, "9.9.9", "", "/download/latest.apk", sha)
    private val dir get() = File(app.cacheDir, "updates").apply { mkdirs() }

    private fun save(bytes: ByteArray, complete: Boolean, code: Long = info.code, hash: String = sha) {
        File(dir, "update.apk").writeBytes(bytes)
        File(dir, "update.meta").writeText("$code\n$hash\n${if (complete) "1" else "0"}\n")
    }

    private var server: HttpServer? = null
    private val ranges = mutableListOf<String?>()

    /** A local stand-in for the backend's /download/ route; [honorRange] false answers every request with the whole file. */
    private fun serve(payload: ByteArray, honorRange: Boolean = true) {
        val s = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0)
        s.createContext("/download/") { ex ->
            val range = ex.requestHeaders.getFirst("Range")
            ranges += range
            val from = range?.removePrefix("bytes=")?.removeSuffix("-")?.toIntOrNull()
            if (honorRange && from != null) {
                if (from >= payload.size) { ex.sendResponseHeaders(416, -1); ex.close(); return@createContext }
                ex.responseHeaders.add("Content-Range", "bytes $from-${payload.size - 1}/${payload.size}")
                ex.sendResponseHeaders(206, (payload.size - from).toLong())
                ex.responseBody.use { it.write(payload, from, payload.size - from) }
            } else {
                ex.sendResponseHeaders(200, payload.size.toLong())
                ex.responseBody.use { it.write(payload) }
            }
        }
        s.start(); server = s
        Config.loadJson("""{"backend_url":"http://127.0.0.1:${s.address.port}"}""")
    }

    @Before fun clean() { dir.deleteRecursively(); ranges.clear() }
    @After fun stop() { server?.stop(0); Config.loadJson("{}") }

    @Test fun aCutDownloadContinuesFromTheSameByte() {
        serve(body)
        save(body.copyOf(120_000), complete = false)
        Updater.download(app, info)
        assertEquals(listOf<String?>("bytes=120000-"), ranges)
        assertTrue(Updater.ready(app, info))
    }

    @Test fun aServerWithoutRangeSendsTheWholeFileAgain() {
        serve(body, honorRange = false)
        save(body.copyOf(120_000), complete = false)
        Updater.download(app, info)
        assertTrue(Updater.ready(app, info))
        assertEquals(body.size.toLong(), File(dir, "update.apk").length())
    }

    @Test fun aFreshDownloadSendsNoRange() {
        serve(body)
        Updater.download(app, info)
        assertEquals(listOf<String?>(null), ranges)
        assertTrue(Updater.ready(app, info))
    }

    @Test fun aSavedPartThatAlreadyCoversTheFileIsAccepted() {
        serve(body)
        save(body, complete = false)
        Updater.download(app, info)
        assertTrue(Updater.ready(app, info))
    }

    @Test fun aWrongFileIsThrownAway() {
        serve(body.copyOf().also { it[0] = 99 })
        try { Updater.download(app, info); fail("a file with the wrong SHA-256 must be refused") }
        catch (e: Exception) { assertEquals("فایل دانلودشده سالم نیست", e.message) }
        assertFalse(File(dir, "update.apk").exists()); assertFalse(File(dir, "update.meta").exists())
        assertNull(null)
    }

    @Test fun nothingSavedMeansNothingReady() {
        assertFalse(Updater.ready(app, info)); assertFalse(Updater.hasPartial(app, info))
        assertEquals(0L, Updater.partialBytes(app, info))
    }

    @Test fun aCutDownloadIsKeptForResume() {
        save(body.copyOf(120_000), complete = false)
        assertTrue(Updater.hasPartial(app, info))
        assertFalse(Updater.ready(app, info))
        assertEquals(120_000L, Updater.partialBytes(app, info))
    }

    @Test fun aPartFromAnotherVersionIsNotResumed() {
        save(body.copyOf(120_000), complete = false, code = info.code - 1)
        assertFalse(Updater.hasPartial(app, info))
        save(body.copyOf(120_000), complete = false, hash = "cd".repeat(32))
        assertFalse(Updater.hasPartial(app, info))
    }

    @Test fun aCompleteFileIsReadyOnlyWhenTheHashMatches() {
        save(body, complete = true)
        assertTrue(Updater.ready(app, info))
        assertFalse(Updater.hasPartial(app, info))
        val bad = body.copyOf().also { it[10] = (it[10] + 1).toByte() }
        save(bad, complete = true)
        assertFalse("a changed file must not be installed", Updater.ready(app, info))
    }

    @Test fun aBrokenMetaFileIsIgnored() {
        File(dir, "update.apk").writeBytes(body)
        File(dir, "update.meta").writeText("not-a-number\n$sha\n1\n")
        assertFalse(Updater.ready(app, info))
        File(dir, "update.meta").writeText("${info.code}\nshort\n1\n")
        assertFalse(Updater.ready(app, info))
    }

    @Test fun anInstalledVersionDropsItsSavedFile() {
        save(body, complete = true, code = 1)
        Updater.discardInstalled(app)
        assertFalse(File(dir, "update.apk").exists()); assertFalse(File(dir, "update.meta").exists())
        save(body, complete = true)
        Updater.discardInstalled(app)
        assertTrue("a newer version than the installed one stays", File(dir, "update.apk").exists())
    }

    @Test fun aCompleteFileIsNotDownloadedAgain() {
        save(body, complete = true)
        var seen = -1L to -1L
        Updater.download(app, info) { d, t -> seen = d to t }
        assertEquals(body.size.toLong() to body.size.toLong(), seen)
    }
}
