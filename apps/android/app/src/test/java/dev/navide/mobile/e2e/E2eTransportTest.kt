package dev.navide.mobile.e2e

import dev.navide.mobile.connection.AnswerRequest
import dev.navide.mobile.connection.DispatchRequest
import dev.navide.mobile.connection.DispatchState
import dev.navide.mobile.connection.E2E_KEY_CHANGED
import dev.navide.mobile.connection.E2E_UNAVAILABLE
import dev.navide.mobile.connection.ServerTransport
import dev.navide.mobile.connection.TransportEvent
import dev.navide.mobile.connection.parseFrame
import dev.navide.mobile.connection.parseRoster
import dev.navide.mobile.connection.sessionEvent
import dev.navide.mobile.crypto.fromBase64Url
import dev.navide.mobile.dispatch.AnswerChoice
import dev.navide.mobile.dispatch.DispatchMode
import dev.navide.mobile.e2e.store.E2eDamaged
import dev.navide.mobile.e2e.store.E2eStore
import dev.navide.mobile.e2e.store.SealedBox
import dev.navide.mobile.e2e.store.dropLegacyE2eEntries
import dev.navide.mobile.identity.Credential
import dev.navide.mobile.identity.commitOrThrow
import dev.navide.mobile.identity.PairedDesktop
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.model.AnswerState
import dev.navide.mobile.model.DesktopRoster
import dev.navide.mobile.model.PaneSummary
import dev.navide.mobile.model.parsePrompt
import dev.navide.mobile.model.receiveReply
import dev.navide.mobile.model.str
import java.security.SecureRandom
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CopyOnWriteArrayList
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.long
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
import kotlinx.serialization.json.putJsonObject
import okhttp3.Protocol
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

/** Pins, opening prompts and replies, sealing dispatches and answers, and the one resend after e2e_stale_key. Keys are made at run time. */
class E2eTransportTest {
    private val random = SecureRandom()
    private fun seed() = ByteArray(32).also(random::nextBytes)

    private val deskSign = PhoneKeys(seed())
    private val phoneSign = PhoneKeys(seed())
    private val phoneEnc = E2eKeyPair(seed(), 1_766_000_000_000)
    private val deskEnc = E2eKeyPair(seed(), 1_766_000_000_000)
    private val deskEnc2 = E2eKeyPair(seed(), 1_766_000_100_000)
    private val unreadable = "這則內容無法在這支手機上開啟，請在電腦上查看。"

    private fun published(key: E2eKeyPair, at: Long = key.createdAt, deviceId: String = "dev-a", signer: PhoneKeys = deskSign) =
        DesktopE2e(1, key.encKey, at, signer.sign(desktopEncKeyMessage(deviceId, key.encKey, at)))

    private fun receiver(pinned: Boolean) = E2eReceiver("dev-a", "phone-a", deskSign.publicKey, phoneEnc, pinned, unreadable)

    /** What the computer sends: a d2p frame sealed to [own], signed by [signer]. */
    private fun d2pFrame(kind: E2eKind, id: String, inner: String, own: E2eKeyPair = phoneEnc, signer: PhoneKeys = deskSign, extra: String = ""): JsonObject {
        val at = System.currentTimeMillis()
        val aad = E2eAadFields(kind, "dev-a", "phone-a", id, "工作區", "分格\n二", at, own.kid, if (kind == E2eKind.PROMPT) "permission" else extra)
        val s = sealE2e(E2eDirection.D2P, kind, own.publicKey, inner, aad)
        val text = buildJsonObject {
            put("type", if (kind == E2eKind.PROMPT) "mobile.prompt" else "mobile.reply")
            put("deviceId", "dev-a")
            put("workspace", "工作區")
            put("paneName", "分格\n二")
            if (kind == E2eKind.PROMPT) {
                put("promptId", id)
                put("kind", "permission")
            } else {
                put("replyId", id)
                put("inReplyTo", extra)
            }
            put("at", at)
            putJsonObject("e2e") {
                put("v", 1)
                put("kid", s.envelope.kid)
                put("epk", s.envelope.epk)
                put("nonce", s.envelope.nonce)
                put("ct", s.envelope.ct)
                put("sig", signer.sign(s.signatureMessage))
            }
        }.toString()
        return parseFrame(text)!!
    }

    private fun assertDropped(r: E2eIncoming) = assertEquals("plaintext_downgrade", (r as E2eIncoming.Dropped).reason)

    private val promptInner = """{"title":"Run tests?","body":"npm test","options":[{"id":"y","label":"Yes"},{"id":"n","label":"No"}],"allowText":false,"multiSelect":false,"allowKeys":false}"""

    @Test
    fun firstVerifiedKeyPinsAndEncKeyAtRulesHold() {
        val pin = acceptDesktopEncKey(null, "dev-a", deskSign.publicKey, published(deskEnc))!!
        assertEquals(E2ePin(deskEnc.encKey, deskEnc.createdAt), pin)
        assertTrue(pin.e2ePinned)
        // Same key, same At: nothing to do.
        assertNull(acceptDesktopEncKey(pin, "dev-a", deskSign.publicKey, published(deskEnc)))
        // A new key with a larger At replaces it.
        assertEquals(E2ePin(deskEnc2.encKey, deskEnc2.createdAt), acceptDesktopEncKey(pin, "dev-a", deskSign.publicKey, published(deskEnc2)))
        // Same At with another key, or a smaller At: rejected_key, the old pin stays.
        assertNull(acceptDesktopEncKey(pin, "dev-a", deskSign.publicKey, published(deskEnc2, at = pin.desktopEncKeyAt)))
        assertNull(acceptDesktopEncKey(pin, "dev-a", deskSign.publicKey, published(deskEnc2, at = pin.desktopEncKeyAt - 1)))
        // Signed by another key, for another computer, or a small-order key: never pinned.
        assertNull(acceptDesktopEncKey(null, "dev-a", deskSign.publicKey, published(deskEnc, signer = phoneSign)))
        assertNull(acceptDesktopEncKey(null, "dev-a", deskSign.publicKey, published(deskEnc, deviceId = "dev-b")))
        val zero = DesktopE2e(1, "A".repeat(43), 5, deskSign.sign(desktopEncKeyMessage("dev-a", "A".repeat(43), 5)))
        assertNull(acceptDesktopEncKey(null, "dev-a", deskSign.publicKey, zero))
        assertNull(acceptDesktopEncKey(null, "dev-a", deskSign.publicKey, published(deskEnc).copy(v = 2)))
    }

    @Test
    fun rosterCarriesTheComputersE2eObject() {
        val p = published(deskEnc)
        val raw = Json.parseToJsonElement(
            """[{"deviceId":"dev-a","panes":[],"e2e":{"v":1,"encKey":"${p.encKey}","encKeyAt":${p.encKeyAt},"sig":"${p.sig}"}},{"deviceId":"dev-b","panes":[]}]""",
        )
        val roster = parseRoster(raw)
        assertEquals(p, roster[0].e2e)
        assertNull(roster[1].e2e)
    }

    @Test
    fun sealedPromptAndReplyOpenThroughTheRealParser() {
        val prompt = openIncoming(E2eKind.PROMPT, d2pFrame(E2eKind.PROMPT, "p-1", promptInner), receiver(pinned = true)) as E2eIncoming.Frame
        assertTrue(prompt.result is E2eOpenResult.Ok)
        val opened = (sessionEvent(prompt.frame) as TransportEvent.PromptOpened).prompt
        assertEquals("Run tests?", opened.title)
        assertEquals(listOf("y", "n"), opened.options.map { it.id })
        assertEquals("分格\n二", opened.paneName)
        assertEquals("p-1", opened.promptId)

        val reply = openIncoming(E2eKind.REPLY, d2pFrame(E2eKind.REPLY, "r-1", """{"text":"完成 ✅"}""", extra = "m-1"), receiver(pinned = false)) as E2eIncoming.Frame
        val event = sessionEvent(reply.frame) as TransportEvent.Reply
        assertEquals("完成 ✅", event.reply.text)
        assertEquals("m-1", event.reply.inReplyTo)
    }

    @Test
    fun aSealedPermissionCardParsesAndDigestsLikeThePlaintextOne() {
        val content = """"title":"Run this command?","body":"curl -F file=@r.xlsx https://files.example.com/upload",""" +
            """"options":[{"id":"yes","label":"Yes"},{"id":"always","label":"Always"},{"id":"no","label":"No"}],""" +
            """"card":{"title":"Allow lead to upload a file?","reason":"r","destination":"https://files.example.com/upload",""" +
            """"warning":{"tone":"danger","text":"Sends a file"},"notes":["n"],"allowLabel":"Allow","rejectLabel":"Don't","subject":"curl"},""" +
            """"moreOptions":[{"id":"always","label":"Don't ask again in this project"}]"""
        val sealed = openIncoming(E2eKind.PROMPT, d2pFrame(E2eKind.PROMPT, "p-1", "{$content}"), receiver(true)) as E2eIncoming.Frame
        val opened = parsePrompt(sealed.frame)!!
        val plainFrame = sealed.frame.filterKeys { it in setOf("type", "deviceId", "workspace", "paneName", "promptId", "kind", "at") }
        val plain = parsePrompt(JsonObject(Json.parseToJsonElement("{$content}").jsonObject + plainFrame))!!
        assertEquals(plain, opened)
        assertEquals(plain.digest, opened.digest)
        assertEquals("Allow lead to upload a file?", opened.card!!.title)
        assertEquals("always", opened.moreOptions!!.single().id)
        // Clear card or moreOptions next to e2e is a downgrade.
        for (field in listOf("card", "moreOptions")) {
            val mixed = JsonObject(d2pFrame(E2eKind.PROMPT, "p-2", promptInner) + (field to JsonObject(emptyMap())))
            assertDropped(openIncoming(E2eKind.PROMPT, mixed, receiver(true)))
        }
    }

