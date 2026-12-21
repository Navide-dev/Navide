package dev.navide.mobile.widgets

import dev.navide.mobile.crypto.concatBytes
import dev.navide.mobile.crypto.fromBase64Url
import dev.navide.mobile.crypto.hex
import dev.navide.mobile.crypto.hmacSha256
import dev.navide.mobile.crypto.newNonce
import dev.navide.mobile.crypto.sha256
import dev.navide.mobile.crypto.sha256hex
import dev.navide.mobile.crypto.toBase64Url
import dev.navide.mobile.crypto.utf8
import dev.navide.mobile.identity.PairedDesktop
import dev.navide.mobile.identity.verify
import java.io.File
import java.security.SecureRandom
import javax.crypto.Cipher
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.bouncycastle.crypto.agreement.X25519Agreement
import org.bouncycastle.crypto.digests.SHA256Digest
import org.bouncycastle.crypto.generators.HKDFBytesGenerator
import org.bouncycastle.crypto.params.HKDFParameters
import org.bouncycastle.crypto.params.X25519PrivateKeyParameters
import org.bouncycastle.crypto.params.X25519PublicKeyParameters

// Agent widgets end-to-end encrypted (protocol.md "Agent widgets → Envelope"
// and "Frames"): opening what the relay carries, and keeping this phone's copy
// in step with the account's store by cursor.

internal fun hkdf32(ikm: ByteArray, info: String): ByteArray {
    val gen = HKDFBytesGenerator(SHA256Digest())
    gen.init(HKDFParameters(ikm, ByteArray(0), utf8(info)))
    return ByteArray(32).also { gen.generateBytes(it, 0, 32) }
}

/** The account's widget content key K and the id key derived from it. Never logged. */
class WidgetContentKey private constructor(internal val key: ByteArray) {
    private val idKey = hkdf32(key, "navide/widget-id/v1")

    /** `hid(name)`: what the relay sees instead of a widget id or key-value key. */
    fun hid(name: String): String = toBase64Url(hmacSha256(idKey, utf8(name)))

    /** Erases the key once a newer epoch replaced it. */
    internal fun erase() {
        key.fill(0)
        idKey.fill(0)
    }

    override fun toString(): String = "WidgetContentKey"

    companion object {
        fun of(raw: ByteArray?): WidgetContentKey? = raw?.takeIf { it.size == 32 }?.let { WidgetContentKey(it.copyOf()) }
    }
}

/** AES-256-GCM with `ct` the ciphertext followed by the 16-byte tag, as WebCrypto writes it. */
internal fun widgetOpen(key: ByteArray, nonce: String, ct: String, aad: String): ByteArray? = try {
    val n = fromBase64Url(nonce)
    val c = fromBase64Url(ct)
    if (n.size != 12 || c.size < 16) {
        null
    } else {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, SecretKeySpec(key, "AES"), GCMParameterSpec(128, n))
        cipher.updateAAD(utf8(aad))
        cipher.doFinal(c)
    }
} catch (_: Exception) {
    null
}

/** Seals [plain] as [widgetOpen] opens it, with a fresh 12-byte nonce; returns `(nonce, ct)` in base64url. */
internal fun widgetSeal(key: ByteArray, plain: ByteArray, aad: String, random: SecureRandom): Pair<String, String> {
    val nonce = ByteArray(12).also(random::nextBytes)
    val cipher = Cipher.getInstance("AES/GCM/NoPadding")
    cipher.init(Cipher.ENCRYPT_MODE, SecretKeySpec(key, "AES"), GCMParameterSpec(128, nonce))
    cipher.updateAAD(utf8(aad))
    return toBase64Url(nonce) to toBase64Url(cipher.doFinal(plain))
}

internal fun x25519(priv: ByteArray, peer: ByteArray): ByteArray? = try {
    if (peer.size != 32) {
        null
    } else {
        ByteArray(32).also {
            X25519Agreement().apply { init(X25519PrivateKeyParameters(priv, 0)) }.calculateAgreement(X25519PublicKeyParameters(peer, 0), it, 0)
        }
    }
} catch (_: Exception) {
    null
}

internal fun x25519Public(priv: ByteArray): ByteArray = X25519PrivateKeyParameters(priv, 0).generatePublicKey().encoded

/** X25519 to the given private key, HKDF-SHA256 (salt empty) with `info`, then AES-GCM with `info` as additional data. */
internal fun widgetUnseal(priv: ByteArray, epk: String, nonce: String, ct: String, info: String): ByteArray? {
    val shared = runCatching { fromBase64Url(epk) }.getOrNull()?.let { x25519(priv, it) } ?: return null
    return widgetOpen(hkdf32(shared, info), nonce, ct, info)
}

private fun JsonElement?.s(): String? = (this as? JsonPrimitive)?.takeIf { it.isString }?.content
private fun JsonElement?.ms(): Long? = long()

/** `{wid, ke, kind, rev, nonce, ct}` as published. One without `nonce` or `ct` could come from the relay alone and is dropped. */
@Serializable
data class WidgetEnvelope(val wid: String, val ke: Long, val kind: String, val rev: Long, val nonce: String? = null, val ct: String? = null) {
    companion object {
        fun from(json: JsonElement?): WidgetEnvelope? {
            val o = json as? JsonObject ?: return null
            val wid = o["wid"].s() ?: return null
            val ke = o["ke"].ms()?.takeIf { it >= 1 } ?: return null
            val kind = o["kind"].s()?.takeIf { it in KINDS } ?: return null
            val rev = o["rev"].ms() ?: return null
            return WidgetEnvelope(wid, ke, kind, rev, o["nonce"].s(), o["ct"].s())
        }

        private val KINDS = setOf("def", "data", "removed")
    }
}

/** A key-value value sealed to the account's data public key of epoch `ke`: `{kid, ke, rev, epk, nonce, ct}`. */
@Serializable
data class WidgetSealedValue(val kid: String, val ke: Long, val rev: Long, val epk: String, val nonce: String, val ct: String) {
    companion object {
        fun from(json: JsonElement?): WidgetSealedValue? {
            val o = json as? JsonObject ?: return null
            return WidgetSealedValue(
                o["kid"].s() ?: return null,
                o["ke"].ms()?.takeIf { it >= 1 } ?: return null,
                o["rev"].ms() ?: return null,
                o["epk"].s() ?: return null,
                o["nonce"].s() ?: return null,
                o["ct"].s() ?: return null,
            )
        }
    }
}

/** The data private key under K of epoch `ke`: `{ke, pub, nonce, ct}`. */
@Serializable
data class WidgetDataKeyBlob(val ke: Long, val pub: String, val nonce: String, val ct: String) {
    /** The data private key, when it is for epoch [ke], opens under [k] and matches `pub`. */
    fun open(k: WidgetContentKey, ke: Long): ByteArray? {
        if (this.ke != ke) return null
        val raw = widgetOpen(k.key, nonce, ct, widgetDataKeyAad(ke, pub))?.takeIf { it.size == 32 } ?: return null
        return raw.takeIf { toBase64Url(x25519Public(it)) == pub }
    }

    companion object {
        fun from(json: JsonElement?): WidgetDataKeyBlob? {
            val o = json as? JsonObject ?: return null
            return WidgetDataKeyBlob(
                o["ke"].ms()?.takeIf { it >= 1 } ?: return null,
                o["pub"].s() ?: return null,
                o["nonce"].s() ?: return null,
                o["ct"].s() ?: return null,
            )
        }
    }
}

/** A computer's pairing key that the account signing key certified for one epoch (`grantBy`, "Key rotation" step 4). */
@Serializable
data class CertifiedComputer(val deviceId: String, val signingKey: String)

