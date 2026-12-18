package dev.navide.mobile

import dev.navide.mobile.connection.ConnectionState
import dev.navide.mobile.connection.DispatchRequest
import dev.navide.mobile.connection.ServerTransport
import dev.navide.mobile.connection.TransportEvent
import dev.navide.mobile.connection.parseFrame
import dev.navide.mobile.dispatch.DispatchFields
import dev.navide.mobile.dispatch.DispatchMode
import dev.navide.mobile.dispatch.dispatchMessage
import dev.navide.mobile.identity.Credential
import dev.navide.mobile.identity.PairedDesktop
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.identity.verify
import dev.navide.mobile.model.str
import java.util.UUID
import java.util.concurrent.CopyOnWriteArrayList
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.long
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
    fun tearDown() = transport.disconnect()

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
    fun aRevokedNamingAComputerEndsOnlyItsCredential() {
        val (sa, sb) = twoOnline()
        sb.frame("""{"type":"mobile.revoked","deviceId":"dev-b"}""")
        assertOnlyBEnded(sa, sb, "dev-b")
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
}
