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
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.navide.mobile.AnswerStatus
import dev.navide.mobile.R
import dev.navide.mobile.connection.E2E_KEY_CHANGED
import dev.navide.mobile.connection.E2E_UNAVAILABLE
import dev.navide.mobile.dispatch.AnswerChoice
import dev.navide.mobile.dispatch.PromptOption
import dev.navide.mobile.model.AnswerState
import dev.navide.mobile.model.AwaitingKind
import dev.navide.mobile.model.CardChoices
import dev.navide.mobile.model.CardWarning
import dev.navide.mobile.model.CommandToggle
import dev.navide.mobile.model.PermissionCard
import dev.navide.mobile.model.Prompt
import dev.navide.mobile.model.WarningTone
import dev.navide.mobile.model.cardChoices
import dev.navide.mobile.model.PANE_NAME_MAX
import dev.navide.mobile.model.commandPreview
import dev.navide.mobile.model.shownName
import dev.navide.mobile.model.commandToggle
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
    E2E_UNAVAILABLE to R.string.pane_reason_e2e_unavailable,
    E2E_KEY_CHANGED to R.string.e2e_keyChanged,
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
            AnswerState.Unknown -> R.string.prompt_state_unknown
        },
    )
    val reason = ANSWER_REASONS[status.reason] ?: return base
    return stringResource(R.string.pane_stateWithReason, base, stringResource(reason))
}

/** An answer on its way or delivered holds the card; any other outcome (unknown included) lets it be answered again. */
fun answerLocksCard(state: AnswerState?): Boolean = state == AnswerState.Pending || state == AnswerState.Delivered

/** A pane waiting on the user: its question and the pane's own choices. Choosing one here is the same as on the computer. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun PromptCard(prompt: Prompt, answer: AnswerStatus?, locked: Boolean = false, onAnswer: (AnswerChoice) -> Unit) {
    val c = colors
    var text by rememberSaveable(prompt.promptId) { mutableStateOf("") }
    var picked by rememberSaveable(prompt.promptId) { mutableStateOf(listOf<String>()) }
    var keys by rememberSaveable(prompt.promptId) { mutableStateOf(listOf<String>()) }
    var typed by rememberSaveable(prompt.promptId) { mutableStateOf("") }
    val disabled = locked || answerLocksCard(answer?.state)
    val attention = c.attention
    val choices = cardChoices(prompt)
    // The plain-words card keeps a neutral frame: its level shows only in the warning box and the main button.
    val frame = if (prompt.card != null && choices != null) BorderStroke(1.dp, c.border) else BorderStroke(2.dp, attention)

    Column(
        Modifier.fillMaxWidth().card(c, frame).padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Text(kindLabel(prompt.kind), color = attention, fontSize = 13.sp, fontWeight = FontWeight.Bold)
        if (prompt.card != null && choices != null) {
            PermissionBody(prompt, prompt.card, choices, disabled, text, { text = it }, keys, { keys = it }, typed, { typed = it }, onAnswer)
            if (answer != null) AnswerLine(answer)
            return@Column
        }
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
            for (o in prompt.options) OptionRow(prompt, o, disabled, onAnswer)
            if (prompt.allowText) TextReply(prompt, text, { text = it }, disabled, onAnswer)
        }

        if (prompt.allowKeys) {
            HorizontalDivider(color = c.border)
            KeyPad(prompt, keys, { keys = it }, typed, { typed = it }, disabled, onAnswer)
        }

        if (answer != null) AnswerLine(answer)
    }
}

@Composable
private fun AnswerLine(answer: AnswerStatus) {
    val c = colors
    val ok = answer.state == AnswerState.Pending || answer.state == AnswerState.Delivered
    Text(answerText(answer), color = if (ok) c.muted else c.danger, fontSize = 13.sp)
}

/**
 * The computer's plain-words card: question, reason, where it goes, warning,
 * then allow and reject. Every other choice, the full text and any reply or
 * keys sit behind "More options" and answer exactly as on the classic card.
 */
