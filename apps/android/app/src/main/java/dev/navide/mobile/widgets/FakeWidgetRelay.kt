package dev.navide.mobile.widgets

import dev.navide.mobile.crypto.fromBase64Url
import dev.navide.mobile.crypto.newNonce
import java.util.concurrent.CopyOnWriteArraySet
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.longOrNull
import kotlinx.serialization.json.put

/**
 * The relay's side of the widget frames, in memory (protocol.md "Agent widgets
 * → Frames"), for one phone of one account: the tests and the demo build use
 * it until the real relay serves widgets. The computer's side is reached
 * through the methods below the phone's frames ([publish], [beginRotation],
 * [commitRotation]…); it never opens anything, like the real relay.
 *
 * Events are delivered in order, never from inside another delivery: a frame
 * the phone sends while handling one is answered after it.
 */
class FakeWidgetRelay(private val now: () -> Long = System::currentTimeMillis) : WidgetRelay {
    data class Limits(val storageBytes: Long = 5_000_000, val widgets: Long = 10, val writesPerMinute: Long = 30)

    private class Stored(val envelope: JsonObject, val rev: Long, val cursor: Long)

    /** The latest envelope of each kind for one `wid`; a removal replaces the other two. */
    private class Slot(var def: Stored? = null, var data: Stored? = null, var removed: Stored? = null)

    private val listeners = CopyOnWriteArraySet<(WidgetRelayEvent) -> Unit>()
    private val outbox = ArrayDeque<WidgetRelayEvent>()
    private var delivering = false

    override var connected = false
        private set

    /** The phone is signed in to Navide Cloud; otherwise every widget frame gets `signed_out`. */
    var signedIn = true

    /** Account tokens this relay issued; one in `mobile.hello` signs the session in. */
    private val accountTokens = mutableSetOf<String>()

    /** At most this many envelopes and values per `mobile.widgets`, the rest follow with `more`; null for one answer. */
    var pageSize: Int? = null

    /** Page cursors handed out with `more:true`, and whether they continue a reset. */
    private val continuations = mutableMapOf<Long, Boolean>()

    /** The paired computer is connected; otherwise a key request gets `desktop_offline`. */
    var computerOnline = true

    /** The paired computer's answer to `mobile.widgetKey.request`: a grant, or null for `not_found`. */
    var keyAnswer: (JsonObject) -> JsonObject? = { null }

    /** Every frame the phone sent while connected, in order. */
    val received = mutableListOf<JsonObject>()

    /** Widget pushes sent while the phone was not connected (at most one a minute). */
    var pushes = 0
        private set
    private var lastPushAt: Long? = null

    /** How many of the next `mobile.widgets.changed` get lost on the way. */
    var loseChanged = 0

    /** Errors to answer the next phone frames of a type with (for `unavailable`), by type. */
    private val failNext = mutableMapOf<String, ArrayDeque<String>>()

    var limits = Limits()
        private set

    /** The account's epoch. */
    var ke = 1L
        private set
    var cursor = 0L
        private set

    /** A phone syncing from below this cursor gets `reset:true` and everything. */
    private var floor = 0L
    private val slots = LinkedHashMap<String, Slot>()
    private val values = LinkedHashMap<String, Stored>()
    private var dataKey: JsonObject? = null
    private var dataKeyAt = 0L
    private var notice: JsonObject? = null
    var rotating = false
        private set

    /** Grants a rotation left for this phone, by epoch. */
    private val grants = mutableMapOf<Long, JsonObject>()

    /** Sent after every `mobile.ready` until the phone syncs again from scratch. */
    private var pendingGrant: JsonObject? = null
    private val writes = ArrayDeque<Long>()
    private val quotaFullSentAt = mutableMapOf<String, Long>()

    override fun subscribe(listener: (WidgetRelayEvent) -> Unit): () -> Unit {
        listeners += listener
        return { listeners -= listener }
    }

    private fun emit(e: WidgetRelayEvent) {
        outbox.addLast(e)
        if (delivering) return
        delivering = true
        try {
            while (true) {
                val next = outbox.removeFirstOrNull() ?: break
                listeners.forEach { it(next) }
            }
        } finally {
            delivering = false
        }
    }

    private fun toPhone(f: JsonObject) {
        if (connected) emit(WidgetRelayEvent.Frame(f))
    }

    /** An account token, as `mobile.account.login` would give one. */
    fun issueAccountToken(): String = newNonce().also(accountTokens::add)

