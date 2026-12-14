package dev.navide.mobile

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/** The demo catalog follows the Settings (v2) shapes in apps/mobile/docs/protocol.md. */
class SettingsCatalogTest {
    private val catalog = Json.parseToJsonElement(File("src/main/assets/demo-settings-catalog.json").readText()).jsonObject
    private val sections = catalog["sections"]!!.jsonArray.map { it.jsonObject }
    private val items = sections.flatMap { s -> s["groups"]!!.jsonArray.flatMap { g -> g.jsonObject["items"]!!.jsonArray.map { it.jsonObject } } }

    private fun JsonObject.s(k: String) = (this[k] as? JsonPrimitive)?.takeIf { it.isString }?.content
    private fun JsonObject.b(k: String) = (this[k] as? JsonPrimitive)?.booleanOrNull
    private fun JsonObject.i(k: String) = (this[k] as? JsonPrimitive)?.intOrNull
    private fun JsonObject.arr(k: String) = this[k]!!.jsonArray.map { it.jsonObject }
    private fun optionValues(o: JsonObject) = o.arr("options").map { it.s("value")!! }

    private val units = setOf("minutes", "hours", "seconds", "days", "ms", "MB", "GB")

    @Test
    fun frameHeader() {
        assertEquals("mobile.settings.catalog", catalog.s("type"))
        assertNotNull(catalog.s("reqId"))
        assertNotNull(catalog.s("deviceId"))
        assertNotNull(catalog.i("rev"))
    }

    @Test
    fun sectionsComeInTheWindowsOrder() {
        assertEquals(
            listOf("general", "statusBadges", "appLock", "accounts", "cliAgents", "agents", "taskRouting", "security", "webhooks", "channels", "credentials", "cross-device", "extensions", "updates"),
            sections.map { it.s("id") },
        )
        for (s in sections) {
            assertFalse(s.s("label").isNullOrBlank())
            for (g in s.arr("groups")) {
                assertFalse(g.s("id").isNullOrBlank())
                assertFalse(g.s("label").isNullOrBlank())
                assertTrue(g.arr("items").isNotEmpty())
            }
        }
    }

    @Test
    fun itemIdsAreUnique() {
        val ids = items.map { it.s("id") }
        assertEquals(ids.size, ids.toSet().size)
    }

    @Test
    fun everyTypeAndTierIsShown() {
        assertEquals(setOf("bool", "enum", "int", "limit", "text", "color", "state", "action", "list"), allItems().map { it.s("type") }.toSet())
        assertEquals(setOf("a", "b", "c"), items.map { it.s("tier") }.toSet())
        assertTrue(items.any { it.s("type") == "action" && it.s("confirmText") != null })
        assertTrue(items.any { it.s("type") == "list" && it.b("reorder") == true })
        assertTrue(items.any { it.s("type") == "int" && it.s("unit") != null && it.b("nullable") == true })
        assertTrue(items.any { it.s("help") != null })
    }

    @Test
    fun everyItemMatchesItsType() {
        for (item in items) checkItem(item, isField = false)
    }

    private fun allItems(): List<JsonObject> = items + items.filter { it.s("type") == "list" }.flatMap { it.arr("fields") }

    private fun checkItem(item: JsonObject, isField: Boolean) {
        val id = item.s("id") ?: error("item without id: $item")
        assertFalse(id, item.s("label").isNullOrBlank())
        val writable = item.b("writable") ?: error("$id: writable")
        val tier = item.s("tier")
        assertTrue(id, tier in setOf("a", "b", "c"))
        if (tier == "c") assertFalse(id, writable)
        assertTrue("$id: value", item.containsKey("value"))
        val value = item["value"]!!
        if (isField) assertEquals(id, JsonNull, value) else checkValue(id, item, value)
        when (item.s("type")) {
            "state" -> { assertFalse(id, writable); assertEquals(id, "c", tier) }
            "action" -> { assertEquals(id, JsonNull, value); assertFalse(id, item.s("actionId").isNullOrBlank()) }
            "list" -> {
                assertEquals(id, JsonNull, value)
                assertNotNull(id, item.b("reorder"))
                val fields = item.arr("fields")
                fields.forEach { checkItem(it, isField = true) }
                val byId = fields.associateBy { it.s("id")!! }
                for (row in item.arr("rows")) {
                    assertFalse(id, row.s("rowId").isNullOrBlank())
                    assertFalse(id, row.s("label").isNullOrBlank())
                    for ((fieldId, v) in row["values"]!!.jsonObject) checkValue("$id.$fieldId", byId[fieldId] ?: error("$id: no field $fieldId"), v)
                    for (a in row.arr("actions")) {
                        assertFalse(id, a.s("actionId").isNullOrBlank())
                        assertFalse(id, a.s("label").isNullOrBlank())
                        assertTrue(id, a.keys.all { it in setOf("actionId", "label", "confirmText") })
                    }
                }
            }
        }
    }

    private fun checkValue(id: String, item: JsonObject, value: JsonElement) {
        val p = value as? JsonPrimitive
        when (item.s("type")) {
            "bool" -> assertNotNull(id, p?.booleanOrNull)
            "enum" -> assertTrue(id, p?.content in optionValues(item))
            "text" -> assertTrue(id, p!!.isString && p.content.length <= item.i("maxLength")!!)
            "color" -> {
                assertTrue(id, p?.content in optionValues(item))
                assertTrue(id, item.arr("options").all { it.s("hex")!!.matches(Regex("#[0-9a-f]{6}")) })
            }
            "state" -> assertTrue(id, p!!.isString)
            "int" -> {
                val unit = item.s("unit")
                if (unit != null) assertTrue(id, unit in units)
                if (value == JsonNull) assertEquals(id, true, item.b("nullable")) else assertTrue(id, p!!.intOrNull!! in item.i("min")!!..item.i("max")!!)
            }
            "limit" -> {
                val words = item.arr("words").map { it.s("value") }
                assertTrue(id, (p!!.isString && p.content in words) || p.intOrNull!! in item.i("min")!!..item.i("max")!!)
            }
        }
    }

    @Test
    fun theDemoComputerWordsEveryLabelInChinese() {
        val zh = Json.parseToJsonElement(File("src/main/assets/demo-settings-zh-TW.json").readText()).jsonObject
        val texts = mutableSetOf<String>()
        fun walk(o: JsonObject) {
            for (k in listOf("label", "help", "detail", "confirmText")) o.s(k)?.let(texts::add)
            if (o.s("type") == "state") o.s("value")?.let(texts::add)
            for ((_, v) in o) {
                if (v is JsonObject) walk(v)
                if (v is kotlinx.serialization.json.JsonArray) v.forEach { (it as? JsonObject)?.let(::walk) }
            }
        }
        sections.forEach(::walk)
        assertEquals(emptySet<String>(), texts - zh.keys)
    }
}
