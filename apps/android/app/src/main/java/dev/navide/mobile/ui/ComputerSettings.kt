package dev.navide.mobile.ui

import android.content.ClipData
import android.content.ClipDescription
import android.content.ClipboardManager
import android.content.Context
import android.os.Build
import android.os.PersistableBundle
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
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Checkbox
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.navide.mobile.NavideViewModel
import dev.navide.mobile.R
import dev.navide.mobile.settings.ComputerSettings
import dev.navide.mobile.settings.ConfirmCard
import dev.navide.mobile.settings.ConfirmDecision
import dev.navide.mobile.settings.ResultReason
import dev.navide.mobile.settings.RowNote
import dev.navide.mobile.settings.SettingItem
import dev.navide.mobile.settings.SettingRow
import dev.navide.mobile.settings.SettingSection
import dev.navide.mobile.settings.SettingsStandIn
import dev.navide.mobile.settings.SettingsState
import dev.navide.mobile.settings.approveText
import dev.navide.mobile.settings.noteKey
import dev.navide.mobile.settings.redApprove
import dev.navide.mobile.settings.neutralFrame
import dev.navide.mobile.settings.rejectText
import dev.navide.mobile.settings.selection
import dev.navide.mobile.settings.standIn
import dev.navide.mobile.settings.stateBool
import java.text.DateFormat
import java.util.Date
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.intOrNull

private val ChipShape = RoundedCornerShape(8.dp)

/** A `{text, onConfirm}` waiting in the "are you sure" dialog. */
private class Pending(val text: String, val onConfirm: () -> Unit)

/** What every row of one computer needs to send a change. */
private class Ctx(
    val vm: NavideViewModel,
    val deviceId: String,
    val computer: ComputerSettings,
    val state: SettingsState,
    val ask: (Pending) -> Unit,
) {
    fun cardsUnder(key: String): List<ConfirmCard> =
        state.cards.filter { it.deviceId == deviceId && state.cardOrigin[it.confirmId] == key }
}

@Composable
fun reasonText(reason: ResultReason): String = stringResource(
    when (reason) {
        ResultReason.ReadOnly -> R.string.settings_reason_read_only
        ResultReason.Unknown -> R.string.settings_reason_unknown
        ResultReason.InvalidValue -> R.string.settings_reason_invalid_value
        ResultReason.Blocked -> R.string.settings_reason_blocked
        ResultReason.NoWindow -> R.string.settings_reason_no_window
        ResultReason.Stale, ResultReason.Replay -> R.string.settings_reason_stale
        ResultReason.BadSignature -> R.string.settings_reason_bad_signature
        ResultReason.Failed -> R.string.settings_reason_failed
        ResultReason.DesktopOffline -> R.string.settings_reason_desktop_offline
        ResultReason.RateLimited -> R.string.settings_reason_rate_limited
        ResultReason.Offline -> R.string.settings_reason_offline
        ResultReason.Declined -> R.string.settings_outcome_rejected
        ResultReason.Expired -> R.string.settings_outcome_expired
        ResultReason.Gone -> R.string.settings_outcome_gone
        ResultReason.Changed -> R.string.settings_outcome_changed
        ResultReason.E2eUnavailable -> R.string.pane_reason_e2e_unavailable
    },
)

@Composable
private fun NoteLine(note: RowNote?) {
    val c = colors
    when (note) {
        null -> Unit
        RowNote.Sending -> Text(stringResource(R.string.settings_sending), fontSize = 13.sp, color = c.muted)
        is RowNote.Message -> Text(note.text, fontSize = 13.sp, color = c.muted)
        is RowNote.Refused -> Text(reasonText(note.reason), fontSize = 13.sp, color = c.danger)
    }
}

/** The settings of every paired computer, below the phone's own. */
@Composable
fun ComputerSettingsList(vm: NavideViewModel) {
    val computers = vm.pairedComputers.takeIf { it.isNotEmpty() } ?: return
    val state = vm.settings
    var pending by remember { mutableStateOf<Pending?>(null) }
    for (d in computers) {
        ComputerBlock(Ctx(vm, d.deviceId, state.computers[d.deviceId] ?: ComputerSettings(), state) { pending = it }, d.deviceName)
    }
    pending?.let { p ->
        val c = colors
        AlertDialog(
            onDismissRequest = { pending = null },
            containerColor = c.card,
            text = { Text(p.text, color = c.text, fontSize = 16.sp) },
            confirmButton = {
                TextButton({
                    pending = null
                    p.onConfirm()
                }) { Text(stringResource(R.string.settings_dialog_ok), color = c.accent, fontWeight = FontWeight.SemiBold) }
            },
            dismissButton = {
                TextButton({ pending = null }) { Text(stringResource(R.string.settings_dialog_cancel), color = c.muted) }
            },
        )
    }
}