    /**
     * `mobile.hello` answered by `mobile.ready`, with the [accountToken] the
     * phone kept from signing in (none: as signed in as before). Then the quota,
     * then a grant still waiting for this phone.
     */
    fun connect(accountToken: String? = null) {
        if (connected) return
        if (accountToken != null) signedIn = accountToken in accountTokens
        connected = true
        emit(WidgetRelayEvent.Connection(true))
        if (!signedIn) return
        toPhone(quotaFrame())
        pendingGrant?.let(::toPhone)
    }

    fun disconnect() {
        if (!connected) return
        connected = false
        outbox.clear()
        emit(WidgetRelayEvent.Connection(false))
    }

    /** The next phone frame of [type] is answered with `{type:"error", code}`. */
    fun failNext(type: String, code: String) {
        failNext.getOrPut(type) { ArrayDeque() }.addLast(code)
    }

    // The phone's frames.

    override fun send(frame: JsonObject) {
        if (!connected) return
        received += frame
        val type = frame.str("type") ?: return
        val reqId = frame.str("reqId")
        if (reqId == null || reqId.length > 64) return
        if (!signedIn) return toPhone(error("signed_out", reqId))
        failNext[type]?.removeFirstOrNull()?.let { return toPhone(error(it, reqId)) }
        when (type) {
            "mobile.widgets.sync" -> sync(frame, reqId)
            "mobile.widget.remove" -> remove(frame, reqId)
            "mobile.widgetKey.fetch" -> {
                val grant = frame.num("ke")?.let(grants::get)
                toPhone(grant ?: error("not_found", reqId))
            }
            "mobile.widgetKey.request" -> when {
                !computerOnline -> toPhone(error("desktop_offline", reqId))
                else -> toPhone(keyAnswer(frame) ?: error("not_found", reqId))
            }
            else -> toPhone(error("bad_request", reqId))
        }
    }

    private fun sync(frame: JsonObject, reqId: String) {
        val from = frame.num("cursor") ?: return toPhone(error("bad_request", reqId))
        val asked = (frame["reset"] as? JsonPrimitive)?.booleanOrNull == true
        val continued = if (asked) null else continuations.remove(from)
        val everything = asked || (continued == null && from < floor)
        if (asked) pendingGrant = null
        val after = if (everything) -1 else from
        val items = (slots.values.flatMap { listOfNotNull(it.def, it.data, it.removed) }.map { it to true } + values.values.map { it to false })
            .filter { it.first.cursor > after }.sortedBy { it.first.cursor }
        // A page never splits the items of one cursor, so the next page can start after it.
        val size = pageSize
        val page = if (size == null || items.size <= size) items else items.filter { it.first.cursor <= items[size - 1].first.cursor }
        val more = page.size < items.size
        val pageCursor = if (more) page.last().first.cursor else cursor
        if (more) continuations[pageCursor] = everything || continued == true
        toPhone(
            buildJsonObject {
                put("type", "mobile.widgets")
                put("reqId", reqId)
                put("cursor", pageCursor)
                put("envelopes", JsonArray(page.filter { it.second }.map { it.first.envelope }))
                put("values", JsonArray(page.filter { !it.second }.map { it.first.envelope }))
                dataKey?.takeIf { everything || dataKeyAt > from }?.let { put("dataKey", it) }
                notice?.let { put("dataKeyNotice", it) }
                if (everything) put("reset", true)
                if (more) put("more", true)
            },
        )
    }

    /** A removal always goes through, quota or not; only `rotating` and an older epoch refuse it. */
    private fun remove(frame: JsonObject, reqId: String) {
        val e = frame["envelope"] as? JsonObject
        val wid = e?.str("wid")
        val eke = e?.num("ke")
        val rev = e?.num("rev")
        if (e == null || wid == null || eke == null || rev == null || e.str("kind") != "removed" || e.str("nonce") == null || e.str("ct") == null) {
            return toPhone(error("bad_request", reqId))
        }
        if (eke < ke) return toPhone(staleKey(reqId))
        if (rotating) return toPhone(error("rotating", reqId))
        if (eke > ke) return toPhone(error("bad_request", reqId))
        val slot = slots.getOrPut(wid) { Slot() }
        if (rev > (slot.removed?.rev ?: -1)) {
            cursor += 1
            slot.removed = Stored(e, rev, cursor)
            slot.def = null
            slot.data = null
            toPhone(quotaFrame())
        }
        // Stored: only now is the removal accepted. The account's other phones would get it as a change.
        toPhone(
            buildJsonObject {
                put("type", "mobile.widget.remove.accepted")
                put("reqId", reqId)
                put("wid", wid)
            },
        )
    }

