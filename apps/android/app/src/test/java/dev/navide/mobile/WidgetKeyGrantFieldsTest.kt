package dev.navide.mobile

import dev.navide.mobile.crypto.hex
import dev.navide.mobile.crypto.sha256
import dev.navide.mobile.crypto.toBase64Url
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.widgets.AgentWidgetStore
import dev.navide.mobile.widgets.AgentWidgetSync
import dev.navide.mobile.widgets.WidgetKeyRecord
import dev.navide.mobile.widgets.isKey32
import dev.navide.mobile.widgets.isWireId
import dev.navide.mobile.widgets.widgetKeyGrantText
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

    @Test
    fun theSignedTextMatchesTheVectorTheComputerAndIosUse() {
        // Public made-up values shared by the computer, iOS and Android tests; the keys are built here.
        fun text(reqId: String) = widgetKeyGrantText(
            deviceId = "3f2c8a1e-5b7d-4c9a-8e21-0d4b6f9a7c35",
            phoneId = "ph_q8Xk2LmN0pRs4TuV",
            reqId = reqId,
            xpub = "B".repeat(42) + "A",
            epk = "C".repeat(42) + "A",
            ke = 3,
            digest = "eea717bb32b2aa966c1ce8efc59a6bbb6b96a06b9be70850753e8906ec6bc235",
            accountSignPub = "D".repeat(42) + "A",
        )
        assertEquals("27d1f2f6367ef39318e7bc9b26c1c4cc77a186c1740c23eec0b38a7a722a9b25", hex(sha256(text("Zm9vYmFyYmF6cXV4MTIzNA"))))
        assertEquals("f97220e396e3e674e2d6554524ce9376a10ba92b85d9eddcb8db806000a0a62d", hex(sha256(text("rotate:3"))))
    }
}
