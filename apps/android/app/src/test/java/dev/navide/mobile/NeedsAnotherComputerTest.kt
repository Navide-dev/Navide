package dev.navide.mobile

import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.ui.AgentWidgetsNotice
import dev.navide.mobile.ui.agentWidgetsNotice
import dev.navide.mobile.ui.showsEmptyNote
import dev.navide.mobile.widgets.AgentWidgetStore
import dev.navide.mobile.widgets.AgentWidgetSync
import dev.navide.mobile.widgets.HomeWidgetFace
import dev.navide.mobile.widgets.WIDGET_SYNC_STATE
import dev.navide.mobile.widgets.WidgetRelay
import dev.navide.mobile.widgets.WidgetRelayEvent
import dev.navide.mobile.widgets.WidgetResyncStatus
import dev.navide.mobile.widgets.WidgetSyncController
import dev.navide.mobile.widgets.WidgetSyncProblem
import dev.navide.mobile.widgets.WidgetSyncState
import dev.navide.mobile.widgets.WidgetTicker
import dev.navide.mobile.widgets.homeWidgetFace
import java.io.File
import java.nio.file.Files
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** "Needs to pair another computer": the notice on the Agent widgets page and on the home screen. */
class NeedsAnotherComputerTest {
    private val dir: File = Files.createTempDirectory("needs-another").toFile()

    @After
    fun tearDown() {
        dir.deleteRecursively()
    }

    private fun writeState(s: WidgetSyncState) = File(dir, WIDGET_SYNC_STATE).writeText(Json.encodeToString(WidgetSyncState.serializer(), s))

    /** Held K at epoch 1; a newer epoch seen long ago, so the resync notice is due. */
    private fun status() = WidgetResyncStatus(dir, { 1L }, now = { Long.MAX_VALUE / 2 })

    @Test
    fun thePageShowsTheCardForNeedsAnotherComputerOverTheResyncCard() {
        assertNull(agentWidgetsNotice(needsResync = false, needsAnotherComputer = false))
        assertEquals(AgentWidgetsNotice.Resync, agentWidgetsNotice(needsResync = true, needsAnotherComputer = false))
        assertEquals(AgentWidgetsNotice.NeedsAnotherComputer, agentWidgetsNotice(needsResync = false, needsAnotherComputer = true))
        assertEquals(AgentWidgetsNotice.NeedsAnotherComputer, agentWidgetsNotice(needsResync = true, needsAnotherComputer = true))
    }

    @Test
    fun theEmptyNoteIsLeftOutOnlyUnderTheNeedsAnotherComputerCard() {
        assertFalse(showsEmptyNote(AgentWidgetsNotice.NeedsAnotherComputer))
        assertTrue(showsEmptyNote(AgentWidgetsNotice.Resync))
        assertTrue(showsEmptyNote(null))
        assertFalse(showsEmptyNote(agentWidgetsNotice(needsResync = true, needsAnotherComputer = true)))
    }

    @Test
    fun theHomeWidgetShowsTheNoticeInPlaceOfTheContent() {
        val store = AgentWidgetStore(dir)
        store.place(7, "build-status")
        writeState(WidgetSyncState())
        assertEquals(HomeWidgetFace.Placed(null), homeWidgetFace(store, 7, status()))
        writeState(WidgetSyncState(needsAnotherComputer = true))
        assertTrue(status().needsAnotherComputer)
        assertEquals(HomeWidgetFace.NeedsAnotherComputer, homeWidgetFace(store, 7, status()))
        // Also on a widget nothing was picked for yet, and over the resync notice.
        assertEquals(HomeWidgetFace.NeedsAnotherComputer, homeWidgetFace(store, 8, status()))
        writeState(WidgetSyncState(newerKe = 2, newerKeSeenAt = 0, needsAnotherComputer = true))
        assertTrue(status().needsResync)
        assertEquals(HomeWidgetFace.NeedsAnotherComputer, homeWidgetFace(store, 7, status()))
        writeState(WidgetSyncState(newerKe = 2, newerKeSeenAt = 0))
        assertEquals(HomeWidgetFace.Resync, homeWidgetFace(store, 7, status()))
        // Nothing saved, or unreadable: no notice.
        File(dir, WIDGET_SYNC_STATE).writeText("{not json")
        assertFalse(status().needsAnotherComputer)
    }

    @Test
    fun theDebugSwitchSetsTheStateTheScreensRead() {
        val relay = object : WidgetRelay {
            override val connected = false
            override fun send(frame: JsonObject) {}
            override fun subscribe(listener: (WidgetRelayEvent) -> Unit): () -> Unit = {}
        }
        var changed = 0
        val control = WidgetSyncController(relay, WidgetTicker { _, _ -> {} }, onChanged = { changed++ })
        val phone = PhoneKeys(randomBytes(32))
        control.start(
            AgentWidgetSync(AgentWidgetStore(dir), "phone-1", { emptyList() }, phone::sign, { null }, {}, { randomBytes(32) }),
        )
        assertFalse(WidgetSyncProblem.NeedsAnotherComputer in control.status.problems)
        control.debugNeedsAnotherComputer(true)
        assertTrue(WidgetSyncProblem.NeedsAnotherComputer in control.status.problems)
        assertTrue(WidgetResyncStatus(dir, { null }).needsAnotherComputer)
        assertTrue(changed > 0)
        control.debugNeedsAnotherComputer(false)
        assertFalse(WidgetSyncProblem.NeedsAnotherComputer in control.status.problems)
        assertFalse(WidgetResyncStatus(dir, { null }).needsAnotherComputer)
    }
}
