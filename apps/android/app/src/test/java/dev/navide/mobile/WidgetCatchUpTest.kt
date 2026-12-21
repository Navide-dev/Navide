package dev.navide.mobile

import dev.navide.mobile.connection.TransportEvent
import dev.navide.mobile.crypto.newNonce
import dev.navide.mobile.identity.Credential
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.widgets.AgentWidgetStore
import dev.navide.mobile.widgets.AgentWidgetSync
import dev.navide.mobile.widgets.CatchUpEnd
import dev.navide.mobile.widgets.FakeWidgetRelay
import dev.navide.mobile.widgets.WidgetCatchUp
import dev.navide.mobile.widgets.WidgetCatchUpLink
import dev.navide.mobile.widgets.WidgetPushRoute
import dev.navide.mobile.widgets.WidgetRelay
import dev.navide.mobile.widgets.WidgetWrites
import dev.navide.mobile.widgets.catchUpEnd
import dev.navide.mobile.widgets.catchUpWithFollowUp
import dev.navide.mobile.widgets.widgetPushRoute
import dev.navide.mobile.widgets.widgetSyncScope
import java.io.File
import java.nio.file.Files
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.bouncycastle.crypto.params.X25519PrivateKeyParameters
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** The widget push while the app is not running: whether a job runs, its retry, and one catch-up against [FakeWidgetRelay]. */
class WidgetCatchUpTest {
    private val dir: File = Files.createTempDirectory("widget-catch-up").toFile()
    private val phone = PhoneKeys(randomBytes(32))
    private val exchange = X25519PrivateKeyParameters(testRandom).encoded
    private val computer = FakeComputer()
    private val relay = FakeWidgetRelay()

    // Made up at run time: no real credential.
    private val pairing = Credential("phone-1", "t-" + newNonce(), listOf(computer.desktop))

    @After
    fun tearDown() {
        dir.deleteRecursively()
    }

    /** The fake relay as the job's own connection: [open] connects it, [close] disconnects it. */
    private class Link(override val widgets: FakeWidgetRelay, private val connects: Boolean = true) : WidgetCatchUpLink {
        var opened = 0
        var closed = 0
        override fun open(carrier: (TransportEvent.WidgetCarrier) -> Unit) {
            opened++
            if (connects) widgets.connect()
        }

        override fun close() {
            closed++
            widgets.disconnect()
        }
    }

    private val made = mutableListOf<AgentWidgetSync>()

    private fun catchUp(link: WidgetCatchUpLink, timeoutMs: Long = 5_000) = WidgetCatchUp(link, listOf(pairing), { c, desktops, account ->
        AgentWidgetSync(
            AgentWidgetStore(dir),
            phoneId = c.phoneId,
            desktops = desktops,
            accountComputers = account,
            sign = phone::sign,
            loadKey = { computer.record },
            saveKey = {},
            exchangeKey = { exchange },
        ).also(made::add)
    }, timeoutMs)

    private fun def(id: String, fixture: String, rev: Long) =
        relay.publish(computer.envelope(id, "def", rev, fixture("valid", "$fixture.json").toString(Charsets.UTF_8)))

    private fun held() = AgentWidgetStore(dir).held().map { it.id }.sorted()

    @Test
    fun theRunningAppSyncsOnItsOwnConnectionAndAQueuedJobCoversTheNextPush() {
        assertEquals(WidgetPushRoute.Live, widgetPushRoute(appRunning = true, jobPending = false))
        assertEquals(WidgetPushRoute.Live, widgetPushRoute(appRunning = true, jobPending = true))
        assertEquals(WidgetPushRoute.AlreadyQueued, widgetPushRoute(appRunning = false, jobPending = true))
        assertEquals(WidgetPushRoute.Queue, widgetPushRoute(appRunning = false, jobPending = false))
    }

