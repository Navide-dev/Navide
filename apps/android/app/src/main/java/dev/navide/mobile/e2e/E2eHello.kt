package dev.navide.mobile.e2e

import dev.navide.mobile.crypto.utf8
import dev.navide.mobile.identity.Credential
import dev.navide.mobile.identity.PhoneKeys

/** What every paired `mobile.hello` adds (1.1): `e2e: 1`, `encKey`, `encKeyAt`, `encKeySig`. */
data class E2eHello(val encKey: String, val encKeyAt: Long, val encKeySig: String)

/** The bytes the phone signs to register its encKey with one pairing (1.1). */
fun encKeyMessage(deviceId: String, phoneId: String, encKey: String, encKeyAt: Long): ByteArray =
    utf8(listOf("navide/mobile-e2e/v1/enc-key/phone", deviceId, phoneId, encKey, e2eTime(encKeyAt)).joinToString("\n"))

fun e2eHello(keys: PhoneKeys, e2eKey: E2eKeyPair, deviceId: String, phoneId: String): E2eHello =
    E2eHello(e2eKey.encKey, e2eKey.createdAt, keys.sign(encKeyMessage(deviceId, phoneId, e2eKey.encKey, e2eKey.createdAt)))

/**
 * The main app's only handle on the E2E key and the pins; widget code never
 * gets one. Both keys are read once, on first use.
 */
class PhoneE2e(
    loadKeys: () -> PhoneKeys,
    /** Made once when absent; null when one is stored but cannot be read. */
    private val loadE2eKey: () -> E2eKeyPair?,
    private val loadPin: (phoneId: String) -> E2eRead<E2ePin> = { E2eRead.Absent },
    /** False when nothing was written (the stored pins cannot be read). */
    private val storePin: (phoneId: String, pin: E2ePin) -> Boolean = { _, _ -> true },
    /** The fixed text shown for content that cannot be opened, in the app's language. */
    val unreadableText: () -> String = { "" },
) {
    private val keys by lazy(loadKeys)

    @Volatile
    private var e2eKey: E2eKeyPair? = null

    /** Null while this phone's E2E key cannot be read; read again on the next call. */
    val ownKey: E2eKeyPair?
        get() = e2eKey ?: runCatching(loadE2eKey).getOrNull()?.also { e2eKey = it }

    fun pin(phoneId: String): E2eRead<E2ePin> = runCatching { loadPin(phoneId) }.getOrDefault(E2eRead.Unreadable)

    fun savePin(phoneId: String, pin: E2ePin): Boolean = runCatching { storePin(phoneId, pin) }.getOrDefault(false)

    /** Null for a credential not bound to exactly one computer, or while this phone's E2E key cannot be read. */
    fun hello(c: Credential): E2eHello? {
        val deviceId = c.desktops.singleOrNull()?.deviceId ?: return null
        return e2eHello(keys, ownKey ?: return null, deviceId, c.phoneId)
    }
}
