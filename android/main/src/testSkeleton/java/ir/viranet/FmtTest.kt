package ir.viranet

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class FmtTest {
    @Test fun flagOnlyForKnownCountry() {
        assertNull(Fmt.flag("")); assertNull(Fmt.flag(null)); assertNull(Fmt.flag("Germany")); assertNull(Fmt.flag("1A"))
        assertEquals("\uD83C\uDDE9\uD83C\uDDEA", Fmt.flag("de"))
    }

    @Test fun persianNumbers() {
        assertEquals("۰.۴.۴", Fmt.fa("0.4.4"))
        assertEquals("۱۲۳٬۴۵۶", Fmt.money(123456))
        assertEquals("۱٫۵" to "مگابایت/ثانیه", Fmt.rate(1.5 * 1024 * 1024))
        assertEquals("۲۰" to "کیلوبایت/ثانیه", Fmt.rate(20.0 * 1024))
        assertEquals("—" to "", Fmt.rate(-1.0))
        assertEquals("۳٫۰ مگابایت", Fmt.total(3L * 1024 * 1024))
        assertEquals("—", Fmt.total(-1))
    }

    @Test fun tunnelAddressFromConnectedState() {
        assertEquals("10.8.0.6", Fmt.tunnelFromState("CONNECTED", "SUCCESS,10.8.0.6,5.202.161.125,70"))
        assertNull(Fmt.tunnelFromState("CONNECTED", "SUCCESS,,"))
        assertNull(Fmt.tunnelFromState("AUTH", "SUCCESS,10.8.0.6"))
        assertNull(Fmt.tunnelFromState("CONNECTED", "SUCCESS,999.1.1.1"))
    }
}
