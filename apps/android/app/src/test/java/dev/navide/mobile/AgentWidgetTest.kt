package dev.navide.mobile

import dev.navide.mobile.widgets.AgentWidgetDefinition
import dev.navide.mobile.widgets.AgentWidgetLimits
import dev.navide.mobile.widgets.AgentWidgetMeta
import dev.navide.mobile.widgets.resolveString
import dev.navide.mobile.widgets.AgentWidgetParse
import dev.navide.mobile.widgets.AgentWidgetSize
import dev.navide.mobile.widgets.AgentWidgetStore
import dev.navide.mobile.widgets.WAlign
import dev.navide.mobile.widgets.WColor
import dev.navide.mobile.widgets.WNode
import dev.navide.mobile.widgets.WNumberFormat
import dev.navide.mobile.widgets.WPath
import dev.navide.mobile.widgets.WSpacing
import dev.navide.mobile.widgets.WValue
import dev.navide.mobile.widgets.agentWidgetNumber
import dev.navide.mobile.widgets.agentWidgetRoute
import dev.navide.mobile.widgets.paneKeyOfRoute
import dev.navide.mobile.widgets.paneRoute
import dev.navide.mobile.widgets.parseAgentWidget
import dev.navide.mobile.widgets.validateAgentWidget
import java.io.File
import java.nio.file.Files
import java.util.Locale
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

/** apps/docs/mobile/widget-fixtures, shared with iOS and the desktop. */
val widgetFixtures: File = generateSequence(File(System.getProperty("user.dir")).absoluteFile) { it.parentFile }
    .map { File(it, "apps/docs/mobile/widget-fixtures") }
    .firstOrNull { it.isDirectory } ?: error("widget fixtures not found")

fun fixture(folder: String, name: String): ByteArray = File(widgetFixtures, "$folder/$name").readBytes()

fun widget(p: AgentWidgetParse?): AgentWidgetDefinition = (p as? AgentWidgetParse.Widget)?.definition ?: run {
    fail("not a widget: $p")
    error("unreachable")
}

/** The shared fixtures: every valid one conforms and draws, each invalid one is refused and gets the phone's answer for it. */
class AgentWidgetTest {
    private fun parse(folder: String, name: String) = parseAgentWidget(fixture(folder, name))

    @Test
    fun everyValidFixtureConformsAndDrawsEverySizeItLaysOut() {
        val names = File(widgetFixtures, "valid").list()!!.filter { it.endsWith(".json") }.sorted()
        assertEquals(5, names.size)
        for (name in names) {
            val raw = Json.parseToJsonElement(fixture("valid", name).toString(Charsets.UTF_8)).jsonObject
            assertNull(name, validateAgentWidget(fixture("valid", name)))
            val p = parse("valid", name) as AgentWidgetParse.Widget
            assertEquals(name, emptyList<String>(), p.leftOut)
            assertEquals(name, raw["layouts"]!!.jsonObject.keys, p.definition.layouts.keys.map { it.key }.toSet())
        }
    }

    @Test
    fun everyInvalidFixtureIsRefusedWithItsCode() {
        val expected = mapOf(
            "bad-id.json" to "bad_id",
            "bind-expression.json" to "bad_bind",
            "chart-too-many-values.json" to "too_large",
            "external-route.json" to "bad_route",
            "hex-color.json" to "bad_color",
            "image-url-node.json" to "bad_node",
            "list-too-many-rows.json" to "too_large",
            "no-layout.json" to "no_layout",
            "text-and-bind.json" to "bad_node",
            "unknown-icon.json" to "bad_icon",
            "unknown-size.json" to "bad_node",
            "version-2.json" to "bad_version",
        )
        val names = File(widgetFixtures, "invalid").list()!!.filter { it.endsWith(".json") }.toSet()
        assertEquals(expected.keys, names)
        for ((name, code) in expected) assertEquals(name, code, validateAgentWidget(fixture("invalid", name)))
    }

