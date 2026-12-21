package dev.navide.mobile.e2e

import dev.navide.mobile.connection.helloFrame
import dev.navide.mobile.connection.parseFrame
import dev.navide.mobile.crypto.fromBase64Url
import dev.navide.mobile.crypto.toBase64Url
import dev.navide.mobile.identity.Credential
import dev.navide.mobile.identity.PairedDesktop
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.identity.verify
import java.io.File
import java.math.BigInteger
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

/**
 * Keys come from obviously fake fixed seeds made here, never real keys. The
 * byte-exact seal case was computed independently with Python `cryptography`
 * (X25519, HKDF-SHA256, AES-GCM, Ed25519) from the same seeds.
 */
class MobileE2eTest {
    private val deskSign = PhoneKeys(ByteArray(32) { (it + 1).toByte() })
    private val phoneSign = PhoneKeys(ByteArray(32) { (0xa0 + it).toByte() })
    private val phoneEnc = E2eKeyPair(ByteArray(32) { (0x40 + it).toByte() }, 1_766_000_000_000)
    private val deskEnc = E2eKeyPair(ByteArray(32) { (0x50 + it).toByte() }, 1_766_000_000_001)
    private val eph = ByteArray(32) { (0x60 + it).toByte() }
    private val nonce = ByteArray(12) { (0x70 + it).toByte() }

    private fun fields(kind: E2eKind, recipient: E2eKeyPair, workspace: String = "工作區\n第二行", paneName: String = "分格：測試\r\n😀") =
        E2eAadFields(kind, "desk-1", "phone-1", "p-1", workspace, paneName, 1_766_300_000_000, recipient.kid, if (kind == E2eKind.PROMPT) "choice" else "")

    private class Sealed(val envelope: E2eEnvelope, val sig: String, val aad: E2eAadFields)

    /** Seals like the real sender: d2p signed with the desktop key, p2d with the phone key. */
    private fun seal(kind: E2eKind, inner: String = """{"text":"hi"}""", aad: E2eAadFields? = null): Sealed {
        val recipient = if (kind.direction == E2eDirection.D2P) phoneEnc else deskEnc
        val f = aad ?: fields(kind, recipient)
        val s = sealE2e(kind.direction, kind, recipient.publicKey, inner, f, eph, nonce)
        val sig = if (kind.direction == E2eDirection.D2P) deskSign.sign(s.signatureMessage) else signP2d(phoneSign, s)
        return Sealed(s.envelope, sig, f)
    }

    private fun open(kind: E2eKind, s: Sealed, envelope: E2eEnvelope = s.envelope, sig: String = s.sig, aad: E2eAadFields = s.aad, direction: E2eDirection = kind.direction): E2eOpenResult {
        val own = if (kind.direction == E2eDirection.D2P) phoneEnc else deskEnc
        val signer = if (kind.direction == E2eDirection.D2P) deskSign else phoneSign
        return openE2e(direction, envelope, sig, aad, own, signer.publicKey)
    }

    /** A valid signature over a tampered envelope, so the format check itself is what refuses it. */
    private fun resign(kind: E2eKind, s: Sealed, envelope: E2eEnvelope): String {
        val own = if (kind.direction == E2eDirection.D2P) phoneEnc else deskEnc
        val signer = if (kind.direction == E2eDirection.D2P) deskSign else phoneSign
        val ct = runCatching { fromBase64Url(envelope.ct) }.getOrDefault(ByteArray(0))
        return signer.sign(e2eSignatureMessage(kind.direction, e2eAad(s.aad.copy(recipientKid = own.kid)), envelope.epk, envelope.nonce, ct))
    }

    private fun flipLastBit(b64u: String): String {
        val alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
        return b64u.dropLast(1) + alphabet[alphabet.indexOf(b64u.last()) xor 1]
    }

    private fun assertBad(r: E2eOpenResult) = assertSame(E2eOpenResult.BadSignature, r)

    @Test
    fun kidIsFirstEightBytesOfSha256AsBase64Url() {
        val kid = e2eKid(ByteArray(32) { it.toByte() })
        assertEquals("Yw3NKWbEM2Y", kid)
        assertEquals(11, kid.length)
        assertEquals("Z8ov_W_p76s", phoneEnc.kid)
    }

