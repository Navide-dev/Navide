package dev.navide.mobile

import dev.navide.mobile.connection.ConnectionState
import dev.navide.mobile.connection.DispatchRequest
import dev.navide.mobile.connection.DispatchState
import dev.navide.mobile.connection.ServerTransport
import dev.navide.mobile.connection.TransportEvent
import dev.navide.mobile.connection.parseFrame
import dev.navide.mobile.crypto.toBase64Url
import dev.navide.mobile.dispatch.DispatchFields
import dev.navide.mobile.dispatch.DispatchMode
import dev.navide.mobile.dispatch.dispatchMessage
import dev.navide.mobile.identity.Credential
import dev.navide.mobile.identity.PairedDesktop
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.identity.verify
import dev.navide.mobile.model.str
import dev.navide.mobile.settings.SettingsViewVerb
import dev.navide.mobile.widgets.AgentWidgetStore
import dev.navide.mobile.widgets.AgentWidgetSync
import dev.navide.mobile.widgets.WidgetKeyRecord
import dev.navide.mobile.widgets.WidgetSyncController
import dev.navide.mobile.widgets.WidgetTicker
import dev.navide.mobile.widgets.markNeedsAnotherComputer
import dev.navide.mobile.widgets.x25519Public
import java.io.File
import java.nio.file.Files
import java.util.UUID
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.Executors
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.long
import kotlinx.serialization.json.put
import org.bouncycastle.crypto.params.X25519PrivateKeyParameters
import okhttp3.Protocol
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

/** One connection per credential, all open at once (protocol.md, Session); the relay is played by the test. */
class MultiConnectionTest {
    private class FakeSocket(val listener: WebSocketListener, private val req: Request) : WebSocket {
        val sent = CopyOnWriteArrayList<String>()

        @Volatile
        var closed = false
        override fun request() = req
        override fun queueSize() = 0L
        override fun send(text: String): Boolean {
            sent += text
            return true
        }
        override fun send(bytes: ByteString) = true
        override fun close(code: Int, reason: String?): Boolean {
            closed = true
            return true
        }
        override fun cancel() {
            closed = true
        }

        fun open() = listener.onOpen(this, Response.Builder().request(req).protocol(Protocol.HTTP_1_1).code(101).message("").build())
        fun frame(json: String) = listener.onMessage(this, json)
        fun hello(): JsonObject? = sent.firstOrNull()?.let(::parseFrame)
        fun frames(type: String) = sent.mapNotNull(::parseFrame).filter { it["type"].str() == type }
    }

    private val sockets = CopyOnWriteArrayList<FakeSocket>()
    private val transport = ServerTransport("wss://relay.test/ws", dev = false) { req, l -> FakeSocket(l, req).also { sockets += it } }
    private val events = CopyOnWriteArrayList<TransportEvent>()
    private val phone = PhoneKeys(randomBytes(32))

    init {
        transport.subscribe { events += it }
    }

    @After
    fun tearDown() {
        transport.disconnect()
        io.shutdownNow()
        dir.deleteRecursively()
    }

    /** Made at run time; never a real token. */
    private fun fakeToken() = "t-" + UUID.randomUUID()

    private val a = Credential("phone-a", fakeToken(), listOf(PairedDesktop("dev-a", "Office", "key-a", "pair-a")))
    private val b = Credential("phone-b", fakeToken(), listOf(PairedDesktop("dev-b", "Home", "key-b", "pair-b")))

    private fun await(what: String, condition: () -> Boolean) {
        val end = System.currentTimeMillis() + 3_000
        while (!condition()) {
            if (System.currentTimeMillis() > end) fail("timed out: $what")
            Thread.sleep(5)
        }
    }

    private fun roster(deviceId: String) =
        """{"type":"mobile.roster","desktops":[{"deviceId":"$deviceId","deviceName":"$deviceId","panes":[{"name":"p","agentKey":"claude","status":"idle","workspace":"w"}],"mobileProtocol":1}]}"""

