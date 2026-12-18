package dev.navide.mobile

import androidx.compose.runtime.snapshots.Snapshot
import dev.navide.mobile.widgets.AgentWidgetStore
import dev.navide.mobile.widgets.HomeWidgetFace
import dev.navide.mobile.widgets.WIDGET_SYNC_STATE
import dev.navide.mobile.widgets.WidgetResyncStatus
import dev.navide.mobile.widgets.WidgetSyncState
import dev.navide.mobile.widgets.homeWidgetFace
import dev.navide.mobile.widgets.requestWidgetRedraw
import java.io.File
import java.nio.file.Files
import kotlinx.serialization.json.Json
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * A home-screen widget already on the launcher keeps one composition alive and
 * only draws again when something it read changes. Its face comes from the
 * sync state file, so a redraw request has to change something the face read.
 */
class WidgetRedrawTest {
    private val dir: File = Files.createTempDirectory("widget-redraw").toFile()

    @After
    fun tearDown() {
        dir.deleteRecursively()
    }

    private fun writeState(s: WidgetSyncState) = File(dir, WIDGET_SYNC_STATE).writeText(Json.encodeToString(WidgetSyncState.serializer(), s))

    /** Held K at epoch 1; a newer epoch seen long ago, so the resync notice is due when one is recorded. */
    private fun status() = WidgetResyncStatus(dir, { 1L }, now = { Long.MAX_VALUE / 2 })

    /** The face, and the state objects read working it out, as a live widget composition would track them. */
    private fun draw(store: AgentWidgetStore): Pair<HomeWidgetFace, Set<Any>> {
        val reads = mutableSetOf<Any>()
        val snapshot = Snapshot.takeSnapshot { reads += it }
        try {
            return snapshot.enter { homeWidgetFace(store, 7, status()) } to reads
        } finally {
            snapshot.dispose()
        }
    }

    /** The state objects a redraw request changes, as the widget's recomposer hears of them. */
    private fun redraw(): Set<Any> {
        val changed = mutableSetOf<Any>()
        val handle = Snapshot.registerApplyObserver { objects, _ -> changed.addAll(objects) }
        try {
            requestWidgetRedraw()
            Snapshot.sendApplyNotifications()
        } finally {
            handle.dispose()
        }
        return changed
    }

    private fun assertRedrawsOnChange(on: WidgetSyncState, shown: HomeWidgetFace) {
        val store = AgentWidgetStore(dir)
        store.place(7, "build-status")
        writeState(on)
        val (before, reads) = draw(store)
        assertEquals(shown, before)
        writeState(WidgetSyncState())
        assertTrue("a redraw request must reach the widget already drawn with $shown", redraw().any { it in reads })
        assertEquals(HomeWidgetFace.Placed(null), draw(store).first)
    }

    @Test
    fun aPlacedWidgetRedrawsWhenNeedsAnotherComputerTurnsOff() =
        assertRedrawsOnChange(WidgetSyncState(needsAnotherComputer = true), HomeWidgetFace.NeedsAnotherComputer)

    @Test
    fun aPlacedWidgetRedrawsWhenNeedsResyncTurnsOff() =
        assertRedrawsOnChange(WidgetSyncState(newerKe = 2, newerKeSeenAt = 0), HomeWidgetFace.Resync)
}
