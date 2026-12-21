package dev.navide.mobile.widgets

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.doubleOrNull

// An agent widget: a home-screen widget an agent on the computer described as
// data (protocol.md, "Agent widgets"). The phone draws it with its own views
// and never runs, loads or opens anything a definition names. What it does not
// recognise it leaves out; a definition over any limit is not drawn at all.

/** The sizes a definition may lay out. Android has no lock-screen widgets and never draws [LockRect]. */
enum class AgentWidgetSize(val key: String) {
    Small("small"), Medium("medium"), LockRect("lockRect");

    companion object {
        fun of(key: String): AgentWidgetSize? = entries.firstOrNull { it.key == key }
    }
}

/**
 * Where a bound value comes from: `$` (the data in force) or `@` (a list row),
 * then `.name` and `[n]` steps.
 */
data class WPath(val row: Boolean, val steps: List<Step>) {
    sealed interface Step {
        data class Key(val name: String) : Step
        data class Index(val index: Int) : Step
    }

    fun resolve(data: JsonElement, rowValue: JsonElement?): JsonElement? {
        var v: JsonElement? = if (row) rowValue else data
        for (step in steps) {
            v = when (step) {
                is Step.Key -> (v as? JsonObject)?.get(step.name)
                is Step.Index -> (v as? JsonArray)?.getOrNull(step.index)
            }
        }
        return v
    }

    companion object {
        private val NAME = Regex("[A-Za-z_][A-Za-z0-9_]{0,39}")

        /** Parses `^[$@](\.[A-Za-z_][A-Za-z0-9_]{0,39}|\[[0-9]{1,2}\]){0,6}$`, or null. */
        fun parse(text: String): WPath? {
            if (text.isEmpty() || (text[0] != '$' && text[0] != '@')) return null
            val steps = mutableListOf<Step>()
            var i = 1
            while (i < text.length) {
                when (text[i]) {
                    '.' -> {
                        var end = i + 1
                        while (end < text.length && (text[end].isAsciiLetterOrDigit() || text[end] == '_')) end++
                        val name = text.substring(i + 1, end)
                        if (!NAME.matches(name)) return null
                        steps += Step.Key(name)
                        i = end
                    }
                    '[' -> {
                        var end = i + 1
                        while (end < text.length && text[end] in '0'..'9') end++
                        val digits = text.substring(i + 1, end)
                        if (digits.length !in 1..2 || end >= text.length || text[end] != ']') return null
                        steps += Step.Index(digits.toInt())
                        i = end + 1
                    }
                    else -> return null
                }
            }
            return if (steps.size <= 6) WPath(text[0] == '@', steps) else null
        }

        private fun Char.isAsciiLetterOrDigit() = this in 'a'..'z' || this in 'A'..'Z' || this in '0'..'9'
    }
}

/** A literal or a bound value. */
sealed interface WValue<out T> {
    data class Literal<T>(val value: T) : WValue<T>
    data class Bound(val path: WPath) : WValue<Nothing>
}

enum class WColor { Default, Secondary, Accent, Success, Warning, Danger }
enum class WTextStyle { Title, Headline, Body, Caption, Footnote }
enum class WAlign { Start, Center, End }
enum class WSpacing { None, S, M, L }
enum class WNumberFormat { Plain, Percent, Compact, Duration }

/** The icon set (protocol.md, "Icons"), by name. Each is a Material Symbol drawn as a vector in res/drawable. */
val agentWidgetIconNames: List<String> = listOf(
    "check", "cross", "warning", "info", "clock", "calendar", "bolt", "flame", "star", "heart", "bell", "chart",
    "list", "terminal", "cloud", "download", "upload", "play", "pause", "stop", "person", "folder", "cpu", "battery",
)

sealed interface WNode {
    enum class Axis { V, H, Z }

    data class Stack(val axis: Axis, val children: List<WNode>, val spacing: WSpacing, val align: WAlign) : WNode
    data object Spacer : WNode
    data object Divider : WNode
    data class Text(val value: WValue<String>, val style: WTextStyle, val color: WColor, val lines: Int, val align: WAlign) : WNode
    data class Number(
        val value: WValue<Double>,
        val format: WNumberFormat,
        val decimals: Int,
        val unit: String?,
        val style: WTextStyle,
        val color: WColor,
    ) : WNode
    data class Icon(val name: String, val size: WSpacing, val color: WColor) : WNode
    data class Badge(val value: WValue<String>, val color: WColor) : WNode
    data class Progress(val value: WValue<Double>, val circular: Boolean, val color: WColor) : WNode
    data class Gauge(val value: WValue<Double>, val min: Double, val max: Double, val label: String?, val color: WColor) : WNode
    data class Chart(val bars: Boolean, val values: WValue<List<Double>>, val min: Double?, val max: Double?, val color: WColor) : WNode
    data class ListNode(val path: WPath, val item: WNode, val max: Int) : WNode
}