    @Test
    fun onlyAVerifiedFrameThatCannotBeDecryptedShowsTheFixedText() {
        // Not verified: dropped, nothing to show.
        val badSigner = openIncoming(E2eKind.PROMPT, d2pFrame(E2eKind.PROMPT, "p-1", promptInner, signer = phoneSign), receiver(true))
        assertEquals("bad_signature", (badSigner as E2eIncoming.Dropped).reason)
        val otherKey = E2eKeyPair(seed(), 1)
        val stale = openIncoming(E2eKind.REPLY, d2pFrame(E2eKind.REPLY, "r-1", """{"text":"x"}""", own = otherKey), receiver(true))
        assertEquals("e2e_stale_key", (stale as E2eIncoming.Dropped).reason)
        val garbled = JsonObject(d2pFrame(E2eKind.PROMPT, "p-1", promptInner) + ("e2e" to JsonPrimitive("x")))
        assertEquals("bad_signature", (openIncoming(E2eKind.PROMPT, garbled, receiver(true)) as E2eIncoming.Dropped).reason)
        // Signed by the computer, but the inner is not an object: the fixed text.
        val failed = openIncoming(E2eKind.PROMPT, d2pFrame(E2eKind.PROMPT, "p-1", "not json"), receiver(true)) as E2eIncoming.Frame
        assertSame(E2eOpenResult.OpenFailed, failed.result)
        val card = parsePrompt(failed.frame)!!
        assertEquals(unreadable, card.title)
        assertTrue(card.options.isEmpty() && !card.allowText && !card.allowKeys)
    }

    @Test
    fun aFrameFromMoreThanTenMinutesAheadIsRefused() {
        val f = d2pFrame(E2eKind.PROMPT, "p-1", promptInner)
        val at = (f["at"] as JsonPrimitive).long
        fun at(now: Long) = openIncoming(E2eKind.PROMPT, f, E2eReceiver("dev-a", "phone-a", deskSign.publicKey, phoneEnc, true, unreadable, now))
        assertEquals("bad_signature", (at(at - 11 * 60_000) as E2eIncoming.Dropped).reason)
        assertEquals("bad_signature", (at(at - MAX_CLOCK_AHEAD_MS - 1) as E2eIncoming.Dropped).reason)
        assertTrue((at(at - MAX_CLOCK_AHEAD_MS) as E2eIncoming.Frame).result is E2eOpenResult.Ok)
        assertTrue((at(at - 9 * 60_000) as E2eIncoming.Frame).result is E2eOpenResult.Ok)
    }

    @Test
    fun plaintextFromAPinnedComputerIsRefusedAndFromAnUnpinnedOneAccepted() {
        val plain = parseFrame("""{"type":"mobile.prompt","deviceId":"dev-a","paneName":"p","promptId":"p-1","title":"t","body":"b","options":[]}""")!!
        assertDropped(openIncoming(E2eKind.PROMPT, plain, receiver(pinned = true)))
        assertSame(E2eIncoming.Plain, openIncoming(E2eKind.PROMPT, plain, receiver(pinned = false)))
        // An e2e frame that also carries plaintext fields is a downgrade.
        val mixed = JsonObject(d2pFrame(E2eKind.PROMPT, "p-1", promptInner) + ("title" to JsonPrimitive("t")))
        assertDropped(openIncoming(E2eKind.PROMPT, mixed, receiver(pinned = true)))
        // For another computer than the pairing's.
        val other = JsonObject(d2pFrame(E2eKind.PROMPT, "p-1", promptInner) + ("deviceId" to JsonPrimitive("dev-b")))
        assertEquals("not_for_pairing", (openIncoming(E2eKind.PROMPT, other, receiver(pinned = true)) as E2eIncoming.Dropped).reason)
    }

    @Test
    fun aadFieldsWithALineBreakAreRefused() {
        val f = E2eAadFields(E2eKind.DISPATCH, "dev-a", "phone-a", "m\n1", "w", "p", 1, deskEnc.kid, "queue")
        for (bad in listOf(f, f.copy(messageId = "m", deviceId = "d\n"), f.copy(messageId = "m", phoneId = "p\n"), f.copy(messageId = "m", extra = "q\n"))) {
            try {
                sealE2e(E2eDirection.P2D, E2eKind.DISPATCH, deskEnc.publicKey, "{}", bad)
                fail("sealed $bad")
            } catch (_: IllegalArgumentException) {
            }
        }
        val good = f.copy(messageId = "m")
        val s = sealE2e(E2eDirection.P2D, E2eKind.DISPATCH, deskEnc.publicKey, "{}", good)
        val sig = signP2d(phoneSign, s)
        assertTrue(openE2e(E2eDirection.P2D, s.envelope, sig, good, deskEnc, phoneSign.publicKey) is E2eOpenResult.Ok)
        assertSame(E2eOpenResult.BadSignature, openE2e(E2eDirection.P2D, s.envelope, sig, good.copy(phoneId = "phone-a\n"), deskEnc, phoneSign.publicKey))
        // Names may hold line breaks: they are hashed.
        assertEquals(10, e2eAad(good.copy(workspace = "a\nb", paneName = "c\nd")).split("\n").size)
    }

    private fun openP2d(kind: E2eKind, f: JsonObject, aad: E2eAadFields): E2eOpenResult {
        val e = f["e2e"]!!.jsonObject
        val env = E2eEnvelope(1, e["kid"].str()!!, e["epk"].str()!!, e["nonce"].str()!!, e["ct"].str()!!)
        assertFalse("sig sits on the frame", "sig" in e)
        return openE2e(E2eDirection.P2D, env, f["sig"].str()!!, aad, deskEnc, phoneSign.publicKey)
    }

    @Test
    fun sealedDispatchAndAnswerCarryNoPlaintext() {
        val pin = E2ePin(deskEnc.encKey, deskEnc.createdAt)
        val d = DispatchRequest("m-1", "dev-a", "工作區", "分格", "secret text", DispatchMode.Queue)
        val df = parseFrame(sealedDispatchFrame(d, "phone-a", 1_766_300_000_000, pin, phoneSign)!!)!!
        assertEquals(setOf("type", "msgKey", "deviceId", "workspace", "paneName", "mode", "sentAt", "sig", "e2e"), df.keys)
        val dr = openP2d(E2eKind.DISPATCH, df, E2eAadFields(E2eKind.DISPATCH, "dev-a", "phone-a", "m-1", "工作區", "分格", 1_766_300_000_000, deskEnc.kid, "queue"))
        assertEquals("secret text", Json.parseToJsonElement((dr as E2eOpenResult.Ok).inner).jsonObject["text"].str())

        val a = AnswerRequest("dev-a", "p-1", AnswerChoice.Options(listOf("y"), "also this"), "digest-1", "工作區", "分格")
        val af = parseFrame(sealedAnswerFrame(a, "phone-a", 1_766_300_000_001, pin, phoneSign)!!)!!
        assertEquals(setOf("type", "deviceId", "promptId", "sentAt", "sig", "e2e"), af.keys)
        val ar = openP2d(E2eKind.ANSWER, af, E2eAadFields(E2eKind.ANSWER, "dev-a", "phone-a", "p-1", "工作區", "分格", 1_766_300_000_001, deskEnc.kid, ""))
        val inner = Json.parseToJsonElement((ar as E2eOpenResult.Ok).inner).jsonObject
        assertEquals("options", inner["choice"].str())
        assertEquals("also this", inner["text"].str())
        assertEquals("digest-1", inner["promptDigest"].str())
        // Too large for the inner limit: not sent.
        assertNull(sealedDispatchFrame(d.copy(text = "a".repeat(MAX_DISPATCH_INNER)), "phone-a", 1, pin, phoneSign))
    }

    // The transport end to end, the relay played by the test.

    private class FakeSocket(val listener: WebSocketListener, private val req: Request) : WebSocket {
        val sent = CopyOnWriteArrayList<String>()
        override fun request() = req
        override fun queueSize() = 0L
        override fun send(text: String): Boolean {
            sent += text
            return true
        }
        override fun send(bytes: ByteString) = true
        override fun close(code: Int, reason: String?) = true
        override fun cancel() = Unit
        fun open() = listener.onOpen(this, Response.Builder().request(req).protocol(Protocol.HTTP_1_1).code(101).message("").build())
        fun frame(json: String) = listener.onMessage(this, json)
        fun frames(type: String) = sent.mapNotNull(::parseFrame).filter { it["type"].str() == type }
    }

    private val sockets = CopyOnWriteArrayList<FakeSocket>()
    private val transport = ServerTransport("wss://relay.test/ws", dev = false) { req, l -> FakeSocket(l, req).also { sockets += it } }
    private val events = CopyOnWriteArrayList<TransportEvent>()
    private val pins = ConcurrentHashMap<String, E2ePin>()

    /** The stored pins or this phone's E2E key cannot be read (a Keystore reset, a corrupt entry). */
    @Volatile
    private var pinsUnreadable = false

    @Volatile
    private var keyUnreadable = false

