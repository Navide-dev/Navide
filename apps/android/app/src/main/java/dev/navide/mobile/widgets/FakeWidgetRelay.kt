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

    /**
     * The phone signed out (`mobile.account.logout`) and no rotation has been
     * committed since: signed in again, its widget frames still get
     * `signed_out`, and a rotation leaves it out (no grant).
     */
    var leaving = false
        private set

    private class Account(val memberId: String, val password: String, val displayName: String)

    /** The accounts, by email; [register] adds one. */
    private val accounts = mutableMapOf<String, Account>()

    /** Account tokens this relay issued and has not ended, with their account's email. */
    private val accountTokens = mutableMapOf<String, String>()

    /** The token the session is signed in with, when it came from a sign-in or `mobile.hello`. */
    private var sessionToken: String? = null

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
    fun issueAccountToken(email: String = "a@example.test"): String = newNonce().also { accountTokens[it] = email }

    /** An account the phone can sign in to, as `auth.register` makes one on a computer. */
    fun register(email: String, password: String, displayName: String = email.substringBefore('@')) {
        accounts[email] = Account("m_" + newNonce(), password, displayName)
    }

    /** Ends [token] elsewhere (another device, the server). */
    fun revokeToken(token: String) {
        accountTokens.remove(token)
    }

    /** Whether [token] still signs a session in (not logged out, account not deleted). */
    fun tokenValid(token: String): Boolean = token in accountTokens

    /**
     * `mobile.hello` answered by `mobile.ready`, with the [accountToken] the
     * phone kept from signing in: `signedIn` says whether it still works (a bad
     * one does not refuse the phone). Without one the session stays as
     * [signedIn] is set (for tests that do not sign in). Then the quota, then
     * a grant still waiting for this phone.
     */
    fun connect(accountToken: String? = null) {
        if (connected) return
        paired = true
        if (accountToken != null) {
            signedIn = accountToken in accountTokens
            sessionToken = accountToken.takeIf { signedIn }
        }
        connected = true
        emit(WidgetRelayEvent.Connection(true, if (accountToken != null) signedIn else null))
        if (!signedIn) return
        toPhone(quotaFrame())
        if (!leaving) pendingGrant?.let(::toPhone)
    }

    /** Whether the session said hello with a pairing; a session without one carries account frames only. */
    var paired = true
        private set

    /** Emails `auth.login` was asked for, in order. */
    val authLogins = mutableListOf<String>()

    /**
     * `auth.login` on a connection of its own, before any hello: the
     * `auth.login.result` envelope, `AUTH_REJECTED` or `RATE_LIMITED` (see
     * [failNext] with "auth.login").
     */
    fun authLogin(email: String, password: String, id: String = newNonce()): JsonObject {
        authLogins += email
        val a = accounts[email]
        val code = failNext["auth.login"]?.removeFirstOrNull()?.uppercase() ?: if (a == null || a.password != password) "AUTH_REJECTED" else null
        return buildJsonObject {
            put("type", "auth.login.result")
            put("id", id)
            put("ok", code == null)
            if (code != null) {
                put("error", buildJsonObject { put("code", code); put("message", code) })
            } else {
                val token = issueAccountToken(email)
                put(
                    "payload",
                    buildJsonObject {
                        put("memberId", a!!.memberId)
                        put("displayName", a.displayName)
                        put("email", email)
                        put("token", token)
                        put("tokenId", "t_" + token.take(6))
                        put("emailVerified", false)
                    },
                )
            }
        }
    }

    /**
     * `mobile.hello {accountToken}` from a phone that is not paired:
     * `mobile.ready {signedIn:true, paired:false}`, or a close with 4401 (seen
     * as a [WidgetRelayEvent.Connection] not connected, `signedIn` false) when
     * the token does not work.
     */
    fun connectUnpaired(accountToken: String) {
        if (connected) return
        if (accountToken !in accountTokens) {
            emit(WidgetRelayEvent.Connection(false, signedIn = false))
            return
        }
        paired = false
        signedIn = true
        sessionToken = accountToken
        connected = true
        emit(WidgetRelayEvent.Connection(true, signedIn = true))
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
        failNext[type]?.removeFirstOrNull()?.let { return toPhone(error(it, reqId)) }
        if (type.startsWith("mobile.account.")) return account(type, frame, reqId)
        // Without a pairing the session carries account frames only: pair on a new connection.
        if (!paired) return toPhone(error(if (type.startsWith("mobile.pair")) "unsupported" else "not_found", reqId))
        if (!signedIn || leaving) return toPhone(error("signed_out", reqId))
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

    /** `mobile.account.*`: login binds the session at once, the others need it signed in. */
    private fun account(type: String, frame: JsonObject, reqId: String) {
        val email = sessionToken?.let(accountTokens::get)
        when (type) {
            "mobile.account.login" -> {
                val e = frame.str("email")
                val password = frame.str("password")
                if (e == null || password == null) return toPhone(error("bad_request", reqId))
                val a = accounts[e]
                if (a == null || a.password != password) return toPhone(error("auth_rejected", reqId))
                // Signed in to another account before: that token is ended first.
                sessionToken?.let(accountTokens::remove)
                val token = issueAccountToken(e)
                sessionToken = token
                signedIn = true
                toPhone(accountFrame(reqId, e, a, token))
                toPhone(quotaFrame())
            }
            "mobile.account.status" -> {
                val a = email?.let(accounts::get) ?: return toPhone(error("signed_out", reqId))
                toPhone(accountFrame(reqId, email, a, null))
            }
            "mobile.account.logout" -> {
                if (email == null) return toPhone(error("signed_out", reqId))
                endSession()
                // A sign-out starts a rotation; the phone gets widgets again only after its commit.
                leaving = true
                toPhone(buildJsonObject { put("type", "mobile.account.loggedOut"); put("reqId", reqId) })
            }
            "mobile.account.delete" -> {
                val a = email?.let(accounts::get) ?: return toPhone(error("signed_out", reqId))
                if (frame.str("password") != a.password) return toPhone(error("auth_rejected", reqId))
                accounts.remove(email)
                accountTokens.values.removeAll { it == email }
                endSession()
                // The account's widget data goes with it.
                slots.clear()
                values.clear()
                toPhone(buildJsonObject { put("type", "mobile.account.deleted"); put("reqId", reqId) })
            }
            else -> toPhone(error("bad_request", reqId))
        }
    }

    private fun endSession() {
        sessionToken?.let(accountTokens::remove)
        sessionToken = null
        signedIn = false
    }

    private fun accountFrame(reqId: String, email: String, a: Account, token: String?) = buildJsonObject {
        put("type", "mobile.account")
        put("reqId", reqId)
        put("memberId", a.memberId)
        put("email", email)
        put("displayName", a.displayName)
        put("emailVerified", false)
        if (token != null) {
            put("token", token)
            put("tokenId", "t_" + token.take(6))
        }
    }

    private fun sync(frame: JsonObject, reqId: String) {
        val from = frame.num("cursor") ?: return toPhone(error("bad_request", reqId))
        val asked = (frame["reset"] as? JsonPrimitive)?.booleanOrNull == true
        val continued = if (asked) null else continuations.remove(from)
        val everything = asked || (continued == null && (from < floor || from > cursor))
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
        val ct = e?.str("ct")
        val nonce = e?.str("nonce")
        // Exactly the six fields; a removal's body is {} so its ct stays small.
        if (e == null || e.keys != ENVELOPE_FIELDS || wid?.length != 43 || nonce?.length != 16 || eke == null || rev == null ||
            e.str("kind") != "removed" || ct == null || ctBytes(e) > REMOVAL_CT_MAX
        ) {
            return toPhone(error("bad_request", reqId))
        }
        if (eke < ke) return toPhone(staleKey(reqId))
        if (rotating) return toPhone(error("rotating", reqId))
        if (eke > ke) return toPhone(error("bad_request", reqId))
        // A wid the store does not hold is accepted, and nothing is kept.
        val slot = slots[wid]
        if (slot != null && rev > (slot.removed?.rev ?: -1)) {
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
        if (!signedIn || leaving) return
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
     * out) and sent at once when it is connected. A leaving phone is left out,
     * and no longer leaving: it asks a paired computer for K again.
     */
    fun commitRotation(ke: Long, envelopes: List<JsonObject>, values: List<JsonObject>, dataKey: JsonObject, dataKeyNotice: JsonObject, grant: JsonObject?) {
        require(grant == null || !leaving) { "no grant for a leaving phone" }
        leaving = false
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

private val ENVELOPE_FIELDS = setOf("wid", "ke", "kind", "rev", "nonce", "ct")
private const val REMOVAL_CT_MAX = 4096

private fun JsonObject.str(key: String): String? = (this[key] as? JsonPrimitive)?.takeIf { it.isString }?.content
private fun JsonObject.num(key: String): Long? = (this[key] as? JsonPrimitive)?.takeIf { !it.isString }?.longOrNull
