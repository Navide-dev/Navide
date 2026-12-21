package dev.navide.mobile

import dev.navide.mobile.crypto.toBase64Url
import dev.navide.mobile.crypto.utf8
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.identity.verify
import dev.navide.mobile.widgets.AGENT_WIDGETS_ROUTE
import dev.navide.mobile.widgets.AgentWidgetParse
import dev.navide.mobile.widgets.AgentWidgetStore
import dev.navide.mobile.widgets.AgentWidgetSync
import dev.navide.mobile.widgets.CertifiedComputer
import dev.navide.mobile.widgets.HomeWidgetFace
import dev.navide.mobile.widgets.WIDGET_RESYNC_AFTER_MS
import dev.navide.mobile.widgets.WIDGET_ROTATING_RETRY_MS
import dev.navide.mobile.widgets.WIDGET_SYNC_STATE
import dev.navide.mobile.widgets.WidgetEnvelope
import dev.navide.mobile.widgets.WidgetEnvelopeCheck
import dev.navide.mobile.widgets.WidgetKeyRecord
import dev.navide.mobile.widgets.WidgetResyncStatus
import dev.navide.mobile.widgets.agentWidgetRoute
import dev.navide.mobile.widgets.appRoute
import dev.navide.mobile.widgets.homeWidgetFace
import dev.navide.mobile.widgets.nextWidgetWakeAt
import dev.navide.mobile.widgets.openWidgetEnvelope
import dev.navide.mobile.widgets.widgetEnvelopeAad
import dev.navide.mobile.widgets.widgetGrantByMessage
import dev.navide.mobile.widgets.widgetOpen
import dev.navide.mobile.widgets.widgetSignedMessage
import dev.navide.mobile.widgets.x25519Public
import java.io.File
import java.nio.file.Files
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import org.bouncycastle.crypto.params.X25519PrivateKeyParameters
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** protocol.md "Agent widgets → The account's keys" and "Key rotation", the phone's side. */
class WidgetKeyRotationTest {
    private val dir: File = Files.createTempDirectory("widget-rotation").toFile()
    private val phone = PhoneKeys(randomBytes(32))
    private val exchange = X25519PrivateKeyParameters(testRandom).encoded
    private val xpub = toBase64Url(x25519Public(exchange))

    /** The computer this phone paired with (pinned), at epoch 1. */
    private val computer = FakeComputer()

    /** Another computer of the same account, never paired with this phone, that rotates to epoch 2. */
    private val rotator = FakeComputer("dev-2", account = computer.account).follow(computer).rotate()

    private var clock = 1_797_000_000_000L
    private var savedKey: WidgetKeyRecord? = null

    @After
    fun tearDown() {
        dir.deleteRecursively()
    }

    private fun body(name: String) = fixture("valid", "$name.json").toString(Charsets.UTF_8)

    private fun sync(key: WidgetKeyRecord? = computer.record, at: File = dir) = AgentWidgetSync(
        AgentWidgetStore(at),
        phoneId = "phone-1",
        desktops = { listOf(computer.desktop) },
        sign = phone::sign,
        loadKey = { key },
        saveKey = { savedKey = it },
        exchangeKey = { exchange },
        now = { clock },
        accountComputers = { listOf(computer.desktop) },
    )

    private fun held(s: AgentWidgetSync) = s.store.held().map { it.id }.sorted()

    private fun isResetSync(f: JsonObject) =
        f.s("type") == "mobile.widgets.sync" && f.l("cursor") == 0L && f["reset"]?.jsonPrimitive?.booleanOrNull == true

    private fun answer(reqId: String, cursor: Long, envelopes: List<JsonObject>, vararg extra: Pair<String, kotlinx.serialization.json.JsonElement>) =
        JsonObject(frame("mobile.widgets", cursor, envelopes, *extra) + ("reqId" to JsonPrimitive(reqId)))

    /** `{type:"error", code, reqId}`; a `stale_key` adds `ke` and `dataKeyNotice`. */
    private fun error(code: String, reqId: String, notice: JsonObject? = null) = buildJsonObject {
        put("type", "error")
        put("code", code)
        put("reqId", reqId)
        if (notice != null) {
            put("ke", notice.l("ke"))
            put("dataKeyNotice", notice)
        }
    }

    /** A phone at epoch 1 holding build-status from the paired computer. */
    private fun phoneAtEpoch1(): AgentWidgetSync {
        val s = sync()
        s.handle(frame("mobile.widgets", 1, listOf(computer.envelope("build-status", "def", 1, body("build-status")))))
        assertEquals(listOf("build-status"), held(s))
        return s
    }

