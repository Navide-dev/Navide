package dev.navide.mobile.widgets

import java.text.NumberFormat
import java.util.Locale
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement

// What the renderer needs that does not touch Android views: bound values,
// numbers in the phone's language, chart levels, the layout for a size, and
// how big a drawn image may be.

/** A bound or literal string; a bound number is shown as a plain number. Null leaves the node out. */
fun resolveString(v: WValue<String>, data: JsonElement, row: JsonElement?, locale: Locale): String? = when (v) {
    is WValue.Literal -> v.value
    is WValue.Bound -> {
        val found = v.path.resolve(data, row)
        found.str()?.let { s -> s.take(AgentWidgetLimits.STRING) }
            ?: found.num()?.let { n -> agentWidgetNumber(n, WNumberFormat.Plain, if (n == Math.rint(n)) 0 else 2, null, locale) }
    }
}

fun resolveNumber(v: WValue<Double>, data: JsonElement, row: JsonElement?): Double? = when (v) {
    is WValue.Literal -> v.value
    is WValue.Bound -> v.path.resolve(data, row).num()
}

/** A chart's values: 2–30 numbers, or null to leave the chart out. */
fun resolveNumbers(v: WValue<List<Double>>, data: JsonElement, row: JsonElement?): List<Double>? = when (v) {
    is WValue.Literal -> v.value
    is WValue.Bound -> {
        val a = v.path.resolve(data, row) as? JsonArray
        if (a == null || a.size !in 2..AgentWidgetLimits.CHART_VALUES) {
            null
        } else {
            a.mapNotNull { it.num() }.takeIf { it.size == a.size }
        }
    }
}

/** The rows a list shows. */
fun resolveRows(node: WNode.ListNode, data: JsonElement, row: JsonElement?): List<JsonElement>? =
    (node.path.resolve(data, row) as? JsonArray)?.take(node.max)

/**
 * Formats compact numbers and durations in the phone's language. On the phone
 * it is ICU (`IcuNumbers`); without one (JVM tests) a plain fallback is used.
 */
interface WidgetNumbers {
    fun compact(n: Double, decimals: Int, locale: Locale): String
    fun duration(seconds: Double, locale: Locale): String
}

/** A number as the widget shows it, in the app's language. */
fun agentWidgetNumber(n: Double, format: WNumberFormat, decimals: Int, unit: String?, locale: Locale, numbers: WidgetNumbers? = null): String {
    val text = when (format) {
        WNumberFormat.Plain -> NumberFormat.getNumberInstance(locale).apply {
            minimumFractionDigits = decimals
            maximumFractionDigits = decimals
        }.format(n)
        WNumberFormat.Percent -> NumberFormat.getPercentInstance(locale).apply {
            minimumFractionDigits = decimals
            maximumFractionDigits = decimals
        }.format(n)
        WNumberFormat.Compact -> numbers?.compact(n, decimals, locale) ?: compactFallback(n, decimals, locale)
        WNumberFormat.Duration -> numbers?.duration(max(n, 0.0), locale) ?: durationFallback(max(n, 0.0))
    }
    return if (unit.isNullOrEmpty()) text else "$text $unit"
}

private fun compactFallback(n: Double, decimals: Int, locale: Locale): String {
    val (scaled, suffix) = when {
        abs(n) >= 1e9 -> n / 1e9 to "B"
        abs(n) >= 1e6 -> n / 1e6 to "M"
        abs(n) >= 1e3 -> n / 1e3 to "K"
        else -> n to ""
    }
    val f = NumberFormat.getNumberInstance(locale).apply {
        minimumFractionDigits = 0
        maximumFractionDigits = max(decimals, 1)
    }
    return f.format(scaled) + suffix
}