data class TimelineEntry(val at: Long, val data: JsonObject)

data class AgentWidgetDefinition(
    val id: String,
    val title: String,
    val layouts: Map<AgentWidgetSize, WNode>,
    val data: JsonObject,
    val dataRef: String?,
    val timeline: List<TimelineEntry>,
    /** Where a tap on the whole widget leads (always a navide:// route). */
    val route: String,
) {
    /** The data the layouts bind to at [now]: the last timeline entry that has begun, else the key-value value, else `data`. */
    fun dataInForce(now: Long, kvValue: JsonElement?): JsonElement =
        timeline.lastOrNull { it.at <= now }?.data ?: kvValue ?: data
}

/** What a definition turned into on the phone. */
sealed interface AgentWidgetParse {
    /**
     * Drawable. [leftOut] lists what the phone left out or replaced with a
     * default (refusal codes as in protocol.md "Limits"); a producer would have
     * refused the definition for any of them.
     */
    data class Widget(val definition: AgentWidgetDefinition, val leftOut: List<String> = emptyList()) : AgentWidgetParse

    /** A newer format than this app draws. */
    data class NeedsUpdate(val id: String, val title: String) : AgentWidgetParse

    /** Over a limit, or not a definition at all: drawn as nothing. */
    data class Invalid(val code: String) : AgentWidgetParse
}

object AgentWidgetLimits {
    const val DEFINITION_BYTES = 32 * 1024
    const val DATA_BYTES = 16 * 1024
    const val TIMELINE_BYTES = 32 * 1024
    const val TIMELINE_ENTRIES = 24
    const val NODES_PER_LAYOUT = 50
    const val DEPTH = 6
    const val STRING = 200
    const val TITLE = 40
    const val SHORT = 8
    const val CHILDREN = 12
    const val LIST_ROWS = 10
    const val CHART_VALUES = 30
    const val WIDGETS_PER_ACCOUNT = 50
}

private val ID = Regex("^[a-z0-9][a-z0-9-]{0,39}$")

/** A widget id as the format allows it; nothing else is ever used as a file name. */
fun isAgentWidgetId(id: String): Boolean = ID.matches(id)
private val DATA_REF = Regex("^kv:[a-z0-9][a-z0-9._/-]{0,63}$")
private val ROUTE = Regex("^navide://(panes|notifications|pane/(?:[A-Za-z0-9._~-]|%[0-9A-Fa-f]{2}){1,1024}|widget/[a-z0-9][a-z0-9-]{0,39})$")
private const val PANE_ROUTE = "navide://pane/"

/** The routes a widget may lead to (protocol.md, "Tap"), or null. Nothing else is ever opened. */
fun agentWidgetRoute(text: String): String? =
    text.takeIf { ROUTE.matches(it) && (!it.startsWith(PANE_ROUTE) || paneKeyOfRoute(it) != null) }

/** `navide://pane/<paneKey>`: every byte but ASCII `A–Z a–z 0–9 - . _ ~` percent-encoded. */
fun paneRoute(paneKey: String): String = PANE_ROUTE + paneKey.toByteArray(Charsets.UTF_8).joinToString("") { b ->
    val c = (b.toInt() and 0xff).toChar()
    if (c.isUnreservedAscii()) c.toString() else "%%%02X".format(b.toInt() and 0xff)
}

private fun Char.isUnreservedAscii(): Boolean = this in 'A'..'Z' || this in 'a'..'z' || this in '0'..'9' || this in "-._~"

/**
 * The paneKey a pane route carries: its percent-decoding as strict UTF-8,
 * exactly three non-empty parts (deviceId, workspace, paneName) split by NUL,
 * and no other control character. Null for anything else.
 */
