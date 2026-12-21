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
import dev.navide.mobile.settings.ConfirmCard
import dev.navide.mobile.settings.ConfirmDecision
import dev.navide.mobile.settings.SealedShareUrl
import dev.navide.mobile.settings.SettingsViewVerb
import dev.navide.mobile.unpair.PendingUnpair
import dev.navide.mobile.unpair.UnpairOutcome
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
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
    /** All connections together: online while any one is. */
    data class State(val state: ConnectionState) : TransportEvent

    /** One credential's connection. */
    data class PairingState(val phoneId: String, val state: ConnectionState) : TransportEvent

    /**
     * Every paired computer, each once. [offline]: computers whose connection
     * is down, their panes shown as offline; never compared for notifications.
     * [keyChanged]: pinned computers now publishing an E2E key that does not
     * follow from the pin (not a signed rotation); shown until a roster again
     * carries an accepted key, or the computer is paired again.
     */
    data class Roster(val desktops: List<DesktopRoster>, val offline: Set<String> = emptySet(), val keyChanged: Set<String> = emptySet()) : TransportEvent

    /**
     * A desktop removed this phone: the credential [phoneId] of the connection
     * it came on has ended ([deviceId] is never set from a frame). The app
     * forgets that credential only.
     */
    data class Revoked(val deviceId: String? = null, val phoneId: String? = null) : TransportEvent

    /**
     * Which credential's connection carries the account token and the widget
     * sync ([phoneId], null for none), the credentials whose computer may be on
     * the signed-in account ([pinned]: last `sameAccount` true or not yet
     * known), and whether every credential's last `sameAccount` is false while
     * signed in ([otherAccountOnly]). [sameAccount]: the credentials whose
     * last `sameAccount` is true.
     */
    data class WidgetCarrier(
        val phoneId: String?,
        val pinned: List<String>,
        val otherAccountOnly: Boolean,
        val sameAccount: List<String> = emptyList(),
    ) : TransportEvent
    data class Dispatch(val msgKey: String, val state: DispatchState, val reason: String? = null) : TransportEvent
    data class PromptOpened(val prompt: Prompt) : TransportEvent
    data class PromptCleared(val deviceId: String, val promptId: String) : TransportEvent
    data class Answer(val promptId: String, val state: AnswerState, val reason: String? = null) : TransportEvent
    data class Reply(val reply: PaneReply) : TransportEvent
    data class DispatchStatuses(val reqId: String, val deviceId: String, val items: List<DispatchStatus>) : TransportEvent

    /** `{type:"error", code, reqId}`: a request that carried a reqId was not answered. */
    data class RequestError(val reqId: String, val code: String) : TransportEvent

    /** A settings view as received; [body] is parsed only after [sig] checks out (demo views carry none). */
    data class SettingsView(val verb: SettingsViewVerb, val deviceId: String, val reqId: String, val body: String, val sig: String?) : TransportEvent
    data class SettingsSetResult(val reqId: String, val state: String, val value: JsonElement?, val confirmId: String?, val reason: String?) : TransportEvent

    /** [demoUrl] only from the demo computer, which does not seal its links. */
    data class SettingsActionResult(
        val reqId: String,
        val state: String,
        val confirmId: String?,
        val reason: String?,
        val message: String?,
        val sealed: SealedShareUrl?,
        val demoUrl: String? = null,
    ) : TransportEvent
    data class Confirm(val card: ConfirmCard) : TransportEvent
    data class ConfirmCleared(val deviceId: String, val confirmId: String, val outcome: String) : TransportEvent
    data class ConfirmAnswerResult(
        val reqId: String,
        val confirmId: String,
        val state: String,
        val reason: String?,
        val sealed: SealedShareUrl?,
        val demoUrl: String? = null,
    ) : TransportEvent
}

data class SettingsSetRequest(val reqId: String, val deviceId: String, val id: String, val rowId: String, val valueJson: String)

data class SettingsActionRequest(val reqId: String, val deviceId: String, val actionId: String, val rowId: String, val argsJson: String) {
    override fun toString(): String = "SettingsActionRequest($reqId, $actionId)"
}

/** [selected]: the ticked item ids of a selectable card, in card order; null approves (or rejects) every item. */
data class ConfirmAnswerRequest(
    val reqId: String,
    val deviceId: String,
    val confirmId: String,
    val decision: ConfirmDecision,
    val digest: String,
    val selected: List<String>? = null,
)

/** The settings frames; results arrive as settings events. */
interface SettingsLink {
    fun settingsList(reqId: String, deviceId: String)
    fun settingsSet(request: SettingsSetRequest, keys: PhoneKeys)
    fun settingsAction(request: SettingsActionRequest, keys: PhoneKeys)
    fun confirmAnswer(request: ConfirmAnswerRequest, keys: PhoneKeys)
}

data class AnswerRequest(
    val deviceId: String,
    val promptId: String,
    val answer: AnswerChoice,
    /** promptDigest() of the prompt being answered. */
    val digest: String,
    /** The prompt's workspace and pane name as received: in a sealed answer's AAD. */
    val workspace: String = "",
    val paneName: String = "",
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

    /** The computer's Navide is too old for this app; its approval was not kept. */
    DesktopTooOld("desktop-too-old"),

    /** The account already has as many phones paired as it may. */
    PhoneLimit("phone-limit"),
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

interface Transport : SettingsLink {
    suspend fun pair(offer: PairOffer, keys: PhoneKeys, deviceName: String): PairSession
    /**
     * One connection per credential, all at once. Connections already open
     * for an unchanged credential stay as they are unless [locale] changed;
     * a credential left out is disconnected. [locale] is the app language as
     * a BCP 47 tag, sent in `mobile.hello`.
     */
    fun connect(credentials: List<Credential>, locale: String)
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

    /**
     * `mobile.push.register` for this phone's push token: sent on every paired
     * connection that is ready, and again on each one as it becomes ready.
     */
    fun registerPush(frame: JsonObject) = Unit

    /**
     * Opens a session of its own with [pending]'s credential, sends its
     * `mobile.unpair` frames and waits up to [timeoutMs] for the relay to take them.
     */
    suspend fun unpair(pending: PendingUnpair, locale: String, timeoutMs: Long): UnpairOutcome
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
