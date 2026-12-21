package dev.navide.mobile.identity

import android.content.Context
import android.content.SharedPreferences
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import dev.navide.mobile.cloud.CloudCredential
import dev.navide.mobile.cloud.CloudStore
import dev.navide.mobile.crypto.fromBase64Url
import dev.navide.mobile.crypto.toBase64Url
import dev.navide.mobile.e2e.E2eKeyPair
import dev.navide.mobile.e2e.E2ePin
import dev.navide.mobile.unpair.PendingUnpair
import dev.navide.mobile.unpair.UnpairStore
import dev.navide.mobile.unpair.decodePendingUnpairs
import dev.navide.mobile.unpair.encodePendingUnpairs
import dev.navide.mobile.widgets.WidgetKeyRecord
import java.security.KeyStore
import java.security.SecureRandom
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import org.bouncycastle.crypto.params.X25519PrivateKeyParameters

/**
 * Everything this phone keeps — its private key, the credential a desktop
 * issued and its conversations — is encrypted with an AES-GCM key that lives in Android Keystore and
 * never leaves the device. App data is excluded from backup and transfer.
 */
private val pairingsJson = Json { ignoreUnknownKeys = true }

/** Unreadable data is no credential. */
fun decodePairings(raw: String): List<Credential> = runCatching { pairingsJson.decodeFromString<StoredPairings>(raw).all }.getOrDefault(emptyList())

fun encodePairings(stored: StoredPairings): String = pairingsJson.encodeToString(stored)

/** A pin goes with its pairing: unpairing drops it, pairing again starts with a new phoneId and none. */
fun pinsOfPairings(pins: Map<String, E2ePin>, credentials: List<Credential>): Map<String, E2ePin> {
    val ids = credentials.map { it.phoneId }.toSet()
    return pins.filterKeys { it in ids }
}

class SecureStore(context: Context) : UnpairStore, CloudStore {
    private val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
    private val random = SecureRandom()

    fun loadOrCreateKeys(): PhoneKeys {
        read(SECRET_KEY)?.let { if (it.size == 32) return PhoneKeys(it) }
        val secret = ByteArray(32).also(random::nextBytes)
        write(SECRET_KEY, secret)
        return PhoneKeys(secret)
    }

    /** Every credential, first one first; empty when none or unreadable. One stored without `pairings` reads as one. */
    fun loadCredentials(): List<Credential> {
        val raw = read(CREDENTIAL) ?: return emptyList()
        return decodePairings(raw.toString(Charsets.UTF_8))
    }

    /** An empty list deletes the item. */
    fun saveCredentials(credentials: List<Credential>) {
        val stored = StoredPairings.of(credentials)
        if (stored == null) prefs.edit().remove(CREDENTIAL).commit() else write(CREDENTIAL, encodePairings(stored).toByteArray(Charsets.UTF_8))
        keepE2ePins(credentials)
    }

    /** The conversations kept on this phone, as JSON; null when none or unreadable. */
    fun loadHistory(): String? = read(HISTORY)?.toString(Charsets.UTF_8)

    fun saveHistory(json: String) {
        write(HISTORY, json.toByteArray(Charsets.UTF_8))
    }

    /** The account's widget content key K with its epoch and the account signing public key; null until a paired computer gave it. */
    fun loadWidgetKey(): WidgetKeyRecord? {
        val raw = read(WIDGET_KEY) ?: return null
        return try {
            Json.decodeFromString<WidgetKeyRecord>(raw.toString(Charsets.UTF_8))
        } catch (_: Exception) {
            null
        }
    }

    fun saveWidgetKey(record: WidgetKeyRecord) {
        write(WIDGET_KEY, Json.encodeToString(record).toByteArray(Charsets.UTF_8))
    }

    /** The computers removed from the account, oldest first (the phone's own `removed`); kept with the pairings. */
    fun loadWidgetRemoved(): List<String> {
        val raw = read(WIDGET_REMOVED) ?: return emptyList()
        return runCatching { Json.decodeFromString<List<String>>(raw.toString(Charsets.UTF_8)) }.getOrDefault(emptyList())
    }

    fun saveWidgetRemoved(ids: List<String>) {
        if (ids.isEmpty()) prefs.edit().remove(WIDGET_REMOVED).commit() else write(WIDGET_REMOVED, Json.encodeToString(ids).toByteArray(Charsets.UTF_8))
    }

    /** The phone's X25519 widget key-exchange private key: made once, kept until this phone leaves. */
    fun loadOrCreateWidgetExchangeKey(): ByteArray {
        read(WIDGET_EXCHANGE_KEY)?.let { if (it.size == 32) return it }
        val priv = X25519PrivateKeyParameters(random).encoded
        write(WIDGET_EXCHANGE_KEY, priv)
        return priv
    }

    /**
     * The phone's X25519 E2E key (plan 0-2-59_56ea32, 1.1): made once, shared by every pairing,
     * kept until the app data goes. A separate entry from the widget key; only the main app's
     * E2E module ([dev.navide.mobile.e2e.PhoneE2e]) reads it, never widget code.
     */
    fun loadOrCreateE2eKey(now: () -> Long = System::currentTimeMillis): E2eKeyPair {
        read(E2E_KEY)?.let { raw ->
            runCatching { Json.decodeFromString<StoredE2eKey>(raw.toString(Charsets.UTF_8)) }.getOrNull()?.let { k ->
                val priv = runCatching { fromBase64Url(k.priv) }.getOrNull()
                if (priv != null && priv.size == 32 && k.at > 0) return E2eKeyPair(priv, k.at)
            }
        }
        val pair = E2eKeyPair.generate(now(), random)
        write(E2E_KEY, Json.encodeToString(StoredE2eKey(toBase64Url(pair.privateKey), pair.createdAt)).toByteArray(Charsets.UTF_8))
        return pair
    }

