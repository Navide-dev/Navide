package dev.navide.mobile.e2e

import dev.navide.mobile.connection.desktopOffline
import dev.navide.mobile.connection.desktopTooOld
import dev.navide.mobile.crypto.utf8
import dev.navide.mobile.model.DesktopRoster
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/** A stored value read back: absent is not the same as present but unreadable. */
sealed interface E2eRead<out T> {
    object Absent : E2eRead<Nothing>

    /** Present but cannot be read now: refuse to send or receive, write nothing over it, read again next time. */
    object Unreadable : E2eRead<Nothing>

    data class Value<T>(val value: T) : E2eRead<T>
}

/**
 * What one pairing keeps of its computer's E2E key (1.4). Kept only once a key
 * was verified, so a pairing without one was never pinned; only pairing again
 * starts over.
 */
@Serializable
data class E2ePin(val desktopEncKey: String, val desktopEncKeyAt: Long, val e2ePinned: Boolean = true) {
    val kid: String get() = e2eKid(strictB64u(desktopEncKey)!!)

    override fun toString(): String = "E2ePin($desktopEncKeyAt)"
}

/** A roster computer's `e2e {v, encKey, encKeyAt, sig}`, as sent; checked by [acceptDesktopEncKey]. */
data class DesktopE2e(val v: Long?, val encKey: String?, val encKeyAt: Long?, val sig: String?)

/** A JSON integer only: not a string, a fraction or an exponent. */
fun JsonElement?.wireLong(): Long? = (this as? JsonPrimitive)?.takeIf { !it.isString }?.content?.toLongOrNull()

fun parseDesktopE2e(raw: JsonElement?): DesktopE2e? {
    val o = raw as? JsonObject ?: return null
    fun str(key: String) = (o[key] as? JsonPrimitive)?.takeIf { it.isString }?.content
    return DesktopE2e(o["v"].wireLong(), str("encKey"), o["encKeyAt"].wireLong(), str("sig"))
}

/** The bytes the computer signs when it publishes its encKey (1.2). */
fun desktopEncKeyMessage(deviceId: String, encKey: String, encKeyAt: Long): ByteArray =
    utf8(listOf("navide/mobile-e2e/v1/enc-key/desktop", deviceId, encKey, e2eTime(encKeyAt)).joinToString("\n"))

/**
 * The pin to keep after [published] arrives for [deviceId], whose signing key
 * was pinned at pairing ([desktopSigningKey]); null to keep [pinned] as it is
 * (rejected_key, or nothing new). The first verified key pins (TOFU). A new
 * key needs a strictly larger encKeyAt; the same key keeps its encKeyAt.
 */
fun acceptDesktopEncKey(pinned: E2ePin?, deviceId: String, desktopSigningKey: String, published: DesktopE2e): E2ePin? {
    val encKey = published.encKey ?: return null
    val at = published.encKeyAt ?: return null
    val sig = published.sig ?: return null
    if (published.v != E2E_VERSION.toLong() || at !in 1..9_007_199_254_740_991L) return null
    val raw = strictB64u(encKey, 43) ?: return null
    if (raw.size != 32 || isSmallOrderX25519(raw)) return null
    val sigRaw = strictB64u(sig, 86) ?: return null
    val signer = strictB64u(desktopSigningKey, 43) ?: return null
    if (!verifyStrict(signer, desktopEncKeyMessage(deviceId, encKey, at), sigRaw)) return null
    if (pinned == null) return E2ePin(encKey, at)
    if (encKey == pinned.desktopEncKey) return null
    return if (at > pinned.desktopEncKeyAt) E2ePin(encKey, at) else null
}

/**
 * Computers reached in the clear, for the note on their row in Settings: in the
 * roster and online, new enough for this app, and never pinned ([pinned] by deviceId).
 */
fun e2eOldDesktops(roster: List<DesktopRoster>, offline: Set<String>, pinned: (String) -> Boolean): Set<String> =
    roster.filter { it.deviceId !in offline && !desktopOffline(it) && !desktopTooOld(it) && !pinned(it.deviceId) }
        .map { it.deviceId }.toSet()