    @Test
    fun infoAndAadLinesWithChineseAndNewlineNames() {
        assertEquals("navide/mobile-e2e/v1/key/d2p\nprompt", String(e2eInfo(E2eDirection.D2P, E2eKind.PROMPT), Charsets.UTF_8))
        assertEquals("navide/mobile-e2e/v1/key/p2d\nanswer", String(e2eInfo(E2eDirection.P2D, E2eKind.ANSWER), Charsets.UTF_8))
        val aad = e2eAad(E2eAadFields(E2eKind.DISPATCH, "desk-1", "phone-1", "mk-1", "工作區\n第二行", "分格：測試\r\n😀", 1_766_300_000_000, "Yw3NKWbEM2Y", "queue"))
        assertEquals(
            listOf(
                "navide/mobile-e2e/v1/aad/p2d",
                "dispatch",
                "desk-1",
                "phone-1",
                "mk-1",
                "ff018a2ccd920ce734a75a007e1a3a2ef1c90e181389775fd8e54e9637350716",
                "5d53bfeda67b3dc5c9782c94f0c477196f97db6eb2264100857429303f4bcc43",
                "1766300000000",
                "Yw3NKWbEM2Y",
                "queue",
            ).joinToString("\n"),
            aad,
        )
        assertEquals(10, aad.split("\n").size)
    }

    @Test
    fun timeMustBeAPositiveSafeInteger() {
        assertEquals("1", e2eTime(1))
        assertEquals("9007199254740991", e2eTime(9_007_199_254_740_991))
        for (bad in listOf(0L, -1L, 9_007_199_254_740_992L)) {
            try {
                e2eTime(bad)
                fail("accepted $bad")
            } catch (_: IllegalArgumentException) {
            }
        }
    }

    @Test
    fun sealMatchesIndependentReferenceByteForByte() {
        assertEquals("eaYx7t4b-cmPEgMs3q3Q56B5OY_HhriMyEbsia-FpRo", phoneEnc.encKey)
        val s = seal(E2eKind.PROMPT, """{"title":"Hi","body":"x"}""")
        assertEquals(E2eEnvelope(1, "Z8ov_W_p76s", "Z13VdO13iTELPS52gfN5C0ZsdzsVIf7PNld5WDcepS8", "cHFyc3R1dnd4eXp7", "mbCa6lwntqs3mO271OGLwm0S5W2jVv2C5whJUCbdQIiypbrm-U3Yp34"), s.envelope)
        assertEquals("qau6_0gGg8P_gZkH26cvRZTxJizgUP7x9LQdogJA2H1PHHwHZP8s3wdsS8B-Q6--xV82Owvs-Q4qtD5W45IuDw", s.sig)
    }

    @Test
    fun sealThenOpenForEachKind() {
        for (kind in E2eKind.entries) {
            val inner = """{"text":"你好 👋 ${kind.wire}"}"""
            val r = open(kind, seal(kind, inner))
            assertTrue("$kind: $r", r is E2eOpenResult.Ok)
            assertEquals(inner, (r as E2eOpenResult.Ok).inner)
        }
    }

    @Test
    fun freshEphemeralAndNonceEachSeal() {
        val f = fields(E2eKind.REPLY, phoneEnc)
        val a = sealE2e(E2eDirection.D2P, E2eKind.REPLY, phoneEnc.publicKey, "{}", f).envelope
        val b = sealE2e(E2eDirection.D2P, E2eKind.REPLY, phoneEnc.publicKey, "{}", f).envelope
        assertFalse(a.epk == b.epk || a.nonce == b.nonce)
    }

    @Test
    fun anyChangedAadFieldIsABadSignature() {
        val s = seal(E2eKind.PROMPT)
        val changed = listOf(
            s.aad.copy(deviceId = "desk-2"),
            s.aad.copy(phoneId = "phone-2"),
            s.aad.copy(messageId = "p-2"),
            s.aad.copy(workspace = "工作區\n第三行"),
            s.aad.copy(paneName = "other"),
            s.aad.copy(time = s.aad.time + 1),
            s.aad.copy(extra = "text"),
            s.aad.copy(kind = E2eKind.REPLY),
        )
        for (aad in changed) assertBad(open(E2eKind.PROMPT, s, aad = aad))
        assertBad(open(E2eKind.PROMPT, s, aad = s.aad.copy(time = 0)))
    }

