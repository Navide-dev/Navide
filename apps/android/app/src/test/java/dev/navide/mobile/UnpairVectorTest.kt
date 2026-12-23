package dev.navide.mobile

import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.identity.verify
import dev.navide.mobile.unpair.unpairMessage
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.long
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test

/** The unpair signature (v2) against the shared vectors made by the TypeScript reference; skipped until they carry one with a pairingId. */
class UnpairVectorTest {
    private val vectors: JsonObject = Json.parseToJsonElement(
        javaClass.classLoader!!.getResource("settings-signing-vectors.json")!!.readText(),
    ).jsonObject

    @Test
    fun matchesTheReference() {
        val cases = vectors["cases"]!!.jsonArray.map { it.jsonObject }
            .filter { it["kind"]?.jsonPrimitive?.content == "unpair" && it["inputs"]?.jsonObject?.containsKey("pairingId") == true }
        assumeTrue("no unpair vector with a pairingId yet", cases.isNotEmpty())
        val seed = vectors["seedHex"]!!.jsonPrimitive.content
        val phone = PhoneKeys(ByteArray(seed.length / 2) { seed.substring(it * 2, it * 2 + 2).toInt(16).toByte() })
        for (c in cases) {
            val name = c["name"]!!.jsonPrimitive.content
            val i = c["inputs"]!!.jsonObject
            fun s(k: String) = i[k]!!.jsonPrimitive.content
            val message = unpairMessage(s("reqId"), s("phoneId"), s("deviceId"), s("pairingId"), i["sentAt"]!!.jsonPrimitive.long)
            assertEquals(name, c["message"]!!.jsonPrimitive.content, message.toString(Charsets.UTF_8))
            assertEquals(name, c["signature"]!!.jsonPrimitive.content, phone.sign(message))
            assertTrue(name, verify(phone.publicKey, message, c["signature"]!!.jsonPrimitive.content))
        }
    }
}