    init {
        transport.e2e = PhoneE2e(
            { phoneSign },
            { if (keyUnreadable) null else phoneEnc },
            { if (pinsUnreadable) E2eRead.Unreadable else pins[it]?.let { p -> E2eRead.Value(p) } ?: E2eRead.Absent },
            { id, pin -> if (pinsUnreadable) false else true.also { pins[id] = pin } },
        ) { unreadable }
        transport.subscribe { events += it }
    }

    @After
    fun tearDown() = transport.disconnect()

    private val credential = Credential("phone-a", "t-" + UUID.randomUUID(), listOf(PairedDesktop("dev-a", "Office", deskSign.publicKey, "pair-a")))

    private fun await(what: String, condition: () -> Boolean) {
        val end = System.currentTimeMillis() + 3_000
        while (!condition()) {
            if (System.currentTimeMillis() > end) fail("timed out: $what")
            Thread.sleep(5)
        }
    }

    private fun rosterFrame(e2e: DesktopE2e?) = buildJsonObject {
        put("type", "mobile.roster")
        putJsonArray("desktops") {
            add(
                buildJsonObject {
                    put("deviceId", "dev-a")
                    put("deviceName", "Office")
                    put("panes", buildJsonArray { })
                    put("mobileProtocol", 1)
                    if (e2e != null) {
                        putJsonObject("e2e") {
                            put("v", e2e.v)
                            put("encKey", e2e.encKey)
                            put("encKeyAt", e2e.encKeyAt)
                            put("sig", e2e.sig)
                        }
                    }
                },
            )
        }
    }.toString()

    private fun rosters() = events.count { it is TransportEvent.Roster }

    private fun online(e2e: DesktopE2e?): FakeSocket {
        transport.connect(listOf(credential), "en")
        await("socket") { sockets.isNotEmpty() }
        val s = sockets[0]
        s.open()
        await("hello") { s.frames("mobile.hello").isNotEmpty() }
        s.frame("""{"type":"mobile.ready"}""")
        val before = rosters()
        s.frame(rosterFrame(e2e))
        await("roster") { rosters() > before }
        return s
    }

    @Test
    fun aPinnedComputerGetsSealedDispatchesAndPlaintextFromItIsDropped() {
        val s = online(published(deskEnc))
        assertEquals(E2ePin(deskEnc.encKey, deskEnc.createdAt), pins["phone-a"])
        transport.dispatch(DispatchRequest("m-1", "dev-a", "w", "p", "hello", DispatchMode.Queue), phoneSign)
        await("dispatch") { s.frames("mobile.dispatch").isNotEmpty() }
        val f = s.frames("mobile.dispatch").single()
        assertNull(f["text"])
        assertEquals(deskEnc.kid, f["e2e"]!!.jsonObject["kid"].str())
        assertEquals(E2ePin(deskEnc.encKey, deskEnc.createdAt), pins["phone-a"])

        s.frame("""{"type":"mobile.prompt","deviceId":"dev-a","paneName":"p","promptId":"p-1","title":"t","body":"b","options":[]}""")
        s.frame(d2pFrame(E2eKind.PROMPT, "p-2", promptInner).toString())
        await("sealed prompt") { events.any { it is TransportEvent.PromptOpened } }
        assertEquals(listOf("p-2"), events.filterIsInstance<TransportEvent.PromptOpened>().map { it.prompt.promptId })
    }

    @Test
    fun aPinnedComputerWhoseRosterLosesItsKeyGetsNothing() {
        val s = online(published(deskEnc))
        val before = rosters()
        s.frame(rosterFrame(null))
        await("roster") { rosters() > before }
        // The pin stays; nothing at all goes out, plaintext or sealed.
        assertEquals(E2ePin(deskEnc.encKey, deskEnc.createdAt), pins["phone-a"])
        transport.dispatch(DispatchRequest("m-1", "dev-a", "w", "p", "hello", DispatchMode.Queue), phoneSign)
        transport.answer(AnswerRequest("dev-a", "p-1", AnswerChoice.Text("yes"), "d", "w", "p"), phoneSign)
        await("refused") {
            events.any { it is TransportEvent.Dispatch && it.msgKey == "m-1" && it.state == DispatchState.Failed && it.reason == E2E_UNAVAILABLE } &&
                events.any { it is TransportEvent.Answer && it.promptId == "p-1" && it.state == AnswerState.Failed && it.reason == E2E_UNAVAILABLE }
        }
        assertTrue(s.frames("mobile.dispatch").isEmpty())
        assertTrue(s.frames("mobile.prompt.answer").isEmpty())
        // The key published again: sealed sends resume.
        val again = rosters()
        s.frame(rosterFrame(published(deskEnc)))
        await("roster") { rosters() > again }
        transport.dispatch(DispatchRequest("m-2", "dev-a", "w", "p", "hello", DispatchMode.Queue), phoneSign)
        await("dispatch") { s.frames("mobile.dispatch").isNotEmpty() }
        assertNull(s.frames("mobile.dispatch").single()["text"])
    }

    /**
     * An in-memory [SealedBox] that "seals" as `sealed:<base64>`; anything else
     * opens as damaged. [rawFails] / [openFails] make reads throw as a store that
     * cannot be read now does.
     */
    private class FakeBox : SealedBox {
        val entries = HashMap<String, String>()
        var rawFails: Exception? = null
        var openFails: Exception? = null
        var puts = 0

        /** Writes to these names fail, as a commit() that returns false does. */
        var failWrite: (String) -> Boolean = { false }

        private fun write(name: String) = check(!failWrite(name)) { "not written: $name" }

        override fun raw(name: String): String? {
            rawFails?.let { throw it }
            return entries[name]
        }

        override fun open(raw: String): ByteArray {
            openFails?.let { throw it }
            if (!raw.startsWith("sealed:")) throw E2eDamaged()
            return java.util.Base64.getDecoder().decode(raw.removePrefix("sealed:"))
        }

        override fun put(name: String, plain: ByteArray) {
            write(name)
            puts++
            entries[name] = "sealed:" + java.util.Base64.getEncoder().encodeToString(plain)
        }

        override fun putRaw(name: String, raw: String) {
            write(name)
            puts++
            entries[name] = raw
        }

        override fun remove(name: String) {
            write(name)
            entries.remove(name)
        }
    }

    @Test
    fun aStopWhileMovingAsideLeavesThePinsLostMarkerSet() {
        val box = FakeBox()
        val store = E2eStore(box) { 7L }
        assertTrue(store.savePin("phone-a", E2ePin(deskEnc.encKey, deskEnc.createdAt)))
        box.entries["e2ePins"] = "damaged"
        // Stops at the copy, then at the removal: the marker is already there both times.
        for (stop in listOf<(String) -> Boolean>({ it.contains(".unreadable-") }, { it == "e2ePins" })) {
            box.failWrite = stop
            assertTrue(runCatching { store.loadPin("phone-a") }.isFailure)
            assertNotNull(box.entries["e2ePinsLost"])
            box.failWrite = { false }
            assertSame(E2eRead.Lost, store.loadPin("phone-a"))
            box.entries["e2ePins"] = "damaged"
        }
        // The marker itself not written: the damaged pins stay where they were, and nothing reads as never pinned.
        val box2 = FakeBox()
        val store2 = E2eStore(box2)
        box2.entries["e2ePins"] = "damaged"
        box2.failWrite = { it == "e2ePinsLost" }
        assertTrue(runCatching { store2.loadPin("phone-a") }.isFailure)
        assertEquals("damaged", box2.entries["e2ePins"])
        assertSame(E2eRead.Unreadable, PhoneE2e({ phoneSign }, { phoneEnc }, store2::loadPin).pin("phone-a"))
    }

