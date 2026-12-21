package dev.navide.mobile.e2e

import dev.navide.mobile.crypto.fromBase64Url
import dev.navide.mobile.crypto.hex
import dev.navide.mobile.crypto.sha256
import dev.navide.mobile.identity.PhoneKeys
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.long
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Ignore
import org.junit.Test

/**
 * The shared vectors (plan 0-2-59_56ea32, 7.1): apps/docs/mobile/vectors/mobile-e2e-v1.json,
 * on the test classpath through app/build.gradle.kts. The keys in it are fixed test-only values.
 */
@Ignore("mobile-e2e-v1.json is not produced yet by the desktop side; pin its sha256 below when it lands")
class MobileE2eVectorsTest {
    @Test
    fun vectorFileMatchesPinAndEveryCasePasses() {
        val bytes = javaClass.classLoader!!.getResourceAsStream(VECTOR_FILE)?.readBytes()
        assertNotNull("$VECTOR_FILE is not on the test classpath", bytes)
        assertEquals("$VECTOR_FILE changed: review it, then update the pin", PINNED_SHA256, hex(sha256(bytes!!)))
        val root = Json.parseToJsonElement(bytes.toString(Charsets.UTF_8)).jsonObject
        val keys = root.getValue("keys").jsonObject
        val phoneEnc = E2eKeyPair(hexBytes(keys.s("phoneEncPrivHex")), 1)
        val deskEnc = E2eKeyPair(hexBytes(keys.s("desktopEncPrivHex")), 1)
        val deskSign = PhoneKeys(hexBytes(keys.s("desktopSignSeedHex")))
        val phoneSign = PhoneKeys(hexBytes(keys.s("phoneSignSeedHex")))
        assertEquals(keys.s("phoneEncKid"), phoneEnc.kid)
        assertEquals(keys.s("desktopEncKid"), deskEnc.kid)
        assertEquals(keys.s("phone2EncKid"), E2eKeyPair(hexBytes(keys.s("phone2EncPrivHex")), 1).kid)
        for (case in root.getValue("cases").jsonArray.map { it.jsonObject }) {
            val kind = E2eKind.entries.firstOrNull { it.wire == case.s("kind") } ?: continue
            if ("mutate" in case || "state" in case) continue
            val name = case.s("name")
            val recipient = if (kind.direction == E2eDirection.D2P) phoneEnc else deskEnc
            val aad = aadFields(kind, case.getValue("frame").jsonObject, recipient.kid)
            val expect = case.getValue("expect").jsonObject
            val inner = case["innerUtf8"]?.jsonPrimitive?.content ?: continue
            val sealed = sealE2e(kind.direction, kind, recipient.publicKey, inner, aad, hexBytes(case.s("ephPrivHex")), fromBase64Url(case.s("nonceB64u")))
            assertEquals(name, expect.s("aadUtf8"), e2eAad(aad))
            assertEquals(name, expect.s("ct"), sealed.envelope.ct)
            assertEquals(name, expect.s("sigMessageUtf8"), String(sealed.signatureMessage, Charsets.UTF_8))
            val signer = if (kind.direction == E2eDirection.D2P) deskSign else phoneSign
            assertEquals(name, expect.s("sig"), signer.sign(sealed.signatureMessage))
            val e2e = expect.getValue("e2e").jsonObject
            val envelope = E2eEnvelope(e2e.getValue("v").jsonPrimitive.content.toInt(), e2e.s("kid"), e2e.s("epk"), e2e.s("nonce"), e2e.s("ct"))
            val result = openE2e(kind.direction, envelope, expect.s("sig"), aad, recipient, signer.publicKey)
            assertEquals(name, case.s("open"), result.reason)
        }
    }

    private fun aadFields(kind: E2eKind, f: JsonObject, kid: String): E2eAadFields {
        val id = when (kind) {
            E2eKind.PROMPT, E2eKind.ANSWER -> f.s("promptId")
            E2eKind.REPLY -> f.s("replyId")
            E2eKind.DISPATCH -> f.s("msgKey")
        }
        val time = f.getValue(if (kind == E2eKind.PROMPT || kind == E2eKind.REPLY) "at" else "sentAt").jsonPrimitive.long
        val extra = when (kind) {
            E2eKind.PROMPT -> f.s("kind")
            E2eKind.DISPATCH -> f.s("mode")
            E2eKind.REPLY -> f["inReplyTo"]?.jsonPrimitive?.content ?: ""
            E2eKind.ANSWER -> ""
        }
        return E2eAadFields(kind, f.s("deviceId"), f.s("phoneId"), id, f.s("workspace"), f.s("paneName"), time, kid, extra)
    }

    private fun JsonObject.s(key: String): String = getValue(key).jsonPrimitive.content

    private fun hexBytes(h: String): ByteArray = ByteArray(h.length / 2) { h.substring(it * 2, it * 2 + 2).toInt(16).toByte() }

    private companion object {
        const val VECTOR_FILE = "mobile-e2e-v1.json"

        /** Set when the desktop side publishes the file. */
        const val PINNED_SHA256 = "unset"
    }
}
