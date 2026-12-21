package dev.navide.mobile.widgets.glance

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.icu.text.CompactDecimalFormat
import android.icu.text.MeasureFormat
import android.icu.util.Measure
import android.icu.util.MeasureUnit
import android.os.Build
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.DpSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.glance.ColorFilter
import androidx.glance.GlanceModifier
import androidx.glance.GlanceTheme
import androidx.glance.Image
import androidx.glance.ImageProvider
import androidx.glance.LocalContext
import androidx.glance.LocalSize
import androidx.glance.action.Action
import androidx.glance.action.clickable
import androidx.glance.appwidget.LinearProgressIndicator
import androidx.glance.appwidget.appWidgetBackground
import androidx.glance.appwidget.cornerRadius
import androidx.glance.background
import androidx.glance.color.ColorProvider as DayNight
import androidx.glance.layout.Alignment
import androidx.glance.layout.Box
import androidx.glance.layout.Column
import androidx.glance.layout.ContentScale
import androidx.glance.layout.Row
import androidx.glance.layout.Spacer
import androidx.glance.layout.fillMaxHeight
import androidx.glance.layout.fillMaxSize
import androidx.glance.layout.fillMaxWidth
import androidx.glance.layout.height
import androidx.glance.layout.padding
import androidx.glance.layout.size
import androidx.glance.layout.width
import androidx.glance.text.FontWeight
import androidx.glance.text.Text
import androidx.glance.text.TextAlign
import androidx.glance.text.TextStyle
import androidx.glance.unit.ColorProvider
import dev.navide.mobile.R
import dev.navide.mobile.widgets.AgentWidgetParse
import dev.navide.mobile.widgets.WAlign
import dev.navide.mobile.widgets.WColor
import dev.navide.mobile.widgets.WNode
import dev.navide.mobile.widgets.WNumberFormat
import dev.navide.mobile.widgets.WSpacing
import dev.navide.mobile.widgets.WTextStyle
import dev.navide.mobile.widgets.WidgetNumbers
import dev.navide.mobile.widgets.agentWidgetLayout
import dev.navide.mobile.widgets.agentWidgetNumber
import dev.navide.mobile.widgets.bitmapPixels
import dev.navide.mobile.widgets.chartLevels
import dev.navide.mobile.widgets.drawnImages
import dev.navide.mobile.widgets.fraction
import dev.navide.mobile.widgets.resolveNumber
import dev.navide.mobile.widgets.resolveNumbers
import dev.navide.mobile.widgets.resolveRows
import dev.navide.mobile.widgets.resolveString
import java.util.Locale
import kotlinx.serialization.json.JsonElement

/** Compact numbers and durations in the phone's language, by ICU. */
object IcuNumbers : WidgetNumbers {
    override fun compact(n: Double, decimals: Int, locale: Locale): String =
        CompactDecimalFormat.getInstance(locale, CompactDecimalFormat.CompactStyle.SHORT).apply {
            maximumFractionDigits = maxOf(decimals, 1)
        }.format(n)

    override fun duration(seconds: Double, locale: Locale): String {
        val s = seconds.toLong()
        val parts = listOf(
            Measure(s / 3600, MeasureUnit.HOUR),
            Measure(s % 3600 / 60, MeasureUnit.MINUTE),
            Measure(s % 60, MeasureUnit.SECOND),
        ).dropWhile { it.number.toLong() == 0L }.take(2).filter { it.number.toLong() > 0L }
        val format = MeasureFormat.getInstance(locale, MeasureFormat.FormatWidth.SHORT)
        return if (parts.isEmpty()) format.format(Measure(0, MeasureUnit.SECOND)) else format.formatMeasures(*parts.toTypedArray())
    }
}

/** The six palette names: Material You on Android 12+, the app's own palette before. */
object WidgetPalette {
    private fun fixed(day: Long, night: Long) = DayNight(day = Color(day), night = Color(night))