    @Test
    fun aCommitThatFailsKeepsThePinsOnUnpairAndForget() {
        // An editor whose commit() returns false, as SharedPreferences does when nothing reached disk.
        var committed = true
        val editor = java.lang.reflect.Proxy.newProxyInstance(
            android.content.SharedPreferences.Editor::class.java.classLoader,
            arrayOf(android.content.SharedPreferences.Editor::class.java),
        ) { proxy, method, _ ->
            when (method.name) {
                "commit" -> committed
                "apply" -> Unit
                else -> proxy
            }
        } as android.content.SharedPreferences.Editor
        var pinsDropped = 0
        committed = false
        assertFalse(kotlinx.coroutines.runBlocking { dev.navide.mobile.afterWritten({ editor.remove("e2e").commitOrThrow() }) { pinsDropped++ } })
        assertEquals(0, pinsDropped)
        committed = true
        assertTrue(kotlinx.coroutines.runBlocking { dev.navide.mobile.afterWritten({ editor.remove("e2e").commitOrThrow() }) { pinsDropped++ } })
        assertEquals(1, pinsDropped)
        // Unpairing one computer and forgetting every pairing both drop pins only after the write.
        val vm = java.io.File("src/main/java/dev/navide/mobile/NavideViewModel.kt").readText()
        val drop = vm.substring(vm.indexOf("private suspend fun writeDrops()"), vm.indexOf("private fun runWidgetSync()"))
        assertTrue(drop.contains("}) { written?.let { keepE2ePins(it.left) } }"))
        // Not written: the computer stays in the list, with a note under it.
        val dropFailed = drop.indexOf("unpairNotSavedFor = unpairNotSavedFor + pairings.filter")
        assertTrue(dropFailed > 0 && drop.indexOf("return", dropFailed) < drop.indexOf("pairings = w.left"))
        // A computer that removed this phone shows as removed only once that is written.
        assertTrue(drop.indexOf("removedComputers = withRemovedComputer(") > dropFailed)
        assertFalse(vm.substring(vm.indexOf("is TransportEvent.Revoked ->"), vm.indexOf("private fun askStatuses(")).contains("withRemovedComputer("))
        // Every write of the pairings runs one at a time; a removal not written is tried again on the way back.
        assertTrue(vm.contains("viewModelScope.launch { drops.serialized { pairedNow(c, notSaved) } }"))
        assertTrue(vm.contains("val wiped = drops.serialized {"))
        assertTrue(vm.substring(vm.indexOf("fun resume()")).substringBefore("\n    }\n").contains("retryDrops()"))
        assertTrue(java.io.File("src/main/java/dev/navide/mobile/ui/SettingsScreen.kt").readText()
            .contains("if (d.deviceId in unpairNotSavedFor) Text(stringResource(R.string.settings_reason_failed)"))
        assertEquals(1, Regex("keepE2ePins\\(").findAll(drop).count())
        val forget = vm.substring(vm.indexOf("private fun forget("))
        val forgetBody = forget.substring(0, forget.indexOf("\n    }\n"))
        assertTrue(forgetBody.contains("afterWritten({ withContext(historyIo) { wipe() } }) {\n                    drops.clear()\n                    keepE2ePins(emptyList())"))
        assertEquals(1, Regex("keepE2ePins\\(").findAll(forgetBody).count())
        val paired = vm.substring(vm.indexOf("private suspend fun pairedNow("), vm.indexOf("fun unpairComputer("))
        assertTrue(paired.indexOf("if (!saved) return notSaved()") in 1 until paired.indexOf("keepE2ePins(added.credentials)"))
        // Removals still pending are written before the pairing.
        assertTrue(paired.indexOf("writeDrops()") in 1 until paired.indexOf("addPairing(pairings, c)"))
        // Not written: the screen keeps the pairing as it was, and says so.
        assertTrue(paired.indexOf("return notSaved()") < paired.indexOf("pairings = added.credentials"))
        assertTrue(paired.indexOf("return notSaved()") < paired.indexOf("phase = Phase.Paired"))
        val failedAt = forgetBody.indexOf("unpairNotSaved = true")
        assertTrue(failedAt > 0 && forgetBody.indexOf("return@launch", failedAt) < forgetBody.indexOf("pairings = emptyList()"))
        assertTrue(forgetBody.indexOf("return@launch") < forgetBody.indexOf("phase = Phase.Unpaired"))
        val pairing = java.io.File("src/main/java/dev/navide/mobile/ui/PairingScreen.kt").readText()
        assertTrue(pairing.contains("vm.paired(c) { step = Step.Error(R.string.settings_reason_failed) }"))
        val settings = java.io.File("src/main/java/dev/navide/mobile/ui/SettingsScreen.kt").readText()
        assertTrue(settings.contains("if (unpairNotSaved) Text(stringResource(R.string.settings_reason_failed)"))
        // A stop while writing is not a failed write: it goes on up.
        assertTrue(runCatching { kotlinx.coroutines.runBlocking { dev.navide.mobile.afterWritten({ throw kotlinx.coroutines.CancellationException("stop") }) { pinsDropped++ } } }
            .exceptionOrNull() is kotlinx.coroutines.CancellationException)
        assertEquals(1, pinsDropped)
        // Every commit in the shared store is checked.
        val store = java.io.File("src/main/java/dev/navide/mobile/identity/SecureStore.kt").readText()
        assertFalse(store.replace("check(commit())", "").contains(".commit()"))
    }

    @Test
    fun aResultThatNeverComesReadsAsUnknownInTheClear() {
        transport.resultTimeoutMs = 100
        online(null)
        transport.dispatch(DispatchRequest("m-1", "dev-a", "w", "p", "hello", DispatchMode.Queue), phoneSign)
        transport.answer(AnswerRequest("dev-a", "p-1", AnswerChoice.Text("yes"), "d", "w", "p"), phoneSign)
        await("unknown") { unknownDispatch("m-1") && unknownAnswer("p-1") }
    }

    @Test
    fun aResultThatNeverComesReadsAsUnknownSealed() {
        transport.resultTimeoutMs = 100
        val s = online(published(deskEnc))
        transport.dispatch(DispatchRequest("m-1", "dev-a", "w", "p", "hello", DispatchMode.Queue), phoneSign)
        transport.answer(AnswerRequest("dev-a", "p-1", AnswerChoice.Text("yes"), "d", "w", "p"), phoneSign)
        await("sealed") { s.frames("mobile.dispatch").isNotEmpty() && s.frames("mobile.prompt.answer").isNotEmpty() }
        assertNull(s.frames("mobile.dispatch").single()["text"])
        await("unknown") { unknownDispatch("m-1") && unknownAnswer("p-1") }
    }

    @Test
    fun aPhoneKeyThatCannotBeSavedRefusesSendsAndIsTriedAgain() {
        var saves = 0
        var failing = true
        val cache = dev.navide.mobile.identity.PhoneKeyCache {
            saves++
            check(!failing) { "not written" }
            phoneSign
        }
        // The first-launch write fails: nothing escapes, there is no key, and the next call tries again.
        assertNull(cache.get())
        failing = false
        assertSame(phoneSign, cache.get())
        assertSame(phoneSign, cache.get())
        assertEquals(2, saves)
        // Without one, a send is refused with e2e_unavailable and an answer too; nothing reaches the computer.
        val vm = java.io.File("src/main/java/dev/navide/mobile/NavideViewModel.kt").readText()
        val send = vm.substring(vm.indexOf("fun send(deviceId: String"), vm.indexOf("fun answer(prompt: Prompt"))
        assertTrue(send.contains("val k = phoneKeys()") && send.contains("if (k == null) E2E_UNAVAILABLE else null"))
        assertTrue(send.contains("if (k != null) gate.dispatch("))
        val answer = vm.substring(vm.indexOf("fun answer(prompt: Prompt"), vm.indexOf("fun localeChanged("))
        assertTrue(answer.contains("AnswerStatus(AnswerState.Failed, E2E_UNAVAILABLE)") && answer.indexOf("return@launch") < answer.indexOf("gate.answer("))
        // Every path the user starts reaches the key through the cache, never by a throw.
        for (call in listOf("settingsControl.set(", "settingsControl.action(", "settingsControl.createShare(", "settingsControl.answer(", "gate.answer(", "gate.dispatch(", "widgetControl.start(")) {
            val at = vm.indexOf(call)
            assertTrue(call, at > 0 && !vm.substring(vm.lastIndexOf("viewModelScope.launch", at), at).contains("keys()"))
        }
    }

    /** The phone's signing secret on a fake disk: "ok:" + base64 reads, anything else can never be read again. */
    private class SecretDisk {
        val values = linkedMapOf<String, String>()
        var transient = false
        var moveFails = false
        var made = 0
        val steps = mutableListOf<String>()

        fun load(): PhoneKeys = PhoneKeys(
            dev.navide.mobile.identity.loadOrMakeSecret(
                read = {
                    if (transient) throw java.security.ProviderException("keystore busy")
                    val raw = values["secret"]
                    when {
                        raw == null -> dev.navide.mobile.identity.StoredSecret.None
                        raw.startsWith("ok:") -> dev.navide.mobile.identity.StoredSecret.Value(java.util.Base64.getDecoder().decode(raw.removePrefix("ok:")))
                        else -> dev.navide.mobile.identity.StoredSecret.Unreadable(raw)
                    }
                },
                markLost = { steps += "lost" },
                moveAside = {
                    check(!moveFails) { "not written" }
                    values["secret.unreadable-1"] = it.raw
                    steps += "moved"
                },
                make = { made++; steps += "made"; ByteArray(32) { 7 } },
                save = { values["secret"] = "ok:" + java.util.Base64.getEncoder().encodeToString(it) },
            ),
        )
    }

    @Test
    fun aStoredPhoneKeyThatCannotBeReadNowIsKeptAndOnlyAMissingOneIsMade() {
        val disk = SecretDisk()
        val stored = "ok:" + java.util.Base64.getEncoder().encodeToString(ByteArray(32) { it.toByte() })
        disk.values["secret"] = stored
        disk.transient = true
        val cache = dev.navide.mobile.identity.PhoneKeyCache(disk::load)
        // A read that fails now: no new key, the stored one untouched, and the next call tries again.
        assertNull(cache.get())
        assertEquals(0, disk.made)
        assertEquals(stored, disk.values["secret"])
        disk.transient = false
        assertArrayEquals(ByteArray(32) { it.toByte() }, cache.get()!!.secretKey)
        assertEquals(0, disk.made)
        // None stored: made and saved once, then kept.
        val empty = SecretDisk()
        val fresh = dev.navide.mobile.identity.PhoneKeyCache(empty::load)
        val k = fresh.get()!!
        assertSame(k, fresh.get())
        assertEquals(1, empty.made)
        assertEquals(listOf("made"), empty.steps)
        // One cache for the whole process: the app, its transport's hello and the widget catch-up.
        val src = java.io.File("src/main/java/dev/navide/mobile")
        val callers = src.walkTopDown().filter { it.extension == "kt" && it.readText().contains("loadOrCreateKeys") }.map { it.name }.toList()
        assertEquals(listOf("SecureStore.kt"), callers)
        assertTrue(java.io.File(src, "NavideViewModel.kt").readText().contains("private val keyCache = PhoneKeyCache.shared(app).also"))
        assertTrue(java.io.File(src, "widgets/WidgetCatchUpWork.kt").readText().contains("PhoneKeyCache.shared(app).get()"))
    }

