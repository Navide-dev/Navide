package dev.navide.mobile.connection

import dev.navide.mobile.dispatch.AnswerChoice
import dev.navide.mobile.dispatch.DispatchMode
import dev.navide.mobile.identity.Credential
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.model.AnswerState
import dev.navide.mobile.model.DesktopRoster
import dev.navide.mobile.model.PaneReply
import dev.navide.mobile.model.Prompt
import dev.navide.mobile.pairing.PairOffer
import java.util.concurrent.CopyOnWriteArraySet
import kotlinx.coroutines.Deferred

enum class ConnectionState { Connecting, Online, Reconnecting, Offline }

enum class DispatchState(val wire: String) {
    Pending("pending"), Delivered("delivered"), Queued("queued"), Failed("failed"), Rejected("rejected"), Offline("offline"),

    /** Asked after a restart, the computer had no answer: it may or may not have arrived. */
    Unknown("unknown"),
}

/** One item of a mobile.dispatch.statuses answer. */
data class DispatchStatus(val msgKey: String, val state: DispatchState, val reason: String? = null)

sealed interface TransportEvent {
    data class State(val state: ConnectionState) : TransportEvent
    data class Roster(val desktops: List<DesktopRoster>) : TransportEvent

    /** A desktop removed this phone. The app forgets its credential. */
    data object Revoked : TransportEvent
    data class Dispatch(val msgKey: String, val state: DispatchState, val reason: String? = null) : TransportEvent
    data class PromptOpened(val prompt: Prompt) : TransportEvent
    data class PromptCleared(val deviceId: String, val promptId: String) : TransportEvent
    data class Answer(val promptId: String, val state: AnswerState, val reason: String? = null) : TransportEvent
    data class Reply(val reply: PaneReply) : TransportEvent
    data class DispatchStatuses(val reqId: String, val deviceId: String, val items: List<DispatchStatus>) : TransportEvent

    /** `{type:"error", code, reqId}`: a request that carried a reqId was not answered. */
    data class RequestError(val reqId: String, val code: String) : TransportEvent
}

data class AnswerRequest(
    val deviceId: String,
    val promptId: String,
    val answer: AnswerChoice,
    /** promptDigest() of the prompt being answered. */
    val digest: String,
)

data class DispatchRequest(
    val msgKey: String,
    val deviceId: String,
    val workspace: String,
    val paneName: String,
    val text: String,
    val mode: DispatchMode,
)

enum class PairErrorCode(val key: String) {
    RateLimited("rate-limited"),
    InvalidCode("invalid-code"),
    Expired("expired"),

    /** The request was not answered on the computer in time. */
    TimedOut("timed-out"),

    /** The computer the code came from is not online right now. */
    DesktopOffline("desktop-offline"),
    Rejected("rejected"),
    BadApproval("bad-approval"),
    Network("network"),
}

class PairError(val code: PairErrorCode) : Exception(code.key)

class PairSession(
    /** The six digits to compare with the desktop's screen. */
    val code: String,
    /** Completes once the user presses "Trust" on the desktop. */
    val approved: Deferred<Credential>,
    val cancel: () -> Unit,
)

interface Transport {
    suspend fun pair(offer: PairOffer, keys: PhoneKeys, deviceName: String): PairSession
    fun connect(credential: Credential)
    fun disconnect()
    fun subscribe(listener: (TransportEvent) -> Unit): () -> Unit

    /** The app came back to the foreground: reconnect now, without backoff. */
    fun resume()

    /** Send text to a pane, signed with this phone's key. Results arrive as [TransportEvent.Dispatch]. */
    fun dispatch(request: DispatchRequest, keys: PhoneKeys)

    /** Answer a prompt, signed with this phone's key. Results arrive as [TransportEvent.Answer]. */
    fun answer(request: AnswerRequest, keys: PhoneKeys)

    /** Ask a computer what became of messages still shown as sending. Answers arrive as [TransportEvent.DispatchStatuses]. */
    fun dispatchStatus(reqId: String, deviceId: String, msgKeys: List<String>)

    /** Tell the relay this reply is kept, so it stops resending it. */
    fun ackReply(replyId: String)
}

class Emitter {
    private val listeners = CopyOnWriteArraySet<(TransportEvent) -> Unit>()

    fun subscribe(listener: (TransportEvent) -> Unit): () -> Unit {
        listeners += listener
        return { listeners -= listener }
    }

    fun emit(event: TransportEvent) {
        for (l in listeners) l(event)
    }
}
