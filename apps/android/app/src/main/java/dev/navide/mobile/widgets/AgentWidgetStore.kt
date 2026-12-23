package dev.navide.mobile.widgets

import java.io.File
import java.text.Collator
import java.util.Locale
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject

/** What the phone knows about a widget beyond its definition. */
@Serializable
data class AgentWidgetMeta(
    /** The computer that published it (`deviceId`). */
    val by: String? = null,
    /** The pane and CLI that made it, as the computer reported them. */
    val agent: String? = null,
    /** When it last changed, in ms. */
    val updatedAt: Long = System.currentTimeMillis(),
)

/** A widget this phone holds, for the list, the widget's page and the picker. */
data class HeldAgentWidget(val id: String, val title: String, val parse: AgentWidgetParse, val meta: AgentWidgetMeta?) {
    /** The home-screen sizes it lays out (Android has no lock screen). */
    val sizes: List<AgentWidgetSize>
        get() = when (parse) {
            is AgentWidgetParse.Widget -> listOf(AgentWidgetSize.Small, AgentWidgetSize.Medium).filter { it in parse.definition.layouts }
            else -> listOf(AgentWidgetSize.Small)
        }
}

/**
 * The agent widgets this phone holds, in the app's private files: one file per
 * widget as received (in `widgets/`), its latest data update and where it came from, the
 * key-value values they read, and which home-screen widget shows which.
 * Written by the app and read by the widget, in the same process.
 */
class AgentWidgetStore(val directory: File) {
    private val json = Json { ignoreUnknownKeys = true }

    private val widgets = File(directory, WIDGETS)

    init {
        // Earlier builds kept `<id>.json`, `.meta` and `.data` beside the
        // store's own files, which a widget id such as `kv-values` could name.
        for (name in directory.list() ?: emptyArray()) {
            if (name == KV || name == PLACEMENTS) continue
            val ext = listOf(".json", ".meta", ".data").firstOrNull { name.endsWith(it) } ?: continue
            if (!isAgentWidgetId(name.removeSuffix(ext))) continue
            widgets.mkdirs()
            File(directory, name).renameTo(File(widgets, name))
        }
    }

    /** Widgets' files are in `widgets/`, apart from the store's other files. */
    // Null for anything that is not a widget id, so "../x" never becomes a path.
    private fun file(id: String) = if (isAgentWidgetId(id)) File(widgets, "$id.json") else null
    private fun metaFile(id: String) = if (isAgentWidgetId(id)) File(widgets, "$id.meta") else null
    private fun dataFile(id: String) = if (isAgentWidgetId(id)) File(widgets, "$id.data") else null
    private val kvFile get() = File(directory, KV)
    private val placementsFile get() = File(directory, PLACEMENTS)

    /** Every widget held, by file name, with how each parsed. */
    fun all(): List<AgentWidgetParse> =
        (widgets.list() ?: emptyArray()).filter { it.endsWith(".json") }.map { it.removeSuffix(".json") }.filter { isAgentWidgetId(it) }.sorted()
            .mapNotNull { id -> runCatching { file(id)?.readBytes() }.getOrNull()?.let { withData(it, id) } }
            .map(::parseAgentWidget)

    fun load(id: String): AgentWidgetParse? {
        val bytes = runCatching { file(id)?.readBytes() }.getOrNull() ?: return null
        return parseAgentWidget(withData(bytes, id))
    }

    /** What the widgets held take up on this phone, in bytes (the demo's room). */
    fun heldBytes(): Long = widgets.walk().filter { it.isFile }.sumOf { it.length() }

    /** Every widget held as the list shows it, in title order. */
    fun held(locale: Locale = Locale.getDefault()): List<HeldAgentWidget> {
        val collator = Collator.getInstance(locale)
        return all().mapNotNull { p ->
            when (p) {
                is AgentWidgetParse.Widget -> HeldAgentWidget(p.definition.id, p.definition.title, p, meta(p.definition.id))
                is AgentWidgetParse.NeedsUpdate -> HeldAgentWidget(p.id, p.title, p, meta(p.id))
                is AgentWidgetParse.Invalid -> null
            }
        }.sortedWith { a, b -> collator.compare(a.title, b.title) }
    }

