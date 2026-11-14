package ir.viranet

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

class OvpnMergeTest {
    private val sample = "client\nremote host.test 71 udp \nremote-cert-tls server\nauth-user-pass\n<ca>\nCA\n</ca>\n"

    @Test fun singleProfileIsUnchanged() {
        assertSame(sample, OvpnMerge.merge(listOf(sample)))
    }

    @Test fun oneServerTwoTransportsBecomesOneProfile() {
        val tcp = sample.replace("71 udp ", "70 tcp")
        val m = OvpnMerge.merge(listOf(sample, tcp))!!
        assertEquals(listOf("host.test:71/udp", "host.test:70/tcp"), OvpnMerge.remotesOf(m))
        assertTrue(m.contains("connect-timeout ${OvpnMerge.PER_REMOTE_TIMEOUT}"))
        assertEquals(1, Regex("<ca>").findAll(m).count())
    }

    @Test fun differentKeysAreNotMerged() {
        assertNull(OvpnMerge.merge(listOf(sample, sample.replace("CA", "OTHER").replace("71 udp", "70 tcp"))))
    }

    @Test fun repoSeedS7Merges() {
        val seed = listOf("../../backend/seed", "../backend/seed").map(::File).firstOrNull { it.isDirectory } ?: return
        val m = OvpnMerge.merge(listOf("old-7", "old-8").map { File(seed, "$it.ovpn").readText() })!!
        assertEquals(listOf("s7.novinland.xyz:71/udp", "s7.novinland.xyz:70/tcp"), OvpnMerge.remotesOf(m))
    }
}
