package dev.navide.mobile.unpair

import dev.navide.mobile.crypto.utf8
import dev.navide.mobile.identity.Credential
import dev.navide.mobile.identity.PhoneKeys
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/** How long the phone waits for the relay to take its unpair frames. */
const val UNPAIR_TIMEOUT_MS = 10_000L

/** The exact bytes the phone signs for `mobile.unpair` (v2). */
fun unpairMessage(reqId: String, phoneId: String, deviceId: String, pairingId: String, sentAt: Long): ByteArray =
    utf8(listOf("navide/mobile-unpair/v2", reqId, phoneId, deviceId, pairingId, sentAt.toString()).joinToString("\n"))

/** One signed `mobile.unpair`, ready to send as is. */
@Serializable
data class UnpairFrame(val reqId: String, val deviceId: String, val pairingId: String, val sentAt: Long, val sig: String)

fun unpairFrame(f: UnpairFrame): String = buildJsonObject {
    put("type", "mobile.unpair")
    put("reqId", f.reqId)
    put("deviceId", f.deviceId)
    put("pairingId", f.pairingId)
    put("sentAt", f.sentAt)
    put("sig", f.sig)
}.toString()

/**
 * All the phone keeps after unpairing while the relay has not yet taken the
 * frames: what it needs to open a session, and the signed frames. The relay
 * gives each computer its own phoneId and token, so there is one record per
 * credential unpaired.
 */
@Serializable
data class PendingUnpair(val phoneId: String, val token: String, val frames: List<UnpairFrame>) {
    override fun toString(): String = "PendingUnpair(phoneId=$phoneId, frames=${frames.size})"
}

private val json = Json { ignoreUnknownKeys = true }

fun encodePendingUnpairs(p: List<PendingUnpair>): String = json.encodeToString(p)

/** Unreadable data is no record; a single record (the first stored form) is read as one. */
fun decodePendingUnpairs(raw: String?): List<PendingUnpair> {
    if (raw == null) return emptyList()
    return runCatching { json.decodeFromString<List<PendingUnpair>>(raw) }.getOrNull()
        ?: runCatching { listOf(json.decodeFromString<PendingUnpair>(raw)) }.getOrDefault(emptyList())
}

/** One frame per paired computer, naming the pairing it ends, signed with the phone's pairing key at [now]. */
fun signUnpair(c: Credential, keys: PhoneKeys, now: Long, newReqId: () -> String): PendingUnpair =
    PendingUnpair(
        c.phoneId,
        c.token,
        c.desktops.map { d ->
            val reqId = newReqId()
            UnpairFrame(reqId, d.deviceId, d.pairingId, now, keys.sign(unpairMessage(reqId, c.phoneId, d.deviceId, d.pairingId, now)))
        },
    )

/** What came of one attempt: the reqIds the relay accepted, or that the hello was refused with 4401. */
data class UnpairOutcome(val accepted: Set<String>, val revoked: Boolean = false)

/** Close code for a hello whose credential the relay already ended. */
private const val CLOSE_REVOKED = 4401

/**
 * What one unpair connection has seen. A frame counts as delivered only on
 * `mobile.unpair.accepted` with its own reqId and deviceId; the credential
 * counts as already ended only when the hello is refused with 4401. Any other
 * close, the relay's 1000 "unpaired" included, proves nothing and the frames
 * stay for the next connection. Callbacks may come from the socket thread.
 */
class UnpairReply(private val pending: PendingUnpair) {
    private val accepted = HashSet<String>()
    private var helloSent = false
    private var revoked = false

    /** True once nothing more is expected on this connection. */
    var done = false
        private set

    @Synchronized
    fun onHelloSent() {
        helloSent = true
    }

    /** The frames to send in answer to [type] (the unpair frames once the session is ready). */
    @Synchronized
    fun onFrame(type: String?, reqId: String?, deviceId: String?): List<String> {
        when (type) {
            "mobile.ready" -> return pending.frames.map(::unpairFrame)
            "mobile.unpair.accepted" -> {
                if (pending.frames.any { it.reqId == reqId && it.deviceId == deviceId }) accepted += reqId!!
                if (accepted.size == pending.frames.size) done = true
            }
        }
        return emptyList()
    }

    @Synchronized
    fun onClose(code: Int) {
        if (code == CLOSE_REVOKED && helloSent) revoked = true
        done = true
    }

    @Synchronized
    fun outcome() = UnpairOutcome(accepted.toSet(), revoked)
}

/** Where the pending records live. In the app they are sealed in [dev.navide.mobile.identity.SecureStore]. */
interface UnpairStore {
    /** Drops the credential and everything kept for it; the pending records become [pending]. */
    fun replacePairing(pending: List<PendingUnpair>)

    /** In one write: only [credentials] stay paired, and the pending records become [pending]. */
    fun keepPairings(credentials: List<Credential>, pending: List<PendingUnpair>)
    fun loadPendingUnpairs(): List<PendingUnpair>

    /** An empty list deletes the records. */
    fun savePendingUnpairs(pending: List<PendingUnpair>)
}

/** Opens a session with the record's credential, sends its frames and reports what was accepted. */
fun interface UnpairSender {
    suspend fun send(pending: PendingUnpair, timeoutMs: Long): UnpairOutcome
}

/**
 * Unpairing on the phone (protocol.md, Session): the pairing is cleared at
 * once, only the signed frames are kept until the relay has them.
 * Store calls block; call from a background dispatcher.
 */
class Unpairer(private val store: UnpairStore, private val sender: UnpairSender) {
    private val lock = Mutex()

    /** Signs the frames and clears the pairing; records still waiting from earlier unpairs stay. Call [flush] afterwards. */
    suspend fun begin(c: Credential, keys: PhoneKeys, now: Long, newReqId: () -> String) = beginAll(listOf(c), keys, now, newReqId)

    /** As [begin], for every credential: one record each. */
    suspend fun beginAll(credentials: List<Credential>, keys: PhoneKeys, now: Long, newReqId: () -> String) = lock.withLock {
        store.replacePairing(store.loadPendingUnpairs() + credentials.map { signUnpair(it, keys, now, newReqId) })
    }

    /**
     * Unpairs only [ended] and keeps [kept] paired, in one write (the same
     * computer paired again: its old credential goes). Call [flush] afterwards.
     */
    suspend fun replace(ended: List<Credential>, kept: List<Credential>, keys: PhoneKeys, now: Long, newReqId: () -> String) = lock.withLock {
        store.keepPairings(kept, store.loadPendingUnpairs() + ended.map { signUnpair(it, keys, now, newReqId) })
    }

    /** Sends whatever is still waiting, each record with its own credential; a record goes once every frame is accepted. */
    suspend fun flush() = lock.withLock {
        val all = store.loadPendingUnpairs()
        if (all.isEmpty()) return@withLock
        val left = all.mapNotNull { pending ->
            val out = sender.send(pending, UNPAIR_TIMEOUT_MS)
            // A hello refused with 4401: the relay already ended this credential, so the unpair went through.
            val frames = if (out.revoked) emptyList() else pending.frames.filterNot { it.reqId in out.accepted }
            if (frames.isEmpty()) null else pending.copy(frames = frames)
        }
        if (left != all) store.savePendingUnpairs(left)
    }
}
