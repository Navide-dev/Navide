package dev.navide.mobile

import dev.navide.mobile.connection.AnswerRequest
import dev.navide.mobile.connection.ConfirmAnswerRequest
import dev.navide.mobile.connection.DispatchRequest
import dev.navide.mobile.connection.DispatchState
import dev.navide.mobile.connection.Emitter
import dev.navide.mobile.connection.MIN_MOBILE_PROTOCOL
import dev.navide.mobile.connection.MockTransport
import dev.navide.mobile.connection.PairError
import dev.navide.mobile.connection.PairErrorCode
import dev.navide.mobile.connection.PairSession
import dev.navide.mobile.connection.REASON_DESKTOP_TOO_OLD
import dev.navide.mobile.connection.SettingsActionRequest
import dev.navide.mobile.connection.SettingsSetRequest
import dev.navide.mobile.connection.Transport
import dev.navide.mobile.connection.TransportEvent
import dev.navide.mobile.connection.VersionGate
import dev.navide.mobile.connection.desktopTooOld
import dev.navide.mobile.connection.helloFrame
import dev.navide.mobile.connection.mobileProtocol
import dev.navide.mobile.connection.parseFrame
import dev.navide.mobile.connection.protocolTooOld
import dev.navide.mobile.connection.sessionEvent
import dev.navide.mobile.dispatch.AnswerChoice
import dev.navide.mobile.dispatch.DispatchMode
import dev.navide.mobile.identity.Credential
import dev.navide.mobile.identity.PairedDesktop
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.model.AnswerState
import dev.navide.mobile.model.DesktopRoster
import dev.navide.mobile.model.PaneSummary
import dev.navide.mobile.model.str
import dev.navide.mobile.pairing.PairOffer
import dev.navide.mobile.pairing.PairingGate
import dev.navide.mobile.pairing.approvalMessage
import dev.navide.mobile.pairing.checkApproval
import dev.navide.mobile.settings.ConfirmDecision
import dev.navide.mobile.unpair.PendingUnpair
import dev.navide.mobile.unpair.UnpairFrame
import dev.navide.mobile.unpair.UnpairOutcome
import java.io.File
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

/** "Version handshake" in apps/docs/mobile/protocol.md: when a computer's Navide is too old for this app. */
class DesktopVersionTest {
    private fun pane(status: String) = PaneSummary("Refactor", "claude", status, null, "demo-site")
    private fun desk(id: String, protocol: Int?, status: String = "idle") = DesktopRoster(id, "Studio $id", listOf(pane(status)), null, protocol)

    // The compare rule

    @Test
    fun missingOrLowerIsTooOldEqualOrHigherIsNot() {
        assertEquals(1, MIN_MOBILE_PROTOCOL)
        assertTrue("missing", protocolTooOld(null))
        assertTrue("lower", protocolTooOld(MIN_MOBILE_PROTOCOL - 1))
        assertFalse("equal", protocolTooOld(MIN_MOBILE_PROTOCOL))
        assertFalse("higher", protocolTooOld(MIN_MOBILE_PROTOCOL + 5))
        assertTrue(desktopTooOld(desk("a", null)))
        assertTrue(desktopTooOld(desk("a", 0)))
        assertFalse(desktopTooOld(desk("a", 1)))
        assertFalse(desktopTooOld(desk("a", 7)))
    }

    @Test
    fun anOfflineComputerWithNoValueIsOnlyOffline() {
        assertFalse(desktopTooOld(desk("a", null, status = "disconnected")))
        // A value it did report still counts while offline.
        assertTrue(desktopTooOld(desk("a", 0, status = "disconnected")))
        // Online again without the value: too old.
        assertTrue(desktopTooOld(desk("a", null, status = "idle")))
    }

