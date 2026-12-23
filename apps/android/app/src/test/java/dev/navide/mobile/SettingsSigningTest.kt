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
import dev.navide.mobile.settings.ReplyKeyPair
import dev.navide.mobile.settings.SealedShareUrl
import dev.navide.mobile.settings.SettingsViewFields
import dev.navide.mobile.settings.SettingsViewVerb
import dev.navide.mobile.settings.ShareUrlContext
import dev.navide.mobile.settings.openShareUrl
import dev.navide.mobile.settings.sealedShareMessage
import dev.navide.mobile.settings.settingsViewMessage
import dev.navide.mobile.settings.shareUrlInfo
import dev.navide.mobile.settings.verifySettingsView
import dev.navide.mobile.crypto.toBase64Url
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.int
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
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
        assertEquals(setOf("set", "action", "confirm", "confirmPick", "view", "shareSeal", "unpair"), cases.map { it.s("kind") }.toSet())
        assertEquals(18, cases.size)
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
        for (c in cases.filter { it.s("kind") == "confirm" || it.s("kind") == "confirmPick" }) {
            val i = c["inputs"]!!.jsonObject
            val items = i["items"]!!.jsonArray.map { ConfirmItem(it.jsonObject.s("id"), it.jsonObject.s("label")) }
            assertEquals(c.s("name"), c.s("digestInput"), "${i.s("title")}\n${i.s("body")}\n${items.joinToString("\n") { "${it.id}\t${it.label}" }}\n${i.l("expiresAt")}")
            val digest = confirmDigest(i.s("title"), i.s("body"), items, i.l("expiresAt"))
            assertEquals(c.s("name"), c.s("confirmDigest"), digest)
            assertEquals(c.s("name"), sha256hex(c.s("digestInput")), digest)
            val decision = ConfirmDecision.entries.single { it.wire == i.s("decision") }
            val selected = i["selected"]?.jsonArray?.map { it.jsonPrimitive.content }
            check(c, confirmAnswerMessage(ConfirmAnswerFields(i.s("confirmId"), i.s("phoneId"), i.s("deviceId"), decision, i.l("sentAt"), digest, selected)))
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

    private fun viewFields(i: JsonObject) =
        SettingsViewFields(SettingsViewVerb.entries.single { it.wire == i.s("verb") }, i.s("deviceId"), i.s("phoneId"), i.s("reqId"), i.s("body"))

    @Test
    fun viewCases() {
        val views = cases.filter { it.s("kind") == "view" }
        assertEquals(3, views.size)
        for (c in views) {
            val name = c.s("name")
            val f = viewFields(c["inputs"]!!.jsonObject)
            assertEquals(name, c.s("bodySha256"), sha256hex(f.body))
            assertEquals(name, c.s("message"), settingsViewMessage(f).toString(Charsets.UTF_8))
            assertEquals(name, c["valid"]!!.jsonPrimitive.boolean, verifySettingsView(c.s("publicKey"), f, c.s("signature")))
        }
    }

    @Test
    fun aViewForAnotherPhoneOrRequestFails() {
        val c = cases.single { it.s("name") == "view catalog with reqId" }
        val f = viewFields(c["inputs"]!!.jsonObject)
        val key = c.s("publicKey")
        val sig = c.s("signature")
        assertTrue(verifySettingsView(key, f, sig))
        assertFalse(verifySettingsView(key, f.copy(phoneId = "phone-test-2"), sig))
        assertFalse(verifySettingsView(key, f.copy(reqId = "req-list-2"), sig))
        assertFalse(verifySettingsView(key, f.copy(deviceId = "device-test-2"), sig))
        assertFalse(verifySettingsView(key, f.copy(verb = SettingsViewVerb.Values), sig))
        assertFalse(verifySettingsView(key, f.copy(body = f.body.replace("true", "false")), sig))
        assertFalse(verifySettingsView(PhoneKeys(ByteArray(32) { 9 }).publicKey, f, sig))
    }

    private fun shareCase(): Triple<JsonObject, ReplyKeyPair, ShareUrlContext> {
        val c = cases.single { it.s("kind") == "shareSeal" }
        val i = c["inputs"]!!.jsonObject
        val first = i["replyPrivateFirstByte"]!!.jsonPrimitive.int
        val reply = ReplyKeyPair(ByteArray(32) { (first + it).toByte() })
        assertEquals(i.s("replyPublic"), toBase64Url(reply.publicKey))
        return Triple(c, reply, ShareUrlContext(i.s("reqId"), i.s("phoneId"), i.s("deviceId")))
    }

    private fun sealed(c: JsonObject): SealedShareUrl {
        val o = c["sealed"]!!.jsonObject
        return SealedShareUrl(o.s("epk"), o.s("nonce"), o.s("ct"), o.s("sig"))
    }

    @Test
    fun shareSealOpensTheVector() {
        val (c, reply, ctx) = shareCase()
        assertEquals(c.s("info"), shareUrlInfo(ctx).toString(Charsets.UTF_8))
        assertEquals(c.s("sealedMessage"), sealedShareMessage(ctx, toBase64Url(reply.publicKey), sealed(c)).toString(Charsets.UTF_8))
        assertEquals(c.s("url"), openShareUrl(sealed(c), reply, ctx, c.s("publicKey")))
    }

    @Test
    fun shareSealWithAWrongSignatureOrContextIsDropped() {
        val (c, reply, ctx) = shareCase()
        val s = sealed(c)
        val key = c.s("publicKey")
        val badSig = fromBase64Url(s.sig).also { it[0] = (it[0].toInt() xor 1).toByte() }
        assertNull(openShareUrl(s.copy(sig = toBase64Url(badSig)), reply, ctx, key))
        assertNull(openShareUrl(s, reply, ctx, PhoneKeys(ByteArray(32) { 9 }).publicKey))
        assertNull(openShareUrl(s, reply, ctx.copy(phoneId = "phone-test-2"), key))
        assertNull(openShareUrl(s, reply, ctx.copy(reqId = "req-share-2"), key))
        assertNull(openShareUrl(s, ReplyKeyPair(ByteArray(32) { 7 }), ctx, key))
    }
}
