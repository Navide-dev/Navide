package dev.navide.mobile.e2e.store

import android.content.Context
import android.content.SharedPreferences
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyPermanentlyInvalidatedException
import android.security.keystore.KeyProperties
import dev.navide.mobile.crypto.fromBase64Url
import dev.navide.mobile.crypto.toBase64Url
import dev.navide.mobile.e2e.E2eKeyPair
import dev.navide.mobile.e2e.E2ePin
import dev.navide.mobile.e2e.E2eRead
import java.security.KeyStore
import java.security.SecureRandom
import javax.crypto.AEADBadTagException
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

/** Sealed entries by name. */
interface SealedBox {
    /** The stored text, still sealed; null when absent. Throws when it cannot be read now. */
    fun raw(name: String): String?

    /** Opens [raw]: throws [E2eDamaged] when its content is bad, anything else when it cannot be opened now. */
    fun open(raw: String): ByteArray

    /** Every write is on disk when it returns; it throws when it is not. */
    fun put(name: String, plain: ByteArray)

    /** Stores [raw] as it is, unsealed: a moved-aside entry, or a plain flag. */
    fun putRaw(name: String, raw: String)

    fun remove(name: String)
}

/** A stored entry that was read but whose content is bad: it will never open. */
class E2eDamaged(cause: Throwable? = null) : Exception(cause)

/**
 * The phone's E2E private key and its pins (plan 0-2-59_56ea32, 1.1 and 1.4), in
 * their own preferences file under their own Keystore key. Only the main app
 * opens it: widget code never references this package.
 *
 * Absent and unreadable are different answers. Unreadable (it could not be
 * read now) is never written over: no new key replaces one that cannot be read,
 * and no pin is saved over pins that cannot be read. Damaged (read, but its
 * content is bad) is moved aside as it is, to `<name>.unreadable-<ms>`; a new
 * key is made, and [rebuiltNotice] is set until [dismissRebuiltNotice].
 *
 * A pinned computer never falls back to "never pinned": damaged pins (or a
 * damaged key, which the computers pinned too) set a lost marker, and every
 * pairing held at that time reads as [E2eRead.Lost] until it is paired again
 * or unpaired. Damaged data cannot say which pairings had pins, so the marker
 * holds them all: `{"lost":null}` (every pairing but those [repaired] since)
 * until [keepPins] names the pairings held, then `{"lost":[phoneIds]}`,
 * shrinking as they leave; gone once empty.
 */
class E2eStore(private val box: SealedBox, private val clock: () -> Long = System::currentTimeMillis) {
    private val lock = Any()

    /** True after a damaged entry was rebuilt, until [dismissRebuiltNotice]. */
    fun rebuiltNotice(): Boolean = synchronized(lock) { runCatching { box.raw(REBUILT) != null }.getOrDefault(false) }

    fun dismissRebuiltNotice() = synchronized(lock) { box.remove(REBUILT) }

    /** The key, made once when absent; null when one is stored but cannot be read. */
    fun loadOrCreateKey(now: () -> Long = System::currentTimeMillis, random: SecureRandom = SecureRandom()): E2eKeyPair? = synchronized(lock) {
        when (val r = readKey()) {
            is E2eRead.Value -> r.value
            E2eRead.Unreadable, E2eRead.Lost -> null
            E2eRead.Absent -> E2eKeyPair.generate(now(), random).also {
                box.put(KEY, Json.encodeToString(StoredE2eKey(toBase64Url(it.privateKey), it.createdAt)).toByteArray(Charsets.UTF_8))
            }
        }
    }

    fun loadPin(phoneId: String): E2eRead<E2ePin> = synchronized(lock) {
        val pin = when (val all = readPins()) {
            is E2eRead.Value -> all.value[phoneId]?.let { E2eRead.Value(it) } ?: E2eRead.Absent
            E2eRead.Absent -> E2eRead.Absent
            E2eRead.Unreadable, E2eRead.Lost -> return@synchronized E2eRead.Unreadable
        }
        when (val lost = readLost()) {
            LostMarker.Unreadable -> E2eRead.Unreadable
            is LostMarker.Held -> if (lost.covers(phoneId)) E2eRead.Lost else pin
            null -> pin
        }
    }