    /** Opens the socket made [index]th, says ready and sends its roster. */
    private fun online(index: Int, deviceId: String, ready: String = """{"type":"mobile.ready"}"""): FakeSocket {
        await("socket $index") { sockets.size > index }
        val s = sockets[index]
        s.open()
        await("hello on $index") { s.hello() != null }
        s.frame(ready)
        s.frame(roster(deviceId))
        await("roster of $deviceId") { lastRoster()?.desktops?.any { it.deviceId == deviceId } == true }
        return s
    }

    private fun lastRoster() = events.filterIsInstance<TransportEvent.Roster>().lastOrNull()

    private fun twoOnline(): Pair<FakeSocket, FakeSocket> {
        transport.connect(listOf(a), "en")
        val sa = online(0, "dev-a")
        transport.connect(listOf(a, b), "en")
        val sb = online(1, "dev-b")
        return sa to sb
    }

    private fun dispatchTo(deviceId: String): String {
        val msgKey = "m-" + UUID.randomUUID()
        transport.dispatch(DispatchRequest(msgKey, deviceId, "w", "p", "hello", DispatchMode.Queue), phone)
        return msgKey
    }

    @Test
    fun pairingASecondComputerLeavesTheFirstConnectionAlone() {
        val (sa, sb) = twoOnline()
        assertEquals(2, sockets.size)
        assertFalse(sa.closed)
        assertEquals("phone-a", sa.hello()!!["phoneId"].str())
        assertEquals("phone-b", sb.hello()!!["phoneId"].str())
        assertEquals(1, sa.frames("mobile.hello").size)
    }

    @Test
    fun workForAComputerGoesOnItsConnectionSignedWithItsPhoneId() {
        val (sa, sb) = twoOnline()
        val msgKey = dispatchTo("dev-b")
        await("dispatch on b") { sb.frames("mobile.dispatch").isNotEmpty() }
        assertTrue(sa.frames("mobile.dispatch").isEmpty())
        val f = sb.frames("mobile.dispatch").single()
        val sentAt = (f["sentAt"] as JsonPrimitive).long
        val signed = dispatchMessage(DispatchFields(msgKey, "phone-b", "dev-b", "w", "p", DispatchMode.Queue, sentAt, "hello"))
        assertTrue(verify(phone.publicKey, signed, f["sig"].str()!!))
        val asA = dispatchMessage(DispatchFields(msgKey, "phone-a", "dev-b", "w", "p", DispatchMode.Queue, sentAt, "hello"))
        assertFalse(verify(phone.publicKey, asA, f["sig"].str()!!))
    }

    @Test
    fun theRostersMergeWithEachComputerOnce() {
        twoOnline()
        assertEquals(listOf("dev-a", "dev-b"), lastRoster()!!.desktops.map { it.deviceId })
        assertTrue(lastRoster()!!.offline.isEmpty())
    }

    @Test
    fun oneConnectionDroppingOnlyTakesItsComputerOffline() {
        val (sa, sb) = twoOnline()
        sb.listener.onFailure(sb, java.io.IOException("gone"), null)
        await("b offline") { lastRoster()?.offline == setOf("dev-b") }
        val r = lastRoster()!!
        assertEquals("idle", r.desktops.single { it.deviceId == "dev-a" }.panes.single().status)
        assertEquals("disconnected", r.desktops.single { it.deviceId == "dev-b" }.panes.single().status)
        assertEquals(ConnectionState.Online, events.filterIsInstance<TransportEvent.State>().last().state)
        assertEquals(ConnectionState.Reconnecting, events.filterIsInstance<TransportEvent.PairingState>().last { it.phoneId == "phone-b" }.state)
        dispatchTo("dev-a")
        await("dispatch on a") { sa.frames("mobile.dispatch").isNotEmpty() }
    }

    private fun assertOnlyBEnded(sa: FakeSocket, sb: FakeSocket, deviceId: String?) {
        await("revoked") { events.any { it is TransportEvent.Revoked } }
        assertEquals(TransportEvent.Revoked(deviceId, "phone-b"), events.filterIsInstance<TransportEvent.Revoked>().single())
        assertTrue(sb.closed)
        assertFalse(sa.closed)
        await("roster without b") { lastRoster()!!.desktops.map { it.deviceId } == listOf("dev-a") }
        dispatchTo("dev-a")
        await("dispatch on a") { sa.frames("mobile.dispatch").isNotEmpty() }
        assertTrue(transport.paired)
    }

