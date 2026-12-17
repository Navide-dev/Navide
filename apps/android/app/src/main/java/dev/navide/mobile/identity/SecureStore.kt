package dev.navide.mobile.identity

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import dev.navide.mobile.crypto.fromBase64Url
import dev.navide.mobile.crypto.toBase64Url
import dev.navide.mobile.unpair.PendingUnpair
import dev.navide.mobile.unpair.UnpairStore
import dev.navide.mobile.unpair.decodePendingUnpairs
import dev.navide.mobile.unpair.encodePendingUnpairs
import java.security.KeyStore
import java.security.SecureRandom
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import kotlinx.serialization.json.Json

/**
 * Everything this phone keeps — its private key, the credential a desktop
 * issued and its conversations — is encrypted with an AES-GCM key that lives in Android Keystore and
 * never leaves the device. App data is excluded from backup and transfer.
 */
class SecureStore(context: Context) : UnpairStore {
    private val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
    private val random = SecureRandom()

    fun loadOrCreateKeys(): PhoneKeys {
        read(SECRET_KEY)?.let { if (it.size == 32) return PhoneKeys(it) }
        val secret = ByteArray(32).also(random::nextBytes)
        write(SECRET_KEY, secret)
        return PhoneKeys(secret)
    }

    fun loadCredential(): Credential? {
        val raw = read(CREDENTIAL) ?: return null
        return try {
            Json.decodeFromString<Credential>(raw.toString(Charsets.UTF_8))
        } catch (_: Exception) {
            null
        }
    }

    fun saveCredential(credential: Credential) {
        write(CREDENTIAL, Json.encodeToString(credential).toByteArray(Charsets.UTF_8))
    }

    /** The conversations kept on this phone, as JSON; null when none or unreadable. */
    fun loadHistory(): String? = read(HISTORY)?.toString(Charsets.UTF_8)

    fun saveHistory(json: String) {
        write(HISTORY, json.toByteArray(Charsets.UTF_8))
    }

    /** The account's widget content key K, given by a paired computer; null until then. */
    fun loadWidgetKey(): ByteArray? = read(WIDGET_KEY)?.takeIf { it.size == 32 }

    fun saveWidgetKey(key: ByteArray) {
        write(WIDGET_KEY, key)
    }

    /** Used on unpair and when a desktop removes this phone; the kept conversations go too. The phone key stays. */
    fun clearCredential() {
        prefs.edit().remove(CREDENTIAL).remove(HISTORY).commit()
    }

    /** In one write: the pending unpair record in, the credential and the kept conversations out. */
    override fun replacePairing(pending: List<PendingUnpair>) {
        prefs.edit().putString(PENDING_UNPAIR, seal(encodePendingUnpairs(pending).toByteArray(Charsets.UTF_8)))
            .remove(CREDENTIAL).remove(HISTORY).commit()
    }

    override fun loadPendingUnpairs(): List<PendingUnpair> = decodePendingUnpairs(read(PENDING_UNPAIR)?.toString(Charsets.UTF_8))

    override fun savePendingUnpairs(pending: List<PendingUnpair>) {
        if (pending.isEmpty()) prefs.edit().remove(PENDING_UNPAIR).commit()
        else write(PENDING_UNPAIR, encodePendingUnpairs(pending).toByteArray(Charsets.UTF_8))
    }

    private fun write(name: String, plain: ByteArray) {
        prefs.edit().putString(name, seal(plain)).commit()
    }

    private fun seal(plain: ByteArray): String {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, key())
        return toBase64Url(cipher.iv + cipher.doFinal(plain))
    }

    /** Null when missing or no longer readable (e.g. the Keystore key was reset). */
    private fun read(name: String): ByteArray? {
        val stored = prefs.getString(name, null) ?: return null
        return try {
            val sealed = fromBase64Url(stored)
            val cipher = Cipher.getInstance(TRANSFORMATION)
            cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, sealed, 0, IV_BYTES))
            cipher.doFinal(sealed, IV_BYTES, sealed.size - IV_BYTES)
        } catch (_: Exception) {
            null
        }
    }

    private fun key(): SecretKey {
        val ks = KeyStore.getInstance(KEYSTORE).apply { load(null) }
        (ks.getKey(KEY_ALIAS, null) as? SecretKey)?.let { return it }
        val gen = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, KEYSTORE)
        gen.init(
            KeyGenParameterSpec.Builder(KEY_ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .build(),
        )
        return gen.generateKey()
    }

    private companion object {
        const val PREFS = "navide.secure"
        const val KEYSTORE = "AndroidKeyStore"
        const val KEY_ALIAS = "navide.store"
        const val TRANSFORMATION = "AES/GCM/NoPadding"
        const val IV_BYTES = 12
        const val SECRET_KEY = "navide.phone.secret"
        const val CREDENTIAL = "navide.phone.credential"
        const val HISTORY = "navide.phone.history"
        const val PENDING_UNPAIR = "navide.phone.pendingUnpair"
        const val WIDGET_KEY = "navide.phone.widgetKey"
    }
}