    @Test
    fun theKeyRequestCarriesTheSameXpubEveryTimeAndTheGrantBindsKe() {
        val first = sync(null).start().single()
        val second = sync(null).start().single()
        assertEquals(xpub, first.s("xpub"))
        assertEquals(xpub, second.s("xpub"))
        assertNotEquals(first.s("reqId"), second.s("reqId"))

        val s = sync(null)
        val request = s.start().single()
        // A grant whose ke was changed after sealing does not open: ke is in the signed text, the HKDF info and the additional data.
        val grant = computer.grant(request, "phone-1")
        assertTrue(s.handle(JsonObject(grant + ("ke" to JsonPrimitive(2)))).isEmpty())
        assertNull(savedKey)
        // An epoch must be at least 1.
        assertTrue(s.handle(computer.grant(request, "phone-1", ke = 0)).isEmpty())
        val out = s.handle(grant)
        assertEquals(computer.record, savedKey)
        assertEquals(1L, s.epoch)
        assertTrue(isResetSync(out.single()))
    }

    @Test
    fun aGrantWhoseKeIsNotHigherIsRefused() {
        computer.rotate().rotate() // the phone holds epoch 3
        val s = phoneAtEpoch1()
        assertEquals(3L, s.epoch)
        // Equal, and lower.
        assertTrue(s.handle(computer.rotationGrant(xpub, "phone-1", ke = 3)).isEmpty())
        assertTrue(s.handle(computer.rotationGrant(xpub, "phone-1", ke = 2)).isEmpty())
        // An unsolicited grant must be rotate:<ke> for its own ke.
        computer.rotate()
        assertTrue(s.handle(computer.rotationGrant(xpub, "phone-1", ke = 4, reqId = "rotate:5")).isEmpty())
        assertTrue(s.handle(computer.rotationGrant(xpub, "phone-1", ke = 4, reqId = "other")).isEmpty())
        assertNull(savedKey)
        assertEquals(3L, s.epoch)
        // The phone kept its K: epoch 3 envelopes still apply.
        assertEquals(listOf("build-status"), held(s))
        // The next epoch goes through.
        assertTrue(isResetSync(s.handle(computer.rotationGrant(xpub, "phone-1", ke = 4)).last()))
        assertEquals(4L, savedKey!!.ke)
    }

    @Test
    fun aGrantByOnlyCountsAsTheV2CertWithTheComputersXpub() {
        val s = phoneAtEpoch1()
        val good = rotator.rotationGrant(xpub, "phone-1")
        val cert = good["grantBy"] as JsonObject
        // Signed over the v1 text, which leaves xpub out.
        val v1 = utf8(listOf("navide/widget-grant-by/v1", "2", rotator.deviceId, rotator.signer.publicKey).joinToString("\n"))
        val v1Cert = JsonObject(cert + ("sig" to JsonPrimitive(computer.account.sign(v1))))
        assertTrue(s.handle(JsonObject(good + ("grantBy" to v1Cert))).isEmpty())
        assertTrue(s.handle(JsonObject(good + ("grantBy" to JsonObject(v1Cert - "xpub")))).isEmpty())
        // No xpub, or one outside its form.
        assertTrue(s.handle(JsonObject(good + ("grantBy" to JsonObject(cert - "xpub")))).isEmpty())
        assertTrue(s.handle(JsonObject(good + ("grantBy" to JsonObject(cert + ("xpub" to JsonPrimitive("x")))))).isEmpty())
        // Another xpub than the one the account signing key signed.
        val otherXpub = toBase64Url(x25519Public(randomBytes(32)))
        assertTrue(s.handle(JsonObject(good + ("grantBy" to JsonObject(cert + ("xpub" to JsonPrimitive(otherXpub)))))).isEmpty())
        assertNull(savedKey)
        assertEquals(1L, s.epoch)
        assertTrue(isResetSync(s.handle(good).last()))
        assertEquals(2L, s.epoch)
    }

    @Test
    fun theGrantByTextIsTheV2OneWithXpubLast() {
        assertEquals(
            "navide/widget-grant-by/v2\n7\ndev-1\nSK\nXP",
            widgetGrantByMessage(7, "dev-1", "SK", "XP").toString(Charsets.UTF_8),
        )
    }

