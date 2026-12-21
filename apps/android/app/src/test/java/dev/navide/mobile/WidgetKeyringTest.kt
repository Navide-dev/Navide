package dev.navide.mobile

import dev.navide.mobile.crypto.toBase64Url
import dev.navide.mobile.identity.PairedDesktop
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.widgets.AgentWidgetStore
import dev.navide.mobile.widgets.AgentWidgetSync
import dev.navide.mobile.widgets.WidgetKeyRecord
import dev.navide.mobile.widgets.x25519Public
import java.io.File
import java.nio.file.Files
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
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

/** protocol.md "Computers on the keyring → On the phone". */
class WidgetKeyringTest {
    private val dir: File = Files.createTempDirectory("widget-keyring").toFile()
    private val phone = PhoneKeys(randomBytes(32))
    private val exchange = X25519PrivateKeyParameters(testRandom).encoded
    private val xpub = toBase64Url(x25519Public(exchange))

    /** Two computers this phone pinned, on one account at epoch 1. */
    private val a = FakeComputer("computer-a")
    private val b = FakeComputer("computer-b", a.account).follow(a)

    /** The account signing key after a rotation that removed computer-b. */
    private val newAccount = PhoneKeys(randomBytes(32))

    private var clock = 1_797_000_000_000L
    private var savedKey: WidgetKeyRecord? = null
    private var removed: List<String> = emptyList()
    private var desktops: List<PairedDesktop> = listOf(a.desktop, b.desktop)
    private var accountComputers: List<PairedDesktop> = listOf(a.desktop, b.desktop)

    @After
    fun tearDown() {
        dir.deleteRecursively()
    }

    private fun sync(key: WidgetKeyRecord? = a.record) = AgentWidgetSync(
        AgentWidgetStore(dir),
        phoneId = "phone-1",
        desktops = { desktops },
        sign = phone::sign,
        loadKey = { key },
        saveKey = { savedKey = it },
        exchangeKey = { exchange },
        now = { clock },
        accountComputers = { accountComputers },
        loadRemoved = { removed },
        saveRemoved = { removed = it },
    )

    private fun body() = fixture("valid", "build-status.json").toString(Charsets.UTF_8)

    private fun held(s: AgentWidgetSync) = s.store.held().map { it.id }

    private fun error(code: String, reqId: String) = buildJsonObject {
        put("type", "error")
        put("code", code)
        put("reqId", reqId)
    }

    private fun requests(frames: List<JsonObject>) = frames.filter { it.s("type") == "mobile.widgetKey.request" }

    /** computer-a after the last [removalGrant]. */
    private lateinit var a2: FakeComputer

    /** computer-a after the rotation that removed [gone]: epoch 2 under [newAccount], signing with its pinned key. */
    private fun removalGrant(gone: List<String> = listOf(b.deviceId)): JsonObject {
        a2 = FakeComputer(a.deviceId, newAccount).follow(a).rotate()
        return a2.rotationGrant(
            xpub,
            "phone-1",
            signWith = a.signer,
            certifyWith = newAccount,
            certifiedKey = a.signer.publicKey,
            accountSignPub = newAccount.publicKey,
            removed = gone,
        )
    }

    /** A computer this phone never paired with, at epoch 2 under [newAccount]. */
    private fun stranger(ke: Long = 2): JsonObject {
        val c = FakeComputer("computer-z", newAccount).follow(a)
        c.ke = ke - 1
        c.rotate()
        return c.rotationGrant(xpub, "phone-1", certifyWith = newAccount)
    }

    @Test
    fun aGrantWithoutRemovedOrWithAMalformedRemovedIsDropped() {
        val s = sync()
        val good = removalGrant()
        val malformed = listOf<JsonElement?>(
            null,
            JsonPrimitive("computer-b"),
            JsonArray(listOf(JsonPrimitive("computer-b"), JsonPrimitive("computer-b"))),
            JsonArray(listOf(JsonPrimitive("short"))),
            JsonArray(listOf(JsonPrimitive("computer-b,computer-c"))),
            JsonArray(listOf(JsonPrimitive("computer-b\ncomp"))),
            JsonArray(listOf(JsonPrimitive(""))),
        )
        for (r in malformed) {
            val f = if (r == null) JsonObject(good - "removed") else JsonObject(good + ("removed" to r))
            assertTrue("$r", s.handle(f).isEmpty())
            assertEquals(1L, s.epoch)
        }
        // A removed that names the grant's own computer.
        assertTrue(s.handle(removalGrant(listOf(a.deviceId))).isEmpty())
        // The same grant with removed changed after signing: no pinned computer signed that, so they are asked.
        val asked = s.handle(JsonObject(good + ("removed" to JsonArray(emptyList()))))
        assertEquals(asked, requests(asked))
        assertFalse(s.needsAnotherComputer)
        assertEquals(1L, s.epoch)
        assertNull(savedKey)
        assertTrue(removed.isEmpty())
        // The grant as signed is taken.
        s.handle(good)
        assertEquals(2L, s.epoch)
    }