    @Test
    fun aRevokedNamingAComputerIgnoresItAndEndsTheConnectionsOwnCredential() {
        val (sa, sb) = twoOnline()
        // The deviceId names the other connection's computer: only the connection it came on ends.
        sb.frame("""{"type":"mobile.revoked","deviceId":"dev-a"}""")
        assertOnlyBEnded(sa, sb, null)
    }

    @Test
    fun aRevokedWithoutAComputerEndsTheConnectionsOwnCredential() {
        val (sa, sb) = twoOnline()
        sb.frame("""{"type":"mobile.revoked"}""")
        assertOnlyBEnded(sa, sb, null)
    }

    @Test
    fun aHelloRefusedWith4401EndsOnlyThatConnectionsCredential() {
        val (sa, sb) = twoOnline()
        sb.listener.onClosing(sb, 4401, "revoked")
        assertOnlyBEnded(sa, sb, null)
    }

    // Unpairing one computer (plan app_c53e82, section 10, phase 3).

    @Test
    fun afterTheUserUnpairsOneComputerTheOtherKeepsItsRosterDispatchAndSettings() {
        val (sa, sb) = twoOnline()
        // The user unpaired b: the app connects with the credentials left.
        transport.connect(listOf(a), "en")
        await("b closed") { sb.closed }
        await("roster without b") { lastRoster()!!.desktops.map { it.deviceId } == listOf("dev-a") }
        assertFalse(sa.closed)
        assertEquals(2, sockets.size)
        assertEquals(1, sa.frames("mobile.hello").size)
        assertTrue(transport.paired)
        assertTrue(events.none { it is TransportEvent.Revoked })

        // Roster: a's next roster still comes through.
        sa.frame(roster("dev-a").replace("\"idle\"", "\"busy\""))
        await("a's new roster") { lastRoster()!!.desktops.single().panes.single().status == "busy" }

        // Dispatch: to a on its connection; b is no longer reachable.
        dispatchTo("dev-a")
        await("dispatch on a") { sa.frames("mobile.dispatch").isNotEmpty() }
        val toB = dispatchTo("dev-b")
        await("b offline") { events.contains(TransportEvent.Dispatch(toB, DispatchState.Offline)) }
        assertTrue(sb.frames("mobile.dispatch").isEmpty())

        // Settings: a's are asked and read; b's are not asked.
        transport.settingsList("r-a", "dev-a")
        await("settings list on a") { sa.frames("mobile.settings.list").any { it["reqId"].str() == "r-a" } }
        sa.frame("""{"type":"mobile.settings.catalog","deviceId":"dev-a","reqId":"r-a","body":"{}","sig":"s"}""")
        await("a's settings") { events.contains(TransportEvent.SettingsView(SettingsViewVerb.Catalog, "dev-a", "r-a", "{}", "s")) }
        transport.settingsList("r-b", "dev-b")
        await("b's settings offline") { events.contains(TransportEvent.RequestError("r-b", "offline")) }
        assertTrue(sb.frames("mobile.settings.list").isEmpty())
    }

    @Test
    fun theLastCredentialEndingLeavesThePhoneUnpaired() {
        transport.connect(listOf(a), "en")
        val sa = online(0, "dev-a")
        sa.frame("""{"type":"mobile.revoked","deviceId":"dev-a"}""")
        await("revoked") { events.any { it is TransportEvent.Revoked } }
        assertEquals(TransportEvent.Revoked(null, "phone-a"), events.filterIsInstance<TransportEvent.Revoked>().single())
        assertTrue(sa.closed)
        assertFalse(transport.paired)
        // Nothing is reconnected, and work for the computer goes nowhere.
        val msgKey = dispatchTo("dev-a")
        await("offline") { events.contains(TransportEvent.Dispatch(msgKey, DispatchState.Offline)) }
        assertEquals(1, sockets.size)
        assertTrue(sa.frames("mobile.dispatch").isEmpty())
    }

