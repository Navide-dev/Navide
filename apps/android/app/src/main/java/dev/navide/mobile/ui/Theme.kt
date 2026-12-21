package dev.navide.mobile.ui

import android.app.UiModeManager
import android.content.Context
import android.os.Build
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.style.LineBreak
import dev.navide.mobile.model.PaneState

/** Same colors as apps/mobile/src/ui/theme.ts in the removed Expo app (see git history). */
data class NavideColors(
    val bg: Color,
    val card: Color,
    val text: Color,
    val muted: Color,
    val border: Color,
    val accent: Color,
    val danger: Color,
    val busy: Color,
    val attention: Color,
    val idle: Color,
    val offline: Color,
) {
    fun state(state: PaneState): Color = when (state) {
        PaneState.Busy -> busy
        PaneState.Attention -> attention
        PaneState.Idle -> idle
        PaneState.Offline -> offline
    }
}

val LightColors = NavideColors(
    bg = Color(0xFFF6F6F4),
    card = Color(0xFFFFFFFF),
    text = Color(0xFF1C1C1E),
    muted = Color(0xFF6B6B70),
    border = Color(0xFFE2E2DE),
    accent = Color(0xFF2F6FED),
    danger = Color(0xFFC8382F),
    busy = Color(0xFF2F6FED),
    attention = Color(0xFFD97706),
    idle = Color(0xFF4B9E5F),
    offline = Color(0xFF9A9AA0),
)

val DarkColors = NavideColors(
    bg = Color(0xFF111113),
    card = Color(0xFF1C1C1F),
    text = Color(0xFFF2F2F4),
    muted = Color(0xFF9A9AA2),
    border = Color(0xFF2C2C31),
    accent = Color(0xFF6B9BFF),
    danger = Color(0xFFFF6B5E),
    busy = Color(0xFF6B9BFF),
    attention = Color(0xFFFBBF24),
    idle = Color(0xFF6FCF87),
    offline = Color(0xFF7A7A82),
)

/** This phone's theme choice, in the order the Settings screen lists it. */
enum class Appearance { System, Light, Dark }

/**
 * Tells the system the app's night mode (API 31+), which it keeps and uses for
 * the launch screen, so a cold start does not flash the system's theme.
 */
fun Appearance.applyNightMode(context: Context) {
    if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S) return
    val mode = when (this) {
        Appearance.System -> UiModeManager.MODE_NIGHT_AUTO
        Appearance.Light -> UiModeManager.MODE_NIGHT_NO
        Appearance.Dark -> UiModeManager.MODE_NIGHT_YES
    }
    context.getSystemService(UiModeManager::class.java).setApplicationNightMode(mode)
}

val LocalNavideColors = staticCompositionLocalOf { LightColors }

/**
 * Phrase-based line breaking (API 33+; ignored below): Japanese wraps
 * between phrases, not inside a word. Only the word break differs from
 * Compose's default.
 */
private val PhraseBreak = LineBreak.Simple.copy(wordBreak = LineBreak.WordBreak.Phrase)

private val NavideTypography = Typography().run {
    fun TextStyle.phrase() = copy(lineBreak = PhraseBreak)
    Typography(
        displayLarge = displayLarge.phrase(), displayMedium = displayMedium.phrase(), displaySmall = displaySmall.phrase(),
        headlineLarge = headlineLarge.phrase(), headlineMedium = headlineMedium.phrase(), headlineSmall = headlineSmall.phrase(),
        titleLarge = titleLarge.phrase(), titleMedium = titleMedium.phrase(), titleSmall = titleSmall.phrase(),
        bodyLarge = bodyLarge.phrase(), bodyMedium = bodyMedium.phrase(), bodySmall = bodySmall.phrase(),
        labelLarge = labelLarge.phrase(), labelMedium = labelMedium.phrase(), labelSmall = labelSmall.phrase(),
    )
}

@Composable
fun NavideTheme(dark: Boolean = isSystemInDarkTheme(), content: @Composable () -> Unit) {
    val c = if (dark) DarkColors else LightColors
    val scheme = if (dark) {
        darkColorScheme(
            primary = c.accent, onPrimary = Color.White, background = c.bg, onBackground = c.text,
            surface = c.card, onSurface = c.text, onSurfaceVariant = c.muted, outline = c.border,
            surfaceContainer = c.card, secondaryContainer = c.bg, onSecondaryContainer = c.accent, error = c.danger,
        )
    } else {
        lightColorScheme(
            primary = c.accent, onPrimary = Color.White, background = c.bg, onBackground = c.text,
            surface = c.card, onSurface = c.text, onSurfaceVariant = c.muted, outline = c.border,
            surfaceContainer = c.card, secondaryContainer = c.bg, onSecondaryContainer = c.accent, error = c.danger,
        )
    }
    CompositionLocalProvider(LocalNavideColors provides c) {
        MaterialTheme(colorScheme = scheme, typography = NavideTypography, content = content)
    }
}

val colors: NavideColors
    @Composable get() = LocalNavideColors.current
