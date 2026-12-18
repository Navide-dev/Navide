package dev.navide.mobile.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.navide.mobile.AnswerStatus
import dev.navide.mobile.R
import dev.navide.mobile.dispatch.AnswerChoice
import dev.navide.mobile.model.AnswerState
import dev.navide.mobile.model.AwaitingKind
import dev.navide.mobile.model.Prompt
import dev.navide.mobile.prompts.addKey
import dev.navide.mobile.prompts.addTyped
import dev.navide.mobile.prompts.keysAnswer
import dev.navide.mobile.prompts.multiAnswer
import dev.navide.mobile.prompts.optionAnswer
import dev.navide.mobile.prompts.textAnswer

/** The order of the raw-key buttons on the pad. */
private val KEY_PAD = listOf("Up", "Down", "Left", "Right", "Enter", "Space", "Tab", "Escape", "Backspace")

private val BoxShape = RoundedCornerShape(8.dp)

@Composable
fun keyLabel(key: String): String = when (key) {
    "Up" -> stringResource(R.string.prompt_key_Up)
    "Down" -> stringResource(R.string.prompt_key_Down)
    "Left" -> stringResource(R.string.prompt_key_Left)
    "Right" -> stringResource(R.string.prompt_key_Right)
    "Enter" -> stringResource(R.string.prompt_key_Enter)
    "Space" -> stringResource(R.string.prompt_key_Space)
    "Tab" -> stringResource(R.string.prompt_key_Tab)
    "Escape" -> stringResource(R.string.prompt_key_Escape)
    "Backspace" -> stringResource(R.string.prompt_key_Backspace)
    else -> key
}

@Composable
fun kindLabel(kind: AwaitingKind): String =
    stringResource(if (kind == AwaitingKind.Question) R.string.panes_hasQuestion else R.string.panes_needsApproval)

private val ANSWER_REASONS = mapOf(
    "stale" to R.string.pane_reason_stale,
    "replay" to R.string.pane_reason_replay,
    "bad_signature" to R.string.pane_reason_bad_signature,
    "rate_limited" to R.string.pane_reason_rate_limited,
)

/** What became of an answer, with the reason when the phone knows how to say it. */
@Composable
fun answerText(status: AnswerStatus): String {
    val base = stringResource(
        when (status.state) {
            AnswerState.Pending -> R.string.prompt_state_pending
            AnswerState.Delivered -> R.string.prompt_state_delivered
            AnswerState.Gone -> R.string.prompt_state_gone
            AnswerState.Rejected -> R.string.prompt_state_rejected
            AnswerState.Offline -> R.string.prompt_state_offline
            AnswerState.Failed -> R.string.prompt_state_failed
        },
    )
    val reason = ANSWER_REASONS[status.reason] ?: return base
    return stringResource(R.string.pane_stateWithReason, base, stringResource(reason))
}