    @Test
    fun onlyOneConnectionCarriesTheAccountTokenAndItMovesOffAnotherAccountsComputer() {
        val token = fakeToken()
        transport.accountToken = { token }
        transport.connect(listOf(a, b), "en")
        await("two sockets") { sockets.size == 2 }
        sockets.forEach { it.open() }
        await("hellos") { sockets.all { it.hello() != null } }
        assertEquals(token, sockets[0].hello()!!["accountToken"].str())
        assertNull(sockets[1].hello()!!["accountToken"])

        // a's computer is on another account: the token moves to b, and a says hello again without it.
        sockets[0].frame("""{"type":"mobile.ready","signedIn":true,"paired":true,"sameAccount":false}""")
        await("both reopened") { sockets.size == 4 }
        sockets.drop(2).forEach { it.open() }
        await("new hellos") { sockets.drop(2).all { it.hello() != null } }
        val byPhone = sockets.drop(2).associateBy { it.hello()!!["phoneId"].str() }
        assertNull(byPhone["phone-a"]!!.hello()!!["accountToken"])
        assertEquals(token, byPhone["phone-b"]!!.hello()!!["accountToken"].str())
        assertTrue(sockets[0].closed && sockets[1].closed)
        assertEquals(TransportEvent.WidgetCarrier("phone-b", listOf("phone-b"), otherAccountOnly = false), events.filterIsInstance<TransportEvent.WidgetCarrier>().last())

        // b's too: no credential is on the signed-in account.
        byPhone["phone-b"]!!.frame("""{"type":"mobile.ready","signedIn":true,"paired":true,"sameAccount":false}""")
        await("other account only") { events.filterIsInstance<TransportEvent.WidgetCarrier>().last().otherAccountOnly }
        assertNull(events.filterIsInstance<TransportEvent.WidgetCarrier>().last().phoneId)
    }

    @Test
    fun noTokenAppearsInTheEventsTheAppSees() {
        twoOnline()
        val text = events.joinToString()
        assertFalse(text.contains(a.token) || text.contains(b.token))
    }

    // Widgets across several pairings (plan app_c53e82, section 4; protocol.md "Which connection carries it").

    private val dir: File = Files.createTempDirectory("multi-widgets").toFile()
    private val exchange = X25519PrivateKeyParameters(testRandom).encoded

    /** The widget sync runs here one step at a time, as on the app's widgetIo. */
    private val io = Executors.newSingleThreadExecutor()
    private fun <T> onIo(block: () -> T): T = io.submit(block).get()
    private val control = WidgetSyncController(transport.widgets, WidgetTicker { _, _ -> {} })

    init {
        transport.widgets.subscribe { e -> io.execute { control.onEvent(e) } }
    }

    private fun widgetSync(phoneId: String, desktops: () -> List<PairedDesktop>, key: WidgetKeyRecord?) = AgentWidgetSync(
        AgentWidgetStore(dir),
        phoneId,
        desktops,
        phone::sign,
        loadKey = { key },
        saveKey = {},
        exchangeKey = { exchange },
        accountComputers = desktops,
    )

    private fun body(name: String) = fixture("valid", "$name.json").toString(Charsets.UTF_8)

    /** Widget and account frames the phone sent on [s]. */
    private fun widgetFrames(s: FakeSocket) = s.sent.mapNotNull(::parseFrame).filter {
        val type = it["type"].str() ?: ""
        type.startsWith("mobile.widget") || type.startsWith("mobile.account")
    }

    private fun readySame(same: Boolean) = """{"type":"mobile.ready","signedIn":true,"paired":true,"sameAccount":$same}"""
    private val readyNoToken = """{"type":"mobile.ready","signedIn":false,"paired":true}"""

    private fun lastCarrier() = events.filterIsInstance<TransportEvent.WidgetCarrier>().last()

    /** Signed in, paired with [credentials], every socket open and said hello. */
    private fun signedInWith(vararg credentials: Credential): String {
        val token = fakeToken()
        transport.accountToken = { token }
        transport.connect(credentials.toList(), "en")
        await("sockets") { sockets.size == credentials.size }
        sockets.forEach { it.open() }
        await("hellos") { sockets.all { it.hello() != null } }
        return token
    }

    private fun widgetSyncFrame(reqId: String) = buildJsonObject {
        put("type", "mobile.widgets.sync")
        put("reqId", reqId)
        put("cursor", 0)
    }

