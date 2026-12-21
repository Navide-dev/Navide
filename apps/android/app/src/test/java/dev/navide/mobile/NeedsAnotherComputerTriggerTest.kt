package dev.navide.mobile

import dev.navide.mobile.crypto.toBase64Url
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.widgets.AgentWidgetParse
import dev.navide.mobile.widgets.AgentWidgetStore
import dev.navide.mobile.widgets.AgentWidgetSync
import dev.navide.mobile.widgets.HomeWidgetFace
import dev.navide.mobile.widgets.WidgetKeyRecord
import dev.navide.mobile.widgets.WidgetResyncStatus
import dev.navide.mobile.widgets.WidgetSyncState
import dev.navide.mobile.widgets.homeWidgetFace
import dev.navide.mobile.widgets.markNeedsAnotherComputer
import dev.navide.mobile.widgets.x25519Public
import java.io.File
import java.nio.file.Files
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.bouncycastle.crypto.params.X25519PrivateKeyParameters
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** protocol.md "needs to pair another computer": when the phone enters it, and how it ends. */
class NeedsAnotherComputerTriggerTest {
    private val dir: File = Files.createTempDirectory("needs-another").toFile()
    private val phone = PhoneKeys(randomBytes(32))
    private val exchange = X25519PrivateKeyParameters(testRandom).encoded
    private val xpub = toBase64Url(x25519Public(exchange))

    /** The computer this phone paired with (pinned), at epoch 1. */
    private val computer = FakeComputer()

    /** The account signing key after a rotation that removed computers. */
    private val newAccount = PhoneKeys(randomBytes(32))
    private var keyDropped = false

    @After
    fun tearDown() {
        dir.deleteRecursively()
    }

    private fun sync(key: WidgetKeyRecord? = computer.record) = AgentWidgetSync(
        AgentWidgetStore(dir),
        phoneId = "phone-1",
        desktops = { listOf(computer.desktop) },
        sign = phone::sign,
        loadKey = { key },
        saveKey = {},
        exchangeKey = { exchange },
        dropKey = { keyDropped = true },
        accountComputers = { listOf(computer.desktop) },
    )

    /** A computer this phone never paired with, at epoch 2 under [account]. */
    private fun stranger(deviceId: String = "dev-9", account: PhoneKeys = newAccount) = FakeComputer(deviceId, account).follow(computer).rotate()

    /** Hands [grant] over; the pinned computers this phone then asks answer `not_found`. */
    private fun refused(s: AgentWidgetSync, grant: JsonObject) {
        for (f in s.handle(grant).filter { it.s("type") == "mobile.widgetKey.request" }) {
            s.handle(buildJsonObject { put("type", "error"); put("code", "not_found"); put("reqId", f.s("reqId")) })
        }
    }

    private fun enters(grant: JsonObject): Boolean {
        val s = sync()
        assertEquals(1L, s.epoch)
        refused(s, grant)
        return s.needsAnotherComputer
    }

    @Test
    fun aHigherGrantUnderANewAccountKeyFromAnUnpinnedSignerEntersIt() {
        val s = sync()
        // The pinned computer is asked first; K stays until it answers.
        val asked = s.handle(stranger().rotationGrant(xpub, "phone-1", certifyWith = newAccount)).single()
        assertEquals("mobile.widgetKey.request", asked.s("type"))
        assertEquals(computer.deviceId, asked.s("deviceId"))
        assertFalse(s.needsAnotherComputer)
        assertEquals(1L, s.epoch)
        s.handle(buildJsonObject { put("type", "error"); put("code", "not_found"); put("reqId", asked.s("reqId")) })
        assertTrue(s.needsAnotherComputer)
        assertEquals(0L, s.epoch)
        assertTrue(keyDropped)
        assertTrue(WidgetResyncStatus(dir, { null }).needsAnotherComputer)
    }

    @Test
    fun aGrantNotForAHigherEpochDoesNotEnterIt() {
        val old = FakeComputer("dev-9", newAccount).follow(computer)
        assertFalse(enters(old.rotationGrant(xpub, "phone-1", certifyWith = newAccount)))
    }

    @Test
    fun aGrantUnderTheAccountKeyHeldDoesNotEnterIt() {
        assertFalse(enters(stranger(account = computer.account).rotationGrant(xpub, "phone-1")))
    }

    @Test
    fun aGrantAPinnedComputerSignedDoesNotEnterIt() {
        val pinned = FakeComputer(computer.deviceId, computer.account).follow(computer).rotate()
        val grant = pinned.rotationGrant(
            xpub,
            "phone-1",
            signWith = computer.signer,
            certifyWith = newAccount,
            certifiedKey = computer.signer.publicKey,
            accountSignPub = newAccount.publicKey,
        )
        assertFalse(enters(grant))
    }