    /** False, writing nothing, when the stored pins cannot be read or this pairing's pin was lost. */
    fun savePin(phoneId: String, pin: E2ePin): Boolean = synchronized(lock) {
        if (loadPin(phoneId) == E2eRead.Lost) return false
        val pins = when (val all = readPins()) {
            is E2eRead.Value -> all.value
            E2eRead.Absent -> emptyMap()
            E2eRead.Unreadable, E2eRead.Lost -> return false
        }
        box.put(PINS, Json.encodeToString(pins + (phoneId to pin)).toByteArray(Charsets.UTF_8))
        true
    }

    /**
     * A pin goes with its pairing: keeps only [phoneIds]' (the pairings held now).
     * Pins that cannot be read stay as they are. The lost marker keeps only
     * pairings still held, and goes once none is left.
     */
    fun keepPins(phoneIds: Set<String>) = synchronized(lock) {
        (readPins() as? E2eRead.Value)?.value?.let { pins ->
            val kept = pins.filterKeys { it in phoneIds }
            if (kept != pins) {
                if (kept.isEmpty()) box.remove(PINS) else box.put(PINS, Json.encodeToString(kept).toByteArray(Charsets.UTF_8))
            }
        }
        val lost = readLost() as? LostMarker.Held ?: return@synchronized
        val left = phoneIds.filter(lost::covers).toSet()
        when {
            left.isEmpty() -> box.remove(LOST)
            left != lost.ids || lost.repaired.isNotEmpty() -> box.putRaw(LOST, Json.encodeToString(StoredLost(left.sorted())))
        }
    }

    /**
     * This phone's pairing key was made anew: no computer knows it, so every
     * pairing held now reads as lost (pair again) and the rebuilt notice shows.
     */
    fun markAllLost() = synchronized(lock) {
        box.putRaw(LOST, Json.encodeToString(StoredLost(null)))
        box.putRaw(REBUILT, "1")
    }

    /** [phoneId] is a pairing made just now (pairing again included): a lost marker does not cover it. */
    fun repaired(phoneId: String) = synchronized(lock) {
        val lost = readLost() as? LostMarker.Held ?: return@synchronized
        if (lost.ids != null) return@synchronized
        box.putRaw(LOST, Json.encodeToString(StoredLost(null, (lost.repaired + phoneId).sorted())))
    }

    private fun readLost(): LostMarker? {
        val raw = try {
            box.raw(LOST) ?: return null
        } catch (_: Exception) {
            return LostMarker.Unreadable
        }
        // A marker that does not parse still means pins were lost: all of them.
        val stored = runCatching { LENIENT.decodeFromString<StoredLost>(raw) }.getOrNull() ?: StoredLost(null)
        return LostMarker.Held(stored.lost?.toSet(), stored.repaired.toSet())
    }

    private fun readKey(): E2eRead<E2eKeyPair> = read(KEY) { bytes ->
        val k = LENIENT.decodeFromString<StoredE2eKey>(bytes.toString(Charsets.UTF_8))
        val priv = fromBase64Url(k.priv)
        if (priv.size == 32 && k.at > 0) E2eKeyPair(priv, k.at) else null
    }

    private fun readPins(): E2eRead<Map<String, E2ePin>> = read(PINS) { bytes ->
        LENIENT.decodeFromString<Map<String, E2ePin>>(bytes.toString(Charsets.UTF_8))
    }

    /**
     * [name]'s value, by [parse] (null or a throw: damaged). A damaged entry is
     * moved aside and reads as absent; one that cannot be read now is unreadable.
     */
    private fun <T : Any> read(name: String, parse: (ByteArray) -> T?): E2eRead<T> {
        val raw = try {
            box.raw(name) ?: return E2eRead.Absent
        } catch (_: Exception) {
            return E2eRead.Unreadable
        }
        val bytes = try {
            box.open(raw)
        } catch (_: E2eDamaged) {
            return moveAside(name, raw)
        } catch (_: Exception) {
            return E2eRead.Unreadable
        }
        val value = runCatching { parse(bytes) }.getOrNull() ?: return moveAside(name, raw)
        return E2eRead.Value(value)
    }

