package ir.viranet

import android.content.Context
import androidx.test.core.app.ApplicationProvider
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config as RConfig
import java.io.File

/** 0.4.9: saved login is one AES-GCM blob (key in AndroidKeyStore on the phone; in-memory key here). */
@RunWith(RobolectricTestRunner::class)
@RConfig(sdk = [34])
class CredStoreTest {
    private val app: Context = ApplicationProvider.getApplicationContext()
    private val crypto = TestCrypto()
    private val prefs get() = app.getSharedPreferences("vira", Context.MODE_PRIVATE)
    private fun secureFile() = File(app.applicationInfo.dataDir, "shared_prefs/${CredStore.PREFS}.xml")

    @Before fun setUp() { CredStore.crypto = crypto; CredStore.clear(app); prefs.edit().clear().commit() }
    @After fun tearDown() { CredStore.crypto = CredStore.KeystoreCrypto }

    @Test fun roundTripKeepsExactPassword() {
        val pw = "Pa55 word/ÿ۱۲+="
        assertTrue(CredStore.save(app, "ali.rezaei", pw))
        assertEquals(CredStore.Loaded.Ok(CredStore.Creds("ali.rezaei", pw)), CredStore.load(app))
    }

    @Test fun nothingReadableAtRest() {
        CredStore.save(app, "ali.rezaei", "Sup3r-Secret")
        val raw = app.getSharedPreferences(CredStore.PREFS, Context.MODE_PRIVATE).all.values.joinToString() +
            (if (secureFile().exists()) secureFile().readText() else "")
        assertFalse(raw.contains("Sup3r-Secret")); assertFalse(raw.contains("ali.rezaei"))
        assertFalse(CredStore.Creds("u", "Sup3r-Secret").toString().contains("Sup3r"))
    }

    @Test fun clearWipesBlobAndKey() {
        CredStore.save(app, "u", "p")
        CredStore.clear(app)
        assertEquals(CredStore.Loaded.None, CredStore.load(app)); assertFalse(CredStore.has(app))
        assertEquals(null, crypto.key)
    }

    @Test fun lostOrChangedKeyIsBrokenNotCrash() {
        CredStore.save(app, "u", "p")
        crypto.key = null // key invalidated / restored to another phone
        assertEquals(CredStore.Loaded.Broken, CredStore.load(app))
        CredStore.save(app, "u", "p")
        crypto.key = javax.crypto.KeyGenerator.getInstance("AES").apply { init(256) }.generateKey()
        assertEquals(CredStore.Loaded.Broken, CredStore.load(app))
        app.getSharedPreferences(CredStore.PREFS, Context.MODE_PRIVATE).edit().putString("cred_v1", "not base64 !!").commit()
        assertEquals(CredStore.Loaded.Broken, CredStore.load(app))
    }

    @Test fun keystoreRefusalSavesNothing() {
        crypto.failEncrypt = true
        assertFalse(CredStore.save(app, "u", "p"))
        assertEquals(CredStore.Loaded.None, CredStore.load(app))
    }

    @Test fun legacyPlainPasswordIsMovedAndDeleted() {
        prefs.edit().putString("user", "user1").putString("pass", "old-plain").commit()
        CredStore.migrateLegacy(app, prefs)
        assertFalse(prefs.contains("pass")); assertFalse(prefs.contains("user"))
        assertEquals(CredStore.Loaded.Ok(CredStore.Creds("user1", "old-plain")), CredStore.load(app))
    }
}