    private val success = fixed(0xFF4B9E5F, 0xFF6FCF87)
    private val warning = fixed(0xFFD97706, 0xFFFBBF24)
    private val danger = fixed(0xFFDC2626, 0xFFFF6B5E)
    private val text = fixed(0xFF1C1C1E, 0xFFF2F2F4)
    private val muted = fixed(0xFF6B6B70, 0xFF9A9AA2)
    private val accent = fixed(0xFF2F6FED, 0xFF6B9BFF)
    private val card = fixed(0xFFFFFFFF, 0xFF1C1C1F)
    private val dynamic get() = Build.VERSION.SDK_INT >= Build.VERSION_CODES.S

    @Composable
    fun color(c: WColor): ColorProvider = when (c) {
        WColor.Default -> if (dynamic) GlanceTheme.colors.onSurface else text
        WColor.Secondary -> if (dynamic) GlanceTheme.colors.onSurfaceVariant else muted
        WColor.Accent -> if (dynamic) GlanceTheme.colors.primary else accent
        WColor.Success -> success
        WColor.Warning -> warning
        WColor.Danger -> if (dynamic) GlanceTheme.colors.error else danger
    }

    @Composable
    fun background(): ColorProvider = if (dynamic) GlanceTheme.colors.widgetBackground else card

    @Composable
    fun track(): ColorProvider = if (dynamic) GlanceTheme.colors.surfaceVariant else fixed(0xFFE2E2DE, 0xFF2C2C31)
}

private fun iconRes(name: String): Int = when (name) {
    "check" -> R.drawable.aw_icon_check
    "cross" -> R.drawable.aw_icon_cross
    "warning" -> R.drawable.aw_icon_warning
    "info" -> R.drawable.aw_icon_info
    "clock" -> R.drawable.aw_icon_clock
    "calendar" -> R.drawable.aw_icon_calendar
    "bolt" -> R.drawable.aw_icon_bolt
    "flame" -> R.drawable.aw_icon_flame
    "star" -> R.drawable.aw_icon_star
    "heart" -> R.drawable.aw_icon_heart
    "bell" -> R.drawable.aw_icon_bell
    "chart" -> R.drawable.aw_icon_chart
    "list" -> R.drawable.aw_icon_list
    "terminal" -> R.drawable.aw_icon_terminal
    "cloud" -> R.drawable.aw_icon_cloud
    "download" -> R.drawable.aw_icon_download
    "upload" -> R.drawable.aw_icon_upload
    "play" -> R.drawable.aw_icon_play
    "pause" -> R.drawable.aw_icon_pause
    "stop" -> R.drawable.aw_icon_stop
    "person" -> R.drawable.aw_icon_person
    "folder" -> R.drawable.aw_icon_folder
    "cpu" -> R.drawable.aw_icon_cpu
    else -> R.drawable.aw_icon_battery
}

private fun gap(s: WSpacing): Dp = when (s) {
    WSpacing.None -> 0.dp
    WSpacing.S -> 4.dp
    WSpacing.M -> 8.dp
    WSpacing.L -> 14.dp
}

private fun textStyle(s: WTextStyle, color: ColorProvider, align: WAlign = WAlign.Start): TextStyle {
    val (size, weight) = when (s) {
        WTextStyle.Title -> 22.sp to FontWeight.Bold
        WTextStyle.Headline -> 16.sp to FontWeight.Bold
        WTextStyle.Body -> 14.sp to FontWeight.Normal
        WTextStyle.Caption -> 12.sp to FontWeight.Normal
        WTextStyle.Footnote -> 11.sp to FontWeight.Normal
    }
    val textAlign = when (align) {
        WAlign.Start -> TextAlign.Start
        WAlign.Center -> TextAlign.Center
        WAlign.End -> TextAlign.End
    }
    return TextStyle(color = color, fontSize = size, fontWeight = weight, textAlign = textAlign)
}

/** The padding inside a widget, as in the iOS faces. */
val FacePadding = 14.dp

