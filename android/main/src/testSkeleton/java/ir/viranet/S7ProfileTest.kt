package ir.viranet

import de.blinkt.openvpn.core.ConfigParser
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.io.File
import java.io.StringReader

/** The merged s7 profile becomes one ics-openvpn profile with two connections (UDP 71, TCP 70). */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34])
class S7ProfileTest {
    @Test fun mergedS7HasBothTransports() {
        val seed = listOf("../../backend/seed", "../backend/seed").map(::File).firstOrNull { it.isDirectory } ?: return
        val merged = OvpnMerge.merge(listOf("old-7", "old-8").map { File(seed, "$it.ovpn").readText() })!!
        val cp = ConfigParser(); cp.parseConfig(StringReader(merged))
        val p = cp.convertProfile()
        assertEquals(2, p.mConnections.size)
        assertEquals("s7.novinland.xyz", p.mConnections[0].mServerName)
        assertEquals("71", p.mConnections[0].mServerPort); assertTrue(p.mConnections[0].mUseUdp)
        assertEquals("70", p.mConnections[1].mServerPort); assertFalse(p.mConnections[1].mUseUdp)
        assertTrue(p.mConnections.all { it.mConnectTimeout == OvpnMerge.PER_REMOTE_TIMEOUT })
    }
}
