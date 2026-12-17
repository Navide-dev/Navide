package dev.navide.mobile

import dev.navide.mobile.crypto.toBase64Url
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.widgets.AgentWidgetStore
import dev.navide.mobile.widgets.AgentWidgetSync
import dev.navide.mobile.widgets.FakeWidgetRelay
import dev.navide.mobile.widgets.WIDGET_RESYNC_AFTER_MS
import dev.navide.mobile.widgets.WIDGET_TICK_MS
import dev.navide.mobile.widgets.WidgetKeyRecord
import dev.navide.mobile.widgets.WidgetPushHandler
import dev.navide.mobile.widgets.WidgetQuota
import dev.navide.mobile.widgets.WidgetSyncController
import dev.navide.mobile.widgets.WidgetSyncProblem
import dev.navide.mobile.widgets.WidgetTicker
import dev.navide.mobile.widgets.x25519Public
import java.io.File
import java.nio.file.Files
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.bouncycastle.crypto.params.X25519PrivateKeyParameters
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

/** The widget sync end to end against [FakeWidgetRelay]: protocol.md "Agent widgets → Frames", the phone's side. */
class WidgetSyncFlowTest {
    private val dir: File = Files.createTempDirectory("widget-flow").toFile()
    private val phone = PhoneKeys(randomBytes(32))
    private val exchange = X25519PrivateKeyParameters(testRandom).encoded
    private val xpub = toBase64Url(x25519Public(exchange))
    private val computer = FakeComputer()
    private var clock = 1_797_000_000_000L
    private var savedKey: WidgetKeyRecord? = null
    private val relay = FakeWidgetRelay { clock }

    /** Runs the sync's tick by hand: what would run every 60 seconds. */
    private class ManualTicker : WidgetTicker {
        var block: (() -> Unit)? = null
        override fun every(ms: Long, block: () -> Unit): () -> Unit {
            assertEquals(WIDGET_TICK_MS, ms)
            this.block = block
            return { this.block = null }
        }
    }

    private val ticker = ManualTicker()
    private var redraws = 0
    private val control = WidgetSyncController(relay, ticker, onChanged = { redraws += 1 })

    @Before
    fun setUp() {
        relay.subscribe(control::onEvent)
        relay.keyAnswer = { computer.grant(it, "phone-1") }
        relay.putKeys(computer.dataKey, computer.dataKeyNotice())
    }

    @After
    fun tearDown() {
        dir.deleteRecursively()
    }

    private fun body(name: String) = fixture("valid", "$name.json").toString(Charsets.UTF_8)

    private fun sync(key: WidgetKeyRecord? = computer.record) = AgentWidgetSync(
        AgentWidgetStore(dir),
        phoneId = "phone-1",
        desktops = { listOf(computer.desktop) },
        sign = phone::sign,
        loadKey = { key },
        saveKey = { savedKey = it },
        exchangeKey = { exchange },
        now = { clock },
    )

    private fun held() = AgentWidgetStore(dir).held().map { it.id }.sorted()

    private fun def(id: String, rev: Long, by: FakeComputer = computer) = relay.publish(by.envelope(id, "def", rev, body(fixtureOf(id))))

    private fun fixtureOf(id: String) = when (id) {
        "build-status" -> "build-status"
        "weekly-tokens" -> "weekly-chart"
        "waiting-panes" -> "task-list"
        else -> error(id)
    }

    private fun sent(type: String) = relay.received.filter { it.s("type") == type }

    /** Paired and signed in with K, connected and caught up, holding [ids]. */
    private fun running(vararg ids: String) {
        ids.forEachIndexed { i, id -> def(id, 10L + i) }
        control.start(sync())
        relay.connect()
        assertEquals(ids.sorted(), held())
    }

    @Test
    fun theFirstSyncStartsFromCursorZeroOnceAPairedComputerGaveTheKey() {
        def("build-status", 10)
        def("weekly-tokens", 11)
        control.start(sync(key = null))
        assertTrue("nothing is sent before the session is ready", relay.received.isEmpty())
        assertNull(ticker.block)

        relay.connect()
        assertEquals(
            listOf("mobile.widgetKey.request", "mobile.widgets.sync"),
            relay.received.map { it.s("type") },
        )
        val first = sent("mobile.widgets.sync").single()
        assertEquals(0L, first.l("cursor"))
        assertEquals(true, first["reset"]?.jsonPrimitive?.booleanOrNull)
        assertEquals(computer.record, savedKey)
        assertEquals(listOf("build-status", "weekly-tokens"), held())
        assertEquals(relay.cursor, control.sync!!.state.cursor)
        assertEquals(1L, control.status.epoch)
        assertTrue(control.status.connected && control.status.running)
        assertTrue("the widgets are redrawn", redraws > 0)
        assertNotNull("ticks while connected", ticker.block)

        // The state is kept: a new start resumes from the cursor.
        val again = sync()
        assertEquals(relay.cursor, again.state.cursor)

        relay.disconnect()
        assertNull("no tick while disconnected", ticker.block)
        assertFalse(control.status.connected)
    }