    /**
     * The marker first, then the copy, then the removal: a stop at any step
     * leaves the marker set, so the pairings never read as never pinned.
     */
    private fun moveAside(name: String, raw: String): E2eRead<Nothing> {
        // Every pairing held now pinned this phone's key, or had a pin: none falls back to "never pinned".
        box.putRaw(LOST, Json.encodeToString(StoredLost(null)))
        box.putRaw(REBUILT, "1")
        box.putRaw("$name.unreadable-${clock()}", raw)
        box.remove(name)
        return E2eRead.Absent
    }

    companion object {
        private const val KEY = "e2eKey"
        private const val PINS = "e2ePins"
        private const val REBUILT = "e2eRebuilt"
        private const val LOST = "e2ePinsLost"

        /** Fields a later version adds are not damage. */
        private val LENIENT = Json { ignoreUnknownKeys = true }

        fun open(context: Context): E2eStore {
            val shared = context.getSharedPreferences("navide.secure", Context.MODE_PRIVATE)
            dropLegacyE2eEntries(shared::contains) { names -> shared.edit().apply { names.forEach(::remove) }.commit() }
            return E2eStore(KeystoreBox(context.getSharedPreferences("navide.e2e", Context.MODE_PRIVATE)))
        }
    }
}

/** Where earlier builds of 0.2.59 (up to 8f18746ca) kept the E2E key and pins: the store widgets also open. */
val LEGACY_E2E_ENTRIES = listOf("navide.phone.e2eKey", "navide.phone.e2ePins")

/** Removes [LEGACY_E2E_ENTRIES] that are still there; once gone, nothing is written. */
fun dropLegacyE2eEntries(has: (String) -> Boolean, remove: (List<String>) -> Unit) {
    val left = LEGACY_E2E_ENTRIES.filter(has)
    if (left.isNotEmpty()) remove(left)
}

/**
 * [lost]: the pairings whose pins were lost; null for every pairing held when
 * it was set, except those in [repaired] (made since).
 */
@Serializable
private class StoredLost(val lost: List<String>?, val repaired: List<String> = emptyList())

private sealed interface LostMarker {
    object Unreadable : LostMarker

    class Held(val ids: Set<String>?, val repaired: Set<String>) : LostMarker {
        fun covers(phoneId: String) = phoneId !in repaired && (ids == null || phoneId in ids)
    }
}

/** [at]: when the key was made, epoch ms (`encKeyAt`). */
@Serializable
private class StoredE2eKey(val priv: String, val at: Long)

/** AES-GCM under a Keystore key of its own, which never leaves the device. */
private class KeystoreBox(private val prefs: SharedPreferences) : SealedBox {
    override fun raw(name: String): String? = prefs.getString(name, null)

    /**
     * Damaged: not base64url, too short for an IV and a tag, a tag that does
     * not match (AEADBadTagException, which is also what a lost Keystore key
     * gives), or a Keystore key that can never be used again
     * (KeyPermanentlyInvalidatedException: the key is deleted, so the next
     * write makes a new one). Every other throw (KeyStoreException,
     * UserNotAuthenticatedException, ProviderException, other
     * GeneralSecurityException) is "cannot open now".
     */
    override fun open(raw: String): ByteArray {
        val sealed = try {
            fromBase64Url(raw)
        } catch (e: IllegalArgumentException) {
            throw E2eDamaged(e)
        }
        if (sealed.size < IV_BYTES + TAG_BYTES) throw E2eDamaged()
        val cipher = Cipher.getInstance(TRANSFORMATION)
        try {
            cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(TAG_BYTES * 8, sealed, 0, IV_BYTES))
        } catch (e: KeyPermanentlyInvalidatedException) {
            KeyStore.getInstance(KEYSTORE).apply { load(null) }.deleteEntry(ALIAS)
            throw E2eDamaged(e)
        }
        return try {
            cipher.doFinal(sealed, IV_BYTES, sealed.size - IV_BYTES)
        } catch (e: AEADBadTagException) {
            throw E2eDamaged(e)
        }
    }

    override fun put(name: String, plain: ByteArray) {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, key())
        check(prefs.edit().putString(name, toBase64Url(cipher.iv + cipher.doFinal(plain))).commit()) { "not written" }
    }

    override fun putRaw(name: String, raw: String) {
        check(prefs.edit().putString(name, raw).commit()) { "not written" }
    }

    override fun remove(name: String) {
        check(prefs.edit().remove(name).commit()) { "not written" }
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
        const val TAG_BYTES = 16
    }
}