/**
 * One agent widget's face at the current size ([LocalSize]): its layout for
 * that size, or a short notice. [tap] is where a tap leads; null for previews.
 */
@Composable
fun AgentWidgetFace(parse: AgentWidgetParse?, data: JsonElement, tap: Action?) {
    val context = LocalContext.current
    val size = LocalSize.current
    val base = GlanceModifier.fillMaxSize().appWidgetBackground().background(WidgetPalette.background()).cornerRadius(20.dp)
    Box(
        (if (tap != null) base.clickable(tap) else base).padding(FacePadding),
        contentAlignment = Alignment.TopStart,
    ) {
        val notice = @Composable { res: Int ->
            Box(GlanceModifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                Text(context.getString(res), style = textStyle(WTextStyle.Caption, WidgetPalette.color(WColor.Secondary), WAlign.Center))
            }
        }
        when (parse) {
            is AgentWidgetParse.Widget -> {
                val layout = agentWidgetLayout(parse.definition, size.width.value)
                if (layout == null) {
                    notice(R.string.agent_noSize)
                } else {
                    val area = DpSize(size.width - FacePadding * 2, size.height - FacePadding * 2)
                    val r = Renderer(context, data, context.resources.configuration.locales[0], drawnImages(layout.second, data))
                    r.Node(layout.second, null, GlanceModifier, area, Parent.Root)
                }
            }
            is AgentWidgetParse.NeedsUpdate -> notice(R.string.agent_needsUpdate)
            is AgentWidgetParse.Invalid -> notice(R.string.agent_invalid)
            null -> notice(R.string.agent_choose)
        }
    }
}

/**
 * In place of the widget's content while the widgets need to sync again: an
 * icon, the title and what to do, at either size. [tap] opens the Agent
 * widgets page; null for previews.
 */
@Composable
fun ResyncFace(tap: Action?) =
    NoticeFace(R.drawable.aw_icon_sync, R.string.agentWidgets_resyncTitle, R.string.agent_resyncBody, titleLines = 1, tap)

/** In place of the widget's content while this phone needs to pair another computer; as [ResyncFace]. */
@Composable
fun NeedsAnotherComputerFace(tap: Action?) =
    NoticeFace(R.drawable.aw_icon_warning, R.string.agent_pairAnotherTitle, R.string.agent_pairAnotherBody, titleLines = 2, tap)

/** In place of a widget signed by a computer this phone has not paired with; as [NeedsAnotherComputerFace]. */
@Composable
fun UnknownComputerFace(tap: Action?) =
    NoticeFace(R.drawable.aw_icon_warning, R.string.agent_unknownComputerTitle, R.string.agent_unknownComputerBody, titleLines = 2, tap)

@Composable
private fun NoticeFace(icon: Int, title: Int, body: Int, titleLines: Int, tap: Action?) {
    val context = LocalContext.current
    val small = LocalSize.current.width < AgentGlanceWidget.MEDIUM.width
    val base = GlanceModifier.fillMaxSize().appWidgetBackground().background(WidgetPalette.background()).cornerRadius(20.dp)
    // The small size is laid out at about 110 dp square: tighter, so the title and three lines fit.
    Column(
        (if (tap != null) base.clickable(tap) else base).padding(if (small) 10.dp else FacePadding),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        val muted = WidgetPalette.color(WColor.Secondary)
        Image(ImageProvider(icon), null, GlanceModifier.size(if (small) 20.dp else 24.dp), colorFilter = ColorFilter.tint(muted))
        Text(
            context.getString(title),
            GlanceModifier.padding(top = if (small) 4.dp else 6.dp),
            style = textStyle(WTextStyle.Headline, WidgetPalette.color(WColor.Default), WAlign.Center).copy(fontSize = if (small) 14.sp else 16.sp),
            maxLines = titleLines,
        )
        Text(
            context.getString(body),
            GlanceModifier.padding(top = 2.dp),
            style = textStyle(if (small) WTextStyle.Footnote else WTextStyle.Caption, muted, WAlign.Center),
            maxLines = if (small) 3 else 2,
        )
    }
}

