package dev.navide.mobile

import dev.navide.mobile.identity.PairedDesktop
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.ui.AgentWidgetsNotice
import dev.navide.mobile.ui.agentWidgetsShowEmpty
import dev.navide.mobile.ui.agentWidgetsShowUnknownComputerCard
import dev.navide.mobile.widgets.AgentWidgetStore
import dev.navide.mobile.widgets.AgentWidgetSync
import dev.navide.mobile.widgets.HomeWidgetFace
import dev.navide.mobile.widgets.PAIR_ANOTHER_ROUTE
import dev.navide.mobile.widgets.WIDGET_SYNC_STATE
import dev.navide.mobile.widgets.WidgetResyncStatus
import dev.navide.mobile.widgets.WidgetSyncState
import dev.navide.mobile.widgets.agentWidgetRoute
import dev.navide.mobile.widgets.appRoute
import dev.navide.mobile.widgets.homeWidgetFace
import dev.navide.mobile.widgets.unknownComputerCards
import java.io.File
import java.nio.file.Files
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import org.bouncycastle.crypto.params.X25519PrivateKeyParameters
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** A widget signed by a computer this phone has not paired with (protocol.md, U5): recorded, shown as a notice, cleared. */
class UnknownComputerWidgetTest {
    private val dir: File = Files.createTempDirectory("unknown-computer").toFile()

    @After
    fun tearDown() {
        dir.deleteRecursively()
    }

    private val phone = PhoneKeys(randomBytes(32))
    private val exchange = X25519PrivateKeyParameters(testRandom).encoded
    private val first = FakeComputer("dev-a")

    /** Other computers of the same account, on the same K. */
    private val added = FakeComputer("dev-d", first.account).follow(first)
    private val third = FakeComputer("dev-e", first.account).follow(first)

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

    private val weekly = fixture("valid", "weekly-chart.json").toString(Charsets.UTF_8)

    private fun writeState(s: WidgetSyncState) = File(dir, WIDGET_SYNC_STATE).writeText(Json.encodeToString(WidgetSyncState.serializer(), s))

    private fun status() = WidgetResyncStatus(dir, { 1L }, now = { 0L })

    @Test
    fun aWidgetFromAnUnknownComputerIsRecordedAndSurvivesARestart() {
        val s = sync { listOf(first.desktop) }
        s.start()
        s.handle(frame("mobile.widgets", 1, listOf(added.envelope("weekly-tokens", "def", 10, weekly))))
        assertTrue(s.store.held().isEmpty())
        assertEquals(mapOf("weekly-tokens" to "dev-d"), s.state.unknownWidgets)
        assertEquals(setOf("dev-d"), s.unknownComputers)
        // Its rev is not kept, and the cursor moves on.
        assertTrue(s.state.revs.isEmpty())
        assertEquals(1L, s.state.cursor)
        // Read back from the file, as after process death, and by the home-screen widget.
        assertEquals(mapOf("weekly-tokens" to "dev-d"), sync { listOf(first.desktop) }.state.unknownWidgets)
        assertEquals(mapOf("weekly-tokens" to "dev-d"), status().unknownWidgets)
    }

    @Test
    fun pairingTheComputerClearsItsEntriesAndTheResetSyncBringsTheWidget() {
        var desktops = listOf(first.desktop)
        val s = sync { desktops }
        s.start()
        val widget = added.envelope("weekly-tokens", "def", 10, weekly)
        val other = third.envelope("build-status", "def", 11, fixture("valid", "build-status.json").toString(Charsets.UTF_8))
        s.handle(frame("mobile.widgets", 1, listOf(widget, other)))
        assertEquals(mapOf("weekly-tokens" to "dev-d", "build-status" to "dev-e"), s.state.unknownWidgets)

        desktops = listOf(first.desktop, added.desktop)
        val reset = s.requestReset().single()
        // Every entry of the computer now pinned goes at once; the other computer's stays.
        assertEquals(mapOf("build-status" to "dev-e"), s.state.unknownWidgets)
        assertEquals(mapOf("build-status" to "dev-e"), status().unknownWidgets)

        s.handle(JsonObject(frame("mobile.widgets", 2, listOf(widget, other)) + ("reqId" to reset["reqId"]!!)))
        assertEquals(listOf("weekly-tokens"), s.store.held().map { it.id })
        assertEquals(mapOf("build-status" to "dev-e"), s.state.unknownWidgets)
    }

