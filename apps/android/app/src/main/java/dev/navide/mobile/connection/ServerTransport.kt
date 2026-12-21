package dev.navide.mobile.connection

import dev.navide.mobile.crypto.newNonce
import dev.navide.mobile.dispatch.AnswerFields
import dev.navide.mobile.dispatch.DispatchFields
import dev.navide.mobile.dispatch.answerMessage
import dev.navide.mobile.dispatch.dispatchMessage
import dev.navide.mobile.e2e.E2eIncoming
import dev.navide.mobile.e2e.E2eKind
import dev.navide.mobile.e2e.E2eOpenResult
import dev.navide.mobile.e2e.E2ePin
import dev.navide.mobile.e2e.E2eRead
import dev.navide.mobile.e2e.E2eReceiver
import dev.navide.mobile.e2e.PhoneE2e
import dev.navide.mobile.e2e.acceptDesktopEncKey
import dev.navide.mobile.e2e.openIncoming
import dev.navide.mobile.e2e.sealedAnswerFrame
import dev.navide.mobile.e2e.sealedDispatchFrame
import dev.navide.mobile.identity.Credential
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.model.AnswerState
import dev.navide.mobile.model.DesktopRoster
import dev.navide.mobile.model.str
import dev.navide.mobile.pairing.PairOffer
import dev.navide.mobile.pairing.checkApproval
import dev.navide.mobile.pairing.codeHash
import dev.navide.mobile.pairing.codeProof
import dev.navide.mobile.pairing.pairingCode
import dev.navide.mobile.settings.ConfirmAnswerFields
import dev.navide.mobile.settings.SettingsActionFields
import dev.navide.mobile.settings.SettingsSetFields
import dev.navide.mobile.settings.confirmAnswerMessage
import dev.navide.mobile.settings.settingsActionMessage
import dev.navide.mobile.settings.settingsSetMessage
import dev.navide.mobile.unpair.PendingUnpair
import dev.navide.mobile.unpair.UnpairOutcome
import dev.navide.mobile.unpair.UnpairReply
import dev.navide.mobile.widgets.WidgetRelay
import dev.navide.mobile.widgets.WidgetRelayEvent
import java.util.concurrent.CopyOnWriteArraySet
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledFuture
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener

/**
 * Heartbeat interval. It has to stay well under the idle timeout of the load
 * balancer in front of the server, or a quiet connection is cut silently.
 */
private const val HEARTBEAT_MS = 20_000L

/** No frame at all for this long means the socket is dead even if open. */
private const val STALE_MS = 50_000L

/** Close code the server uses after this phone was removed on a desktop. */
private const val CLOSE_REVOKED = 4401

/** After e2e_stale_key, how long a resend waits for the computer's new key before the result stands. */
private const val STALE_KEY_WAIT_MS = 60_000L

/** How long a sent dispatch or answer waits for its result before it reads as unknown. */
private const val RESULT_TIMEOUT_MS = 60_000L

/** Ids of opened prompts and replies remembered against unreadable copies. */
private const val OPENED_KEEP = 1024

/** Sealed messages kept for one resend after e2e_stale_key. */
private const val RESEND_KEEP = 256

private const val STALE_KEY = "e2e_stale_key"

/** A sealed send that cannot go: the pinned computer's key is missing, or the stale-key resend was given up. */
const val E2E_UNAVAILABLE = "e2e_unavailable"

/** A send refused because the pinned computer's key changed outside a signed rotation: pair again. */
const val E2E_KEY_CHANGED = "e2e_key_changed"

/** Back in the foreground, the connections reopen this far apart, so they do not all say hello at once. */
private const val RESUME_STAGGER_MS = 300L

/**
 * The real connection: one WebSocket to the Navide server per pairing
 * credential, each bound to one computer, all open at once; or, while not
 * paired, one for the account frames only. All state lives on one thread
 * ([exec]); socket callbacks from a socket that is no longer current are
 * ignored.
 */