    @Test
    fun withTwoSameAccountPairingsWidgetFramesGoOutOnOneConnectionOnly() {
        val token = signedInWith(a, b)
        // Only the carrier sent the token, so only it learns sameAccount; the other is not yet known.
        sockets[0].frame(readySame(true))
        sockets[1].frame(readyNoToken)
        await("widgets ready") { transport.widgets.connected }
        // The carrier event that carries a's sameAccount comes right after the widgets turn ready.
        await("a on the account") { lastCarrier().sameAccount == listOf("phone-a") }
        assertEquals(TransportEvent.WidgetCarrier("phone-a", listOf("phone-a", "phone-b"), otherAccountOnly = false, sameAccount = listOf("phone-a")), lastCarrier())
        transport.widgets.send(widgetSyncFrame("r-1"))
        transport.widgets.send(buildJsonObject { put("type", "mobile.account.status"); put("reqId", "r-2") })
        await("sent on a") { widgetFrames(sockets[0]).size == 2 }
        assertTrue(widgetFrames(sockets[1]).isEmpty())
        assertEquals(token, sockets[0].hello()!!["accountToken"].str())
        assertNull(sockets[1].hello()!!["accountToken"])
        assertEquals(2, sockets.size)
    }

    @Test
    fun whenTheCarryingConnectionDropsAnotherTakesOverWithNoDuplicateAndNothingMissed() {
        val ca = FakeComputer("dev-a")
        val cb = FakeComputer("dev-b", ca.account).follow(ca)
        val desktops = { listOf(ca.desktop, cb.desktop) }
        onIo { control.start(widgetSync("phone-a", desktops, ca.record)) }
        val token = signedInWith(a, b)
        sockets[0].frame(readySame(true))
        sockets[1].frame(readyNoToken)
        await("sync on a") { sockets[0].frames("mobile.widgets.sync").isNotEmpty() }
        val first = sockets[0].frames("mobile.widgets.sync").single()
        assertEquals(0L, (first["cursor"] as JsonPrimitive).long)
        val w1 = ca.envelope("build-status", "def", 10, body("build-status"))
        sockets[0].frame(JsonObject(frame("mobile.widgets", 1, listOf(w1)) + ("reqId" to first["reqId"]!!)).toString())
        await("cursor 1") { onIo { control.sync!!.state.cursor } == 1L }

        // a drops: b, online, takes over and says hello again with the token.
        sockets[0].listener.onFailure(sockets[0], java.io.IOException("gone"), null)
        await("carrier b") { lastCarrier().phoneId == "phone-b" }
        await("b reopened") { sockets.size >= 3 }
        val nb = sockets[2]
        assertTrue(sockets[1].closed)
        // The app restarts the sync for the new carrier; what was kept is read from disk.
        onIo { control.start(widgetSync("phone-b", desktops, ca.record)) }

        // A late frame on the dropped connection is not taken.
        val w2 = cb.envelope("weekly-tokens", "def", 11, body("weekly-chart"))
        sockets[0].frame(frame("mobile.widgets.changed", 2, listOf(w2)).toString())
        assertEquals(1L, onIo { control.sync!!.state.cursor })

        nb.open()
        await("hello on b") { nb.hello() != null }
        assertEquals("phone-b", nb.hello()!!["phoneId"].str())
        assertEquals(token, nb.hello()!!["accountToken"].str())
        nb.frame(readySame(true))
        await("sync on b") { nb.frames("mobile.widgets.sync").isNotEmpty() }
        val again = nb.frames("mobile.widgets.sync").single()
        // Caught up from where a left off; w1 comes again and is not applied twice.
        assertEquals(1L, (again["cursor"] as JsonPrimitive).long)
        nb.frame(JsonObject(frame("mobile.widgets", 2, listOf(w1, w2)) + ("reqId" to again["reqId"]!!)).toString())
        await("cursor 2") { onIo { control.sync!!.state.cursor } == 2L }
        assertEquals(listOf("build-status", "weekly-tokens"), onIo { AgentWidgetStore(dir).held().map { it.id }.sorted() })
        assertEquals(10L, onIo { control.sync!!.state.revs.getValue("${w1["wid"]!!.str()}/def") })

        // a comes back without the token: one carrier only.
        await("a reconnects") { sockets.size >= 4 }
        val na = sockets[3]
        na.open()
        await("hello on a") { na.hello() != null }
        assertEquals("phone-a", na.hello()!!["phoneId"].str())
        assertNull(na.hello()!!["accountToken"])
        na.frame(readyNoToken)
        assertEquals("phone-b", lastCarrier().phoneId)
        assertEquals(1, sockets[0].frames("mobile.widgets.sync").size)
        assertTrue(widgetFrames(sockets[1]).isEmpty())
        assertTrue(widgetFrames(na).isEmpty())
    }

