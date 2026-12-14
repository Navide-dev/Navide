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
 * frames: what it needs to open a session, and the signed frames.
 */
@Serializable
data class PendingUnpair(val phoneId: String, val token: String, val frames: List<UnpairFrame>) {
    override fun toString(): String = "PendingUnpair(phoneId=$phoneId, frames=${frames.size})"
}

private val json = Json { ignoreUnknownKeys = true }

fun encodePendingUnpair(p: PendingUnpair): String = json.encodeToString(p)

/** Unreadable data is no record. */
fun decodePendingUnpair(raw: String?): PendingUnpair? = try {
    raw?.let { json.decodeFromString<PendingUnpair>(it) }
} catch (_: Exception) {
    null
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

/** What came of one attempt: the reqIds the relay accepted, or that the credential no longer opens a session. */
data class UnpairOutcome(val accepted: Set<String>, val revoked: Boolean = false)

/** Where the pending record lives. In the app it is sealed in [dev.navide.mobile.identity.SecureStore]. */
interface UnpairStore {
    /** Drops the credential and everything kept for it, keeping only [pending]. */
    fun replacePairing(pending: PendingUnpair)
    fun loadPendingUnpair(): PendingUnpair?

    /** Null deletes the record. */
    fun savePendingUnpair(pending: PendingUnpair?)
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

    /** Signs the frames and clears the pairing. Call [flush] afterwards to send them. */
    fun begin(c: Credential, keys: PhoneKeys, now: Long, newReqId: () -> String) {
        store.replacePairing(signUnpair(c, keys, now, newReqId))
    }

    /** Sends whatever is still waiting; the record goes once every frame is accepted. */
    suspend fun flush() = lock.withLock {
        val pending = store.loadPendingUnpair() ?: return@withLock
        val out = sender.send(pending, UNPAIR_TIMEOUT_MS)
        // A credential that no longer opens a session was already removed on the computer.
        val left = if (out.revoked) emptyList() else pending.frames.filterNot { it.reqId in out.accepted }
        if (left.size != pending.frames.size) store.savePendingUnpair(if (left.isEmpty()) null else pending.copy(frames = left))
    }

    /** The phone was paired again with these computers: their old frames would remove the new pairing. */
    suspend fun forget(deviceIds: Collection<String>) = lock.withLock {
        val pending = store.loadPendingUnpair() ?: return@withLock
        val left = pending.frames.filterNot { it.deviceId in deviceIds }
        if (left.size != pending.frames.size) store.savePendingUnpair(if (left.isEmpty()) null else pending.copy(frames = left))
    }
}