    @Test
    fun aReconnectStartsTheSyncAgainFromItsCursor() {
        running("build-status")
        val cursor = control.sync!!.state.cursor
        relay.disconnect()
        def("weekly-tokens", 20)
        relay.connect()
        assertEquals(cursor, sent("mobile.widgets.sync").last().l("cursor"))
        assertEquals(listOf("build-status", "weekly-tokens"), held())
    }

    @Test
    fun changesAreAppliedInOrder() {
        running("build-status")
        val before = redraws
        def("weekly-tokens", 20)
        def("weekly-tokens", 21)
        assertEquals(21L, AgentWidgetStore(dir).meta("weekly-tokens")?.updatedAt)
        relay.publish(computer.envelope("build-status", "removed", 30, "{}"))
        assertEquals(listOf("weekly-tokens"), held())
        assertEquals(relay.cursor, control.sync!!.state.cursor)
        assertTrue(redraws >= before + 3)
        // Applied as they came: no catch-up was needed.
        assertEquals(1, sent("mobile.widgets.sync").size)
    }

    @Test
    fun aGapInTheCursorSyncsInstead() {
        running("build-status")
        val cursor = control.sync!!.state.cursor
        relay.loseChanged = 1
        def("weekly-tokens", 20)
        assertEquals("the lost change is not seen", cursor, control.sync!!.state.cursor)
        def("waiting-panes", 21)
        val catchUp = sent("mobile.widgets.sync").last()
        assertEquals(cursor, catchUp.l("cursor"))
        assertEquals(listOf("build-status", "waiting-panes", "weekly-tokens"), held())
        assertEquals(relay.cursor, control.sync!!.state.cursor)
    }

    @Test
    fun aResetDropsWhatIsNotInTheAnswer() {
        running("build-status", "weekly-tokens")
        relay.disconnect()
        relay.publish(computer.envelope("weekly-tokens", "removed", 30, "{}"))
        // The removal is older than the relay keeps: the phone's cursor is too old.
        relay.expireRemovals()
        relay.connect()
        assertEquals(listOf("build-status"), held())
        assertEquals(relay.cursor, control.sync!!.state.cursor)
    }

    @Test
    fun aRemovalIsSentAgainUntilTheRelayAcceptsIt() {
        running("build-status", "weekly-tokens")
        relay.failNext("mobile.widget.remove", "unavailable")
        control.remove("build-status")
        assertEquals(listOf("weekly-tokens"), held())
        assertEquals(1, control.sync!!.state.pendingRemovals.size)

        // A closed connection proves nothing either: sent again on the next one.
        relay.disconnect()
        relay.connect()
        val frames = sent("mobile.widget.remove")
        assertEquals(2, frames.size)
        assertEquals(frames[0], frames[1])
        assertTrue(control.sync!!.state.pendingRemovals.isEmpty())

        // Removed while offline: kept and sent on the next connection.
        relay.disconnect()
        control.remove("weekly-tokens")
        assertEquals(2, sent("mobile.widget.remove").size)
        relay.connect()
        assertEquals(3, sent("mobile.widget.remove").size)
        assertTrue(control.sync!!.state.pendingRemovals.isEmpty())
        assertTrue(held().isEmpty())
        // The account holds the removal, signed by this phone.
        val envelope = sent("mobile.widget.remove").last()["envelope"]!!.jsonObject
        assertEquals("removed", envelope.s("kind"))
        assertEquals(computer.key.hid("widget:weekly-tokens"), envelope.s("wid"))
    }

    @Test
    fun aComputerOnAnotherAccountLeavesThePhoneWithNoKey() {
        relay.keyAnswer = { null }
        control.start(sync(key = null))
        relay.connect()
        sent("mobile.widgetKey.request").single()
        assertEquals(setOf(WidgetSyncProblem.NoKeyFromAccount), control.status.problems)
        assertEquals(0L, control.status.epoch)

        // A later grant clears it.
        relay.keyAnswer = { computer.grant(it, "phone-1") }
        relay.disconnect()
        relay.connect()
        assertEquals(1L, control.status.epoch)
        assertTrue(control.status.problems.isEmpty())
    }