    @Test
    fun aRemovalGrantFromAPinnedComputerReplacesTheAccountKeyAndRemovesTheOthers() {
        val s = sync()
        val reset = s.handle(removalGrant(listOf(b.deviceId, "never-known-01"))).last()
        assertEquals(2L, s.epoch)
        assertEquals(newAccount.publicKey, savedKey!!.accountSignPub)
        assertFalse(s.needsAnotherComputer)
        // Unknown ids are added all the same.
        assertEquals(listOf(b.deviceId, "never-known-01"), removed)

        // computer-b's envelopes are refused, computer-a's are taken.
        val k2 = FakeComputer(b.deviceId, newAccount).follow(a2)
        val fromB = k2.envelope("task-list", "def", 2, fixture("valid", "task-list.json").toString(Charsets.UTF_8), signWith = b.signer)
        val fromA = a2.envelope("build-status", "def", 2, body(), signWith = a.signer)
        s.handle(JsonObject(frame("mobile.widgets", 1, listOf(fromB, fromA)) + ("reqId" to reset["reqId"]!!)))
        assertEquals(listOf("build-status"), held(s))
        assertTrue(s.unknownComputers.isEmpty())

        // computer-b is no longer asked, even listed first.
        desktops = listOf(b.desktop, a.desktop)
        val again = sync(null)
        assertEquals(a.deviceId, requests(again.start()).single().s("deviceId"))
    }

    @Test
    fun aRemovalGrantIsNotTakenFromAPinnedComputerNotKnownToBeOnTheAccount() {
        // computer-a's pairing is not this sync's credential and its last sameAccount is not true.
        accountComputers = listOf(b.desktop)
        val s = sync()
        assertTrue(s.handle(removalGrant()).isEmpty())
        assertEquals(1L, s.epoch)
        assertFalse(s.needsAnotherComputer)
        assertTrue(removed.isEmpty())
    }

    @Test
    fun aGrantUnderTheHeldAccountKeyDoesNotApplyItsRemoved() {
        val s = sync()
        val rotated = FakeComputer(a.deviceId, a.account).follow(a).rotate()
        val grant = rotated.rotationGrant(xpub, "phone-1", signWith = a.signer, certifiedKey = a.signer.publicKey, removed = listOf(b.deviceId))
        s.handle(grant)
        assertEquals(2L, s.epoch)
        assertTrue(removed.isEmpty())
    }

    @Test
    fun aRemovedComputersGrantsAreRefused() {
        val s = sync()
        s.handle(removalGrant())
        assertEquals(2L, s.epoch)
        // computer-b still holds the old account key: a grant it signed is dropped outright, nobody is asked.
        val fromB = FakeComputer(b.deviceId, a.account).follow(a2).rotate()
            .rotationGrant(xpub, "phone-1", signWith = b.signer, certifiedKey = b.signer.publicKey)
        assertTrue(s.handle(fromB).isEmpty())
        assertNull(s.askPinnedDueIn())
        assertEquals(2L, s.epoch)
        assertEquals(listOf(b.deviceId), removed)
    }

    @Test
    fun theRemovedListIsASetOfAtMost64() {
        removed = listOf("computer-x1", b.deviceId)
        val s = sync()
        s.handle(removalGrant(listOf(b.deviceId, "computer-x2")))
        assertEquals(listOf("computer-x1", b.deviceId, "computer-x2"), removed)

        removed = (1..63).map { "computer-%03d".format(it) }
        val t = sync()
        t.handle(removalGrant(listOf("computer-001", "computer-064", "computer-065")))
        assertEquals(64, removed.size)
        assertEquals((2..65).map { "computer-%03d".format(it) }, removed)
    }