@Composable
private fun PermissionBody(
    prompt: Prompt,
    card: PermissionCard,
    choices: CardChoices,
    disabled: Boolean,
    text: String,
    setText: (String) -> Unit,
    keys: List<String>,
    setKeys: (List<String>) -> Unit,
    typed: String,
    setTyped: (String) -> Unit,
    onAnswer: (AnswerChoice) -> Unit,
) {
    val c = colors
    var more by rememberSaveable(prompt.promptId) { mutableStateOf(false) }
    var command by rememberSaveable(prompt.promptId) { mutableStateOf(card.commandStartsExpanded) }
    Text(stringResource(R.string.requested_by, shownName(prompt.paneName, PANE_NAME_MAX)), color = c.accent, fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
    val title = card.title?.takeIf { it.isNotBlank() } ?: prompt.title
    if (title.isNotEmpty()) Text(title, color = c.text, fontSize = 17.sp, fontWeight = FontWeight.Bold)
    if (!card.reason.isNullOrEmpty()) Text(card.reason, color = c.text, fontSize = 15.sp)
    if (!card.destination.isNullOrEmpty()) {
        Box(Modifier.fillMaxWidth().clip(BoxShape).background(c.bg).padding(10.dp)) {
            Text(card.destination, color = c.text, fontSize = 14.sp, fontFamily = FontFamily.Monospace)
        }
    }
    // What will run is never hidden: the whole command block always shows; only the body's other lines expand in place.
    val preview = commandPreview(prompt.body, card.subject.orEmpty())
    if (preview != null) {
        Box(Modifier.fillMaxWidth().clip(BoxShape).background(c.bg).padding(10.dp)) {
            Text(preview.first, color = c.text, fontSize = 14.sp, fontFamily = FontFamily.Monospace)
        }
        // Opened, the body's other lines in order; the command block above is not repeated.
        if (command && preview.expandable) {
            Box(
                Modifier.fillMaxWidth().heightIn(max = 180.dp).clip(BoxShape).background(c.bg)
                    .verticalScroll(rememberScrollState()).padding(10.dp),
            ) {
                Text(preview.rest, color = c.text, fontSize = 14.sp, fontFamily = FontFamily.Monospace)
            }
        }
        if (preview.expandable) {
            Text(
                stringResource(if (commandToggle(command) == CommandToggle.Hide) R.string.hide_full_command else R.string.show_full_command),
                color = c.accent,
                fontSize = 14.sp,
                fontWeight = FontWeight.SemiBold,
                modifier = Modifier.fillMaxWidth().clip(BoxShape).clickable(role = Role.Button) { command = !command }.padding(vertical = 6.dp),
            )
        }
    }
    card.warning?.let { WarningBox(it) }
    for (n in card.notes) if (n.isNotBlank()) Text(n, color = c.muted, fontSize = 13.sp)
    val allow = choices.allow
    CardButton(allow.label, primary = true, enabled = !disabled, sub = allow.signedLabel, tint = if (card.redAllow) c.danger else null) {
        optionAnswer(prompt, allow.option.id)?.let(onAnswer)
    }
    choices.reject?.let { r ->
        CardButton(r.label, primary = false, enabled = !disabled, sub = r.signedLabel) { optionAnswer(prompt, r.option.id)?.let(onAnswer) }
    }
    if (choices.more.isEmpty() && !prompt.allowText && !prompt.allowKeys) return
    Text(
        stringResource(R.string.prompt_moreOptions),
        color = c.accent,
        fontSize = 14.sp,
        fontWeight = FontWeight.SemiBold,
        textAlign = TextAlign.Center,
        modifier = Modifier.fillMaxWidth().clip(BoxShape).clickable(role = Role.Button) { more = !more }.padding(vertical = 8.dp),
    )
    if (!more) return
    HorizontalDivider(color = c.border)
    for (o in choices.more) OptionRow(prompt, PromptOption(o.option.id, o.label), disabled, onAnswer, sub = o.signedLabel)
    if (prompt.allowText) TextReply(prompt, text, setText, disabled, onAnswer)
    if (prompt.allowKeys) {
        HorizontalDivider(color = c.border)
        KeyPad(prompt, keys, setKeys, typed, setTyped, disabled, onAnswer)
    }
}

/**
 * A full-width card button: [tint] (blue by default) for the primary one, grey
 * for the other. [sub]: the signed option's own label, when the button says
 * something else.
 */
@Composable
internal fun CardButton(label: String, primary: Boolean, enabled: Boolean, sub: String? = null, tint: Color? = null, onClick: () -> Unit) {
    val c = colors
    val fill = tint ?: c.accent
    val fg = if (primary) Color.White else c.text
    Column(
        Modifier.fillMaxWidth().heightIn(min = 48.dp).alpha(if (enabled) 1f else 0.5f)
            .clip(FieldShape)
            .background(if (primary) fill else c.bg)
            .let { if (primary) it else it.border(1.dp, c.border, FieldShape) }
            .clickable(enabled = enabled, role = Role.Button, onClick = onClick)
            .padding(horizontal = 16.dp, vertical = 12.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.Center,
    ) {
        Text(label, color = fg, fontSize = 16.sp, fontWeight = FontWeight.Bold, textAlign = TextAlign.Center)
        if (sub != null) Text(sub, color = fg.copy(alpha = 0.8f), fontSize = 12.sp, textAlign = TextAlign.Center)
    }
}

/** A warning the computer worded: a red box (danger), an orange box (warn), or grey text with no box (info). */
@Composable
internal fun WarningBox(warning: CardWarning) {
    val c = colors
    if (warning.tone == WarningTone.Info) {
        Text(warning.text, color = c.muted, fontSize = 14.sp)
        return
    }
    val tint = if (warning.tone == WarningTone.Danger) c.danger else c.attention
    Column(
        Modifier.fillMaxWidth().clip(BoxShape).background(tint.copy(alpha = 0.08f))
            .border(1.dp, tint.copy(alpha = 0.4f), BoxShape).padding(horizontal = 12.dp, vertical = 10.dp),
        verticalArrangement = Arrangement.spacedBy(2.dp),
    ) {
        Text(stringResource(R.string.security_warning), color = tint, fontSize = 13.sp, fontWeight = FontWeight.Bold)
        Text(warning.text, color = tint, fontSize = 14.sp, fontWeight = FontWeight.SemiBold)
    }
}

/** One of the pane's own choices; tapping it answers with that option, as on the computer. [sub]: its own label when the row shows other text. */
@Composable
private fun OptionRow(prompt: Prompt, o: PromptOption, disabled: Boolean, onAnswer: (AnswerChoice) -> Unit, sub: String? = null) {
    val c = colors
    Column(
        Modifier.fillMaxWidth().alpha(if (disabled) 0.5f else 1f)
            .clip(FieldShape)
            .border(1.dp, c.border, FieldShape)
            .clickable(enabled = !disabled, role = Role.Button) { optionAnswer(prompt, o.id)?.let(onAnswer) }
            .padding(horizontal = 14.dp, vertical = 12.dp),
    ) {
        Text(o.label, color = c.accent, fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
        if (sub != null) Text(sub, color = c.muted, fontSize = 12.sp)
    }
}

@Composable
private fun TextReply(prompt: Prompt, text: String, setText: (String) -> Unit, disabled: Boolean, onAnswer: (AnswerChoice) -> Unit) {
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
        NavTextField(text, setText, stringResource(R.string.prompt_textPlaceholder), Modifier.weight(1f), enabled = !disabled)
        val reply = textAnswer(prompt, text)
        SmallButton(stringResource(R.string.prompt_reply), { reply?.let(onAnswer) }, enabled = !disabled && reply != null)
    }
}

/** Raw keys for a prompt no option fits. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun KeyPad(
    prompt: Prompt,
    keys: List<String>,
    setKeys: (List<String>) -> Unit,
    typed: String,
    setTyped: (String) -> Unit,
    disabled: Boolean,
    onAnswer: (AnswerChoice) -> Unit,
) {
    val c = colors
    Hint(stringResource(R.string.prompt_keysHint))
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        for (k in KEY_PAD) {
            val label = keyLabel(k)
            Box(
                Modifier.widthIn(min = 64.dp).alpha(if (disabled) 0.5f else 1f)
                    .clip(BoxShape).background(c.bg).border(1.dp, c.border, BoxShape)
                    .clickable(enabled = !disabled, role = Role.Button) { setKeys(addKey(keys, k)) }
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
            setTyped,
            stringResource(R.string.prompt_typeKeys),
            Modifier.weight(1f),
            enabled = !disabled,
            keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.None, autoCorrectEnabled = false),
        )
        SmallButton(stringResource(R.string.prompt_addKeys), {
            setKeys(addTyped(keys, typed))
            setTyped("")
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
        SmallButton(stringResource(R.string.prompt_clearKeys), { setKeys(emptyList()) }, enabled = !disabled && keys.isNotEmpty(), secondary = true, modifier = Modifier.weight(1f))
        val send = keysAnswer(prompt, keys)
        SmallButton(stringResource(R.string.prompt_sendKeys), { send?.let(onAnswer) }, enabled = !disabled && send != null, modifier = Modifier.weight(1f))
    }
}

@Composable
private fun Hint(text: String) = Text(text, color = colors.muted, fontSize = 13.sp)