/** At most two units, largest first: `1h 20m`, `42s`. */
private fun durationFallback(seconds: Double): String {
    val s = seconds.roundToInt()
    val parts = listOf(s / 3600 to "h", s % 3600 / 60 to "m", s % 60 to "s").dropWhile { it.first == 0 }.take(2).filter { it.first > 0 }
    return if (parts.isEmpty()) "0s" else parts.joinToString(" ") { "${it.first}${it.second}" }
}

/**
 * Each value's height in 0…1 (protocol.md "chart"): bounds default to the
 * data's, except that bars stand on zero unless a value goes below it.
 */
fun chartLevels(values: List<Double>, bars: Boolean, lo: Double?, hi: Double?): List<Double> {
    val low = lo ?: min(values.minOrNull() ?: 0.0, if (bars) 0.0 else Double.POSITIVE_INFINITY)
    val high = max(hi ?: values.maxOrNull() ?: 1.0, low)
    val span = high - low
    return values.map { v -> if (span == 0.0) 0.5 else (v.coerceIn(low, high) - low) / span }
}

/** A gauge's or progress value as a fraction of its range, clamped. */
fun fraction(value: Double, lo: Double = 0.0, hi: Double = 1.0): Double = if (hi <= lo) 0.0 else ((value - lo) / (hi - lo)).coerceIn(0.0, 1.0)

/** Android widgets narrower than this draw the small layout, wider ones the medium one (about 2×2 and 4×2 cells). */
const val MEDIUM_MIN_WIDTH_DP = 250f

/**
 * The layout a home-screen widget of [widthDp] draws: the one for its size
 * class; when the definition has none for that class, its other home-screen
 * layout (a launcher lets the user resize any widget to any size). Null when
 * it has no home-screen layout at all (only `lockRect`).
 */
fun agentWidgetLayout(definition: AgentWidgetDefinition, widthDp: Float): Pair<AgentWidgetSize, WNode>? {
    val wanted = if (widthDp >= MEDIUM_MIN_WIDTH_DP) AgentWidgetSize.Medium else AgentWidgetSize.Small
    val other = if (wanted == AgentWidgetSize.Medium) AgentWidgetSize.Small else AgentWidgetSize.Medium
    return listOf(wanted, other).firstNotNullOfOrNull { s -> definition.layouts[s]?.let { s to it } }
}

/** When the next timeline entry of any of [definitions] begins after [now], or null. */
fun nextTimelineAt(definitions: List<AgentWidgetDefinition>, now: Long): Long? =
    definitions.flatMap { it.timeline }.map { it.at }.filter { it > now }.minOrNull()

/**
 * RemoteViews travel through a binder transaction of about 1 MB, shared by
 * every bitmap a widget draws. Each drawn image (chart, gauge, circular
 * progress) gets an equal share of [BITMAP_BUDGET_BYTES]; this is its size in
 * pixels for [widthDp] × [heightDp], scaled down to fit (ARGB, 4 bytes a pixel).
 */
fun bitmapPixels(widthDp: Float, heightDp: Float, density: Float, images: Int): Pair<Int, Int> {
    val w = max(1f, widthDp * density)
    val h = max(1f, heightDp * density)
    val share = BITMAP_BUDGET_BYTES / max(images, 1) / 4f
    val scale = min(1f, kotlin.math.sqrt(share / (w * h)))
    return max(1, (w * scale).toInt()) to max(1, (h * scale).toInt())
}

/** What every drawn image of one widget may take together; the rest of the 1 MB is for the views. */
const val BITMAP_BUDGET_BYTES = 600 * 1024

/** How many images a layout draws (charts, gauges, circular progress), list rows counted once each. */
fun drawnImages(node: WNode, data: JsonElement, row: JsonElement? = null): Int = when (node) {
    is WNode.Stack -> node.children.sumOf { drawnImages(it, data, row) }
    is WNode.Chart, is WNode.Gauge -> 1
    is WNode.Progress -> if (node.circular) 1 else 0
    is WNode.ListNode -> resolveRows(node, data, row).orEmpty().sumOf { drawnImages(node.item, data, it) }
    else -> 0
}
