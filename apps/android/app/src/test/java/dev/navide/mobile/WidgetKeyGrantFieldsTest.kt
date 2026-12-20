package dev.navide.mobile

import dev.navide.mobile.crypto.toBase64Url
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.widgets.AgentWidgetStore
import dev.navide.mobile.widgets.AgentWidgetSync
import dev.navide.mobile.widgets.WidgetKeyRecord
import dev.navide.mobile.widgets.isKey32
import dev.navide.mobile.widgets.isWireId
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
}
