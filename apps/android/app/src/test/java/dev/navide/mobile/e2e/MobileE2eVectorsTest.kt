package dev.navide.mobile.e2e

import dev.navide.mobile.connection.sessionEvent
import dev.navide.mobile.crypto.concatBytes
import dev.navide.mobile.crypto.hex
import dev.navide.mobile.crypto.sha256
import dev.navide.mobile.crypto.sha256hex
import dev.navide.mobile.crypto.utf8
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.model.PaneReply
import dev.navide.mobile.model.receiveReply
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.longOrNull
import org.bouncycastle.crypto.params.X25519PrivateKeyParameters
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.junit.runners.Parameterized

/**
 * The shared vectors (plan 0-2-59_56ea32, 7.1): apps/docs/mobile/vectors/mobile-e2e-v1.json,
 * on the test classpath through app/build.gradle.kts, pinned by sha256. The keys in it are
 * fixed test-only values derived from seed labels. One test per case: sealing must match
 * byte for byte, opening must give the case's `open`.
 */
@RunWith(Parameterized::class)
class MobileE2eVectorsTest(private val name: String, private val case: JsonObject) {
    private val failures = mutableListOf<String>()

    private fun check(field: String, expected: Any?, actual: Any?) {
        if (expected != actual) failures += "$name: $field expected <$expected> actual <$actual>"
    }

    @Test
    fun vectorCase() {
        assumeTrue("$name: ${SKIPPED[name]}", name !in SKIPPED)
        val kind = case.s("kind")
        when {
            kind == "kid" -> check("kid", case.o("expect").s("kid"), e2eKid(strictB64u(case.o("input").s("encKey"))!!))
            kind == "desktopEncKey" -> desktopEncKey()
            kind == "encKeyReg" -> encKeyReg()
            kind == "pinState" -> pinState()
            name == "reply-too-large" -> tooLarge()
            else -> {
                case["copies"]?.jsonObject?.values?.forEach { seal(it.jsonObject) }
                if ("expect" in case) seal(case)
                if ("receive" in case) check("open", case.s("open"), open())
            }
        }
        assertTrue(failures.joinToString("\n"), failures.isEmpty())
    }

    private fun e2eKind(c: JsonObject) = E2eKind.entries.single { it.wire == c.s("kind") }

    private fun recipientKey(c: JsonObject): E2eKeyPair = when (c.s("recipient")) {
        "phone" -> phoneEnc
        "phone2" -> phone2Enc
        "desktop" -> deskEnc
        else -> error("$name: recipient ${c.s("recipient")}")
    }

    /** AAD lines from the frame; an answer's names come from the prompt the desktop kept. */
    private fun aadFields(kind: E2eKind, f: JsonObject, kid: String, state: JsonObject?): E2eAadFields {
        val names = if (kind == E2eKind.ANSWER) state?.o("prompt") ?: f else f
        return E2eAadFields(
            kind,
            f.text("deviceId"),
            f.text("phoneId"),
            f.text(
                when (kind) {
                    E2eKind.PROMPT, E2eKind.ANSWER -> "promptId"
                    E2eKind.REPLY -> "replyId"
                    E2eKind.DISPATCH -> "msgKey"
                },
            ),
            names.text("workspace"),
            names.text("paneName"),
            f[if (kind == E2eKind.PROMPT || kind == E2eKind.REPLY) "at" else "sentAt"].wireLong() ?: 0,
            kid,
            when (kind) {
                E2eKind.PROMPT -> f.text("kind")
                E2eKind.DISPATCH -> f.text("mode")
                E2eKind.REPLY -> f.text("inReplyTo")
                E2eKind.ANSWER -> ""
            },
        )
    }

    private fun inner(c: JsonObject): String = c["innerUtf8"]?.jsonPrimitive?.content ?: c.o("innerGen").let {
        it.s("prefix") + it.s("repeat").repeat(it.getValue("count").jsonPrimitive.int) + it.s("suffix")
    }

