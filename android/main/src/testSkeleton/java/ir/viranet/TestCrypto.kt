package ir.viranet

import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** Robolectric has no AndroidKeyStore: same AES-256-GCM blob format with an in-memory key. */
class TestCrypto : CredStore.Crypto {
    var key: SecretKey? = null
    var failEncrypt = false
    override fun encrypt(plain: ByteArray): ByteArray {
        if (failEncrypt) throw java.security.KeyStoreException("test: keystore unavailable")
        val k = key ?: KeyGenerator.getInstance("AES").apply { init(256) }.generateKey().also { key = it }
        val c = Cipher.getInstance("AES/GCM/NoPadding"); c.init(Cipher.ENCRYPT_MODE, k)
        return byteArrayOf(c.iv.size.toByte()) + c.iv + c.doFinal(plain)
    }
    override fun decrypt(blob: ByteArray): ByteArray {
        val k = key ?: throw IllegalStateException("no key")
        val n = blob[0].toInt()
        val c = Cipher.getInstance("AES/GCM/NoPadding"); c.init(Cipher.DECRYPT_MODE, k, GCMParameterSpec(128, blob, 1, n))
        return c.doFinal(blob, 1 + n, blob.size - 1 - n)
    }
    override fun destroy() { key = null }
}