fun paneKeyOfRoute(route: String): String? {
    if (!route.startsWith(PANE_ROUTE)) return null
    val text = route.removePrefix(PANE_ROUTE)
    val bytes = java.io.ByteArrayOutputStream()
    var i = 0
    while (i < text.length) {
        if (text[i] == '%') {
            val hi = text.getOrNull(i + 1)?.digitToIntOrNull(16) ?: return null
            val lo = text.getOrNull(i + 2)?.digitToIntOrNull(16) ?: return null
            bytes.write(hi * 16 + lo)
            i += 3
        } else {
            if (!text[i].isUnreservedAscii()) return null
            bytes.write(text[i].code)
            i++
        }
    }
    val key = runCatching {
        Charsets.UTF_8.newDecoder()
            .onMalformedInput(java.nio.charset.CodingErrorAction.REPORT)
            .onUnmappableCharacter(java.nio.charset.CodingErrorAction.REPORT)
            .decode(java.nio.ByteBuffer.wrap(bytes.toByteArray())).toString()
    }.getOrNull() ?: return null
    val parts = key.split('\u0000')
    if (parts.size != 3 || parts.any { it.isEmpty() || it.any(Char::isISOControl) }) return null
    return key
}

fun parseAgentWidget(bytes: ByteArray): AgentWidgetParse = parse(bytes).first

fun parseAgentWidget(text: String): AgentWidgetParse = parseAgentWidget(text.toByteArray(Charsets.UTF_8))

/**
 * What a producer checks (widget.schema.json plus protocol.md "Limits"): null
 * when the definition conforms, else the first refusal code. The phone itself
 * is lenient (it leaves out what it does not recognise), see [parseAgentWidget].
 */
fun validateAgentWidget(bytes: ByteArray): String? {
    val (p, leftOut) = parse(bytes)
    return leftOut.firstOrNull() ?: when (p) {
        is AgentWidgetParse.Widget -> null
        is AgentWidgetParse.NeedsUpdate -> "bad_version"
        is AgentWidgetParse.Invalid -> p.code
    }
}

private fun parse(bytes: ByteArray): Pair<AgentWidgetParse, List<String>> {
    if (bytes.size > AgentWidgetLimits.DEFINITION_BYTES) return AgentWidgetParse.Invalid("too_large") to emptyList()
    val o = try {
        Json.parseToJsonElement(bytes.toString(Charsets.UTF_8)) as? JsonObject
    } catch (_: Exception) {
        null
    } ?: return AgentWidgetParse.Invalid("not_json") to emptyList()
    val parser = AgentWidgetParser()
    return parser.definition(o) to parser.leftOut
}

internal fun JsonElement?.str(): String? = (this as? JsonPrimitive)?.takeIf { it.isString }?.content
internal fun JsonElement?.num(): Double? = (this as? JsonPrimitive)?.takeIf { !it.isString }?.doubleOrNull
internal fun JsonElement?.int(): Int? = num()?.takeIf { it == Math.rint(it) && kotlin.math.abs(it) < 1e9 }?.toInt()
internal fun JsonElement?.long(): Long? = num()?.takeIf { it == Math.rint(it) && kotlin.math.abs(it) < 1e15 }?.toLong()

/** Bytes of the JSON text of [v]. */
internal fun jsonSize(v: JsonElement): Int = Json.encodeToString(JsonElement.serializer(), v).toByteArray(Charsets.UTF_8).size

/** No control characters but `\n`. */
internal fun plain(s: String): Boolean = s.none { (it < ' ' && it != '\n') || it == '\u007F' }

private fun chars(s: String): Int = s.codePointCount(0, s.length)

private class Over(val code: String) : Exception(code)

private class AgentWidgetParser {
    val leftOut = mutableListOf<String>()

    private fun note(code: String) {
        leftOut += code
    }

    private inline fun <reified E : Enum<E>> enumOf(o: JsonObject, key: String, default: E, code: String = "bad_node"): E {
        val raw = o[key] ?: return default
        val found = raw.str()?.let { s -> enumValues<E>().firstOrNull { it.name.lowercase() == s } }
        if (found == null) note(code)
        return found ?: default
    }