    @Test
    fun eachInvalidFixtureGetsThePhonesAnswer() {
        fun invalid(name: String, code: String) = assertEquals(name, AgentWidgetParse.Invalid(code), parse("invalid", name))
        invalid("bad-id.json", "bad_id")
        invalid("no-layout.json", "no_layout")
        invalid("unknown-size.json", "no_layout")
        // Left out on the phone, which leaves nothing to draw.
        invalid("bind-expression.json", "no_layout")
        invalid("image-url-node.json", "no_layout")
        invalid("text-and-bind.json", "no_layout")
        invalid("unknown-icon.json", "no_layout")
        // Over a limit: nothing is drawn.
        invalid("chart-too-many-values.json", "too_large")
        invalid("list-too-many-rows.json", "too_large")
        assertEquals(AgentWidgetParse.NeedsUpdate("x", "x"), parse("invalid", "version-2.json"))
        // A colour value or an outside route is ignored, the widget still draws.
        val hex = widget(parse("invalid", "hex-color.json"))
        assertEquals(WColor.Default, (hex.layouts[AgentWidgetSize.Small] as WNode.Text).color)
        assertEquals("navide://widget/x", widget(parse("invalid", "external-route.json")).route)
    }

    @Test
    fun theBuildStatusFixtureBindsAndLeadsToItsOwnPage() {
        val w = widget(parse("valid", "build-status.json"))
        assertEquals("navide://widget/build-status", w.route)
        val small = w.layouts[AgentWidgetSize.Small] as WNode.Stack
        assertEquals(WNode.Axis.V, small.axis)
        assertEquals(WSpacing.S, small.spacing)
        assertEquals(WAlign.Start, small.align)
        assertEquals(4, small.children.size)
        val progress = small.children[2] as WNode.Progress
        assertTrue(progress.circular)
        assertEquals(WColor.Accent, progress.color)
        assertEquals(JsonPrimitive(0.6), (progress.value as WValue.Bound).path.resolve(w.data, null))
    }

    @Test
    fun timelineThenKeyValueThenData() {
        val w = widget(parse("valid", "countdown-timeline.json"))
        val kv = buildJsonObject { put("left", 9) }
        assertEquals(JsonPrimitive(3), (w.dataInForce(0, null) as JsonObject)["left"])
        assertEquals(JsonPrimitive(9), (w.dataInForce(0, kv) as JsonObject)["left"])
        assertEquals(JsonPrimitive(1), (w.dataInForce(1797638400000, kv) as JsonObject)["left"])
        assertEquals(JsonPrimitive("Release day"), (w.dataInForce(9_999_999_999_999, null) as JsonObject)["label"])
        assertEquals("kv:ci/main", widget(parse("valid", "kv-ref.json")).dataRef)
    }

    @Test
    fun aKeyValueValueIsOnlyEverData() {
        val w = widget(parse("valid", "kv-ref.json"))
        // A value shaped like a layout or a link is still only text to show.
        val kv = Json.parseToJsonElement(
            """{"branch":"navide://pane/x","state":{"type":"text","text":"injected"},"layouts":{"small":{"type":"spacer"}},"tap":{"route":"navide://notifications"}}""",
        )
        val data = w.dataInForce(0, kv)
        val stack = w.layouts[AgentWidgetSize.Small] as WNode.Stack
        assertEquals("navide://pane/x", resolveString((stack.children[0] as WNode.Text).value, data, null, Locale.ENGLISH))
        assertNull(resolveString((stack.children[1] as WNode.Text).value, data, null, Locale.ENGLISH))
        // The layouts and the tap come from the definition alone.
        assertEquals(stack, widget(parse("valid", "kv-ref.json")).layouts[AgentWidgetSize.Small])
        assertEquals(widget(parse("valid", "kv-ref.json")).route, w.route)
    }

    @Test
    fun listRowsBindToTheRow() {
        val w = widget(parse("valid", "task-list.json"))
        val list = (w.layouts[AgentWidgetSize.Medium] as WNode.Stack).children[2] as WNode.ListNode
        assertEquals(4, list.max)
        val name = ((list.item as WNode.Stack).children[1] as WNode.Text).value as WValue.Bound
        val rows = list.path.resolve(w.data, null) as JsonArray
        assertEquals(listOf(JsonPrimitive("fake-codex"), JsonPrimitive("release")), rows.map { name.path.resolve(w.data, it) })
    }

