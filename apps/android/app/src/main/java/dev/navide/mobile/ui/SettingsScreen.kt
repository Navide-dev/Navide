package dev.navide.mobile.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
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
fun SettingsScreen(credential: Credential?, demo: MockTransport?, onUnpair: () -> Unit) {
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
        if (demo != null) hint(stringResource(R.string.settings_demoMode))
        Text(stringResource(R.string.settings_pairedWith).uppercase(), fontSize = 13.sp, fontWeight = FontWeight.SemiBold, color = c.muted)
        credential?.desktops?.forEach { row(it.deviceName, c.text, null) }
        hint(stringResource(R.string.settings_unpairHint))
        row(stringResource(R.string.settings_unpair), c.danger, onUnpair)
        if (demo != null) row(stringResource(R.string.settings_demoRevoke), c.accent) { demo.simulateRevoke() }
        hint(stringResource(R.string.settings_version, BuildConfig.VERSION_NAME))
    }
}