    @Test
    fun aCatchUpThatDidNotFinishIsTriedOnceMoreThenEndsQuietly() {
        assertEquals(CatchUpEnd.Done, catchUpEnd(done = true, attempt = 0))
        assertEquals(CatchUpEnd.Retry, catchUpEnd(done = false, attempt = 0))
        assertEquals(CatchUpEnd.GiveUp, catchUpEnd(done = false, attempt = 1))
        assertEquals(CatchUpEnd.GiveUp, catchUpEnd(done = false, attempt = 2))
        assertEquals(CatchUpEnd.Done, catchUpEnd(done = true, attempt = 1))
    }

    @Test
    fun oneCatchUpPagesUntilNoMoreAppliesAndDisconnects() = runBlocking {
        def("build-status", "build-status", 10)
        def("weekly-tokens", "weekly-chart", 11)
        def("waiting-panes", "task-list", 12)
        relay.pageSize = 1
        val link = Link(relay)

        val outcome = catchUp(link).run()

        assertTrue(outcome.done)
        assertTrue("the widgets are redrawn", outcome.changed)
        assertEquals(listOf("build-status", "waiting-panes", "weekly-tokens"), held())
        val syncs = relay.received.filter { it.s("type") == "mobile.widgets.sync" }
        assertEquals("one sync and a page for each more:true", 3, syncs.size)
        assertEquals(relay.cursor, made.single().state.cursor)
        assertEquals(1, link.opened)
        assertEquals(1, link.closed)
        assertFalse("disconnected afterwards", relay.connected)
        assertNull("K left memory", made.single().key)
    }

    @Test
    fun aRunThatNeverConnectsTimesOutAndStillCloses() = runBlocking {
        val link = Link(relay, connects = false)
        val outcome = catchUp(link, timeoutMs = 200).run()
        assertFalse(outcome.done)
        assertFalse(outcome.changed)
        assertEquals(1, link.closed)
        assertTrue(relay.received.isEmpty())
    }

    @Test
    fun aDropMidwayReconnectsAndCatchesUpOnTheNextConnection() = runBlocking {
        def("build-status", "build-status", 10)
        relay.pageSize = 1
        def("weekly-tokens", "weekly-chart", 11)
        // The first page arrives, then the connection drops before the next one is asked for.
        val dropping = object : WidgetRelay by relay {
            var dropped = false
            override fun send(frame: JsonObject) {
                if (!dropped && frame.s("type") == "mobile.widgets.sync" && frame["cursor"]!!.jsonPrimitive.content != "0") {
                    dropped = true
                    relay.disconnect()
                    relay.connect()
                    return
                }
                relay.send(frame)
            }
        }
        val link = object : WidgetCatchUpLink {
            override val widgets: WidgetRelay = dropping
            override fun open(carrier: (TransportEvent.WidgetCarrier) -> Unit) = relay.connect()
            override fun close() = relay.disconnect()
        }
        val outcome = catchUp(link).run()
        assertTrue(dropping.dropped)
        assertTrue(outcome.done)
        assertEquals(listOf("build-status", "weekly-tokens"), held())
        assertFalse(relay.connected)
    }

    @Test
    fun noCredentialOnTheAccountMeansNothingToCatchUp() = runBlocking {
        def("build-status", "build-status", 10)
        val link = object : WidgetCatchUpLink {
            override val widgets: WidgetRelay = relay
            override fun open(carrier: (TransportEvent.WidgetCarrier) -> Unit) {
                carrier(TransportEvent.WidgetCarrier(null, emptyList(), otherAccountOnly = true))
                relay.connect()
            }
            override fun close() = relay.disconnect()
        }
        val outcome = catchUp(link).run()
        assertTrue(outcome.done)
        assertTrue(held().isEmpty())
    }

    @Test
    fun theScopeIsTheFirstCredentialUntilTheCarrierIsKnown() {
        val other = Credential("phone-2", "t-" + newNonce(), listOf(FakeComputer("dev-2").desktop))
        val (first, desktops) = widgetSyncScope(listOf(pairing, other), null)
        assertEquals("phone-1", first?.phoneId)
        assertEquals(listOf("dev-1"), desktops.map { it.deviceId })
        val (carried, both) = widgetSyncScope(listOf(pairing, other), TransportEvent.WidgetCarrier("phone-2", listOf("phone-1", "phone-2"), false))
        assertEquals("phone-2", carried?.phoneId)
        assertEquals(listOf("dev-2", "dev-1"), both.map { it.deviceId })
        assertNull(widgetSyncScope(emptyList(), null).first)
    }