    private fun def(small: JsonElement, extra: Map<String, JsonElement> = emptyMap()): ByteArray = JsonObject(
        mapOf("v" to JsonPrimitive(1), "id" to JsonPrimitive("x"), "title" to JsonPrimitive("x"), "layouts" to JsonObject(mapOf("small" to small))) + extra,
    ).toString().toByteArray()

    @Test
    fun limitsStopTheWholeWidget() {
        val leaf = buildJsonObject { put("type", "spacer") }
        val hstack = JsonObject(mapOf("type" to JsonPrimitive("hstack"), "children" to JsonArray(List(4) { leaf })))
        val wide = JsonObject(mapOf("type" to JsonPrimitive("vstack"), "children" to JsonArray(List(12) { hstack })))
        assertEquals(AgentWidgetParse.Invalid("too_many_nodes"), parseAgentWidget(def(wide)))
        var deep: JsonElement = leaf
        repeat(6) { deep = JsonObject(mapOf("type" to JsonPrimitive("vstack"), "children" to JsonArray(listOf(deep)))) }
        assertEquals(AgentWidgetParse.Invalid("too_deep"), parseAgentWidget(def(deep)))
        assertEquals(AgentWidgetParse.Invalid("too_large"), parseAgentWidget(def(buildJsonObject { put("type", "text"); put("text", "a".repeat(201)) })))
        assertEquals(AgentWidgetParse.Invalid("too_large"), parseAgentWidget(def(buildJsonObject { put("type", "text"); put("text", "a\u0007") })))
        assertEquals(AgentWidgetParse.Invalid("too_large"), parseAgentWidget(def(buildJsonObject { put("type", "number"); put("value", 1); put("unit", "123456789") })))
        val bigData = buildJsonObject { put("s", "a".repeat(17 * 1024)) }
        assertEquals(AgentWidgetParse.Invalid("too_large"), parseAgentWidget(def(leaf, mapOf("data" to bigData))))
        assertEquals(AgentWidgetParse.Invalid("too_large"), parseAgentWidget(ByteArray(32 * 1024 + 1) { 0x20 }))
        val late = buildJsonObject { put("at", 2); put("data", JsonObject(emptyMap())) }
        val early = buildJsonObject { put("at", 1); put("data", JsonObject(emptyMap())) }
        assertEquals(AgentWidgetParse.Invalid("bad_timeline"), parseAgentWidget(def(leaf, mapOf("timeline" to JsonArray(listOf(late, early))))))
        // Thirteen children: over the format's limit of twelve.
        val thirteen = JsonObject(mapOf("type" to JsonPrimitive("vstack"), "children" to JsonArray(List(13) { leaf })))
        assertEquals(AgentWidgetParse.Invalid("too_many_nodes"), parseAgentWidget(def(thirteen)))
    }

    @Test
    fun enumsAndRangesOutsideTheSchemaAreRefusedButDrawnWithDefaults() {
        val text = buildJsonObject { put("type", "text"); put("text", "x"); put("style", "huge"); put("lines", 5) }
        assertEquals("bad_node", validateAgentWidget(def(text)))
        val node = widget(parseAgentWidget(def(text))).layouts[AgentWidgetSize.Small] as WNode.Text
        assertEquals(1, node.lines)
        val gauge = buildJsonObject { put("type", "gauge"); put("value", 1); put("min", 2); put("max", 1) }
        assertEquals(AgentWidgetParse.Invalid("no_layout"), parseAgentWidget(def(gauge)))
        val chart = buildJsonObject { put("type", "chart"); put("kind", "pie"); put("values", buildJsonArray { add(JsonPrimitive(1)); add(JsonPrimitive(2)) }) }
        assertEquals("bad_node", validateAgentWidget(def(chart)))
        val badRef = def(buildJsonObject { put("type", "spacer") }, mapOf("dataRef" to JsonPrimitive("https://x")))
        assertEquals("bad_data_ref", validateAgentWidget(badRef))
        assertNull(widget(parseAgentWidget(badRef)).dataRef)
    }

