package dev.navide.mobile.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.navide.mobile.AnswerStatus
import dev.navide.mobile.R
import dev.navide.mobile.SentMessage
import dev.navide.mobile.connection.ConnectionState
import dev.navide.mobile.connection.DispatchState
import dev.navide.mobile.connection.E2E_KEY_CHANGED
import dev.navide.mobile.connection.E2E_UNAVAILABLE
import dev.navide.mobile.dispatch.AnswerChoice
import dev.navide.mobile.dispatch.DispatchMode
import dev.navide.mobile.dispatch.textTooLong
import dev.navide.mobile.i18n.StatusLabels
import dev.navide.mobile.model.PaneReply
import dev.navide.mobile.model.PaneState
import dev.navide.mobile.model.PaneSummary
import dev.navide.mobile.model.Prompt
import dev.navide.mobile.model.ReplyItem
import dev.navide.mobile.model.SentItem
import dev.navide.mobile.model.conversation
import dev.navide.mobile.model.paneState

private val DISPATCH_REASONS = mapOf(
    "not_found" to R.string.pane_reason_not_found,
    "ambiguous" to R.string.pane_reason_ambiguous,
    "stale" to R.string.pane_reason_stale,
    "replay" to R.string.pane_reason_replay,
    "bad_signature" to R.string.pane_reason_bad_signature,
    "rate_limited" to R.string.pane_reason_rate_limited,
    "busy" to R.string.pane_reason_busy,
    E2E_UNAVAILABLE to R.string.pane_reason_e2e_unavailable,
    E2E_KEY_CHANGED to R.string.e2e_keyChanged,
)

@Composable
private fun sentStateText(m: SentMessage): String {
    val base = stringResource(
        when (m.state) {
            DispatchState.Pending -> R.string.pane_state_pending
            DispatchState.Delivered -> R.string.pane_state_delivered
            DispatchState.Queued -> R.string.pane_state_queued
            DispatchState.Failed -> R.string.pane_state_failed
            DispatchState.Rejected -> R.string.pane_state_rejected
            DispatchState.Offline -> R.string.pane_state_offline
            DispatchState.Unknown -> R.string.pane_state_unknown
        },
    )
    val reason = DISPATCH_REASONS[m.reason] ?: return base
    return stringResource(R.string.pane_stateWithReason, base, stringResource(reason))
}