    private fun seal(c: JsonObject) {
        val kind = e2eKind(c)
        val direction = kind.direction
        val recipient = recipientKey(c)
        val expect = c.o("expect")
        val e = expect.o("e2e")
        val aad = aadFields(kind, c.o("frame"), recipient.kid, c["state"] as? JsonObject ?: case["state"] as? JsonObject)
        val eph = hexBytes(c.s("ephPrivHex"))
        val epk = X25519PrivateKeyParameters(eph, 0).generatePublicKey().encoded
        check("aadUtf8", expect.s("aadUtf8"), e2eAad(aad))
        check("info", expect.s("info"), String(e2eInfo(direction, kind), Charsets.UTF_8))
        check("saltHex", expect.s("saltHex"), hex(concatBytes(epk, recipient.publicKey)))
        val shared = agree(X25519PrivateKeyParameters(eph, 0), recipient.publicKey)!!
        check("sharedHex", expect.s("sharedHex"), hex(shared))
        check("keyHex", expect.s("keyHex"), hex(e2eKey(shared, epk, recipient.publicKey, e2eInfo(direction, kind))))
        val sealed = sealE2e(direction, kind, recipient.publicKey, inner(c), aad, eph, strictB64u(c.s("nonceB64u"))!!)
        val ct = sealed.envelope.ct
        if ("ct" in expect) check("ct", expect.s("ct"), ct) else check("ctSha256", expect.s("ctSha256"), sha256hex(ct))
        check("sigMessageUtf8", expect.s("sigMessageUtf8"), String(sealed.signatureMessage, Charsets.UTF_8))
        val sig = (if (direction == E2eDirection.D2P) deskSign else phoneSign).sign(sealed.signatureMessage)
        check("sig", expect.s("sig"), sig)
        check("e2e.v", e.getValue("v").jsonPrimitive.int, sealed.envelope.v)
        check("e2e.kid", e.s("kid"), sealed.envelope.kid)
        check("e2e.epk", e.s("epk"), sealed.envelope.epk)
        check("e2e.nonce", e.s("nonce"), sealed.envelope.nonce)
        if ("ct" in e) check("e2e.ct", e.s("ct"), ct) else check("e2e.ctSha256", e.s("ctSha256"), sha256hex(ct))
        if (direction == E2eDirection.D2P) check("e2e.sig", e.s("sig"), sig) else check("e2e has no sig", false, "sig" in e)
    }

    /** The phone's own path for d2p (the transport's openIncoming); the reference opener for p2d. */
    private fun open(): String {
        val kind = e2eKind(case)
        val f = case.o("receive")
        val state = case["state"] as? JsonObject
        val pinned = state?.get("pinned")?.jsonPrimitive?.booleanOrNull == true
        val own = recipientKey(case)
        if (kind.direction == E2eDirection.D2P) {
            val now = state?.get("now")?.jsonPrimitive?.longOrNull ?: System.currentTimeMillis()
            val receiver = E2eReceiver(f.text("deviceId"), f.text("phoneId"), deskSign.publicKey, own, pinned, "unreadable", now)
            return when (val r = openIncoming(kind, f, receiver)) {
                E2eIncoming.Plain -> "plain"
                is E2eIncoming.Dropped -> r.reason
                is E2eIncoming.Frame -> {
                    if (r.result is E2eOpenResult.Ok) {
                        assertNotNull("$name: parses as before", sessionEvent(r.frame))
                        val seen = state?.get("seen")?.jsonArray?.map { it.jsonPrimitive.content }.orEmpty()
                        if (kind == E2eKind.REPLY && f.text("replyId") in seen) return replyReplay(f)
                    }
                    r.result.reason
                }
            }
        }
        if (f["e2e"] == null) return if (pinned) "plaintext_downgrade" else "plain"
        if (carriesPlaintext(kind, f)) return "plaintext_downgrade"
        val e = f.o("e2e")
        val envelope = E2eEnvelope(e["v"].wireLong()?.toInt() ?: 0, e.text("kid"), e.text("epk"), e.text("nonce"), e.text("ct"))
        return openE2e(kind.direction, envelope, f.text("sig"), aadFields(kind, f, own.kid, state), own, phoneSign.publicKey).reason
    }

    /** The phone's replyId dedupe as today: a reply already kept is not added again. */
    private fun replyReplay(f: JsonObject): String {
        val kept = listOf(PaneReply(f.text("replyId"), f.text("deviceId"), f.text("workspace"), f.text("paneName"), f.text("inReplyTo"), "earlier", 1))
        val again = kept[0].copy(text = "again")
        return if (receiveReply(kept, again) {} == kept) "replay" else "ok"
    }