    @Test
    fun bindPathsAreOnlyPaths() {
        assertNotNull(WPath.parse("$"))
        assertEquals(
            listOf(WPath.Step.Key("build"), WPath.Step.Key("steps"), WPath.Step.Index(0), WPath.Step.Key("label")),
            WPath.parse("$.build.steps[0].label")!!.steps,
        )
        assertTrue(WPath.parse("@.name")!!.row)
        for (bad in listOf("", "x", "$.", "$.1a", "$[100]", "$.a.b.c.d.e.f.g", "$.a+1", "$..a", "$[0", "$.a b", "$.items.length > 0")) {
            assertNull(bad, WPath.parse(bad))
        }
    }

    @Test
    fun bindingsResolveAgainstDataAndRow() {
        val data = Json.parseToJsonElement("""{"a":{"b":[{"c":"x"},{"c":2}]}}""")
        assertEquals(JsonPrimitive("x"), WPath.parse("$.a.b[0].c")!!.resolve(data, null))
        assertEquals(JsonPrimitive(2), WPath.parse("$.a.b[1].c")!!.resolve(data, null))
        assertNull(WPath.parse("$.a.b[2].c")!!.resolve(data, null))
        assertNull(WPath.parse("$.a.c")!!.resolve(data, null))
        assertEquals(JsonPrimitive("r"), WPath.parse("@.n")!!.resolve(data, buildJsonObject { put("n", "r") }))
        assertNull(WPath.parse("@.n")!!.resolve(data, null))
    }

    @Test
    fun onlyInAppRoutes() {
        for (ok in listOf("navide://panes", "navide://notifications", "navide://pane/dev-1%00ws%00claude", "navide://widget/build-status")) {
            assertEquals(ok, agentWidgetRoute(ok))
        }
        for (bad in listOf(
            "https://example.test", "navide://settings", "navide://pair?x=1", "javascript:alert(1)", "navide://widget/Bad",
            "intent://x#Intent;end", "navide://pane/a b", "navide://panes/../pair", "file:///sdcard/x", "NAVIDE://panes",
        )) {
            assertNull(bad, agentWidgetRoute(bad))
        }
    }

    @Test
    fun aPaneRouteEncodesEveryByteButTheUnreservedAscii() {
        val key = "3f2c8a1e-5b7d\u0000Agent-Team/wt mobile\u0000手機"
        val route = paneRoute(key)
        assertEquals("navide://pane/3f2c8a1e-5b7d%00Agent-Team%2Fwt%20mobile%00%E6%89%8B%E6%A9%9F", route)
        assertEquals(route, agentWidgetRoute(route))
        assertEquals(key, paneKeyOfRoute(route))
        // Lowercase hex decodes the same.
        assertEquals("a/b\u0000w\u0000p", paneKeyOfRoute("navide://pane/a%2fb%00w%00p"))
        assertEquals("navide://pane/a.b_c~d-e%00w%00p", paneRoute("a.b_c~d-e\u0000w\u0000p"))
    }

    @Test
    fun aPaneRouteMatchesTheVectorTheComputerUses() {
        val key = "3f2c8a1e-5b7d-4c9a-8e21-0d4b6f9a7c35\u0000/Users/dev/專案 A/Agent-Team\u0000開發指揮"
        val route = "navide://pane/3f2c8a1e-5b7d-4c9a-8e21-0d4b6f9a7c35%00%2FUsers%2Fdev%2F%E5%B0%88%E6%A1%88%20A%2FAgent-Team%00%E9%96%8B%E7%99%BC%E6%8C%87%E6%8F%AE"
        assertEquals(route, paneRoute(key))
        assertEquals(route, agentWidgetRoute(route))
        assertEquals(key, paneKeyOfRoute(route))
    }

