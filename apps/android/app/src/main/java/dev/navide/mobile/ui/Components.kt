package dev.navide.mobile.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.SwitchColors
import androidx.compose.material3.SwitchDefaults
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

/**
 * Every switch in the app. On: the accent track. Off: a muted outline and thumb
 * on a gray track, so the switch stays visible on cards (at least 3:1).
 */
@Composable
fun navideSwitchColors(): SwitchColors {
    val c = colors
    return SwitchDefaults.colors(
        checkedTrackColor = c.accent,
        checkedThumbColor = Color.White,
        disabledCheckedTrackColor = c.accent,
        uncheckedThumbColor = c.muted,
        uncheckedBorderColor = c.muted,
        uncheckedTrackColor = c.border,
    )
}

/** The bordered card every list row uses. */
fun Modifier.card(colors: NavideColors, border: BorderStroke = BorderStroke(1.dp, colors.border)): Modifier =
    this.clip(CardShape).background(colors.card).border(border, CardShape)

val FieldShape = RoundedCornerShape(10.dp)

/** A bordered text field on the page background, with a muted placeholder. */
@Composable
fun NavTextField(
    value: String,
    onValueChange: (String) -> Unit,
    placeholder: String,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    singleLine: Boolean = true,
    keyboardOptions: KeyboardOptions = KeyboardOptions.Default,
) {
    val c = colors
    BasicTextField(
        value = value,
        onValueChange = onValueChange,
        enabled = enabled,
        singleLine = singleLine,
        maxLines = if (singleLine) 1 else 6,
        keyboardOptions = keyboardOptions,
        textStyle = TextStyle(color = c.text, fontSize = 15.sp),
        cursorBrush = SolidColor(c.accent),
        modifier = modifier
            .heightIn(min = 44.dp, max = 140.dp)
            .clip(FieldShape)
            .background(c.bg)
            .border(1.dp, c.border, FieldShape)
            .semantics { contentDescription = placeholder },
        decorationBox = { inner ->
            Box(Modifier.padding(horizontal = 12.dp, vertical = 11.dp), contentAlignment = Alignment.CenterStart) {
                if (value.isEmpty()) Text(placeholder, color = c.muted, fontSize = 15.sp)
                inner()
            }
        },
    )
}

/** A compact button: filled accent, or outlined in accent when [secondary]. */
@Composable
fun SmallButton(label: String, onClick: () -> Unit, enabled: Boolean = true, secondary: Boolean = false, modifier: Modifier = Modifier, tint: Color? = null, onTint: Color? = null) {
    val c = colors
    val accent = tint ?: c.accent
    Box(
        modifier
            .heightIn(min = 44.dp)
            .alpha(if (enabled) 1f else 0.4f)
            .clip(FieldShape)
            .background(if (secondary) c.card else accent)
            .let { if (secondary) it.border(1.dp, accent, FieldShape) else it }
            .clickable(enabled = enabled, role = Role.Button, onClick = onClick)
            .padding(horizontal = 16.dp, vertical = 11.dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(label, color = if (secondary) accent else onTint ?: Color.White, fontWeight = FontWeight.Bold, fontSize = 15.sp)
    }
}
