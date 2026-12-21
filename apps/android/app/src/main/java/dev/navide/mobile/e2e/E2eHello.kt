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
 * The main app's only handle on the E2E key; widget code never gets one.
 * Both keys are read once, on first use.
 */
class PhoneE2e(loadKeys: () -> PhoneKeys, loadE2eKey: () -> E2eKeyPair) {
    private val keys by lazy(loadKeys)
    private val e2eKey by lazy(loadE2eKey)

    /** Null for a credential not bound to exactly one computer. */
    fun hello(c: Credential): E2eHello? {
        val deviceId = c.desktops.singleOrNull()?.deviceId ?: return null
        return e2eHello(keys, e2eKey, deviceId, c.phoneId)
    }
}
