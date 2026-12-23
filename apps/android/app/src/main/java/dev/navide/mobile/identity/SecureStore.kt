package dev.navide.mobile.identity

import android.content.Context
import android.content.SharedPreferences
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyPermanentlyInvalidatedException
import android.security.keystore.KeyProperties
import dev.navide.mobile.cloud.CloudCredential
import dev.navide.mobile.cloud.CloudStore
import dev.navide.mobile.crypto.fromBase64Url
import dev.navide.mobile.crypto.toBase64Url
import dev.navide.mobile.unpair.PendingUnpair
import dev.navide.mobile.unpair.UnpairStore
import dev.navide.mobile.unpair.decodePendingUnpairs
import dev.navide.mobile.unpair.encodePendingUnpairs
import dev.navide.mobile.widgets.WidgetKeyRecord
import java.security.KeyStore
import java.security.SecureRandom
import javax.crypto.AEADBadTagException
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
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

/** Every write is on disk when it returns: a commit() that fails throws, never passes for done. */
internal fun SharedPreferences.Editor.commitOrThrow() = check(commit()) { "not written" }

/** What [SecureStore] holds for the phone's signing secret. */
internal sealed interface StoredSecret {
    data object None : StoredSecret

    /** Stored but never readable again; [raw] is the stored value as it is. */
    class Unreadable(val raw: String, val keystoreInvalid: Boolean = false) : StoredSecret

    class Value(val bytes: ByteArray) : StoredSecret
}

/**
 * The phone's signing secret. None stored: made and saved. One that can never
 * be read again, in the order the app moves damaged pairing data aside: [markLost]
 * first (the pairings read as lost), then [moveAside] (the stored value kept
 * as it is), then a new one made and saved; a step that throws stops there,
 * and the next call tries again. A stored one that cannot be read now throws
 * out of [read] and is never replaced.
 */
internal fun loadOrMakeSecret(
    read: () -> StoredSecret,
    markLost: () -> Unit,
    moveAside: (StoredSecret.Unreadable) -> Unit,
    make: () -> ByteArray,
    save: (ByteArray) -> Unit,
): ByteArray = when (val stored = read()) {
    is StoredSecret.Value -> stored.bytes
    StoredSecret.None -> make().also(save)
    is StoredSecret.Unreadable -> {
        markLost()
        moveAside(stored)
        make().also(save)
    }
}

/**
 * This phone's signing key, read or made once and then kept. While it cannot
 * be read or saved, [get] is null and the next call tries again.
 */
internal class PhoneKeyCache(private val load: () -> PhoneKeys) {
    private var keys: PhoneKeys? = null

    @Synchronized
    fun get(): PhoneKeys? = keys ?: try {
        load().also { keys = it }
    } catch (_: Exception) {
        null
    }

    companion object {
        @Volatile
        private var shared: PhoneKeyCache? = null

        /**
         * Set by the app: marks every pairing as needing to pair again. Without
         * it (a widget job alone) a secret that can never be read is left as
         * it is, with no key, until the app opens.
         */
        @Volatile
        var markPairingsLost: (() -> Unit)? = null

        /** One per process: the app, its transport's hello and the widget catch-up all read the key through it. */
        fun shared(context: Context): PhoneKeyCache = shared ?: synchronized(this) {
            val app = context.applicationContext
            shared ?: PhoneKeyCache {
                SecureStore(app).loadOrCreateKeys { (markPairingsLost ?: error("the app is not running"))() }
            }.also { shared = it }
        }
    }
}

class SecureStore(context: Context) : UnpairStore, CloudStore {
    private val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
    private val random = SecureRandom()

    /**
     * Through [PhoneKeyCache.shared] only, so every reader holds the same key.
     * [markLost] runs before a stored secret that can never be read again is replaced.
     */
    fun loadOrCreateKeys(markLost: () -> Unit): PhoneKeys = PhoneKeys(
        loadOrMakeSecret(::readSecret, markLost, ::moveSecretAside, { ByteArray(32).also(random::nextBytes) }) { write(SECRET_KEY, it) },
    )