@Composable
private fun ComputerBlock(ctx: Ctx, deviceName: String) {
    val c = colors
    Text(deviceName.uppercase(), fontSize = 13.sp, fontWeight = FontWeight.SemiBold, color = c.muted)
    if (ctx.deviceId in ctx.vm.tooOld) {
        DesktopTooOldSettings()
        return
    }
    val sections = ctx.computer.sections
    if (sections == null) {
        Text(
            stringResource(
                when (ctx.computer.standIn()) {
                    SettingsStandIn.Loading -> R.string.settings_computer_loading
                    SettingsStandIn.Unverified -> R.string.settings_computer_unverified
                    else -> R.string.settings_computer_offline
                },
            ),
            fontSize = 15.sp,
            color = c.muted,
            modifier = Modifier.fillMaxWidth().card(c).padding(14.dp),
        )
        return
    }
    val known = sections.flatMap { s -> s.groups.flatMap { g -> g.items.flatMap { i -> listOf(noteKey(i.id)) + i.rows.map { noteKey(i.id, it.rowId) } } } }.toSet()
    for (card in ctx.state.cards.filter { it.deviceId == ctx.deviceId && ctx.state.cardOrigin[it.confirmId] !in known }) CardView(ctx, card)
    val expanded = remember(ctx.deviceId) { mutableStateMapOf<String, Boolean>() }
    for (section in sections) SectionCard(ctx, section, expanded[section.id] == true) { expanded[section.id] = expanded[section.id] != true }
}

