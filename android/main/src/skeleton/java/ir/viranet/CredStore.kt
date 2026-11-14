package ir.viranet

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import org.json.JSONObject
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * The account username/password saved on this phone after a backend-confirmed login, so reopening the app goes
 * straight to the connect screen until the user taps «خروج».
 *
 * At rest the pair is one AES-256-GCM blob in its own private preferences file; the key lives in AndroidKeyStore
 * (never leaves the secure hardware/keystore, not exported, not in backups). Nothing here is ever logged.
 * If the key is gone or invalid (restore to a new phone, keystore reset) the blob cannot be opened: [load] returns
 * [Loaded.Broken], the caller wipes it and shows the login screen.
 */
object CredStore {
    /** [group]: server group of the account from the last backend-confirmed login ("mr"/"s1s7"), "" if unknown. */
    data class Creds(val user: String, val pass: String, val group: String = "") {
        override fun toString() = "Creds(user=$user, pass=***, group=$group)"
    }

    sealed class Loaded {
        data class Ok(val creds: Creds) : Loaded()
        object None : Loaded()
        object Broken : Loaded()
    }

    /** Encrypts/decrypts the blob. Production: [KeystoreCrypto]. Unit tests swap in a software key. */
    interface Crypto {
        fun encrypt(plain: ByteArray): ByteArray
        fun decrypt(blob: ByteArray): ByteArray
        /** Deletes the key; every existing blob becomes unreadable. */
        fun destroy()
    }

    const val PREFS = "vira_secure"
    private const val BLOB = "cred_v1"
    private const val VERSION: Byte = 1

    @Volatile var crypto: Crypto = KeystoreCrypto

    private fun sp(c: Context) = c.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    fun has(c: Context) = sp(c).contains(BLOB)

    /** Saves the pair; false when the keystore refused (the caller keeps it in memory for this run only). */
    fun save(c: Context, user: String, pass: String, group: String = ""): Boolean = try {
        val plain = JSONObject().put("u", user).put("p", pass).put("g", group).toString().toByteArray(Charsets.UTF_8)
        val blob = byteArrayOf(VERSION) + crypto.encrypt(plain)
        sp(c).edit().putString(BLOB, Base64.encodeToString(blob, Base64.NO_WRAP)).commit()
    } catch (_: Exception) {
        sp(c).edit().remove(BLOB).commit(); false
    }

    fun load(c: Context): Loaded {
        val s = sp(c).getString(BLOB, null) ?: return Loaded.None
        return try {
            val blob = Base64.decode(s, Base64.NO_WRAP)
            if (blob.isEmpty() || blob[0] != VERSION) return Loaded.Broken
            val j = JSONObject(String(crypto.decrypt(blob.copyOfRange(1, blob.size)), Charsets.UTF_8))
            val u = j.optString("u"); val p = j.optString("p")
            if (u.isBlank() || p.isEmpty()) Loaded.Broken else Loaded.Ok(Creds(u, p, j.optString("g")))
        } catch (_: Exception) { Loaded.Broken }
    }

    /** Removes the saved pair and the keystore key (logout, or a blob that can no longer be opened). */
    fun clear(c: Context) {
        sp(c).edit().clear().commit()
        try { crypto.destroy() } catch (_: Exception) {}
    }

    /**
     * Builds up to 0.4.8 kept "user"/"pass" in plain preferences. Move them into the encrypted store once and
     * delete the plain copy either way.
     */
    fun migrateLegacy(c: Context, prefs: android.content.SharedPreferences) {
        val u = prefs.getString("user", null); val p = prefs.getString("pass", null)
        if (u == null && p == null) return
        if (!u.isNullOrBlank() && !p.isNullOrEmpty() && !has(c)) save(c, u, p)
        prefs.edit().remove("user").remove("pass").commit()
    }

    /** AES-256-GCM key in AndroidKeyStore (API 23+), created on first save. */
    object KeystoreCrypto : Crypto {
        private const val ALIAS = "viranet_cred_v1"
        private const val STORE = "AndroidKeyStore"

        private fun ks() = KeyStore.getInstance(STORE).apply { load(null) }

        private fun key(create: Boolean): SecretKey {
            (ks().getKey(ALIAS, null) as? SecretKey)?.let { return it }
            if (!create) throw IllegalStateException("no key")
            val g = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, STORE)
            g.init(KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .setRandomizedEncryptionRequired(true)
                .build())
            return g.generateKey()
        }

        override fun encrypt(plain: ByteArray): ByteArray {
            val cph = Cipher.getInstance("AES/GCM/NoPadding")
            cph.init(Cipher.ENCRYPT_MODE, key(true))
            val iv = cph.iv
            return byteArrayOf(iv.size.toByte()) + iv + cph.doFinal(plain)
        }

        override fun decrypt(blob: ByteArray): ByteArray {
            val n = blob[0].toInt()
            require(n in 12..16 && blob.size > 1 + n)
            val cph = Cipher.getInstance("AES/GCM/NoPadding")
            cph.init(Cipher.DECRYPT_MODE, key(false), GCMParameterSpec(128, blob, 1, n))
            return cph.doFinal(blob, 1 + n, blob.size - 1 - n)
        }

        override fun destroy() { ks().deleteEntry(ALIAS) }
    }
}