    @Test
    fun aFetchNotFoundFallsBackToARequestAndARequestNotFoundToNoKey() {
        running("build-status")
        val rotator = FakeComputer("dev-2", account = computer.account).follow(computer).rotate()
        // The relay holds no grant for this phone, and the paired computer answers not_found.
        relay.commitRotation(2, listOf(rotator.envelope("build-status", "def", 40, body("build-status"))), emptyList(), rotator.dataKey, rotator.dataKeyNotice(), grant = null)
        relay.keyAnswer = { null }

        control.remove("build-status")
        assertEquals(
            listOf("mobile.widget.remove", "mobile.widgetKey.fetch", "mobile.widgetKey.request"),
            relay.received.map { it.s("type") }.dropWhile { it != "mobile.widget.remove" },
        )
        assertEquals(2L, sent("mobile.widgetKey.fetch").single().l("ke"))
        assertEquals(setOf(WidgetSyncProblem.NoKeyFromAccount), control.status.problems)
        assertEquals(2L, control.sync!!.state.newerKe)

        // 24 hours later still without a grant: the widgets need to sync again, and are redrawn for it.
        val before = redraws
        clock += WIDGET_RESYNC_AFTER_MS
        ticker.block!!()
        assertTrue(WidgetSyncProblem.NeedsResync in control.status.problems)
        assertEquals(before + 1, redraws)
    }

    @Test
    fun theQuotaIsKeptAsData() {
        running("build-status")
        val q = control.status.quota!!
        assertEquals(5_000_000L, q.storageBytes)
        assertEquals(10L, q.widgets)
        assertEquals(30L, q.writesPerMinute)
        assertEquals(1L, q.usedWidgets)
        assertTrue(q.usedStorageBytes > 0)

        def("weekly-tokens", 20)
        assertEquals(2L, control.status.quota!!.usedWidgets)

        relay.setLimits(FakeWidgetRelay.Limits(widgets = 2))
        assertEquals(WidgetQuota(5_000_000, 2, 30, control.status.quota!!.usedStorageBytes, 2), control.status.quota)

        // A write over the quota is refused; what is stored keeps showing.
        val refused = def("waiting-panes", 21)
        assertEquals(false, refused["ok"]?.jsonPrimitive?.booleanOrNull)
        val error = refused["error"]!!.jsonObject
        assertEquals("QUOTA_FULL", error.s("code"))
        assertEquals("widgets", error["details"]!!.jsonObject.s("which"))
        assertEquals("widgets", control.status.quotaFull)
        assertEquals(listOf("build-status", "weekly-tokens"), held())

        // A removal always goes through.
        control.remove("build-status")
        assertTrue(control.sync!!.state.pendingRemovals.isEmpty())
        assertEquals(1L, control.status.quota!!.usedWidgets)
    }

    @Test
    fun aRotationChangesOverThroughTheRelay() {
        running("build-status", "weekly-tokens")
        val oldKey = control.sync!!.key!!
        val rotator = FakeComputer("dev-2", account = computer.account).follow(computer).rotate()

        relay.beginRotation()
        control.remove("weekly-tokens")
        val removal = sent("mobile.widget.remove").single()
        // Refused while rotating; sent again 60 seconds later under the K held then.
        clock += 59_000
        ticker.block!!()
        assertEquals(1, sent("mobile.widget.remove").size)
        clock += 1_000
        ticker.block!!()
        assertEquals(2, sent("mobile.widget.remove").size)

        relay.commitRotation(
            2,
            listOf(rotator.envelope("build-status", "def", 50, body("build-status"))),
            emptyList(),
            rotator.dataKey,
            rotator.dataKeyNotice(),
            rotator.rotationGrant(xpub, "phone-1"),
        )
        assertEquals(2L, control.status.epoch)
        assertEquals(2L, savedKey?.ke)
        assertTrue("the old K is erased", oldKey.key.all { it == 0.toByte() })
        // The removal still held went again, sealed under the new K with its new wid.
        val resealed = sent("mobile.widget.remove").last()["envelope"]!!.jsonObject
        assertEquals(2L, resealed.l("ke"))
        assertEquals(rotator.key.hid("widget:weekly-tokens"), resealed.s("wid"))
        assertNotEquals(removal["envelope"]!!.jsonObject.s("wid"), resealed.s("wid"))
        assertTrue(control.sync!!.state.pendingRemovals.isEmpty())
        assertTrue(sent("mobile.widgets.sync").last()["reset"]?.jsonPrimitive?.booleanOrNull == true)
        assertEquals(listOf("build-status"), held())
        assertEquals(50L, AgentWidgetStore(dir).meta("build-status")?.updatedAt)
        assertEquals("dev-2", AgentWidgetStore(dir).meta("build-status")?.by)

        // The grant is not sent again once the phone synced with the new epoch.
        val grants = relay.received.size
        relay.disconnect()
        relay.connect()
        assertEquals(2L, control.status.epoch)
        assertEquals(grants + 1, relay.received.size)
    }

