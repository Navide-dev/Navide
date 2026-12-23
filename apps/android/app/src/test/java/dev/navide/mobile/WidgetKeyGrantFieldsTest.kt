package dev.navide.mobile

import dev.navide.mobile.crypto.concatBytes
import dev.navide.mobile.crypto.fromBase64Url
import dev.navide.mobile.crypto.hex
import dev.navide.mobile.crypto.sha256
import dev.navide.mobile.crypto.toBase64Url
import dev.navide.mobile.crypto.utf8
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.identity.verify
import dev.navide.mobile.widgets.AgentWidgetStore
import dev.navide.mobile.widgets.AgentWidgetSync
import dev.navide.mobile.widgets.WidgetKeyRecord
import dev.navide.mobile.widgets.isKey32
import dev.navide.mobile.widgets.isWireId
import dev.navide.mobile.widgets.widgetGrantByMessage
import dev.navide.mobile.widgets.widgetKeyGrantMessage
import dev.navide.mobile.widgets.x25519Public
import java.io.File
import java.nio.file.Files
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.bouncycastle.crypto.params.X25519PrivateKeyParameters
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** protocol.md "Agent widgets → The account's keys": the fields a K grant signs keep to their charset. */
class WidgetKeyGrantFieldsTest {
    private val dir: File = Files.createTempDirectory("widget-grant-fields").toFile()
    private val phone = PhoneKeys(randomBytes(32))
    private val exchange = X25519PrivateKeyParameters(testRandom).encoded
    private val xpub = toBase64Url(x25519Public(exchange))
    private val computer = FakeComputer()
    private var savedKey: WidgetKeyRecord? = null

    @After
    fun tearDown() {
        dir.deleteRecursively()
    }

    private fun sync(phoneId: String = "phone-1", key: WidgetKeyRecord? = null) = AgentWidgetSync(
        AgentWidgetStore(dir),
        phoneId = phoneId,
        desktops = { listOf(computer.desktop) },
        sign = phone::sign,
        loadKey = { key },
        saveKey = { savedKey = it },
        exchangeKey = { exchange },
        now = { 1_797_000_000_000L },
        accountComputers = { listOf(computer.desktop) },
    )

    @Test
    fun aGrantForAPhoneIdWithANewlineIsRefusedThoughItIsSignedCorrectly() {
        val s = sync(phoneId = "phone-1\n")
        val request = s.start().single()
        assertTrue(s.handle(computer.grant(request, "phone-1\n")).isEmpty())
        assertNull(savedKey)
    }

    @Test
    fun aGrantWithAFieldOutsideItsCharsetIsDroppedWithoutAnAnswer() {
        val s = sync()
        val request = s.start().single()
        val grant = computer.grant(request, "phone-1")
        val bad = listOf(
            "deviceId" to JsonPrimitive("dev\n1"),
            "deviceId" to JsonPrimitive("d".repeat(65)),
            "reqId" to JsonPrimitive("req:1"),
            "reqId" to JsonPrimitive("rotate:01"),
            "epk" to JsonPrimitive(grant.s("epk") + "="),
            "accountSignPub" to JsonPrimitive("A".repeat(42) + "B"),
            "ke" to JsonPrimitive(0),
            "ke" to JsonPrimitive("1"),
        )
        for ((field, value) in bad) {
            assertTrue("$field=$value", s.handle(JsonObject(grant + (field to value))).isEmpty())
            assertNull(savedKey)
        }
        // The same grant with its own fields is taken.
        s.handle(grant)
        assertEquals(computer.record, savedKey)
    }

    @Test
    fun aMalformedGrantUnderAnotherAccountKeyDoesNotDropTheHeldKey() {
        val s = sync(key = computer.record)
        val other = FakeComputer("dev-9").rotate()
        val grant = other.rotationGrant(xpub, "phone-1")
        // Field check comes before the "account signing key differs" decision: K stays.
        assertTrue(s.handle(JsonObject(grant + ("deviceId" to JsonPrimitive("dev 9")))).isEmpty())
        assertEquals(1L, s.epoch)
        assertFalse(s.needsAnotherComputer)
    }

    @Test
    fun theCharsetsAreTheOnesTheComputerChecks() {
        assertTrue(isWireId("a"))
        assertTrue(isWireId("A_-9".repeat(16)))
        assertFalse(isWireId("a".repeat(65)))
        assertFalse(isWireId(""))
        assertFalse(isWireId("dev:1"))
        assertTrue(isKey32(xpub))
        assertFalse(isKey32("$xpub="))
        assertFalse(isKey32(toBase64Url(randomBytes(33))))
        assertTrue(isKey32("A".repeat(43)))
        assertFalse(isKey32("A".repeat(42) + "B"))
    }

