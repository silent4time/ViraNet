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
    /** Dummy key passphrase: only checks wiring, it does not open the real keys. */
    private val dummyKeyPass = "dummy-key-passphrase-for-tests"

    @org.junit.Before fun dummyConfig() = Config.loadJson(JSONObject().put("key_passphrase", dummyKeyPass).toString())
    @org.junit.After fun resetConfig() = Config.loadJson("{}")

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
            assertTrue("$label fails fast on a dead server", p.mConnections.all { it.mConnectTimeout == OvpnMerge.PER_REMOTE_TIMEOUT })
            assertTrue(label, p.getConfigFile(ctx, false).contains("connect-timeout  15"))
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
            assertTrue("$label fallback (GCM too: servers do not negotiate)", cfg.contains("data-ciphers-fallback $cipher"))
            assertTrue(label, cfg.contains("auth-user-pass"))
            assertTrue(label, cfg.contains("management-query-passwords"))
            assertFalse("$label password must never be written into the config", cfg.contains(testPass))
        }
    }

    /** 0.4.7: every profile sends all IPv4 traffic and DNS into the tunnel, independent of the server's route-gateway. */
    @Test fun everyProfileRoutesAllTrafficAndDnsThroughTunnel() {
        for ((label, ovpn) in allProfiles()) {
            assertTrue("$label source asks for redirect-gateway def1", ovpn.contains("redirect-gateway def1"))
            val cfg = Vpn.buildProfile("سرور", ovpn, "user1", testPass).getConfigFile(ctx, false)
            val lines = cfg.lines().map { it.trim() }
            assertTrue("$label default route", lines.contains("route 0.0.0.0 0.0.0.0 255.255.255.255"))
            assertFalse("$label must not depend on the pushed route-gateway", cfg.contains("vpn_gateway"))
            assertFalse("$label no redirect-gateway in the generated config", lines.any { it.startsWith("redirect-gateway") })
            assertTrue("$label pushed redirect-gateway ignored", lines.contains("pull-filter ignore \"redirect-gateway\""))
            assertTrue("$label DNS 1", lines.contains("dhcp-option DNS 1.1.1.1"))
            assertTrue("$label DNS 2", lines.contains("dhcp-option DNS 8.8.8.8"))
            assertFalse("$label no foreign search domain", lines.any { it.startsWith("dhcp-option DOMAIN") })
            assertTrue("$label no IPv6 config (blocked family)", lines.contains("pull-filter ignore \"ifconfig-ipv6\"") && lines.contains("pull-filter ignore \"route-ipv6\""))
            assertFalse("$label no IPv6 default route without an IPv6 address", lines.any { it.startsWith("route-ipv6") })
            assertFalse("$label no route-nopull", lines.contains("route-nopull"))
            assertTrue("$label keeps pull", lines.contains("client") || lines.contains("pull"))
            assertFalse("$label password must never be written into the config", cfg.contains(testPass))
        }
    }

    @Test fun routeAllTrafficIsIdempotent() {
        val ovpn = allProfiles()[0].second
        val p = Vpn.buildProfile("سرور", ovpn, "user1", testPass)
        Vpn.routeAllTraffic(p)
        val cfg = p.getConfigFile(ctx, false)
        assertEquals(1, Regex("(?m)^route 0\\.0\\.0\\.0 0\\.0\\.0\\.0 255\\.255\\.255\\.255$").findAll(cfg).count())
        assertTrue(p.mBlockUnusedAddressFamilies); assertFalse(p.mAllowAppVpnBypass); assertTrue(p.mAllowedAppsVpn.isEmpty())
    }

    @Test fun s7MergedProfileHasUdpThenTcp() {
        val s7 = allProfiles().first { it.first == "s1s7/7" }.second
        val p = Vpn.buildProfile("سرور ۷", s7, "u", "p")
        assertEquals(2, p.mConnections.size)
        assertTrue(p.mConnections[0].mUseUdp); assertEquals("71", p.mConnections[0].mServerPort)
        assertFalse(p.mConnections[1].mUseUdp); assertEquals("70", p.mConnections[1].mServerPort)
    }

    /** Regression: the keys are passphrase protected; 0.4.3 gave no key password, 0.4.4 wrongly used the account password. */
    @Test fun encryptedClientKeyUsesConfiguredPassphraseNotAccountPassword() {
        for ((label, ovpn) in allProfiles()) {
            val cp = de.blinkt.openvpn.core.ConfigParser(); cp.parseConfig(java.io.StringReader(ovpn))
            val raw = cp.convertProfile(); raw.mUsername = "user1"; raw.mPassword = testPass
            assertTrue("$label key is encrypted", raw.requireTLSKeyPassword())
            assertEquals("$label: without a key password OpenVPN would ask for one", R.string.private_key_password, raw.needUserPWInput(null, null))
            val p = Vpn.buildProfile("سرور", ovpn, "user1", testPass)
            assertEquals(label, dummyKeyPass, p.mKeyPassword)
            assertEquals(label, dummyKeyPass, p.getPasswordPrivateKey())
            assertEquals(label, testPass, p.getPasswordAuth())
            assertEquals(label, 0, p.needUserPWInput(null, null))
            assertFalse("$label key passphrase must not be written into the config", p.getConfigFile(ctx, false).contains(dummyKeyPass))
        }
    }

    @Test fun missingKeyPassphraseFailsAsKeyError() {
        Config.loadJson("{}")
        assertEquals("", Config.keyPassphrase)
        for ((label, ovpn) in allProfiles()) {
            try { Vpn.buildProfile("سرور", ovpn, "user1", testPass); fail("$label must not start without key passphrase") }
            catch (e: Vpn.StartError) { assertEquals(label, Fail.KEY, e.kind) }
        }
        val ovpn = allProfiles().first().second
        try { Vpn.start(ctx, "x", ovpn, "user1", testPass); fail("start must fail") } catch (e: Vpn.StartError) { assertEquals(Fail.KEY, e.kind) }
        assertFalse(ConnectText.failure(Fail.KEY).contains("رمز حساب باز"))
    }

    @Test fun explicitKeyPassphraseArgumentWins() {
        val p = Vpn.buildProfile("سرور", allProfiles().first().second, "u", "p", keyPassphrase = "other-dummy")
        assertEquals("other-dummy", p.mKeyPassword)
    }

    /**
     * Optional, runs only when VIRANET_OVPN_KEY_PASSPHRASE is set: every baked key really opens with it (openssl).
     * Prints only OK/FAIL per profile; the passphrase reaches openssl through its environment, never argv or output.
     */
    @Test fun realPassphraseOpensEveryBakedKey() {
        org.junit.Assume.assumeTrue(!System.getenv("VIRANET_OVPN_KEY_PASSPHRASE").isNullOrEmpty())
        val bad = ArrayList<String>()
        val raw = ArrayList<Pair<String, String>>()
        for (g in listOf("mr", "s1s7")) { val r = rows(g); for (i in 0 until r.length()) Servers.profilesOf(r.getJSONObject(i)).forEachIndexed { k, t -> raw.add("$g/${r.getJSONObject(i).optInt("id")}.$k" to t) } }
        assertEquals(10, raw.size)
        for ((label, ovpn) in raw) for ((i, one) in Regex("(?s)<key>\\s*(.*?)\\s*</key>").findAll(ovpn).withIndex()) {
            val f = java.io.File.createTempFile("viranet-key", ".pem"); f.setReadable(false, false); f.setReadable(true, true)
            try {
                f.writeText(one.groupValues[1] + "\n")
                val pr = ProcessBuilder("openssl", "pkey", "-in", f.path, "-passin", "env:VIRANET_OVPN_KEY_PASSPHRASE", "-noout")
                    .redirectErrorStream(true).start()
                pr.inputStream.readBytes()
                val ok = pr.waitFor() == 0
                println("key $label#$i: " + if (ok) "OK" else "FAIL")
                if (!ok) bad.add("$label#$i")
            } finally { f.delete() }
        }
        assertTrue("keys that did not open: $bad", bad.isEmpty())
    }

    /** Writes ics-openvpn's generated config (dummy secrets) for a CLI check, only when VIRANET_DUMP_GENERATED_DIR is set. */
    @Test fun dumpGeneratedConfigsForCli() {
        val dir = System.getenv("VIRANET_DUMP_GENERATED_DIR")
        org.junit.Assume.assumeTrue(!dir.isNullOrEmpty())
        for ((label, ovpn) in allProfiles()) {
            val p = Vpn.buildProfile("سرور", ovpn, "user1", testPass)
            java.io.File(dir!!, label.replace('/', '-') + ".conf").writeText(p.getConfigFile(ctx, false))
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
        assertEquals("AES-256-GCM:AES-128-GCM:CHACHA20-POLY1305", g.mDataCiphers)
        assertTrue(g.mUseCustomConfig); assertTrue(g.mCustomConfigOptions.contains("data-ciphers-fallback AES-128-GCM"))
        val n = VpnProfile("n"); n.mCipher = "none"
        Vpn.keepProfileCipher(n); assertFalse(n.mUseCustomConfig)
    }

    @Test fun offlineAccountListsBakedRows() {
        Config.loadJson(JSONObject().put("server_group", "mr").toString())
        try {
            assertEquals(2, Servers.rowsFor(ctx, Login.offlineAccount()).length())
            // Backend rows are ignored: connecting never depends on the backend.
            val fromBackend = JSONObject().put("group", "new").put("servers", org.json.JSONArray().put(JSONObject().put("id", 9).put("name", "x").put("ovpn", "client\nremote evil.example 1 tcp\n")))
            val rows = Servers.rowsFor(ctx, fromBackend)
            assertEquals(2, rows.length())
            assertTrue((0 until 2).all { Servers.profilesOf(rows.getJSONObject(it))[0].contains("mr.novinland.xyz") })
        } finally { Config.loadJson("{}") }
    }

    @Test fun perAppOnlyKeepsSelfAndDropsBlanks() {
        val ovpn = allProfiles()[0].second
        val sel = AppSplit.Selection(AppSplit.Mode.ONLY, setOf("com.example.browser", "ir.viravpn.app", "  ", ""))
        val p = Vpn.buildProfile("سرور", ovpn, "user1", testPass, split = sel, selfPackage = "ir.viravpn.app")
        assertFalse(p.mAllowedAppsVpnAreDisallowed)
        assertEquals(setOf("com.example.browser", "ir.viravpn.app"), p.mAllowedAppsVpn)
        assertFalse(p.mAllowAppVpnBypass)
    }

    @Test fun perAppExceptCannotBypassSelf() {
        val ovpn = allProfiles()[0].second
        val sel = AppSplit.Selection(AppSplit.Mode.EXCEPT, setOf("com.example.maps", "ir.viravpn.app"))
        val p = Vpn.buildProfile("سرور", ovpn, "user1", testPass, split = sel, selfPackage = "ir.viravpn.app")
        assertTrue(p.mAllowedAppsVpnAreDisallowed)
        assertEquals(setOf("com.example.maps"), p.mAllowedAppsVpn)
    }

    @Test fun allModeIgnoresStoredPackages() {
        val ovpn = allProfiles()[0].second
        val sel = AppSplit.Selection(AppSplit.Mode.ALL, setOf("com.example.browser"))
        val p = Vpn.buildProfile("سرور", ovpn, "user1", testPass, split = sel, selfPackage = "ir.viravpn.app")
        assertTrue(p.mAllowedAppsVpnAreDisallowed)
        assertTrue(p.mAllowedAppsVpn.isEmpty())
    }

    @Test fun savedSplitIsWhatConnectApplies() {
        val prefs = ctx.getSharedPreferences("vira", android.content.Context.MODE_PRIVATE)
        prefs.edit().clear().commit()
        try {
            AppSplit.save(ctx, AppSplit.Selection(AppSplit.Mode.ONLY, setOf("org.telegram.messenger")))
            val ovpn = allProfiles()[0].second
            val p = Vpn.buildProfile("سرور", ovpn, "user1", testPass, split = AppSplit.load(ctx), selfPackage = ctx.packageName)
            assertFalse(p.mAllowedAppsVpnAreDisallowed)
            assertEquals(setOf("org.telegram.messenger", ctx.packageName), p.mAllowedAppsVpn)
        } finally { prefs.edit().clear().commit() }
    }
}
