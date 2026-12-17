package dev.navide.mobile.widgets

import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.longOrNull

// Runs AgentWidgetSync on the relay connection: starts it on every
// `mobile.ready`, ticks it while connected, and reports what the phone could
// show as data only (protocol.md "Agent widgets → Frames").

/** How often [AgentWidgetSync.tick] runs while connected. */
const val WIDGET_TICK_MS = 60_000L

/** `mobile.widgets.quota`: the account's limits and what it uses, as the server sets them. */
data class WidgetQuota(
    val storageBytes: Long,
    val widgets: Long,
    val writesPerMinute: Long,
    val usedStorageBytes: Long,
    val usedWidgets: Long,
)

/** Why the widgets cannot show the account's current content. Data only: no screen shows these yet. */
sealed interface WidgetSyncProblem {
    /** A paired computer holds no widget key for the account this phone is signed in to (none yet, or another account). */
    data object NoKeyFromAccount : WidgetSyncProblem

    /** A newer epoch was recorded 24 hours ago and its grant never came. */
    data object NeedsResync : WidgetSyncProblem

    /**
     * A rotation replaced the account signing key and every computer this phone
     * pinned left the account, so it cannot take the new key: it has to pair
     * with another computer. Not set yet (the frames are still a draft).
     */
    data object NeedsAnotherComputer : WidgetSyncProblem
}

data class WidgetSyncStatus(
    /** Signed in, paired, and the sync is running. */
    val running: Boolean = false,
    val connected: Boolean = false,
    /** The epoch of the K held; 0 without one. */
    val epoch: Long = 0,
    val problems: Set<WidgetSyncProblem> = emptySet(),
    val quota: WidgetQuota? = null,
    /** The last `mobile.widgets.quotaFull`: `storage`, `widgets` or `writes`. */
    val quotaFull: String? = null,
)

/** Runs [block] every [ms] until the returned function is called. */
fun interface WidgetTicker {
    fun every(ms: Long, block: () -> Unit): () -> Unit
}

/**
 * Not thread-safe: the caller feeds it the relay's events ([onEvent]) and
 * calls the rest from one thread.
 */
class WidgetSyncController(
    private val relay: WidgetRelay,
    private val ticker: WidgetTicker,
    private val onStatus: (WidgetSyncStatus) -> Unit = {},
    /** What the widgets show changed: redraw the home-screen widgets and the Agent widgets page. */
    private val onChanged: () -> Unit = {},
) {
    var sync: AgentWidgetSync? = null
        private set
    private var connected = relay.connected
    private var quota: WidgetQuota? = null
    private var quotaFull: String? = null
    private var stopTicking: (() -> Unit)? = null
    private var needsResync = false
    var status = WidgetSyncStatus()
        private set

    /** Runs [s] from now on, in place of one already running. */
    fun start(s: AgentWidgetSync) {
        drop()
        s.changed = onChanged
        sync = s
        needsResync = s.needsResync
        if (connected) begin()
        publish()
    }

    /** Signing out, deleting the account or unpairing: the sync stops and its K leaves memory. */
    fun stop() {
        drop()
        quota = null
        quotaFull = null
        publish()
    }

    private fun drop() {
        stopTicking?.invoke()
        stopTicking = null
        sync?.forgetKey()
        sync = null
    }

    /** A widget push: catch up now when connected (otherwise the next connection does). */
    fun syncNow() {
        if (connected) sync?.let { send(it.start()) }
    }

    /** Removes a widget on this phone and tells the account; sent now or on the next connection. */
    fun remove(id: String) {
        val f = sync?.remove(id) ?: return
        send(listOf(f))
    }

    fun tick() {
        val s = sync ?: return
        if (connected) send(s.tick())
        checkResync()
        publish()
    }

    fun onEvent(e: WidgetRelayEvent) {
        when (e) {
            is WidgetRelayEvent.Connection -> {
                connected = e.connected
                if (connected) {
                    begin()
                } else {
                    stopTicking?.invoke()
                    stopTicking = null
                }
            }
            is WidgetRelayEvent.Frame -> handle(e.frame)
        }
        checkResync()
        publish()
    }

    /** After `mobile.ready`: catch up, and tick while connected. */
    private fun begin() {
        val s = sync ?: return
        send(s.start())
        if (stopTicking == null) stopTicking = ticker.every(WIDGET_TICK_MS) { tick() }
    }

    private fun handle(f: JsonObject) {
        when ((f["type"] as? JsonPrimitive)?.content) {
            "mobile.widgets.quota" -> quota = widgetQuota(f) ?: quota
            "mobile.widgets.quotaFull" -> quotaFull = (f["which"] as? JsonPrimitive)?.takeIf { it.isString }?.content
            else -> sync?.let { send(it.handle(f)) }
        }
    }

    private fun send(frames: List<JsonObject>) {
        if (connected) frames.forEach(relay::send)
    }

    /** The resync notice turns on with time, not with a frame. */
    private fun checkResync() {
        val now = sync?.needsResync == true
        if (now != needsResync) {
            needsResync = now
            onChanged()
        }
    }

    private fun publish() {
        val s = sync
        val problems = buildSet {
            if (s?.noKeyFromAccount == true) add(WidgetSyncProblem.NoKeyFromAccount)
            if (s?.needsResync == true) add(WidgetSyncProblem.NeedsResync)
        }
        val next = WidgetSyncStatus(s != null, connected, s?.epoch ?: 0, problems, quota, quotaFull)
        if (next != status) {
            status = next
            onStatus(next)
        }
    }
}

private fun JsonElement?.count(): Long? = (this as? JsonPrimitive)?.takeIf { !it.isString }?.longOrNull?.takeIf { it >= 0 }

/** `{limits:{storageBytes, widgets, writesPerMinute}, used:{storageBytes, widgets}}`; null when a number is missing. */
fun widgetQuota(f: JsonObject): WidgetQuota? {
    val limits = f["limits"] as? JsonObject ?: return null
    val used = f["used"] as? JsonObject ?: return null
    return WidgetQuota(
        limits["storageBytes"].count() ?: return null,
        limits["widgets"].count() ?: return null,
        limits["writesPerMinute"].count() ?: return null,
        used["storageBytes"].count() ?: return null,
        used["widgets"].count() ?: return null,
    )
}