    @Test
    fun aConnectionWhoseComputerIsOnAnotherAccountSendsNoWidgetFrame() {
        signedInWith(a, b)
        sockets[0].frame(readySame(false))
        await("reopened") { sockets.size == 4 }
        sockets.drop(2).forEach { it.open() }
        await("new hellos") { sockets.drop(2).all { it.hello() != null } }
        val byPhone = sockets.drop(2).associateBy { it.hello()!!["phoneId"].str() }
        byPhone["phone-a"]!!.frame(readyNoToken)
        byPhone["phone-b"]!!.frame(readySame(true))
        await("widgets ready") { transport.widgets.connected }
        transport.widgets.send(widgetSyncFrame("r-1"))
        await("sent on b") { widgetFrames(byPhone["phone-b"]!!).isNotEmpty() }
        assertTrue(widgetFrames(sockets[0]).isEmpty() && widgetFrames(byPhone["phone-a"]!!).isEmpty())

        // b is on another account too: no connection carries widget frames.
        byPhone["phone-b"]!!.frame(readySame(false))
        await("other account only") { lastCarrier().otherAccountOnly }
        await("not ready") { !transport.widgets.connected }
        val before = sockets.sumOf { widgetFrames(it).size }
        transport.widgets.send(widgetSyncFrame("r-2"))
        transport.widgets.send(buildJsonObject { put("type", "mobile.account.status"); put("reqId", "r-3") })
        // Sent after the two above: once it arrives, they would have too.
        transport.ackReply("none")
        Thread.sleep(50)
        assertEquals(before, sockets.sumOf { widgetFrames(it).size })
    }

    @Test
    fun needingAnotherComputerEndsOnceTheNewComputersGrantIsTaken() {
        // Every credential is on another account: the app enters the state (4B, condition 3).
        signedInWith(a)
        sockets[0].frame(readySame(false))
        await("other account only") { lastCarrier().otherAccountOnly }
        assertNull(lastCarrier().phoneId)
        assertTrue(markNeedsAnotherComputer(dir))

        // A computer of the account is paired: its connection carries the widget sync.
        val cd = FakeComputer("dev-d")
        val d = Credential("phone-d", fakeToken(), listOf(cd.desktop))
        transport.connect(listOf(a, d), "en")
        await("carrier d") { lastCarrier().phoneId == "phone-d" }
        assertEquals(TransportEvent.WidgetCarrier("phone-d", listOf("phone-d"), otherAccountOnly = false), lastCarrier())
        val sync = widgetSync("phone-d", { listOf(cd.desktop) }, null)
        assertTrue(sync.needsAnotherComputer)
        onIo { control.start(sync) }
        // sockets: a, a again without the token, d.
        await("d's socket") { sockets.size == 3 }
        val sd = sockets[2]
        sd.open()
        await("hello on d") { sd.hello() != null }
        assertEquals("phone-d", sd.hello()!!["phoneId"].str())
        assertTrue(sd.hello()!!["accountToken"] != null)
        sd.frame(readySame(true))

        // K is asked of the new computer, on its own connection, and its grant ends the state.
        await("key request") { sd.frames("mobile.widgetKey.request").isNotEmpty() }
        val request = sd.frames("mobile.widgetKey.request").single()
        assertEquals("dev-d", request["deviceId"].str())
        sd.frame(cd.grant(request, "phone-d").toString())
        await("state cleared") { onIo { !sync.needsAnotherComputer } }
        assertEquals(cd.ke, onIo { sync.epoch })
        await("reset sync") { sd.frames("mobile.widgets.sync").any { (it["reset"] as? JsonPrimitive)?.content == "true" } }
        assertTrue(sockets.filter { it !== sd }.all { widgetFrames(it).isEmpty() })
    }