    /** The definition with `data` replaced by the latest data update, if one arrived after it. */
    private fun withData(bytes: ByteArray, id: String): ByteArray {
        val update = runCatching { dataFile(id)?.readText() }.getOrNull() ?: return bytes
        return try {
            val o = Json.parseToJsonElement(bytes.toString(Charsets.UTF_8)) as? JsonObject ?: return bytes
            val data = Json.parseToJsonElement(update)
            Json.encodeToString(JsonElement.serializer(), JsonObject(o + ("data" to data))).toByteArray(Charsets.UTF_8)
        } catch (_: Exception) {
            bytes
        }
    }

    /** Keeps a widget's latest data update (the JSON text of its `data` object); a newer definition replaces it. */
    fun saveData(id: String, data: String) {
        dataFile(id)?.let { write(it, data.toByteArray(Charsets.UTF_8)) }
    }

    /** Replaces every key-value value the widgets read, by key (without `kv:`). */
    fun saveKVValues(values: Map<String, JsonElement>) {
        write(kvFile, Json.encodeToString(JsonElement.serializer(), JsonObject(values)).toByteArray(Charsets.UTF_8))
    }

    /** Keeps a definition that parses as a widget or a newer version; false otherwise or when full. */
    fun save(bytes: ByteArray, meta: AgentWidgetMeta = AgentWidgetMeta()): Boolean {
        val id = when (val p = parseAgentWidget(bytes)) {
            is AgentWidgetParse.Widget -> p.definition.id
            is AgentWidgetParse.NeedsUpdate -> p.id
            is AgentWidgetParse.Invalid -> return false
        }
        val target = file(id) ?: return false
        if (!target.exists() && all().size >= AgentWidgetLimits.WIDGETS_PER_ACCOUNT) return false
        if (!write(target, bytes)) return false
        dataFile(id)?.delete()
        saveMeta(id, meta)
        return true
    }

    fun saveMeta(id: String, meta: AgentWidgetMeta) {
        metaFile(id)?.let { write(it, json.encodeToString(AgentWidgetMeta.serializer(), meta).toByteArray(Charsets.UTF_8)) }
    }

    /** Who made a widget and when it last changed, as far as this phone knows. */
    fun meta(id: String): AgentWidgetMeta? {
        val f = metaFile(id) ?: return null
        return runCatching { json.decodeFromString(AgentWidgetMeta.serializer(), f.readText()) }.getOrNull()
    }

    fun remove(id: String) {
        for (f in listOfNotNull(file(id), metaFile(id), dataFile(id))) f.delete()
    }

    /** Every widget, its data, the key-value values and the sync state go; which home-screen widget showed which stays. */
    fun clear() {
        for (f in directory.listFiles() ?: emptyArray()) if (f.name != PLACEMENTS) f.deleteRecursively()
    }

    fun kvValue(ref: String?): JsonElement? {
        if (ref == null) return null
        val values = runCatching { Json.parseToJsonElement(kvFile.readText()) as? JsonObject }.getOrNull() ?: return null
        return values[ref.removePrefix("kv:")]
    }

    /** Which agent widget each home-screen widget shows, by appWidgetId. */
    fun placements(): Map<Int, String> = runCatching {
        json.decodeFromString<Map<String, String>>(placementsFile.readText()).mapNotNull { (k, v) -> k.toIntOrNull()?.let { it to v } }.toMap()
    }.getOrDefault(emptyMap())

    /** Sets (or with null, clears) the agent widget a home-screen widget shows. */
    fun place(appWidgetId: Int, id: String?) {
        val next = placements().toMutableMap()
        if (id == null) next.remove(appWidgetId) else next[appWidgetId] = id
        write(placementsFile, json.encodeToString(next.mapKeys { it.key.toString() }).toByteArray(Charsets.UTF_8))
    }

    /** Written beside the file and moved over it, so a reader never sees half a file. */
    private fun write(target: File, bytes: ByteArray): Boolean = try {
        target.parentFile?.mkdirs()
        val tmp = File(target.parentFile, target.name + ".tmp")
        tmp.writeBytes(bytes)
        tmp.renameTo(target) || run {
            target.delete()
            tmp.renameTo(target)
        }
    } catch (_: Exception) {
        false
    }

    companion object {
        const val DIRECTORY = "agent-widgets"
        private const val KV = "kv-values.json"
        private const val PLACEMENTS = "placements.json"

        private const val WIDGETS = "widgets"
    }
}
