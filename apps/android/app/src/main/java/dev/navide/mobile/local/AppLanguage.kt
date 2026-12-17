package dev.navide.mobile.local

import java.util.Locale

/** A language the app is translated into, named in itself as language pickers do. */
data class AppLanguage(val tag: String, val name: String)

/** The desktop's languages, in the order the picker lists them (res/xml/locales_config.xml has the same set). */
val APP_LANGUAGES = listOf(
    AppLanguage("en", "English"),
    AppLanguage("zh-TW", "繁體中文"),
    AppLanguage("zh-CN", "简体中文"),
    AppLanguage("ja", "日本語"),
    AppLanguage("ko", "한국어"),
    AppLanguage("de", "Deutsch"),
    AppLanguage("fr", "Français"),
    AppLanguage("es", "Español"),
    AppLanguage("pt-BR", "Português (Brasil)"),
    AppLanguage("ru", "Русский"),
    AppLanguage("vi", "Tiếng Việt"),
)

/** The app language a locale stands for, or null when the app has none for it. */
fun appLanguageFor(locale: Locale): AppLanguage? {
    val tag = when (locale.language) {
        "zh" -> if (locale.script == "Hans" || (locale.script.isEmpty() && locale.country in setOf("CN", "SG"))) "zh-CN" else "zh-TW"
        "pt" -> "pt-BR"
        else -> locale.language
    }
    return APP_LANGUAGES.firstOrNull { it.tag == tag }
}