    @Test
    fun aBadGrantByOrABadSignatureIsRefused() {
        val s = phoneAtEpoch1()
        // grantBy not signed by the account signing key.
        assertTrue(s.handle(rotator.rotationGrant(xpub, "phone-1", certifyWith = PhoneKeys(randomBytes(32)))).isEmpty())
        // grantBy certifies another computer than the one that granted.
        assertTrue(s.handle(rotator.rotationGrant(xpub, "phone-1", certifiedDevice = "dev-1")).isEmpty())
        // No grantBy at all.
        assertTrue(s.handle(JsonObject(rotator.rotationGrant(xpub, "phone-1") - "grantBy")).isEmpty())
        // grantBy certifies the rotator's key, but the grant is signed by another key.
        assertTrue(s.handle(rotator.rotationGrant(xpub, "phone-1", signWith = PhoneKeys(randomBytes(32)))).isEmpty())
        // grantBy certifies a key that is not the one that signed.
        val other = PhoneKeys(randomBytes(32))
        assertTrue(s.handle(rotator.rotationGrant(xpub, "phone-1", certifiedKey = other.publicKey)).isEmpty())
        // The ciphertext changed after signing.
        val good = rotator.rotationGrant(xpub, "phone-1")
        assertTrue(s.handle(JsonObject(good + ("ct" to JsonPrimitive(toBase64Url(randomBytes(48)))))).isEmpty())
        // Sealed to another phone.
        assertTrue(s.handle(rotator.rotationGrant(xpub, "phone-2")).isEmpty())
        assertNull(savedKey)
        assertEquals(1L, s.epoch)
        assertTrue(isResetSync(s.handle(good).last()))
        assertEquals(2L, s.epoch)
    }

    @Test
    fun anAccountSigningKeyFromAnUnpairedSourceIsNeverTrusted() {
        val attacker = FakeComputer("dev-9").rotate()
        // A phone with no K holds no account signing key: it takes none from a rotation grant, however consistent.
        val fresh = sync(null, at = File(dir, "fresh"))
        val request = fresh.start().single()
        assertTrue(fresh.handle(attacker.rotationGrant(xpub, "phone-1")).isEmpty())
        assertNull(savedKey)
        // Nor from an answer to its request that the pinned computer did not sign.
        assertTrue(fresh.handle(computer.grant(request, "phone-1", signWith = attacker.signer, accountSignPub = attacker.accountSignPub)).isEmpty())
        assertNull(savedKey)
        assertEquals(0L, fresh.epoch)
        // The pinned computer's answer carries the account signing key the phone keeps.
        fresh.handle(computer.grant(request, "phone-1"))
        assertEquals(computer.accountSignPub, savedKey!!.accountSignPub)
        savedKey = null

        val s = phoneAtEpoch1()
        // A rotation certified by another account signing key. Higher, under another key and signed by no
        // pinned computer: the pinned computer is asked, and when it has no grant the phone needs to pair
        // another computer (condition 1): K goes.
        val asked = s.handle(attacker.rotationGrant(xpub, "phone-1", ke = 2)).single()
        assertEquals("mobile.widgetKey.request", asked.s("type"))
        assertEquals(1L, s.epoch)
        s.handle(error("not_found", asked.s("reqId")))
        assertNull(savedKey)
        assertTrue(s.needsAnotherComputer)
        assertEquals(0L, s.epoch)
        // A grant whose accountSignPub differs from the one held, even with grantBy signed by the real account key.
        val t = sync(at = File(dir, "other"))
        assertEquals(1L, t.epoch)
        val askedT = t.handle(rotator.rotationGrant(xpub, "phone-1", accountSignPub = attacker.accountSignPub)).single()
        t.handle(error("not_found", askedT.s("reqId")))
        assertNull(savedKey)
        assertTrue(t.needsAnotherComputer)
    }