    @Test
    fun aGrantNamingAPinnedComputerItWasNotSignedByStillEntersIt() {
        // The relay fills in deviceId and passes grantBy on unchecked: only the signatures count.
        val forged = stranger(deviceId = computer.deviceId).rotationGrant(
            xpub,
            "phone-1",
            certifyWith = newAccount,
            certifiedDevice = computer.deviceId,
            certifiedKey = computer.desktop.signingKey,
        )
        assertEquals(computer.deviceId, (forged["deviceId"] as JsonPrimitive).content)
        assertTrue(enters(forged))
    }

    @Test
    fun takingAnotherComputersKeyEndsIt() {
        val s = sync()
        refused(s, stranger().rotationGrant(xpub, "phone-1", certifyWith = newAccount))
        assertTrue(s.needsAnotherComputer)
        // A newly paired computer answers the key request.
        val request = s.start().single()
        computer.rotate()
        s.handle(computer.grant(request, "phone-1"))
        assertFalse(s.needsAnotherComputer)
        assertFalse(WidgetResyncStatus(dir, { null }).needsAnotherComputer)
    }

    /** A phone holding build-status (placed on home-screen widget 7), its data key and a key-value value. */
    private fun holding(): AgentWidgetSync {
        val s = sync()
        val body = fixture("valid", "build-status.json").toString(Charsets.UTF_8)
        s.handle(frame("mobile.widgets", 1, listOf(computer.envelope("build-status", "def", 1, body)), "dataKey" to computer.dataKey))
        s.store.saveKVValues(mapOf("build" to JsonPrimitive("green")))
        s.store.place(7, "build-status")
        assertEquals(listOf("build-status"), s.store.all().map { (it as AgentWidgetParse.Widget).definition.id })
        assertTrue(s.state.dataKey != null)
        assertTrue(s.state.revs.isNotEmpty())
        held = s.state.revs
        return s
    }

    /** The highest rev per widget before 4B. */
    private var held: Map<String, Long> = emptyMap()

    /** Only the notice and the highest revs are left: no widget, value, data key or cursor; placed widgets draw the notice. */
    private fun assertOnlyTheNoticeLeft() {
        val store = AgentWidgetStore(dir)
        assertTrue(store.all().isEmpty())
        assertNull(store.kvValue("kv:build"))
        val left = sync(null)
        assertEquals(WidgetSyncState(revs = held, needsAnotherComputer = true), left.state)
        assertEquals(mapOf(7 to "build-status"), store.placements())
        assertEquals(HomeWidgetFace.NeedsAnotherComputer, homeWidgetFace(store, 7, WidgetResyncStatus(dir, { null })))
    }

    @Test
    fun enteringItFromAGrantErasesKAndEveryWidgetAndValue() {
        val s = holding()
        refused(s, stranger().rotationGrant(xpub, "phone-1", certifyWith = newAccount))
        assertTrue(keyDropped)
        assertEquals(0L, s.epoch)
        assertOnlyTheNoticeLeft()
    }

    @Test
    fun enteringItWithNoSyncRunningErasesEveryWidgetAndValue() {
        // The last credential ended, or every computer is on another account: the app drops K and marks it.
        holding()
        assertTrue(markNeedsAnotherComputer(dir))
        assertOnlyTheNoticeLeft()
        assertFalse(markNeedsAnotherComputer(dir))
        assertOnlyTheNoticeLeft()
    }

    @Test
    fun pairedAgainWithTheSameComputerOnlyAHigherRevThanRememberedIsTaken() {
        val s = holding()
        val body = fixture("valid", "build-status.json").toString(Charsets.UTF_8)
        s.handle(frame("mobile.widgets.changed", 2, listOf(computer.envelope("build-status", "def", 3, body))))
        val rev = s.state.revs.values.single()
        assertEquals(3L, rev)
        // The last credential ended: the app drops K and marks it.
        assertTrue(markNeedsAnotherComputer(dir))

        // Paired again with the same computer: it grants the same K.
        val again = sync(null)
        assertEquals(mapOf(s.state.revs.keys.single() to rev), again.state.revs)
        val reset = again.handle(computer.grant(again.start().single(), "phone-1")).single()
        assertFalse(again.needsAnotherComputer)
        // A rev lower than the one remembered is ignored; the sync goes on.
        again.handle(JsonObject(frame("mobile.widgets", 5, listOf(computer.envelope("build-status", "def", 2, body))) + ("reqId" to reset["reqId"]!!)))
        assertTrue(again.store.all().isEmpty())
        assertEquals(5L, again.state.cursor)
        assertEquals(rev, again.state.revs.values.single())
        // A higher one shows the widget again.
        again.handle(frame("mobile.widgets.changed", 6, listOf(computer.envelope("build-status", "def", 4, body))))
        assertEquals(listOf("build-status"), again.store.all().map { (it as AgentWidgetParse.Widget).definition.id })
        assertEquals(4L, again.state.revs.values.single())
        assertEquals(HomeWidgetFace.Placed(again.store.load("build-status")), homeWidgetFace(again.store, 7, WidgetResyncStatus(dir, { null })))
    }
}