@Composable
private fun SectionCard(ctx: Ctx, section: SettingSection, open: Boolean, onToggle: () -> Unit) {
    val c = colors
    Column(Modifier.fillMaxWidth().card(c)) {
        Row(
            Modifier.fillMaxWidth().clickable(role = Role.Button, onClick = onToggle).padding(14.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(section.label, fontSize = 16.sp, fontWeight = FontWeight.SemiBold, color = c.text, modifier = Modifier.weight(1f))
            Text(if (open) "▾" else "▸", fontSize = 16.sp, color = c.muted)
        }
        if (!open) return@Column
        for (group in section.groups) {
            // A group named like its section, or like its only item, adds no heading of its own.
            if (group.label != section.label && group.items.firstOrNull()?.label != group.label) {
                HorizontalDivider(color = c.border)
                Text(group.label.uppercase(), fontSize = 12.sp, fontWeight = FontWeight.SemiBold, color = c.muted, modifier = Modifier.padding(start = 14.dp, end = 14.dp, top = 12.dp))
            }
            for (item in group.items) {
                HorizontalDivider(color = c.border)
                ItemView(ctx, item)
            }
        }
    }
}

@Composable
private fun ItemView(ctx: Ctx, item: SettingItem) {
    val key = noteKey(item.id)
    Column(Modifier.fillMaxWidth()) {
        when (item.type) {
            "action" -> ActionItem(ctx, item)
            "list" -> ListItem(ctx, item)
            else -> Column(Modifier.fillMaxWidth().padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                ValueControl(item, item.value, item.editable) { ctx.vm.setSetting(ctx.deviceId, item.id, "", it, key) }
                NoteLine(ctx.computer.notes[key])
            }
        }
        for (card in ctx.cardsUnder(key)) Box(Modifier.padding(start = 14.dp, end = 14.dp, bottom = 14.dp)) { CardView(ctx, card) }
    }
}

private fun JsonElement.text(): String? = (this as? JsonPrimitive)?.takeIf { it !is JsonNull }?.content

@Composable
private fun formatNumber(item: SettingItem, value: JsonElement): String {
    val n = value.text() ?: return stringResource(R.string.settings_noLimit)
    item.words.firstOrNull { it.value == n }?.let { return it.label }
    return when (item.unit) {
        "minutes" -> stringResource(R.string.settings_unit_minutes, n)
        "hours" -> stringResource(R.string.settings_unit_hours, n)
        "seconds" -> stringResource(R.string.settings_unit_seconds, n)
        "days" -> stringResource(R.string.settings_unit_days, n)
        "ms" -> stringResource(R.string.settings_unit_ms, n)
        "MB" -> stringResource(R.string.settings_unit_mb, n)
        "GB" -> stringResource(R.string.settings_unit_gb, n)
        else -> n
    }
}

@Composable
private fun Label(item: SettingItem, modifier: Modifier = Modifier) {
    val c = colors
    Column(modifier) {
        Text(item.label, fontSize = 15.sp, fontWeight = FontWeight.SemiBold, color = c.text)
        item.help?.let { Text(it, fontSize = 13.sp, color = c.muted, modifier = Modifier.padding(top = 2.dp)) }
    }
}

@Composable
private fun Chip(label: String, on: Boolean, enabled: Boolean, onClick: () -> Unit) {
    val c = colors
    Box(
        Modifier.clip(ChipShape).background(if (on) c.bg else c.card)
            .border(1.dp, if (on) c.accent else c.border, ChipShape)
            .clickable(enabled = enabled, role = Role.RadioButton, onClick = onClick)
            .padding(horizontal = 12.dp, vertical = 8.dp),
    ) {
        Text(label, color = if (on) c.accent else c.text, fontSize = 14.sp, fontWeight = FontWeight.SemiBold)
    }
}

/**
 * Label and control for one value; [onSet] gets the new value as JSON text.
 * Not [enabled] means greyed, with no reason line.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun ValueControl(item: SettingItem, value: JsonElement, enabled: Boolean, onSet: (String) -> Unit) {
    val c = colors
    val dim = Modifier.alpha(if (enabled) 1f else 0.5f)
    when (item.type) {
        "bool" -> Row(dim.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Label(item, Modifier.weight(1f))
            val on = (value as? JsonPrimitive)?.booleanOrNull == true
            Switch(
                checked = on,
                onCheckedChange = { onSet(if (it) "true" else "false") },
                enabled = enabled,
                colors = navideSwitchColors(),
            )
        }
        "state" -> Row(dim.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Label(item, Modifier.weight(1f))
            val text = when (stateBool(value)) {
                true -> stringResource(R.string.settings_on)
                false -> stringResource(R.string.settings_off)
                null -> value.text().orEmpty()
            }
            Text(text, fontSize = 15.sp, color = c.muted)
        }
        "enum", "color" -> Column(dim.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Label(item)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                for (o in item.options) {
                    val on = value.text() == o.value
                    val pick = { if (!on) onSet(JsonPrimitive(o.value).toString()) }
                    val hex = o.hex
                    if (item.type == "color" && hex != null) {
                        val swatch = try {
                            Color(android.graphics.Color.parseColor(hex))
                        } catch (_: IllegalArgumentException) {
                            c.border
                        }
                        Box(
                            Modifier.size(32.dp).clip(CircleShape)
                                .border(BorderStroke(if (on) 3.dp else 1.dp, if (on) c.accent else c.border), CircleShape)
                                .padding(if (on) 5.dp else 3.dp).clip(CircleShape).background(swatch)
                                .clickable(enabled = enabled, role = Role.RadioButton, onClick = pick)
                                .semantics { contentDescription = o.label },
                        )
                    } else {
                        Chip(o.label, on, enabled, pick)
                    }
                }
            }
        }
        "int", "limit" -> NumberControl(item, value, enabled, onSet)
        "text" -> TextControl(item, value, enabled, onSet)
        else -> Label(item, dim)
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun NumberControl(item: SettingItem, value: JsonElement, enabled: Boolean, onSet: (String) -> Unit) {
    val c = colors
    var editing by remember(item.id, value) { mutableStateOf(false) }
    var entry by remember(item.id, value) { mutableStateOf((value as? JsonPrimitive)?.intOrNull?.toString().orEmpty()) }
    Column(Modifier.fillMaxWidth().alpha(if (enabled) 1f else 0.5f), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Label(item, Modifier.weight(1f))
            Text(
                formatNumber(item, value),
                fontSize = 15.sp,
                fontWeight = FontWeight.SemiBold,
                color = if (enabled) c.accent else c.muted,
                modifier = Modifier.clip(ChipShape).clickable(enabled = enabled, role = Role.Button) { editing = !editing }.padding(6.dp),
            )
        }
        if (editing && enabled) {
            if (item.words.isNotEmpty() || item.nullable) {
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    for (w in item.words) Chip(w.label, value.text() == w.value, true) { onSet(JsonPrimitive(w.value).toString()) }
                    if (item.nullable) Chip(stringResource(R.string.settings_noLimit), value is JsonNull, true) { onSet("null") }
                }
            }
            val n = entry.toIntOrNull()
            val ok = n != null && (item.min == null || n >= item.min) && (item.max == null || n <= item.max)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                NavTextField(
                    entry,
                    { entry = it.filter(Char::isDigit).take(9) },
                    if (item.min != null && item.max != null) stringResource(R.string.settings_range, item.min, item.max) else "",
                    Modifier.weight(1f),
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                )
                SmallButton(stringResource(R.string.settings_save), { if (n != null) onSet(n.toString()) }, enabled = ok)
            }
        }
    }
}

@Composable
private fun TextControl(item: SettingItem, value: JsonElement, enabled: Boolean, onSet: (String) -> Unit) {
    val current = value.text().orEmpty()
    var entry by remember(item.id, current) { mutableStateOf(current) }
    Column(Modifier.fillMaxWidth().alpha(if (enabled) 1f else 0.5f), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Label(item)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            NavTextField(entry, { entry = it.take(item.maxLength ?: Int.MAX_VALUE) }, item.label, Modifier.weight(1f), enabled = enabled)
            if (enabled && entry != current && entry.isNotBlank()) SmallButton(stringResource(R.string.settings_save), { onSet(JsonPrimitive(entry).toString()) })
        }
    }
}

@Composable
private fun ActionItem(ctx: Ctx, item: SettingItem) {
    val c = colors
    val key = noteKey(item.id)
    val actionId = item.actionId ?: item.id
    var choosing by remember(item.id) { mutableStateOf(false) }
    val isShare = actionId == "share.create"
    Column(Modifier.fillMaxWidth()) {
        Column(
            Modifier.fillMaxWidth().alpha(if (item.editable) 1f else 0.5f)
                .clickable(enabled = item.editable, role = Role.Button) {
                    when {
                        isShare -> choosing = !choosing
                        item.confirmText != null -> ctx.ask(Pending(item.confirmText) { ctx.vm.runAction(ctx.deviceId, actionId, "", key) })
                        else -> ctx.vm.runAction(ctx.deviceId, actionId, "", key)
                    }
                }
                .padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            val tint = if (item.destructive) MaterialTheme.colorScheme.error else c.accent
            Text(item.label, fontSize = 15.sp, fontWeight = FontWeight.SemiBold, color = if (item.editable) tint else c.muted)
            item.help?.let { Text(it, fontSize = 13.sp, color = c.muted) }
            NoteLine(ctx.computer.notes[key])
        }
        if (isShare && choosing && item.editable) {
            val locale = LocalConfiguration.current.locales[0]
            val date = DateFormat.getDateInstance(DateFormat.MEDIUM, locale)
            Text(stringResource(R.string.settings_pickFile), fontSize = 13.sp, color = c.muted, modifier = Modifier.padding(horizontal = 14.dp))
            for (choice in item.choices) {
                val kind = when (choice.kind) {
                    "plan" -> stringResource(R.string.settings_kind_plan)
                    "report" -> stringResource(R.string.settings_kind_report)
                    else -> null
                }
                val meta = listOfNotNull(kind, choice.modifiedAt?.let { date.format(Date(it)) }).joinToString(" · ")
                Column(
                    Modifier.fillMaxWidth().clickable(role = Role.Button) {
                        choosing = false
                        ctx.vm.createShare(ctx.deviceId, actionId, choice.value, key)
                    }.padding(horizontal = 14.dp, vertical = 10.dp),
                ) {
                    Text(choice.label, fontSize = 15.sp, color = c.text)
                    if (meta.isNotEmpty()) Text(meta, fontSize = 13.sp, color = c.muted)
                }
            }
        }
        val link = ctx.computer.shareLink
        if (isShare && link != null) {
            HorizontalDivider(color = c.border)
            CopyRow(link)
        }
    }
}

@Composable
private fun CopyRow(link: String) {
    val c = colors
    val context = LocalContext.current
    var copied by remember(link) { mutableStateOf(false) }
    Column(
        Modifier.fillMaxWidth().clickable(role = Role.Button) {
            copyLink(context, link)
            copied = true
        }.padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Text(stringResource(R.string.settings_copyLink), fontSize = 15.sp, fontWeight = FontWeight.SemiBold, color = c.accent)
        if (copied) Text(stringResource(R.string.settings_copied), fontSize = 13.sp, color = c.muted)
    }
}

/** The link opens the share, so the clipboard is told it is sensitive (hidden from previews on Android 13+). */
private fun copyLink(context: Context, link: String) {
    val clip = ClipData.newPlainText("", link)
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
        clip.description.extras = PersistableBundle().apply { putBoolean(ClipDescription.EXTRA_IS_SENSITIVE, true) }
    }
    context.getSystemService(ClipboardManager::class.java)?.setPrimaryClip(clip)
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun ListItem(ctx: Ctx, list: SettingItem) {
    val c = colors
    Column(Modifier.fillMaxWidth().padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Label(list)
        list.rows.forEachIndexed { index, row ->
            val key = noteKey(list.id, row.rowId)
            Column(
                Modifier.fillMaxWidth().clip(FieldShape).border(1.dp, c.border, FieldShape).padding(12.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(row.label, fontSize = 15.sp, fontWeight = FontWeight.SemiBold, color = c.text)
                        row.detail?.let { Text(it, fontSize = 13.sp, color = c.muted) }
                    }
                    if (list.reorder && list.editable) {
                        val order = list.rows.map { it.rowId }
                        fun move(to: Int) {
                            val next = order.toMutableList().apply { add(to, removeAt(index)) }
                            ctx.vm.setSetting(ctx.deviceId, list.id, "", JsonArray(next.map { JsonPrimitive(it) }).toString(), key)
                        }
                        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            MoveButton("↑", stringResource(R.string.settings_moveUp), index > 0) { move(index - 1) }
                            MoveButton("↓", stringResource(R.string.settings_moveDown), index < list.rows.size - 1) { move(index + 1) }
                        }
                    }
                }
                for (field in list.fields) RowField(ctx, list, row, field, key)
                if (row.actions.isNotEmpty()) {
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        for (a in row.actions) {
                            SmallButton(a.label, {
                                val run = { ctx.vm.runAction(ctx.deviceId, a.actionId, row.rowId, key) }
                                if (a.confirmText != null) ctx.ask(Pending(a.confirmText, run)) else run()
                            }, enabled = list.editable, secondary = true, tint = if (a.destructive) MaterialTheme.colorScheme.error else null)
                        }
                    }
                }
                NoteLine(ctx.computer.notes[key])
                for (card in ctx.cardsUnder(key)) CardView(ctx, card)
            }
        }
    }
}