    @Test
    fun aGoodGrantSwitchesKAndTriggersAResetSync() {
        val s = sync()
        s.handle(
            frame(
                "mobile.widgets", 4,
                listOf(
                    computer.envelope("build-status", "def", 1, body("build-status")),
                    computer.envelope("waiting-panes", "def", 1, body("task-list")),
                ),
                "dataKey" to computer.dataKey,
            ),
        )
        assertEquals(listOf("build-status", "waiting-panes"), held(s))

        val out = s.handle(rotator.rotationGrant(xpub, "phone-1"))
        val reset = out.single()
        assertTrue(isResetSync(reset))
        assertEquals(WidgetKeyRecord(toBase64Url(rotator.k), 2, computer.accountSignPub, CertifiedComputer("dev-2", rotator.signer.publicKey)), savedKey)
        assertEquals(2L, s.epoch)
        // Old content stays until the reset sync is answered.
        assertEquals(listOf("build-status", "waiting-panes"), held(s))
        assertTrue(s.handle(frame("mobile.widgets.changed", 5, listOf(rotator.envelope("build-status", "data", 3, """{"data":{"pct":0.5}}""")))).isEmpty())
        assertEquals(4L, s.state.cursor)
        // An answer to another request is not the reset.
        s.handle(answer("other", 9, emptyList()))
        assertEquals(listOf("build-status", "waiting-panes"), held(s))
        // A restart before the answer asks again.
        assertTrue(isResetSync(sync(savedKey).start().last()))

        s.handle(
            answer(
                reset.s("reqId"), 9,
                listOf(
                    // Re-sealed by the rotating computer, which this phone never paired with: taken on its certified key.
                    rotator.envelope("build-status", "def", 2, body("build-status")),
                    // An old-epoch envelope in the answer is dropped.
                    computer.envelope("waiting-panes", "def", 2, body("task-list")),
                ),
                "dataKey" to rotator.dataKey,
                "values" to JsonArray(listOf(rotator.value("kv:ci/main", 5, """{"state":"Passing"}"""))),
            ),
        )
        assertEquals(listOf("build-status"), held(s))
        assertEquals("dev-2", s.store.meta("build-status")!!.by)
        assertEquals(9L, s.state.cursor)
        assertFalse(s.state.resetPending)
        assertEquals(2L, s.state.dataKey!!.ke)
        // After the change-over the next start is an ordinary sync.
        val next = sync(savedKey).start().single()
        assertEquals("mobile.widgets.sync", next.s("type"))
        assertEquals(9L, next.l("cursor"))
        // Changes of the new epoch apply.
        s.handle(frame("mobile.widgets.changed", 10, listOf(rotator.envelope("build-status", "data", 3, """{"data":{"pct":0.5}}"""))))
        assertEquals(3L, s.store.meta("build-status")!!.updatedAt)
    }

    @Test
    fun aRemovalAnsweredRotatingIsSentAgainUnderTheNewKeyAndItsNewWid() {
        val s = sync()
        s.handle(
            frame(
                "mobile.widgets", 1,
                listOf(
                    computer.envelope("build-status", "def", 1, body("build-status")),
                    computer.envelope("waiting-panes", "def", 1, body("task-list")),
                ),
            ),
        )
        val first = s.remove("build-status")!!
        val second = s.remove("waiting-panes")!!
        s.handle(error("rotating", first.s("reqId")))
        // A verified stale_key: the phone fetches its grant.
        assertEquals(listOf("mobile.widgetKey.fetch"), s.handle(error("stale_key", second.s("reqId"), rotator.dataKeyNotice())).map { it.s("type") })
        // Both kept, and sent again on a reconnect under the K held then.
        assertEquals(2, s.state.pendingRemovals.size)
        val reconnect = sync().start()
        assertEquals(listOf("mobile.widget.remove", "mobile.widget.remove", "mobile.widgets.sync", "mobile.widgetKey.fetch"), reconnect.map { it.s("type") })
        assertEquals(setOf(first.s("reqId"), second.s("reqId")), reconnect.take(2).map { it.s("reqId") }.toSet())

        val out = s.handle(rotator.rotationGrant(xpub, "phone-1"))
        assertEquals(listOf("mobile.widget.remove", "mobile.widget.remove", "mobile.widgets.sync"), out.map { it.s("type") })
        assertTrue(isResetSync(out.last()))
        val byId = mutableMapOf<String, JsonObject>()
        for (f in out.dropLast(1)) {
            assertTrue(f.s("reqId") != first.s("reqId") && f.s("reqId") != second.s("reqId"))
            val e = WidgetEnvelope.from(f["envelope"])!!
            assertEquals(2L, e.ke)
            val opened = (openWidgetEnvelope(e, rotator.key, 2, emptyList()) as WidgetEnvelopeCheck.Opened).envelope
            assertEquals("phone:phone-1", opened.by)
            assertEquals(rotator.key.hid("widget:${opened.id}"), e.wid)
            assertNotEquals(computer.key.hid("widget:${opened.id}"), e.wid)
            val sig = Json.parseToJsonElement(String(widgetOpen(rotator.k, e.nonce!!, e.ct!!, widgetEnvelopeAad(e.wid, 2, "removed", e.rev))!!, Charsets.UTF_8)).jsonObject.s("sig")
            assertTrue(verify(phone.publicKey, widgetSignedMessage("phone:phone-1", e.wid, 2, "removed", e.rev, "{}", ""), sig))
            byId[opened.id] = f
        }
        val oldRev = WidgetEnvelope.from(first["envelope"])!!.rev
        assertTrue(WidgetEnvelope.from(byId["build-status"]!!["envelope"])!!.rev > oldRev)
        // Sent again on the next start, until accepted.
        assertEquals(2, sync(savedKey).start().count { it.s("type") == "mobile.widget.remove" })
        for (f in byId.values) s.handle(buildJsonObject {
            put("type", "mobile.widget.remove.accepted")
            put("reqId", f.s("reqId"))
        })
        assertTrue(s.state.pendingRemovals.isEmpty())
        // The rotating computer re-sealed the widget (the removal was refused): the phone's removal is newer.
        s.handle(answer(out.last().s("reqId"), 5, listOf(rotator.envelope("build-status", "def", 2, body("build-status")))))
        assertTrue(held(s).isEmpty())
    }