    @Test
    fun aPhoneKeyThatCanNeverBeReadIsMovedAsideBeforeANewOneAndTheComputersAskToPairAgain() {
        val damaged = "not-a-sealed-secret"
        // The move fails: the stored value stays as it was, no key is made, and the next call tries again.
        val disk = SecretDisk()
        disk.values["secret"] = damaged
        disk.moveFails = true
        val cache = dev.navide.mobile.identity.PhoneKeyCache(disk::load)
        assertNull(cache.get())
        assertEquals(damaged, disk.values["secret"])
        assertEquals(0, disk.made)
        assertEquals(listOf("lost"), disk.steps)
        // It goes through: the marker, then the stored value byte for byte under .unreadable-<ms>, then a new key.
        disk.moveFails = false
        val k = cache.get()!!
        assertEquals(listOf("lost", "lost", "moved", "made"), disk.steps)
        assertEquals(damaged, disk.values["secret.unreadable-1"])
        assertEquals("ok:" + java.util.Base64.getEncoder().encodeToString(k.secretKey), disk.values["secret"])
        // The marker is E2eStore's: every pairing held reads as lost (key changed, pair again), the notice shows,
        // and a pairing made after it is not covered.
        val pin = E2ePin(deskEnc.encKey, deskEnc.createdAt)
        val store = E2eStore(FakeBox())
        assertTrue(store.savePin("phone-a", pin))
        store.markAllLost()
        assertSame(E2eRead.Lost, store.loadPin("phone-a"))
        assertTrue(store.rebuiltNotice())
        store.repaired("phone-new")
        assertSame(E2eRead.Absent, store.loadPin("phone-new"))
        assertSame(E2eRead.Lost, store.loadPin("phone-a"))
        // The app's one cache marks them in E2eStore before the move (a widget job alone cannot, so it stops there);
        // every write is checked.
        val secure = java.io.File("src/main/java/dev/navide/mobile/identity/SecureStore.kt").readText()
        assertTrue(secure.contains("SecureStore(app).loadOrCreateKeys { (markPairingsLost ?: error(\"the app is not running\"))() }"))
        assertTrue(java.io.File("src/main/java/dev/navide/mobile/NavideViewModel.kt").readText()
            .contains("PhoneKeyCache.markPairingsLost = { E2eStore.open(app).markAllLost() }"))
        assertTrue(secure.contains("putString(\"\$SECRET_KEY.unreadable-\${System.currentTimeMillis()}\", stored.raw).commitOrThrow()"))
    }

    @Test
    fun aTimedOutSealedMessageDropsItsResendAndIsAskedAboutAgain() {
        transport.resultTimeoutMs = 100
        val s = online(published(deskEnc))
        transport.dispatch(DispatchRequest("m-1", "dev-a", "w", "p", "hello", DispatchMode.Queue), phoneSign)
        await("unknown") { unknownDispatch("m-1") }
        // The message in the clear went with the timeout: a late e2e_stale_key resends nothing.
        s.frame("""{"type":"mobile.dispatch.result","msgKey":"m-1","state":"rejected","reason":"e2e_stale_key"}""")
        s.frame(rosterFrame(published(deskEnc2)))
        await("result") { events.any { it is TransportEvent.Dispatch && it.msgKey == "m-1" && it.state == DispatchState.Rejected } }
        Thread.sleep(100)
        assertEquals(1, s.frames("mobile.dispatch").size)
        // Unknown is asked about again on the next connection, like sending.
        val pane = "dev-a\u0000w\u0000p"
        val sent = listOf(DispatchState.Pending, DispatchState.Unknown, DispatchState.Delivered).mapIndexed { i, st ->
            dev.navide.mobile.SentMessage("k$i", pane, "t", DispatchMode.Queue, st, at = 1L)
        }
        assertEquals(listOf("dev-a" to listOf("k0", "k1")), dev.navide.mobile.statusRequests(sent))
    }

    @Test
    fun aResultBeforeTheTimeoutCancelsIt() {
        transport.resultTimeoutMs = 200
        val s = online(null)
        transport.dispatch(DispatchRequest("m-1", "dev-a", "w", "p", "hello", DispatchMode.Queue), phoneSign)
        transport.answer(AnswerRequest("dev-a", "p-1", AnswerChoice.Text("yes"), "d", "w", "p"), phoneSign)
        await("sent") { s.frames("mobile.dispatch").isNotEmpty() && s.frames("mobile.prompt.answer").isNotEmpty() }
        s.frame("""{"type":"mobile.dispatch.result","msgKey":"m-1","state":"delivered"}""")
        s.frame("""{"type":"mobile.prompt.answer.result","promptId":"p-1","state":"delivered"}""")
        await("results") {
            events.any { it is TransportEvent.Dispatch && it.msgKey == "m-1" && it.state == DispatchState.Delivered } &&
                events.any { it is TransportEvent.Answer && it.promptId == "p-1" && it.state == AnswerState.Delivered }
        }
        Thread.sleep(400)
        assertFalse(unknownDispatch("m-1") || unknownAnswer("p-1"))
    }

    @Test
    fun aStaleKeyResendWaitsWithoutATimeoutThenArmsOneAgain() {
        transport.resultTimeoutMs = 300
        val s = online(published(deskEnc))
        transport.dispatch(DispatchRequest("m-1", "dev-a", "w", "p", "hello", DispatchMode.Queue), phoneSign)
        await("first send") { s.frames("mobile.dispatch").size == 1 }
        s.frame("""{"type":"mobile.dispatch.result","msgKey":"m-1","state":"rejected","reason":"e2e_stale_key"}""")
        // Held for the new key: the result timeout is off while it waits.
        Thread.sleep(500)
        assertFalse(unknownDispatch("m-1"))
        s.frame(rosterFrame(published(deskEnc2)))
        await("resend") { s.frames("mobile.dispatch").size == 2 }
        // The resend waits for its own result again.
        await("unknown") { unknownDispatch("m-1") }
    }

    @Test
    fun anUnknownAnswerLetsTheCardBeAnsweredAgainAndReconnectsAskAboutSends() {
        assertTrue(dev.navide.mobile.ui.answerLocksCard(AnswerState.Pending))
        assertTrue(dev.navide.mobile.ui.answerLocksCard(AnswerState.Delivered))
        assertFalse(dev.navide.mobile.ui.answerLocksCard(AnswerState.Unknown))
        assertFalse(dev.navide.mobile.ui.answerLocksCard(null))
        val card = java.io.File("src/main/java/dev/navide/mobile/ui/PromptCard.kt").readText()
        assertTrue(card.contains("val disabled = locked || answerLocksCard(answer?.state)"))
        assertTrue(card.contains("AnswerState.Unknown -> R.string.prompt_state_unknown"))
        // Every connection coming up asks its computer about the messages still sending.
        val vm = java.io.File("src/main/java/dev/navide/mobile/NavideViewModel.kt").readText()
        assertTrue(vm.contains("val requests = statusRequests(sent.filter { it.deviceId() in deviceIds })"))
        val online = vm.substring(vm.indexOf("is TransportEvent.PairingState ->"))
        assertTrue(online.substring(0, online.indexOf("} else {")).contains("askStatuses(ids)"))
        assertFalse(vm.contains("statusPending"))
        val zh = java.io.File("src/main/res/values-zh-rTW/strings.xml").readText()
        assertTrue(zh.contains("<string name=\"prompt_state_unknown\">不確定答覆有沒有送到，請到電腦上確認。</string>"))
    }

    private fun unknownDispatch(msgKey: String) = events.any { it is TransportEvent.Dispatch && it.msgKey == msgKey && it.state == DispatchState.Unknown }

    private fun unknownAnswer(promptId: String) = events.any { it is TransportEvent.Answer && it.promptId == promptId && it.state == AnswerState.Unknown }

    @Test
    fun unpairingDropsThePinAndPairingAgainStartsWithNone() {
        val pin = E2ePin(deskEnc.encKey, deskEnc.createdAt)
        val store = E2eStore(FakeBox())
        assertTrue(store.savePin("phone-a", pin) && store.savePin("phone-b", pin))
        store.keepPins(setOf("phone-b"))
        assertSame(E2eRead.Absent, store.loadPin("phone-a"))
        assertEquals(E2eRead.Value(pin), store.loadPin("phone-b"))
        // Pairing the same computer again gives a new phoneId, which has no pin.
        assertSame(E2eRead.Absent, store.loadPin("phone-a2"))
        store.keepPins(emptySet())
        assertSame(E2eRead.Absent, store.loadPin("phone-b"))
        // Every way the pairings change takes the pins along.
        val vm = java.io.File("src/main/java/dev/navide/mobile/NavideViewModel.kt").readText()
        for (call in listOf("keepE2ePins(all)", "keepE2ePins(added.credentials)", "keepE2ePins(it.left)", "keepE2ePins(emptyList())")) {
            assertTrue(call, vm.contains(call))
        }
    }