/** A pane waiting on the user: its question and the pane's own choices. Choosing one here is the same as on the computer. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun PromptCard(prompt: Prompt, answer: AnswerStatus?, locked: Boolean = false, onAnswer: (AnswerChoice) -> Unit) {
    val c = colors
    var text by rememberSaveable(prompt.promptId) { mutableStateOf("") }
    var picked by rememberSaveable(prompt.promptId) { mutableStateOf(listOf<String>()) }
    var keys by rememberSaveable(prompt.promptId) { mutableStateOf(listOf<String>()) }
    var typed by rememberSaveable(prompt.promptId) { mutableStateOf("") }
    val disabled = locked || answer?.state == AnswerState.Pending || answer?.state == AnswerState.Delivered
    val attention = c.attention

    Column(
        Modifier.fillMaxWidth().card(c, BorderStroke(2.dp, attention)).padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Text(kindLabel(prompt.kind), color = attention, fontSize = 13.sp, fontWeight = FontWeight.Bold)
        if (prompt.title.isNotEmpty()) Text(prompt.title, color = c.text, fontSize = 17.sp, fontWeight = FontWeight.Bold)
        if (prompt.body.isNotEmpty()) {
            Box(
                Modifier.fillMaxWidth().heightIn(max = 180.dp).clip(BoxShape).background(c.bg)
                    .verticalScroll(rememberScrollState()).padding(10.dp),
            ) {
                Text(prompt.body, color = c.text, fontSize = 14.sp, fontFamily = FontFamily.Monospace)
            }
        }

        if (prompt.multiSelect) {
            Hint(stringResource(R.string.prompt_pickAny))
            for (o in prompt.options) {
                val on = o.id in picked
                Row(
                    Modifier.fillMaxWidth().alpha(if (disabled) 0.5f else 1f)
                        .clip(FieldShape)
                        .border(1.dp, if (on) c.accent else c.border, FieldShape)
                        .clickable(enabled = !disabled, role = Role.Checkbox) { picked = if (on) picked - o.id else picked + o.id }
                        .padding(horizontal = 14.dp, vertical = 12.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    Box(
                        Modifier.size(22.dp).clip(RoundedCornerShape(6.dp))
                            .background(if (on) c.accent else Color.Transparent)
                            .border(2.dp, if (on) c.accent else c.muted, RoundedCornerShape(6.dp)),
                        contentAlignment = Alignment.Center,
                    ) {
                        if (on) Text("✓", color = Color.White, fontWeight = FontWeight.ExtraBold, fontSize = 14.sp)
                    }
                    Text(o.label, color = c.text, fontSize = 15.sp, fontWeight = FontWeight.SemiBold, modifier = Modifier.weight(1f))
                }
            }
            if (prompt.allowText) {
                NavTextField(text, { text = it }, stringResource(R.string.prompt_textPlaceholder), Modifier.fillMaxWidth(), enabled = !disabled)
            }
            val choice = multiAnswer(prompt, picked.toSet(), text)
            SmallButton(
                stringResource(R.string.prompt_sendChoices, picked.size.toString()),
                { choice?.let(onAnswer) },
                enabled = !disabled && choice != null,
                modifier = Modifier.fillMaxWidth(),
            )
        } else {
            for (o in prompt.options) {
                Box(
                    Modifier.fillMaxWidth().alpha(if (disabled) 0.5f else 1f)
                        .clip(FieldShape)
                        .border(1.dp, c.border, FieldShape)
                        .clickable(enabled = !disabled, role = Role.Button) { optionAnswer(prompt, o.id)?.let(onAnswer) }
                        .padding(horizontal = 14.dp, vertical = 12.dp),
                ) {
                    Text(o.label, color = c.accent, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
                }
            }
            if (prompt.allowText) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    NavTextField(text, { text = it }, stringResource(R.string.prompt_textPlaceholder), Modifier.weight(1f), enabled = !disabled)
                    val reply = textAnswer(prompt, text)
                    SmallButton(stringResource(R.string.prompt_reply), { reply?.let(onAnswer) }, enabled = !disabled && reply != null)
                }
            }
        }

        if (prompt.allowKeys) {
            HorizontalDivider(color = c.border)
            Hint(stringResource(R.string.prompt_keysHint))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                for (k in KEY_PAD) {
                    val label = keyLabel(k)
                    Box(
                        Modifier.widthIn(min = 64.dp).alpha(if (disabled) 0.5f else 1f)
                            .clip(BoxShape).background(c.bg).border(1.dp, c.border, BoxShape)
                            .clickable(enabled = !disabled, role = Role.Button) { keys = addKey(keys, k) }
                            .semantics { contentDescription = label }
                            .padding(horizontal = 12.dp, vertical = 10.dp),
                        contentAlignment = Alignment.Center,
                    ) {
                        Text(label, color = c.text, fontSize = 14.sp, fontWeight = FontWeight.SemiBold)
                    }
                }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                NavTextField(
                    typed,
                    { typed = it },
                    stringResource(R.string.prompt_typeKeys),
                    Modifier.weight(1f),
                    enabled = !disabled,
                    keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.None, autoCorrectEnabled = false),
                )
                SmallButton(stringResource(R.string.prompt_addKeys), {
                    keys = addTyped(keys, typed)
                    typed = ""
                }, enabled = !disabled && typed.isNotEmpty(), secondary = true)
            }
            val preview = stringResource(R.string.prompt_keysToSend)
            val line = if (keys.isEmpty()) stringResource(R.string.prompt_noKeys) else keys.map { keyLabel(it) }.joinToString(" ")
            Text(
                line,
                color = if (keys.isEmpty()) c.muted else c.text,
                fontSize = 14.sp,
                fontFamily = FontFamily.Monospace,
                modifier = Modifier.padding(vertical = 6.dp).semantics { contentDescription = "$preview: $line" },
            )
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                SmallButton(stringResource(R.string.prompt_clearKeys), { keys = emptyList() }, enabled = !disabled && keys.isNotEmpty(), secondary = true, modifier = Modifier.weight(1f))
                val send = keysAnswer(prompt, keys)
                SmallButton(stringResource(R.string.prompt_sendKeys), { send?.let(onAnswer) }, enabled = !disabled && send != null, modifier = Modifier.weight(1f))
            }
        }

        if (answer != null) {
            val ok = answer.state == AnswerState.Pending || answer.state == AnswerState.Delivered
            Text(answerText(answer), color = if (ok) c.muted else c.danger, fontSize = 13.sp)
        }
    }
}

@Composable
private fun Hint(text: String) = Text(text, color = colors.muted, fontSize = 13.sp)

