package dev.navide.mobile

import dev.navide.mobile.connection.CarrierCandidate
import dev.navide.mobile.connection.ConnectionState
import dev.navide.mobile.connection.ConnectionState.Connecting
import dev.navide.mobile.connection.ConnectionState.Offline
import dev.navide.mobile.connection.ConnectionState.Online
import dev.navide.mobile.connection.ConnectionState.Reconnecting
import dev.navide.mobile.connection.pickWidgetCarrier
import dev.navide.mobile.identity.PairedDesktop
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.widgets.AgentWidgetStore
import dev.navide.mobile.widgets.AgentWidgetSync
import java.io.File
import java.nio.file.Files
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import org.bouncycastle.crypto.params.X25519PrivateKeyParameters
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Which connection carries the widget sync, and the sync after a computer of the account is paired (plan app_c53e82, section 4). */
class WidgetCarrierTest {
    private fun c(phoneId: String, same: Boolean?, state: ConnectionState) = CarrierCandidate(phoneId, same, state)

    @Test
    fun theFirstCandidateCarriesItBeforeAnyConnectionIsUp() {
        assertEquals("a", pickWidgetCarrier(listOf(c("a", null, Offline), c("b", null, Offline)), null))
    }

    @Test
    fun aComputerOnAnotherAccountNeverCarriesIt() {
        assertEquals("b", pickWidgetCarrier(listOf(c("a", false, Online), c("b", null, Offline)), "a"))
        assertNull(pickWidgetCarrier(listOf(c("a", false, Online), c("b", false, Online)), "a"))
        assertNull(pickWidgetCarrier(emptyList(), null))
    }

    @Test
    fun theCarrierKeepsItWhileUpEvenWhenAnEarlierOneIsOnline() {
        assertEquals("b", pickWidgetCarrier(listOf(c("a", true, Online), c("b", true, Online)), "b"))
        assertEquals("b", pickWidgetCarrier(listOf(c("a", true, Online), c("b", true, Connecting)), "b"))
    }

    @Test
    fun aCarrierThatDroppedHandsOverToTheFirstOnlineCandidate() {
        val connections = listOf(c("a", true, Reconnecting), c("b", null, Connecting), c("c", null, Online), c("d", false, Online))
        assertEquals("c", pickWidgetCarrier(connections, "a"))
    }

    @Test
    fun withNoneOnlineAConnectingCandidateTakesOverElseTheCarrierStays() {
        assertEquals("b", pickWidgetCarrier(listOf(c("a", true, Reconnecting), c("b", null, Connecting)), "a"))
        assertEquals("b", pickWidgetCarrier(listOf(c("a", true, Reconnecting), c("b", null, Reconnecting)), "b"))
        assertEquals("a", pickWidgetCarrier(listOf(c("a", true, Reconnecting), c("b", null, Offline)), "gone"))
    }

    private val dir: File = Files.createTempDirectory("widget-carrier").toFile()

    @After
    fun tearDown() {
        dir.deleteRecursively()
    }

    private val phone = PhoneKeys(randomBytes(32))
    private val exchange = X25519PrivateKeyParameters(testRandom).encoded
    private val first = FakeComputer("dev-a")

    /** Another computer of the same account, on the same K. */
    private val added = FakeComputer("dev-d", first.account).follow(first)

    private fun sync(desktops: () -> List<PairedDesktop>) = AgentWidgetSync(
        AgentWidgetStore(dir),
        "phone-a",
        desktops,
        phone::sign,
        loadKey = { first.record },
        saveKey = {},
        exchangeKey = { exchange },
        accountComputers = desktops,
    )

    private fun JsonObject.isReset() = (this["reset"] as? JsonPrimitive)?.booleanOrNull == true

    @Test
    fun aWidgetTheNewComputerSignedAppearsAfterItIsPairedThroughAResetSync() {
        var desktops = listOf(first.desktop)
        val s = sync { desktops }
        s.start()
        val widget = added.envelope("weekly-tokens", "def", 10, fixture("valid", "weekly-chart.json").toString(Charsets.UTF_8))
        // Before it is paired its widget is skipped, but the cursor moves past it.
        s.handle(frame("mobile.widgets", 1, listOf(widget)))
        assertTrue(s.store.held().isEmpty())
        assertEquals(setOf("dev-d"), s.unknownComputers)
        assertEquals(1L, s.state.cursor)

        // Paired: one sync from 0 with reset:true, kept across a reconnect until answered.
        desktops = listOf(first.desktop, added.desktop)
        val reset = s.requestReset().single()
        assertEquals("mobile.widgets.sync", reset["type"]!!.let { (it as JsonPrimitive).content })
        assertEquals(0L, reset.l("cursor"))
        assertTrue(reset.isReset())
        val reconnected = sync { desktops }
        val again = reconnected.start().single()
        assertTrue(again.isReset())

        reconnected.handle(JsonObject(frame("mobile.widgets", 1, listOf(widget)) + ("reqId" to again["reqId"]!!)))
        assertEquals(listOf("weekly-tokens"), reconnected.store.held().map { it.id })
        assertEquals(1L, reconnected.state.cursor)
        assertTrue(!reconnected.state.resetPending)
    }

    @Test
    fun noResetWithoutK() {
        val s = AgentWidgetSync(AgentWidgetStore(dir), "phone-a", { listOf(first.desktop) }, phone::sign, { null }, {}, { exchange }, accountComputers = { listOf(first.desktop) })
        assertTrue(s.requestReset().isEmpty())
        assertTrue(!s.state.resetPending)
    }
}