    @Test
    fun flippedCtBitWrongSignerAndNonCanonicalSIsBadSignature() {
        val s = seal(E2eKind.REPLY)
        val ct = fromBase64Url(s.envelope.ct).also { it[0] = (it[0].toInt() xor 1).toByte() }
        assertBad(open(E2eKind.REPLY, s, envelope = s.envelope.copy(ct = toBase64Url(ct))))
        val message = e2eSignatureMessage(E2eDirection.D2P, e2eAad(s.aad), s.envelope.epk, s.envelope.nonce, fromBase64Url(s.envelope.ct))
        assertTrue(verify(deskSign.publicKey, message, s.sig))
        assertBad(open(E2eKind.REPLY, s, sig = phoneSign.sign(message)))
        // S + L verifies under a lax verifier; strict mode refuses it.
        val sig = fromBase64Url(s.sig)
        val l = BigInteger.ONE.shiftLeft(252).add(BigInteger("27742317777372353535851937790883648493"))
        val sPlusL = BigInteger(1, sig.copyOfRange(32, 64).reversedArray()).add(l).toByteArray().reversedArray().copyOf(32)
        val malleable = sig.copyOfRange(0, 32) + sPlusL
        assertBad(open(E2eKind.REPLY, s, sig = toBase64Url(malleable)))
        assertFalse(verifyStrict(fromBase64Url(deskSign.publicKey), ByteArray(1), malleable))
    }

    @Test
    fun nonCanonicalBase64UrlIsBadSignature() {
        val s = seal(E2eKind.DISPATCH)
        val e = s.envelope
        val badOnes = listOf(
            e.copy(epk = e.epk + "="),
            e.copy(epk = flipLastBit(e.epk)),
            e.copy(nonce = e.nonce + "="),
            e.copy(ct = e.ct + "="),
            e.copy(ct = "+" + e.ct.drop(1)),
            e.copy(kid = e.kid + "="),
            e.copy(kid = flipLastBit(e.kid)),
        )
        for (bad in badOnes) {
            assertBad(open(E2eKind.DISPATCH, s, envelope = bad, sig = resign(E2eKind.DISPATCH, s, bad)))
        }
        assertBad(open(E2eKind.DISPATCH, s, sig = s.sig + "="))
        assertBad(open(E2eKind.DISPATCH, s, sig = flipLastBit(s.sig)))
        assertNull(strictB64u("AB=="))
        assertNull(strictB64u("AB"))
    }

    @Test
    fun shortTagWrongNonceLengthsAndEmptyCtAreRefused() {
        val s = seal(E2eKind.ANSWER)
        val e = s.envelope
        val ct = fromBase64Url(e.ct)
        // Short tag as a sender would send it: the signature no longer matches.
        assertBad(open(E2eKind.ANSWER, s, envelope = e.copy(ct = toBase64Url(ct.copyOf(ct.size - 1)))))
        for (bad in listOf(
            e.copy(nonce = toBase64Url(ByteArray(11) { 1 })),
            e.copy(nonce = toBase64Url(ByteArray(13) { 1 })),
            e.copy(ct = ""),
            e.copy(ct = toBase64Url(ct.copyOf(17))),
            e.copy(v = 2),
        )) {
            assertBad(open(E2eKind.ANSWER, s, envelope = bad, sig = resign(E2eKind.ANSWER, s, bad)))
        }
    }

    @Test
    fun smallOrderEpkFailsToOpen() {
        val s = seal(E2eKind.PROMPT)
        val zero = s.envelope.copy(epk = toBase64Url(ByteArray(32)))
        assertSame(E2eOpenResult.OpenFailed, open(E2eKind.PROMPT, s, envelope = zero, sig = resign(E2eKind.PROMPT, s, zero)))
        // p - 1 with the top bit set: libsodium ignores that bit.
        val high = ByteArray(32) { 0xff.toByte() }.also { it[0] = 0xec.toByte() }
        assertTrue(isSmallOrderX25519(high))
        assertFalse(isSmallOrderX25519(phoneEnc.publicKey))
        try {
            sealE2e(E2eDirection.D2P, E2eKind.PROMPT, ByteArray(32), "{}", fields(E2eKind.PROMPT, phoneEnc).copy(recipientKid = e2eKid(ByteArray(32))))
            fail("sealed to a small-order key")
        } catch (_: IllegalArgumentException) {
        }
    }

    @Test
    fun directionMustMatchKind() {
        val s = seal(E2eKind.PROMPT)
        assertBad(open(E2eKind.PROMPT, s, direction = E2eDirection.P2D))
        for ((dir, kind) in listOf(E2eDirection.P2D to E2eKind.PROMPT, E2eDirection.D2P to E2eKind.DISPATCH)) {
            try {
                sealE2e(dir, kind, phoneEnc.publicKey, "{}", fields(kind, phoneEnc))
                fail("sealed $kind as $dir")
            } catch (_: IllegalArgumentException) {
            }
        }
    }

    @Test
    fun otherKidIsStaleKeyAndNonJsonInnerFailsToOpen() {
        val s = seal(E2eKind.REPLY)
        val other = E2eKeyPair(ByteArray(32) { (0x30 + it).toByte() }, 1)
        assertSame(E2eOpenResult.StaleKey, openE2e(E2eDirection.D2P, s.envelope, s.sig, s.aad, other, deskSign.publicKey))
        assertSame(E2eOpenResult.OpenFailed, open(E2eKind.REPLY, seal(E2eKind.REPLY, "not json")))
    }