    @Test
    fun aMalformedValueCountsAsMissing() {
        assertEquals(3, JsonPrimitive(3).mobileProtocol())
        assertNull(JsonPrimitive("1").mobileProtocol())
        assertNull(JsonPrimitive(1.5).mobileProtocol())
        assertNull(JsonPrimitive(0).mobileProtocol())
        assertNull(JsonPrimitive(1001).mobileProtocol())
        assertNull(null.mobileProtocol())
    }

    @Test
    fun theRosterCarriesBothValues() {
        val f = buildJsonObject {
            put("type", "mobile.roster")
            putJsonArray("desktops") {
                add(buildJsonObject { put("deviceId", "a"); put("deviceName", "A"); put("navideVersion", "0.2.59"); put("mobileProtocol", 1); putJsonArray("panes") {} })
                add(buildJsonObject { put("deviceId", "b"); put("deviceName", "B"); put("mobileProtocol", "1"); putJsonArray("panes") {} })
            }
        }
        val desktops = (sessionEvent(f) as TransportEvent.Roster).desktops
        assertEquals("0.2.59", desktops[0].navideVersion)
        assertEquals(1, desktops[0].mobileProtocol)
        assertNull(desktops[1].navideVersion)
        assertNull("a string is not a value", desktops[1].mobileProtocol)
    }

    // Pairing

    private val deskKeys = PhoneKeys(ByteArray(32) { (it + 1).toByte() })
    private val phone = PhoneKeys(ByteArray(32) { (0xa0 + it).toByte() })
    private val offer = PairOffer("desk-1", deskKeys.publicKey, "desk-nonce", "ABCD-1234")

    private fun approval(protocol: Int?) = buildJsonObject {
        put("type", "mobile.pair.approved")
        put("phoneId", "phone-9")
        put("token", "fake-token")
        put("deviceName", "Desk")
        put("signature", deskKeys.sign(approvalMessage("desk-1", phone.publicKey, "phone-nonce-1")))
        put("navideVersion", "0.2.58")
        if (protocol != null) put("mobileProtocol", protocol)
    }

    private fun refusal(protocol: Int?): PairErrorCode? = try {
        checkApproval(offer, phone.publicKey, "phone-nonce-1", approval(protocol), now = 0)
        null
    } catch (e: PairError) {
        e.code
    }

    @Test
    fun aTooOldApprovalIsRefusedAndNothingIsStored() {
        assertEquals(PairErrorCode.DesktopTooOld, refusal(null))
        assertEquals(PairErrorCode.DesktopTooOld, refusal(0))
        assertNull(refusal(1))
        assertNull(refusal(2))

        // The approval reaches the store only through PairingGate; a refused one never does.
        val stored = mutableListOf<Credential>()
        val gate = PairingGate("123456", entryRequired = false, store = { stored += it })
        try {
            gate.approved(checkApproval(offer, phone.publicKey, "phone-nonce-1", approval(null), now = 0))
            fail("a too-old approval must not come back")
        } catch (e: PairError) {
            gate.end()
        }
        assertTrue(stored.isEmpty())

        // A bad signature is still a bad approval, whatever the version.
        val forged = buildJsonObject {
            approval(1).forEach { (k, v) -> put(k, if (k == "signature") JsonPrimitive("bad") else v) }
        }
        try {
            checkApproval(offer, phone.publicKey, "phone-nonce-1", forged, now = 0)
            fail()
        } catch (e: PairError) {
            assertEquals(PairErrorCode.BadApproval, e.code)
        }
    }

    // In a session