/**
 * What this phone keeps in Android Keystore for widgets: K of epoch [ke], the
 * account signing public key taken from a pinned computer's grant, the key
 * a rotation certified for this epoch, and the computers the account signing
 * key certified for this epoch in the last `computers` list. Never logged.
 */
@Serializable
data class WidgetKeyRecord(
    val k: String,
    val ke: Long,
    val accountSignPub: String,
    val certified: CertifiedComputer? = null,
    val computers: List<CertifiedComputer> = emptyList(),
) {
    override fun toString(): String = "WidgetKeyRecord(ke=$ke)"
}

/**
 * An envelope opened and checked: decrypted under K, `wid` matching `id`, and
 * signed by the computer `by`, or a `removed` from `phone:<phoneId>` (taken on
 * the strength of K alone: a phone holds no other phone's key).
 */
data class OpenedWidgetEnvelope(val id: String, val kind: String, val body: String, val by: String, val agent: String)

sealed interface WidgetEnvelopeCheck {
    data class Opened(val envelope: OpenedWidgetEnvelope) : WidgetEnvelopeCheck
    /** Signed by a computer this phone has not paired with; [id] is the widget's id, read under K. */
    data class UnknownComputer(val deviceId: String, val id: String) : WidgetEnvelopeCheck
    data object Rejected : WidgetEnvelopeCheck
}

fun widgetSignedMessage(by: String, wid: String, ke: Long, kind: String, rev: Long, body: String, agent: String): ByteArray =
    utf8(listOf("navide/widget-sig/v1", by, wid, ke.toString(), kind, rev.toString(), sha256hex(body), agent).joinToString("\n"))

fun widgetDataKeyNoticeMessage(ke: Long, pub: String): ByteArray =
    utf8(listOf("navide/widget-datakey-notice/v1", ke.toString(), pub).joinToString("\n"))

/**
 * The `ke` of a `dataKeyNotice` `{ke, pub, sig}` the account signing key
 * signed; null otherwise. The only evidence a phone takes that a newer epoch
 * exists: the relay can write any `ke` elsewhere.
 */
fun verifiedNoticeKe(notice: JsonElement?, accountSignPub: String): Long? {
    val o = notice as? JsonObject ?: return null
    val ke = o["ke"].ms() ?: return null
    val pub = o["pub"].s() ?: return null
    val sig = o["sig"].s() ?: return null
    return ke.takeIf { verify(accountSignPub, widgetDataKeyNoticeMessage(ke, pub), sig) }
}

fun widgetEnvelopeAad(wid: String, ke: Long, kind: String, rev: Long): String = "navide/widget/v1\n$wid\n$ke\n$kind\n$rev"

fun widgetDataKeyAad(ke: Long, pub: String): String = "navide/widget-datakey/v1\n$ke\n$pub"

/**
 * Opens [e] under [key], the K of epoch [ke]; an envelope of any other epoch is
 * rejected. A computer's signature is checked with the key pinned at pairing,
 * with [certified] when a rotation certified that computer's key for [ke], or
 * with its cert in [computers]. A computer in [removed] is refused.
 */
fun openWidgetEnvelope(
    e: WidgetEnvelope,
    key: WidgetContentKey,
    ke: Long,
    desktops: List<PairedDesktop>,
    certified: CertifiedComputer? = null,
    computers: List<CertifiedComputer> = emptyList(),
    removed: Set<String> = emptySet(),
): WidgetEnvelopeCheck {
    if (e.ke != ke) return WidgetEnvelopeCheck.Rejected
    val nonce = e.nonce ?: return WidgetEnvelopeCheck.Rejected
    val ct = e.ct ?: return WidgetEnvelopeCheck.Rejected
    val plain = widgetOpen(key.key, nonce, ct, widgetEnvelopeAad(e.wid, e.ke, e.kind, e.rev)) ?: return WidgetEnvelopeCheck.Rejected
    val o = runCatching { Json.parseToJsonElement(plain.toString(Charsets.UTF_8)) as? JsonObject }.getOrNull()
        ?: return WidgetEnvelopeCheck.Rejected
    val id = o["id"].s()
    val body = o["body"].s()
    val by = o["by"].s()
    val sig = o["sig"].s()
    if (id == null || !isAgentWidgetId(id) || body == null || by == null || sig == null || key.hid("widget:$id") != e.wid) return WidgetEnvelopeCheck.Rejected
    val agent = o["agent"].s() ?: ""
    if (agent.codePointCount(0, agent.length) > 80) return WidgetEnvelopeCheck.Rejected
    if (by.startsWith(PHONE_PUBLISHER)) {
        return if (e.kind == "removed") WidgetEnvelopeCheck.Opened(OpenedWidgetEnvelope(id, e.kind, body, by, agent)) else WidgetEnvelopeCheck.Rejected
    }
    if (by in removed) return WidgetEnvelopeCheck.Rejected
    val keys = listOfNotNull(desktops.firstOrNull { it.deviceId == by }?.signingKey, certified?.takeIf { it.deviceId == by }?.signingKey) +
        computers.filter { it.deviceId == by }.map { it.signingKey }
    if (keys.isEmpty()) return WidgetEnvelopeCheck.UnknownComputer(by, id)
    val message = widgetSignedMessage(by, e.wid, e.ke, e.kind, e.rev, body, agent)
    if (keys.none { verify(it, message, sig) }) return WidgetEnvelopeCheck.Rejected
    return WidgetEnvelopeCheck.Opened(OpenedWidgetEnvelope(id, e.kind, body, by, agent))
}

fun widgetKeyRequestMessage(reqId: String, phoneId: String, deviceId: String, xpub: String, sentAt: Long): ByteArray =
    utf8(listOf("navide/mobile-widget-key/v1", reqId, phoneId, deviceId, xpub, sentAt.toString()).joinToString("\n"))

/** A phoneId, reqId or deviceId as a K grant may carry it: 1–64 of `A–Z a–z 0–9 _ -`. */
internal fun isWireId(s: String): Boolean = s.length in 1..64 && s.all(::isBase64UrlChar)

/** A 32-byte key in strict base64url: exactly 43 characters, no padding, canonical trailing bits. */
internal fun isKey32(s: String): Boolean =
    s.length == 43 && s.all(::isBase64UrlChar) && runCatching { toBase64Url(fromBase64Url(s)) }.getOrNull() == s

private fun isBase64UrlChar(c: Char): Boolean = c in 'A'..'Z' || c in 'a'..'z' || c in '0'..'9' || c == '-' || c == '_'

fun widgetKeyGrantMessage(
    deviceId: String,
    phoneId: String,
    reqId: String,
    xpub: String,
    epk: String,
    ke: Long,
    nonce: String,
    ct: String,
    accountSignPub: String,
    removed: List<String>,
): ByteArray {
    val digest = hex(sha256(concatBytes(runCatching { fromBase64Url(nonce) }.getOrDefault(ByteArray(0)), runCatching { fromBase64Url(ct) }.getOrDefault(ByteArray(0)))))
    return widgetKeyGrantText(deviceId, phoneId, reqId, xpub, epk, ke, digest, accountSignPub, removed)
}

/**
 * The grant's signed text with `digest` (lowercase hex of sha256(nonce ‖ ct)) already computed;
 * [removed] is signed sorted by the bytes of each deviceId and joined with `,`.
 */
internal fun widgetKeyGrantText(
    deviceId: String,
    phoneId: String,
    reqId: String,
    xpub: String,
    epk: String,
    ke: Long,
    digest: String,
    accountSignPub: String,
    removed: List<String>,
): ByteArray {
    val sorted = removed.sortedWith { a, b -> compareBytes(utf8(a), utf8(b)) }.joinToString(",")
    return utf8(listOf("navide/mobile-widget-key-grant/v2", deviceId, phoneId, reqId, xpub, epk, ke.toString(), digest, accountSignPub, sorted).joinToString("\n"))
}

