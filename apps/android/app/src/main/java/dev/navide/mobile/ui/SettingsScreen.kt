package dev.navide.mobile.ui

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
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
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
import dev.navide.mobile.identity.Credential

@Composable
fun SettingsScreen(
    credential: Credential?,
    demo: MockTransport?,
    appearance: Appearance,
    onAppearance: (Appearance) -> Unit,
    onUnpair: () -> Unit,
    cloudRow: @Composable () -> Unit = {},
    phoneRows: @Composable () -> Unit = {},
    agentWidgets: @Composable () -> Unit = {},
    computerSettings: @Composable () -> Unit = {},
) {
    val c = colors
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
        credential?.desktops?.forEach { row(it.deviceName, c.text, null) }
        row(stringResource(R.string.settings_unpair), c.danger, onUnpair)
        if (demo != null) row(stringResource(R.string.settings_demoRevoke), c.accent) { demo.simulateRevoke() }
        hint(stringResource(R.string.settings_version, BuildConfig.VERSION_NAME))
    }
}

private val ChoiceShape = RoundedCornerShape(8.dp)