@Composable
private fun RowField(ctx: Ctx, list: SettingItem, row: SettingRow, field: SettingItem, key: String) {
    val value = row.values[field.id] ?: JsonNull
    ValueControl(field, value, list.editable && field.editable) {
        ctx.vm.setSetting(ctx.deviceId, "${list.id}.${field.id}", row.rowId, it, key)
    }
}

@Composable
private fun MoveButton(symbol: String, label: String, enabled: Boolean, onClick: () -> Unit) {
    val c = colors
    Box(
        Modifier.size(36.dp).alpha(if (enabled) 1f else 0.3f).clip(FieldShape).border(1.dp, c.border, FieldShape)
            .clickable(enabled = enabled, role = Role.Button, onClick = onClick)
            .semantics { contentDescription = label },
        contentAlignment = Alignment.Center,
    ) {
        Text(symbol, fontSize = 16.sp, color = c.accent, fontWeight = FontWeight.Bold)
    }
}

/** A change waiting for the user's yes, as the computer worded it. */
@Composable
private fun CardView(ctx: Ctx, card: ConfirmCard) {
    if (card.noticeOnly) {
        NoticeCard(ctx, card)
        return
    }
    val c = colors
    val note = ctx.state.cardNotes[card.confirmId]
    Column(
        // A scheme-B card's level shows only in the warning box and the main button; older cards keep their frame.
        Modifier.fillMaxWidth().card(c, BorderStroke(1.dp, if (card.neutralFrame) c.border else c.attention)).padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        card.wording.requestedByLine?.let { Text(it, fontSize = 13.sp, fontWeight = FontWeight.SemiBold, color = c.accent) }
        Text(card.title, fontSize = 16.sp, fontWeight = FontWeight.SemiBold, color = c.text)
        if (card.body.isNotEmpty()) Text(card.body, fontSize = 14.sp, color = c.text)
        card.wording.destinationLine?.let {
            Box(Modifier.fillMaxWidth().clip(ChipShape).background(c.bg).padding(10.dp)) {
                Text(it, fontSize = 14.sp, color = c.text, fontFamily = FontFamily.Monospace)
            }
        }
        val busy = note == RowNote.Sending
        // Every item starts ticked; a card sent again unchanged keeps what the user ticked.
        var ticked by remember(card) { mutableStateOf(card.items.map { it.id }.toSet()) }
        for (i in card.items) {
            if (!card.selectable) {
                Text("• ${i.label}", fontSize = 14.sp, color = c.text)
                continue
            }
            val on = i.id in ticked
            Row(
                Modifier.fillMaxWidth().toggleable(value = on, enabled = !busy, role = Role.Checkbox) { ticked = if (it) ticked + i.id else ticked - i.id },
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Checkbox(checked = on, onCheckedChange = null, enabled = !busy)
                Text(
                    i.label,
                    fontSize = 14.sp,
                    color = if (on) c.text else c.muted,
                    textDecoration = if (on) null else TextDecoration.LineThrough,
                    modifier = Modifier.padding(start = 8.dp),
                )
            }
        }
        card.wording.warning?.let { WarningBox(it) }
        NoteLine(note)
        val pick = card.selection(ticked)
        val approve = card.approveText(
            card.items.count { it.id in ticked },
            if (pick == null) stringResource(R.string.settings_approve) else stringResource(R.string.settings_approve_selected, pick.size),
        )
        CardButton(approve, primary = true, enabled = !busy && pick?.isEmpty() != true, tint = if (card.redApprove) c.danger else null) {
            ctx.vm.answerCard(card, ConfirmDecision.Approve, pick)
        }
        CardButton(card.rejectText(stringResource(R.string.settings_reject)), primary = false, enabled = !busy) { ctx.vm.answerCard(card, ConfirmDecision.Reject) }
        if (pick != null) {
            Text(stringResource(if (pick.isEmpty()) R.string.settings_card_pick_one else R.string.settings_card_unticked), fontSize = 13.sp, color = c.muted)
        }
    }
}