    @Test
    fun aKeTheRelayCouldWriteNeverStartsTheResyncClock() {
        val s = phoneAtEpoch1()
        val attacker = PhoneKeys(randomBytes(32))
        val out = mutableListOf<JsonObject>()
        // Envelopes, values and a data key of a newer epoch.
        out += s.handle(
            frame(
                "mobile.widgets.changed", 2,
                listOf(rotator.envelope("build-status", "def", 5, body("build-status"))),
                "dataKey" to rotator.dataKey,
                "values" to JsonArray(listOf(rotator.value("kv:ci/main", 5, "{}"))),
            ),
        )
        out += s.handle(answer("x", 3, listOf(rotator.envelope("waiting-panes", "def", 5, body("task-list"))), "dataKey" to rotator.dataKey))
        // A stale_key with a ke and no notice, or a notice not signed by the account signing key.
        out += s.handle(buildJsonObject {
            put("type", "error")
            put("code", "stale_key")
            put("reqId", "r1")
            put("ke", 9)
        })
        out += s.handle(error("stale_key", "r2", rotator.dataKeyNotice(signWith = attacker)))
        out += s.handle(answer("y", 4, emptyList(), "dataKeyNotice" to rotator.dataKeyNotice(signWith = attacker)))
        // A notice whose ke was raised after signing.
        out += s.handle(error("stale_key", "r3", JsonObject(rotator.dataKeyNotice() + ("ke" to JsonPrimitive(7)))))
        // The account's notice for the epoch already held.
        out += s.handle(answer("z", 5, emptyList(), "dataKeyNotice" to computer.dataKeyNotice()))
        assertTrue(out.isEmpty())
        assertNull(s.state.newerKe)
        assertNull(s.resyncDueAt())
        clock += 2 * WIDGET_RESYNC_AFTER_MS
        assertFalse(s.needsResync)
        assertEquals(1L, s.store.meta("build-status")!!.updatedAt)
    }

    @Test
    fun aVerifiedNoticeStartsTheClockAndFetchesTheGrant() {
        val s = phoneAtEpoch1()
        assertFalse(s.needsResync)
        val seen = clock
        // In mobile.widgets, which carries the account's current notice.
        val fetch = s.handle(answer("x", 2, emptyList(), "dataKeyNotice" to rotator.dataKeyNotice())).single()
        assertEquals("mobile.widgetKey.fetch", fetch.s("type"))
        assertEquals(2L, fetch.l("ke"))
        assertEquals(2L, s.state.newerKe)
        assertEquals(seen + WIDGET_RESYNC_AFTER_MS, s.resyncDueAt())
        // Seeing it again, later, does not move the start nor fetch twice.
        clock += 1000
        assertTrue(s.handle(error("stale_key", "r", rotator.dataKeyNotice())).isEmpty())
        clock = seen + WIDGET_RESYNC_AFTER_MS - 1
        assertFalse(s.needsResync)
        clock = seen + WIDGET_RESYNC_AFTER_MS
        assertTrue(s.needsResync)
        // Kept across a restart, which fetches again.
        val again = sync()
        assertTrue(again.needsResync)
        assertEquals("mobile.widgetKey.fetch", again.start().last().s("type"))
    }