private enum class Parent { Root, Column, Row, Box }

private class Renderer(val context: Context, val data: JsonElement, val locale: Locale, images: Int) {
    private val density = context.resources.displayMetrics.density
    private val images = maxOf(images, 1)

    /**
     * Draws [node] with [mod] on its outer element. [area] is about the room
     * it has, used only to size drawn images; [weight] makes spacers and
     * charts take the free space along a row or column.
     */
    @Composable
    fun Node(node: WNode, row: JsonElement?, mod: GlanceModifier, area: DpSize, parent: Parent, weight: GlanceModifier? = null) {
        when (node) {
            is WNode.Stack -> Stack(node, row, mod, area, parent)
            WNode.Spacer -> if (weight != null) Spacer(mod.then(weight))
            WNode.Divider -> Box(
                (if (parent == Parent.Row) mod.width(1.dp).fillMaxHeight() else mod.fillMaxWidth().height(1.dp))
                    .background(WidgetPalette.track()),
            ) {}
            is WNode.Text -> resolveString(node.value, data, row, locale)?.let { s ->
                Text(s, mod, style = textStyle(node.style, WidgetPalette.color(node.color), node.align), maxLines = node.lines)
            }
            is WNode.Number -> resolveNumber(node.value, data, row)?.let { n ->
                Text(
                    agentWidgetNumber(n, node.format, node.decimals, node.unit, locale, IcuNumbers),
                    mod,
                    style = textStyle(node.style, WidgetPalette.color(node.color)),
                    maxLines = 1,
                )
            }
            is WNode.Icon -> {
                val dp = when (node.size) {
                    WSpacing.S -> 14.dp
                    WSpacing.L -> 28.dp
                    else -> 20.dp
                }
                Image(ImageProvider(iconRes(node.name)), null, mod.size(dp), colorFilter = ColorFilter.tint(WidgetPalette.color(node.color)))
            }
            is WNode.Badge -> resolveString(node.value, data, row, locale)?.let { s ->
                val color = WidgetPalette.color(if (node.color == WColor.Default) WColor.Accent else node.color)
                Box(
                    mod.background(ImageProvider(R.drawable.aw_capsule), colorFilter = ColorFilter.tint(color)).padding(horizontal = 7.dp, vertical = 2.dp),
                ) {
                    Text(s, style = TextStyle(color = DayNight(Color.White, Color.White), fontSize = 11.sp, fontWeight = FontWeight.Bold), maxLines = 1)
                }
            }
            is WNode.Progress -> resolveNumber(node.value, data, row)?.let { n ->
                val color = WidgetPalette.color(if (node.color == WColor.Default) WColor.Accent else node.color)
                val f = fraction(n)
                if (node.circular) {
                    val side = minOf(area.width, 56.dp).coerceAtLeast(24.dp)
                    Image(ImageProvider(ring(f, 360f, side)), null, mod.size(side), colorFilter = ColorFilter.tint(color))
                } else {
                    LinearProgressIndicator(f.toFloat(), mod.fillMaxWidth().height(6.dp), color = color, backgroundColor = WidgetPalette.track())
                }
            }
            is WNode.Gauge -> resolveNumber(node.value, data, row)?.let { n ->
                val color = WidgetPalette.color(if (node.color == WColor.Default) WColor.Accent else node.color)
                val side = minOf(area.width, 64.dp).coerceAtLeast(32.dp)
                Box(mod.size(side), contentAlignment = Alignment.Center) {
                    Image(ImageProvider(ring(fraction(n, node.min, node.max), 240f, side)), null, GlanceModifier.fillMaxSize(), colorFilter = ColorFilter.tint(color))
                    Column(horizontalAlignment = Alignment.CenterHorizontally) {
                        Text(
                            agentWidgetNumber(n, WNumberFormat.Plain, if (n == Math.rint(n)) 0 else 1, null, locale),
                            style = textStyle(WTextStyle.Headline, WidgetPalette.color(WColor.Default)),
                            maxLines = 1,
                        )
                        node.label?.let { Text(it, style = textStyle(WTextStyle.Footnote, WidgetPalette.color(WColor.Secondary)), maxLines = 1) }
                    }
                }
            }
            is WNode.Chart -> resolveNumbers(node.values, data, row)?.let { values ->
                val color = WidgetPalette.color(if (node.color == WColor.Default) WColor.Accent else node.color)
                val w = area.width.coerceAtLeast(24.dp)
                val h = area.height.coerceIn(24.dp, 120.dp)
                val bitmap = chart(chartLevels(values, node.bars, node.min, node.max), node.bars, w, h)
                val m = when {
                    weight != null && parent == Parent.Row -> mod.then(weight).fillMaxHeight()
                    weight != null -> mod.fillMaxWidth().then(weight)
                    else -> mod.fillMaxSize()
                }
                Image(ImageProvider(bitmap), null, m, contentScale = ContentScale.FillBounds, colorFilter = ColorFilter.tint(color))
            }
            is WNode.ListNode -> resolveRows(node, data, row)?.let { rows ->
                val rowArea = DpSize(area.width, area.height / maxOf(rows.size, 1))
                Column(mod.fillMaxWidth()) {
                    rows.forEachIndexed { i, r ->
                        val m = GlanceModifier.fillMaxWidth().let { if (i > 0) it.padding(top = 4.dp) else it }
                        Node(node.item, r, m, rowArea, Parent.Column)
                    }
                }
            }
        }
    }