/** One pane: its open prompts, the conversation with it, and a box to send it work. */
@Composable
fun PaneScreen(
    /** Null once the pane is gone from the roster. */
    pane: PaneSummary?,
    deviceName: String,
    connection: ConnectionState,
    labels: StatusLabels,
    sent: List<SentMessage>,
    replies: List<PaneReply>,
    prompts: List<Prompt>,
    answers: Map<String, AnswerStatus>,
    onSend: (String, DispatchMode) -> Unit,
    onAnswer: (Prompt, AnswerChoice) -> Unit,
    onBack: () -> Unit,
    /** The in-app banner, shown under the header so it never covers the back button. */
    banner: (@Composable () -> Unit)? = null,
    /** The computer's Navide is too old: the pane can be read, but nothing is sent to it. */
    tooOld: Boolean = false,
) {
    val c = colors
    var text by rememberSaveable { mutableStateOf("") }
    var mode by rememberSaveable { mutableStateOf(DispatchMode.Queue) }
    /** Prompts seen on this screen, so an answered one can still say what became of it. */
    var seen by remember { mutableStateOf(listOf<Prompt>()) }
    LaunchedEffect(prompts) {
        seen = seen.filter { p -> prompts.none { it.promptId == p.promptId } } + prompts
    }
    val closed = seen.filter { p -> prompts.none { it.promptId == p.promptId } && answers[p.promptId] != null }
    val items = conversation(sent, replies, { it.msgKey }, { it.at })
    val state = pane?.let(::paneState) ?: PaneState.Offline
    val busy = state == PaneState.Busy
    val tooLong = textTooLong(text)
    val canSend = pane != null && !tooOld && connection == ConnectionState.Online && state != PaneState.Offline && text.isNotBlank() && !tooLong

    Column(Modifier.fillMaxSize()) {
        ConnectionBanner(connection)
        Row(Modifier.fillMaxWidth().background(c.card).padding(end = 16.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onBack) {
                Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = stringResource(R.string.common_back), tint = c.accent)
            }
            Column(Modifier.weight(1f).padding(vertical = 10.dp)) {
                if (pane != null) {
                    Text(pane.name, fontSize = 20.sp, fontWeight = FontWeight.Bold, color = c.text, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Text(
                        listOf(deviceName, pane.workspace, pane.agentKey, labels.label(pane.status, LocalConfiguration.current.locales[0]))
                            .filter { it.isNotEmpty() }.joinToString(" · "),
                        fontSize = 13.sp,
                        color = c.muted,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                } else {
                    Text(stringResource(R.string.pane_closed), fontSize = 13.sp, color = c.muted)
                }
            }
        }
        HorizontalDivider(color = c.border)

        Box(Modifier.weight(1f).fillMaxWidth()) {
            LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                items(prompts, key = { "prompt:${it.promptId}" }) { p ->
                    PromptCard(p, answers[p.promptId], locked = tooOld) { onAnswer(p, it) }
                }
                items(closed, key = { "closed:${it.promptId}" }) { p ->
                    Column(Modifier.fillMaxWidth().card(c).padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        Text(p.title.ifEmpty { kindLabel(p.kind) }, color = c.text, fontSize = 15.sp, fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        Text(answerText(answers.getValue(p.promptId)), color = c.muted, fontSize = 13.sp)
                    }
                }
                if (items.isNotEmpty()) {
                    item(key = "title") {
                        Text(stringResource(R.string.pane_sentTitle).uppercase(), fontSize = 13.sp, fontWeight = FontWeight.SemiBold, color = c.muted)
                    }
                } else if (prompts.isEmpty() && closed.isEmpty()) {
                    item(key = "empty") {
                        Text(
                            stringResource(R.string.pane_emptySent),
                            color = c.muted,
                            fontSize = 15.sp,
                            textAlign = TextAlign.Center,
                            modifier = Modifier.fillMaxWidth().padding(top = 32.dp),
                        )
                    }
                }
                items(items, key = { it.key }) { item ->
                    when (item) {
                        is ReplyItem -> Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.CenterStart) {
                            Column(Modifier.widthIn(max = 300.dp).card(c).background(c.bg).padding(12.dp)) {
                                Text(pane?.name ?: item.reply.paneName, color = c.muted, fontSize = 12.sp, fontWeight = FontWeight.Bold)
                                Text(item.reply.text, color = c.text, fontSize = 15.sp, modifier = Modifier.padding(top = 4.dp))
                            }
                        }
                        is SentItem<*> -> {
                            val m = item.message as SentMessage
                            val bad = m.state == DispatchState.Failed || m.state == DispatchState.Rejected || m.state == DispatchState.Offline || m.state == DispatchState.Unknown
                            Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.CenterEnd) {
                                Column(Modifier.widthIn(max = 300.dp).card(c).padding(12.dp)) {
                                    Text(m.text, color = c.text, fontSize = 15.sp)
                                    Text(sentStateText(m), color = if (bad) c.danger else c.muted, fontSize = 12.sp, modifier = Modifier.padding(top = 6.dp))
                                }
                            }
                        }
                    }
                }
            }
            if (banner != null) Box(Modifier.align(Alignment.TopCenter)) { banner() }
        }

        HorizontalDivider(color = c.border)
        Column(Modifier.fillMaxWidth().background(c.card).padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            if (tooOld) Text(stringResource(R.string.pane_desktopTooOld, deviceName), color = c.muted, fontSize = 13.sp)
            if (pane != null && state == PaneState.Offline) Text(stringResource(R.string.pane_offline), color = c.muted, fontSize = 13.sp)
            if (busy && !tooOld) {
                Text(stringResource(R.string.pane_busyHint), color = c.muted, fontSize = 13.sp)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    for (m in DispatchMode.entries) {
                        val on = mode == m
                        Box(
                            Modifier.weight(1f).clip(FieldShape8).background(if (on) c.bg else c.card)
                                .border(1.dp, if (on) c.accent else c.border, FieldShape8)
                                .clickable(role = Role.RadioButton) { mode = m }
                                .padding(vertical = 8.dp),
                            contentAlignment = Alignment.Center,
                        ) {
                            Text(
                                stringResource(if (m == DispatchMode.Queue) R.string.pane_mode_queue else R.string.pane_mode_interrupt),
                                color = if (on) c.accent else c.text,
                                fontSize = 14.sp,
                                fontWeight = FontWeight.SemiBold,
                            )
                        }
                    }
                }
            }
            if (tooLong) Text(stringResource(R.string.pane_tooLong), color = c.danger, fontSize = 13.sp)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.Bottom) {
                NavTextField(text, { text = it }, stringResource(R.string.pane_placeholder), Modifier.weight(1f).alpha(if (tooOld) 0.5f else 1f), enabled = !tooOld, singleLine = false)
                SmallButton(stringResource(R.string.pane_send), {
                    if (canSend) {
                        onSend(text, if (busy) mode else DispatchMode.Queue)
                        text = ""
                    }
                }, enabled = canSend)
            }
        }
    }
}

private val FieldShape8 = RoundedCornerShape(8.dp)
