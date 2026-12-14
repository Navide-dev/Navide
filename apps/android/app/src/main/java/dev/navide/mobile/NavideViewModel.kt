package dev.navide.mobile

import android.app.Application
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import dev.navide.mobile.connection.AnswerRequest
import dev.navide.mobile.connection.ConnectionState
import dev.navide.mobile.connection.DispatchRequest
import dev.navide.mobile.connection.DispatchState
import dev.navide.mobile.connection.MockTransport
import dev.navide.mobile.connection.PairSession
import dev.navide.mobile.connection.TransportEvent
import dev.navide.mobile.connection.createTransport
import dev.navide.mobile.crypto.newNonce
import dev.navide.mobile.dispatch.AnswerChoice
import dev.navide.mobile.dispatch.DispatchMode
import dev.navide.mobile.i18n.StatusLabels
import dev.navide.mobile.identity.Credential
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.identity.SecureStore
import dev.navide.mobile.model.AnswerState
import dev.navide.mobile.model.DesktopRoster
import dev.navide.mobile.model.addReply
import dev.navide.mobile.model.PaneReply
import dev.navide.mobile.model.PaneSummary
import dev.navide.mobile.model.Prompt
import dev.navide.mobile.model.paneKey
import dev.navide.mobile.notifications.PaneEvent
import dev.navide.mobile.notifications.diffRosters
import dev.navide.mobile.pairing.PairOffer
import dev.navide.mobile.pairing.parseOffer
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext

private const val MAX_EVENTS = 100
private const val MAX_SENT = 50

/** Text the phone sent to a pane, with what became of it. */
data class SentMessage(
    val msgKey: String,
    val paneKey: String,
    val text: String,
    val mode: DispatchMode,
    val state: DispatchState,
    val reason: String? = null,
    val at: Long,
)

data class AnswerStatus(val state: AnswerState, val reason: String? = null)

enum class Phase { Loading, Unpaired, Paired }

/** App-wide state: the credential, the live roster and in-app notifications. */
class NavideViewModel(app: Application) : AndroidViewModel(app) {
    val transport = createTransport()
    val demo: MockTransport? = transport as? MockTransport
    val statusLabels = StatusLabels(app)
    private val store = SecureStore(app)
    private val main = Handler(Looper.getMainLooper())
    private val keyLock = Mutex()
    private var keys: PhoneKeys? = null

    var phase by mutableStateOf(Phase.Loading)
        private set
    var credential by mutableStateOf<Credential?>(null)
        private set
    var connection by mutableStateOf(ConnectionState.Offline)
        private set
    var roster by mutableStateOf<List<DesktopRoster>>(emptyList())
        private set
    var events by mutableStateOf<List<PaneEvent>>(emptyList())
        private set
    var latest by mutableStateOf<PaneEvent?>(null)
        private set
    var revoked by mutableStateOf(false)
        private set
    var sent by mutableStateOf<List<SentMessage>>(emptyList())
        private set
    var prompts by mutableStateOf<List<Prompt>>(emptyList())
        private set

    /** What became of each answer this phone sent, by promptId. */
    var answers by mutableStateOf<Map<String, AnswerStatus>>(emptyMap())
        private set
    var replies by mutableStateOf<List<PaneReply>>(emptyList())
        private set

    private var previous: List<DesktopRoster>? = null
    private val unsubscribe = transport.subscribe { event -> main.post { handle(event) } }

    init {
        viewModelScope.launch {
            val c = withContext(Dispatchers.IO) { store.loadCredential() }
            if (c != null) {
                credential = c
                phase = Phase.Paired
                transport.connect(c)
            } else {
                phase = Phase.Unpaired
            }
        }
    }

    private fun handle(event: TransportEvent) {
        when (event) {
            is TransportEvent.State -> {
                connection = event.state
                if (event.state != ConnectionState.Online) {
                    // A fresh connection starts a fresh baseline, so a reconnect never
                    // replays changes that happened while the phone was away.
                    previous = null
                    // Open prompts are sent again once the connection is ready.
                    prompts = emptyList()
                }
            }
            is TransportEvent.Roster -> {
                val fresh = diffRosters(previous, event.desktops)
                previous = event.desktops
                roster = event.desktops
                if (fresh.isNotEmpty()) {
                    events = (fresh.reversed() + events).take(MAX_EVENTS)
                    latest = fresh.first()
                }
            }
            is TransportEvent.Dispatch -> sent = sent.map {
                if (it.msgKey == event.msgKey) it.copy(state = event.state, reason = event.reason) else it
            }
            is TransportEvent.PromptOpened -> prompts = prompts.filter { it.promptId != event.prompt.promptId } + event.prompt
            is TransportEvent.PromptCleared -> prompts = prompts.filterNot { it.promptId == event.promptId && it.deviceId == event.deviceId }
            is TransportEvent.Answer -> answers = answers + (event.promptId to AnswerStatus(event.state, event.reason))
            is TransportEvent.Reply -> replies = addReply(replies, event.reply)
            TransportEvent.Revoked -> {
                revoked = true
                unpair()
            }
        }
    }

    private suspend fun keys(): PhoneKeys = keyLock.withLock {
        keys ?: withContext(Dispatchers.IO) { store.loadOrCreateKeys() }.also { keys = it }
    }

    private fun deviceName(): String =
        Settings.Global.getString(getApplication<Application>().contentResolver, Settings.Global.DEVICE_NAME)
            ?.takeIf { it.isNotBlank() } ?: Build.MODEL ?: "Phone"

    /** A pairing offer opened as a navide://pair link, waiting for the pairing screen. */
    var linkedOffer by mutableStateOf<PairOffer?>(null)
        private set

    /** Same offer as a scan would produce; ignored once paired or when not an offer. */
    fun offerLink(link: String?) {
        if (link == null || phase == Phase.Paired) return
        linkedOffer = parseOffer(link) ?: return
    }

    fun takeLinkedOffer(): PairOffer? = linkedOffer.also { linkedOffer = null }

    suspend fun startPairing(offer: PairOffer): PairSession = transport.pair(offer, keys(), deviceName())

    fun paired(c: Credential) {
        viewModelScope.launch {
            withContext(Dispatchers.IO) { store.saveCredential(c) }
            revoked = false
            credential = c
            phase = Phase.Paired
            transport.connect(c)
        }
    }

    fun unpair() {
        transport.disconnect()
        viewModelScope.launch {
            withContext(Dispatchers.IO) { store.clearCredential() }
            previous = null
            credential = null
            roster = emptyList()
            events = emptyList()
            latest = null
            sent = emptyList()
            prompts = emptyList()
            answers = emptyMap()
            replies = emptyList()
            phase = Phase.Unpaired
        }
    }

    fun resume() = transport.resume()

    fun dismissLatest() {
        latest = null
    }

    fun send(deviceId: String, pane: PaneSummary, text: String, mode: DispatchMode) {
        viewModelScope.launch {
            val k = keys()
            val msgKey = newNonce()
            sent = (listOf(SentMessage(msgKey, paneKey(deviceId, pane), text, mode, DispatchState.Pending, at = System.currentTimeMillis())) + sent)
                .take(MAX_SENT)
            transport.dispatch(DispatchRequest(msgKey, deviceId, pane.workspace, pane.name, text, mode), k)
        }
    }

    fun answer(prompt: Prompt, choice: AnswerChoice) {
        viewModelScope.launch {
            transport.answer(AnswerRequest(prompt.deviceId, prompt.promptId, choice, prompt.digest), keys())
        }
    }

    override fun onCleared() {
        unsubscribe()
        transport.disconnect()
    }
}
