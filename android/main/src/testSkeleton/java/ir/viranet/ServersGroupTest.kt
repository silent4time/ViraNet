package ir.viranet

import android.content.Context
import androidx.test.core.app.ApplicationProvider
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config as RConfig

/** 0.5.0: one app, all packs baked; the account's group (backend login reply) picks the servers. */
@RunWith(RobolectricTestRunner::class)
@RConfig(sdk = [34])
class ServersGroupTest {
    private val ctx: Context = ApplicationProvider.getApplicationContext()
    private fun unified() { Config.loadJson(JSONObject().put("server_group", "auto").toString()); Config.frozen = true }
    @After fun done() { Config.frozen = false; Config.loadJson("{}") }
    private fun acc(pid: Any?, g: String?) = JSONObject().apply { if (pid != null) put("product_id", pid); if (g != null) put("group", g) }

    @Test fun groupComesFromBackendReply() {
        assertEquals("mr", Servers.accountGroup(acc("19", "mr")))
        assertEquals("s1s7", Servers.accountGroup(acc("11", "s1s7")))
        assertEquals("legacy codes", "mr", Servers.accountGroup(acc(null, "new")))
        assertEquals("s1s7", Servers.accountGroup(acc(null, "old")))
        assertNull("no single product: backend fallback not trusted", Servers.accountGroup(acc("", "s1s7")))
        assertNull(Servers.accountGroup(acc("11", ""))); assertNull(Servers.accountGroup(acc("11", "x")))
        assertNull(Servers.accountGroup(JSONObject().put("offline", true).put("group", "mr")))
        assertNull(Servers.accountGroup(null))
        val v5 = { legacyPid: String, legacyG: String, g: String -> acc(legacyPid, legacyG).put("account_group", g) }
        assertEquals("0.5.0 backend wins over legacy fields", "mr", Servers.accountGroup(v5("", "s1s7", "mr")))
        assertNull(Servers.accountGroup(v5("11", "s1s7", ""))); assertNull(Servers.accountGroup(v5("59", "s1s7", "wireguard")))
        assertTrue(Servers.isWireGuard(v5("59", "s1s7", "wireguard"))); assertFalse(Servers.isWireGuard(v5("59", "s1s7", "s1s7")))
        assertNull("older backend: WireGuard product guessed s1s7", Servers.accountGroup(acc("66", "s1s7")))
        assertTrue(Servers.isWireGuard(acc("66", "s1s7"))); assertFalse(Servers.isWireGuard(acc("11", "s1s7")))
        assertEquals("legacy OpenVPN product from backend", "s1s7", Servers.accountGroup(acc("12", "s1s7")))
    }

    @Test fun unifiedRowsPerGroup() {
        unified(); assertTrue(Config.unified)
        assertEquals(2, Servers.rowsFor(ctx, acc("19", "mr")).length())
        assertEquals(7, Servers.rowsFor(ctx, acc("11", "s1s7")).length())
        assertEquals("unknown: no servers, never all", 0, Servers.rowsFor(ctx, acc("", "s1s7")).length())
        assertEquals("saved group when the reply has none", 2, Servers.rowsFor(ctx, JSONObject(), "mr").length())
        assertEquals("fresh reply wins over saved", 7, Servers.rowsFor(ctx, acc("11", "s1s7"), "mr").length())
        assertTrue(Servers.backendMatches("mr", Config.serverGroup))
    }

    @Test fun pinnedBuildsUnchanged() {
        Config.loadJson(JSONObject().put("server_group", "mr").toString()); Config.frozen = true
        assertFalse(Config.unified)
        assertEquals(2, Servers.rowsFor(ctx, acc("11", "s1s7")).length())
    }

    @Test fun bakedTemplateIsUnified() {
        Config.frozen = false; Config.load(ctx)
        assertTrue("debug/release template config.json has server_group auto", Config.unified)
        assertEquals(2, Servers.baked(ctx, "mr").length()); assertEquals(7, Servers.baked(ctx, "s1s7").length())
    }
}
