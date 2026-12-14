package dev.navide.mobile.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

val CardShape = RoundedCornerShape(12.dp)

/** A full-width button: filled with the accent color, or quiet (accent text only). */
@Composable
fun NavButton(label: String, onClick: () -> Unit, quiet: Boolean = false, modifier: Modifier = Modifier) {
    val c = colors
    Box(
        modifier
            .fillMaxWidth()
            .clip(CardShape)
            .background(if (quiet) Color.Transparent else c.accent)
            .clickable(role = Role.Button, onClick = onClick)
            .padding(vertical = 14.dp, horizontal = 22.dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(label, color = if (quiet) c.accent else Color.White, fontSize = 16.sp, fontWeight = FontWeight.SemiBold)
    }
}

/** The bordered card every list row uses. */
fun Modifier.card(colors: NavideColors, border: BorderStroke = BorderStroke(1.dp, colors.border)): Modifier =
    this.clip(CardShape).background(colors.card).border(border, CardShape)