    // The computer's side, answered in its own format.

    /** epoch 1's keys, as `widget.keys.put` creates them. */
    fun putKeys(dataKey: JsonObject, dataKeyNotice: JsonObject) {
        cursor += 1
        this.dataKey = dataKey
        dataKeyAt = cursor
        notice = dataKeyNotice
    }

    /** `widget.put`: `{type:"widget.put.result", reqId, cursor}` or `{ok:false, reqId, error:{code, message, details}}`. */
    fun publish(envelope: JsonObject, reqId: String = "put-${cursor + 1}"): JsonObject {
        val wid = envelope.str("wid") ?: return refusal(reqId, "BAD_REQUEST")
        val kind = envelope.str("kind") ?: return refusal(reqId, "BAD_REQUEST")
        val eke = envelope.num("ke") ?: return refusal(reqId, "BAD_REQUEST")
        val rev = envelope.num("rev") ?: return refusal(reqId, "BAD_REQUEST")
        if (eke < ke) return refusal(reqId, "STALE_KEY", buildJsonObject { put("ke", ke); notice?.let { put("notice", it) } })
        if (rotating) return refusal(reqId, "ROTATING")
        val slot = slots[wid]
        val held = when (kind) {
            "def" -> slot?.def
            "data" -> slot?.data
            else -> slot?.removed
        }
        if (held != null && rev <= held.rev) return putResult(reqId)
        if (kind != "removed") quotaRefusal(wid, kind, envelope)?.let { return refusal(reqId, "QUOTA_FULL", buildJsonObject { put("which", it) }) }
        cursor += 1
        writes.addLast(now())
        val stored = Stored(envelope, rev, cursor)
        val s = slots.getOrPut(wid) { Slot() }
        when (kind) {
            "def" -> s.def = stored
            "data" -> s.data = stored
            else -> {
                s.removed = stored
                s.def = null
                s.data = null
            }
        }
        changed(listOf(envelope), emptyList())
        return putResult(reqId)
    }

    /** `widget.kv.put`, or a writer's value over HTTPS. */
    fun publishValue(value: JsonObject) {
        val kid = value.str("kid") ?: return
        val rev = value.num("rev") ?: return
        if ((values[kid]?.rev ?: -1) >= rev) return
        cursor += 1
        values[kid] = Stored(value, rev, cursor)
        changed(emptyList(), listOf(value))
    }

    /** Sends the change to the phone, or pushes it when the phone is not connected. */
    private fun changed(envelopes: List<JsonObject>, values: List<JsonObject>) {
        if (!signedIn) return
        if (!connected) return push()
        if (loseChanged > 0) {
            loseChanged -= 1
        } else {
            toPhone(
                buildJsonObject {
                    put("type", "mobile.widgets.changed")
                    put("cursor", cursor)
                    put("envelopes", JsonArray(envelopes))
                    put("values", JsonArray(values))
                },
            )
        }
        toPhone(quotaFrame())
    }

    private fun push() {
        val last = lastPushAt
        if (last != null && now() - last < 60_000) return
        lastPushAt = now()
        pushes += 1
    }

    /** The server raised (or set) the account's quota. */
    fun setLimits(limits: Limits) {
        this.limits = limits
        toPhone(quotaFrame())
    }

    /** The relay no longer holds removals from before now (kept 30 days): older cursors get a reset. */
    fun expireRemovals() {
        for ((wid, s) in slots.entries.toList()) {
            s.removed = null
            if (s.def == null && s.data == null) slots.remove(wid)
        }
        floor = cursor
    }

    /** `widget.rotate.begin` granted: writes for the old epoch get `rotating`. */
    fun beginRotation() {
        rotating = true
    }

    /** The lock lapsed without a commit. */
    fun abandonRotation() {
        rotating = false
    }