    @Composable
    private fun Stack(node: WNode.Stack, row: JsonElement?, mod: GlanceModifier, area: DpSize, parent: Parent) {
        val g = gap(node.spacing)
        val n = node.children.size
        when (node.axis) {
            WNode.Axis.V -> {
                val h = when (node.align) {
                    WAlign.Start -> Alignment.Horizontal.Start
                    WAlign.Center -> Alignment.Horizontal.CenterHorizontally
                    WAlign.End -> Alignment.Horizontal.End
                }
                val outer = outer(mod, parent)
                // The widget's own stack sits in the middle, as on iOS.
                val v = if (parent == Parent.Root) Alignment.Vertical.CenterVertically else Alignment.Vertical.Top
                Column(outer, horizontalAlignment = h, verticalAlignment = v) {
                    val weight = GlanceModifier.defaultWeight()
                    val childArea = DpSize(area.width, (area.height - g * (n - 1)) / n)
                    Children(node.children, row, childArea, Parent.Column, weight) { i -> if (i > 0) GlanceModifier.padding(top = g) else GlanceModifier }
                }
            }
            WNode.Axis.H -> {
                val v = when (node.align) {
                    WAlign.Start -> Alignment.Vertical.Top
                    WAlign.Center -> Alignment.Vertical.CenterVertically
                    WAlign.End -> Alignment.Vertical.Bottom
                }
                val outer = outer(mod, parent)
                Row(outer, verticalAlignment = v) {
                    val weight = GlanceModifier.defaultWeight()
                    val childArea = DpSize((area.width - g * (n - 1)) / n, area.height)
                    Children(node.children, row, childArea, Parent.Row, weight) { i -> if (i > 0) GlanceModifier.padding(start = g) else GlanceModifier }
                }
            }
            WNode.Axis.Z -> {
                val a = when (node.align) {
                    WAlign.Start -> Alignment.TopStart
                    WAlign.Center -> Alignment.Center
                    WAlign.End -> Alignment.BottomEnd
                }
                Box(if (parent == Parent.Root) mod.fillMaxSize() else mod, contentAlignment = a) {
                    Children(node.children, row, area, Parent.Box, null) { GlanceModifier }
                }
            }
        }
    }

    /** A stack fills the widget, the width of a column, and only what it needs in a row or a box. */
    private fun outer(mod: GlanceModifier, parent: Parent): GlanceModifier = when (parent) {
        Parent.Root -> mod.fillMaxSize()
        Parent.Column -> mod.fillMaxWidth()
        else -> mod
    }