    @Test
    fun aRotationWhileOfflineIsTakenAfterTheStaleKeyAndFetch() {
        running("build-status")
        val rotator = FakeComputer("dev-2", account = computer.account).follow(computer).rotate()
        relay.disconnect()
        relay.commitRotation(2, listOf(rotator.envelope("build-status", "def", 50, body("build-status"))), emptyList(), rotator.dataKey, rotator.dataKeyNotice(), rotator.rotationGrant(xpub, "phone-1"))
        assertEquals("pushed while offline", 1, relay.pushes)
        relay.connect()
        assertEquals(2L, control.status.epoch)
        assertEquals(listOf("build-status"), held())
    }

    @Test
    fun aPushWhileOfflineLeadsToACatchUp() {
        running("build-status")
        relay.disconnect()
        def("weekly-tokens", 20)
        def("waiting-panes", 21)
        assertEquals("at most one push a minute", 1, relay.pushes)
        clock += 60_000
        relay.publish(computer.envelope("build-status", "removed", 30, "{}"))
        assertEquals(2, relay.pushes)

        // The push wakes the phone; it connects and catches up.
        val handled = runBlocking { WidgetPushHandler({}, { relay.connect() }).onDataMessage(mapOf("kind" to "widgets")) }
        assertTrue(handled)
        assertEquals(listOf("waiting-panes", "weekly-tokens"), held())
        // Asked again while connected, it syncs from its cursor.
        control.syncNow()
        assertEquals(relay.cursor, sent("mobile.widgets.sync").last().l("cursor"))
    }

    @Test
    fun signingOutErasesTheKeyAndStopsTheSync() {
        running("build-status")
        val s = control.sync!!
        val k = s.key!!
        control.stop()

        assertTrue("K's bytes are erased", k.key.all { it == 0.toByte() })
        assertNull("no K stays in memory", s.key)
        assertEquals(0L, s.epoch)
        assertNull(control.sync)
        assertNull("no more ticks", ticker.block)
        assertFalse(control.status.running)
        assertNull(control.status.quota)

        // Nothing is sealed with it any more.
        val before = relay.received.size
        assertNull(s.remove("build-status"))
        control.remove("build-status")
        relay.disconnect()
        relay.connect()
        def("weekly-tokens", 20)
        assertEquals(before, relay.received.size)
        assertTrue(sent("mobile.widget.remove").isEmpty())
    }

    @Test
    fun aPagedAnswerKeepsTheCursorUntilTheLastPage() {
        def("build-status", 10)
        def("weekly-tokens", 11)
        def("waiting-panes", 12)
        relay.pageSize = 1
        val cursors = mutableListOf<Long>()
        relay.subscribe { e ->
            val f = (e as? dev.navide.mobile.widgets.WidgetRelayEvent.Frame)?.frame ?: return@subscribe
            if (f.s("type") == "mobile.widgets") cursors += control.sync!!.state.cursor
        }
        control.start(sync())
        relay.connect()
        assertEquals(listOf("build-status", "waiting-panes", "weekly-tokens"), held())
        assertEquals(3, sent("mobile.widgets.sync").size)
        assertEquals("kept only after the last page", listOf(0L, 0L, relay.cursor), cursors)
    }

    @Test
    fun aPagedResetDropsOnlyAfterTheLastPage() {
        running("build-status", "weekly-tokens", "waiting-panes")
        relay.disconnect()
        relay.publish(computer.envelope("waiting-panes", "removed", 30, "{}"))
        relay.expireRemovals()
        relay.pageSize = 1
        val heldAt = mutableListOf<List<String>>()
        relay.subscribe { e ->
            val f = (e as? dev.navide.mobile.widgets.WidgetRelayEvent.Frame)?.frame ?: return@subscribe
            if (f.s("type") == "mobile.widgets") heldAt += held()
        }
        relay.connect()
        assertEquals(listOf("build-status", "weekly-tokens"), held())
        assertTrue("nothing dropped before the last page", heldAt.dropLast(1).all { "waiting-panes" in it })
        assertEquals(relay.cursor, control.sync!!.state.cursor)
    }

    @Test
    fun theAccountTokenInHelloSignsTheSessionIn() {
        def("build-status", 10)
        relay.signedIn = false
        val token = relay.issueAccountToken()
        control.start(sync())
        relay.connect(accountToken = "not-" + token)
        assertTrue(held().isEmpty())
        relay.disconnect()
        relay.connect(accountToken = token)
        assertEquals(listOf("build-status"), held())
        assertNotNull(control.status.quota)
    }

    @Test
    fun aRelayThatSeesNoSignInRefusesEveryWidgetFrame() {
        relay.signedIn = false
        control.start(sync())
        relay.connect()
        val errors = relay.received.size
        assertEquals(1, errors)
        assertNull(control.status.quota)
        assertTrue(held().isEmpty())
    }
}