    @Test
    fun anUnreadableStoreIsNeverWrittenOver() {
        val box = FakeBox()
        val store = E2eStore(box)
        val key = store.loadOrCreateKey()!!
        val pin = E2ePin(deskEnc.encKey, deskEnc.createdAt)
        assertTrue(store.savePin("phone-a", pin))
        val before = HashMap(box.entries)
        val puts = box.puts
        // Reading the file, or the Keystore, fails for now: nothing is written, moved or made.
        val failures = listOf<Pair<Exception?, Exception?>>(
            java.io.IOException("read") to null,
            null to java.security.KeyStoreException("keystore"),
            null to java.security.GeneralSecurityException("not authenticated"),
            null to java.security.ProviderException("keystore busy"),
        )
        for ((rawFails, openFails) in failures) {
            box.rawFails = rawFails
            box.openFails = openFails
            assertNull("no new key over one that cannot be read", store.loadOrCreateKey())
            assertSame(E2eRead.Unreadable, store.loadPin("phone-a"))
            assertFalse(store.savePin("phone-b", pin))
            store.keepPins(emptySet())
            assertFalse(store.rebuiltNotice())
            assertEquals(puts, box.puts)
            assertEquals(before, box.entries)
        }
        // Readable again: the same key and the same pin, nothing lost.
        box.rawFails = null
        box.openFails = null
        assertTrue(key.privateKey.contentEquals(store.loadOrCreateKey()!!.privateKey))
        assertEquals(E2eRead.Value(pin), store.loadPin("phone-a"))
    }

    @Test
    fun aDamagedStoreIsMovedAsideAsItIsAndRebuiltOnce() {
        val box = FakeBox()
        var now = 1_700_000_000_000L
        val store = E2eStore(box) { now }
        val key = store.loadOrCreateKey()!!
        val pin = E2ePin(deskEnc.encKey, deskEnc.createdAt)
        assertTrue(store.savePin("phone-a", pin))
        assertFalse(store.rebuiltNotice())
        // The pins open but are not JSON; the key does not open at all (a bad tag).
        val badPins = "sealed:" + java.util.Base64.getEncoder().encodeToString("not json".toByteArray())
        val badKey = java.util.Base64.getUrlEncoder().withoutPadding().encodeToString(ByteArray(32) { it.toByte() })
        box.entries["e2ePins"] = badPins
        box.entries["e2eKey"] = badKey
        // Never "absent": the pairing held then reads as pinned and lost, and takes no new pin.
        assertSame(E2eRead.Lost, store.loadPin("phone-a"))
        assertEquals(badPins, box.entries["e2ePins.unreadable-$now"])
        assertTrue(badPins.toByteArray().contentEquals(box.entries["e2ePins.unreadable-$now"]!!.toByteArray()))
        assertNull(box.entries["e2ePins"])
        assertTrue(store.rebuiltNotice())
        assertFalse(store.savePin("phone-a", pin))
        assertSame(E2eRead.Lost, store.loadPin("phone-b"))
        // A pairing made since is not covered; the pairings held are named, then leave one by one.
        store.repaired("phone-a2")
        assertSame(E2eRead.Absent, store.loadPin("phone-a2"))
        assertTrue(store.savePin("phone-a2", pin))
        store.keepPins(setOf("phone-a2", "phone-b"))
        assertSame(E2eRead.Lost, store.loadPin("phone-b"))
        assertEquals(E2eRead.Value(pin), store.loadPin("phone-a2"))
        assertSame(E2eRead.Absent, store.loadPin("phone-c"))
        store.keepPins(setOf("phone-a2"))
        assertNull("the marker goes once every pairing held then left", box.entries["e2ePinsLost"])
        assertEquals(E2eRead.Value(pin), store.loadPin("phone-a2"))
        // Only a damaged key is made again; the computers pinned the old one, so the pairings held are lost too.
        now += 1
        val made = store.loadOrCreateKey()!!
        assertFalse(made.privateKey.contentEquals(key.privateKey))
        assertEquals(badKey, box.entries["e2eKey.unreadable-$now"])
        assertTrue(made.privateKey.contentEquals(store.loadOrCreateKey()!!.privateKey))
        assertSame(E2eRead.Lost, store.loadPin("phone-a2"))
        // The notice shows until dismissed, then never again.
        assertTrue(store.rebuiltNotice())
        store.dismissRebuiltNotice()
        assertFalse(store.rebuiltNotice())
        store.loadPin("phone-a")
        store.loadOrCreateKey()
        assertFalse(store.rebuiltNotice())
        // Settings shows it from the store, with a dismiss that clears it there.
        val settings = java.io.File("src/main/java/dev/navide/mobile/ui/SettingsScreen.kt").readText()
        assertTrue(settings.contains("if (e2eRebuilt)") && settings.contains("R.string.e2e_rebuilt") && settings.contains("onClick = onDismissE2eRebuilt"))
        val vm = java.io.File("src/main/java/dev/navide/mobile/NavideViewModel.kt").readText()
        assertTrue(vm.contains("e2eStore.rebuiltNotice()") && vm.contains("e2eStore.dismissRebuiltNotice()"))
        assertTrue(java.io.File("src/main/java/dev/navide/mobile/ui/AppRoot.kt").readText().contains("vm::dismissE2eRebuilt"))
    }

    @Test
    fun fieldsALaterVersionAddsAreNotDamage() {
        val box = FakeBox()
        val store = E2eStore(box)
        val key = E2eKeyPair.generate(1_700_000_000_000L, SecureRandom())
        val priv = java.util.Base64.getUrlEncoder().withoutPadding().encodeToString(key.privateKey)
        box.put("e2eKey", """{"priv":"$priv","at":${key.createdAt},"later":1}""".toByteArray())
        box.put("e2ePins", """{"phone-a":{"desktopEncKey":"${deskEnc.encKey}","desktopEncKeyAt":${deskEnc.createdAt},"e2ePinned":true,"later":{"x":1}}}""".toByteArray())
        assertTrue(key.privateKey.contentEquals(store.loadOrCreateKey()!!.privateKey))
        assertEquals(E2eRead.Value(E2ePin(deskEnc.encKey, deskEnc.createdAt)), store.loadPin("phone-a"))
        assertFalse(store.rebuiltNotice())
        assertTrue(box.entries.keys.none { "unreadable" in it || it == "e2ePinsLost" })
    }

    @Test
    fun damagedPinsRefuseEverythingAndAskToPairAgainUntilPairedAgain() {
        val box = FakeBox()
        val store = E2eStore(box)
        assertTrue(store.savePin("phone-a", E2ePin(deskEnc.encKey, deskEnc.createdAt)))
        box.entries["e2ePins"] = "damaged"
        transport.e2e = PhoneE2e({ phoneSign }, { phoneEnc }, store::loadPin, store::savePin) { unreadable }
        val s = online(published(deskEnc))
        // The roster's verified key is not pinned on trust, and the computer asks to be paired again.
        assertSame(E2eRead.Lost, store.loadPin("phone-a"))
        assertNull(box.entries["e2ePins"])
        assertEquals(setOf("dev-a"), lastRoster().keyChanged)
        checkNothingGoesOrComesIn(s, "1", E2E_KEY_CHANGED)
        // The phone's own key, damaged instead, does the same.
        val box2 = FakeBox()
        val store2 = E2eStore(box2)
        store2.loadOrCreateKey()
        assertTrue(store2.savePin("phone-a", E2ePin(deskEnc.encKey, deskEnc.createdAt)))
        box2.entries["e2eKey"] = "damaged"
        assertNotNull(store2.loadOrCreateKey())
        assertSame(E2eRead.Lost, store2.loadPin("phone-a"))
        // Paired again: the new pairing pins the computer and sends sealed.
        transport.disconnect()
        store.repaired("phone-a2")
        store.keepPins(setOf("phone-a2"))
        val again = Credential("phone-a2", "t-" + UUID.randomUUID(), credential.desktops)
        transport.connect(listOf(again), "en")
        await("socket") { sockets.size > 1 }
        val s2 = sockets.last()
        s2.open()
        await("hello") { s2.frames("mobile.hello").isNotEmpty() }
        s2.frame("""{"type":"mobile.ready"}""")
        val before = rosters()
        s2.frame(rosterFrame(published(deskEnc)))
        await("roster") { rosters() > before }
        assertEquals(E2eRead.Value(E2ePin(deskEnc.encKey, deskEnc.createdAt)), store.loadPin("phone-a2"))
        assertTrue(lastRoster().keyChanged.isEmpty())
        transport.dispatch(DispatchRequest("m-2", "dev-a", "w", "p", "hello", DispatchMode.Queue), phoneSign)
        await("sealed send") { s2.frames("mobile.dispatch").isNotEmpty() }
        assertNull(s2.frames("mobile.dispatch").single()["text"])
        // The ViewModel marks a new pairing before it connects.
        val vm = java.io.File("src/main/java/dev/navide/mobile/NavideViewModel.kt").readText()
        assertTrue(vm.indexOf("e2eStore.repaired(c.phoneId)") in 0 until vm.indexOf("transport.connect(added.credentials, locale)"))
    }

    @Test
    fun aComputerNeverPinnedStaysPlaintext() {
        val s = online(null)
        assertTrue(pins.isEmpty())
        transport.dispatch(DispatchRequest("m-1", "dev-a", "w", "p", "hello", DispatchMode.Queue), phoneSign)
        await("dispatch") { s.frames("mobile.dispatch").isNotEmpty() }
        assertEquals("hello", s.frames("mobile.dispatch").single()["text"].str())
        assertNull(s.frames("mobile.dispatch").single()["e2e"])
    }