    @Test
    fun aPaneRouteOutsideTheRuleIsRefused() {
        for (bad in listOf(
            "navide://pane/abc", // one part
            "navide://pane/a%00b", // two parts
            "navide://pane/a%00b%00c%00d", // four parts
            "navide://pane/a%00%00c", // an empty part
            "navide://pane/%00b%00c",
            "navide://pane/a%00b%00c%0A", // a control character besides NUL
            "navide://pane/a%00b%7F%00c", // DEL
            "navide://pane/a%00b%C2%85%00c", // C1 (U+0085)
            "navide://pane/a%00b%00%FF", // not UTF-8
            "navide://pane/a%00b%00%E6%89", // a cut-off sequence
            "navide://pane/a%00b%00%G1", // not hex
            "navide://pane/a%00b%00c%", // a lone %
            "navide://pane/a%00b%00手機", // raw non-ASCII
            "navide://pane/a%00b%00c/d", // raw /
            "navide://pane/a%00b%00c d", // raw space
            "navide://pane/a%00b%00" + "c".repeat(1024), // over 1024 characters
            "navide://pane/",
        )) {
            assertNull(bad, agentWidgetRoute(bad))
        }
        assertEquals(1024, ("a%00b%00" + "c".repeat(1016)).length)
        assertEquals("a\u0000b\u0000" + "c".repeat(1016), paneKeyOfRoute(agentWidgetRoute("navide://pane/a%00b%00" + "c".repeat(1016))!!))
    }

    @Test
    fun theStoreKeepsDrawableWidgetsUpToTheLimit() {
        val dir = Files.createTempDirectory("agent-widgets").toFile()
        try {
            val store = AgentWidgetStore(dir)
            assertTrue(store.save(fixture("valid", "build-status.json")))
            assertFalse(store.save(fixture("invalid", "bad-id.json")))
            assertNotNull(store.load("build-status"))
            for (i in 1 until AgentWidgetLimits.WIDGETS_PER_ACCOUNT) {
                assertTrue(store.save("""{"v":1,"id":"w$i","title":"w","layouts":{"small":{"type":"spacer"}}}""".toByteArray()))
            }
            assertFalse(store.save("""{"v":1,"id":"one-more","title":"w","layouts":{"small":{"type":"spacer"}}}""".toByteArray()))
            assertTrue("replacing is not adding", store.save(fixture("valid", "build-status.json")))
            store.remove("build-status")
            assertNull(store.load("build-status"))
            assertEquals(AgentWidgetLimits.WIDGETS_PER_ACCOUNT - 1, store.all().size)
            // Ids are names only: nothing outside the folder is read.
            assertNull(store.load("../x"))
        } finally {
            dir.deleteRecursively()
        }
    }

    @Test
    fun removingAWidgetForgetsWhereItCameFromAndWhereItWasPlaced() {
        val dir = Files.createTempDirectory("agent-widgets").toFile()
        try {
            val store = AgentWidgetStore(dir)
            val meta = AgentWidgetMeta(by = "dev-1", agent = "release · codex", updatedAt = 1_797_000_000_000)
            assertTrue(store.save(fixture("valid", "build-status.json"), meta))
            store.place(7, "build-status")
            assertEquals(mapOf(7 to "build-status"), store.placements())
            assertEquals(meta, store.meta("build-status"))
            assertEquals(listOf("build-status"), store.held().map { it.id })
            store.remove("build-status")
            assertNull(store.meta("build-status"))
            assertTrue(store.held().isEmpty())
            // The home-screen widget stays placed and asks to pick again.
            assertNull(store.load(store.placements()[7]!!))
            store.place(7, null)
            assertTrue(store.placements().isEmpty())
        } finally {
            dir.deleteRecursively()
        }
    }