    /**
     * `widget.rotate.commit`: every envelope and value replaced by the new
     * epoch's, the blobs stored, [grant] kept for this phone (null: it was left
     * out) and sent at once when it is connected.
     */
    fun commitRotation(ke: Long, envelopes: List<JsonObject>, values: List<JsonObject>, dataKey: JsonObject, dataKeyNotice: JsonObject, grant: JsonObject?) {
        rotating = false
        this.ke = ke
        cursor += 1
        slots.clear()
        this.values.clear()
        for (e in envelopes) {
            val wid = e.str("wid") ?: continue
            val rev = e.num("rev") ?: continue
            val s = slots.getOrPut(wid) { Slot() }
            if (e.str("kind") == "def") s.def = Stored(e, rev, cursor) else s.data = Stored(e, rev, cursor)
        }
        for (v in values) {
            val kid = v.str("kid") ?: continue
            this.values[kid] = Stored(v, v.num("rev") ?: continue, cursor)
        }
        this.dataKey = dataKey
        dataKeyAt = cursor
        notice = dataKeyNotice
        floor = cursor
        if (grant != null) grants[ke] = grant
        pendingGrant = grant
        if (grant == null) return
        if (connected) toPhone(grant) else push()
    }

    /** What the account uses: every widget's latest `def` and `data` and every value, as ciphertext bytes. */
    private fun used(): Pair<Long, Long> {
        val live = slots.values.filter { it.def != null }
        val bytes = slots.values.flatMap { listOfNotNull(it.def, it.data) }.sumOf { ctBytes(it.envelope) } + values.values.sumOf { ctBytes(it.envelope) }
        return bytes to live.size.toLong()
    }

    private fun ctBytes(o: JsonObject): Long = o.str("ct")?.let { runCatching { fromBase64Url(it).size.toLong() }.getOrNull() } ?: 0

    private fun quotaRefusal(wid: String, kind: String, envelope: JsonObject): String? {
        val t = now()
        while (writes.isNotEmpty() && t - writes.first() >= 60_000) writes.removeFirst()
        val (bytes, count) = used()
        val slot = slots[wid]
        val replaced = (if (kind == "def") slot?.def else slot?.data)?.let { ctBytes(it.envelope) } ?: 0
        val which = when {
            writes.size >= limits.writesPerMinute -> "writes"
            kind == "def" && slot?.def == null && count >= limits.widgets -> "widgets"
            bytes - replaced + ctBytes(envelope) > limits.storageBytes -> "storage"
            else -> return null
        }
        // Told to the phones, at most once a day per kind.
        val last = quotaFullSentAt[which]
        if (last == null || t - last >= 24L * 60 * 60 * 1000) {
            quotaFullSentAt[which] = t
            if (connected) {
                toPhone(buildJsonObject { put("type", "mobile.widgets.quotaFull"); put("which", which) })
            } else if (signedIn) {
                push()
            }
        }
        return which
    }

    private fun quotaFrame(): JsonObject {
        val (bytes, count) = used()
        return buildJsonObject {
            put("type", "mobile.widgets.quota")
            put(
                "limits",
                buildJsonObject {
                    put("storageBytes", limits.storageBytes)
                    put("widgets", limits.widgets)
                    put("writesPerMinute", limits.writesPerMinute)
                },
            )
            put(
                "used",
                buildJsonObject {
                    put("storageBytes", bytes)
                    put("widgets", count)
                },
            )
        }
    }

    private fun putResult(reqId: String) = buildJsonObject {
        put("type", "widget.put.result")
        put("reqId", reqId)
        put("cursor", cursor)
    }

    private fun refusal(reqId: String, code: String, details: JsonObject = JsonObject(emptyMap())) = buildJsonObject {
        put("ok", false)
        put("reqId", reqId)
        put(
            "error",
            buildJsonObject {
                put("code", code)
                put("message", code)
                put("details", details)
            },
        )
    }

    /** The phone's form: `{type:"error", code, reqId}`. */
    private fun error(code: String, reqId: String) = buildJsonObject {
        put("type", "error")
        put("code", code)
        put("reqId", reqId)
    }

    /** `{type:"error", code:"stale_key", reqId, ke, dataKeyNotice}`. */
    private fun staleKey(reqId: String) = buildJsonObject {
        put("type", "error")
        put("code", "stale_key")
        put("reqId", reqId)
        put("ke", ke)
        notice?.let { put("dataKeyNotice", it) }
    }
}

private fun JsonObject.str(key: String): String? = (this[key] as? JsonPrimitive)?.takeIf { it.isString }?.content
private fun JsonObject.num(key: String): Long? = (this[key] as? JsonPrimitive)?.takeIf { !it.isString }?.longOrNull