    @Test
    fun computersCertsForTheHeldEpochAreAcceptedAndReplacedWholesale() {
        val c = FakeComputer("computer-c", a.account).follow(a)
        val s = sync()
        val bodyOf = body()
        val certs = JsonArray(listOf(c.cert(), c.cert(ke = 2), FakeComputer("computer-d").follow(a).cert()))
        s.handle(frame("mobile.widgets", 1, listOf(c.envelope("build-status", "def", 1, bodyOf)), "computers" to certs))
        assertEquals(listOf("build-status"), held(s))
        assertEquals(listOf("computer-c"), savedKey!!.computers.map { it.deviceId })

        // A first page without computers is an empty list: c's next envelope is no longer opened.
        s.handle(frame("mobile.widgets", 2, listOf(c.envelope("build-status", "def", 2, bodyOf, agent = "next"))))
        assertTrue(savedKey!!.computers.isEmpty())
        assertEquals("release · codex", s.store.meta("build-status")!!.agent)
    }

    @Test
    fun aChangeOverClearsTheComputersList() {
        val c = FakeComputer("computer-c", a.account).follow(a)
        val s = sync()
        s.handle(frame("mobile.widgets", 1, emptyList(), "computers" to JsonArray(listOf(c.cert()))))
        assertEquals(1, savedKey!!.computers.size)
        val rotated = FakeComputer(a.deviceId, a.account).follow(a).rotate()
        s.handle(rotated.rotationGrant(xpub, "phone-1", signWith = a.signer, certifiedKey = a.signer.publicKey))
        assertEquals(2L, savedKey!!.ke)
        assertTrue(savedKey!!.computers.isEmpty())
    }

    @Test
    fun aRemovedComputerThatJoinedAgainIsAcceptedOnceItsCertArrives() {
        removed = listOf(b.deviceId)
        val s = sync()
        s.handle(frame("mobile.widgets", 1, listOf(b.envelope("build-status", "def", 1, body()))))
        assertTrue(held(s).isEmpty())
        // A v2 cert for the held epoch under the held account key takes it out of removed.
        s.handle(frame("mobile.widgets", 2, listOf(b.envelope("build-status", "def", 2, body())), "computers" to JsonArray(listOf(b.cert()))))
        assertTrue(removed.isEmpty())
        assertEquals(listOf("build-status"), held(s))
    }

    @Test
    fun pairingAgainTakesAComputerOutOfRemoved() {
        removed = listOf(b.deviceId, "computer-x1")
        val s = sync()
        s.readmit(setOf(b.deviceId))
        assertEquals(listOf("computer-x1"), removed)
    }

    @Test
    fun theAnswerToItsOwnRequestIsTakenFarAboveTheHeldEpochButAnUnsolicitedGrantIsNot() {
        val s = sync()
        val rotated = FakeComputer(a.deviceId, a.account).follow(a)
        rotated.ke = 70
        rotated.rotate()
        // Unsolicited, 70 above: ignored, and K is asked for instead.
        val asked = requests(s.handle(rotated.rotationGrant(xpub, "phone-1", signWith = a.signer, certifiedKey = a.signer.publicKey)))
        assertEquals(1L, s.epoch)
        assertEquals(a.deviceId, asked.single().s("deviceId"))
        // The answer to that request, as far ahead, is taken.
        s.handle(rotated.grant(asked.single(), "phone-1", signWith = a.signer))
        assertEquals(71L, s.epoch)
    }

    @Test
    fun aReqIdIsSpentOnceItsGrantIsTaken() {
        val fresh = sync(null)
        val request = requests(fresh.start()).single()
        val grant = a.grant(request, "phone-1")
        fresh.handle(grant)
        assertEquals(1L, fresh.epoch)
        a.rotate()
        assertTrue(fresh.handle(a.grant(request, "phone-1")).isEmpty())
        assertEquals(1L, fresh.epoch)
    }

    @Test
    fun withTwoRequestsOutstandingAGrantFromTheOtherComputerIsNotTaken() {
        val s = sync()
        // A grant only a key grantBy certifies signed: both pinned computers are asked.
        val asked = requests(s.handle(stranger()))
        assertEquals(setOf(a.deviceId, b.deviceId), asked.map { it.s("deviceId") }.toSet())
        val toA = asked.single { it.s("deviceId") == a.deviceId }
        val rb = FakeComputer(b.deviceId, a.account).follow(a).rotate()
        // computer-b answers computer-a's reqId: refused whether or not the relay names computer-a.
        val fromB = rb.grant(toA, "phone-1", signWith = b.signer)
        assertTrue(s.handle(fromB).isEmpty())
        assertTrue(s.handle(JsonObject(fromB + ("deviceId" to JsonPrimitive(a.deviceId)))).isEmpty())
        assertEquals(1L, s.epoch)
        // computer-a's own answer is taken.
        val ra = FakeComputer(a.deviceId, a.account).follow(a).rotate()
        s.handle(ra.grant(toA, "phone-1", signWith = a.signer))
        assertEquals(2L, s.epoch)
        assertFalse(s.needsAnotherComputer)
    }