/**
 * A card only the computer can answer: listed with the others, greyed with a
 * dashed edge, no buttons and nothing to open.
 */
@Composable
private fun NoticeCard(ctx: Ctx, card: ConfirmCard) {
    val c = colors
    val edge = c.muted
    Column(
        Modifier.fillMaxWidth().clip(CardShape).background(c.bg)
            .drawBehind {
                drawRoundRect(
                    edge,
                    cornerRadius = CornerRadius(12.dp.toPx()),
                    style = Stroke(width = 1.dp.toPx(), pathEffect = PathEffect.dashPathEffect(floatArrayOf(6.dp.toPx(), 4.dp.toPx()))),
                )
            }
            .padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Text(
            stringResource(R.string.confirm_windowOnlyTitle),
            fontSize = 12.sp,
            fontWeight = FontWeight.SemiBold,
            color = c.muted,
            modifier = Modifier.clip(ChipShape).background(c.border).padding(horizontal = 8.dp, vertical = 3.dp),
        )
        card.wording.requestedByLine?.let { Text(it, fontSize = 13.sp, fontWeight = FontWeight.SemiBold, color = c.muted) }
        Text(card.title, fontSize = 16.sp, fontWeight = FontWeight.SemiBold, color = c.text)
        if (card.body.isNotEmpty()) Text(card.body, fontSize = 14.sp, color = c.text)
        for (i in card.items) Text("• ${i.label}", fontSize = 14.sp, color = c.text)
        Text(stringResource(R.string.confirm_windowOnlyBody), fontSize = 13.sp, color = c.muted)
        NoteLine(ctx.state.cardNotes[card.confirmId])
    }
}
