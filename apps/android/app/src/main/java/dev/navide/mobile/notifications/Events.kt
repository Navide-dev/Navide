package dev.navide.mobile.notifications

import dev.navide.mobile.model.AwaitingKind
import dev.navide.mobile.model.DesktopRoster
import dev.navide.mobile.model.PaneState
import dev.navide.mobile.model.paneKey
import dev.navide.mobile.model.paneState

enum class PaneEventKind { Done, Approval, Question }

data class PaneEvent(
    val id: String,
    /** The pane it is about, to open it from the notification. */
    val paneKey: String,
    val kind: PaneEventKind,
    val deviceName: String,
    val paneName: String,
    val workspace: String,
    val at: Long,
)

/**
 * Turns two consecutive roster snapshots into in-app notifications:
 * a pane that went from busy to idle finished its turn, and a pane that
 * started waiting on the user needs an approval or an answer. The first
 * snapshot after connecting produces nothing, so reconnecting never replays
 * old events.
 */
fun diffRosters(prev: List<DesktopRoster>?, next: List<DesktopRoster>, now: Long = System.currentTimeMillis()): List<PaneEvent> {
    if (prev == null) return emptyList()
    val before = HashMap<String, PaneState>()
    for (d in prev) for (p in d.panes) before[paneKey(d.deviceId, p)] = paneState(p)

    val events = mutableListOf<PaneEvent>()
    for (d in next) {
        for (p in d.panes) {
            val key = paneKey(d.deviceId, p)
            val was = before[key] ?: continue
            val state = paneState(p)
            val kind = when {
                state == PaneState.Attention && was != PaneState.Attention ->
                    if (p.awaitingKind == AwaitingKind.Question) PaneEventKind.Question else PaneEventKind.Approval
                was == PaneState.Busy && state == PaneState.Idle -> PaneEventKind.Done
                else -> null
            } ?: continue
            events += PaneEvent(
                id = "$key\u0000$now\u0000${kind.name.lowercase()}",
                paneKey = key,
                kind = kind,
                deviceName = d.deviceName,
                paneName = p.name,
                workspace = p.workspace,
                at = now,
            )
        }
    }
    return events
}