    /** The read-only view of the state [sync] saved, as the widget and the Agent widgets page read it. */
    private fun status(heldKe: () -> Long? = { computer.record.ke }) = WidgetResyncStatus(dir, heldKe, now = { clock })

    @Test
    fun theReadOnlyStatusReadsWhatTheSyncSaved() {
        val s = phoneAtEpoch1()
        assertNull(status().dueAt())
        s.handle(error("stale_key", "r", rotator.dataKeyNotice()))
        val due = s.resyncDueAt()!!
        assertEquals(due, status().dueAt())
        // Without K nothing is pending, as in the sync.
        assertNull(status { null }.dueAt())
        // Nothing saved, or a state it cannot read: nothing pending.
        val empty = Files.createTempDirectory("no-sync").toFile()
        assertNull(WidgetResyncStatus(empty, { 1L }).dueAt())
        empty.deleteRecursively()
        File(dir, WIDGET_SYNC_STATE).writeText("{not json")
        assertFalse(status().needsResync)
    }

    @Test
    fun theAgentWidgetsPageCardFollowsNeedsResync() {
        val s = phoneAtEpoch1()
        var redrawn = 0
        s.changed = { redrawn++ }
        assertFalse(status().needsResync)
        s.handle(error("stale_key", "r", rotator.dataKeyNotice()))
        clock = s.resyncDueAt()!! - 1
        assertFalse(status().needsResync)
        clock += 1
        assertTrue(status().needsResync)
        assertEquals(s.needsResync, status().needsResync)
        // The change-over clears it and redraws the widgets.
        s.handle(rotator.rotationGrant(xpub, "phone-1"))
        assertTrue(redrawn > 0)
        assertFalse(status { savedKey?.ke }.needsResync)
    }

    @Test
    fun theHomeWidgetShowsTheResyncNoticeExactlyWhenNeedsResync() {
        val s = phoneAtEpoch1()
        s.store.place(7, "build-status")
        fun face() = homeWidgetFace(s.store, 7, status { if (savedKey != null) savedKey!!.ke else computer.record.ke })
        assertTrue((face() as HomeWidgetFace.Placed).parse is AgentWidgetParse.Widget)
        s.handle(error("stale_key", "r", rotator.dataKeyNotice()))
        clock = s.resyncDueAt()!! - 1
        assertTrue(face() is HomeWidgetFace.Placed)
        clock += 1
        assertEquals(HomeWidgetFace.Resync, face())
        // Also on a widget nothing was picked for yet.
        assertEquals(HomeWidgetFace.Resync, homeWidgetFace(s.store, 8, status()))
        s.handle(rotator.rotationGrant(xpub, "phone-1"))
        assertTrue(face() is HomeWidgetFace.Placed)
        assertEquals(HomeWidgetFace.Placed(null), homeWidgetFace(s.store, 8, status()))
    }

    @Test
    fun theWidgetsWakeWhenTheyNeedToSyncAgain() {
        val s = phoneAtEpoch1()
        s.handle(error("stale_key", "r", rotator.dataKeyNotice()))
        val due = status().dueAt()!!
        // Scheduled at resyncDueAt, unless a timeline entry begins first.
        assertEquals(due, nextWidgetWakeAt(null, due, clock))
        assertEquals(due, nextWidgetWakeAt(due + 5, due, clock))
        assertEquals(clock + 5, nextWidgetWakeAt(clock + 5, due, clock))
        // Once it has passed there is nothing to wake for.
        assertNull(nextWidgetWakeAt(null, due, due))
        assertEquals(due + 5, nextWidgetWakeAt(due + 5, due, due))
        assertNull(nextWidgetWakeAt(null, null, clock))
    }

    @Test
    fun theNoticeLeadsToTheAgentWidgetsPageWhichAgentWidgetsCannotUse() {
        assertEquals(AGENT_WIDGETS_ROUTE, appRoute(AGENT_WIDGETS_ROUTE))
        assertEquals("navide://panes", appRoute("navide://panes"))
        assertNull(agentWidgetRoute(AGENT_WIDGETS_ROUTE))
        assertNull(appRoute("navide://widgets/x"))
    }

    @Test
    fun aChangeOverClearsTheRecordedEpoch() {
        val s = phoneAtEpoch1()
        // The notice is for epoch 3; the grant that arrives is for epoch 2: still cleared.
        val notice3 = FakeComputer("dev-3", account = computer.account).follow(rotator).rotate().dataKeyNotice()
        s.handle(error("stale_key", "r", notice3))
        clock += WIDGET_RESYNC_AFTER_MS
        assertTrue(s.needsResync)
        s.handle(rotator.rotationGrant(xpub, "phone-1"))
        assertFalse(s.needsResync)
        assertNull(s.resyncDueAt())
        assertNull(s.state.newerKe)
        assertNull(s.state.newerKeSeenAt)
        assertFalse(sync(savedKey).needsResync)
    }

