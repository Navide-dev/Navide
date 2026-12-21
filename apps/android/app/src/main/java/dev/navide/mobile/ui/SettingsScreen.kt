package dev.navide.mobile.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.navide.mobile.BuildConfig
import dev.navide.mobile.R
import dev.navide.mobile.connection.MockTransport
import dev.navide.mobile.identity.PairedDesktop

@Composable
fun SettingsScreen(
    computers: List<PairedDesktop>,
    demo: MockTransport?,
    appearance: Appearance,
    onAppearance: (Appearance) -> Unit,
    onUnpair: () -> Unit,
    onPairAnother: () -> Unit,
    /** Unpairs one computer, by deviceId; the last one goes through [onUnpair]'s flow. */
    onUnpairOne: (String) -> Unit = {},
    /** Computers that removed this phone since the app opened: a notice each under the heading. */
    removed: List<String> = emptyList(),
    /** Computers reached without E2E, by deviceId: a note under each one's name. */
    e2eOld: Set<String> = emptySet(),
    /** Computers whose E2E key changed: a prompt to pair again under each one's name. */
    e2eKeyChanged: Set<String> = emptySet(),
    /** Computers whose pin cannot be read now: nothing is sent to them. */
    e2eUnreadable: Set<String> = emptySet(),
    /** The pairing data was rebuilt from damaged data: a notice under the heading until [onDismissE2eRebuilt]. */
    e2eRebuilt: Boolean = false,
    onDismissE2eRebuilt: () -> Unit = {},
    /** The last unpairing could not be written: a note under the unpair row. */
    unpairNotSaved: Boolean = false,
    /** Computers, by deviceId, whose own unpairing could not be written: a note under each one's name. */
    unpairNotSavedFor: Set<String> = emptySet(),
    cloudRow: @Composable () -> Unit = {},
    phoneRows: @Composable () -> Unit = {},
    agentWidgets: @Composable () -> Unit = {},
    computerSettings: @Composable () -> Unit = {},
) {
    val c = colors
    var unpairing by remember { mutableStateOf<PairedDesktop?>(null) }
    var unpairingAll by remember { mutableStateOf(false) }
    val hint = @Composable { text: String -> Text(text, fontSize = 13.sp, color = c.muted) }
    val row = @Composable { text: String, color: Color, onClick: (() -> Unit)? ->
        Text(
            text,
            fontSize = 16.sp,
            fontWeight = FontWeight.SemiBold,
            color = color,
            modifier = Modifier
                .fillMaxWidth()
                .card(c)
                .let { if (onClick != null) it.clickable(role = Role.Button, onClick = onClick) else it }
                .padding(14.dp),
        )
    }
    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text(stringResource(R.string.settings_local_title).uppercase(), fontSize = 13.sp, fontWeight = FontWeight.SemiBold, color = c.muted)
        Column(Modifier.fillMaxWidth().card(c)) {
            cloudRow()
            Column(Modifier.fillMaxWidth().padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text(stringResource(R.string.settings_local_appearance), fontSize = 16.sp, fontWeight = FontWeight.SemiBold, color = c.text)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    for (a in Appearance.entries) {
                        val on = a == appearance
                        Box(
                            Modifier.weight(1f).clip(ChoiceShape).background(if (on) c.bg else c.card)
                                .border(1.dp, if (on) c.accent else c.border, ChoiceShape)
                                .clickable(role = Role.RadioButton) { onAppearance(a) }
                                .padding(vertical = 8.dp),
                            contentAlignment = Alignment.Center,
                        ) {
                            Text(
                                stringResource(
                                    when (a) {
                                        Appearance.System -> R.string.settings_local_appearance_system
                                        Appearance.Light -> R.string.settings_local_appearance_light
                                        Appearance.Dark -> R.string.settings_local_appearance_dark
                                    },
                                ),
                                color = if (on) c.accent else c.text,
                                fontSize = 14.sp,
                                fontWeight = FontWeight.SemiBold,
                            )
                        }
                    }
                }
            }
            phoneRows()
        }
        agentWidgets()
        if (demo != null) hint(stringResource(R.string.settings_demoMode))
        computerSettings()
        Text(stringResource(R.string.settings_pairedWith).uppercase(), fontSize = 13.sp, fontWeight = FontWeight.SemiBold, color = c.muted)
        for (name in removed) {
            Text(
                stringResource(R.string.settings_revokedOne, name),
                fontSize = 16.sp,
                color = c.text,
                modifier = Modifier.fillMaxWidth().card(c, BorderStroke(1.dp, c.accent.copy(alpha = 0.5f)))
                    .background(c.accent.copy(alpha = 0.12f)).padding(14.dp),
            )
        }
        if (e2eRebuilt) {
            Row(
                Modifier.fillMaxWidth().card(c, BorderStroke(1.dp, c.accent.copy(alpha = 0.5f)))
                    .background(c.accent.copy(alpha = 0.12f)).padding(14.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Text(stringResource(R.string.e2e_rebuilt), fontSize = 16.sp, color = c.text, modifier = Modifier.weight(1f))
                Text(
                    stringResource(R.string.settings_dialog_ok),
                    fontSize = 16.sp,
                    fontWeight = FontWeight.SemiBold,
                    color = c.accent,
                    modifier = Modifier.clickable(role = Role.Button, onClick = onDismissE2eRebuilt),
                )
            }
        }
        // Every paired computer and "pair another" in one card.
        Column(Modifier.fillMaxWidth().card(c)) {
            for (d in computers) {
                Row(Modifier.fillMaxWidth().padding(14.dp), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                        Text(d.deviceName, fontSize = 16.sp, fontWeight = FontWeight.SemiBold, color = c.text)
                        if (d.deviceId in e2eOld) Text(stringResource(R.string.e2e_desktopOld), fontSize = 13.sp, color = c.muted)
                        if (d.deviceId in e2eKeyChanged) Text(stringResource(R.string.e2e_keyChanged), fontSize = 13.sp, color = c.muted)
                        if (d.deviceId in e2eUnreadable) Text(stringResource(R.string.pane_reason_e2e_unavailable), fontSize = 13.sp, color = c.muted)
                        if (d.deviceId in unpairNotSavedFor) Text(stringResource(R.string.settings_reason_failed), fontSize = 13.sp, color = c.danger)
                    }
                    // With one computer the row at the bottom already unpairs it.
                    if (computers.size > 1) {
                        Text(
                            stringResource(R.string.settings_unpairOne),
                            fontSize = 16.sp,
                            fontWeight = FontWeight.SemiBold,
                            color = c.danger,
                            modifier = Modifier.clickable(role = Role.Button) { unpairing = d },
                        )
                    }
                }
                HorizontalDivider(color = c.border)
            }
            Text(
                stringResource(R.string.settings_pairAnother),
                fontSize = 16.sp,
                fontWeight = FontWeight.SemiBold,
                color = c.accent,
                modifier = Modifier.fillMaxWidth().clickable(role = Role.Button, onClick = onPairAnother).padding(14.dp),
            )
        }
        // Unpairing asks first: the only computer as one of several, and all of them at once.
        row(stringResource(if (computers.size > 1) R.string.settings_unpairAll else R.string.settings_unpair), c.danger,
            when {
                computers.size > 1 -> { { unpairingAll = true } }
                computers.size == 1 -> { { unpairing = computers.single() } }
                else -> onUnpair
            })
        if (unpairNotSaved) Text(stringResource(R.string.settings_reason_failed), fontSize = 13.sp, color = c.danger)
        if (demo != null) row(stringResource(R.string.settings_demoRevoke), c.accent) { demo.simulateRevoke() }
        hint(stringResource(R.string.settings_version, BuildConfig.VERSION_NAME))
    }
    if (unpairingAll) {
        AlertDialog(
            onDismissRequest = { unpairingAll = false },
            containerColor = c.card,
            title = { Text(stringResource(R.string.settings_unpairAll_confirmTitle), color = c.text, fontSize = 18.sp, fontWeight = FontWeight.SemiBold) },
            text = { Text(stringResource(R.string.settings_unpairAll_confirmMessage), color = c.muted, fontSize = 15.sp) },
            confirmButton = {
                TextButton(onClick = {
                    unpairingAll = false
                    onUnpair()
                }) { Text(stringResource(R.string.settings_unpairOne_confirm), color = c.danger, fontWeight = FontWeight.SemiBold) }
            },
            dismissButton = {
                TextButton(onClick = { unpairingAll = false }) { Text(stringResource(R.string.settings_dialog_cancel), color = c.accent) }
            },
        )
    }
    unpairing?.let { d ->
        AlertDialog(
            onDismissRequest = { unpairing = null },
            containerColor = c.card,
            title = { Text(stringResource(R.string.settings_unpairOne_confirmTitle, d.deviceName), color = c.text, fontSize = 18.sp, fontWeight = FontWeight.SemiBold) },
            text = {
                val last = computers.size <= 1
                Text(stringResource(if (last) R.string.settings_unpairLast_confirmMessage else R.string.settings_unpairOne_confirmMessage), color = c.muted, fontSize = 15.sp)
            },
            confirmButton = {
                TextButton(onClick = {
                    unpairing = null
                    if (computers.size <= 1) onUnpair() else onUnpairOne(d.deviceId)
                }) { Text(stringResource(R.string.settings_unpairOne_confirm), color = c.danger, fontWeight = FontWeight.SemiBold) }
            },
            dismissButton = {
                TextButton(onClick = { unpairing = null }) { Text(stringResource(R.string.settings_dialog_cancel), color = c.accent) }
            },
        )
    }
}

private val ChoiceShape = RoundedCornerShape(8.dp)