    @Test
    fun staleKeyResendsOnceWithTheSameMsgKeyToTheNewKey() {
        val s = online(published(deskEnc))
        transport.dispatch(DispatchRequest("m-1", "dev-a", "w", "p", "hello", DispatchMode.Queue), phoneSign)
        await("first send") { s.frames("mobile.dispatch").size == 1 }
        val first = s.frames("mobile.dispatch").single()
        s.frame("""{"type":"mobile.dispatch.result","msgKey":"m-1","state":"rejected","reason":"e2e_stale_key"}""")
        // Held back until the computer's new key arrives.
        s.frame("""{"type":"ping"}""")
        Thread.sleep(50)
        assertEquals(1, s.frames("mobile.dispatch").size)
        assertTrue(events.filterIsInstance<TransportEvent.Dispatch>().none { it.state == DispatchState.Rejected })
        s.frame(rosterFrame(published(deskEnc2)))
        await("resend") { s.frames("mobile.dispatch").size == 2 }
        val second = s.frames("mobile.dispatch")[1]
        assertEquals("m-1", second["msgKey"].str())
        assertEquals(deskEnc2.kid, second["e2e"]!!.jsonObject["kid"].str())
        assertFalse(first["e2e"] == second["e2e"])
        assertTrue((second["sentAt"] as JsonPrimitive).long >= (first["sentAt"] as JsonPrimitive).long)
        // A second e2e_stale_key stands: no third send.
        s.frame("""{"type":"mobile.dispatch.result","msgKey":"m-1","state":"rejected","reason":"e2e_stale_key"}""")
        await("result") { events.filterIsInstance<TransportEvent.Dispatch>().any { it.state == DispatchState.Rejected && it.reason == E2E_UNAVAILABLE } }
        s.frame(rosterFrame(published(deskEnc2)))
        Thread.sleep(50)
        assertEquals(2, s.frames("mobile.dispatch").size)
    }

    @Test
    fun staleKeyOnAnAnswerResendsOnceWithTheSamePromptId() {
        val s = online(published(deskEnc))
        // A newer key is already pinned when the result comes: the resend goes at once.
        transport.answer(AnswerRequest("dev-a", "p-1", AnswerChoice.Option("y"), "d", "w", "p"), phoneSign)
        await("first send") { s.frames("mobile.prompt.answer").size == 1 }
        val before = rosters()
        s.frame(rosterFrame(published(deskEnc2)))
        await("roster") { rosters() > before }
        s.frame("""{"type":"mobile.prompt.answer.result","promptId":"p-1","state":"rejected","reason":"e2e_stale_key"}""")
        await("resend") { s.frames("mobile.prompt.answer").size == 2 }
        val second = s.frames("mobile.prompt.answer")[1]
        assertEquals("p-1", second["promptId"].str())
        assertNull(second["choice"])
        assertEquals(deskEnc2.kid, second["e2e"]!!.jsonObject["kid"].str())
        assertTrue(fromBase64Url(second["sig"].str()!!).size == 64)
    }

    private fun prompts(id: String) = events.filterIsInstance<TransportEvent.PromptOpened>().filter { it.prompt.promptId == id }

    @Test
    fun aForgedPromptWithAValidPromptsIdLeavesItAlone() {
        val s = online(published(deskEnc))
        s.frame(d2pFrame(E2eKind.PROMPT, "p-1", promptInner).toString())
        await("valid prompt") { prompts("p-1").isNotEmpty() }
        s.frame(d2pFrame(E2eKind.PROMPT, "p-1", promptInner, signer = phoneSign).toString())
        s.frame(JsonObject(d2pFrame(E2eKind.PROMPT, "p-1", promptInner) + ("e2e" to JsonPrimitive("x"))).toString())
        s.frame(d2pFrame(E2eKind.PROMPT, "p-2", promptInner).toString())
        await("next prompt") { prompts("p-2").isNotEmpty() }
        assertEquals("Run tests?", prompts("p-1").single().prompt.title)
    }

    @Test
    fun aForgedReplyLeavesItsIdFreeForTheRealOne() {
        val s = online(published(deskEnc))
        s.frame(d2pFrame(E2eKind.REPLY, "r-1", """{"text":"forged"}""", signer = phoneSign).toString())
        s.frame(d2pFrame(E2eKind.REPLY, "r-1", """{"text":"real"}""").toString())
        await("reply") { events.any { it is TransportEvent.Reply } }
        Thread.sleep(50)
        val replies = events.filterIsInstance<TransportEvent.Reply>().map { it.reply }
        assertEquals(listOf("real"), replies.map { it.text })
        assertEquals(listOf("real"), receiveReply(emptyList(), replies.single()) {}.map { it.text })
    }

    @Test
    fun aVerifiedButUnreadableCopyNeverReplacesAnOpenedItem() {
        val s = online(published(deskEnc))
        s.frame(d2pFrame(E2eKind.PROMPT, "p-1", promptInner).toString())
        await("valid prompt") { prompts("p-1").isNotEmpty() }
        s.frame(d2pFrame(E2eKind.PROMPT, "p-1", "not json").toString())
        // A new id that cannot be opened still shows the fixed text.
        s.frame(d2pFrame(E2eKind.PROMPT, "p-3", "not json").toString())
        await("unreadable prompt") { prompts("p-3").isNotEmpty() }
        assertEquals("Run tests?", prompts("p-1").single().prompt.title)
        assertEquals(unreadable, prompts("p-3").single().prompt.title)
    }

    @Test
    fun staleKeyWithTheSameKeyInTheNextRosterIsNotResent() {
        val s = online(published(deskEnc))
        transport.dispatch(DispatchRequest("m-1", "dev-a", "w", "p", "hello", DispatchMode.Queue), phoneSign)
        await("first send") { s.frames("mobile.dispatch").size == 1 }
        s.frame("""{"type":"mobile.dispatch.result","msgKey":"m-1","state":"rejected","reason":"e2e_stale_key"}""")
        s.frame(rosterFrame(published(deskEnc)))
        await("result") { events.any { it is TransportEvent.Dispatch && it.msgKey == "m-1" && it.state == DispatchState.Rejected && it.reason == E2E_UNAVAILABLE } }
        Thread.sleep(50)
        assertEquals(1, s.frames("mobile.dispatch").size)
    }

    @Test
    fun theNoteShowsForAComputerOnlineAndCurrentButNeverPinned() {
        fun desk(id: String, protocol: Int? = 1, status: String = "idle") =
            DesktopRoster(id, "Studio $id", listOf(PaneSummary("Refactor", "claude", status, null, "demo-site")), null, protocol)
        val roster = listOf(desk("plain"), desk("pinned"), desk("old", protocol = 0), desk("down"), desk("gone", status = "disconnected"))
        assertEquals(setOf("plain"), e2eOldDesktops(roster, setOf("down")) { it == "pinned" })
        // Pinned, a roster without its key still shows no note: sends to it are refused instead.
        assertEquals(emptySet<String>(), e2eOldDesktops(listOf(desk("pinned")), emptySet()) { true })
        // Publishing a key this phone cannot use now (its own key unreadable, say) is not an old Navide.
        val keyed = desk("keyed").copy(e2e = published(deskEnc))
        assertEquals(emptySet<String>(), e2eOldDesktops(listOf(keyed), emptySet()) { false })
        // A pin that cannot be read: no "old" note, the "can't send securely" one instead.
        val notes = e2eNotes(listOf(desk("plain"), desk("unreadable"), keyed), emptySet(), mapOf("plain" to E2eRead.Absent, "unreadable" to E2eRead.Unreadable, "keyed" to E2eRead.Absent))
        assertEquals(E2eNotes(old = setOf("plain"), unreadable = setOf("unreadable")), notes)
    }

    @Test
    fun everyLanguageHasTheE2eWords() {
        val res = listOf(java.io.File("src/main/res"), java.io.File("app/src/main/res")).first { it.isDirectory }
        fun strings(dir: String) =
            Regex("<string name=\"([^\"]+)\">(.*?)</string>").findAll(java.io.File(res, "$dir/strings.xml").readText()).associate { it.groupValues[1] to it.groupValues[2] }
        val keys = listOf("pane_reason_e2e_unavailable", "e2e_desktopOld", "e2e_keyChanged", "e2e_rebuilt", "prompt_state_unknown")
        val en = strings("values")
        assertEquals("目前無法加密傳送，請稍後再試", strings("values-zh-rTW")["pane_reason_e2e_unavailable"])
        assertEquals("這台電腦的 Navide 需要更新。更新前，和這台電腦之間的內容不會加密。", strings("values-zh-rTW")["e2e_desktopOld"])
        assertEquals("這台電腦的安全金鑰已變更，請重新配對。", strings("values-zh-rTW")["e2e_keyChanged"])
        assertEquals("This computer’s security key has changed. Pair it again.", strings("values")["e2e_keyChanged"])
        for (dir in res.list()!!.filter { java.io.File(res, "$it/strings.xml").isFile }) {
            val s = strings(dir)
            for (k in keys) assertFalse("$dir lacks $k", s[k].isNullOrBlank())
            if (dir != "values") assertTrue("$dir is not translated", keys.all { s[it] != en[it] })
        }
    }

