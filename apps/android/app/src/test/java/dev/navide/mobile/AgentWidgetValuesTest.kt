package dev.navide.mobile

import dev.navide.mobile.widgets.AgentWidgetSize
import dev.navide.mobile.widgets.BITMAP_BUDGET_BYTES
import dev.navide.mobile.widgets.MEDIUM_MIN_WIDTH_DP
import dev.navide.mobile.widgets.WNode
import dev.navide.mobile.widgets.WValue
import dev.navide.mobile.widgets.WPath
import dev.navide.mobile.widgets.agentWidgetLayout
import dev.navide.mobile.widgets.bitmapPixels
import dev.navide.mobile.widgets.chartLevels
import dev.navide.mobile.widgets.drawnImages
import dev.navide.mobile.widgets.fraction
import dev.navide.mobile.widgets.nextTimelineAt
import dev.navide.mobile.widgets.parseAgentWidget
import dev.navide.mobile.widgets.resolveNumbers
import dev.navide.mobile.widgets.resolveRows
import dev.navide.mobile.widgets.resolveString
import java.util.Locale
import kotlinx.serialization.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** What the Glance renderer decides without drawing: values, sizes, chart levels and the image budget. */
class AgentWidgetValuesTest {
    private val data = Json.parseToJsonElement("""{"n":2.5,"i":3,"s":"hi","a":[1,2,3],"one":[1],"mixed":[1,"x"],"rows":[{"k":"a"},{"k":"b"},{"k":"c"}]}""")

    @Test
    fun boundValuesResolveOrLeaveTheNodeOut() {
        fun s(path: String) = resolveString(WValue.Bound(WPath.parse(path)!!), data, null, Locale.US)
        assertEquals("hi", s("$.s"))
        assertEquals("3", s("$.i"))
        assertEquals("2.50", s("$.n"))
        assertNull(s("$.a"))
        assertNull(s("$.missing"))
        assertEquals("lit", resolveString(WValue.Literal("lit"), data, null, Locale.US))
        fun chart(path: String) = resolveNumbers(WValue.Bound(WPath.parse(path)!!), data, null)
        assertEquals(listOf(1.0, 2.0, 3.0), chart("$.a"))
        assertNull("a chart needs two values", chart("$.one"))
        assertNull("every value a number", chart("$.mixed"))
        val list = WNode.ListNode(WPath.parse("$.rows")!!, WNode.Spacer, 2)
        assertEquals(2, resolveRows(list, data, null)!!.size)
    }

    @Test
    fun chartLevelsFollowTheSpec() {
        // Lines span the data's own range.
        assertEquals(listOf(0.0, 0.5, 1.0), chartLevels(listOf(10.0, 15.0, 20.0), bars = false, lo = null, hi = null))
        // Bars stand on zero unless a value goes below it.
        assertEquals(listOf(0.5, 0.75, 1.0), chartLevels(listOf(10.0, 15.0, 20.0), bars = true, lo = null, hi = null))
        assertEquals(listOf(0.0, 1.0), chartLevels(listOf(-5.0, 5.0), bars = true, lo = null, hi = null))
        // Given bounds win and clamp.
        assertEquals(listOf(0.0, 1.0), chartLevels(listOf(-1.0, 99.0), bars = false, lo = 0.0, hi = 10.0))
        // A flat series sits in the middle.
        assertEquals(listOf(0.5, 0.5), chartLevels(listOf(4.0, 4.0), bars = false, lo = null, hi = null))
        assertEquals(0.5, fraction(2.0, 1.0, 3.0), 0.0)
        assertEquals(1.0, fraction(9.0), 0.0)
        assertEquals(0.0, fraction(-1.0), 0.0)
    }

    @Test
    fun eachWidgetSizeDrawsOnlyItsOwnLayout() {
        val build = widget(parseAgentWidget(fixture("valid", "build-status.json")))
        val tasks = widget(parseAgentWidget(fixture("valid", "task-list.json")))
        assertEquals(AgentWidgetSize.Small, agentWidgetLayout(build, 110f)!!.first)
        assertEquals(AgentWidgetSize.Medium, agentWidgetLayout(tasks, MEDIUM_MIN_WIDTH_DP + 1)!!.first)
        // A size the definition has no layout for is unavailable, never another size's layout.
        assertNull(agentWidgetLayout(build, MEDIUM_MIN_WIDTH_DP + 1))
        assertNull(agentWidgetLayout(tasks, 110f))
        // Only a lock-screen layout: nothing for Android's home screen.
        val lockOnly = widget(parseAgentWidget("""{"v":1,"id":"x","title":"x","layouts":{"lockRect":{"type":"spacer"}}}"""))
        assertNull(agentWidgetLayout(lockOnly, 110f))
        assertNull(agentWidgetLayout(lockOnly, MEDIUM_MIN_WIDTH_DP + 1))
    }

    @Test
    fun drawnImagesStayWithinTheRemoteViewsBudget() {
        val chart = widget(parseAgentWidget(fixture("valid", "weekly-chart.json")))
        val layout = chart.layouts[AgentWidgetSize.Medium]!!
        assertEquals(2, drawnImages(layout, chart.dataInForce(0, null)))
        val build = widget(parseAgentWidget(fixture("valid", "build-status.json")))
        assertEquals(1, drawnImages(build.layouts[AgentWidgetSize.Small]!!, build.data))
        // A large widget on a dense screen, with many images: scaled down to fit together.
        for (images in listOf(1, 2, 10, 30)) {
            val (w, h) = bitmapPixels(400f, 200f, 3.5f, images)
            assertTrue("$images images", w * h * 4 * images <= BITMAP_BUDGET_BYTES)
            assertTrue(w >= 1 && h >= 1)
        }
        // Small enough already: drawn at full resolution.
        assertEquals(56 * 2 to 56 * 2, bitmapPixels(56f, 56f, 2f, 1))
    }

    @Test
    fun theNextTimelineEntryWakesTheWidget() {
        val countdown = widget(parseAgentWidget(fixture("valid", "countdown-timeline.json")))
        val build = widget(parseAgentWidget(fixture("valid", "build-status.json")))
        assertEquals(1797552000000, nextTimelineAt(listOf(countdown, build), 0))
        assertEquals(1797724800000, nextTimelineAt(listOf(countdown), 1797638400000))
        assertNull(nextTimelineAt(listOf(countdown), 1797724800000))
        assertNull(nextTimelineAt(listOf(build), 0))
    }
}