    /** The pairing's E2E pin (1.4), by phoneId; null when never pinned or unreadable. */
    fun loadE2ePin(phoneId: String): E2ePin? = synchronized(pinLock) { loadE2ePins()[phoneId] }

    fun saveE2ePin(phoneId: String, pin: E2ePin) = synchronized(pinLock) {
        writeE2ePins(loadE2ePins() + (phoneId to pin))
    }

    private val pinLock = Any()

    private fun loadE2ePins(): Map<String, E2ePin> {
        val raw = read(E2E_PINS) ?: return emptyMap()
        return runCatching { Json.decodeFromString<Map<String, E2ePin>>(raw.toString(Charsets.UTF_8)) }.getOrDefault(emptyMap())
    }

    private fun writeE2ePins(pins: Map<String, E2ePin>) {
        if (pins.isEmpty()) prefs.edit().remove(E2E_PINS).commit() else write(E2E_PINS, Json.encodeToString(pins).toByteArray(Charsets.UTF_8))
    }

    private fun keepE2ePins(credentials: List<Credential>) = synchronized(pinLock) {
        val pins = loadE2ePins()
        val kept = pinsOfPairings(pins, credentials)
        if (kept != pins) writeE2ePins(kept)
    }

    /** Used on unpair and when a desktop removes this phone; the kept conversations and widget keys go too. The phone key stays. */
    fun clearCredential() {
        prefs.edit().remove(CREDENTIAL).remove(HISTORY).remove(WIDGET_REMOVED).remove(E2E_PINS).withoutWidgetKeys().commit()
    }

    /** Needs to pair another computer: K with its epoch goes; the X25519 widget key stays. */
    fun clearWidgetContentKey() {
        prefs.edit().remove(WIDGET_KEY).commit()
    }

    /** After signing out of Navide Cloud or deleting the account: K with its epoch and the X25519 widget key go. */
    fun clearWidgetKeys() {
        prefs.edit().withoutWidgetKeys().commit()
    }

    private fun SharedPreferences.Editor.withoutWidgetKeys() = remove(WIDGET_KEY).remove(WIDGET_EXCHANGE_KEY)

    /** This phone's Navide Cloud sign-in; null when signed out. */
    override fun loadCloudCredential(): CloudCredential? {
        val raw = read(CLOUD) ?: return null
        return try {
            Json.decodeFromString<CloudCredential>(raw.toString(Charsets.UTF_8))
        } catch (_: Exception) {
            null
        }
    }

    override fun saveCloudCredential(credential: CloudCredential) {
        write(CLOUD, Json.encodeToString(credential).toByteArray(Charsets.UTF_8))
    }

    override fun clearCloudCredential() {
        prefs.edit().remove(CLOUD).commit()
    }

    override fun loadPendingLogout(): String? = read(CLOUD_LOGOUT)?.toString(Charsets.UTF_8)?.takeIf { it.isNotEmpty() }

    override fun savePendingLogout(token: String) {
        write(CLOUD_LOGOUT, token.toByteArray(Charsets.UTF_8))
    }

    override fun clearPendingLogout() {
        prefs.edit().remove(CLOUD_LOGOUT).commit()
    }

    /** In one write: the pending unpair record in, the credential, the kept conversations and the widget keys out. */
    override fun replacePairing(pending: List<PendingUnpair>) {
        prefs.edit().putString(PENDING_UNPAIR, seal(encodePendingUnpairs(pending).toByteArray(Charsets.UTF_8)))
            .remove(CREDENTIAL).remove(HISTORY).remove(WIDGET_REMOVED).remove(E2E_PINS).withoutWidgetKeys().commit()
    }

    /** In one write: the credentials left and the pending unpair records. */
    override fun keepPairings(credentials: List<Credential>, pending: List<PendingUnpair>) {
        val stored = StoredPairings.of(credentials)
        prefs.edit().putString(PENDING_UNPAIR, seal(encodePendingUnpairs(pending).toByteArray(Charsets.UTF_8))).apply {
            if (stored == null) remove(CREDENTIAL) else putString(CREDENTIAL, seal(encodePairings(stored).toByteArray(Charsets.UTF_8)))
        }.commit()
        keepE2ePins(credentials)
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
        const val WIDGET_EXCHANGE_KEY = "navide.phone.widgetExchangeKey"
        const val WIDGET_REMOVED = "navide.phone.widgetRemoved"
        const val CLOUD = "navide.phone.cloud"
        const val CLOUD_LOGOUT = "navide.phone.cloudLogout"
        const val E2E_KEY = "navide.phone.e2eKey"
        const val E2E_PINS = "navide.phone.e2ePins"
    }
}

/** [at]: when the key was made, epoch ms (`encKeyAt`). */
@Serializable
private class StoredE2eKey(val priv: String, val at: Long)
