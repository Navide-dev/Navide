package dev.navide.mobile.i18n

import android.content.Context
import java.util.Locale
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonPrimitive

/**
 * The desktop's own words for pane statuses, copied from the desktop catalogs
 * into assets/paneStatus.json (same file as apps/mobile/src/i18n/generated in the removed Expo app; see git history).
 */
class StatusLabels(context: Context) {
    private val table: Map<String, Map<String, String>> = context.assets.open("paneStatus.json").use { input ->
        val root = Json.parseToJsonElement(input.readBytes().toString(Charsets.UTF_8)) as JsonObject
        root.mapValues { (_, v) -> (v as JsonObject).mapValues { it.value.jsonPrimitive.content } }
    }

    fun pickLocale(locale: Locale): String {
        val tag = locale.toLanguageTag()
        if (tag in table) return tag
        // zh-Hant-TW / zh-Hant → zh-TW; zh-Hans → zh-CN
        if (locale.language == "zh") return if (locale.script == "Hans" || (locale.script.isEmpty() && locale.country == "CN")) "zh-CN" else "zh-TW"
        return table.keys.firstOrNull { it.startsWith("${locale.language}-") } ?: FALLBACK
    }

    fun label(status: String, locale: Locale): String =
        table[pickLocale(locale)]?.get(status) ?: table[FALLBACK]?.get(status) ?: status

    private companion object {
        const val FALLBACK = "en-US"
    }
}
