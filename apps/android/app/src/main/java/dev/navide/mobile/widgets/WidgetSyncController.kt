package dev.navide.mobile.widgets

import dev.navide.mobile.crypto.newNonce
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.longOrNull
import kotlinx.serialization.json.put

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

/** Why the widgets cannot show the account's current content. The Agent widgets page shows [NoKeyFromAccount]. */
sealed interface WidgetSyncProblem {
    /** A paired computer holds no widget key for the account this phone is signed in to (none yet, or another account). */
    data object NoKeyFromAccount : WidgetSyncProblem

    /** A newer epoch was recorded 24 hours ago and its grant never came. */
    data object NeedsResync : WidgetSyncProblem

    /**
     * A rotation replaced the account signing key and every computer this phone
     * pinned left the account, so it cannot take the new key: it has to pair
     * with another computer. Not set yet (the frames are still a draft); debug
     * builds set it for screenshots.
     */
    data object NeedsAnotherComputer : WidgetSyncProblem

    /**
     * Signed out and back in to the same account: the relay refuses the widget
     * frames until a computer commits the next key rotation, then a paired
     * computer gives K again. The widgets keep their last content meanwhile.
     */
    data object WaitingForComputer : WidgetSyncProblem
}

data class WidgetSyncStatus(
    /** Signed in, paired, and the sync is running. */
    val running: Boolean = false,
    val connected: Boolean = false,
    /** The epoch of the K held; 0 without one. */
    val epoch: Long = 0,
    val problems: Set<WidgetSyncProblem> = emptySet(),
    val quota: WidgetQuota? = null,
    /**
     * Which `mobile.widgets.quotaFull` still hold (`storage`, `widgets` or
     * `writes`): each clears when a later `mobile.widgets.quota` shows more
     * room than when it came.
     */
    val quotaFull: Set<String> = emptySet(),
)