    @Test
    fun whileAskingThePinnedComputersKAndTheWidgetsStayAndANewerEpochIsRecorded() {
        val s = sync()
        s.handle(frame("mobile.widgets", 1, listOf(a.envelope("build-status", "def", 1, body()))))
        assertEquals(2, requests(s.handle(stranger())).size)
        assertEquals(1L, s.epoch)
        assertEquals(2L, s.state.newerKe)
        assertEquals(clock, s.state.newerKeSeenAt)
        s.handle(frame("mobile.widgets.changed", 2, listOf(a.envelope("build-status", "def", 2, body(), agent = "next"))))
        assertEquals(listOf("build-status"), held(s))
        assertEquals("next", s.store.meta("build-status")!!.agent)
        // Only when every pinned computer answered with no grant.
        s.handle(error("not_found", requests(s.start()).first().s("reqId")))
        assertFalse(s.needsAnotherComputer)
    }

    @Test
    fun theWaitIsNotRestartedByAnotherGrantAndCountsOnlyConnectedTime() {
        val s = sync()
        s.start()
        s.handle(stranger())
        assertEquals(60_000L, s.askPinnedDueIn())
        clock += 30_000
        s.tick()
        // Another grant, for another epoch: the wait goes on.
        assertTrue(requests(s.handle(stranger(ke = 3))).isEmpty())
        assertEquals(30_000L, s.askPinnedDueIn())
        clock += 20_000
        s.disconnected()
        assertNull(s.askPinnedDueIn())
        // Ten minutes offline do not count.
        clock += 600_000
        requests(s.start()).also { assertEquals(2, it.size) }
        assertEquals(10_000L, s.askPinnedDueIn())
        clock += 9_999
        assertFalse(s.askPinnedExpired())
        assertFalse(s.needsAnotherComputer)
        clock += 1
        assertTrue(s.askPinnedExpired())
        assertTrue(s.needsAnotherComputer)
    }

    @Test
    fun theWaitEndsAtExactly60SecondsNotBefore() {
        val s = sync()
        s.start()
        s.handle(stranger())
        clock += 59_999
        assertFalse(s.askPinnedExpired())
        assertEquals(1L, s.askPinnedDueIn())
        clock += 1
        assertEquals(0L, s.askPinnedDueIn())
        assertTrue(s.askPinnedExpired())
        assertTrue(s.needsAnotherComputer)
    }

    @Test
    fun desktopOfflineAndRateLimitedDoNotCountAsAnswers() {
        val s = sync()
        s.start()
        val asked = requests(s.handle(stranger()))
        val toA = asked.single { it.s("deviceId") == a.deviceId }
        val toB = asked.single { it.s("deviceId") == b.deviceId }
        s.handle(error("desktop_offline", toA.s("reqId")))
        s.handle(error("not_found", toB.s("reqId")))
        // computer-a has not answered: still waiting, K kept.
        assertFalse(s.needsAnotherComputer)
        // rate_limited does not count either.
        val again = requests(s.start())
        s.handle(error("rate_limited", again.single { it.s("deviceId") == a.deviceId }.s("reqId")))
        assertFalse(s.needsAnotherComputer)
        assertEquals(1L, s.epoch)
        clock += 60_000
        assertTrue(s.askPinnedExpired())
        assertTrue(s.needsAnotherComputer)
    }