    @Test
    fun aRemovalOfTheWidgetClearsItsEntry() {
        val s = sync { listOf(first.desktop) }
        s.start()
        s.handle(frame("mobile.widgets", 1, listOf(added.envelope("weekly-tokens", "def", 10, weekly), third.envelope("build-status", "def", 10, fixture("valid", "build-status.json").toString(Charsets.UTF_8)))))
        assertEquals(setOf("weekly-tokens", "build-status"), s.state.unknownWidgets.keys)
        // Removed on a paired computer.
        s.handle(frame("mobile.widgets.changed", 2, listOf(first.envelope("weekly-tokens", "removed", 11, "{}"))))
        assertEquals(mapOf("build-status" to "dev-e"), s.state.unknownWidgets)
        // Removed by the unknown computer itself.
        s.handle(frame("mobile.widgets.changed", 3, listOf(third.envelope("build-status", "removed", 11, "{}"))))
        assertTrue(s.state.unknownWidgets.isEmpty())
        assertTrue(status().unknownWidgets.isEmpty())
    }

    @Test
    fun anUnknownComputerCannotPutTheNoticeOverAWidgetAPairedComputerSigned() {
        val s = sync { listOf(first.desktop) }
        s.start()
        s.handle(frame("mobile.widgets", 1, listOf(first.envelope("weekly-tokens", "def", 10, weekly))))
        assertEquals(listOf("weekly-tokens"), s.store.held().map { it.id })
        s.handle(frame("mobile.widgets.changed", 2, listOf(added.envelope("weekly-tokens", "def", 11, weekly))))
        assertTrue(s.state.unknownWidgets.isEmpty())
        assertEquals(listOf("weekly-tokens"), s.store.held().map { it.id })
    }

    @Test
    fun theWidgetsPageShowsOneCardForAllUnknownComputers() {
        assertEquals(0, unknownComputerCards(emptyMap()))
        assertEquals(1, unknownComputerCards(mapOf("weekly-tokens" to "dev-d", "build-status" to "dev-d")))
        assertEquals(2, unknownComputerCards(mapOf("weekly-tokens" to "dev-d", "build-status" to "dev-e")))
        assertFalse(agentWidgetsShowUnknownComputerCard(emptyList(), 0))
        // One card, for one computer or for two.
        assertTrue(agentWidgetsShowUnknownComputerCard(emptyList(), 1))
        assertTrue(agentWidgetsShowUnknownComputerCard(emptyList(), 2))
        // The "pair another computer" notice already says it.
        assertFalse(agentWidgetsShowUnknownComputerCard(listOf(AgentWidgetsNotice.NeedsAnotherComputer), 2))
    }

    @Test
    fun theEmptyLineIsLeftOutWhileOnlyUnknownComputerCardsShow() {
        assertTrue(agentWidgetsShowEmpty(0, emptyList(), 0))
        assertFalse(agentWidgetsShowEmpty(0, emptyList(), 1))
        // The two-argument form is unchanged.
        assertTrue(agentWidgetsShowEmpty(0, emptyList()))
    }

    @Test
    fun theHomeWidgetShowsTheNoticeOnlyForAPlacedWidgetInTheRecord() {
        val store = AgentWidgetStore(dir)
        store.place(7, "weekly-tokens")
        store.place(8, "build-status")
        writeState(WidgetSyncState(unknownWidgets = mapOf("weekly-tokens" to "dev-d")))
        assertEquals(HomeWidgetFace.UnknownComputer, homeWidgetFace(store, 7, status()))
        assertEquals(HomeWidgetFace.Placed(null), homeWidgetFace(store, 8, status()))
        // Nothing picked yet: the picker face, as before.
        assertEquals(HomeWidgetFace.Placed(null), homeWidgetFace(store, 9, status()))
        // Needing another computer still shows over it.
        writeState(WidgetSyncState(unknownWidgets = mapOf("weekly-tokens" to "dev-d"), needsAnotherComputer = true))
        assertEquals(HomeWidgetFace.NeedsAnotherComputer, homeWidgetFace(store, 7, status()))
        // Cleared: the widget's own face again.
        writeState(WidgetSyncState())
        assertEquals(HomeWidgetFace.Placed(null), homeWidgetFace(store, 7, status()))
    }

    @Test
    fun theNoticeLeadsToPairAnotherComputerInTheAppOnly() {
        assertEquals(PAIR_ANOTHER_ROUTE, appRoute(PAIR_ANOTHER_ROUTE))
        // An agent widget cannot lead there.
        assertNull(agentWidgetRoute(PAIR_ANOTHER_ROUTE))
    }
}
