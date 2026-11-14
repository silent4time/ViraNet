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
        assertEquals(Fail.UNREACHABLE, ConnectText.classify("TCP: connect to [AF_INET]1.2.3.4:70 failed: Connection refused"))
        assertEquals(Fail.PARSE, ConnectText.classify("Options error: Unrecognized option or missing or extra parameter(s)"))
        assertEquals(Fail.KEY, ConnectText.classify("Private Key password verification failed"))
        assertEquals(Fail.KEY, ConnectText.classify("OpenSSL: error:1C800064:Provider routines::bad decrypt"))
        assertNull(ConnectText.classify("Initialization Sequence Completed"))
        assertNull(ConnectText.classify(null))
    }

    /** Real lines: OpenVPN 2.6.14 against our servers and dead endpoints (TEST-NET 192.0.2.1, localhost:1). */
    @Test fun classifiesRealServerDownLines() {
        for (l in listOf(
            "TCP: connect to [AF_INET]192.0.2.1:1370 failed: Connection timed out",
            "TCP: connect to [AF_INET]127.0.0.1:1 failed: Connection refused",
            "SIGUSR1[connection failed(soft),connection-failed] received, process restarting",
            "Server poll timeout, restarting",
            "SIGUSR1[soft,server_poll] received, process restarting",
            "server_poll,,,,,",          // management >STATE RECONNECTING message as ics-openvpn passes it
            "connection-failed,,,,,",
            "TCP: connect to [AF_INET]5.202.161.125:70 failed: No route to host"))
            assertEquals(l, Fail.UNREACHABLE, ConnectText.classify(l))
        assertEquals(Fail.HANDSHAKE, ConnectText.classify("Connection reset, restarting [0]"))
        assertEquals(Fail.NO_NETWORK, ConnectText.classify("write UDP: Network is unreachable (fd=5,code=101)"))
        assertTrue(ConnectText.suggestsOtherServer(Fail.UNREACHABLE))
        assertFalse(ConnectText.suggestsOtherServer(Fail.CONCURRENT))
    }

    /** AUTH_FAILED reasons: MikroTik texts as the CLI logs them and as ics-openvpn reports the state message. */
    @Test fun classifiesAuthFailedReasons() {
        // Measured: our MikroTik servers for an unknown user / wrong password.
        assertEquals(Fail.AUTH, ConnectText.classify("AUTH: Received control message: AUTH_FAILED, user viranet-probe authentication failed"))
        assertEquals(Fail.AUTH, ConnectText.authReason("Auth [' user viranet-probe authentication failed']"))
        assertEquals(Fail.AUTH, ConnectText.authReason(""))
        assertEquals(Fail.AUTH, ConnectText.authReason(null))
        // MikroTik forum (RouterOS 7.14, PPP profile only-one=yes): recvd <AUTH_FAILED, user REMOTE-VPN-USER is already active>
        assertEquals(Fail.CONCURRENT, ConnectText.classify("AUTH: Received control message: AUTH_FAILED, user ali123 is already active"))
        assertEquals(Fail.CONCURRENT, ConnectText.authReason("Auth [' user ali123 is already active']"))
        assertEquals(Fail.CONCURRENT, ConnectText.authReason("Auth ['session limit reached']"))
        assertEquals(Fail.EXPIRED, ConnectText.authReason("Auth ['account expired']"))
        assertEquals(Fail.EXPIRED, ConnectText.authReason("Auth ['uptime limit reached']"))
        assertEquals(Fail.INACTIVE, ConnectText.authReason("Auth ['user is disabled']"))
        // Plain rejection right after a backend-confirmed login: concurrent use or inactive service, not "wrong password".
        assertEquals(Fail.REJECTED, ConnectText.refineAuth(Fail.AUTH, confirmedLogin = true, expired = false, inactive = false))
        assertEquals(Fail.EXPIRED, ConnectText.refineAuth(Fail.AUTH, true, expired = true, inactive = false))
        assertEquals(Fail.INACTIVE, ConnectText.refineAuth(Fail.AUTH, true, expired = false, inactive = true))
        assertEquals(Fail.AUTH, ConnectText.refineAuth(Fail.AUTH, confirmedLogin = false, expired = false, inactive = false))
        assertEquals(Fail.CONCURRENT, ConnectText.refineAuth(Fail.CONCURRENT, true, true, false))
        assertTrue(ConnectText.failure(Fail.REJECTED).contains("دستگاه دیگری"))
        assertTrue(ConnectText.failure(Fail.REJECTED).contains("غیرفعال یا منقضی"))
        assertTrue(ConnectText.failure(Fail.CONCURRENT).contains("محدودیت کاربر همزمان"))
        assertTrue(ConnectText.failure(Fail.UNREACHABLE).contains("سرور دیگری را انتخاب کنید"))
    }

    @Test fun wrongVersionNamesTheVersionToInstall() {
        val m = ConnectText.wrongVersion("mr", "s1s7")
        assertTrue(m, m.contains("مخصوص mr (محصول ۱۹)")); assertTrue(m.contains("s1 تا s7"))
        assertTrue(ConnectText.wrongVersion("old", "mr").contains("مخصوص s1 تا s7"))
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