class ServerTransport(
    private val url: String,
    dev: Boolean,
    /** Opens a socket; tests pass their own. */
    private val connector: ((Request, WebSocketListener) -> WebSocket)? = null,
) : Transport {
    init {
        require(isAllowedServerUrl(url, dev)) { "the Navide server address must use wss://" }
    }

    private val client = OkHttpClient.Builder().readTimeout(0, TimeUnit.MILLISECONDS).build()
    private val exec = Executors.newSingleThreadScheduledExecutor { r -> Thread(r, "navide-transport").apply { isDaemon = true } }
    private val emitter = Emitter()

    private fun newSocket(listener: WebSocketListener): WebSocket {
        val request = Request.Builder().url(url).build()
        return connector?.invoke(request, listener) ?: client.newWebSocket(request, listener)
    }

    /** One connection: a pairing credential's, or, with [accountOnly] and no [credential], the account's own. */
    private class Session(val credential: Credential?, val accountOnly: String? = null) {
        var socket: WebSocket? = null
        var socketOpen = false
        var attempt = 0
        var retry: ScheduledFuture<*>? = null
        var heartbeat: ScheduledFuture<*>? = null
        var lastFrameAt = 0L
        var state = ConnectionState.Offline

        /** The last roster this connection had; null before its first. */
        var roster: List<DesktopRoster>? = null

        /** The last `sameAccount` seen for this credential; null while not known. */
        var sameAccount: Boolean? = null

        /** The computer's verified E2E key (1.4), read from the store on first use. */
        var pin: E2ePin? = null
        var pinLoaded = false

        /** The last roster listed the computer without an E2E key: a pinned one then gets nothing (never plaintext). */
        var e2eMissing = false

        /** The last roster's E2E key for the pinned computer was neither the pin nor a rotation signed from it. */
        var keyChanged = false
        val phoneId: String? get() = credential?.phoneId
    }

    /** By phoneId, in pairing order. */
    private val sessions = LinkedHashMap<String, Session>()

    /** The session of a phone that is not paired (`mobile.hello {accountToken}`). */
    private var account: Session? = null

    /** The phoneId whose connection sends `accountToken` and carries the widget and account frames. */
    private var carrier: String? = null

    /** The account token the `sameAccount` values were seen with. */
    private var sameAccountToken: String? = null
    private var aggregate = ConnectionState.Offline

    /** Which connection each reply came on, until it is acknowledged. */
    private val replyOn = HashMap<String, String>()

    @Volatile
    private var anyPaired = false

    /** The last `mobile.push.register`, sent again after every `mobile.ready`. */
    private var pushFrame: JsonObject? = null

    /** Paired: there is at least one credential. */
    val paired: Boolean get() = anyPaired
    private var locale = ""

    override fun subscribe(listener: (TransportEvent) -> Unit): () -> Unit = emitter.subscribe(listener)

    /** The Navide Cloud token `mobile.hello` carries, read at every connection. */
    @Volatile
    var accountToken: () -> String? = { null }

    /** The E2E key, pins and texts; set by the app only, so widget work neither registers nor seals. */
    @Volatile
    var e2e: PhoneE2e? = null

    /**
     * A sealed dispatch or answer, kept for one resend with the same msgKey
     * (answer: promptId) after e2e_stale_key (2.6). [waiting] while the resend
     * waits for the computer's next roster.
     */
    /** [resend] holds the message in the clear: dropped once it has been used. */
    private class Sealed(val phoneId: String, val pinKey: String, var resend: ((Session) -> Unit)?, val staleResult: TransportEvent) {
        var resent = false
        var waiting: ScheduledFuture<*>? = null
    }

    /** By "d:" + msgKey or "a:" + promptId; an entry goes as soon as its outcome is known. */
    private val sealedSent = object : LinkedHashMap<String, Sealed>() {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, Sealed>): Boolean {
            if (size <= RESEND_KEEP) return false
            // Pushed out while waiting for a new key: its result stands now instead of never.
            eldest.value.waiting?.let {
                it.cancel(false)
                emitter.emit(eldest.value.staleResult)
            }
            return true
        }
    }

    /** By "d:" + msgKey or "a:" + promptId: the result timeout of each message sent and still waiting. */
    private val resultTimers = HashMap<String, ScheduledFuture<*>>()

    /** How long a sent message waits for its result; tests shorten it. */
    internal var resultTimeoutMs = RESULT_TIMEOUT_MS

    /** Sealed or in the clear alike: no result within [resultTimeoutMs] and [key] reads as [unknown]. */
    private fun awaitResult(key: String, unknown: TransportEvent) {
        resultTimers.remove(key)?.cancel(false)
        resultTimers[key] = exec.schedule({
            if (resultTimers.remove(key) != null) {
                // The message in the clear, kept for a resend, goes now rather than when pushed out.
                sealedSent.remove(key)
                emitter.emit(unknown)
            }
        }, resultTimeoutMs, TimeUnit.MILLISECONDS)
    }

    private fun resultCame(key: String) {
        resultTimers.remove(key)?.cancel(false)
    }

    /** How long a resend waits for the computer's new key; tests shorten it. */
    internal var staleKeyWaitMs = STALE_KEY_WAIT_MS

    /** Prompts and replies opened here, so a later unreadable copy never replaces one. */
    private val opened = object : LinkedHashSet<String>() {
        override fun add(element: String): Boolean {
            val added = super.add(element)
            if (size > OPENED_KEEP) remove(first())
            return added
        }
    }

    private val widgetListeners = CopyOnWriteArraySet<(WidgetRelayEvent) -> Unit>()

    @Volatile
    private var widgetsReady = false

    /** The session the widget and account frames go on while [widgetsReady]. */
    private var widgetSession: Session? = null

    /** The widget and account frames, on the session that carries the account token. */
    val widgets: WidgetRelay = object : WidgetRelay {
        override val connected: Boolean get() = widgetsReady

        override fun send(frame: JsonObject) {
            exec.execute {
                val ws = widgetSession?.socket
                if (widgetsReady && ws != null) ws.send(frame.toString())
            }
        }

        override fun subscribe(listener: (WidgetRelayEvent) -> Unit): () -> Unit {
            widgetListeners += listener
            return { widgetListeners -= listener }
        }
    }

    private fun widgetEvent(e: WidgetRelayEvent) = widgetListeners.forEach { it(e) }

    /** What goes to the widget sync and the account: its own frames, and every error (matched by reqId). */
    private fun forWidgets(s: Session, f: JsonObject) {
        val type = f["type"].str() ?: return
        if (type == "mobile.ready") {
            // Not this account's computer: the token moves on (see noteSameAccount).
            if (s.credential != null && f.sameAccount() == false) return
            widgetsReady = true
            widgetSession = s
            widgetEvent(WidgetRelayEvent.Connection(true, (f["signedIn"] as? JsonPrimitive)?.booleanOrNull))
        } else if (type == "error" || type.startsWith("mobile.widget") || type.startsWith("mobile.account")) {
            widgetEvent(WidgetRelayEvent.Frame(f))
        }
    }

    override suspend fun pair(offer: PairOffer, keys: PhoneKeys, deviceName: String): PairSession {
        val phoneNonce = newNonce()
        val accepted = AtomicBoolean(false)
        val pending = CompletableDeferred<Unit>()
        val approved = CompletableDeferred<Credential>()
        fun fail(err: PairError) {
            pending.completeExceptionally(err)
            approved.completeExceptionally(err)
        }
        val ws = client.newWebSocket(
            Request.Builder().url(url).build(),
            object : WebSocketListener() {
                override fun onOpen(webSocket: WebSocket, response: Response) {
                    webSocket.send(
                        buildJsonObject {
                            put("type", "mobile.pair.redeem")
                            put("codeHash", codeHash(offer.code))
                            put("proof", codeProof(offer.code, keys.publicKey, phoneNonce))
                            put("desktopId", offer.desktopId)
                            put("phoneKey", keys.publicKey)
                            put("phoneNonce", phoneNonce)
                            put("deviceName", deviceName)
                        }.toString(),
                    )
                }

                override fun onMessage(webSocket: WebSocket, text: String) {
                    val f = parseFrame(text) ?: return
                    when (f["type"].str()) {
                        "mobile.pair.pending" -> {
                            accepted.set(true)
                            pending.complete(Unit)
                        }
                        "error" -> {
                            fail(PairError(pairErrorCode(f["code"].str(), accepted.get())))
                            webSocket.close(1000, null)
                        }
                        "mobile.pair.rejected" -> {
                            fail(PairError(pairRejectedCode(f["reason"].str())))
                            webSocket.close(1000, null)
                        }
                        "mobile.pair.approved" -> {
                            try {
                                approved.complete(checkApproval(offer, keys.publicKey, phoneNonce, f, System.currentTimeMillis()))
                            } catch (e: PairError) {
                                fail(e)
                            }
                            webSocket.close(1000, null)
                        }
                    }
                }

                override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                    webSocket.close(1000, null)
                    fail(PairError(PairErrorCode.Network))
                }

                override fun onClosed(webSocket: WebSocket, code: Int, reason: String) = fail(PairError(PairErrorCode.Network))

                override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) = fail(PairError(PairErrorCode.Network))
            },
        )
        try {
            pending.await()
        } catch (e: CancellationException) {
            ws.cancel()
            throw e
        } catch (e: PairError) {
            ws.cancel()
            throw e
        }
        return PairSession(
            code = pairingCode(offer.desktopKey, keys.publicKey, offer.desktopNonce, phoneNonce),
            approved = approved,
            cancel = { ws.close(1000, null) },
        )
    }

    /**
     * A phone that is not paired: a session for its account frames only,
     * `mobile.hello {accountToken}`. Not reconnected; a 4401 means the token no
     * longer works ([WidgetRelayEvent.Connection] with `signedIn` false).
     */
    fun connectAccount(token: String) {
        exec.execute {
            if (sessions.isNotEmpty()) return@execute
            account?.let(::teardown)
            val s = Session(null, token)
            account = s
            open(s)
        }
    }

    /**
     * `auth.login` in the computer link's envelope on a connection of its own,
     * closed afterwards; never followed by the computer's hello. Returns the
     * `auth.login.result` frame; throws when there is none.
     */
    suspend fun authLogin(email: String, password: String): JsonObject {
        val id = newNonce()
        val result = CompletableDeferred<JsonObject>()
        val ws = client.newWebSocket(
            Request.Builder().url(url).build(),
            object : WebSocketListener() {
                override fun onOpen(webSocket: WebSocket, response: Response) {
                    webSocket.send(
                        buildJsonObject {
                            put("id", id)
                            put("type", "auth.login")
                            put("payload", buildJsonObject { put("email", email); put("password", password) })
                        }.toString(),
                    )
                }

                override fun onMessage(webSocket: WebSocket, text: String) {
                    val f = parseFrame(text) ?: return
                    if (f["id"].str() == id) result.complete(f)
                }

                override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                    result.completeExceptionally(java.io.IOException())
                }

                override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                    result.completeExceptionally(java.io.IOException())
                }
            },
        )
        try {
            return withTimeoutOrNull(20_000) { result.await() } ?: throw java.io.IOException()
        } finally {
            ws.close(1000, null)
        }
    }

    override fun connect(credentials: List<Credential>, locale: String) {
        exec.execute {
            account?.let(::teardown)
            account = null
            val relocale = locale != this.locale
            this.locale = locale
            val next = LinkedHashMap<String, Session>()
            for (c in credentials) {
                val old = sessions[c.phoneId]
                next[c.phoneId] = if (old != null && old.credential == c) old else Session(c)
            }
            for (old in sessions.values) if (next[old.phoneId] !== old) end(old)
            sessions.clear()
            sessions.putAll(next)
            anyPaired = sessions.isNotEmpty()
            replyOn.values.retainAll(sessions.keys)
            repickCarrier(reopen = !relocale)
            for (s in sessions.values) {
                if (relocale || (s.socket == null && s.retry == null)) {
                    s.attempt = 0
                    open(s)
                }
            }
            emitState()
            emitRoster()
        }
    }

    override fun disconnect() {
        exec.execute {
            for (s in sessions.values) end(s)
            sessions.clear()
            resultTimers.values.forEach { it.cancel(false) }
            resultTimers.clear()
            anyPaired = false
            account?.let(::teardown)
            account = null
            carrier = null
            replyOn.clear()
            aggregate = ConnectionState.Offline
            emitter.emit(TransportEvent.State(ConnectionState.Offline))
        }
    }

    /** [disconnect], then its thread ends: for a transport made for one short job. */
    fun close() {
        disconnect()
        exec.shutdown()
    }

    /** Signed in, out or to another account: which connection carries the token is decided again. */
    fun accountChanged() {
        exec.execute { repickCarrier(reopen = true) }
    }

    /** Called when the app returns to the foreground: skip the backoff wait, a few hundred milliseconds apart. */
    override fun resume() {
        exec.execute {
            var delay = 0L
            for (s in sessions.values) {
                if (s.socket != null && s.socketOpen) continue
                s.attempt = 0
                s.retry?.cancel(false)
                s.retry = exec.schedule({ if (current(s) && !(s.socket != null && s.socketOpen)) open(s) }, delay, TimeUnit.MILLISECONDS)
                delay += RESUME_STAGGER_MS
            }
        }
    }

    /** The open connection of the credential [deviceId] belongs to, or null. */
    private fun liveFor(deviceId: String): Session? =
        sessions.values.firstOrNull { s -> s.credential!!.desktops.any { it.deviceId == deviceId } }?.takeIf { it.socket != null && it.socketOpen }

    override fun dispatch(request: DispatchRequest, keys: PhoneKeys) {
        exec.execute {
            val s = liveFor(request.deviceId)
            if (s == null) emitter.emit(TransportEvent.Dispatch(request.msgKey, DispatchState.Offline)) else sendDispatch(s, request, keys)
        }
    }

    /** Sealed to a pinned computer, plaintext to one never pinned (0.2.59). */
    private fun sendDispatch(s: Session, request: DispatchRequest, keys: PhoneKeys) {
        val ws = s.socket
        val c = s.credential
        if (ws == null || c == null) {
            emitter.emit(TransportEvent.Dispatch(request.msgKey, DispatchState.Offline))
            return
        }
        val sentAt = System.currentTimeMillis()
        e2eRefusal(s)?.let {
            emitter.emit(TransportEvent.Dispatch(request.msgKey, DispatchState.Failed, it))
            return
        }
        val pin = pinned(s)
        if (pin != null) {
            val frame = runCatching { sealedDispatchFrame(request, c.phoneId, sentAt, pin, keys) }.getOrNull()
            if (frame == null) {
                emitter.emit(TransportEvent.Dispatch(request.msgKey, DispatchState.Failed, "too_large"))
                return
            }
            keepSealed("d:" + request.msgKey, s, pin) { next -> sendDispatch(next, request, keys) }
            ws.send(frame)
        } else {
            val sig = keys.sign(
                dispatchMessage(
                    DispatchFields(request.msgKey, c.phoneId, request.deviceId, request.workspace, request.paneName, request.mode, sentAt, request.text),
                ),
            )
            ws.send(dispatchFrame(request, sentAt, sig))
        }
        awaitResult("d:" + request.msgKey, TransportEvent.Dispatch(request.msgKey, DispatchState.Unknown))
        emitter.emit(TransportEvent.Dispatch(request.msgKey, DispatchState.Pending))
    }

    override fun answer(request: AnswerRequest, keys: PhoneKeys) {
        exec.execute {
            val s = liveFor(request.deviceId)
            if (s == null) emitter.emit(TransportEvent.Answer(request.promptId, AnswerState.Offline)) else sendAnswer(s, request, keys)
        }
    }

    private fun sendAnswer(s: Session, request: AnswerRequest, keys: PhoneKeys) {
        val ws = s.socket
        val c = s.credential
        if (ws == null || c == null) {
            emitter.emit(TransportEvent.Answer(request.promptId, AnswerState.Offline))
            return
        }
        val sentAt = System.currentTimeMillis()
        e2eRefusal(s)?.let {
            emitter.emit(TransportEvent.Answer(request.promptId, AnswerState.Failed, it))
            return
        }
        val pin = pinned(s)
        if (pin != null) {
            val frame = runCatching { sealedAnswerFrame(request, c.phoneId, sentAt, pin, keys) }.getOrNull()
            if (frame == null) {
                emitter.emit(TransportEvent.Answer(request.promptId, AnswerState.Failed, "too_large"))
                return
            }
            keepSealed("a:" + request.promptId, s, pin) { next -> sendAnswer(next, request, keys) }
            ws.send(frame)
        } else {
            val sig = keys.sign(answerMessage(AnswerFields(request.promptId, c.phoneId, request.deviceId, sentAt, request.answer, request.digest)))
            ws.send(answerFrame(request, sentAt, sig))
        }
        awaitResult("a:" + request.promptId, TransportEvent.Answer(request.promptId, AnswerState.Unknown))
        emitter.emit(TransportEvent.Answer(request.promptId, AnswerState.Pending))
    }

    /** The pairing's pin. Unreadable and lost are never cached: the next call reads again. */
    private fun pinOf(s: Session): E2eRead<E2ePin> {
        if (!s.pinLoaded) {
            val e2e = e2e ?: return E2eRead.Absent
            val r = e2e.pin(s.phoneId!!)
            if (r == E2eRead.Unreadable || r == E2eRead.Lost) return r
            s.pin = (r as? E2eRead.Value)?.value
            s.pinLoaded = true
        }
        return s.pin?.let { E2eRead.Value(it) } ?: E2eRead.Absent
    }

    private fun pinned(s: Session): E2ePin? = (pinOf(s) as? E2eRead.Value)?.value

    /**
     * Why nothing goes to [s], sealed or in the clear, or null when sending may go
     * on: the pinned computer's key changed outside a signed rotation, or its pin
     * was lost to damaged data (pair again);
     * its pin or this phone's E2E key cannot be read now, or the pinned computer
     * stopped publishing its key (encryption only turns on).
     */
    private fun e2eRefusal(s: Session): String? {
        val e2e = e2e ?: return null
        val pin = pinOf(s)
        return when {
            pin == E2eRead.Lost || (pin is E2eRead.Value && s.keyChanged) -> E2E_KEY_CHANGED
            pin == E2eRead.Unreadable || e2e.ownKey == null || (pin is E2eRead.Value && s.e2eMissing) -> E2E_UNAVAILABLE
            else -> null
        }
    }

    /** The first send keeps the entry; a resend leaves it as it is, already marked resent. */
    private fun keepSealed(key: String, s: Session, pin: E2ePin, resend: (Session) -> Unit) {
        if (sealedSent[key]?.resent == true) return
        val stale = if (key.startsWith("d:")) {
            TransportEvent.Dispatch(key.drop(2), DispatchState.Rejected, E2E_UNAVAILABLE)
        } else {
            TransportEvent.Answer(key.drop(2), AnswerState.Rejected, E2E_UNAVAILABLE)
        }
        sealedSent[key] = Sealed(s.phoneId!!, pin.desktopEncKey, resend, stale)
    }

    /**
     * e2e_stale_key on a sealed message not yet resent: resend it once, at
     * once when a newer key is already pinned, else on the computer's next
     * roster if that changes the key (otherwise, or after [STALE_KEY_WAIT_MS],
     * the result stands). True when the
     * result is held back.
     */
    private fun staleKey(key: String): Boolean {
        val sent = sealedSent[key] ?: return false
        if (sent.resent) {
            sealedSent.remove(key)
            return false
        }
        sent.resent = true
        val s = sessions[sent.phoneId] ?: return false
        if (pinned(s)?.desktopEncKey != sent.pinKey) {
            resendOnce(sent, s)
        } else {
            sent.waiting = exec.schedule({
                if (sealedSent[key] === sent && sent.waiting != null) {
                    sent.waiting = null
                    sealedSent.remove(key)
                    emitter.emit(sent.staleResult)
                }
            }, staleKeyWaitMs, TimeUnit.MILLISECONDS)
        }
        return true
    }

    private fun resendOnce(sent: Sealed, s: Session) {
        val resend = sent.resend ?: return
        sent.resend = null
        resend(s)
    }

    /**
     * The computer's roster came: a resend waiting on this connection goes only
     * when the pinned key changed; with the same key the e2e_stale_key result stands.
     */
    private fun resendWaiting(s: Session) {
        val key = pinned(s)?.desktopEncKey
        for ((k, sent) in sealedSent.entries.filter { it.value.phoneId == s.phoneId && it.value.waiting != null }) {
            sent.waiting?.cancel(false)
            sent.waiting = null
            if (key != null && key != sent.pinKey) {
                resendOnce(sent, s)
            } else {
                sealedSent.remove(k)
                emitter.emit(sent.staleResult)
            }
        }
    }

    /** A pinned key is replaced only by a newer, verified one; a roster without one keeps it. */
    private fun notePin(s: Session, desktops: List<DesktopRoster>) {
        val e2e = e2e ?: return
        val desk = s.credential?.desktops?.singleOrNull() ?: return
        val listed = desktops.firstOrNull { it.deviceId == desk.deviceId } ?: return
        s.e2eMissing = listed.e2e?.encKey == null
        val published = listed.e2e ?: return
        // Pins that cannot be read are never written over; a lost pin is never replaced on trust.
        val held = pinOf(s).takeUnless { it == E2eRead.Unreadable } ?: return
        if (held == E2eRead.Lost) {
            s.keyChanged = true
            return
        }
        val pin = (held as? E2eRead.Value)?.value
        val next = acceptDesktopEncKey(pin, desk.deviceId, desk.signingKey, published)
        s.keyChanged = pin != null && next == null && published.encKey != null && published.encKey != pin.desktopEncKey
        if (next != null && e2e.savePin(s.phoneId!!, next)) s.pin = next
    }

    /** Null when the frame is refused; otherwise the frame to read as before E2E. */
    private fun incoming(s: Session, f: JsonObject, kind: E2eKind): JsonObject? {
        val e2e = e2e
        val desk = s.credential?.desktops?.singleOrNull()
        val receiver = if (e2e != null && desk != null) {
            // This phone's key or the pin cannot be read, or the pin was lost: nothing is taken, sealed or in the clear.
            val own = e2e.ownKey ?: return null
            val pin = pinOf(s).takeUnless { it == E2eRead.Unreadable || it == E2eRead.Lost } ?: return null
            runCatching { E2eReceiver(desk.deviceId, s.phoneId!!, desk.signingKey, own, pin is E2eRead.Value, e2e.unreadableText()) }.getOrNull() ?: return null
        } else {
            null
        }
        return when (val r = openIncoming(kind, f, receiver)) {
            E2eIncoming.Plain -> f
            is E2eIncoming.Dropped -> null
            is E2eIncoming.Frame -> {
                val id = "$kind\u0000${desk?.deviceId}\u0000" + (f[if (kind == E2eKind.PROMPT) "promptId" else "replyId"] as? JsonPrimitive)?.content
                when {
                    r.result is E2eOpenResult.Ok -> r.frame.also { opened.add(id) }
                    id in opened -> null
                    else -> r.frame
                }
            }
        }
    }

    override fun dispatchStatus(reqId: String, deviceId: String, msgKeys: List<String>) {
        exec.execute { liveFor(deviceId)?.socket?.send(dispatchStatusFrame(reqId, deviceId, msgKeys)) }
    }

    override fun ackReply(replyId: String) {
        exec.execute {
            val s = replyOn.remove(replyId)?.let(sessions::get) ?: return@execute
            val ws = s.socket
            if (ws != null && s.socketOpen) ws.send(replyAckFrame(replyId))
        }
    }

    override fun registerPush(frame: JsonObject) {
        exec.execute {
            pushFrame = frame
            for (s in sessions.values) if (s.state == ConnectionState.Online) s.socket?.send(frame.toString())
        }
    }

    override fun settingsList(reqId: String, deviceId: String) {
        exec.execute {
            val ws = liveFor(deviceId)?.socket
            if (ws != null) ws.send(settingsListFrame(reqId, deviceId)) else emitter.emit(TransportEvent.RequestError(reqId, "offline"))
        }
    }

    override fun settingsSet(request: SettingsSetRequest, keys: PhoneKeys) {
        exec.execute {
            val s = liveFor(request.deviceId)
            val ws = s?.socket
            val c = s?.credential
            if (ws == null || c == null) {
                emitter.emit(TransportEvent.RequestError(request.reqId, "offline"))
                return@execute
            }
            val sentAt = System.currentTimeMillis()
            val sig = keys.sign(settingsSetMessage(SettingsSetFields(request.reqId, c.phoneId, request.deviceId, request.id, request.rowId, sentAt, request.valueJson)))
            ws.send(settingsSetFrame(request, sentAt, sig))
        }
    }

    override fun settingsAction(request: SettingsActionRequest, keys: PhoneKeys) {
        exec.execute {
            val s = liveFor(request.deviceId)
            val ws = s?.socket
            val c = s?.credential
            if (ws == null || c == null) {
                emitter.emit(TransportEvent.RequestError(request.reqId, "offline"))
                return@execute
            }
            val sentAt = System.currentTimeMillis()
            val sig = keys.sign(
                settingsActionMessage(SettingsActionFields(request.reqId, c.phoneId, request.deviceId, request.actionId, request.rowId, sentAt, request.argsJson)),
            )
            ws.send(settingsActionFrame(request, sentAt, sig))
        }
    }

    override fun confirmAnswer(request: ConfirmAnswerRequest, keys: PhoneKeys) {
        exec.execute {
            val s = liveFor(request.deviceId)
            val ws = s?.socket
            val c = s?.credential
            if (ws == null || c == null) {
                emitter.emit(TransportEvent.RequestError(request.reqId, "offline"))
                return@execute
            }
            val sentAt = System.currentTimeMillis()
            val sig = keys.sign(confirmAnswerMessage(ConfirmAnswerFields(request.confirmId, c.phoneId, request.deviceId, request.decision, sentAt, request.digest, request.selected)))
            ws.send(confirmAnswerFrame(request, sentAt, sig))
        }
    }

    override suspend fun unpair(pending: PendingUnpair, locale: String, timeoutMs: Long): UnpairOutcome {
        val reply = UnpairReply(pending)
        val done = CompletableDeferred<Unit>()
        val ws = client.newWebSocket(
            Request.Builder().url(url).build(),
            object : WebSocketListener() {
                override fun onOpen(webSocket: WebSocket, response: Response) {
                    webSocket.send(helloFrame(pending.phoneId, pending.token, locale))
                    reply.onHelloSent()
                }

                override fun onMessage(webSocket: WebSocket, text: String) {
                    val f = parseFrame(text) ?: return
                    reply.onFrame(f["type"].str(), f["reqId"].str(), f["deviceId"].str()).forEach(webSocket::send)
                    if (reply.done) done.complete(Unit)
                }

                override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                    reply.onClose(code)
                    done.complete(Unit)
                }

                override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                    reply.onClose(code)
                    done.complete(Unit)
                }

                override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                    reply.onClose(0)
                    done.complete(Unit)
                }
            },
        )
        try {
            withTimeoutOrNull(timeoutMs) { done.await() }
            return reply.outcome()
        } finally {
            if (!ws.close(1000, null)) ws.cancel()
        }
    }

    private fun current(s: Session): Boolean = s === account || (s.phoneId != null && sessions[s.phoneId] === s)

    private fun open(s: Session) {
        if (!current(s)) return
        teardown(s)
        val c = s.credential
        if (c != null) setState(s, if (s.attempt == 0) ConnectionState.Connecting else ConnectionState.Reconnecting)
        lateinit var ws: WebSocket
        ws = newSocket(
            object : WebSocketListener() {
                override fun onOpen(webSocket: WebSocket, response: Response) = exec.execute {
                    if (s.socket !== ws) return@execute
                    s.socketOpen = true
                    s.lastFrameAt = System.currentTimeMillis()
                    // Only the connection that carries the widget sync says who is signed in.
                    val token = if (c != null && c.phoneId == carrier) accountToken() else null
                    val e2eHello = if (c != null) runCatching { e2e?.hello(c) }.getOrNull() else null
                    ws.send(if (c != null) helloFrame(c.phoneId, c.token, locale, token, e2e = e2eHello) else accountHelloFrame(s.accountOnly!!))
                    s.heartbeat = exec.scheduleWithFixedDelay(
                        {
                            if (s.socket === ws) {
                                if (System.currentTimeMillis() - s.lastFrameAt > STALE_MS) scheduleReconnect(s)
                                else ws.send("""{"type":"ping"}""")
                            }
                        },
                        HEARTBEAT_MS,
                        HEARTBEAT_MS,
                        TimeUnit.MILLISECONDS,
                    )
                }

                override fun onMessage(webSocket: WebSocket, text: String) = exec.execute {
                    if (s.socket !== ws) return@execute
                    s.lastFrameAt = System.currentTimeMillis()
                    val f = parseFrame(text) ?: return@execute
                    onFrame(s, f)
                }

                override fun onClosing(webSocket: WebSocket, code: Int, reason: String) = exec.execute {
                    if (s.socket !== ws) return@execute
                    closed(s, code)
                }

                override fun onClosed(webSocket: WebSocket, code: Int, reason: String) = exec.execute {
                    if (s.socket !== ws) return@execute
                    closed(s, code)
                }

                override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) = exec.execute {
                    if (s.socket === ws) scheduleReconnect(s)
                }
            },
        )
        s.socket = ws
        s.socketOpen = false
    }

    /** 4401 ends this connection's own credential (or, without pairing, its account token); anything else reconnects. */
    private fun closed(s: Session, code: Int) {
        when {
            code != CLOSE_REVOKED -> scheduleReconnect(s)
            s.credential == null -> accountRejected(s)
            else -> revoked(s)
        }
    }

    private fun onFrame(s: Session, f: JsonObject) {
        if (s === account || (s.phoneId != null && s.phoneId == carrier)) forWidgets(s, f)
        // A session without pairing carries account frames only.
        if (s.credential == null) return
        val type = f["type"].str()
        val frame = when (type) {
            "mobile.prompt" -> incoming(s, f, E2eKind.PROMPT) ?: return
            "mobile.reply" -> incoming(s, f, E2eKind.REPLY) ?: return
            else -> f
        }
        when (val event = sessionEvent(frame)) {
            null -> Unit
            is TransportEvent.Revoked -> return revoked(s)
            is TransportEvent.State -> {
                s.attempt = 0
                setState(s, event.state)
                pushFrame?.let { s.socket?.send(it.toString()) }
            }
            is TransportEvent.Roster -> {
                notePin(s, event.desktops)
                s.roster = event.desktops
                emitRoster()
                resendWaiting(s)
            }
            is TransportEvent.Dispatch -> {
                val key = "d:" + event.msgKey
                if (event.state != DispatchState.Pending) resultCame(key)
                if (event.reason == STALE_KEY && staleKey(key)) return
                if (event.state != DispatchState.Pending) sealedSent.remove(key)?.waiting?.cancel(false)
                // Let through, e2e_stale_key means the resend was given up.
                emitter.emit(if (event.reason == STALE_KEY) event.copy(reason = E2E_UNAVAILABLE) else event)
            }
            is TransportEvent.Answer -> {
                val key = "a:" + event.promptId
                if (event.state != AnswerState.Pending) resultCame(key)
                if (event.reason == STALE_KEY && staleKey(key)) return
                if (event.state != AnswerState.Pending) sealedSent.remove(key)?.waiting?.cancel(false)
                emitter.emit(if (event.reason == STALE_KEY) event.copy(reason = E2E_UNAVAILABLE) else event)
            }
            is TransportEvent.Reply -> {
                replyOn[event.reply.replyId] = s.phoneId!!
                emitter.emit(event)
            }
            else -> emitter.emit(event)
        }
        if (type == "mobile.ready" || type == "mobile.account") noteSameAccount(s, f.sameAccount())
    }

    private fun JsonObject.sameAccount(): Boolean? = (this["sameAccount"] as? JsonPrimitive)?.booleanOrNull

    /** The relay said whether this credential's computer is on the signed-in account. */
    private fun noteSameAccount(s: Session, value: Boolean?) {
        if (value == null || !current(s) || s.sameAccount == value) return
        s.sameAccount = value
        repickCarrier(reopen = true)
    }

    /**
     * The connection that carries the account token ([pickWidgetCarrier]).
     * When it moves, the connections it left and joined that already said hello
     * say it again ([reopen]), so only one sends the token; one not open yet
     * decides when it opens. The values are forgotten when the phone signs in,
     * out or to another account.
     */
    private fun repickCarrier(reopen: Boolean) {
        val token = accountToken()
        if (token != sameAccountToken) {
            sessions.values.forEach { it.sameAccount = null }
            sameAccountToken = token
        }
        val old = carrier
        carrier = pickWidgetCarrier(sessions.values.map { CarrierCandidate(it.phoneId!!, it.sameAccount, it.state) }, old)
        if (reopen && old != carrier) {
            for (s in listOfNotNull(old, carrier).mapNotNull(sessions::get)) {
                if (!s.socketOpen) continue
                s.attempt = 0
                open(s)
            }
        }
        emitter.emit(
            TransportEvent.WidgetCarrier(
                carrier,
                sessions.values.filter { it.sameAccount != false }.mapNotNull { it.phoneId },
                otherAccountOnly = token != null && sessions.isNotEmpty() && sessions.values.all { it.sameAccount == false },
                sameAccount = sessions.values.filter { it.sameAccount == true }.mapNotNull { it.phoneId },
            ),
        )
    }

    private fun setState(s: Session, state: ConnectionState) {
        val wasLive = s.state == ConnectionState.Online
        s.state = state
        emitter.emit(TransportEvent.PairingState(s.phoneId!!, state))
        emitState()
        if (sessions.size > 1 && wasLive != (state == ConnectionState.Online)) emitRoster()
        // The carrying connection dropped, or one came online while it is down: the widget sync hands over.
        val held = carrier?.let(sessions::get)
        if (held != null && (if (held === s) !state.carries() else state == ConnectionState.Online && !held.state.carries())) {
            repickCarrier(reopen = true)
        }
    }

    /** Online while any connection is; otherwise the most hopeful of the others. */
    private fun emitState() {
        val states = sessions.values.map { it.state }
        val next = listOf(ConnectionState.Online, ConnectionState.Connecting, ConnectionState.Reconnecting).firstOrNull { it in states }
            ?: ConnectionState.Offline
        if (next == aggregate) return
        aggregate = next
        emitter.emit(TransportEvent.State(next))
    }

    /**
     * Every connection's computers, each once. With more than one connection,
     * the computers of one that is down show their panes offline; with one,
     * the roster stays as it was, as before more than one computer could pair.
     */
    private fun emitRoster() {
        if (sessions.isEmpty()) return
        val merged = mergeRosters(sessions.values.mapNotNull { s -> s.roster?.let { it to (s.state == ConnectionState.Online || sessions.size == 1) } })
        val keyChanged = sessions.values.filter { it.keyChanged }.mapNotNull { it.credential?.desktops?.singleOrNull()?.deviceId }.toSet()
        emitter.emit(merged.copy(keyChanged = keyChanged))
    }

    /** [s]'s own credential has ended: each connection carries one credential. */
    private fun revoked(s: Session) {
        end(s)
        sessions.remove(s.phoneId)
        anyPaired = sessions.isNotEmpty()
        replyOn.values.removeAll { it == s.phoneId }
        emitter.emit(TransportEvent.Revoked(null, s.phoneId))
        repickCarrier(reopen = true)
        emitState()
        emitRoster()
    }

    /** 4401 on a session without pairing: its account token no longer works. */
    private fun accountRejected(s: Session) {
        teardown(s)
        if (account === s) account = null
        widgetEvent(WidgetRelayEvent.Connection(false, signedIn = false))
    }

    private fun scheduleReconnect(s: Session) {
        teardown(s)
        // A session without pairing is not reconnected.
        if (s === account) account = null
        if (s.credential == null || !current(s)) return
        setState(s, ConnectionState.Reconnecting)
        s.retry = exec.schedule({ open(s) }, reconnectDelay(s.attempt++), TimeUnit.MILLISECONDS)
    }

    /** Closed for good: the credential is no longer used here. */
    private fun end(s: Session) {
        teardown(s)
        s.state = ConnectionState.Offline
        s.roster = null
    }

    private fun teardown(s: Session) {
        s.retry?.cancel(false)
        s.heartbeat?.cancel(false)
        s.retry = null
        s.heartbeat = null
        val ws = s.socket
        s.socket = null
        s.socketOpen = false
        if (ws != null && !ws.close(1000, null)) ws.cancel()
        if (widgetSession === s) {
            widgetSession = null
            if (widgetsReady) {
                widgetsReady = false
                widgetEvent(WidgetRelayEvent.Connection(false))
            }
        }
    }
}

