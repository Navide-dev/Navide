package dev.navide.mobile.widgets

import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.snapshots.Snapshot
import java.io.File
import kotlinx.serialization.json.Json

/** The file [AgentWidgetSync] keeps its state in, in the store's directory. */
const val WIDGET_SYNC_STATE = "sync.state"

/**
 * When the widgets need to sync again if no grant arrives first: 24 hours
 * after a newer epoch was recorded, while this phone holds K at [heldKe] (null
 * without K). Null when nothing is pending.
 */
fun widgetResyncDueAt(state: WidgetSyncState, heldKe: Long?): Long? {
    val ke = state.newerKe ?: return null
    val at = state.newerKeSeenAt ?: return null
    return if (heldKe != null && ke > heldKe) at + WIDGET_RESYNC_AFTER_MS else null
}

/**
 * Reads, and never writes, whether the widgets need to sync again from the
 * state [AgentWidgetSync] saved, for the home-screen widget and the Agent
 * widgets page, which run without the sync. [heldKe] is the epoch of the K
 * this phone holds, null without one; asked only when an epoch is pending.
 */
class WidgetResyncStatus(
    private val directory: File,
    private val heldKe: () -> Long?,
    private val now: () -> Long = System::currentTimeMillis,
) {
    private val json = Json { ignoreUnknownKeys = true }

    /** As [AgentWidgetSync.resyncDueAt]. */
    private fun state(): WidgetSyncState? =
        runCatching { json.decodeFromString(WidgetSyncState.serializer(), File(directory, WIDGET_SYNC_STATE).readText()) }.getOrNull()

    fun dueAt(): Long? {
        val state = state()
        if (state?.newerKe == null) return null
        return widgetResyncDueAt(state, heldKe())
    }

    /** As [AgentWidgetSync.needsResync]. */
    val needsResync: Boolean get() = dueAt()?.let { now() >= it } == true

    /** As [AgentWidgetSync.needsAnotherComputer]. */
    val needsAnotherComputer: Boolean get() = state()?.needsAnotherComputer == true

    /** As [WidgetSyncState.unknownWidgets]: by widget id, the computer this phone has not paired with that signed it. */
    val unknownWidgets: Map<String, String> get() = state()?.unknownWidgets.orEmpty()
}

/** How many computers not paired yet signed widgets, however many widgets each signed (the Agent widgets page shows one card for all). */
fun unknownComputerCards(unknownWidgets: Map<String, String>): Int = unknownWidgets.values.toSet().size

/**
 * Enters "needs to pair another computer" while no sync runs (the last
 * credential ended, or none is on the signed-in account): the store is
 * emptied and the saved state keeps only the highest revs and the flag. Returns whether the flag
 * was newly set.
 */
fun markNeedsAnotherComputer(directory: File): Boolean {
    val json = Json { ignoreUnknownKeys = true }
    val file = File(directory, WIDGET_SYNC_STATE)
    val old = runCatching { json.decodeFromString(WidgetSyncState.serializer(), file.readText()) }.getOrNull()
    // Every envelope and value goes; the placements, the highest revs and the notice's flag stay.
    AgentWidgetStore(directory).clear()
    directory.mkdirs()
    file.writeText(json.encodeToString(WidgetSyncState.serializer(), WidgetSyncState(revs = old?.revs.orEmpty(), needsAnotherComputer = true)))
    return old?.needsAnotherComputer != true
}

/** What a home-screen agent widget shows. */
sealed interface HomeWidgetFace {
    /** The widgets need to sync again: a notice in place of the content. */
    data object Resync : HomeWidgetFace

    /** This phone needs to pair another computer: a notice in place of the content. Shown over [Resync]. */
    data object NeedsAnotherComputer : HomeWidgetFace

    /** The widget placed in it was signed by a computer this phone has not paired with: a notice in place of the content. */
    data object UnknownComputer : HomeWidgetFace

    /** The widget placed in it; null before one was picked. */
    data class Placed(val parse: AgentWidgetParse?) : HomeWidgetFace
}

/**
 * Bumped by [requestWidgetRedraw]. A home-screen widget keeps its composition
 * alive and an update alone does not recompose it, while its face is read from
 * files; [homeWidgetFace] reads this so a redraw request recomposes it.
 */
private val widgetRedraws = mutableLongStateOf(0L)

/** The store or the sync state changed: widgets already drawn work out their face again. */
fun requestWidgetRedraw() {
    Snapshot.withMutableSnapshot { widgetRedraws.longValue++ }
}

fun homeWidgetFace(store: AgentWidgetStore, appWidgetId: Int, resync: WidgetResyncStatus): HomeWidgetFace {
    widgetRedraws.longValue
    return when {
        resync.needsAnotherComputer -> HomeWidgetFace.NeedsAnotherComputer
        resync.needsResync -> HomeWidgetFace.Resync
        else -> {
            val id = store.placements()[appWidgetId]
            if (id != null && id in resync.unknownWidgets) HomeWidgetFace.UnknownComputer else HomeWidgetFace.Placed(id?.let(store::load))
        }
    }
}

/**
 * When to wake the home-screen widgets next: the next timeline entry, or the
 * moment they need to sync again if that is still ahead. Null for neither.
 */
fun nextWidgetWakeAt(timelineAt: Long?, resyncDueAt: Long?, now: Long): Long? =
    listOfNotNull(timelineAt, resyncDueAt?.takeIf { it > now }).minOrNull()

/** The Agent widgets page: where the resync notice leads. In the app only; agent widgets cannot lead there. */
const val AGENT_WIDGETS_ROUTE = "navide://widgets"

/** Pair another computer: where the notice for a widget from a computer not paired yet leads. In the app only, as [AGENT_WIDGETS_ROUTE]. */
const val PAIR_ANOTHER_ROUTE = "navide://pair-another"

/** A route the app opens: one a widget may lead to, [AGENT_WIDGETS_ROUTE] or [PAIR_ANOTHER_ROUTE]. */
fun appRoute(text: String): String? = agentWidgetRoute(text) ?: text.takeIf { it == AGENT_WIDGETS_ROUTE || it == PAIR_ANOTHER_ROUTE }