    /**
     * Unreadable for good: not base64url, too short, an invalidated Keystore
     * key, a tag that does not match (the Keystore key was lost), the wrong
     * length. Any other failure (a Keystore that is busy or locked, an I/O
     * error) throws.
     */
    private fun readSecret(): StoredSecret {
        val stored = prefs.getString(SECRET_KEY, null) ?: return StoredSecret.None
        val sealed = try {
            fromBase64Url(stored)
        } catch (_: IllegalArgumentException) {
            return StoredSecret.Unreadable(stored)
        }
        if (sealed.size < IV_BYTES + 16) return StoredSecret.Unreadable(stored)
        val cipher = Cipher.getInstance(TRANSFORMATION)
        try {
            cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, sealed, 0, IV_BYTES))
        } catch (_: KeyPermanentlyInvalidatedException) {
            return StoredSecret.Unreadable(stored, keystoreInvalid = true)
        }
        val plain = try {
            cipher.doFinal(sealed, IV_BYTES, sealed.size - IV_BYTES)
        } catch (_: AEADBadTagException) {
            return StoredSecret.Unreadable(stored)
        }
        return if (plain.size == 32) StoredSecret.Value(plain) else StoredSecret.Unreadable(stored)
    }

    /** The stored value, byte for byte, under `<key>.unreadable-<ms>`; an invalidated Keystore key goes so a new one is made. */
    private fun moveSecretAside(stored: StoredSecret.Unreadable) {
        prefs.edit().putString("$SECRET_KEY.unreadable-${System.currentTimeMillis()}", stored.raw).commitOrThrow()
        if (stored.keystoreInvalid) KeyStore.getInstance(KEYSTORE).apply { load(null) }.deleteEntry(KEY_ALIAS)
    }

    /** Every credential, first one first; empty when none or unreadable. One stored without `pairings` reads as one. */
    fun loadCredentials(): List<Credential> {
        val raw = read(CREDENTIAL) ?: return emptyList()
        return decodePairings(raw.toString(Charsets.UTF_8))
    }

    /** An empty list deletes the item. */
    fun saveCredentials(credentials: List<Credential>) {
        val stored = StoredPairings.of(credentials)
        if (stored == null) prefs.edit().remove(CREDENTIAL).commitOrThrow() else write(CREDENTIAL, encodePairings(stored).toByteArray(Charsets.UTF_8))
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
        if (ids.isEmpty()) prefs.edit().remove(WIDGET_REMOVED).commitOrThrow() else write(WIDGET_REMOVED, Json.encodeToString(ids).toByteArray(Charsets.UTF_8))
    }

    /** The phone's X25519 widget key-exchange private key: made once, kept until this phone leaves. */
    fun loadOrCreateWidgetExchangeKey(): ByteArray {
        read(WIDGET_EXCHANGE_KEY)?.let { if (it.size == 32) return it }
        val priv = X25519PrivateKeyParameters(random).encoded
        write(WIDGET_EXCHANGE_KEY, priv)
        return priv
    }

    /** Used on unpair and when a desktop removes this phone; the kept conversations and widget keys go too. The phone key stays. */
    fun clearCredential() {
        prefs.edit().remove(CREDENTIAL).remove(HISTORY).remove(WIDGET_REMOVED).withoutWidgetKeys().commitOrThrow()
    }

    /** Needs to pair another computer: K with its epoch goes; the X25519 widget key stays. */
    fun clearWidgetContentKey() {
        prefs.edit().remove(WIDGET_KEY).commitOrThrow()
    }

    /** After signing out of Navide Cloud or deleting the account: K with its epoch and the X25519 widget key go. */
    fun clearWidgetKeys() {
        prefs.edit().withoutWidgetKeys().commitOrThrow()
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
        prefs.edit().remove(CLOUD).commitOrThrow()
    }

    override fun loadPendingLogout(): String? = read(CLOUD_LOGOUT)?.toString(Charsets.UTF_8)?.takeIf { it.isNotEmpty() }

    override fun savePendingLogout(token: String) {
        write(CLOUD_LOGOUT, token.toByteArray(Charsets.UTF_8))
    }

    override fun clearPendingLogout() {
        prefs.edit().remove(CLOUD_LOGOUT).commitOrThrow()
    }

    /** In one write: the pending unpair record in, the credential, the kept conversations and the widget keys out. */
    override fun replacePairing(pending: List<PendingUnpair>) {
        prefs.edit().putString(PENDING_UNPAIR, seal(encodePendingUnpairs(pending).toByteArray(Charsets.UTF_8)))
            .remove(CREDENTIAL).remove(HISTORY).remove(WIDGET_REMOVED).withoutWidgetKeys().commitOrThrow()
    }

    /** In one write: the credentials left and the pending unpair records. */
    override fun keepPairings(credentials: List<Credential>, pending: List<PendingUnpair>) {
        val stored = StoredPairings.of(credentials)
        prefs.edit().putString(PENDING_UNPAIR, seal(encodePendingUnpairs(pending).toByteArray(Charsets.UTF_8))).apply {
            if (stored == null) remove(CREDENTIAL) else putString(CREDENTIAL, seal(encodePairings(stored).toByteArray(Charsets.UTF_8)))
        }.commitOrThrow()
    }

    override fun loadPendingUnpairs(): List<PendingUnpair> = decodePendingUnpairs(read(PENDING_UNPAIR)?.toString(Charsets.UTF_8))

    override fun savePendingUnpairs(pending: List<PendingUnpair>) {
        if (pending.isEmpty()) prefs.edit().remove(PENDING_UNPAIR).commitOrThrow()
        else write(PENDING_UNPAIR, encodePendingUnpairs(pending).toByteArray(Charsets.UTF_8))
    }

    private fun write(name: String, plain: ByteArray) {
        prefs.edit().putString(name, seal(plain)).commitOrThrow()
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
    }
}