    private class FakeTransport : Transport {
        val emitter = Emitter()
        val sent = mutableListOf<String>()
        override suspend fun pair(offer: PairOffer, keys: PhoneKeys, deviceName: String): PairSession = error("unused")
        override fun connect(credentials: List<Credential>, locale: String) = Unit
        override fun disconnect() = Unit
        override fun subscribe(listener: (TransportEvent) -> Unit): () -> Unit = emitter.subscribe(listener)
        override fun resume() = Unit
        override fun dispatch(request: DispatchRequest, keys: PhoneKeys) { sent += "dispatch:${request.deviceId}" }
        override fun answer(request: AnswerRequest, keys: PhoneKeys) { sent += "answer:${request.deviceId}" }
        override fun dispatchStatus(reqId: String, deviceId: String, msgKeys: List<String>) { sent += "status:$deviceId" }
        override fun ackReply(replyId: String) { sent += "ack" }
        override suspend fun unpair(pending: PendingUnpair, locale: String, timeoutMs: Long): UnpairOutcome {
            sent += pending.frames.map { "unpair:${it.deviceId}" }
            return UnpairOutcome(pending.frames.map { it.reqId }.toSet())
        }
        override fun settingsList(reqId: String, deviceId: String) { sent += "list:$deviceId" }
        override fun settingsSet(request: SettingsSetRequest, keys: PhoneKeys) { sent += "set:${request.deviceId}" }
        override fun settingsAction(request: SettingsActionRequest, keys: PhoneKeys) { sent += "action:${request.deviceId}:${request.actionId}" }
        override fun confirmAnswer(request: ConfirmAnswerRequest, keys: PhoneKeys) { sent += "confirm:${request.deviceId}" }
    }

    private fun sendAll(gate: VersionGate, deviceId: String) {
        gate.dispatch(DispatchRequest("m-$deviceId", deviceId, "demo-site", "Refactor", "hi", DispatchMode.Queue), phone)
        gate.answer(AnswerRequest(deviceId, "p-$deviceId", AnswerChoice.Option("yes"), "digest"), phone)
        gate.confirmAnswer(ConfirmAnswerRequest("c-$deviceId", deviceId, "card", ConfirmDecision.Approve, "digest"), phone)
        gate.settingsSet(SettingsSetRequest("s-$deviceId", deviceId, "general.sound", "", "true"), phone)
        gate.settingsAction(SettingsActionRequest("l-$deviceId", deviceId, "share.create", "", """{"target":"x"}"""), phone)
    }

    @Test
    fun workAnswersApprovalsSettingsAndShareLinksAreHeldForATooOldComputerOnly() {
        val inner = FakeTransport()
        val gate = VersionGate(inner)
        val events = mutableListOf<TransportEvent>()
        gate.subscribe { events += it }
        inner.emitter.emit(TransportEvent.Roster(listOf(desk("old", null), desk("new", 1))))
        assertEquals(setOf("old"), gate.tooOld)

        sendAll(gate, "old")
        assertTrue("nothing reaches the old computer: ${inner.sent}", inner.sent.isEmpty())
        // Each held request is answered at once, so nothing waits as sending.
        assertTrue(events.contains(TransportEvent.Dispatch("m-old", DispatchState.Failed, REASON_DESKTOP_TOO_OLD)))
        assertTrue(events.contains(TransportEvent.Answer("p-old", AnswerState.Failed, REASON_DESKTOP_TOO_OLD)))
        for (reqId in listOf("c-old", "s-old", "l-old")) assertTrue(reqId, events.contains(TransportEvent.RequestError(reqId, REASON_DESKTOP_TOO_OLD)))

        sendAll(gate, "new")
        assertEquals(listOf("dispatch:new", "answer:new", "confirm:new", "set:new", "action:new:share.create"), inner.sent)

        // Viewing goes on for the old one.
        inner.sent.clear()
        gate.settingsList("r", "old")
        gate.dispatchStatus("r", "old", listOf("m"))
        assertEquals(listOf("list:old", "status:old"), inner.sent)
    }