private fun compareBytes(a: ByteArray, b: ByteArray): Int {
    for (i in 0 until minOf(a.size, b.size)) {
        val c = (a[i].toInt() and 0xff) - (b[i].toInt() and 0xff)
        if (c != 0) return c
    }
    return a.size - b.size
}

/** A wire `deviceId` as a grant's `removed` or a computer's cert carries it: 8–128 of `A–Z a–z 0–9 . _ : -`. */
internal fun isWireDeviceId(s: String): Boolean = s.length in 8..128 && s.all { isBase64UrlChar(it) || it == '.' || it == ':' }

/** What the account signing key signs in `grantBy`: the rotating computer's pairing key and widget key-exchange key, for epoch [ke]. */
fun widgetGrantByMessage(ke: Long, deviceId: String, signingKey: String, xpub: String): ByteArray =
    utf8(listOf("navide/widget-grant-by/v2", ke.toString(), deviceId, signingKey, xpub).joinToString("\n"))

fun widgetKeyInfo(phoneId: String, reqId: String, ke: Long): String = "navide/widget-key/v1\n$phoneId\n$reqId\n$ke"

fun widgetKVInfo(kid: String, rev: Long): String = "navide/widget-kv/v1\n$kid\n$rev"

/** `by` of a removal made on a phone: `phone:<phoneId>`. */
const val PHONE_PUBLISHER = "phone:"

/** `reqId` of a grant a rotation made ahead of time: `rotate:<ke>`. */
const val ROTATION_GRANT_PREFIX = "rotate:"

/** How far ahead of this phone's clock a `rev` may be (24 hours); later ones are ignored. */
const val WIDGET_REV_AHEAD_MS = 24L * 60 * 60 * 1000

/** How long after learning of a newer epoch, with no grant for it, the widgets need to sync again (24 hours). */
const val WIDGET_RESYNC_AFTER_MS = 24L * 60 * 60 * 1000

/** How long a removal refused with `rotating` waits before it is sent again while connected. */
const val WIDGET_ROTATING_RETRY_MS = 60_000L

/** How far above the held `ke` a grant may be; one further ahead is ignored and K is asked for instead. */
const val WIDGET_KE_AHEAD_MAX = 64L

/** At most this many computers in this phone's own `removed`, the oldest dropped first. */
const val WIDGET_REMOVED_MAX = 64

/** The errors to a key request that count as that computer's answer while asking the pinned computers. */
private val ANSWERED_CODES = setOf("not_found", "bad_request")

/** How long, connected, the pinned computers have to give a grant before this phone needs to pair another computer. */
const val WIDGET_ASK_PINNED_MS = 60_000L

/** A removal made on this phone that the relay does not hold yet. */
@Serializable
data class PendingWidgetRemoval(
    val id: String,
    val wid: String,
    val ke: Long,
    val rev: Long,
    /** The `mobile.widget.remove` frame to send. */
    val frame: String,
)

/**
 * What the sync keeps between launches. Nothing in it is secret: hashed ids,
 * revisions, the cursor, values still sealed, and signed removal frames.
 */
@Serializable
data class WidgetSyncState(
    val cursor: Long = 0,
    /** Highest revision applied, by `<wid>/<kind>`. Never forgotten, also not on a reset. */
    val revs: Map<String, Long> = emptyMap(),
    /** Widget id by `wid`, for the ones this phone has opened. */
    val ids: Map<String, String> = emptyMap(),
    val values: Map<String, WidgetSealedValue> = emptyMap(),
    val dataKey: WidgetDataKeyBlob? = null,
    /** Removals not yet held by the relay, by reqId. */
    val pendingRemovals: Map<String, PendingWidgetRemoval> = emptyMap(),
    /** A new K was taken and the sync with `reset:true` has not been answered yet. */
    val resetPending: Boolean = false,
    /** A newer epoch shown by a `dataKeyNotice` the account signing key signed, with no grant for it yet, and when it was first seen. */
    val newerKe: Long? = null,
    val newerKeSeenAt: Long? = null,
    /** [AgentWidgetSync.needsAnotherComputer]. */
    val needsAnotherComputer: Boolean = false,
    /**
     * Widgets signed by a computer this phone has not paired with: the
     * computer's deviceId, by widget id. Each shows "pair with this computer"
     * until that computer is paired or a removal of the widget arrives.
     */
    val unknownWidgets: Map<String, String> = emptyMap(),
)

/**
 * Keeps this phone's agent widgets in step with the account's store. Fed the
 * relay's frames; answers with the frames to send. K and the widget
 * key-exchange key are kept in Android Keystore by the caller ([loadKey] /
 * [saveKey], [exchangeKey]), never in the state file.
 */
