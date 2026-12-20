package dev.navide.mobile.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.navide.mobile.R
import dev.navide.mobile.notifications.PaneEvent
import dev.navide.mobile.notifications.PaneEventKind
import dev.navide.mobile.push.notificationsNote
import java.text.DateFormat
import java.util.Date

@Composable
fun eventTitle(e: PaneEvent): String = stringResource(
    when (e.kind) {
        PaneEventKind.Done -> R.string.notifications_done
        PaneEventKind.Approval -> R.string.notifications_approval
        PaneEventKind.Question -> R.string.notifications_question
    },
    e.paneName,
)

@Composable
private fun eventColor(e: PaneEvent): Color = if (e.kind == PaneEventKind.Done) colors.idle else colors.attention

@Composable
private fun EventRow(event: PaneEvent, meta: String, onClick: () -> Unit, modifier: Modifier = Modifier) {
    val c = colors
    Row(
        modifier
            .fillMaxWidth()
            .card(c)
            .clickable(role = Role.Button, onClick = onClick)
            .height(IntrinsicSize.Min)
            .padding(14.dp),
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Box(Modifier.width(4.dp).fillMaxHeight().background(eventColor(event), RoundedCornerShape(2.dp)))
        Column(Modifier.weight(1f)) {
            Text(eventTitle(event), fontSize = 15.sp, fontWeight = FontWeight.SemiBold, color = c.text)
            Text(meta, fontSize = 13.sp, color = c.muted, modifier = Modifier.padding(top = 2.dp))
        }
    }
}

@Composable
private fun where(e: PaneEvent): String = stringResource(R.string.notifications_where, e.workspace, e.deviceName)

@Composable
fun NotificationsScreen(events: List<PaneEvent>, pushUsable: Boolean, onOpen: (String) -> Unit) {
    val c = colors
    val locale = LocalConfiguration.current.locales[0]
    val time = DateFormat.getTimeInstance(DateFormat.MEDIUM, locale)
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        item { Text(stringResource(notificationsNote(pushUsable)), fontSize = 13.sp, color = c.muted, modifier = Modifier.padding(bottom = 4.dp)) }
        if (events.isEmpty()) {
            item {
                Text(
                    stringResource(R.string.notifications_empty),
                    color = c.muted,
                    fontSize = 15.sp,
                    textAlign = TextAlign.Center,
                    modifier = Modifier.fillMaxWidth().padding(top = 48.dp),
                )
            }
        }
        items(events, key = { it.id }) { e ->
            EventRow(e, "${where(e)} · ${time.format(Date(e.at))}", { onOpen(e.paneKey) })
        }
    }
}

/** A short banner at the top while the app is open. */
@Composable
fun EventBanner(event: PaneEvent, onClick: () -> Unit) {
    EventRow(
        event,
        where(event),
        onClick,
        Modifier.padding(horizontal = 12.dp, vertical = 8.dp).shadow(8.dp, CardShape),
    )
}
