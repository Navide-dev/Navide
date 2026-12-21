package dev.navide.mobile.e2e.store

import android.content.Context
import android.content.SharedPreferences
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import dev.navide.mobile.crypto.fromBase64Url
import dev.navide.mobile.crypto.toBase64Url
import dev.navide.mobile.e2e.E2eKeyPair
import dev.navide.mobile.e2e.E2ePin
import dev.navide.mobile.e2e.E2eRead
import java.security.KeyStore
import java.security.SecureRandom
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

/** Sealed entries by name: null when absent; throws when present but unreadable. */
interface SealedBox {
    fun get(name: String): ByteArray?

    fun put(name: String, plain: ByteArray)

    fun remove(name: String)
}

/**
 * The phone's E2E private key and its pins (plan 0-2-59_56ea32, 1.1 and 1.4), in
 * their own preferences file under their own Keystore key. Only the main app
 * opens it: widget code never references this package.
 *
 * Absent and unreadable are different answers. Unreadable is never written
 * over: no new key replaces one that cannot be read, and no pin is saved over
 * pins that cannot be read.
 */
class E2eStore(private val box: SealedBox) {
    private val lock = Any()

    /** The key, made once when absent; null when one is stored but cannot be read. */
    fun loadOrCreateKey(now: () -> Long = System::currentTimeMillis, random: SecureRandom = SecureRandom()): E2eKeyPair? = synchronized(lock) {
        when (val r = readKey()) {
            is E2eRead.Value -> r.value
            E2eRead.Unreadable -> null
            E2eRead.Absent -> E2eKeyPair.generate(now(), random).also {
                box.put(KEY, Json.encodeToString(StoredE2eKey(toBase64Url(it.privateKey), it.createdAt)).toByteArray(Charsets.UTF_8))
            }
        }
    }

    fun loadPin(phoneId: String): E2eRead<E2ePin> = synchronized(lock) {
        when (val all = readPins()) {
            is E2eRead.Value -> all.value[phoneId]?.let { E2eRead.Value(it) } ?: E2eRead.Absent
            E2eRead.Absent -> E2eRead.Absent
            E2eRead.Unreadable -> E2eRead.Unreadable
        }
    }

    /** False, writing nothing, when the stored pins cannot be read. */
    fun savePin(phoneId: String, pin: E2ePin): Boolean = synchronized(lock) {
        val pins = when (val all = readPins()) {
            is E2eRead.Value -> all.value
            E2eRead.Absent -> emptyMap()
            E2eRead.Unreadable -> return false
        }
        box.put(PINS, Json.encodeToString(pins + (phoneId to pin)).toByteArray(Charsets.UTF_8))
        true
    }

    /** A pin goes with its pairing: keeps only [phoneIds]'. Nothing changes when the pins cannot be read. */
    fun keepPins(phoneIds: Set<String>) = synchronized(lock) {
        val pins = (readPins() as? E2eRead.Value)?.value ?: return@synchronized
        val kept = pins.filterKeys { it in phoneIds }
        if (kept == pins) return@synchronized
        if (kept.isEmpty()) box.remove(PINS) else box.put(PINS, Json.encodeToString(kept).toByteArray(Charsets.UTF_8))
    }

    private fun readKey(): E2eRead<E2eKeyPair> {
        val raw = read(KEY) ?: return E2eRead.Absent
        val pair = (raw as? E2eRead.Value)?.value?.let { bytes ->
            runCatching {
                val k = Json.decodeFromString<StoredE2eKey>(bytes.toString(Charsets.UTF_8))
                val priv = fromBase64Url(k.priv)
                if (priv.size == 32 && k.at > 0) E2eKeyPair(priv, k.at) else null
            }.getOrNull()
        }
        return if (pair != null) E2eRead.Value(pair) else E2eRead.Unreadable
    }

    private fun readPins(): E2eRead<Map<String, E2ePin>> {
        val raw = read(PINS) ?: return E2eRead.Absent
        val pins = (raw as? E2eRead.Value)?.value?.let { bytes ->
            runCatching { Json.decodeFromString<Map<String, E2ePin>>(bytes.toString(Charsets.UTF_8)) }.getOrNull()
        }
        return if (pins != null) E2eRead.Value(pins) else E2eRead.Unreadable
    }

    /** Null when absent. */
    private fun read(name: String): E2eRead<ByteArray>? =
        try {
            box.get(name)?.let { E2eRead.Value(it) }
        } catch (_: Exception) {
            E2eRead.Unreadable
        }

    companion object {
        private const val KEY = "e2eKey"
        private const val PINS = "e2ePins"

        fun open(context: Context): E2eStore = E2eStore(KeystoreBox(context.getSharedPreferences("navide.e2e", Context.MODE_PRIVATE)))
    }
}

/** [at]: when the key was made, epoch ms (`encKeyAt`). */
@Serializable
private class StoredE2eKey(val priv: String, val at: Long)

/** AES-GCM under a Keystore key of its own, which never leaves the device. */
private class KeystoreBox(private val prefs: SharedPreferences) : SealedBox {
    override fun get(name: String): ByteArray? {
        val stored = prefs.getString(name, null) ?: return null
        val sealed = fromBase64Url(stored)
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, sealed, 0, IV_BYTES))
        return cipher.doFinal(sealed, IV_BYTES, sealed.size - IV_BYTES)
    }

    override fun put(name: String, plain: ByteArray) {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, key())
        prefs.edit().putString(name, toBase64Url(cipher.iv + cipher.doFinal(plain))).commit()
    }

    override fun remove(name: String) {
        prefs.edit().remove(name).commit()
    }

    private fun key(): SecretKey {
        val ks = KeyStore.getInstance(KEYSTORE).apply { load(null) }
        (ks.getKey(ALIAS, null) as? SecretKey)?.let { return it }
        val gen = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, KEYSTORE)
        gen.init(
            KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .build(),
        )
        return gen.generateKey()
    }

    private companion object {
        const val KEYSTORE = "AndroidKeyStore"
        const val ALIAS = "navide.e2e"
        const val TRANSFORMATION = "AES/GCM/NoPadding"
        const val IV_BYTES = 12
    }
}