    private fun currentPin(): E2ePin? = (case.o("state")["current"] as? JsonObject)?.let { E2ePin(it.s("encKey"), it.getValue("encKeyAt").wireLong()!!) }

    private fun verdict(pinned: E2ePin?, published: DesktopE2e, next: E2ePin?): String = when {
        next != null -> "ok"
        pinned != null && published.encKey == pinned.desktopEncKey && published.encKeyAt == pinned.desktopEncKeyAt -> "same"
        else -> "rejected_key"
    }

    /** The phone's own rule: [acceptDesktopEncKey] against the pinned desktop signing key. */
    private fun desktopEncKey() {
        val p = case.o("publish")
        // sigMessageUtf8 is what was signed; in a rejected case the published fields were changed after.
        val rebuilt = String(desktopEncKeyMessage(case.s("deviceId"), p.s("encKey"), p.getValue("encKeyAt").wireLong()!!), Charsets.UTF_8)
        if (case.s("open") != "rejected_key") check("sigMessageUtf8", case.s("sigMessageUtf8"), rebuilt)
        val published = DesktopE2e(1, p.text("encKey"), p["encKeyAt"].wireLong(), p.text("sig"))
        val pinned = currentPin()
        check("open", case.s("open"), verdict(pinned, published, acceptDesktopEncKey(pinned, case.s("deviceId"), deskSign.publicKey, published)))
    }

    /**
     * The registration the phone signs into mobile.hello: the message, and for the phone's own
     * key the exact signature. Accepting it is the desktop's check (not on the phone).
     */
    private fun encKeyReg() {
        val h = case.o("hello")
        val at = h.getValue("encKeyAt").wireLong()!!
        // sigMessageUtf8 is what was signed; in a rejected case it differs from what the desktop rebuilds.
        val rebuilt = String(encKeyMessage(case.s("deviceId"), case.s("phoneId"), h.s("encKey"), at), Charsets.UTF_8)
        if (case.s("open") == "rejected_key") {
            if (rebuilt != case.s("sigMessageUtf8")) {
                // Signed for other fields: strict Ed25519 over what the desktop rebuilds must refuse it.
                val sig = strictB64u(h.s("encKeySig"), 86)
                val ok = sig != null && verifyStrict(strictB64u(phoneSign.publicKey)!!, rebuilt.toByteArray(Charsets.UTF_8), sig)
                check("open", case.s("open"), if (ok) "ok" else "rejected_key")
            }
        } else {
            check("sigMessageUtf8", case.s("sigMessageUtf8"), rebuilt)
        }
        if (h.s("encKey") == phoneEnc.encKey) {
            val signedFor = case.s("sigMessageUtf8").split('\n')
            val signed = e2eHello(phoneSign, E2eKeyPair(phoneEnc.privateKey, at), signedFor[1], signedFor[2])
            check("hello.encKeySig", h.s("encKeySig"), signed.encKeySig)
        }
    }

    /** A hello (here: a roster) stripped of its e2e fields keeps the pin as it was. */
    private fun pinState() {
        val pinned = currentPin()!!
        val published = parseDesktopE2e(case.getValue("hello")) ?: DesktopE2e(null, null, null, null)
        val next = acceptDesktopEncKey(pinned, keys.s("deviceId"), deskSign.publicKey, published)
        val kept = next ?: pinned
        val want = case.o("expect").o("state")
        check("state", E2ePin(want.s("encKey"), want.getValue("encKeyAt").wireLong()!!, want.getValue("e2ePinned").jsonPrimitive.booleanOrNull!!), kept)
        check("open", case.s("open"), verdict(pinned, published, next))
    }

    /** The sender refuses an inner over the limit; the phone's limits are the file's. */
    private fun tooLarge() {
        val limits = root.o("limits").o("innerMax")
        check("innerMax.dispatch", limits.getValue("dispatch").jsonPrimitive.int, MAX_DISPATCH_INNER)
        check("innerMax.answer", limits.getValue("answer").jsonPrimitive.int, MAX_ANSWER_INNER)
        val bytes = utf8(inner(case)).size
        check("innerBytes", case.getValue("innerBytes").jsonPrimitive.int, bytes)
        check("open", "too_large", if (bytes > limits.getValue("reply").jsonPrimitive.int) "too_large" else "ok")
    }