    /**
     * A Glance row or column holds at most 10 views; a stack of 11 or 12
     * (the format allows 12) keeps its first 9 and nests the rest.
     */
    @Composable
    private fun Children(children: List<WNode>, row: JsonElement?, area: DpSize, parent: Parent, weight: GlanceModifier?, lead: (Int) -> GlanceModifier) {
        val direct = if (children.size > MAX_VIEWS) children.take(MAX_VIEWS - 1) else children
        direct.forEachIndexed { i, c -> Node(c, row, lead(i), area, parent, weight) }
        if (children.size > MAX_VIEWS) {
            val rest = children.drop(MAX_VIEWS - 1)
            when (parent) {
                Parent.Row -> Row(lead(MAX_VIEWS - 1)) { rest.forEachIndexed { i, c -> Node(c, row, lead(i), area, Parent.Row, GlanceModifier.defaultWeight()) } }
                Parent.Box -> Box { rest.forEach { Node(it, row, GlanceModifier, area, Parent.Box) } }
                else -> Column(lead(MAX_VIEWS - 1)) { rest.forEachIndexed { i, c -> Node(c, row, lead(i), area, Parent.Column, GlanceModifier.defaultWeight()) } }
            }
        }
    }

    private fun pixels(w: Dp, h: Dp) = bitmapPixels(w.value, h.value, density, images)

    /** A ring in white (track at 20 %), [sweep] degrees around from the bottom gap, filled to [f]; tinted when drawn. */
    private fun ring(f: Double, sweep: Float, side: Dp): Bitmap {
        val (w, _) = pixels(side, side)
        val bmp = Bitmap.createBitmap(w, w, Bitmap.Config.ARGB_8888)
        val stroke = w * 0.11f
        val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = stroke
            strokeCap = Paint.Cap.ROUND
            color = android.graphics.Color.WHITE
        }
        val rect = RectF(stroke / 2, stroke / 2, w - stroke / 2, w - stroke / 2)
        val start = if (sweep >= 360f) -90f else 90f + (360f - sweep) / 2
        Canvas(bmp).apply {
            paint.alpha = 51
            drawArc(rect, start, sweep, false, paint)
            paint.alpha = 255
            if (f > 0) drawArc(rect, start, (sweep * f).toFloat(), false, paint)
        }
        return bmp
    }

    /** A line or bar chart in white with no axes or labels; tinted when drawn. */
    private fun chart(levels: List<Double>, bars: Boolean, wDp: Dp, hDp: Dp): Bitmap {
        val (w, h) = pixels(wDp, hDp)
        val bmp = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bmp)
        val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = android.graphics.Color.WHITE }
        val n = levels.size
        if (bars) {
            val slot = w.toFloat() / n
            val gapPx = maxOf(1f, slot * 0.25f)
            val r = minOf(2f * density, (slot - gapPx) / 2)
            levels.forEachIndexed { i, y ->
                val barH = maxOf(2f * density, (h * y).toFloat())
                val left = i * slot + gapPx / 2
                canvas.drawRoundRect(RectF(left, h - barH, left + slot - gapPx, h.toFloat()), r, r, paint)
            }
        } else {
            val stroke = 2f * density
            paint.style = Paint.Style.STROKE
            paint.strokeWidth = stroke
            paint.strokeCap = Paint.Cap.ROUND
            paint.strokeJoin = Paint.Join.ROUND
            val path = Path()
            levels.forEachIndexed { i, y ->
                val x = stroke / 2 + (w - stroke) * i / (n - 1).toFloat()
                val py = stroke / 2 + (h - stroke) * (1 - y).toFloat()
                if (i == 0) path.moveTo(x, py) else path.lineTo(x, py)
            }
            canvas.drawPath(path, paint)
        }
        return bmp
    }

    private companion object {
        const val MAX_VIEWS = 10
    }
}
