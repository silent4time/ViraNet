package ir.viranet

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** 0.4.7 fast login: the same confirmed username/password opens the dashboard without waiting for the backend. */
class LoginQuickTest {
    private val acc = JSONObject().put("ok", true).put("username", "ali").put("group", "s1s7").toString()

    @Test fun sameCredentialsOpenAtOnce() {
        val k = Login.credKey("ali", "Pa55-word")
        assertEquals(64, k.length); assertFalse(k.contains("Pa55"))
        assertNotNull(Login.quickAccount(k, acc, "ali", "Pa55-word"))
        assertNotNull("Persian digits / spaces normalised like the login form", Login.quickAccount(k, acc, " ali ", "Pa55-word"))
    }

    @Test fun anyDifferenceNeedsTheBackend() {
        val k = Login.credKey("ali", "Pa55-word")
        assertNull(Login.quickAccount(k, acc, "ali", "other"))
        assertNull(Login.quickAccount(k, acc, "reza", "Pa55-word"))
        assertNull(Login.quickAccount(null, acc, "ali", "Pa55-word"))
        assertNull(Login.quickAccount(k, null, "ali", "Pa55-word"))
        assertNull("old offline account is never reused", Login.quickAccount(k, JSONObject().put("offline", true).toString(), "ali", "Pa55-word"))
    }

    @Test fun copiedLogNeverHoldsThePassword() {
        val out = Login.redact("AUTH user ali pass Pa55-word end", "Pa55-word")
        assertFalse(out.contains("Pa55-word")); assertTrue(out.contains("***"))
    }
}