    @Test
    fun unpairingTheCarryingComputerHandsTheWidgetsToAnotherPairingThatTakesTheRotatedKey() {
        val ca = FakeComputer("dev-a")
        val cb = FakeComputer("dev-b", ca.account).follow(ca)
        var saved: WidgetKeyRecord? = ca.record
        fun sync(phoneId: String, desktops: List<PairedDesktop>) = AgentWidgetSync(
            AgentWidgetStore(dir),
            phoneId,
            { desktops },
            phone::sign,
            loadKey = { saved },
            saveKey = { saved = it },
            exchangeKey = { exchange },
            accountComputers = { desktops },
        )
        onIo { control.start(sync("phone-a", listOf(ca.desktop, cb.desktop))) }
        val token = signedInWith(a, b)
        sockets[0].frame(readySame(true))
        sockets[1].frame(readyNoToken)
        await("sync on a") { sockets[0].frames("mobile.widgets.sync").isNotEmpty() }
        val first = sockets[0].frames("mobile.widgets.sync").single()
        val w1 = ca.envelope("build-status", "def", 10, body("build-status"))
        sockets[0].frame(JsonObject(frame("mobile.widgets", 1, listOf(w1)) + ("reqId" to first["reqId"]!!)).toString())
        await("cursor 1") { onIo { control.sync!!.state.cursor } == 1L }

        // The user unpairs a, which carried the widgets: the app connects with b only.
        transport.connect(listOf(b), "en")
        await("carrier b") { lastCarrier().phoneId == "phone-b" }
        await("b reopened") { sockets.size >= 3 }
        val nb = sockets[2]
        assertTrue(sockets[0].closed && sockets[1].closed)
        // The app restarts the sync for the new carrier, with a no longer pinned.
        onIo { control.start(sync("phone-b", listOf(cb.desktop))) }
        nb.open()
        await("hello on b") { nb.hello() != null }
        assertEquals("phone-b", nb.hello()!!["phoneId"].str())
        assertEquals(token, nb.hello()!!["accountToken"].str())
        nb.frame(readySame(true))
        await("sync on b") { nb.frames("mobile.widgets.sync").isNotEmpty() }
        assertEquals(1L, (nb.frames("mobile.widgets.sync").first()["cursor"] as JsonPrimitive).long)

        // The computer rotates K; its grant for this phone comes on b's connection and is taken.
        ca.rotate()
        cb.follow(ca)
        nb.frame(ca.rotationGrant(toBase64Url(x25519Public(exchange)), "phone-b").toString())
        await("reset sync on b") { nb.frames("mobile.widgets.sync").any { (it["reset"] as? JsonPrimitive)?.content == "true" } }
        assertEquals(2L, onIo { control.sync!!.epoch })
        assertEquals(2L, saved!!.ke)
        val reset = nb.frames("mobile.widgets.sync").last { (it["reset"] as? JsonPrimitive)?.content == "true" }

        // The widgets keep updating under the new K, on b's connection only.
        val w2 = cb.envelope("build-status", "def", 11, body("build-status"))
        nb.frame(JsonObject(frame("mobile.widgets", 3, listOf(w2)) + ("reqId" to reset["reqId"]!!)).toString())
        await("cursor 3") { onIo { control.sync!!.state.cursor } == 3L }
        assertEquals(listOf("build-status"), onIo { AgentWidgetStore(dir).held().map { it.id } })
        val w3 = cb.envelope("weekly-tokens", "def", 12, body("weekly-chart"))
        nb.frame(frame("mobile.widgets.changed", 4, listOf(w3)).toString())
        await("cursor 4") { onIo { control.sync!!.state.cursor } == 4L }
        assertEquals(listOf("build-status", "weekly-tokens"), onIo { AgentWidgetStore(dir).held().map { it.id }.sorted() })
        assertTrue(widgetFrames(sockets[1]).isEmpty())
        assertEquals(1, sockets[0].frames("mobile.widgets.sync").size)
    }
}
