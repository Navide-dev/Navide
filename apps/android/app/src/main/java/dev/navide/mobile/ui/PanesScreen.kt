package dev.navide.mobile.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.navide.mobile.R
import dev.navide.mobile.connection.ConnectionState
import dev.navide.mobile.i18n.StatusLabels
import dev.navide.mobile.model.AwaitingKind
import dev.navide.mobile.model.DesktopRoster
import dev.navide.mobile.model.PaneState
import dev.navide.mobile.model.PaneSummary
import dev.navide.mobile.model.paneKey
import dev.navide.mobile.model.paneState

data class PaneItem(val key: String, val deviceId: String, val pane: PaneSummary)
data class PaneSection(val title: String, val items: List<PaneItem>)

/** Panes grouped by computer and workspace; the ones waiting on you first. */
fun paneSections(roster: List<DesktopRoster>): List<PaneSection> = roster.flatMap { d ->
    d.panes.groupBy { it.workspace }.map { (workspace, panes) ->
        PaneSection(
            title = if (roster.size > 1) "${d.deviceName} · $workspace" else workspace,
            items = panes.sortedByDescending { paneState(it) == PaneState.Attention }.map { PaneItem(paneKey(d.deviceId, it), d.deviceId, it) },
        )
    }
}

@Composable
fun stateLabel(state: PaneState): String = stringResource(
    when (state) {
        PaneState.Busy -> R.string.panes_state_busy
        PaneState.Attention -> R.string.panes_state_attention
        PaneState.Idle -> R.string.panes_state_idle
        PaneState.Offline -> R.string.panes_state_offline
    },
)

/** "Needs your approval" / "Has a question for you" while waiting, else the desktop's status word. */
@Composable
fun paneDetail(pane: PaneSummary, labels: StatusLabels): String =
    if (paneState(pane) == PaneState.Attention) {
        stringResource(if (pane.awaitingKind == AwaitingKind.Question) R.string.panes_hasQuestion else R.string.panes_needsApproval)
    } else {
        labels.label(pane.status, LocalConfiguration.current.locales[0])
    }

@Composable
fun PanesScreen(
    roster: List<DesktopRoster>,
    connection: ConnectionState,
    labels: StatusLabels,
    /** Computers whose Navide is too old: a card each at the top; their panes still open. */
    tooOld: Set<String> = emptySet(),
    onOpen: (String) -> Unit,
) {
    val c = colors
    val sections = paneSections(roster)
    Column(Modifier.fillMaxSize()) {
        ConnectionBanner(connection)
        LazyColumn(
            Modifier.fillMaxSize(),
            contentPadding = PaddingValues(16.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            for (d in roster.filter { it.deviceId in tooOld }) {
                item(key = "tooOld:${d.deviceId}") { DesktopTooOldCard(d.deviceName) }
            }
            if (sections.isEmpty() && connection == ConnectionState.Online) {
                item {
                    Text(
                        stringResource(R.string.panes_empty),
                        color = c.muted,
                        fontSize = 15.sp,
                        textAlign = TextAlign.Center,
                        modifier = Modifier.fillMaxWidth().padding(top = 48.dp),
                    )
                }
            }
            for (section in sections) {
                item(key = "section:${section.title}") {
                    Text(
                        section.title.uppercase(),
                        fontSize = 13.sp,
                        fontWeight = FontWeight.SemiBold,
                        color = c.muted,
                        modifier = Modifier.padding(top = 12.dp, bottom = 4.dp),
                    )
                }
                items(section.items, key = { it.key }) { item -> PaneRow(item.pane, labels) { onOpen(item.key) } }
            }
        }
    }
}

@Composable
private fun PaneRow(pane: PaneSummary, labels: StatusLabels, onClick: () -> Unit) {
    val c = colors
    val state = paneState(pane)
    val color = c.state(state)
    val detail = paneDetail(pane, labels)
    val label = stateLabel(state)
    val border = if (state == PaneState.Attention) BorderStroke(2.dp, color) else BorderStroke(1.dp, c.border)
    Row(
        Modifier
            .fillMaxWidth()
            .card(c, border)
            .clickable(role = Role.Button, onClick = onClick)
            .semantics(mergeDescendants = true) { contentDescription = "${pane.name}, $label, $detail" }
            .padding(14.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Box(Modifier.size(10.dp).background(color, CircleShape))
        Column(Modifier.weight(1f)) {
            Text(pane.name, fontSize = 16.sp, fontWeight = FontWeight.SemiBold, color = c.text, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Spacer(Modifier.height(2.dp))
            Text(
                (if (pane.agentKey.isNotEmpty()) "${pane.agentKey} · " else "") + detail,
                fontSize = 13.sp,
                color = c.muted,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
        }
        Text(label, fontSize = 13.sp, fontWeight = FontWeight.SemiBold, color = color)
    }
}

@Composable
fun ConnectionBanner(state: ConnectionState) {
    if (state == ConnectionState.Online) return
    val c = colors
    Column(Modifier.fillMaxWidth().background(c.card)) {
        Text(
            stringResource(
                when (state) {
                    ConnectionState.Connecting -> R.string.connection_connecting
                    ConnectionState.Reconnecting -> R.string.connection_reconnecting
                    else -> R.string.connection_offline
                },
            ),
            color = c.muted,
            textAlign = TextAlign.Center,
            modifier = Modifier.fillMaxWidth().padding(vertical = 8.dp),
        )
        HorizontalDivider(color = c.border)
    }
}