    @Test
    fun aWidgetIdCannotOverwriteTheStoresOwnFiles() {
        val dir = Files.createTempDirectory("agent-widgets").toFile()
        try {
            // An earlier build's files beside the store's own move into the widget's folder when the store opens.
            File(dir, "build-status.json").writeBytes(fixture("valid", "build-status.json"))
            File(dir, "build-status.meta").writeText("""{"by":"dev-1","updatedAt":5}""")
            val store = AgentWidgetStore(dir)
            assertTrue(File(dir, "widgets/build-status.json").exists())
            assertFalse(File(dir, "build-status.json").exists())
            assertEquals(listOf("build-status"), store.held().map { it.id })
            assertEquals(AgentWidgetMeta(by = "dev-1", updatedAt = 5), store.meta("build-status"))
            store.place(7, "build-status")
            store.saveKVValues(mapOf("ci.main" to JsonPrimitive("Passing")))
            for (id in listOf("placements", "kv-values")) {
                val def = String(fixture("valid", "build-status.json")).replace("\"build-status\"", "\"$id\"")
                assertTrue(store.save(def.toByteArray()))
                store.saveData(id, "{}")
                store.saveMeta(id, AgentWidgetMeta(by = "dev-1"))
            }
            assertEquals(mapOf(7 to "build-status"), store.placements())
            assertEquals(JsonPrimitive("Passing"), store.kvValue("kv:ci.main"))
            assertEquals(listOf("build-status", "kv-values", "placements"), store.held().map { it.id }.sorted())
            // Reopening does not take the reserved files for widgets.
            assertEquals(3, AgentWidgetStore(dir).held().size)
        } finally {
            dir.deleteRecursively()
        }
    }

    @Test
    fun anIdThatIsNotAWidgetIdNeverBecomesAPath() {
        val dir = Files.createTempDirectory("agent-widgets").toFile()
        try {
            val store = AgentWidgetStore(dir)
            assertTrue(store.save(fixture("valid", "build-status.json")))
            store.saveKVValues(mapOf("ci.main" to JsonPrimitive("Passing")))
            File(dir, "outside.meta").writeText("""{"by":"x"}""")
            val bad = listOf("", "../kv-values", "../outside", "a/b", "Build", "build-status/../../x", "a".repeat(41), "-x", ".")
            for (id in bad) {
                assertNull(id, store.load(id))
                assertNull(id, store.meta(id))
                store.saveData(id, "{}")
                store.saveMeta(id, AgentWidgetMeta(by = "dev-1"))
                store.remove(id)
            }
            assertEquals(JsonPrimitive("Passing"), store.kvValue("kv:ci.main"))
            assertTrue(File(dir, "outside.meta").exists())
            assertEquals(listOf("build-status"), store.held().map { it.id })
            assertEquals(listOf("build-status.json", "build-status.meta"), File(dir, "widgets").list()!!.sorted())
            assertEquals(listOf("kv-values.json", "outside.meta", "widgets"), dir.list()!!.sorted())
        } finally {
            dir.deleteRecursively()
        }
    }

    @Test
    fun theListIsInTitleOrderAndShowsHomeScreenSizesOnly() {
        val dir = Files.createTempDirectory("agent-widgets").toFile()
        try {
            val store = AgentWidgetStore(dir)
            for (name in File(widgetFixtures, "valid").list()!!) store.save(fixture("valid", name))
            assertEquals(listOf("Build", "CI", "Release countdown", "Tokens this week", "Waiting panes"), store.held(Locale.ENGLISH).map { it.title })
            val build = store.held().first { it.id == "build-status" }
            assertEquals(listOf(AgentWidgetSize.Small), build.sizes)
        } finally {
            dir.deleteRecursively()
        }
    }

    @Test
    fun numbersAreFormattedForTheirKind() {
        assertEquals("60", agentWidgetNumber(0.6, WNumberFormat.Percent, 0, null, Locale.US).filter(Char::isDigit))
        assertEquals("3 days", agentWidgetNumber(3.0, WNumberFormat.Plain, 0, "days", Locale.US))
        assertEquals("1,834,000", agentWidgetNumber(1_834_000.0, WNumberFormat.Plain, 0, null, Locale.US))
        assertEquals("1h 20m", agentWidgetNumber(4800.0, WNumberFormat.Duration, 0, null, Locale.US))
        assertEquals("42s", agentWidgetNumber(42.0, WNumberFormat.Duration, 0, null, Locale.US))
        assertTrue(agentWidgetNumber(1_834_000.0, WNumberFormat.Compact, 0, null, Locale.US).startsWith("1.8"))
        assertEquals("12,5 %", agentWidgetNumber(0.125, WNumberFormat.Percent, 1, null, Locale.FRANCE).replace(' ', ' ').replace(' ', ' '))
    }
}