    companion object {
        const val VECTOR_FILE = "mobile-e2e-v1.json"

        /** apps/docs/mobile/vectors/mobile-e2e-v1.json at fd58c95a0 (feat/mobile-e2e-desktop-0259). */
        const val PINNED_SHA256 = "878075ef561a933dd6aa7dac86469b9dc93dff34fae7db5b32493f6f30ef8d02"

        /** Cases for parts the phone does not have or that are not built yet; each one named. */
        val SKIPPED = mapOf(
            "dispatch-replay" to "desktop-receiver rule: n/a on phone",
            "dispatch-stale-future" to "desktop-receiver rule: n/a on phone",
            "dispatch-stale-past" to "desktop-receiver rule: n/a on phone",
            "dispatch-at-11-min-ahead" to "desktop-receiver rule: n/a on phone",
            "dispatch-resend-same-msgkey" to "desktop-receiver rule: n/a on phone",
            "answer-second" to "desktop-receiver rule: n/a on phone",
            "answer-changed" to "desktop-receiver rule: n/a on phone",
            "prev-key-inside-24h" to "desktop-receiver rule: n/a on phone",
            "prev-key-past-24h" to "desktop-receiver rule: n/a on phone",
            "reply-stale" to "24h reply dedupe: deferred",
            "pair-proof" to "pairing v2/v3: not built, deferred to 0.2.60",
            "pair-digits" to "pairing v2/v3: not built, deferred to 0.2.60",
            "approval-v3" to "pairing v2/v3: not built, deferred to 0.2.60",
        )

        private val bytes: ByteArray by lazy {
            val b = MobileE2eVectorsTest::class.java.classLoader!!.getResourceAsStream(VECTOR_FILE)?.readBytes()
            assertNotNull("$VECTOR_FILE is not on the test classpath", b)
            assertEquals("$VECTOR_FILE changed: review it, then update the pin", PINNED_SHA256, hex(sha256(b!!)))
            b
        }
        private val root: JsonObject by lazy { Json.parseToJsonElement(bytes.toString(Charsets.UTF_8)).jsonObject }
        private val keys: JsonObject by lazy { root.o("keys") }

        private fun pair(priv: String, pub: String, kid: String): E2eKeyPair {
            val k = E2eKeyPair(hexBytes(keys.s(priv)), 1)
            assertEquals(pub, keys.s(pub), k.encKey)
            assertEquals(kid, keys.s(kid), k.kid)
            return k
        }

        private val phoneEnc by lazy { pair("phoneEncPrivHex", "phoneEncPub", "phoneEncKid") }
        private val phone2Enc by lazy { pair("phone2EncPrivHex", "phone2EncPub", "phone2EncKid") }
        private val deskEnc by lazy { pair("desktopEncPrivHex", "desktopEncPub", "desktopEncKid") }
        private val deskSign by lazy { PhoneKeys(hexBytes(keys.s("desktopSignSeedHex"))).also { assertEquals(keys.s("desktopSignPub"), it.publicKey) } }
        private val phoneSign by lazy { PhoneKeys(hexBytes(keys.s("phoneSignSeedHex"))).also { assertEquals(keys.s("phoneSignPub"), it.publicKey) } }

        @JvmStatic
        @Parameterized.Parameters(name = "{0}")
        fun cases(): List<Array<Any>> {
            val all = root.getValue("cases").jsonArray.map { it.jsonObject }
            val names = all.map { it.s("name") }.toSet()
            assertTrue("skip list names a case not in the file: ${SKIPPED.keys - names}", names.containsAll(SKIPPED.keys))
            return all.map { arrayOf(it.s("name"), it) }
        }

        private fun JsonObject.o(key: String): JsonObject = getValue(key).jsonObject
        private fun JsonObject.s(key: String): String = getValue(key).jsonPrimitive.content
        private fun JsonObject.text(key: String): String = (this[key] as? JsonPrimitive)?.takeIf { it.isString }?.content.orEmpty()
        private fun hexBytes(h: String): ByteArray = ByteArray(h.length / 2) { h.substring(it * 2, it * 2 + 2).toInt(16).toByte() }
    }
}