    @Test
    fun theRosterTurnsAComputerTooOldAndBackAgain() {
        val inner = FakeTransport()
        val gate = VersionGate(inner)
        inner.emitter.emit(TransportEvent.Roster(listOf(desk("a", 1))))
        assertTrue(gate.tooOld.isEmpty())
        // Moved back to an older Navide: the value is gone.
        inner.emitter.emit(TransportEvent.Roster(listOf(desk("a", null))))
        assertEquals(setOf("a"), gate.tooOld)
        sendAll(gate, "a")
        assertTrue(inner.sent.isEmpty())
        // Offline with nothing known: only offline, decided when it is back.
        inner.emitter.emit(TransportEvent.Roster(listOf(desk("a", null, status = "disconnected"))))
        assertTrue(gate.tooOld.isEmpty())
        inner.emitter.emit(TransportEvent.Roster(listOf(desk("a", null))))
        assertEquals(setOf("a"), gate.tooOld)
        // Updated: the notice goes away by itself and everything is sent again.
        inner.emitter.emit(TransportEvent.Roster(listOf(desk("a", 1))))
        assertTrue(gate.tooOld.isEmpty())
        sendAll(gate, "a")
        assertEquals(5, inner.sent.size)
    }

    @Test
    fun unpairIsStillSentToATooOldComputer() {
        val inner = FakeTransport()
        val gate = VersionGate(inner)
        inner.emitter.emit(TransportEvent.Roster(listOf(desk("old", null))))
        val pending = PendingUnpair("phone-1", "token", listOf(UnpairFrame("u1", "old", "pairing-1", 0, "sig")))
        val outcome = runBlocking { gate.unpair(pending, "en", 1_000) }
        assertEquals(listOf("unpair:old"), inner.sent)
        assertEquals(setOf("u1"), outcome.accepted)
    }

    @Test
    fun helloCarriesAppVersionAndMobileProtocol() {
        val f = parseFrame(helloFrame("phone-1", "token", "zh-TW"))!!
        assertEquals("mobile.hello", f["type"].str())
        assertEquals(BuildConfig.VERSION_NAME, f["appVersion"].str())
        assertEquals(1, f["mobileProtocol"].mobileProtocol())
        assertFalse("a number, not a string", (f["mobileProtocol"] as JsonPrimitive).isString)
    }

    // The demo computer

    @Test
    fun theDemoComputerReportsTheCurrentProtocolUnlessToldOtherwise() {
        val demo = MockTransport()
        val rosters = mutableListOf<List<DesktopRoster>>()
        val first = CountDownLatch(1)
        demo.subscribe { e ->
            if (e is TransportEvent.Roster) {
                rosters += e.desktops
                first.countDown()
            }
        }
        demo.connect(listOf(Credential("p", "t", listOf(PairedDesktop("mock-desktop", "Studio Mac", "k")))), "en")
        assertTrue(first.await(5, TimeUnit.SECONDS))
        assertEquals(MIN_MOBILE_PROTOCOL, rosters.first().single().mobileProtocol)
        assertFalse(desktopTooOld(rosters.first().single()))
        demo.disconnect()
    }

    // The words

    @Test
    fun everyLanguageHasTheNewWords() {
        val res = listOf(File("src/main/res"), File("app/src/main/res")).first { it.isDirectory }
        val keys = listOf("desktopTooOld_title", "desktopTooOld_body", "pane_desktopTooOld", "pairing_error_desktop_too_old", "desktopTooOld_settings")
        fun strings(dir: String) =
            Regex("<string name=\"([^\"]+)\">(.*?)</string>").findAll(File(res, "$dir/strings.xml").readText()).associate { it.groupValues[1] to it.groupValues[2] }
        val en = strings("values")
        assertEquals("請更新電腦上的 Navide", strings("values-zh-rTW")["desktopTooOld_title"])
        for (dir in res.list()!!.filter { File(res, "$it/strings.xml").isFile }) {
            val s = strings(dir)
            for (k in keys) assertFalse("$dir lacks $k", s[k].isNullOrBlank())
            if (dir != "values") assertTrue("$dir is not translated", keys.all { s[it] != en[it] })
            assertTrue("$dir: the body names the computer and the version", s["desktopTooOld_body"]!!.contains("%1\$s") && s["desktopTooOld_body"]!!.contains("%2\$s"))
            assertTrue("$dir: the pairing text names the version", s["pairing_error_desktop_too_old"]!!.contains("%1\$s"))
        }
    }
}
