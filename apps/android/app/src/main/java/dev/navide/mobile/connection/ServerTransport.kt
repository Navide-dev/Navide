package dev.navide.mobile.connection

import dev.navide.mobile.crypto.newNonce
import dev.navide.mobile.dispatch.AnswerFields
import dev.navide.mobile.dispatch.DispatchFields
import dev.navide.mobile.dispatch.answerMessage
import dev.navide.mobile.dispatch.dispatchMessage
import dev.navide.mobile.identity.Credential
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.model.AnswerState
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

/**
 * The real connection: one WebSocket to the Navide server. All state lives on
 * one thread ([exec]); socket callbacks from a socket that is no longer
 * current are ignored.
 */
class ServerTransport(private val url: String, dev: Boolean) : Transport {
    init {
        require(isAllowedServerUrl(url, dev)) { "the Navide server address must use wss://" }
    }

    private val client = OkHttpClient.Builder().readTimeout(0, TimeUnit.MILLISECONDS).build()
    private val exec = Executors.newSingleThreadScheduledExecutor { r -> Thread(r, "navide-transport").apply { isDaemon = true } }
    private val emitter = Emitter()

    private var socket: WebSocket? = null
    private var socketOpen = false
    @Volatile
    private var credential: Credential? = null

    /** The account token of a session without pairing (`mobile.hello {accountToken}`); null otherwise. */
    @Volatile
    private var accountOnly: String? = null

    /** Paired: the session says hello with the pairing credential. */
    val paired: Boolean get() = credential != null
    private var locale = ""
    private var attempt = 0
    private var retry: ScheduledFuture<*>? = null
    private var heartbeat: ScheduledFuture<*>? = null
    private var lastFrameAt = 0L

    override fun subscribe(listener: (TransportEvent) -> Unit): () -> Unit = emitter.subscribe(listener)

    /** The Navide Cloud token `mobile.hello` carries, read at every connection. */
    @Volatile
    var accountToken: () -> String? = { null }

    private val widgetListeners = CopyOnWriteArraySet<(WidgetRelayEvent) -> Unit>()

    @Volatile
    private var widgetsReady = false