/** Runs [block] every [ms] until the returned function is called. */
fun interface WidgetTicker {
    fun every(ms: Long, block: () -> Unit): () -> Unit

    /** Runs [block] once, [ms] from now, unless the returned function is called first. */
    fun after(ms: Long, block: () -> Unit): () -> Unit {
        var stop: () -> Unit = {}
        stop = every(ms) {
            stop()
            block()
        }
        return { stop() }
    }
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
    /**
     * A widget frame got `signed_out` and so did `mobile.account.status`: this
     * phone is signed out. The caller signs out here, as for a 4401.
     */
    private val onSignedOut: () -> Unit = {},
) {
    var sync: AgentWidgetSync? = null
        private set
    private var connected = relay.connected
    private var quota: WidgetQuota? = null
    /** Each `which` still full, with the room left when it came (null: no quota known then). */
    private val quotaFull = mutableMapOf<String, Long?>()
    private var stopTicking: (() -> Unit)? = null
    private var needsResync = false

    /** The reqIds of the last widget frames sent, to tell their `signed_out` from an account frame's. */
    private val sentReqIds = LinkedHashSet<String>()

    /** The `mobile.account.status` sent after a widget frame got `signed_out`. */
    private var statusReqId: String? = null
    var status = WidgetSyncStatus()
        private set

    /** Runs [s] from now on, in place of one already running. */
    fun start(s: AgentWidgetSync) {
        drop()
        s.changed = onChanged
        sync = s
        needsResync = s.needsResync
        if (connected) begin()
        scheduleAsk()
        publish()
    }

    /** Debug builds only: see [AgentWidgetSync.debugNeedsAnotherComputer]. */
    fun debugNeedsAnotherComputer(on: Boolean) {
        sync?.debugNeedsAnotherComputer(on)
        publish()
    }

    /** Debug builds only: see [AgentWidgetSync.debugUnknownComputer]. */
    fun debugUnknownComputer(id: String?) {
        sync?.debugUnknownComputer(id)
        publish()
    }

    /** Signing out, deleting the account or unpairing: the sync stops and its K leaves memory. */
    fun stop() {
        drop()
        quota = null
        quotaFull.clear()
        publish()
    }

    private fun drop() {
        stopTicking?.invoke()
        stopTicking = null
        stopAskTimer?.invoke()
        stopAskTimer = null
        sync?.forgetKey()
        sync = null
        statusReqId = null
    }

    /** A widget push: catch up now when connected (otherwise the next connection does). */
    fun syncNow() {
        if (connected) sync?.let { send(it.start()) }
    }

    /** A computer of the account was paired: see [AgentWidgetSync.requestReset]; sent now or on the next connection. */
    fun resetSync() {
        val frames = sync?.requestReset() ?: return
        send(frames)
    }

    /** Computers paired again: see [AgentWidgetSync.readmit]. */
    fun repaired(deviceIds: Set<String>) {
        sync?.readmit(deviceIds)
    }

    /** Removes a widget on this phone and tells the account; sent now or on the next connection. */
    fun remove(id: String) {
        val f = sync?.remove(id) ?: return
        send(listOf(f))
    }

    fun tick() {
        val s = sync ?: return
        if (connected) send(s.tick())
        scheduleAsk()
        checkResync()
        publish()
    }

    /** The one-shot timer that ends the wait on the pinned computers at exactly 60 seconds connected; none while offline. */
    private var stopAskTimer: (() -> Unit)? = null

    private fun scheduleAsk() {
        stopAskTimer?.invoke()
        stopAskTimer = null
        val due = (if (connected) sync?.askPinnedDueIn() else null) ?: return
        stopAskTimer = ticker.after(due) {
            stopAskTimer = null
            val s = sync ?: return@after
            if (s.askPinnedExpired()) {
                send(s.drain())
                publish()
            }
        }
    }

    fun onEvent(e: WidgetRelayEvent) {
        when (e) {
            is WidgetRelayEvent.Connection -> {
                connected = e.connected
                if (connected) {
                    begin()
                } else {
                    sync?.disconnected()
                    stopTicking?.invoke()
                    stopTicking = null
                    sentReqIds.clear()
                    statusReqId = null
                }
            }
            is WidgetRelayEvent.Frame -> handle(e.frame)
        }
        scheduleAsk()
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
        val reqId = (f["reqId"] as? JsonPrimitive)?.takeIf { it.isString }?.content
        if (reqId != null && reqId == statusReqId) return answered(f)
        when ((f["type"] as? JsonPrimitive)?.content) {
            "mobile.widgets.quota" -> widgetQuota(f)?.let(::quotaChanged)
            "mobile.widgets.quotaFull" -> (f["which"] as? JsonPrimitive)?.takeIf { it.isString }?.content?.let { quotaFull[it] = if (it == "widgets") 0 else quota?.room(it) }
            else -> sync?.let {
                send(it.handle(f))
                if (f.isSignedOut() && reqId != null && reqId in sentReqIds) checkAccount()
            }
        }
    }

    /** A full warning clears once the quota shows more room than when it came (something removed, or the limit raised). */
    private fun quotaChanged(q: WidgetQuota) {
        quota = q
        for ((which, before) in quotaFull.toMap()) {
            val room = q.room(which)
            when {
                room == null || (before != null && room > before) -> quotaFull.remove(which)
                before == null -> quotaFull[which] = room
            }
        }
    }

    /** A widget frame got `signed_out`: ask the account frames whether this phone is still signed in. */
    private fun checkAccount() {
        // Asked again while waiting too: the account may have been signed out meanwhile.
        if (statusReqId != null || !connected) return
        val reqId = newNonce()
        statusReqId = reqId
        relay.send(
            buildJsonObject {
                put("type", "mobile.account.status")
                put("reqId", reqId)
            },
        )
    }

    /** The answer to [checkAccount]: signed in, so wait for the rotation; signed out, so sign out here. */
    private fun answered(f: JsonObject) {
        statusReqId = null
        when {
            (f["type"] as? JsonPrimitive)?.content == "mobile.account" -> sync?.waitForComputer()
            f.isSignedOut() -> onSignedOut()
        }
    }

    private fun JsonObject.isSignedOut(): Boolean =
        (this["type"] as? JsonPrimitive)?.content == "error" && (this["code"] as? JsonPrimitive)?.content == "signed_out"

    private fun send(frames: List<JsonObject>) {
        if (!connected) return
        for (f in frames) {
            (f["reqId"] as? JsonPrimitive)?.content?.let { id ->
                sentReqIds += id
                if (sentReqIds.size > SENT_REQ_IDS) sentReqIds.remove(sentReqIds.first())
            }
            relay.send(f)
        }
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
            if (s?.needsAnotherComputer == true) add(WidgetSyncProblem.NeedsAnotherComputer)
            if (s?.waitingForComputer == true) add(WidgetSyncProblem.WaitingForComputer)
        }
        val next = WidgetSyncStatus(s != null, connected, s?.epoch ?: 0, problems, quota, quotaFull.keys.toSet())
        if (next != status) {
            status = next
            onStatus(next)
        }
    }
}

/** How many widget frames' reqIds are remembered for telling their `signed_out` apart. */
private const val SENT_REQ_IDS = 64

private fun JsonElement?.count(): Long? = (this as? JsonPrimitive)?.takeIf { !it.isString }?.longOrNull?.takeIf { it >= 0 }

/** The room left for [which]; null for `writes`, which frees itself within a minute (so the next quota clears it). */
private fun WidgetQuota.room(which: String): Long? = when (which) {
    "widgets" -> widgets - usedWidgets
    "storage" -> storageBytes - usedStorageBytes
    else -> null
}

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
