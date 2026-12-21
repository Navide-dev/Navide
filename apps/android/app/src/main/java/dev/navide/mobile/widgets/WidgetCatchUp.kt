package dev.navide.mobile.widgets

import dev.navide.mobile.connection.TransportEvent
import dev.navide.mobile.identity.Credential
import dev.navide.mobile.identity.PairedDesktop
import dev.navide.mobile.identity.pairedDesktops
import java.util.concurrent.atomic.AtomicBoolean
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withTimeoutOrNull

// The widget push while the app is not running (protocol.md "Quota and push"):
// the phone wakes, connects briefly with the pairing and account it already
// keeps, runs one `mobile.widgets.sync` catch-up and disconnects. The job that
// runs it is in WidgetCatchUpWork.kt; this file holds what needs no Android.

/** How long one background catch-up may take before it gives up. */
const val WIDGET_CATCH_UP_TIMEOUT_MS = 30_000L

/** How many times a background catch-up that did not finish is tried again. */
const val WIDGET_CATCH_UP_RETRIES = 1

/**
 * What the app and the background catch-up share in this process. Every write
 * to the stored widgets, their sync state and the placements goes through
 * [write], so the two never write at once. A write is one synchronous step (a
 * page is applied whole inside one), so a cancelled catch-up stops between
 * steps, never inside one.
 */
object WidgetWrites {
    private val lock = Mutex()

    /** A widget push came while a catch-up was queued or running: it runs once more before it ends. */
    val pushedDuringRun = AtomicBoolean(false)

    suspend fun <T> write(block: () -> T): T = lock.withLock { block() }

    /** For callers outside a coroutine (a widget receiver, a tap): waits for the lock. */
    fun writeBlocking(block: () -> Unit) = runBlocking { write(block) }
}

/**
 * Runs [run], then once more if a widget push came meanwhile
 * ([WidgetWrites.pushedDuringRun]), at most once. A push while the job was
 * only queued is covered by the first run. The end is the last run's
 * [WidgetCatchUp.Outcome.done], changed if either run changed anything.
 */
suspend fun catchUpWithFollowUp(pushed: AtomicBoolean, run: suspend () -> WidgetCatchUp.Outcome): WidgetCatchUp.Outcome {
    pushed.set(false)
    val first = run()
    if (!pushed.getAndSet(false)) return first
    val second = run()
    return WidgetCatchUp.Outcome(second.done, first.changed || second.changed)
}

/** What a widget push leads to. */
enum class WidgetPushRoute {
    /** The app is running: its own connection catches up (no second connection). */
    Live,

    /** A background catch-up is queued. */
    Queue,

    /** One is already queued or running: it covers this push too. */
    AlreadyQueued,
}

/**
 * [appRunning]: the app holds its own connections (connected, or reconnecting
 * on their own), so a job would open a second one. [jobPending]: a catch-up is
 * already queued or running.
 */
fun widgetPushRoute(appRunning: Boolean, jobPending: Boolean): WidgetPushRoute = when {
    appRunning -> WidgetPushRoute.Live
    jobPending -> WidgetPushRoute.AlreadyQueued
    else -> WidgetPushRoute.Queue
}

/** How a background catch-up ends. */
enum class CatchUpEnd {
    Done,

    /** Timed out or failed: tried once more. */
    Retry,

    /** Timed out or failed again: ends quietly; the next push or app start catches up. */
    GiveUp,
}

/** [attempt]: 0 for the first run. */
fun catchUpEnd(done: Boolean, attempt: Int): CatchUpEnd = when {
    done -> CatchUpEnd.Done
    attempt < WIDGET_CATCH_UP_RETRIES -> CatchUpEnd.Retry
    else -> CatchUpEnd.GiveUp
}

/**
 * The credential the widget sync runs as and the computers whose widgets it
 * takes: the carrying credential's first, then those of every other credential
 * that may be on the same account. Until the connections said which one
 * carries it ([carrier] null), the first credential.
 */