    /** protocol.md "Computers on the keyring": the v2 grant text, `removed` signed in byte order. */
    private fun v2Vector(removed: List<String>, sig: String) {
        // The shared test keys: pairing Ed25519 seed bytes 32..63; public made-up values otherwise.
        val signingKey = PhoneKeys(ByteArray(32) { (32 + it).toByte() }).publicKey
        assertEquals("Kay64UG8yvCyLhqU000LxzYeUm0L_hLIl5S8kyKWbdc", signingKey)
        val nonce = "AAECAwQFBgcICQoL"
        val ct = "gIGCg4SFhoeIiYqLjI2Oj5CRkpOUlZaXmJmam5ydnp-goaKjpKWmp6ipqqusra6v"
        assertEquals("a27bf81813ff062b039a15e0cfafe5233914b1a3964c32b73382a8905001a7b5", hex(sha256(concatBytes(fromBase64Url(nonce), fromBase64Url(ct)))))
        fun text(r: List<String>) = widgetKeyGrantMessage(
            deviceId = "3f2c8a1e-5b7d-4c9a-8e21-0d4b6f9a7c35",
            phoneId = "9b1d2c3e-4f5a-4b6c-8d7e-1f2a3b4c5d6e",
            reqId = "rotate:2",
            xpub = "eaYx7t4b-cmPEgMs3q3Q56B5OY_HhriMyEbsia-FpRo",
            epk = "YGFiY2RlZmdoaWprbG1ub3BxcnN0dXZ3eHl6e3x9fn8",
            ke = 2,
            nonce = nonce,
            ct = ct,
            accountSignPub = "Pg14omFfwrzic21j3bsZ9sgzSEf8epu3kGk03PhRn9k",
            removed = r,
        )
        assertTrue(verify(signingKey, text(removed), sig))
        // Signed in byte order, whatever order the list came in.
        assertTrue(verify(signingKey, text(removed.reversed()), sig))
        // The v1 text, which leaves removed out, does not hold.
        val v1 = String(text(removed), Charsets.UTF_8).replace("/v2\n", "/v1\n").substringBeforeLast("\n")
        assertFalse(verify(signingKey, utf8(v1), sig))
    }

    @Test
    fun theV2GrantTextWithNothingRemovedMatchesTheVector() {
        v2Vector(emptyList(), "u6MWl0OU4I9AlEZd5-9hxlrkScrT0tTJ2erVgEIv1IXkt4osd22FYGkWlqoqUGKQOcl-ihueMs5Z7hN-in5YCg")
    }

    @Test
    fun theV2GrantTextWithTwoRemovedGivenUnsortedMatchesTheVector() {
        v2Vector(
            listOf("a1b2c3d4-0000-4000-8000-000000000002", "a1b2c3d4-0000-4000-8000-000000000001"),
            "e1gQI3AEYl-dCVqvg12ptV5RH38KqhgLEPKYG1Ht43NgO5SswK5q-tSy0z4BG7O7zo1no_xDcTgm9bT6YPO3DA",
        )
    }

    @Test
    fun theV2GrantTextSortsRemovedByBytesUppercaseFirst() {
        v2Vector(
            listOf("a1b2c3d4-lower-0001", "Z9-desk.mini:01", "A1B2C3D4-UPPER-0001"),
            "oLu-XZhBBnaA97mws6pH72EeX4Jd2AWXZtGpiwcZaDtZz9Z0BHr7PRIGGZPADd9WE8uLzrppx0hUqY_s4_XaDg",
        )
    }

    @Test
    fun theGrantByCertMatchesTheVectorTheComputerAndIosUse() {
        // The shared test keys: pairing Ed25519 seed bytes 32..63, X25519 private bytes 64..95.
        val signingKey = PhoneKeys(ByteArray(32) { (32 + it).toByte() }).publicKey
        val xpub = toBase64Url(x25519Public(ByteArray(32) { (64 + it).toByte() }))
        assertEquals("Kay64UG8yvCyLhqU000LxzYeUm0L_hLIl5S8kyKWbdc", signingKey)
        assertEquals("eaYx7t4b-cmPEgMs3q3Q56B5OY_HhriMyEbsia-FpRo", xpub)
        val text = widgetGrantByMessage(1, "3f2c8a1e-5b7d-4c9a-8e21-0d4b6f9a7c35", signingKey, xpub)
        assertEquals(
            "6e61766964652f7769646765742d6772616e742d62792f76320a310a33663263386131652d356237642d346339612d38653231" +
                "2d3064346236663961376333350a4b61793634554738797643794c6871553030304c787a5965556d304c5f684c496c355338" +
                "6b794b576264630a65615978377434622d636d5045674d7333713351353642354f595f486872694d7945627369612d4670526f",
            hex(text),
        )
        val accountSignPub = "Pg14omFfwrzic21j3bsZ9sgzSEf8epu3kGk03PhRn9k"
        val sig = "Qnm64ENtBUuEKaCnrPJxu0-w3j47gslkcKmnq5AC5anzwAW3M4zBDJUFW5ekvA_StpCFp-JKRyLhihLQ8Ag9Bw"
        assertTrue(verify(accountSignPub, text, sig))
        // The same signature does not hold for the v1 text, which leaves xpub out.
        assertFalse(verify(accountSignPub, utf8("navide/widget-grant-by/v1\n1\n3f2c8a1e-5b7d-4c9a-8e21-0d4b6f9a7c35\n$signingKey"), sig))
    }
}