    /** The widget and account frames, on this same session. */
    val widgets: WidgetRelay = object : WidgetRelay {
        override val connected: Boolean get() = widgetsReady

        override fun send(frame: JsonObject) {
            exec.execute {
                val ws = socket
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
    private fun forWidgets(f: JsonObject) {
        val type = f["type"].str() ?: return
        if (type == "mobile.ready") {
            widgetsReady = true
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
            if (credential != null) return@execute
            accountOnly = token
            attempt = 0
            open()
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

    override fun connect(credential: Credential, locale: String) {
        exec.execute {
            accountOnly = null
            this.credential = credential
            this.locale = locale
            attempt = 0
            open()
        }
    }

    override fun disconnect() {
        exec.execute {
            credential = null
            accountOnly = null
            teardown()
            emitter.emit(TransportEvent.State(ConnectionState.Offline))
        }
    }

    /** Called when the app returns to the foreground: skip the backoff wait. */
    override fun resume() {
        exec.execute {
            if (credential != null && !(socket != null && socketOpen)) {
                attempt = 0
                open()
            }
        }
    }

    override fun dispatch(request: DispatchRequest, keys: PhoneKeys) {
        exec.execute {
            val ws = socket
            val c = credential
            if (ws == null || !socketOpen || c == null) {
                emitter.emit(TransportEvent.Dispatch(request.msgKey, DispatchState.Offline))
                return@execute
            }
            val sentAt = System.currentTimeMillis()
            val sig = keys.sign(
                dispatchMessage(
                    DispatchFields(request.msgKey, c.phoneId, request.deviceId, request.workspace, request.paneName, request.mode, sentAt, request.text),
                ),
            )
            ws.send(dispatchFrame(request, sentAt, sig))
            emitter.emit(TransportEvent.Dispatch(request.msgKey, DispatchState.Pending))
        }
    }

    override fun answer(request: AnswerRequest, keys: PhoneKeys) {
        exec.execute {
            val ws = socket
            val c = credential
            if (ws == null || !socketOpen || c == null) {
                emitter.emit(TransportEvent.Answer(request.promptId, AnswerState.Offline))
                return@execute
            }
            val sentAt = System.currentTimeMillis()
            val sig = keys.sign(answerMessage(AnswerFields(request.promptId, c.phoneId, request.deviceId, sentAt, request.answer, request.digest)))
            ws.send(answerFrame(request, sentAt, sig))
            emitter.emit(TransportEvent.Answer(request.promptId, AnswerState.Pending))
        }
    }

    override fun dispatchStatus(reqId: String, deviceId: String, msgKeys: List<String>) {
        exec.execute {
            val ws = socket
            if (ws != null && socketOpen) ws.send(dispatchStatusFrame(reqId, deviceId, msgKeys))
        }
    }

    override fun ackReply(replyId: String) {
        exec.execute {
            val ws = socket
            if (ws != null && socketOpen) ws.send(replyAckFrame(replyId))
        }
    }

    override fun settingsList(reqId: String, deviceId: String) {
        exec.execute {
            val ws = socket
            if (ws != null && socketOpen) ws.send(settingsListFrame(reqId, deviceId)) else emitter.emit(TransportEvent.RequestError(reqId, "offline"))
        }
    }

    override fun settingsSet(request: SettingsSetRequest, keys: PhoneKeys) {
        exec.execute {
            val ws = socket
            val c = credential
            if (ws == null || !socketOpen || c == null) {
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
            val ws = socket
            val c = credential
            if (ws == null || !socketOpen || c == null) {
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
            val ws = socket
            val c = credential
            if (ws == null || !socketOpen || c == null) {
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

    private fun open() {
        val c = credential
        val only = accountOnly
        if (c == null && only == null) return
        teardown()
        if (c != null) emitter.emit(TransportEvent.State(if (attempt == 0) ConnectionState.Connecting else ConnectionState.Reconnecting))
        lateinit var ws: WebSocket
        ws = client.newWebSocket(
            Request.Builder().url(url).build(),
            object : WebSocketListener() {
                override fun onOpen(webSocket: WebSocket, response: Response) = exec.execute {
                    if (socket !== ws) return@execute
                    socketOpen = true
                    lastFrameAt = System.currentTimeMillis()
                    ws.send(if (c != null) helloFrame(c.phoneId, c.token, locale, accountToken()) else accountHelloFrame(only!!))
                    heartbeat = exec.scheduleWithFixedDelay(
                        {
                            if (socket === ws) {
                                if (System.currentTimeMillis() - lastFrameAt > STALE_MS) scheduleReconnect()
                                else ws.send("""{"type":"ping"}""")
                            }
                        },
                        HEARTBEAT_MS,
                        HEARTBEAT_MS,
                        TimeUnit.MILLISECONDS,
                    )
                }

                override fun onMessage(webSocket: WebSocket, text: String) = exec.execute {
                    if (socket !== ws) return@execute
                    lastFrameAt = System.currentTimeMillis()
                    val f = parseFrame(text) ?: return@execute
                    forWidgets(f)
                    // A session without pairing carries account frames only.
                    if (c == null) return@execute
                    when (val event = sessionEvent(f)) {
                        null -> Unit
                        TransportEvent.Revoked -> revoked()
                        is TransportEvent.State -> {
                            attempt = 0
                            emitter.emit(event)
                        }
                        else -> emitter.emit(event)
                    }
                }

                override fun onClosing(webSocket: WebSocket, code: Int, reason: String) = exec.execute {
                    if (socket !== ws) return@execute
                    if (code == CLOSE_REVOKED) (if (c == null) accountRejected() else revoked()) else scheduleReconnect()
                }

                override fun onClosed(webSocket: WebSocket, code: Int, reason: String) = exec.execute {
                    if (socket !== ws) return@execute
                    if (code == CLOSE_REVOKED) (if (c == null) accountRejected() else revoked()) else scheduleReconnect()
                }

                override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) = exec.execute {
                    if (socket === ws) scheduleReconnect()
                }
            },
        )
        socket = ws
        socketOpen = false
    }

    private fun revoked() {
        credential = null
        teardown()
        emitter.emit(TransportEvent.Revoked)
    }

    /** 4401 on a session without pairing: its account token no longer works. */
    private fun accountRejected() {
        accountOnly = null
        teardown()
        widgetEvent(WidgetRelayEvent.Connection(false, signedIn = false))
    }

    private fun scheduleReconnect() {
        teardown()
        accountOnly = null
        if (credential == null) return
        emitter.emit(TransportEvent.State(ConnectionState.Reconnecting))
        retry = exec.schedule({ open() }, reconnectDelay(attempt++), TimeUnit.MILLISECONDS)
    }

    private fun teardown() {
        retry?.cancel(false)
        heartbeat?.cancel(false)
        retry = null
        heartbeat = null
        val ws = socket
        socket = null
        socketOpen = false
        if (ws != null && !ws.close(1000, null)) ws.cancel()
        if (widgetsReady) {
            widgetsReady = false
            widgetEvent(WidgetRelayEvent.Connection(false))
        }
    }
}
