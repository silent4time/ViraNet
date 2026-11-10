package ir.viranet

import androidx.test.core.app.ApplicationProvider
import android.content.Context
import de.blinkt.openvpn.R
import de.blinkt.openvpn.VpnProfile
import ir.viranet.ConnectText.Fail
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config as RConfig

/**
 * The baked server packs of both versions, parsed exactly as the app does before starting OpenVPN.
 * Only structure is asserted; certificate and key bodies are never printed or compared.
 */
@RunWith(RobolectricTestRunner::class)
@RConfig(sdk = [34])
class BakedProfileTest {
    private val ctx: Context = ApplicationProvider.getApplicationContext()
    private val testPass = "T3st-only-pass"

    private fun rows(group: String) = Servers.baked(ctx, group)

    @Test fun mrPackHasTwoRows() {
        val r = rows("mr")
        assertEquals(2, r.length())
        val remotes = (0 until 2).flatMap { OvpnMerge.remotesOf(Servers.profilesOf(r.getJSONObject(it))[0]) }
        assertEquals(listOf("mr.novinland.xyz:1370/tcp", "mr.novinland.xyz:1360/udp"), remotes)
        for (i in 0 until 2) assertEquals("", r.getJSONObject(i).optString("country"))
    }

    @Test fun s1s7PackHasSevenRowsAndS7HasTwoTransports() {
        val r = rows("s1s7")
        assertEquals(7, r.length())
        for (i in 0 until 7) assertEquals(i + 1, r.getJSONObject(i).getInt("id"))
        val s7 = Servers.profilesOf(r.getJSONObject(6))
        assertEquals(2, s7.size)
        assertEquals(listOf("s7.novinland.xyz:71/udp", "s7.novinland.xyz:70/tcp"), OvpnMerge.remotesOf(OvpnMerge.merge(s7)!!))
    }

    private fun allProfiles(): List<Pair<String, String>> {
        val out = ArrayList<Pair<String, String>>()
        for (g in listOf("mr", "s1s7")) {
            val r = rows(g)
            for (i in 0 until r.length()) {
                val row = r.getJSONObject(i)
                val ps = Servers.profilesOf(row)
                val merged = OvpnMerge.merge(ps)!!
                out.add("$g/${row.optInt("id")}" to merged)
            }
        }
        return out
    }

    @Test fun everyBakedProfileIsReadyForOpenVpn() {
        val list = allProfiles()
        assertEquals(9, list.size)
        for ((label, ovpn) in list) {
            val p = Vpn.buildProfile("سرور", ovpn, "user1", testPass)
            assertEquals(label, VpnProfile.TYPE_USERPASS_CERTIFICATES, p.mAuthenticationType)
            assertEquals("$label needs no password prompt", 0, p.needUserPWInput(null, null))
            assertEquals("$label checkProfile", R.string.no_error_found, p.checkProfile(ctx))
            Vpn.validate(ctx, p) // does not throw
            assertTrue(label, p.mConnections.isNotEmpty() && p.mConnections.all { it.mServerName.endsWith(".novinland.xyz") })
        }
    }

    @Test fun profileCipherIsKeptForOldServers() {
        for ((label, ovpn) in allProfiles()) {
            val cipher = Regex("""(?m)^\s*cipher\s+(\S+)""").find(ovpn)!!.groupValues[1].uppercase()
            val p = Vpn.buildProfile("سرور", ovpn, "user1", testPass)
            val cfg = p.getConfigFile(ctx, false)
            val dc = Regex("""(?m)^data-ciphers (\S+)$""").find(cfg)?.groupValues?.get(1)
            assertTrue("$label data-ciphers has $cipher: $dc", dc != null && dc.split(':').contains(cipher))
            assertTrue("$label still prefers GCM", dc!!.startsWith("AES-256-GCM:AES-128-GCM"))
            if (!cipher.endsWith("GCM")) assertTrue("$label fallback", cfg.contains("data-ciphers-fallback $cipher"))
            assertTrue(label, cfg.contains("auth-user-pass"))
            assertTrue(label, cfg.contains("management-query-passwords"))
            assertFalse("$label password must never be written into the config", cfg.contains(testPass))
        }
    }

    @Test fun s7MergedProfileHasUdpThenTcp() {
        val s7 = allProfiles().first { it.first == "s1s7/7" }.second
        val p = Vpn.buildProfile("سرور ۷", s7, "u", "p")
        assertEquals(2, p.mConnections.size)
        assertTrue(p.mConnections[0].mUseUdp); assertEquals("71", p.mConnections[0].mServerPort)
        assertFalse(p.mConnections[1].mUseUdp); assertEquals("70", p.mConnections[1].mServerPort)
    }

    /** Regression: the keys are passphrase protected; before 0.4.4 the app left the key password empty. */
    @Test fun encryptedClientKeyGetsAPasswordSoOpenVpnDoesNotStall() {
        for ((label, ovpn) in allProfiles()) {
            val cp = de.blinkt.openvpn.core.ConfigParser(); cp.parseConfig(java.io.StringReader(ovpn))
            val raw = cp.convertProfile(); raw.mUsername = "user1"; raw.mPassword = testPass
            assertTrue("$label key is encrypted", raw.requireTLSKeyPassword())
            assertEquals("$label: old 0.4.3 path asked for a key password", R.string.private_key_password, raw.needUserPWInput(null, null))
            val p = Vpn.buildProfile("سرور", ovpn, "user1", testPass)
            assertEquals(label, testPass, p.getPasswordPrivateKey())
            assertEquals(label, testPass, p.getPasswordAuth())
        }
    }

    @Test fun startErrorsAreTyped() {
        val ovpn = allProfiles().first().second
        fun kind(block: () -> Unit): Fail? = try { block(); null } catch (e: Vpn.StartError) { e.kind }
        assertEquals(Fail.NO_CREDENTIALS, kind { Vpn.start(ctx, "x", ovpn, "", "p") })
        assertEquals(Fail.NO_CREDENTIALS, kind { Vpn.start(ctx, "x", ovpn, "u", "") })
        assertEquals(Fail.NO_PROFILE, kind { Vpn.buildProfile("x", "  ", "u", "p") })
        assertEquals(Fail.PARSE, kind { Vpn.buildProfile("x", "client\nremote a 1 tcp\nauth-retry banana\n", "u", "p") })
    }

    @Test fun keepCipherLeavesExplicitDataCiphersAlone() {
        val p = VpnProfile("t"); p.mCipher = "AES-128-CBC"; p.mDataCiphers = "AES-256-GCM"
        Vpn.keepProfileCipher(p)
        assertEquals("AES-256-GCM", p.mDataCiphers); assertFalse(p.mUseCustomConfig)
        val g = VpnProfile("g"); g.mCipher = "AES-128-GCM"
        Vpn.keepProfileCipher(g)
        assertEquals("AES-256-GCM:AES-128-GCM:CHACHA20-POLY1305", g.mDataCiphers); assertFalse(g.mUseCustomConfig)
    }

    @Test fun offlineAccountListsBakedRows() {
        Config.loadJson(JSONObject().put("server_group", "mr").toString())
        try {
            assertEquals(2, Servers.rowsFor(ctx, Login.offlineAccount()).length())
        } finally { Config.loadJson("{}") }
    }
}