    @Test
    fun encKeySignatureMessageAndHelloFields() {
        val msg = encKeyMessage("desk-1", "phone-1", phoneEnc.encKey, 1_766_000_000_000)
        assertEquals("navide/mobile-e2e/v1/enc-key/phone\ndesk-1\nphone-1\neaYx7t4b-cmPEgMs3q3Q56B5OY_HhriMyEbsia-FpRo\n1766000000000", String(msg, Charsets.UTF_8))
        val c = Credential("phone-1", "tok", listOf(PairedDesktop("desk-1", "Desk", deskSign.publicKey)))
        val hello = PhoneE2e({ phoneSign }, { phoneEnc }).hello(c)!!
        assertTrue(verify(phoneSign.publicKey, msg, hello.encKeySig))
        val f = parseFrame(helloFrame("phone-1", "tok", "en", appVersion = "1.0.0", e2e = hello))!!
        assertEquals(JsonPrimitive(1), f["e2e"])
        assertEquals(JsonPrimitive(phoneEnc.encKey), f["encKey"])
        assertEquals(JsonPrimitive(1_766_000_000_000), f["encKeyAt"])
        assertEquals(JsonPrimitive(hello.encKeySig), f["encKeySig"])
        val plain = parseFrame(helloFrame("phone-1", "tok", "en", appVersion = "1.0.0"))!!
        assertTrue(listOf("e2e", "encKey", "encKeyAt", "encKeySig").none { it in plain })
        assertNull(PhoneE2e({ phoneSign }, { phoneEnc }).hello(c.copy(desktops = emptyList())))
    }

    @Test
    fun e2eKeyLivesInItsOwnStoreThatWidgetCodeNeverReaches() {
        val main = File("src/main/java/dev/navide/mobile")
        // The store widgets build has no E2E entry at all.
        val secure = File(main, "identity/SecureStore.kt").readText()
        assertFalse(secure.contains("e2e", ignoreCase = true))
        // Its own preferences file under its own Keystore key.
        val e2eStore = File(main, "e2e/store/E2eStore.kt").readText()
        assertTrue(e2eStore.contains("getSharedPreferences(\"navide.e2e\""))
        assertTrue(e2eStore.contains("const val ALIAS = \"navide.e2e\""))
        assertFalse(secure.contains("\"navide.e2e\""))
        // Only the main app's ViewModel opens it; no widget source names it or its package.
        val openers = main.walk().filter { it.isFile && it.extension == "kt" && it.parentFile.name != "store" }
            .filter { it.readText().contains("E2eStore") }.map { it.name }.toList()
        assertEquals(listOf("NavideViewModel.kt"), openers)
        val widgets = File(main, "widgets").walk().filter { it.isFile }.toList()
        assertTrue(widgets.isNotEmpty())
        for (f in widgets) {
            val text = f.readText()
            for (name in listOf("E2eStore", "e2e.store", "navide.e2e", "E2eKeyPair", "PhoneE2e", "e2eKey", "dev.navide.mobile.e2e", "NavideViewModel")) {
                assertFalse("${f.name} references $name", text.contains(name))
            }
        }
    }

    @Test
    fun e2eFrameWithPlaintextFieldsIsADowngrade() {
        val e2e = buildJsonObject { put("v", 1) }
        assertTrue(carriesPlaintext(E2eKind.DISPATCH, buildJsonObject { put("e2e", e2e); put("text", "hi") }))
        assertTrue(carriesPlaintext(E2eKind.ANSWER, buildJsonObject { put("e2e", e2e); put("promptDigest", "d") }))
        assertTrue(carriesPlaintext(E2eKind.PROMPT, buildJsonObject { put("e2e", e2e); put("title", "t") }))
        assertTrue(carriesPlaintext(E2eKind.REPLY, buildJsonObject { put("e2e", e2e); put("text", "t") }))
        assertFalse(carriesPlaintext(E2eKind.PROMPT, buildJsonObject { put("e2e", e2e); put("kind", "choice"); put("promptId", "p-1") }))
        assertEquals("plaintext_downgrade", E2eOpenResult.PlaintextDowngrade.reason)
    }

    @Test
    fun differentKeysGiveDifferentKids() {
        assertFalse(phoneEnc.kid == deskEnc.kid)
        assertArrayEquals(phoneEnc.publicKey, E2eKeyPair(phoneEnc.privateKey, 2).publicKey)
    }
}