fun widgetSyncScope(pairings: List<Credential>, carrier: TransportEvent.WidgetCarrier?): Pair<Credential?, List<PairedDesktop>> {
    val c = if (carrier == null) pairings.firstOrNull() else pairings.firstOrNull { it.phoneId == carrier.phoneId }
    val pinned = if (carrier == null) pairings.take(1) else pairings.filter { it.phoneId in carrier.pinned }
    return c to pairedDesktops(listOfNotNull(c) + pinned)
}

/** The computers a new account signing key may come from: the carrying credential's and those whose last `sameAccount` is true. */
fun widgetAccountScope(pairings: List<Credential>, carrier: TransportEvent.WidgetCarrier?): List<PairedDesktop> {
    val c = if (carrier == null) pairings.firstOrNull() else pairings.firstOrNull { it.phoneId == carrier.phoneId }
    return pairedDesktops(listOfNotNull(c) + pairings.filter { it.phoneId in carrier?.sameAccount.orEmpty() })
}

/** A connection a background catch-up opens for itself and closes when done. */
interface WidgetCatchUpLink {
    /** The widget and account frames on it. */
    val widgets: WidgetRelay

    /** Connects; [carrier] hears which credential carries the widget sync, each time that changes. */
    fun open(carrier: (TransportEvent.WidgetCarrier) -> Unit)

    /** Disconnects for good. */
    fun close()
}

/**
 * One catch-up on a connection of its own, through the same
 * [WidgetSyncController] and [AgentWidgetSync] the app runs: connect, page
 * `mobile.widgets.sync` until there is no `more`, apply, disconnect. Gives up
 * after [timeoutMs]; a dropped connection reconnects on its own meanwhile.
 */
class WidgetCatchUp(
    private val link: WidgetCatchUpLink,
    private val pairings: List<Credential>,
    private val newSync: (Credential, () -> List<PairedDesktop>, () -> List<PairedDesktop>) -> AgentWidgetSync,
    private val timeoutMs: Long = WIDGET_CATCH_UP_TIMEOUT_MS,
) {
    /** [done]: caught up, or nothing more can come on this connection. [changed]: what the widgets show changed. */
    data class Outcome(val done: Boolean, val changed: Boolean)

    suspend fun run(): Outcome {
        // Every event is handled here, one at a time: the controller is not thread-safe.
        val events = Channel<Any>(Channel.UNLIMITED)
        var changed = false
        var signedOut = false
        val control = WidgetSyncController(
            link.widgets,
            // Done well within a tick's minute: nothing ticks.
            { _, _ -> {} },
            onChanged = { changed = true },
            // The app signs out on its next start, as the relay says so again.
            onSignedOut = { signedOut = true },
        )
        var desktops = emptyList<PairedDesktop>()
        var account = emptyList<PairedDesktop>()
        var runningFor: String? = null
        fun scope(carrier: TransportEvent.WidgetCarrier?) {
            val (c, d) = widgetSyncScope(pairings, carrier)
            desktops = d
            account = widgetAccountScope(pairings, carrier)
            if (c == null) {
                control.stop()
                runningFor = null
            } else if (c.phoneId != runningFor) {
                control.start(newSync(c, { desktops }, { account }))
                runningFor = c.phoneId
            }
        }
        val unsubscribe = link.widgets.subscribe { events.trySend(it) }
        try {
            WidgetWrites.write { scope(null) }
            link.open { events.trySend(it) }
            val done = withTimeoutOrNull(timeoutMs) {
                while (true) {
                    val e = events.receive()
                    WidgetWrites.write {
                        when (e) {
                            is WidgetRelayEvent -> control.onEvent(e)
                            is TransportEvent.WidgetCarrier -> scope(e)
                            else -> Unit
                        }
                    }
                    // No credential carries it (none on the signed-in account): nothing to catch up.
                    if (signedOut || runningFor == null || control.sync?.finished() == true) break
                }
                true
            } ?: false
            return Outcome(done, changed)
        } finally {
            unsubscribe()
            events.close()
            // K leaves memory (nothing is written).
            control.stop()
            link.close()
        }
    }

    /** Caught up, or no K can come on this connection (no computer holds one, or one has to commit a rotation first). */
    private fun AgentWidgetSync.finished(): Boolean = caughtUp || noKeyFromAccount || waitingForComputer
}
