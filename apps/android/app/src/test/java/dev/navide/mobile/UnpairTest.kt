package dev.navide.mobile

import dev.navide.mobile.connection.parseFrame
import dev.navide.mobile.identity.Credential
import dev.navide.mobile.identity.PairedDesktop
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.identity.verify
import dev.navide.mobile.model.str
import dev.navide.mobile.pairing.PairOffer
import dev.navide.mobile.pairing.acceptApproval
import dev.navide.mobile.pairing.approvalMessage
import dev.navide.mobile.unpair.PendingUnpair
import dev.navide.mobile.unpair.UNPAIR_TIMEOUT_MS
import dev.navide.mobile.unpair.UnpairOutcome
import dev.navide.mobile.unpair.UnpairStore
import dev.navide.mobile.unpair.Unpairer
import dev.navide.mobile.unpair.UnpairReply
import dev.navide.mobile.unpair.decodePendingUnpairs
import dev.navide.mobile.unpair.encodePendingUnpairs
import dev.navide.mobile.unpair.signUnpair
import dev.navide.mobile.unpair.unpairFrame
import dev.navide.mobile.unpair.unpairMessage
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.put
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
        listOf(PairedDesktop("dev-1", "Studio", "key-a", "pair-a"), PairedDesktop("dev-2", "Laptop", "key-b")),
    )
    private var n = 0
    private val newReqId = { "req-${++n}" }

    /** A store like SecureStore: the credential, the kept conversations and the pending records. */
    private class FakeStore : UnpairStore {
        var credential: String? = "credential"
        var history: String? = "history"
        var records: List<PendingUnpair> = emptyList()
        val pending: PendingUnpair? get() = records.singleOrNull()
        override fun replacePairing(pending: List<PendingUnpair>) {
            credential = null
            history = null
            records = pending
        }
        var kept: List<Credential>? = null
        override fun keepPairings(credentials: List<Credential>, pending: List<PendingUnpair>) {
            kept = credentials
            records = pending
        }
        override fun loadPendingUnpairs() = records
        override fun savePendingUnpairs(pending: List<PendingUnpair>) {
            records = pending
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
            "navide/mobile-unpair/v2\nreq-1\nphone-1\ndev-1\npair-a\n1700000000000",
            unpairMessage("req-1", "phone-1", "dev-1", "pair-a", 1_700_000_000_000).toString(Charsets.UTF_8),
        )
    }

    @Test
    fun theApprovalsPairingIdIsKeptWithThatComputer() {
        val desk = PhoneKeys(ByteArray(32) { (it + 1).toByte() })
        val offer = PairOffer("desk-1", desk.publicKey, "desk-nonce", "ABCD-1234")
        val sig = desk.sign(approvalMessage("desk-1", phone.publicKey, "nonce-1"))
        fun approved(pairingId: String?) = buildJsonObject {
            put("type", "mobile.pair.approved")
            put("phoneId", "phone-9")
            put("token", "fake-token")
            put("signature", sig)
            if (pairingId != null) put("pairingId", pairingId)
        }
        val c = acceptApproval(offer, phone.publicKey, "nonce-1", approved("pair-9"), now = 0)!!
        assertEquals("pair-9", c.desktops.single().pairingId)
        // Sealed with the credential and read back.
        assertEquals(c, Json.decodeFromString<Credential>(Json.encodeToString(c)))
        // Paired before computers sent one: none, and a stored credential without it still reads.
        assertEquals("", acceptApproval(offer, phone.publicKey, "nonce-1", approved(null), now = 0)!!.desktops.single().pairingId)
        val old = """{"phoneId":"p","token":"t","desktops":[{"deviceId":"d","deviceName":"n","signingKey":"k"}]}"""
        assertEquals("", Json.decodeFromString<Credential>(old).desktops.single().pairingId)
    }

    @Test
    fun oneSignedFramePerPairedComputer() {
        val p = signUnpair(credential, phone, 1_700_000_000_000, newReqId)
        assertEquals(listOf("dev-1", "dev-2"), p.frames.map { it.deviceId })
        assertEquals(listOf("req-1", "req-2"), p.frames.map { it.reqId })
        // The pairing each frame ends; "" for a computer paired before pairing ids.
        assertEquals(listOf("pair-a", ""), p.frames.map { it.pairingId })
        assertEquals(listOf(1_700_000_000_000L, 1_700_000_000_000L), p.frames.map { it.sentAt })
        for (f in p.frames) {
            assertTrue(verify(phone.publicKey, unpairMessage(f.reqId, "phone-1", f.deviceId, f.pairingId, f.sentAt), f.sig))
        }
        val frame = parseFrame(unpairFrame(p.frames[0]))!!
        assertEquals(setOf("type", "reqId", "deviceId", "pairingId", "sentAt", "sig"), frame.keys)
        assertEquals("mobile.unpair", frame["type"].str())
        assertEquals("req-1", frame["reqId"].str())
        assertEquals("pair-a", frame["pairingId"].str())
    }

    @Test
    fun theRecordKeepsOnlyTheCredentialToConnectAndTheFrames() {
        val p = signUnpair(credential, phone, 1, newReqId)
        val o = Json.parseToJsonElement(encodePendingUnpairs(listOf(p))).jsonArray.single().jsonObject
        assertEquals(setOf("phoneId", "token", "frames"), o.keys)
        val raw = encodePendingUnpairs(listOf(p))
        assertFalse(raw.contains("Studio"))
        assertFalse(raw.contains("key-a"))
        assertEquals(listOf(p), decodePendingUnpairs(raw))
        assertEquals(emptyList<PendingUnpair>(), decodePendingUnpairs("not json"))
        // The first stored form, a single record, still reads.
        assertEquals(listOf(p), decodePendingUnpairs(Json.encodeToString(p)))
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
        assertEquals("pair-a", decodePendingUnpairs(encodePendingUnpairs(store.records)).single().frames[0].pairingId)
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
    fun unpairingEveryComputerKeepsOneRecordPerCredential() = runBlocking {
        val store = FakeStore()
        val a = single("dev-a", "phone-a", "t" + n)
        val b = single("dev-b", "phone-b", "t" + (n + 1))
        Unpairer(store, FakeSender(offline)).beginAll(listOf(a, b), phone, 1, newReqId)
        assertNull(store.credential)
        assertEquals(listOf("phone-a", "phone-b"), store.records.map { it.phoneId })
        assertEquals(listOf("dev-a", "dev-b"), store.records.map { it.frames.single().deviceId })
    }

    @Test
    fun theSameComputerPairedAgainUnpairsOnlyItsOldCredential() = runBlocking {
        val store = FakeStore()
        val u = Unpairer(store, FakeSender(offline))
        val other = single("dev-b", "phone-b", "t" + n)
        val old = single("dev-a", "phone-old", "t" + (n + 1))
        val new = single("dev-a", "phone-new", "t" + (n + 2))
        u.begin(single("dev-c", "phone-c", "t" + (n + 3)), phone, 1, newReqId)
        u.replace(listOf(old), listOf(new, other), phone, 2, newReqId)
        assertEquals(listOf(new, other), store.kept)
        // The record from before stays, and the old credential's frame names only its own pairing.
        assertEquals(listOf("phone-c", "phone-old"), store.records.map { it.phoneId })
        val frame = store.records.last().frames.single()
        assertEquals("dev-a" to "pair-dev-a", frame.deviceId to frame.pairingId)
    }

    @Test
    fun unpairingOneOfTwoComputersKeepsTheOtherCredential() = runBlocking {
        val store = FakeStore()
        val a = single("dev-a", "phone-a", "t" + n)
        val b = single("dev-b", "phone-b", "t" + (n + 1))
        Unpairer(store, FakeSender(offline)).replace(listOf(b), listOf(a), phone, 1, newReqId)
        assertEquals(listOf(a), store.kept)
        assertEquals(listOf("phone-b"), store.records.map { it.phoneId })
        assertEquals("dev-b", store.records.single().frames.single().deviceId)
    }

    private fun single(deviceId: String, phoneId: String, token: String) =
        Credential(phoneId, token, listOf(PairedDesktop(deviceId, deviceId, "k", "pair-$deviceId")))

    @Test
    fun eachComputersRecordIsSentWithItsOwnPhoneIdAndToken() = runBlocking {
        val store = FakeStore()
        val sender = FakeSender(offline)
        val u = Unpairer(store, sender)
        // Unpaired from A while offline, paired with B, then unpaired from B.
        u.begin(single("dev-a", "phone-a", "token-a"), phone, 1, newReqId)
        u.flush()
        u.begin(single("dev-b", "phone-b", "token-b"), phone, 2, newReqId)
        assertEquals(listOf("phone-a" to "token-a", "phone-b" to "token-b"), store.records.map { it.phoneId to it.token })
        for (r in store.records) {
            val f = r.frames.single()
            assertTrue(verify(phone.publicKey, unpairMessage(f.reqId, r.phoneId, f.deviceId, f.pairingId, f.sentAt), f.sig))
        }

        // Only B's relay is reachable: A's record stays.
        sender.sent.clear()
        sender.answer = { p -> if (p.phoneId == "phone-b") acceptAll(p) else UnpairOutcome(emptySet()) }
        u.flush()
        assertEquals(listOf("phone-a", "phone-b"), sender.sent.map { it.phoneId })
        assertEquals(listOf("phone-a"), store.records.map { it.phoneId })
        sender.answer = acceptAll
        u.flush()
        assertTrue(store.records.isEmpty())
    }

    @Test
    fun recordsFromBeforeAreStillSentAfterUnpairingOneAndLeaveANewPairingAlone() = runBlocking {
        val store = FakeStore()
        val sender = FakeSender(offline)
        val u = Unpairer(store, sender)
        val a = single("dev-a", "phone-a", "token-a")
        val b = single("dev-b", "phone-b", "token-b")
        val c = single("dev-c", "phone-c", "token-c")
        val d = single("dev-d", "phone-d", "token-d")
        // Unpaired from every computer while offline: only the record stays.
        u.begin(a, phone, 1, newReqId)
        u.flush()
        // Paired with b and c, then unpaired c alone: nothing is cleared, the earlier record stays.
        store.credential = "b and c"
        store.history = "history"
        u.replace(listOf(c), listOf(b), phone, 2, newReqId)
        assertEquals(listOf(b), store.kept)
        assertEquals("b and c", store.credential)
        assertEquals("history", store.history)
        assertEquals(listOf("phone-a", "phone-c"), store.records.map { it.phoneId })

        // Paired with d afterwards (the app saves the credentials itself), then back online.
        store.kept = listOf(b, d)
        sender.answer = { p -> if (p.phoneId == "phone-a") UnpairOutcome(emptySet(), revoked = true) else acceptAll(p) }
        u.flush()
        // Each record goes with its own credential and names only its own computer.
        assertEquals(listOf("phone-a" to "token-a", "phone-c" to "token-c"), sender.sent.takeLast(2).map { it.phoneId to it.token })
        assertEquals(listOf("dev-a", "dev-c"), sender.sent.takeLast(2).flatMap { r -> r.frames.map { it.deviceId } })
        assertTrue(store.records.isEmpty())
        // The new pairing is untouched.
        assertEquals(listOf(b, d), store.kept)
        assertEquals("b and c", store.credential)
        assertEquals("history", store.history)
    }

    /** Runs one connection's events through [UnpairReply], then a flush with what it saw. */
    private fun afterConnection(events: (UnpairReply, PendingUnpair) -> Unit): List<PendingUnpair> = runBlocking {
        val p = signUnpair(single("dev-a", "phone-a", "token-a"), phone, 1, newReqId)
        val r = UnpairReply(p)
        events(r, p)
        val store = FakeStore().apply { records = listOf(p) }
        Unpairer(store) { _, _ -> r.outcome() }.flush()
        store.records
    }

    private fun UnpairReply.session(): List<String> {
        onHelloSent()
        return onFrame("mobile.ready", null, null)
    }

    @Test
    fun acceptedWithItsReqIdAndDeviceIdDeletesTheFrame() {
        val left = afterConnection { r, p ->
            val sent = r.session()
            assertEquals("mobile.unpair", parseFrame(sent.single())!!["type"].str())
            val f = p.frames.single()
            // Another frame's reqId, or this reqId for another computer, is not this frame's answer.
            r.onFrame("mobile.unpair.accepted", "someone-else", f.deviceId)
            r.onFrame("mobile.unpair.accepted", f.reqId, "dev-other")
            assertFalse(r.done)
            r.onFrame("mobile.unpair.accepted", f.reqId, f.deviceId)
            assertTrue(r.done)
            // The relay then closes with 1000 "unpaired".
            r.onClose(1000)
        }
        assertTrue(left.isEmpty())
    }

    @Test
    fun acceptedForAnotherComputerKeepsTheFrame() {
        val left = afterConnection { r, p ->
            r.session()
            r.onFrame("mobile.unpair.accepted", p.frames.single().reqId, "dev-other")
            r.onClose(1000)
        }
        assertEquals(1, left.size)
    }

    @Test
    fun closedWith1000WithoutAcceptedKeepsTheFrame() {
        val left = afterConnection { r, _ ->
            r.session()
            r.onClose(1000)
        }
        assertEquals(1, left.size)
    }

    @Test
    fun aNetworkErrorKeepsTheFrame() {
        assertEquals(1, afterConnection { r, _ -> r.onClose(0) }.size)
        assertEquals(1, afterConnection { r, _ -> r.session(); r.onClose(1006) }.size)
    }

    @Test
    fun aHelloRefusedWith4401DeletesTheFrame() {
        val left = afterConnection { r, _ ->
            r.onHelloSent()
            r.onClose(4401)
        }
        assertTrue(left.isEmpty())
    }

    @Test
    fun nothingElseDeletesTheFrame() {
        // 4401 before any hello went out, and mobile.revoked, are not the signals.
        assertEquals(1, afterConnection { r, _ -> r.onClose(4401) }.size)
        assertEquals(1, afterConnection { r, _ -> r.session(); r.onFrame("mobile.revoked", null, null); r.onClose(1000) }.size)
    }
}