    @Test
    fun keIsSignedInTheEnvelopeSignature() {
        // The pinned computer at epoch 2.
        computer.follow(rotator)
        val s = sync()
        // Sealed for epoch 2 under K', but signed as epoch 1: the signature does not stand for it.
        s.handle(frame("mobile.widgets.changed", 1, listOf(computer.envelope("build-status", "def", 1, body("build-status"), signKe = 1))))
        assertTrue(held(s).isEmpty())
        s.handle(frame("mobile.widgets.changed", 2, listOf(computer.envelope("build-status", "def", 1, body("build-status")))))
        assertEquals(listOf("build-status"), held(s))
        val forged = WidgetEnvelope.from(computer.envelope("build-status", "def", 2, body("build-status"), signKe = 1))!!
        assertEquals(WidgetEnvelopeCheck.Rejected, openWidgetEnvelope(forged, rotator.key, 2, listOf(computer.desktop)))
        val good = WidgetEnvelope.from(computer.envelope("build-status", "def", 2, body("build-status")))!!
        assertTrue(openWidgetEnvelope(good, rotator.key, 2, listOf(computer.desktop)) is WidgetEnvelopeCheck.Opened)
        // The phone's own removal signs its ke.
        val e = WidgetEnvelope.from(s.remove("build-status")!!["envelope"])!!
        val sig = Json.parseToJsonElement(String(widgetOpen(rotator.k, e.nonce!!, e.ct!!, widgetEnvelopeAad(e.wid, 2, "removed", e.rev))!!, Charsets.UTF_8)).jsonObject.s("sig")
        assertTrue(verify(phone.publicKey, widgetSignedMessage("phone:phone-1", e.wid, 2, "removed", e.rev, "{}", ""), sig))
        assertFalse(verify(phone.publicKey, widgetSignedMessage("phone:phone-1", e.wid, 1, "removed", e.rev, "{}", ""), sig))
    }

    @Test
    fun theGrantIsFetchedFromTheRelayFirstAndFromTheComputerOnNotFound() {
        // The relay holds the grant.
        val s = phoneAtEpoch1()
        val fetch = s.handle(error("stale_key", "r", rotator.dataKeyNotice())).single()
        assertEquals("mobile.widgetKey.fetch", fetch.s("type"))
        assertTrue(isResetSync(s.handle(rotator.rotationGrant(xpub, "phone-1")).last()))
        assertEquals(2L, s.epoch)

        // The relay has none: ask the paired computer, which answers with the new epoch.
        val t = sync(computer.record, at = File(dir, "second"))
        val fetch2 = t.handle(error("stale_key", "r", rotator.dataKeyNotice())).single()
        // Another error for the fetch does not go to the computer.
        assertTrue(t.handle(error("unavailable", fetch2.s("reqId"))).isEmpty())
        val fetch3 = t.start().last()
        assertEquals("mobile.widgetKey.fetch", fetch3.s("type"))
        val request = t.handle(error("not_found", fetch3.s("reqId"))).single()
        assertEquals("mobile.widgetKey.request", request.s("type"))
        assertEquals("dev-1", request.s("deviceId"))
        assertEquals(xpub, request.s("xpub"))
        computer.follow(rotator)
        assertTrue(isResetSync(t.handle(computer.grant(request, "phone-1")).last()))
        assertEquals(2L, t.epoch)
        assertNull(t.state.newerKe)
    }