    fun definition(o: JsonObject): AgentWidgetParse {
        val id = o["id"].str()?.takeIf { ID.matches(it) } ?: return AgentWidgetParse.Invalid("bad_id")
        val title = o["title"].str()?.takeIf { chars(it) in 1..AgentWidgetLimits.TITLE && plain(it) }
            ?: return AgentWidgetParse.Invalid("bad_title")
        val v = o["v"].int()?.takeIf { it >= 1 } ?: return AgentWidgetParse.Invalid("bad_version")
        if (v > 1) return AgentWidgetParse.NeedsUpdate(id, title)
        return try {
            val layouts = linkedMapOf<AgentWidgetSize, WNode>()
            val raw = o["layouts"] as? JsonObject
            if (raw == null) note("no_layout")
            for ((key, value) in raw ?: JsonObject(emptyMap())) {
                val size = AgentWidgetSize.of(key)
                if (size == null) {
                    note("bad_node")
                    continue
                }
                val count = intArrayOf(0)
                check(value, 1, count)
                node(value)?.let { layouts[size] = it }
            }
            if (layouts.isEmpty()) return AgentWidgetParse.Invalid("no_layout")
            val data = when (val d = o["data"]) {
                null -> JsonObject(emptyMap())
                is JsonObject -> d
                else -> JsonObject(emptyMap()).also { note("bad_data") }
            }
            if (jsonSize(data) > AgentWidgetLimits.DATA_BYTES) return AgentWidgetParse.Invalid("too_large")
            val timeline = mutableListOf<TimelineEntry>()
            when (val entries = o["timeline"]) {
                null -> Unit
                is JsonArray -> {
                    if (entries.size > AgentWidgetLimits.TIMELINE_ENTRIES || jsonSize(entries) > AgentWidgetLimits.TIMELINE_BYTES) {
                        return AgentWidgetParse.Invalid("too_large")
                    }
                    for (e in entries) {
                        val at = (e as? JsonObject)?.get("at").long()
                        val d = (e as? JsonObject)?.get("data") as? JsonObject
                        if (at == null || at < 0 || d == null || (timeline.lastOrNull()?.let { it.at >= at } == true)) {
                            return AgentWidgetParse.Invalid("bad_timeline")
                        }
                        if (jsonSize(d) > AgentWidgetLimits.DATA_BYTES) return AgentWidgetParse.Invalid("too_large")
                        timeline += TimelineEntry(at, d)
                    }
                }
                else -> return AgentWidgetParse.Invalid("bad_timeline")
            }
            val dataRef = o["dataRef"]?.let { ref -> ref.str()?.takeIf { DATA_REF.matches(it) } ?: null.also { note("bad_data_ref") } }
            val route = o["tap"]?.let { tap ->
                (tap as? JsonObject)?.get("route").str()?.let(::agentWidgetRoute) ?: null.also { note("bad_route") }
            } ?: "navide://widget/$id"
            AgentWidgetParse.Widget(AgentWidgetDefinition(id, title, layouts, data, dataRef, timeline, route), leftOut.toList())
        } catch (over: Over) {
            AgentWidgetParse.Invalid(over.code)
        }
    }

    /** The limits that keep a whole widget from being drawn: size of the tree and of its strings and arrays. */
    private fun check(v: JsonElement, depth: Int, count: IntArray) {
        val o = v as? JsonObject ?: return
        count[0]++
        if (count[0] > AgentWidgetLimits.NODES_PER_LAYOUT) throw Over("too_many_nodes")
        if (depth > AgentWidgetLimits.DEPTH) throw Over("too_deep")
        for ((key, value) in o) {
            val s = value.str()
            when {
                s != null -> {
                    val limit = if (key == "unit" || key == "label") AgentWidgetLimits.SHORT else AgentWidgetLimits.STRING
                    if (chars(s) > limit || !plain(s)) throw Over("too_large")
                }
                key == "children" && value is JsonArray -> {
                    if (value.size > AgentWidgetLimits.CHILDREN) throw Over("too_many_nodes")
                    for (c in value) check(c, depth + 1, count)
                }
                key == "item" -> check(value, depth + 1, count)
                key == "values" && value is JsonArray -> if (value.size > AgentWidgetLimits.CHART_VALUES) throw Over("too_large")
                key == "max" && o["type"].str() == "list" -> {
                    val n = value.num()
                    if (n != null && n > AgentWidgetLimits.LIST_ROWS) throw Over("too_large")
                }
            }
        }
    }