    @Test
    fun theLockLetsOneWriterInAtATime() = runBlocking {
        val inside = AtomicInteger(0)
        val most = AtomicInteger(0)
        val writers = (1..2).map {
            launch(Dispatchers.Default) {
                repeat(5) {
                    WidgetWrites.write {
                        most.accumulateAndGet(inside.incrementAndGet()) { a, b -> maxOf(a, b) }
                        Thread.sleep(10)
                        inside.decrementAndGet()
                    }
                }
            }
        }
        writers.forEach { it.join() }
        assertEquals(1, most.get())
    }

    @Test
    fun aCatchUpCancelledBetweenPagesLeavesTheStoreConsistent() = runBlocking {
        def("build-status", "build-status", 10)
        def("weekly-tokens", "weekly-chart", 11)
        def("waiting-panes", "task-list", 12)
        relay.pageSize = 1
        val secondPageAsked = CompletableDeferred<Unit>()
        // The second page is never answered: the job is cancelled while waiting for it.
        val stalling = object : WidgetRelay by relay {
            override fun send(frame: JsonObject) {
                if (frame.s("type") == "mobile.widgets.sync" && frame["cursor"]!!.jsonPrimitive.content != "0") {
                    secondPageAsked.complete(Unit)
                    return
                }
                relay.send(frame)
            }
        }
        val link = object : WidgetCatchUpLink {
            override val widgets: WidgetRelay = stalling
            override fun open(carrier: (TransportEvent.WidgetCarrier) -> Unit) = relay.connect()
            override fun close() = relay.disconnect()
        }
        val job = launch(Dispatchers.Default) { catchUp(link).run() }
        secondPageAsked.await()
        job.cancelAndJoin()

        assertFalse("closed on cancel", relay.connected)
        assertEquals("the first page is applied whole", listOf("build-status"), held())
        val saved = AgentWidgetSync(AgentWidgetStore(dir), "phone-1", { listOf(computer.desktop) }, phone::sign, { computer.record }, {}, { exchange })
        assertEquals("the cursor is kept only after the last page", 0L, saved.state.cursor)

        // The next catch-up starts from the kept cursor and ends consistent.
        assertTrue(catchUp(Link(relay)).run().done)
        assertEquals(listOf("build-status", "waiting-panes", "weekly-tokens"), held())
        assertEquals(relay.cursor, made.last().state.cursor)
    }

    /** [pushes] pushes arrive during the first run, [later] during the second. */
    private fun runsFor(pushes: Int, later: Int = 0, queued: Boolean = false): Int = runBlocking {
        val pushed = AtomicBoolean(queued)
        var runs = 0
        catchUpWithFollowUp(pushed) {
            runs++
            repeat(if (runs == 1) pushes else later) { pushed.set(true) }
            WidgetCatchUp.Outcome(done = true, changed = false)
        }
        runs
    }

    @Test
    fun aPushDuringARunCausesExactlyOneMoreRun() {
        assertEquals(2, runsFor(pushes = 1))
        assertEquals("also with a push during the extra run", 2, runsFor(pushes = 1, later = 1))
    }

    @Test
    fun twoPushesDuringARunStillCauseOnlyOneMoreRun() {
        assertEquals(2, runsFor(pushes = 2))
    }

    @Test
    fun noPushMeansNoExtraRun() {
        assertEquals(1, runsFor(pushes = 0))
        assertEquals("a push while only queued is covered by the first run", 1, runsFor(pushes = 0, queued = true))
    }

    @Test
    fun theExtraRunDecidesTheEndAndKeepsAChange() = runBlocking {
        val pushed = AtomicBoolean(false)
        var runs = 0
        val outcome = catchUpWithFollowUp(pushed) {
            runs++
            if (runs == 1) pushed.set(true)
            WidgetCatchUp.Outcome(done = runs == 2, changed = runs == 1)
        }
        assertTrue(outcome.done)
        assertTrue(outcome.changed)
    }
}
