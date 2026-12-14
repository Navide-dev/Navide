package dev.navide.mobile.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.navide.mobile.R
import dev.navide.mobile.connection.ConnectionState
import dev.navide.mobile.i18n.StatusLabels
import dev.navide.mobile.model.PaneSummary
import dev.navide.mobile.model.paneState

/** One pane: who it is and what it is doing. Dispatch and prompts are added on this screen next. */
@Composable
fun PaneScreen(
    pane: PaneSummary?,
    deviceName: String,
    connection: ConnectionState,
    labels: StatusLabels,
    onBack: () -> Unit,
) {
    val c = colors
    Column(Modifier.fillMaxSize()) {
        Row(Modifier.fillMaxWidth().background(c.card).padding(end = 16.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onBack) {
                Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = null, tint = c.accent)
            }
            Column(Modifier.weight(1f).padding(vertical = 10.dp)) {
                Text(pane?.name ?: "", fontSize = 17.sp, fontWeight = FontWeight.SemiBold, color = c.text, maxLines = 1, overflow = TextOverflow.Ellipsis)
                if (pane != null) {
                    Text(
                        listOf(deviceName, pane.workspace).filter { it.isNotEmpty() }.joinToString(" · "),
                        fontSize = 13.sp,
                        color = c.muted,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
            }
        }
        HorizontalDivider(color = c.border)
        ConnectionBanner(connection)
        if (pane == null) {
            Text(stringResource(R.string.pane_closed), color = c.muted, fontSize = 15.sp, modifier = Modifier.padding(16.dp))
            return@Column
        }
        val state = paneState(pane)
        Row(
            Modifier.padding(16.dp).fillMaxWidth().card(c).padding(14.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Box(Modifier.size(10.dp).background(c.state(state), CircleShape))
            Column(Modifier.weight(1f)) {
                Text(stateLabel(state), fontSize = 16.sp, fontWeight = FontWeight.SemiBold, color = c.state(state))
                Text(
                    (if (pane.agentKey.isNotEmpty()) "${pane.agentKey} · " else "") + paneDetail(pane, labels),
                    fontSize = 13.sp,
                    color = c.muted,
                )
            }
        }
    }
}
