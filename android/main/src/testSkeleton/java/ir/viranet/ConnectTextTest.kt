package ir.viranet

import ir.viranet.ConnectText.Fail
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ConnectTextTest {
    private val persian = Regex("[\\u0600-\\u06FF]")

    @Test fun everyFailureHasPersianHeadlineAndExplanation() {
        for (f in Fail.values()) {
            val m = ConnectText.failure(f); val h = ConnectText.headline(f)
            assertTrue("$f message", m.length > 20 && persian.containsMatchIn(m))
            assertTrue("$f headline", h.isNotBlank() && persian.containsMatchIn(h))
            assertFalse("$f ends with full stop", h.endsWith("."))
            assertTrue("$f message ends with a full stop", m.endsWith("."))
        }
    }

    @Test fun requiredMessagesSayWhatHappened() {
        assertTrue(ConnectText.failure(Fail.PERMISSION).contains("اجازهٔ VPN"))
        assertTrue(ConnectText.failure(Fail.AUTH).contains("نام کاربری یا رمز عبور"))
        assertTrue(ConnectText.failure(Fail.NO_NETWORK).contains("اینترنت"))
        assertTrue(ConnectText.failure(Fail.TIMEOUT).contains("پاسخ نداد"))
        assertTrue(ConnectText.failure(Fail.PARSE).contains("پیکربندی"))
        assertTrue(ConnectText.failure(Fail.SERVICE).contains("سرویس VPN"))
    }

    @Test fun classifiesOpenVpnLogLines() {
        assertEquals(Fail.AUTH, ConnectText.classify("AUTH: Received control message: AUTH_FAILED"))
        assertEquals(Fail.HANDSHAKE, ConnectText.classify("TLS Error: TLS key negotiation failed to occur within 60 seconds (check your network connectivity)"))
        assertEquals(Fail.HANDSHAKE, ConnectText.classify("VERIFY ERROR: depth=0, error=certificate verify failed"))
        assertEquals(Fail.CIPHER, ConnectText.classify("OPTIONS ERROR: failed to negotiate cipher with server.  Add the server's cipher ('AES-128-CBC') to --data-ciphers"))
        assertEquals(Fail.NO_NETWORK, ConnectText.classify("RESOLVE: Cannot resolve host address: s7.novinland.xyz:70 (No address associated with hostname)"))
        assertEquals(Fail.NO_NETWORK, ConnectText.classify("write UDP: Network is unreachable (fd=5,code=101)"))
        assertEquals(Fail.TIMEOUT, ConnectText.classify("TCP: connect to [AF_INET]1.2.3.4:70 failed: Connection refused"))
        assertEquals(Fail.PARSE, ConnectText.classify("Options error: Unrecognized option or missing or extra parameter(s)"))
        assertEquals(Fail.KEY, ConnectText.classify("Private Key password verification failed"))
        assertEquals(Fail.KEY, ConnectText.classify("OpenSSL: error:1C800064:Provider routines::bad decrypt"))
        assertNull(ConnectText.classify("Initialization Sequence Completed"))
        assertNull(ConnectText.classify(null))
    }

    @Test fun progressLinesArePersian() {
        for (s in listOf("RESOLVE", "TCP_CONNECT", "WAIT", "AUTH", "GET_CONFIG", "ASSIGN_IP", "RECONNECTING", "NONETWORK", null, "VPN_GENERATE_CONFIG"))
            assertTrue(persian.containsMatchIn(ConnectText.progress(s)))
        assertEquals("در حال بررسی نام کاربری و رمز…", ConnectText.progress("AUTH"))
    }

    @Test fun clipKeepsOneShortLine() {
        val long = "x".repeat(300) + "\nsecond line"
        val c = ConnectText.clip(long, 50)
        assertEquals(50, c.length); assertFalse(c.contains("\n"))
        assertEquals("a b", ConnectText.clip("a \n  b"))
    }
}