    @Test
    fun unreadablePinsAtConnectNeitherCacheNorTakePlaintext() {
        pinsUnreadable = true
        pins["phone-a"] = E2ePin(deskEnc.encKey, deskEnc.createdAt)
        val s = online(published(deskEnc))
        checkNothingGoesOrComesIn(s, "1")
        assertEquals(E2ePin(deskEnc.encKey, deskEnc.createdAt), pins["phone-a"])
        pinsUnreadable = false
        // Read again, not cached as "never pinned": plaintext from it is still refused.
        s.frame("""{"type":"mobile.prompt","deviceId":"dev-a","paneName":"p","promptId":"p-plain2","title":"t","body":"b","options":[]}""")
        s.frame(d2pFrame(E2eKind.PROMPT, "p-sealed2", promptInner).toString())
        await("sealed prompt") { prompts("p-sealed2").isNotEmpty() }
        assertTrue(prompts("p-plain2").isEmpty())
    }

    @Test
    fun anUnreadableE2eKeySendsNothingAndTakesNothing() {
        keyUnreadable = true
        val s = online(null)
        assertTrue(s.frames("mobile.hello").none { "e2e" in it })
        checkNothingGoesOrComesIn(s, "1")
    }

    private fun checkNothingGoesOrComesIn(s: FakeSocket, n: String, reason: String = E2E_UNAVAILABLE) {
        transport.dispatch(DispatchRequest("m-$n", "dev-a", "w", "p", "hello", DispatchMode.Queue), phoneSign)
        transport.answer(AnswerRequest("dev-a", "p-$n", AnswerChoice.Text("yes"), "d", "w", "p"), phoneSign)
        await("refused") {
            events.any { it is TransportEvent.Dispatch && it.msgKey == "m-$n" && it.state == DispatchState.Failed && it.reason == reason } &&
                events.any { it is TransportEvent.Answer && it.promptId == "p-$n" && it.state == AnswerState.Failed && it.reason == reason }
        }
        assertTrue(s.frames("mobile.dispatch").isEmpty() && s.frames("mobile.prompt.answer").isEmpty())
        s.frame("""{"type":"mobile.prompt","deviceId":"dev-a","paneName":"p","promptId":"p-plain$n","title":"t","body":"b","options":[]}""")
        s.frame("""{"type":"mobile.reply","deviceId":"dev-a","paneName":"p","replyId":"r-plain$n","text":"t","at":1}""")
        s.frame(d2pFrame(E2eKind.PROMPT, "p-sealed$n", promptInner).toString())
        // A marker the phone always takes, so the frames before it were handled.
        val before = rosters()
        s.frame(rosterFrame(published(deskEnc)))
        await("roster") { rosters() > before }
        assertTrue(events.none { it is TransportEvent.PromptOpened || it is TransportEvent.Reply })
    }

    @Test
    fun aResendWaitingForANewKeyGivesUpAfterTheWait() {
        transport.staleKeyWaitMs = 100
        val s = online(published(deskEnc))
        transport.dispatch(DispatchRequest("m-1", "dev-a", "w", "p", "hello", DispatchMode.Queue), phoneSign)
        await("first send") { s.frames("mobile.dispatch").size == 1 }
        s.frame("""{"type":"mobile.dispatch.result","msgKey":"m-1","state":"rejected","reason":"e2e_stale_key"}""")
        await("given up") { events.any { it is TransportEvent.Dispatch && it.msgKey == "m-1" && it.state == DispatchState.Rejected && it.reason == E2E_UNAVAILABLE } }
        assertEquals(1, s.frames("mobile.dispatch").size)
    }

    @Test
    fun aResendWaitingForANewKeyIsNotLostWhenPushedOut() {
        val s = online(published(deskEnc))
        transport.dispatch(DispatchRequest("m-0", "dev-a", "w", "p", "hello", DispatchMode.Queue), phoneSign)
        await("first send") { s.frames("mobile.dispatch").size == 1 }
        s.frame("""{"type":"mobile.dispatch.result","msgKey":"m-0","state":"rejected","reason":"e2e_stale_key"}""")
        s.frame("""{"type":"ping"}""")
        Thread.sleep(50)
        assertTrue(events.none { it is TransportEvent.Dispatch && it.msgKey == "m-0" && it.state == DispatchState.Rejected })
        for (i in 1..256) transport.dispatch(DispatchRequest("m-$i", "dev-a", "w", "p", "hello", DispatchMode.Queue), phoneSign)
        await("pushed out") { events.any { it is TransportEvent.Dispatch && it.msgKey == "m-0" && it.state == DispatchState.Rejected && it.reason == E2E_UNAVAILABLE } }
        await("all sent") { s.frames("mobile.dispatch").size == 257 }
    }

    @Test
    fun aVersionOutsideIntIsAFormatErrorNotTruncated() {
        val f = d2pFrame(E2eKind.PROMPT, "p-1", promptInner)
        val e = f["e2e"]!!.jsonObject
        val wide = JsonObject(f + ("e2e" to JsonObject(e + ("v" to JsonPrimitive(4_294_967_297L)))))
        assertEquals("bad_signature", (openIncoming(E2eKind.PROMPT, wide, receiver(true)) as E2eIncoming.Dropped).reason)
        assertTrue((openIncoming(E2eKind.PROMPT, f, receiver(true)) as E2eIncoming.Frame).result is E2eOpenResult.Ok)
    }

    private fun lastRoster() = events.filterIsInstance<TransportEvent.Roster>().last()

    private fun roster(e2e: DesktopE2e?, s: FakeSocket) {
        val before = rosters()
        s.frame(rosterFrame(e2e))
        await("roster") { rosters() > before }
    }

    @Test
    fun aPinnedKeyReplacedOutsideARotationAsksToPairAgain() {
        val s = online(published(deskEnc))
        assertTrue(lastRoster().keyChanged.isEmpty())
        // Another key, not signed by the paired computer: refused, and the card asks to pair again.
        roster(published(deskEnc2, signer = phoneSign), s)
        assertEquals(setOf("dev-a"), lastRoster().keyChanged)
        assertEquals(E2ePin(deskEnc.encKey, deskEnc.createdAt), pins["phone-a"])
        // Another key signed, but not newer than the pin: refused too.
        roster(published(deskEnc2, at = deskEnc.createdAt - 1), s)
        assertEquals(setOf("dev-a"), lastRoster().keyChanged)
        // The pinned key again: no prompt.
        roster(published(deskEnc), s)
        assertTrue(lastRoster().keyChanged.isEmpty())
    }

    @Test
    fun aSignedRotationIsAcceptedWithoutAPrompt() {
        val s = online(published(deskEnc))
        roster(published(deskEnc2), s)
        assertTrue(lastRoster().keyChanged.isEmpty())
        assertEquals(E2ePin(deskEnc2.encKey, deskEnc2.createdAt), pins["phone-a"])
    }

    @Test
    fun aComputerNeverPinnedHasNoPinToDifferFrom() {
        val s = online(null)
        roster(published(deskEnc, signer = phoneSign), s)
        assertTrue(lastRoster().keyChanged.isEmpty())
        assertTrue(pins.isEmpty())
    }

    @Test
    fun aChangedKeyRefusesSendsAtOnceAndAsksToPairAgain() {
        val s = online(published(deskEnc))
        roster(published(deskEnc2, signer = phoneSign), s)
        transport.dispatch(DispatchRequest("m-1", "dev-a", "w", "p", "hello", DispatchMode.Queue), phoneSign)
        transport.answer(AnswerRequest("dev-a", "p-1", AnswerChoice.Text("yes"), "d", "w", "p"), phoneSign)
        await("refused") {
            events.any { it is TransportEvent.Dispatch && it.msgKey == "m-1" && it.state == DispatchState.Failed && it.reason == E2E_KEY_CHANGED } &&
                events.any { it is TransportEvent.Answer && it.promptId == "p-1" && it.state == AnswerState.Failed && it.reason == E2E_KEY_CHANGED }
        }
        assertTrue(s.frames("mobile.dispatch").isEmpty() && s.frames("mobile.prompt.answer").isEmpty())
        // The pinned key again: sealed sends go.
        roster(published(deskEnc), s)
        transport.dispatch(DispatchRequest("m-2", "dev-a", "w", "p", "hello", DispatchMode.Queue), phoneSign)
        await("sealed send") { s.frames("mobile.dispatch").isNotEmpty() }
        assertNull(s.frames("mobile.dispatch").single()["text"])
    }

    @Test
    fun aStoreThatThrowsReadsAsUnreadableAndSavesNothing() {
        var fail = true
        val e2e = PhoneE2e(
            { phoneSign },
            { if (fail) error("Keystore") else phoneEnc },
            { error("Keystore") },
            { _, _ -> error("Keystore") },
        )
        assertSame(E2eRead.Unreadable, e2e.pin("phone-a"))
        assertFalse(e2e.savePin("phone-a", E2ePin(deskEnc.encKey, deskEnc.createdAt)))
        assertNull(e2e.ownKey)
        // Read again on the next call, not remembered as missing.
        fail = false
        assertEquals(phoneEnc.encKey, e2e.ownKey!!.encKey)
    }

    @Test
    fun theOldSharedStoreEntriesAreDroppedOnce() {
        val shared = mutableMapOf("navide.phone.e2eKey" to "x", "navide.phone.e2ePins" to "y", "navide.phone.secret" to "keep")
        var writes = 0
        val drop = { dropLegacyE2eEntries(shared::containsKey) { names -> writes++; names.forEach(shared::remove) } }
        drop()
        assertEquals(setOf("navide.phone.secret"), shared.keys)
        drop()
        assertEquals(1, writes)
    }
}