    /** One node, or null to leave it out. */
    private fun node(v: JsonElement): WNode? {
        val o = v as? JsonObject
        val type = o?.get("type").str()
        if (o == null || type == null) return null.also { note("bad_node") }
        val color = if (type in COLORED) enumOf(o, "color", WColor.Default, "bad_color") else WColor.Default
        val style = if (type == "text" || type == "number") enumOf(o, "style", WTextStyle.Body) else WTextStyle.Body
        return when (type) {
            "vstack", "hstack", "zstack" -> {
                val raw = o["children"] as? JsonArray
                if (raw == null || raw.isEmpty()) note("bad_node")
                val children = raw.orEmpty().mapNotNull(::node)
                val spacing = enumOf(o, "spacing", WSpacing.S)
                val align = enumOf(o, "align", WAlign.Center)
                if (children.isEmpty()) return null
                val axis = when (type) {
                    "vstack" -> WNode.Axis.V
                    "hstack" -> WNode.Axis.H
                    else -> WNode.Axis.Z
                }
                WNode.Stack(axis, children, spacing, align)
            }
            "spacer" -> WNode.Spacer
            "divider" -> WNode.Divider
            "text" -> {
                val value = text(o) ?: return null
                val lines = o["lines"]?.let { l -> l.int()?.takeIf { it in 1..3 } ?: 1.also { note("bad_node") } } ?: 1
                WNode.Text(value, style, color, lines, enumOf(o, "align", WAlign.Start))
            }
            "number" -> {
                val value = number(o) ?: return null
                val decimals = o["decimals"]?.let { d -> d.int()?.takeIf { it in 0..2 } ?: 0.also { note("bad_node") } } ?: 0
                val unit = o["unit"]?.let { u -> u.str() ?: null.also { note("bad_node") } }
                WNode.Number(value, enumOf(o, "format", WNumberFormat.Plain), decimals, unit, style, color)
            }
            "icon" -> {
                val name = o["name"].str()?.takeIf { it in agentWidgetIconNames } ?: return null.also { note("bad_icon") }
                WNode.Icon(name, enumOf(o, "size", WSpacing.M), color)
            }
            "badge" -> text(o)?.let { WNode.Badge(it, color) }
            "progress" -> {
                val value = number(o) ?: return null
                val variant = o["variant"]?.let { x -> x.str()?.takeIf { it == "linear" || it == "circular" } ?: "linear".also { note("bad_node") } }
                WNode.Progress(value, variant == "circular", color)
            }
            "gauge" -> {
                val value = number(o) ?: return null
                val lo = optNumber(o, "min") ?: 0.0
                val hi = optNumber(o, "max") ?: 1.0
                if (lo >= hi) return null.also { note("bad_node") }
                val label = o["label"]?.let { l -> l.str() ?: null.also { note("bad_node") } }
                WNode.Gauge(value, lo, hi, label, color)
            }
            "chart" -> {
                val kind = o["kind"].str()?.takeIf { it == "line" || it == "bar" } ?: return null.also { note("bad_node") }
                val bind = o["bind"]
                val raw = o["values"]
                val values: WValue<List<Double>> = when {
                    raw == null && bind != null ->
                        WValue.Bound(bind.str()?.let(WPath::parse) ?: return null.also { note("bad_bind") })
                    raw is JsonArray && bind == null && raw.size >= 2 -> {
                        val n = raw.mapNotNull { it.num() }
                        if (n.size != raw.size) return null.also { note("bad_node") }
                        WValue.Literal(n)
                    }
                    else -> return null.also { note("bad_node") }
                }
                WNode.Chart(kind == "bar", values, optNumber(o, "min"), optNumber(o, "max"), color)
            }
            "list" -> {
                val path = o["bind"].str()?.let(WPath::parse) ?: return null.also { note("bad_bind") }
                val item = o["item"]?.let(::node) ?: return null.also { if (o["item"] == null) note("bad_node") }
                val max = o["max"]?.let { m -> m.int()?.takeIf { it >= 1 } ?: AgentWidgetLimits.LIST_ROWS.also { note("bad_node") } }
                    ?: AgentWidgetLimits.LIST_ROWS
                WNode.ListNode(path, item, max.coerceIn(1, AgentWidgetLimits.LIST_ROWS))
            }
            else -> null.also { note("bad_node") }
        }
    }

    private fun optNumber(o: JsonObject, key: String): Double? = o[key]?.let { x -> x.num() ?: null.also { note("bad_node") } }

    /** `text` or `bind`, exactly one. */
    private fun text(o: JsonObject): WValue<String>? {
        val t = o["text"]
        val b = o["bind"]
        return when {
            t != null && b == null -> t.str()?.let { WValue.Literal(it) } ?: null.also { note("bad_node") }
            t == null && b != null -> b.str()?.let(WPath::parse)?.let { WValue.Bound(it) } ?: null.also { note("bad_bind") }
            else -> null.also { note("bad_node") }
        }
    }

    /** `value` or `bind`, exactly one. */
    private fun number(o: JsonObject): WValue<Double>? {
        val n = o["value"]
        val b = o["bind"]
        return when {
            n != null && b == null -> n.num()?.let { WValue.Literal(it) } ?: null.also { note("bad_node") }
            n == null && b != null -> b.str()?.let(WPath::parse)?.let { WValue.Bound(it) } ?: null.also { note("bad_bind") }
            else -> null.also { note("bad_node") }
        }
    }

    private companion object {
        val COLORED = setOf("text", "number", "icon", "badge", "progress", "gauge", "chart")
    }
}
