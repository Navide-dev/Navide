package dev.navide.mobile

import dev.navide.mobile.crypto.fromBase64Url
import dev.navide.mobile.crypto.sha256hex
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.identity.verify
import dev.navide.mobile.settings.ConfirmAnswerFields
import dev.navide.mobile.settings.ConfirmDecision
import dev.navide.mobile.settings.ConfirmItem
import dev.navide.mobile.settings.SettingsActionFields
import dev.navide.mobile.settings.SettingsSetFields
import dev.navide.mobile.settings.confirmAnswerMessage
import dev.navide.mobile.settings.confirmDigest
import dev.navide.mobile.settings.settingsActionMessage
import dev.navide.mobile.settings.settingsSetMessage
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.long
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** Checks the Kotlin builders against the shared vectors made by the TypeScript reference. */
class SettingsSigningTest {
    private val vectors: JsonObject = Json.parseToJsonElement(
        javaClass.classLoader!!.getResource("settings-signing-vectors.json")!!.readText(),
    ).jsonObject
    private val cases = vectors["cases"]!!.jsonArray.map { it.jsonObject }
    private val phone = PhoneKeys(fromBase64Hex(vectors["seedHex"]!!.str))

    private val kotlinx.serialization.json.JsonElement.str get() = jsonPrimitive.content
    private fun JsonObject.s(k: String) = this[k]!!.str
    private fun JsonObject.l(k: String) = this[k]!!.jsonPrimitive.long
    private fun fromBase64Hex(h: String) = ByteArray(h.length / 2) { h.substring(it * 2, it * 2 + 2).toInt(16).toByte() }

    private fun check(c: JsonObject, message: ByteArray) {
        val name = c.s("name")
        assertEquals(name, c.s("message"), message.toString(Charsets.UTF_8))
        assertEquals(name, c.s("publicKey"), phone.publicKey)
        assertEquals(name, c.s("signature"), phone.sign(message))
        assertTrue(name, verify(c.s("publicKey"), message, c.s("signature")))
    }

    @Test
    fun seedIsTheFakeTestSeed() {
        assertEquals((1..32).joinToString("") { "%02x".format(it) }, vectors.s("seedHex"))
        assertEquals(vectors.s("publicKey"), phone.publicKey)
    }

    @Test
    fun everyKindIsCovered() {
        assertEquals(setOf("set", "action", "confirm", "view", "shareSeal"), cases.map { it.s("kind") }.toSet())
        assertEquals(16, cases.size)
    }

    @Test
    fun setCases() {
        for (c in cases.filter { it.s("kind") == "set" }) {
            val i = c["inputs"]!!.jsonObject
            assertEquals(c.s("name"), c.s("valueJsonSha256"), sha256hex(i.s("valueJson")))
            check(c, settingsSetMessage(SettingsSetFields(i.s("reqId"), i.s("phoneId"), i.s("deviceId"), i.s("id"), i.s("rowId"), i.l("sentAt"), i.s("valueJson"))))
        }
    }

    @Test
    fun actionCases() {
        for (c in cases.filter { it.s("kind") == "action" }) {
            val i = c["inputs"]!!.jsonObject
            assertEquals(c.s("name"), c.s("argsJsonSha256"), sha256hex(i.s("argsJson")))
            check(c, settingsActionMessage(SettingsActionFields(i.s("reqId"), i.s("phoneId"), i.s("deviceId"), i.s("actionId"), i.s("rowId"), i.l("sentAt"), i.s("argsJson"))))
        }
    }

    @Test
    fun confirmCases() {
        for (c in cases.filter { it.s("kind") == "confirm" }) {
            val i = c["inputs"]!!.jsonObject
            val items = i["items"]!!.jsonArray.map { ConfirmItem(it.jsonObject.s("id"), it.jsonObject.s("label")) }
            assertEquals(c.s("name"), c.s("digestInput"), "${i.s("title")}\n${i.s("body")}\n${items.joinToString("\n") { "${it.id}\t${it.label}" }}\n${i.l("expiresAt")}")
            val digest = confirmDigest(i.s("title"), i.s("body"), items, i.l("expiresAt"))
            assertEquals(c.s("name"), c.s("confirmDigest"), digest)
            assertEquals(c.s("name"), sha256hex(c.s("digestInput")), digest)
            val decision = ConfirmDecision.entries.single { it.wire == i.s("decision") }
            check(c, confirmAnswerMessage(ConfirmAnswerFields(i.s("confirmId"), i.s("phoneId"), i.s("deviceId"), decision, i.l("sentAt"), digest)))
        }
    }

    @Test
    fun emptyCardKeepsBothNewlines() {
        assertEquals(sha256hex("t\nb\n\n5"), confirmDigest("t", "b", emptyList(), 5))
    }

    @Test
    fun escapedAndRawUnicodeValueJsonHashDifferently() {
        val raw = cases.single { it.s("name") == "set non-ASCII text, sent as UTF-8" }
        val escaped = cases.single { it.s("name").startsWith("set same text with") }
        assertTrue(raw.s("valueJsonSha256") != escaped.s("valueJsonSha256"))
    }
}
