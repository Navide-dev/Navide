package dev.navide.mobile.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import dev.navide.mobile.R
import dev.navide.mobile.connection.MIN_DESKTOP_VERSION

/** At the top of the panes, one per computer whose Navide is too old; in the look of the agent widgets' resync card. */
@Composable
fun DesktopTooOldCard(deviceName: String) {
    val c = colors
    Row(
        Modifier.fillMaxWidth().card(c).padding(14.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Icon(painterResource(R.drawable.aw_icon_warning), contentDescription = null, tint = c.attention, modifier = Modifier.size(28.dp))
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(stringResource(R.string.desktopTooOld_title), fontSize = 16.sp, fontWeight = FontWeight.SemiBold, color = c.text)
            Text(stringResource(R.string.desktopTooOld_body, deviceName, MIN_DESKTOP_VERSION), fontSize = 14.sp, color = c.muted)
        }
    }
}

/** In Settings, in place of a too-old computer's settings. */
@Composable
fun DesktopTooOldSettings() {
    val c = colors
    Text(
        stringResource(R.string.desktopTooOld_settings),
        fontSize = 15.sp,
        color = c.muted,
        modifier = Modifier.fillMaxWidth().card(c).padding(14.dp),
    )
}
