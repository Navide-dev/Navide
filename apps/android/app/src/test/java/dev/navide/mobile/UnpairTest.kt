package dev.navide.mobile

import dev.navide.mobile.connection.parseFrame
import dev.navide.mobile.identity.Credential
import dev.navide.mobile.identity.PairedDesktop
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.identity.verify
import dev.navide.mobile.model.str
import dev.navide.mobile.unpair.PendingUnpair
import dev.navide.mobile.unpair.UNPAIR_TIMEOUT_MS
import dev.navide.mobile.unpair.UnpairOutcome
import dev.navide.mobile.unpair.UnpairStore
import dev.navide.mobile.unpair.Unpairer
import dev.navide.mobile.unpair.decodePendingUnpair
import dev.navide.mobile.unpair.encodePendingUnpair
import dev.navide.mobile.unpair.signUnpair
import dev.navide.mobile.unpair.unpairFrame
import dev.navide.mobile.unpair.unpairMessage
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class UnpairTest {
    private val phone = PhoneKeys(ByteArray(32) { (it + 7).toByte() })
    private val credential = Credential(
        "phone-1",
        "token-1",
        listOf(PairedDesktop("dev-1", "Studio", "key-a"), PairedDesktop("dev-2", "Laptop", "key-b")),
    )
    private var n = 0
    private val newReqId = { "req-${++n}" }

    /** A store like SecureStore: the credential, the kept conversations and the pending record. */
    private class FakeStore : UnpairStore {
        var credential: String? = "credential"
        var history: String? = "history"
        var pending: PendingUnpair? = null
        override fun replacePairing(pending: PendingUnpair) {
            credential = null
            history = null
            this.pending = pending
        }
        override fun loadPendingUnpair() = pending
        override fun savePendingUnpair(pending: PendingUnpair?) {
            this.pending = pending
        }
    }

    private class FakeSender(var answer: (PendingUnpair) -> UnpairOutcome) : dev.navide.mobile.unpair.UnpairSender {
        val sent = mutableListOf<PendingUnpair>()
        var timeout = 0L
        override suspend fun send(pending: PendingUnpair, timeoutMs: Long): UnpairOutcome {
            sent += pending
            timeout = timeoutMs
            return answer(pending)
        }
    }

    private val offline = { _: PendingUnpair -> UnpairOutcome(emptySet()) }
    private val acceptAll = { p: PendingUnpair -> UnpairOutcome(p.frames.map { it.reqId }.toSet()) }

    @Test
    fun signsTheNewlineJoinedString() {
        assertEquals(
            "navide/mobile-unpair/v1\nreq-1\nphone-1\ndev-1\n1700000000000",
            unpairMessage("req-1", "phone-1", "dev-1", 1_700_000_000_000).toString(Charsets.UTF_8),
        )
    }

    @Test
    fun oneSignedFramePerPairedComputer() {
        val p = signUnpair(credential, phone, 1_700_000_000_000, newReqId)
        assertEquals(listOf("dev-1", "dev-2"), p.frames.map { it.deviceId })
        assertEquals(listOf("req-1", "req-2"), p.frames.map { it.reqId })
        for (f in p.frames) {
            assertTrue(verify(phone.publicKey, unpairMessage(f.reqId, "phone-1", f.deviceId, f.sentAt), f.sig))
        }
        val frame = parseFrame(unpairFrame(p.frames[0]))!!
        assertEquals(setOf("type", "reqId", "deviceId", "sentAt", "sig"), frame.keys)
        assertEquals("mobile.unpair", frame["type"].str())
        assertEquals("req-1", frame["reqId"].str())
    }

    @Test
    fun theRecordKeepsOnlyTheCredentialToConnectAndTheFrames() {
        val p = signUnpair(credential, phone, 1, newReqId)
        val o = Json.parseToJsonElement(encodePendingUnpair(p)).jsonObject
        assertEquals(setOf("phoneId", "token", "frames"), o.keys)
        val raw = encodePendingUnpair(p)
        assertFalse(raw.contains("Studio"))
        assertFalse(raw.contains("key-a"))
        assertEquals(p, decodePendingUnpair(raw))
        assertNull(decodePendingUnpair("not json"))
    }

    @Test
    fun offlineTheRecordStaysAndTheRestOfThePairingIsGone() = runBlocking {
        val store = FakeStore()
        val sender = FakeSender(offline)
        val u = Unpairer(store, sender)
        u.begin(credential, phone, 1, newReqId)
        u.flush()
        assertNull(store.credential)
        assertNull(store.history)
        assertEquals(2, store.pending!!.frames.size)
        assertEquals("token-1", store.pending!!.token)
        assertEquals(UNPAIR_TIMEOUT_MS, sender.timeout)
    }

    @Test
    fun onReconnectTheFramesAreSentAndTheRecordDeleted() = runBlocking {
        val store = FakeStore()
        val sender = FakeSender(offline)
        val u = Unpairer(store, sender)
        u.begin(credential, phone, 1, newReqId)
        u.flush()
        val first = store.pending
        sender.answer = acceptAll
        u.flush()
        assertEquals(first, sender.sent.last())
        assertNull(store.pending)
        u.flush()
        assertEquals(2, sender.sent.size)
    }

    @Test
    fun onlyTheFramesNotAcceptedStay() = runBlocking {
        val store = FakeStore()
        val u = Unpairer(store, FakeSender { UnpairOutcome(setOf("req-1")) })
        u.begin(credential, phone, 1, newReqId)
        u.flush()
        assertEquals(listOf("req-2"), store.pending!!.frames.map { it.reqId })
    }

    @Test
    fun aCredentialAlreadyRemovedDropsTheRecord() = runBlocking {
        val store = FakeStore()
        val u = Unpairer(store, FakeSender { UnpairOutcome(emptySet(), revoked = true) })
        u.begin(credential, phone, 1, newReqId)
        u.flush()
        assertNull(store.pending)
    }

    @Test
    fun pairingAgainWithAComputerDropsItsOldFrame() = runBlocking {
        val store = FakeStore()
        val u = Unpairer(store, FakeSender(offline))
        u.begin(credential, phone, 1, newReqId)
        u.forget(listOf("dev-1"))
        assertEquals(listOf("dev-2"), store.pending!!.frames.map { it.deviceId })
        u.forget(listOf("dev-2"))
        assertNull(store.pending)
    }
}