/** A connection as [pickWidgetCarrier] sees it: its last `sameAccount` (null while not known) and its state. */
data class CarrierCandidate(val phoneId: String, val sameAccount: Boolean?, val state: ConnectionState)

/** Up or on its way: a carrier in this state keeps the widget sync. */
private fun ConnectionState.carries(): Boolean = this == ConnectionState.Online || this == ConnectionState.Connecting

/**
 * Which connection carries the account token and the widget sync
 * (protocol.md, "Which connection carries it"). Candidates are the
 * [connections], in pairing order, whose last `sameAccount` is `true` or not
 * yet known; one that said `false` never carries it. The [current] carrier
 * keeps it while it is a candidate and up; otherwise the first online
 * candidate takes over, else the first connecting one, else the current one
 * stays (nothing better is up), else the first candidate. Null when there is
 * no candidate.
 */
fun pickWidgetCarrier(connections: List<CarrierCandidate>, current: String?): String? {
    val candidates = connections.filter { it.sameAccount != false }
    val held = candidates.firstOrNull { it.phoneId == current }
    if (held != null && held.state.carries()) return held.phoneId
    return (
        candidates.firstOrNull { it.state == ConnectionState.Online }
            ?: candidates.firstOrNull { it.state == ConnectionState.Connecting }
            ?: held
            ?: candidates.firstOrNull()
        )?.phoneId
}

/**
 * The rosters of every connection as one, each computer once (the first
 * credential's wins while the same computer is paired twice). A roster whose
 * connection is not live ([Pair.second] false) shows its panes offline and is
 * listed in [TransportEvent.Roster.offline].
 */
fun mergeRosters(rosters: List<Pair<List<DesktopRoster>, Boolean>>): TransportEvent.Roster {
    val merged = LinkedHashMap<String, DesktopRoster>()
    val offline = HashSet<String>()
    for ((roster, live) in rosters) {
        for (d in roster) {
            if (d.deviceId in merged) continue
            merged[d.deviceId] = if (live) d else d.copy(panes = d.panes.map { it.copy(status = "disconnected", awaitingKind = null) })
            if (!live) offline += d.deviceId
        }
    }
    return TransportEvent.Roster(merged.values.toList(), offline)
}