    @Test
    fun heldEmptyAReplyFromAComputerWhoseSameAccountIsNullIsRefused() {
        // computer-b's pairing: last sameAccount not known (null); computer-a is this credential's.
        accountComputers = listOf(a.desktop)
        removed = listOf(a.deviceId)
        // computer-a removed: nobody is asked, computer-b is not.
        assertTrue(requests(sync(null).start()).isEmpty())

        removed = emptyList()
        val s = sync(null)
        val request = requests(s.start()).single()
        assertEquals(a.deviceId, request.s("deviceId"))
        // computer-b answers computer-a's request: refused, also with the relay filling in computer-a.
        val fromB = b.grant(request, "phone-1")
        assertTrue(s.handle(fromB).isEmpty())
        assertTrue(s.handle(JsonObject(fromB + ("deviceId" to JsonPrimitive(a.deviceId)))).isEmpty())
        // computer-a's own reply is refused too once its pairing is no longer known to be on the account.
        accountComputers = emptyList()
        assertTrue(s.handle(a.grant(request, "phone-1")).isEmpty())
        assertNull(savedKey)
        assertEquals(0L, s.epoch)
        // Known again: taken.
        accountComputers = listOf(a.desktop)
        s.handle(a.grant(request, "phone-1"))
        assertEquals(1L, s.epoch)
    }

    @Test
    fun badRequestCountsAsAnAnswerRefusedAndForbiddenDoNot() {
        val s = sync()
        s.start()
        val asked = requests(s.handle(stranger()))
        val toA = asked.single { it.s("deviceId") == a.deviceId }.s("reqId")
        val toB = asked.single { it.s("deviceId") == b.deviceId }.s("reqId")
        s.handle(error("bad_request", toA))
        s.handle(error("refused", toB))
        assertFalse(s.needsAnotherComputer)
        // A new connection asks again: bad_request from computer-a, not_found from computer-b end it.
        val again = requests(s.start())
        s.handle(error("forbidden", again.single { it.s("deviceId") == b.deviceId }.s("reqId")))
        assertFalse(s.needsAnotherComputer)
        val third = requests(s.start())
        s.handle(error("bad_request", third.single { it.s("deviceId") == a.deviceId }.s("reqId")))
        assertFalse(s.needsAnotherComputer)
        s.handle(error("not_found", third.single { it.s("deviceId") == b.deviceId }.s("reqId")))
        assertTrue(s.needsAnotherComputer)
    }

    @Test
    fun onNeedingAnotherComputerKIsAskedOfTheFirstAskableComputerAtOnce() {
        val s = sync()
        s.start()
        val asked = requests(s.handle(stranger()))
        s.handle(error("not_found", asked.single { it.s("deviceId") == a.deviceId }.s("reqId")))
        val out = s.handle(error("not_found", asked.single { it.s("deviceId") == b.deviceId }.s("reqId")))
        assertTrue(s.needsAnotherComputer)
        assertEquals(a.deviceId, requests(out).single().s("deviceId"))
        assertEquals(out, requests(out))
        // That request's answer ends the state.
        s.handle(a.grant(out.single(), "phone-1"))
        assertFalse(s.needsAnotherComputer)
        assertEquals(1L, s.epoch)
    }

    @Test
    fun onNeedingAnotherComputerNothingIsSentWhenNoComputerIsAskable() {
        // Pinned computers, none known to be on the account.
        accountComputers = emptyList()
        val s = sync()
        s.start()
        assertTrue(s.handle(stranger()).isEmpty())
        assertTrue(s.needsAnotherComputer)
        assertTrue(s.drain().isEmpty())
    }

    @Test
    fun accountComputersMatchTheDeviceIdAndTheKeyPinnedForIt() {
        // The same deviceId with another signing key is not this pairing.
        accountComputers = listOf(PairedDesktop(a.deviceId, "Studio Mac", PhoneKeys(randomBytes(32)).publicKey))
        desktops = listOf(a.desktop)
        assertTrue(requests(sync(null).start()).isEmpty())
        accountComputers = listOf(a.desktop)
        assertEquals(a.deviceId, requests(sync(null).start()).single().s("deviceId"))
    }

    @Test
    fun theWaitStartsAgainOnlyAfterAChangeOver() {
        val s = sync()
        s.handle(stranger())
        clock += 50_000
        s.tick()
        // A grant from a pinned computer under the held key changes over.
        val rotated = FakeComputer(a.deviceId, a.account).follow(a).rotate()
        s.handle(rotated.rotationGrant(xpub, "phone-1", signWith = a.signer, certifiedKey = a.signer.publicKey))
        assertEquals(2L, s.epoch)
        assertNull(s.askPinnedDueIn())
        // A new grantBy-only grant starts a new wait.
        assertEquals(2, requests(s.handle(stranger(ke = 3))).size)
        assertEquals(60_000L, s.askPinnedDueIn())
        clock += 50_000
        s.tick()
        assertFalse(s.needsAnotherComputer)
        clock += 11_000
        s.tick()
        assertTrue(s.needsAnotherComputer)
    }
}