class AgentWidgetSync(
    val store: AgentWidgetStore,
    private val phoneId: String,
    private val desktops: () -> List<PairedDesktop>,
    private val sign: (ByteArray) -> String,
    loadKey: () -> WidgetKeyRecord?,
    private val saveKey: (WidgetKeyRecord) -> Unit,
    /** The phone's X25519 widget key-exchange private key: made once, the same `xpub` every time. */
    private val exchangeKey: () -> ByteArray,
    private val now: () -> Long = System::currentTimeMillis,
    /** Erases K kept in Keystore: this phone needs to pair another computer. */
    private val dropKey: () -> Unit = {},
    private val random: SecureRandom = SecureRandom(),
    /**
     * The pinned computers (deviceId and signing key) that K and a new account
     * signing key may come from: those of this sync's own credential and of
     * pairings whose last `sameAccount` is true.
     */
    private val accountComputers: () -> List<PairedDesktop> = { emptyList() },
    /** This phone's own `removed`, kept with its pairings. */
    loadRemoved: () -> List<String> = { emptyList() },
    private val saveRemoved: (List<String>) -> Unit = {},
) {
    private val stateFile = File(store.directory, WIDGET_SYNC_STATE)
    private val json = Json { ignoreUnknownKeys = true }
    var state: WidgetSyncState = runCatching { json.decodeFromString(WidgetSyncState.serializer(), stateFile.readText()) }.getOrDefault(WidgetSyncState())
        private set
    private var record: WidgetKeyRecord? = loadKey()
    /** K in memory; internal so tests can check it is erased. */
    internal var key: WidgetContentKey? = record?.let { r -> runCatching { fromBase64Url(r.k) }.getOrNull()?.let(WidgetContentKey::of) }
        private set

    /** The epoch of the K this phone holds; 0 before it has one. */
    val epoch: Long get() = if (key == null) 0 else record?.ke ?: 0

    /** The open key requests: the computer each went to, by reqId. A reqId is spent once its grant is taken. */
    private val keyRequests = LinkedHashMap<String, String>()

    /** Computers removed from the account, oldest first: refused from then on. */
    private var removed: List<String> = loadRemoved()

    /**
     * A grant under a new account signing key came from a computer this phone
     * did not pin, since the last change-over: the pinned computers asked for K
     * on this connection that have not answered yet, the connected time already
     * waited, and when the current stretch of it started (null while not
     * connected).
     */
    private class AskPinned(val waiting: Set<String>, val waited: Long, val since: Long?)
    private var askPinned: AskPinned? = null

    /** The one open grant fetch from the relay. */
    private var fetchReqId: String? = null

    /** Removals refused with `rotating`, by reqId, and when: sent again after [WIDGET_ROTATING_RETRY_MS]. */
    private val refusedRotating = mutableMapOf<String, Long>()

    /** A paged `mobile.widgets` answer still coming: the next page's reqId, and what a reset keeps so far. */
    private class Paging(val reqId: String, val reset: Boolean, val kept: Set<String>, val keptValues: Set<String>)
    private var paging: Paging? = null

    /** The reqId of the sync sent with `reset:true` after taking a new K. */
    private var resetReqId: String? = null

    /**
     * A paired computer answered this phone's key request with `not_found`: it
     * holds no widget key for the account this phone is signed in to (none made
     * yet, or the computer is on another account). Cleared once a key is taken.
     */
    var noKeyFromAccount: Boolean = false
        private set

    /**
     * The relay answered `signed_out` to a widget frame while the account
     * frames say this phone is signed in: it signed out and back in to the same
     * account and is still leaving until a computer commits the next key
     * rotation. K and the widgets are kept; K is asked for again on every
     * connection and at most every [WIDGET_ROTATING_RETRY_MS] while connected.
     * Cleared once the relay answers a key request with anything else.
     */
    var waitingForComputer: Boolean = false
        private set

    /** When K was last asked for while [waitingForComputer]. */
    private var waitingAskedAt = 0L

    /** Widgets signed by a computer this phone has not paired with, by computer. */
    val unknownComputers: Set<String> get() = state.unknownWidgets.values.toSet()

    /** Called after anything the widgets show changed. */
    var changed: () -> Unit = {}

    /**
     * The catch-up asked for on this connection has had its last page (no
     * `more`). False again from the next [start].
     */
    var caughtUp: Boolean = false
        private set

    /**
     * The widgets need to sync again: this phone recorded a newer epoch from a
     * signed `dataKeyNotice` and held no grant for it 24 hours later. Cleared by
     * the change-over. The UI shows a notice in place of each agent widget's
     * content.
     */
    val needsResync: Boolean get() = resyncDueAt()?.let { now() >= it } == true

    /**
     * Needs to pair another computer (protocol.md, the rotation that removes
     * computers): no computer this phone pinned can give it the account's key.
     * Set here once the pinned computers give no grant ([beginAskPinned]), and
     * by the app when its last credential ends or no credential is on the
     * signed-in account ([markNeedsAnotherComputer]). The UI shows a notice in
     * place of each agent widget's content. Ends when a new K is taken.
     */
    val needsAnotherComputer: Boolean get() = state.needsAnotherComputer

    /** Debug builds only, for screenshots of [needsAnotherComputer] until the frames that set it are final. */
    fun debugNeedsAnotherComputer(on: Boolean) {
        state = state.copy(needsAnotherComputer = on)
        save()
        changed()
    }

    /**
     * Debug builds only, for screenshots: marks widget [id] as signed by a
     * computer this phone has not paired with, or with null, clears every mark.
     */
    fun debugUnknownComputer(id: String?) {
        state = state.copy(unknownWidgets = if (id == null) emptyMap() else state.unknownWidgets + (id to "demo-unknown"))
        save()
        changed()
    }

    /** When [needsResync] turns on if no grant arrives first; null when nothing is pending. */
    fun resyncDueAt(): Long? = widgetResyncDueAt(state, if (key != null) epoch else null)

    /**
     * After `mobile.ready`: ask a paired computer for K, or send removals again,
     * catch up, and fetch the grant for a newer epoch recorded.
     */
    fun start(): List<JsonObject> = starting() + drain()

    private fun starting(): List<JsonObject> {
        caughtUp = false
        // A new connection: nothing asked on the last one will be answered.
        keyRequests.clear()
        if (waitingForComputer) return askAgain()
        if (key == null) return listOfNotNull(keyRequestFrame())
        // Still waiting on the pinned computers: a new connection asks them again; only connected time counts.
        val ask = askPinned?.let { a ->
            askPinned = AskPinned(emptySet(), a.waited + (a.since?.let { now() - it } ?: 0), now())
            askEveryPinned()
        }.orEmpty()
        if (key == null) return ask
        refusedRotating.clear()
        fetchReqId = null
        paging = null
        val removes = state.pendingRemovals.keys.sorted().mapNotNull(::removalFrame)
        return ask + removes + (if (state.resetPending) resetSyncFrame() else syncFrame()) + listOfNotNull(fetchFrame())
    }

    /**
     * A computer of the account was paired: catch up again from 0 with
     * `reset:true`, so widgets it signed that were skipped before it was pinned
     * come back. Kept across reconnects until answered; nothing without K (the
     * change-over that takes K resets anyway).
     */
    fun requestReset(): List<JsonObject> {
        if (forgetPinned()) {
            save()
            changed()
        }
        if (key == null || waitingForComputer) return emptyList()
        paging = null
        state = state.copy(resetPending = true)
        save()
        return listOf(resetSyncFrame())
    }

    /**
     * Called about once a minute while connected: a removal refused with
     * `rotating` goes again 60 seconds later, under the K held then (a rotation
     * can end without a commit).
     */
    fun tick(): List<JsonObject> = ticking() + drain()

    private fun ticking(): List<JsonObject> {
        if (askPinnedExpired()) return emptyList()
        if (waitingForComputer) return if (now() - waitingAskedAt >= WIDGET_ROTATING_RETRY_MS) askAgain() else emptyList()
        val due = refusedRotating.filterValues { now() - it >= WIDGET_ROTATING_RETRY_MS }.keys.sorted()
        due.forEach(refusedRotating::remove)
        return due.mapNotNull(::removalFrame)
    }

    /** While connected and asking the pinned computers: how long until the wait is over; null otherwise. */
    fun askPinnedDueIn(): Long? {
        val a = askPinned ?: return null
        val since = a.since ?: return null
        return maxOf(0, WIDGET_ASK_PINNED_MS - a.waited - (now() - since))
    }

    /** The wait on the pinned computers is over with no grant taken: this phone needs to pair another computer. */
    fun askPinnedExpired(): Boolean {
        if (askPinnedDueIn() != 0L) return false
        enterNeedsAnotherComputer()
        return true
    }

    /** The connection dropped: the time waiting on the pinned computers stops counting until the next one. */
    fun disconnected() {
        val a = askPinned ?: return
        askPinned = AskPinned(emptySet(), a.waited + (a.since?.let { now() - it } ?: 0), null)
    }

    /**
     * A widget frame got `signed_out` and `mobile.account.status` says this
     * phone is signed in: wait for the next rotation's commit, asking a paired
     * computer for K again from time to time. Nothing held is dropped.
     */
    fun waitForComputer() {
        if (waitingForComputer) return
        waitingForComputer = true
        // The refused frame just went: the next ask is a full interval away.
        waitingAskedAt = now()
        keyRequests.clear()
        fetchReqId = null
        paging = null
    }

    /** While [waitingForComputer]: `mobile.widgetKey.request` to a paired computer, and nothing else (the rest would be refused too). */
    private fun askAgain(): List<JsonObject> {
        waitingAskedAt = now()
        refusedRotating.clear()
        fetchReqId = null
        paging = null
        keyRequests.clear()
        return listOfNotNull(keyRequestFrame())
    }

    private fun removalFrame(reqId: String): JsonObject? =
        state.pendingRemovals[reqId]?.let { runCatching { Json.parseToJsonElement(it.frame) as? JsonObject }.getOrNull() }

    fun handle(f: JsonObject): List<JsonObject> = handling(f) + drain()

    /** Frames made outside an answer (the key request sent on needing to pair another computer); taken once. */
    private val outbox = mutableListOf<JsonObject>()

    /** What [outbox] holds, emptied. */
    fun drain(): List<JsonObject> = outbox.toList().also { outbox.clear() }

    private fun handling(f: JsonObject): List<JsonObject> {
        when (f["type"].s()) {
            "mobile.widgetKey" -> {
                if (!grantFieldsValid(f)) return emptyList()
                return takeGrant(f)
            }
            "error" -> return handleError(f)
            "mobile.widgets" -> {
                val cursor = f["cursor"].ms()
                val reqId = f["reqId"].s()
                if (key == null || cursor == null) return emptyList()
                val page = paging
                val nextPage = page != null && reqId == page.reqId
                val answersReset = state.resetPending && reqId == resetReqId
                if (state.resetPending && !answersReset && !nextPage) return emptyList()
                if (page != null && !nextPage) return emptyList()
                // A first page without `computers` is an empty list.
                if (f["computers"] != null || !nextPage) takeComputers(f["computers"])
                apply(f)
                val reset = page?.reset ?: (answersReset || (f["reset"] as? JsonPrimitive)?.booleanOrNull == true)
                val kept = (page?.kept ?: emptySet()) + keptWids(f)
                val keptValues = (page?.keptValues ?: emptySet()) + keptKids(f)
                val newer = noteNewer(f["dataKeyNotice"])
                // A paged answer: the cursor is kept only once the last page came, so a reset
                // cut short is asked again from where it started.
                if ((f["more"] as? JsonPrimitive)?.booleanOrNull == true) {
                    val next = pageFrame(cursor)
                    paging = Paging(next["reqId"].s()!!, reset, kept, keptValues)
                    if (state.resetPending) resetReqId = next["reqId"].s()
                    save()
                    return listOf(next) + listOfNotNull(fetchFrame().takeIf { newer })
                }
                paging = null
                if (reset) dropAllBut(kept, keptValues)
                state = state.copy(cursor = cursor)
                if (state.resetPending) {
                    resetReqId = null
                    state = state.copy(resetPending = false)
                    changed()
                }
                save()
                caughtUp = true
                return listOfNotNull(fetchFrame().takeIf { newer })
            }
            "mobile.widgets.changed" -> {
                val cursor = f["cursor"].ms()
                if (key == null || cursor == null || state.resetPending || paging != null || cursor <= state.cursor) return emptyList()
                if (cursor > state.cursor + 1) return listOf(syncFrame())
                apply(f)
                state = state.copy(cursor = cursor)
                save()
            }
            "mobile.widget.remove.accepted" -> {
                val reqId = f["reqId"].s()
                if (reqId != null && reqId in state.pendingRemovals) {
                    state = state.copy(pendingRemovals = state.pendingRemovals - reqId)
                    refusedRotating.remove(reqId)
                    save()
                }
            }
        }
        return emptyList()
    }

    /**
     * Removes a widget from this phone, and returns the frame that tells the
     * account: a `removed` envelope this phone sealed under K and signed (null
     * before this phone has K: it holds no synced widgets then).
     */
    fun remove(id: String): JsonObject? {
        store.remove(id)
        changed()
        val k = key ?: return null
        val p = sealRemoval(id, k, epoch, 0)
        state = state.copy(
            ids = state.ids + (p.wid to id),
            revs = state.revs + ("${p.wid}/removed" to p.rev),
            pendingRemovals = state.pendingRemovals + (reqIdOf(p) to p),
        )
        save()
        return Json.parseToJsonElement(p.frame) as JsonObject
    }

    private fun reqIdOf(p: PendingWidgetRemoval): String = (Json.parseToJsonElement(p.frame) as JsonObject)["reqId"].s()!!

    /** A `removed` envelope for [id] under [k] of epoch [ke], with `rev` above every one held for it and above [floor]. */
    private fun sealRemoval(id: String, k: WidgetContentKey, ke: Long, floor: Long): PendingWidgetRemoval {
        val wid = k.hid("widget:$id")
        val rev = maxOf(now(), maxOf(rev(wid, "def"), rev(wid, "data"), rev(wid, "removed"), floor) + 1)
        val by = PHONE_PUBLISHER + phoneId
        val body = "{}"
        val payload = buildJsonObject {
            put("id", id)
            put("body", body)
            put("by", by)
            put("agent", "")
            put("sig", sign(widgetSignedMessage(by, wid, ke, "removed", rev, body, "")))
        }
        val (nonce, ct) = widgetSeal(k.key, utf8(payload.toString()), widgetEnvelopeAad(wid, ke, "removed", rev), random)
        val frame = buildJsonObject {
            put("type", "mobile.widget.remove")
            put("reqId", newNonce())
            put(
                "envelope",
                buildJsonObject {
                    put("wid", wid)
                    put("ke", ke)
                    put("kind", "removed")
                    put("rev", rev)
                    put("nonce", nonce)
                    put("ct", ct)
                },
            )
        }
        return PendingWidgetRemoval(id, wid, ke, rev, frame.toString())
    }

    private fun handleError(f: JsonObject): List<JsonObject> {
        val reqId = f["reqId"].s()
        val code = f["code"].s()
        val asked = reqId?.let(keyRequests::remove)
        if (asked != null) {
            if (code == "not_found") noKeyFromAccount = true
            // The relay passed the request on: this phone is no longer leaving.
            if (code != "signed_out") waitingForComputer = false
            // That pinned computer answered with no K to give; any other error leaves the wait running.
            if (code in ANSWERED_CODES) pinnedAnswered(asked)
        }
        // The relay holds no grant for this phone: ask a paired computer.
        if (reqId != null && reqId == fetchReqId) {
            fetchReqId = null
            return if (code == "not_found" && keyRequests.isEmpty()) listOfNotNull(keyRequestFrame()) else emptyList()
        }
        if (code == "rotating" && reqId != null && reqId in state.pendingRemovals) refusedRotating[reqId] = now()
        // Written for an older epoch: fetch the new K once the notice checks out. A refused
        // removal stays pending and is sealed again after the change-over.
        if (code == "stale_key" && noteNewer(f["dataKeyNotice"])) {
            save()
            return listOfNotNull(fetchFrame())
        }
        return emptyList()
    }

    /** Records a newer epoch from a `dataKeyNotice` the account signing key signed; true the first time it is seen. */
    private fun noteNewer(notice: JsonElement?): Boolean {
        val held = record ?: return false
        if (key == null) return false
        val ke = verifiedNoticeKe(notice, held.accountSignPub) ?: return false
        if (ke <= held.ke || ke <= (state.newerKe ?: 0)) return false
        state = state.copy(newerKe = ke, newerKeSeenAt = state.newerKeSeenAt ?: now())
        return true
    }

    /** Asks the relay for the grant a rotation left for this phone, for the newer epoch recorded. */
    private fun fetchFrame(): JsonObject? {
        val ke = state.newerKe ?: return null
        if (fetchReqId != null || keyRequests.isNotEmpty()) return null
        val reqId = newNonce()
        fetchReqId = reqId
        return buildJsonObject {
            put("type", "mobile.widgetKey.fetch")
            put("reqId", reqId)
            put("ke", ke)
        }
    }

    private fun syncFrame(): JsonObject = pageFrame(state.cursor)

    private fun pageFrame(cursor: Long): JsonObject = buildJsonObject {
        put("type", "mobile.widgets.sync")
        put("reqId", newNonce())
        put("cursor", cursor)
    }

    private fun resetSyncFrame(): JsonObject {
        val reqId = newNonce()
        resetReqId = reqId
        return buildJsonObject {
            put("type", "mobile.widgets.sync")
            put("reqId", reqId)
            put("cursor", 0)
            put("reset", true)
        }
    }

    private fun xpub(): String = toBase64Url(x25519Public(exchangeKey()))

    /** The pinned computers this phone still trusts: none in its own `removed`. */
    private fun pinned(): List<PairedDesktop> = desktops().filter { it.deviceId !in removed }

    /** [d] is a computer of this credential or of a pairing last said to be on the account, with the key pinned for it. */
    private fun onAccount(d: PairedDesktop): Boolean = accountComputers().any { it.deviceId == d.deviceId && it.signingKey == d.signingKey }

    /** The pinned computers K may be asked of. */
    private fun askable(): List<PairedDesktop> = pinned().filter(::onAccount)

    private fun keyRequestFrame(deviceId: String? = null): JsonObject? {
        val desktop = askable().firstOrNull { deviceId == null || it.deviceId == deviceId } ?: return null
        val xpub = xpub()
        val reqId = newNonce()
        val sentAt = now()
        keyRequests[reqId] = desktop.deviceId
        return buildJsonObject {
            put("type", "mobile.widgetKey.request")
            put("reqId", reqId)
            put("deviceId", desktop.deviceId)
            put("xpub", xpub)
            put("sentAt", sentAt)
            put("sig", sign(widgetKeyRequestMessage(reqId, phoneId, desktop.deviceId, xpub, sentAt)))
        }
    }

    /**
     * The fields a grant signs are joined by newlines: a value outside its
     * charset could shift them, so such a grant is dropped before any
     * signature or account signing key is looked at.
     */
    private fun grantFieldsValid(f: JsonObject): Boolean {
        val ke = f["ke"].ms() ?: return false
        val reqId = f["reqId"].s() ?: return false
        val deviceId = f["deviceId"].s() ?: return false
        val removed = removedOf(f) ?: return false
        return ke >= 1 && isWireId(phoneId) && isWireId(deviceId) && deviceId !in removed &&
            (isWireId(reqId) || reqId == "$ROTATION_GRANT_PREFIX$ke") &&
            isKey32(xpub()) && isKey32(f["epk"].s() ?: return false) && isKey32(f["accountSignPub"].s() ?: return false) &&
            grantByFieldsValid(f["grantBy"] ?: return true)
    }

    /** A grant's `removed`: required, each a wire deviceId, none twice; null when malformed. */
    private fun removedOf(f: JsonObject): List<String>? {
        val ids = (f["removed"] as? JsonArray)?.map { it.s()?.takeIf(::isWireDeviceId) ?: return null } ?: return null
        return ids.takeIf { it.toSet().size == it.size }
    }

    /** `grantBy`, when a grant carries one, is the v2 cert: all four fields, `xpub` included. */
    private fun grantByFieldsValid(g: JsonElement): Boolean {
        val o = g as? JsonObject ?: return false
        return isWireId(o["deviceId"].s() ?: return false) && isKey32(o["signingKey"].s() ?: return false) &&
            isKey32(o["xpub"].s() ?: return false) && o["sig"].s() != null
    }

    /** The fields every grant carries, checked against [signingKey]; the opened K, or null. */
    private fun openGrant(f: JsonObject, reqId: String, deviceId: String, ke: Long, accountSignPub: String, signingKey: String): ByteArray? {
        val epk = f["epk"].s() ?: return null
        val nonce = f["nonce"].s() ?: return null
        val ct = f["ct"].s() ?: return null
        val sig = f["sig"].s() ?: return null
        val removed = removedOf(f) ?: return null
        val xpub = xpub()
        if (!verify(signingKey, widgetKeyGrantMessage(deviceId, phoneId, reqId, xpub, epk, ke, nonce, ct, accountSignPub, removed), sig)) return null
        return widgetUnseal(exchangeKey(), epk, nonce, ct, widgetKeyInfo(phoneId, reqId, ke))?.takeIf { it.size == 32 }
    }

    /**
     * A grant whose fields check out. One more than [WIDGET_KE_AHEAD_MAX] above
     * the epoch held is ignored, unless it answers this phone's own request,
     * and K is asked for instead. One under a new account signing key goes to
     * [takeNewAccountKey]; the others are taken as before.
     */
    private fun takeGrant(f: JsonObject): List<JsonObject> {
        val ke = f["ke"].ms() ?: return emptyList()
        val accountSignPub = f["accountSignPub"].s() ?: return emptyList()
        val held = record?.takeIf { key != null }
        val asked = f["reqId"].s()?.let(keyRequests::get)
        val own = asked != null && f["deviceId"].s() == asked
        if (held != null && ke - held.ke > WIDGET_KE_AHEAD_MAX && !own) {
            return if (keyRequests.isEmpty()) listOfNotNull(keyRequestFrame()) else emptyList()
        }
        val before = record
        val out = when {
            held != null && accountSignPub != held.accountSignPub -> if (ke > held.ke) takeNewAccountKey(f, own) else emptyList()
            f["reqId"].s()?.startsWith(ROTATION_GRANT_PREFIX) == true -> takeRotationGrant(f)
            else -> takeKey(f)
        }
        // A pinned computer answered with nothing this phone can take.
        if (own && record === before) pinnedAnswered(asked!!)
        return out
    }

    /**
     * A grant under an account signing key other than the one held
     * (`accountSignPub'`, a removal rotation's): taken only when signed with the
     * key pinned for its own `deviceId`, from a computer of this credential or of
     * a pairing last said to be on the signed-in account, and either a rotation's
     * grant or the answer to this phone's request. Taking it applies its
     * `removed`. One that no pinned computer signed sends this phone to ask its
     * pinned computers ([beginAskPinned]).
     */
    private fun takeNewAccountKey(f: JsonObject, own: Boolean): List<JsonObject> {
        val ke = f["ke"].ms() ?: return emptyList()
        val reqId = f["reqId"].s() ?: return emptyList()
        val deviceId = f["deviceId"].s() ?: return emptyList()
        val accountSignPub = f["accountSignPub"].s() ?: return emptyList()
        // Signed by a computer this phone removed: dropped, nothing to ask.
        if (signedBy(f, ke, accountSignPub, desktops().filter { it.deviceId in removed })) return emptyList()
        if (!signedBy(f, ke, accountSignPub, pinned())) return beginAskPinned(ke)
        val signer = pinned().firstOrNull { it.deviceId == deviceId } ?: return emptyList()
        if (!onAccount(signer)) return emptyList()
        if (!own && reqId != "$ROTATION_GRANT_PREFIX$ke") return emptyList()
        val raw = openGrant(f, reqId, deviceId, ke, accountSignPub, signer.signingKey) ?: return emptyList()
        addRemoved(removedOf(f).orEmpty())
        return changeOver(raw, ke, accountSignPub, certified = null)
    }

    /**
     * Needs to pair another computer, condition 1, is decided only after asking:
     * each pinned computer not in this phone's `removed` is asked for K in turn.
     * The wait is counted once per epoch; the grant also counts as a newer epoch
     * seen, for the notice after 24 hours. K and the widgets stay meanwhile.
     */
    private fun beginAskPinned(ke: Long): List<JsonObject> {
        if (ke > (state.newerKe ?: 0)) {
            state = state.copy(newerKe = ke, newerKeSeenAt = state.newerKeSeenAt ?: now())
            save()
        }
        // Started once per change-over: no later grant starts it over.
        if (askPinned != null) return emptyList()
        askPinned = AskPinned(emptySet(), 0, now())
        return askEveryPinned()
    }

    /** Asks every pinned computer for K; with none to ask, this phone needs to pair another computer. */
    private fun askEveryPinned(): List<JsonObject> {
        val a = askPinned ?: return emptyList()
        val frames = askable().mapNotNull { keyRequestFrame(it.deviceId) }
        if (frames.isEmpty()) {
            enterNeedsAnotherComputer()
            return emptyList()
        }
        askPinned = AskPinned(keyRequests.values.toSet(), a.waited, a.since)
        return frames
    }

    /** [deviceId] answered this phone's request with no grant it can take; once every one has, it needs to pair another computer. */
    private fun pinnedAnswered(deviceId: String) {
        val a = askPinned ?: return
        val waiting = a.waiting - deviceId
        askPinned = AskPinned(waiting, a.waited, a.since)
        if (waiting.isEmpty()) enterNeedsAnotherComputer()
    }

    /** Adds to this phone's own `removed`, a set of at most [WIDGET_REMOVED_MAX], the oldest dropped first. */
    private fun addRemoved(ids: List<String>) {
        val next = (removed + ids.filter { it !in removed }).takeLast(WIDGET_REMOVED_MAX)
        if (next == removed) return
        removed = next
        saveRemoved(next)
    }

    /** Takes [ids] out of this phone's own `removed`: paired again, or certified again for the current epoch. */
    fun readmit(ids: Set<String>) {
        if (removed.none { it in ids }) return
        removed = removed - ids
        saveRemoved(removed)
    }

    /**
     * The `computers:[cert]` of `mobile.widgets`, replacing the list held: each
     * a v2 cert for the epoch held that verifies under the account signing key
     * held; any other is skipped. A computer certified so leaves `removed`.
     */
    private fun takeComputers(json: JsonElement?) {
        val held = record ?: return
        val list = (json as? JsonArray).orEmpty().mapNotNull { cert(it, held.ke, held.accountSignPub) }.distinctBy { it.deviceId }
        readmit(list.map { it.deviceId }.toSet())
        if (list == held.computers) return
        val next = held.copy(computers = list)
        saveKey(next)
        record = next
    }

    private fun cert(json: JsonElement, ke: Long, accountSignPub: String): CertifiedComputer? {
        val o = json as? JsonObject ?: return null
        val deviceId = o["deviceId"].s()?.takeIf(::isWireDeviceId) ?: return null
        val signingKey = o["signingKey"].s()?.takeIf(::isKey32) ?: return null
        val xpub = o["xpub"].s()?.takeIf(::isKey32) ?: return null
        val sig = o["sig"].s() ?: return null
        return CertifiedComputer(deviceId, signingKey).takeIf { verify(accountSignPub, widgetGrantByMessage(ke, deviceId, signingKey, xpub), sig) }
    }

    /**
     * Whether one of [computers] signed the grant. Decided by checking `sig`
     * (and `grantBy.sig`) against each computer's key, never by the
     * `deviceId`s, which the relay fills in or passes on unchecked.
     */
    private fun signedBy(f: JsonObject, ke: Long, accountSignPub: String, computers: List<PairedDesktop>): Boolean {
        val reqId = f["reqId"].s() ?: ""
        val epk = f["epk"].s() ?: ""
        val nonce = f["nonce"].s() ?: ""
        val ct = f["ct"].s() ?: ""
        val sig = f["sig"].s()
        val removed = removedOf(f).orEmpty()
        val grantBy = f["grantBy"] as? JsonObject
        val xpub = xpub()
        return computers.any { d ->
            val grantSigned = sig != null &&
                verify(d.signingKey, widgetKeyGrantMessage(d.deviceId, phoneId, reqId, xpub, epk, ke, nonce, ct, accountSignPub, removed), sig)
            val byDevice = grantBy?.get("deviceId").s()
            val byKey = grantBy?.get("signingKey").s()
            val byXpub = grantBy?.get("xpub").s()
            val bySig = grantBy?.get("sig").s()
            val grantBySigned = byDevice != null && byKey != null && byXpub != null && bySig != null &&
                verify(d.signingKey, widgetGrantByMessage(ke, byDevice, byKey, byXpub), bySig)
            grantSigned || grantBySigned
        }
    }

    /** No pinned computer can give this phone K: K goes and the widgets show the notice until another computer's grant is taken. */
    private fun enterNeedsAnotherComputer() {
        key?.erase()
        key = null
        record = null
        dropKey()
        keyRequests.clear()
        fetchReqId = null
        paging = null
        askPinned = null
        // Every envelope and value goes with K; the notice and the highest revs stay.
        store.clear()
        state = WidgetSyncState(revs = state.revs, needsAnotherComputer = true)
        save()
        // Ask a computer known to be on the account for K right away; nothing when there is none.
        keyRequestFrame()?.let(outbox::add)
        changed()
    }

    /** The answer to this phone's own request, from the computer it asked, which it pinned at pairing. */
    private fun takeKey(f: JsonObject): List<JsonObject> {
        val reqId = f["reqId"].s() ?: return emptyList()
        val deviceId = keyRequests[reqId] ?: return emptyList()
        if (f["deviceId"].s() != deviceId) return emptyList()
        // The relay passed the request on: this phone is no longer leaving.
        waitingForComputer = false
        val desktop = pinned().firstOrNull { it.deviceId == deviceId } ?: return emptyList()
        // The first K comes only from a computer known to be on the account.
        if (record == null && !onAccount(desktop)) return emptyList()
        val ke = f["ke"].ms() ?: return emptyList()
        val accountSignPub = f["accountSignPub"].s() ?: return emptyList()
        if (ke <= epoch) return emptyList()
        if (record != null && record?.accountSignPub != accountSignPub) return emptyList()
        val raw = openGrant(f, reqId, deviceId, ke, accountSignPub, desktop.signingKey) ?: return emptyList()
        keyRequests.remove(reqId)
        return changeOver(raw, ke, accountSignPub, certified = null)
    }

    /**
     * A grant a rotation made ahead of time (`rotate:<ke>`): taken only above
     * the epoch held, with `grantBy` signed by the account signing key this
     * phone already holds, and the grant signed by the key it certifies. That
     * cert takes its computer out of this phone's `removed`.
     */
    private fun takeRotationGrant(f: JsonObject): List<JsonObject> {
        val held = record ?: return emptyList()
        if (key == null) return emptyList()
        val ke = f["ke"].ms() ?: return emptyList()
        val reqId = f["reqId"].s() ?: return emptyList()
        val deviceId = f["deviceId"].s() ?: return emptyList()
        if (reqId != "$ROTATION_GRANT_PREFIX$ke" || ke <= epoch) return emptyList()
        if (f["accountSignPub"].s() != held.accountSignPub) return emptyList()
        val grantBy = f["grantBy"] as? JsonObject ?: return emptyList()
        val certified = CertifiedComputer(grantBy["deviceId"].s() ?: return emptyList(), grantBy["signingKey"].s() ?: return emptyList())
        val certXpub = grantBy["xpub"].s() ?: return emptyList()
        val certSig = grantBy["sig"].s() ?: return emptyList()
        if (certified.deviceId != deviceId) return emptyList()
        if (!verify(held.accountSignPub, widgetGrantByMessage(ke, certified.deviceId, certified.signingKey, certXpub), certSig)) return emptyList()
        val raw = openGrant(f, reqId, deviceId, ke, held.accountSignPub, certified.signingKey) ?: return emptyList()
        readmit(setOf(certified.deviceId))
        return changeOver(raw, ke, held.accountSignPub, certified)
    }

    /**
     * Takes K of epoch [ke]: keeps it in Keystore, erases the old K, seals held
     * removals again under it, and syncs with `reset:true`. The widgets keep
     * their last content until that sync is answered.
     */
    private fun changeOver(raw: ByteArray, ke: Long, accountSignPub: String, certified: CertifiedComputer?): List<JsonObject> {
        val k = WidgetContentKey.of(raw) ?: return emptyList()
        val next = WidgetKeyRecord(toBase64Url(raw), ke, accountSignPub, certified)
        raw.fill(0)
        saveKey(next)
        key?.erase()
        key = k
        record = next
        keyRequests.clear()
        fetchReqId = null
        paging = null
        askPinned = null
        refusedRotating.clear()
        noKeyFromAccount = false
        waitingForComputer = false
        var pending = state.pendingRemovals
        val resealed = mutableListOf<JsonObject>()
        for ((reqId, p) in state.pendingRemovals.entries.sortedBy { it.key }) {
            if (p.ke >= ke) continue
            pending = pending - reqId
            // A removal still held: sealed under the new K with its new wid, so the relay never works one out.
            val q = sealRemoval(p.id, k, ke, p.rev)
            state = state.copy(ids = state.ids + (q.wid to q.id), revs = state.revs + ("${q.wid}/removed" to q.rev))
            pending = pending + (reqIdOf(q) to q)
            resealed += Json.parseToJsonElement(q.frame) as JsonObject
        }
        state = state.copy(
            dataKey = null,
            values = emptyMap(),
            pendingRemovals = pending,
            resetPending = true,
            newerKe = null,
            newerKeSeenAt = null,
            needsAnotherComputer = false,
        )
        save()
        // The widgets no longer need to sync again.
        changed()
        return resealed + resetSyncFrame()
    }

    /**
     * Signing out, deleting the account or unpairing: K leaves memory (its bytes
     * are erased) and nothing is sealed with it again. The caller clears what is
     * kept in Keystore and on disk.
     */
    fun forgetKey() {
        key?.erase()
        key = null
        record = null
        keyRequests.clear()
        fetchReqId = null
        resetReqId = null
        paging = null
        askPinned = null
        refusedRotating.clear()
        noKeyFromAccount = false
        waitingForComputer = false
        caughtUp = false
        changed = {}
    }

    /**
     * Drops the unknown-computer widgets of every computer now pinned: the sync
     * with `reset:true` after pairing brings them back. Returns whether any went.
     */
    private fun forgetPinned(): Boolean {
        val pinned = desktops().map { it.deviceId }.toSet()
        val kept = state.unknownWidgets.filterValues { it !in pinned }
        if (kept.size == state.unknownWidgets.size) return false
        state = state.copy(unknownWidgets = kept)
        return true
    }

    private fun apply(f: JsonObject) {
        val k = key ?: return
        forgetPinned()
        WidgetDataKeyBlob.from(f["dataKey"])?.takeIf { it.ke == epoch }?.let { state = state.copy(dataKey = it) }
        val envelopes = (f["envelopes"] as? JsonArray).orEmpty().mapNotNull(WidgetEnvelope::from).sortedBy { it.rev }
        for (e in envelopes) {
            // Another epoch is dropped: its `ke` proves nothing, the relay can write any.
            if (e.ke == epoch) applyEnvelope(e, k)
        }
        var values = state.values
        for (v in (f["values"] as? JsonArray).orEmpty().mapNotNull(WidgetSealedValue::from)) {
            if (v.ke != epoch) continue
            if (v.rev > (values[v.kid]?.rev ?: -1) && v.rev <= now() + WIDGET_REV_AHEAD_MS) values = values + (v.kid to v)
        }
        state = state.copy(values = values)
        writeValues(k)
        // Saved before telling: the home-screen widgets and the page read the unknown-computer widgets from the file.
        save()
        changed()
    }

    private fun rev(wid: String, kind: String): Long = state.revs["$wid/$kind"] ?: -1

    private fun applyEnvelope(e: WidgetEnvelope, k: WidgetContentKey) {
        val newest = if (e.kind == "removed") {
            maxOf(rev(e.wid, "def"), rev(e.wid, "data"), rev(e.wid, "removed"))
        } else {
            maxOf(rev(e.wid, e.kind), rev(e.wid, "removed"))
        }
        // Too far ahead could put the widget out of reach of every later update.
        if (e.rev <= newest || e.rev > now() + WIDGET_REV_AHEAD_MS) return
        val held = record?.takeIf { it.ke == epoch }
        when (val check = openWidgetEnvelope(e, k, epoch, pinned(), held?.certified, held?.computers.orEmpty(), removed.toSet())) {
            WidgetEnvelopeCheck.Rejected -> return
            is WidgetEnvelopeCheck.UnknownComputer -> {
                // Its rev is not kept: the sync with `reset:true` after pairing opens it again.
                // Nothing a paired computer signed is checked here, so it may only add a notice for a widget this
                // phone holds no verified rev of, and only up to the account's widget count; a removal only drops one.
                val known = check.id in state.unknownWidgets
                val unknown = when {
                    e.kind == "removed" -> state.unknownWidgets - check.id
                    known -> state.unknownWidgets + (check.id to check.deviceId)
                    newest >= 0 || store.load(check.id) != null -> state.unknownWidgets
                    state.unknownWidgets.size >= AgentWidgetLimits.WIDGETS_PER_ACCOUNT -> state.unknownWidgets
                    else -> state.unknownWidgets + (check.id to check.deviceId)
                }
                state = state.copy(unknownWidgets = unknown)
                return
            }
            is WidgetEnvelopeCheck.Opened -> {
                val w = check.envelope
                // Arrived or removed: no longer waiting for its computer to be paired.
                state = state.copy(unknownWidgets = state.unknownWidgets - w.id)
                when (w.kind) {
                    "def" -> {
                        val meta = AgentWidgetMeta(by = w.by, agent = w.agent.ifEmpty { null }, updatedAt = e.rev)
                        if (!store.save(w.body.toByteArray(Charsets.UTF_8), meta)) return
                    }
                    "data" -> {
                        if (store.load(w.id) == null || w.body.toByteArray(Charsets.UTF_8).size > AgentWidgetLimits.DATA_BYTES + 16) return
                        val data = runCatching { (Json.parseToJsonElement(w.body) as? JsonObject)?.get("data") as? JsonObject }.getOrNull() ?: return
                        val text = data.toString()
                        if (text.toByteArray(Charsets.UTF_8).size > AgentWidgetLimits.DATA_BYTES) return
                        store.saveData(w.id, text)
                        store.saveMeta(w.id, (store.meta(w.id) ?: AgentWidgetMeta(by = w.by)).copy(updatedAt = e.rev))
                    }
                    else -> store.remove(w.id)
                }
                state = state.copy(ids = state.ids + (e.wid to w.id), revs = state.revs + ("${e.wid}/${e.kind}" to e.rev))
            }
        }
    }

    /** Opens the values the held widgets read and writes them by key for the widgets. */
    private fun writeValues(k: WidgetContentKey) {
        val priv = state.dataKey?.open(k, epoch) ?: return
        val out = linkedMapOf<String, JsonElement>()
        for (p in store.all()) {
            val ref = (p as? AgentWidgetParse.Widget)?.definition?.dataRef ?: continue
            val v = state.values[k.hid(ref)]?.takeIf { it.ke == epoch } ?: continue
            val plain = widgetUnseal(priv, v.epk, v.nonce, v.ct, widgetKVInfo(v.kid, v.rev)) ?: continue
            if (plain.size > AgentWidgetLimits.DATA_BYTES) continue
            val value = runCatching { Json.parseToJsonElement(plain.toString(Charsets.UTF_8)) }.getOrNull() ?: continue
            out[ref.removePrefix("kv:")] = value
        }
        priv.fill(0)
        store.saveKVValues(out)
    }

    /**
     * After a reset: drop what the relay no longer has. Revisions are never
     * forgotten, so a reset cannot bring back anything older than what was shown.
     */
    private fun keptWids(f: JsonObject): Set<String> = (f["envelopes"] as? JsonArray).orEmpty().mapNotNull(WidgetEnvelope::from)
        .filter { it.kind != "removed" && it.ke == epoch }.map { it.wid }.toSet()

    private fun keptKids(f: JsonObject): Set<String> =
        (f["values"] as? JsonArray).orEmpty().mapNotNull { WidgetSealedValue.from(it)?.takeIf { v -> v.ke == epoch }?.kid }.toSet()

    private fun dropAllBut(kept: Set<String>, values: Set<String>) {
        val k = key ?: return
        for (w in store.held()) if (k.hid("widget:${w.id}") !in kept) store.remove(w.id)
        state = state.copy(values = state.values.filterKeys { it in values })
        writeValues(k)
        changed()
    }

    private fun save() {
        runCatching {
            store.directory.mkdirs()
            val tmp = File(store.directory, "sync.state.tmp")
            tmp.writeText(json.encodeToString(WidgetSyncState.serializer(), state))
            if (!tmp.renameTo(stateFile)) {
                stateFile.delete()
                tmp.renameTo(stateFile)
            }
        }
    }
}