    @Test
    fun aRemovalRefusedRotatingGoesAgainAfter60SecondsAndOnReconnect() {
        val s = phoneAtEpoch1()
        val removal = s.remove("build-status")!!
        assertTrue(s.tick().isEmpty())
        s.handle(error("rotating", removal.s("reqId")))
        clock += WIDGET_ROTATING_RETRY_MS - 1
        assertTrue(s.tick().isEmpty())
        clock += 1
        assertEquals(listOf(removal), s.tick())
        // Sent once per refusal.
        clock += WIDGET_ROTATING_RETRY_MS
        assertTrue(s.tick().isEmpty())
        // Refused again: again 60 seconds later.
        s.handle(error("rotating", removal.s("reqId")))
        clock += WIDGET_ROTATING_RETRY_MS
        assertEquals(listOf(removal), s.tick())
        // And on every reconnect, also after a restart.
        s.handle(error("rotating", removal.s("reqId")))
        assertEquals(removal, s.start().first())
        assertEquals(removal, sync().start().first())
        // Once accepted it is gone.
        s.handle(error("rotating", removal.s("reqId")))
        s.handle(buildJsonObject {
            put("type", "mobile.widget.remove.accepted")
            put("reqId", removal.s("reqId"))
        })
        clock += WIDGET_ROTATING_RETRY_MS
        assertTrue(s.tick().isEmpty())
        assertEquals(listOf("mobile.widgets.sync"), s.start().map { it.s("type") })
    }

    @Test
    fun oldEpochEnvelopesValuesAndDataKeysAreDropped() {
        val s = sync()
        val reset = s.handle(rotator.rotationGrant(xpub, "phone-1")).last()
        s.handle(answer(reset.s("reqId"), 1, listOf(rotator.envelope("build-status", "def", 1, body("build-status")))))
        assertEquals(listOf("build-status"), held(s))
        val oldWid = computer.key.hid("widget:waiting-panes")
        // Under the old K, signed by the pinned computer: dropped, and no rev recorded.
        s.handle(frame("mobile.widgets.changed", 2, listOf(computer.envelope("waiting-panes", "def", 1, body("task-list")))))
        assertEquals(listOf("build-status"), held(s))
        assertNull(s.state.revs["$oldWid/def"])
        // An old envelope relabelled with the new ke does not open.
        val relabelled = JsonObject(computer.envelope("waiting-panes", "def", 2, body("task-list")) + ("ke" to JsonPrimitive(2)))
        s.handle(frame("mobile.widgets.changed", 3, listOf(relabelled)))
        assertEquals(listOf("build-status"), held(s))
        // A new-epoch envelope relabelled as old is dropped too.
        val down = JsonObject(rotator.envelope("waiting-panes", "def", 2, body("task-list")) + ("ke" to JsonPrimitive(1)))
        s.handle(frame("mobile.widgets.changed", 4, listOf(down)))
        assertEquals(listOf("build-status"), held(s))
        // An envelope with no ke at all.
        s.handle(frame("mobile.widgets.changed", 5, listOf(JsonObject(rotator.envelope("waiting-panes", "def", 2, body("task-list")) - "ke"))))
        assertEquals(listOf("build-status"), held(s))
        // A data key and a value of the old epoch are not kept.
        s.handle(frame("mobile.widgets.changed", 6, emptyList(), "dataKey" to computer.dataKey, "values" to JsonArray(listOf(computer.value("kv:ci/main", 5, "{}")))))
        assertNull(s.state.dataKey)
        assertTrue(s.state.values.isEmpty())
        assertEquals(6L, s.state.cursor)
        // A removal made now is sealed for the new epoch.
        val e = WidgetEnvelope.from(s.remove("build-status")!!["envelope"])!!
        assertEquals(2L, e.ke)
        assertEquals(rotator.key.hid("widget:build-status"), e.wid)
    }

    @Test
    fun aCertifiedKeyCountsOnlyForItsEpoch() {
        val s = sync()
        val reset = s.handle(rotator.rotationGrant(xpub, "phone-1")).last()
        s.handle(answer(reset.s("reqId"), 1, emptyList()))
        // The pinned computer reads the new keyring and rotates again to epoch 3, certifying itself.
        computer.follow(rotator).rotate()
        rotator.follow(computer)
        val reset3 = s.handle(computer.rotationGrant(xpub, "phone-1")).last()
        assertEquals(3L, s.epoch)
        assertEquals(CertifiedComputer("dev-1", computer.signer.publicKey), savedKey!!.certified)
        s.handle(answer(reset3.s("reqId"), 1, emptyList()))
        // dev-2's key was certified for epoch 2 only: its epoch 3 envelopes are from a computer this phone does not know.
        s.handle(frame("mobile.widgets.changed", 2, listOf(rotator.envelope("build-status", "def", 1, body("build-status")))))
        assertTrue(held(s).isEmpty())
        assertEquals(setOf("dev-2"), s.unknownComputers)
        s.handle(frame("mobile.widgets.changed", 3, listOf(computer.envelope("build-status", "def", 1, body("build-status")))))
        assertEquals(listOf("build-status"), held(s))
    }
}
