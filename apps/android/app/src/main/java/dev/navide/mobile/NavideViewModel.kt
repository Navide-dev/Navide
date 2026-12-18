package dev.navide.mobile

import android.app.Application
import android.content.Context
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import dev.navide.mobile.cloud.CloudAccount
import dev.navide.mobile.cloud.CloudCredential
import dev.navide.mobile.cloud.CloudError
import dev.navide.mobile.cloud.CloudException
import dev.navide.mobile.cloud.createCloudTransport
import dev.navide.mobile.cloud.forgetAccountWidgets
import dev.navide.mobile.connection.AnswerRequest
import dev.navide.mobile.connection.ConnectionState
import dev.navide.mobile.connection.DispatchRequest
import dev.navide.mobile.connection.DispatchState
import dev.navide.mobile.connection.MockTransport
import dev.navide.mobile.connection.PairSession
import dev.navide.mobile.connection.ServerTransport
import dev.navide.mobile.connection.TransportEvent
import dev.navide.mobile.connection.VersionGate
import dev.navide.mobile.connection.tooOldDesktops
import dev.navide.mobile.connection.createTransport
import dev.navide.mobile.crypto.newNonce
import dev.navide.mobile.dispatch.AnswerChoice
import dev.navide.mobile.dispatch.DispatchMode
import dev.navide.mobile.i18n.StatusLabels
import dev.navide.mobile.identity.Credential
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.identity.SecureStore
import dev.navide.mobile.local.LOCAL_PREFS
import dev.navide.mobile.local.LocalPrefs
import dev.navide.mobile.local.ReplyReader
import dev.navide.mobile.local.alertFor
import dev.navide.mobile.local.playAlert
import dev.navide.mobile.model.AnswerState
import dev.navide.mobile.model.DesktopRoster
import dev.navide.mobile.model.capPerPane
import dev.navide.mobile.model.receiveReply
import dev.navide.mobile.ui.Appearance
import dev.navide.mobile.ui.applyNightMode
import dev.navide.mobile.model.PaneReply
import dev.navide.mobile.model.PaneSummary
import dev.navide.mobile.model.Prompt
import dev.navide.mobile.model.paneKey
import dev.navide.mobile.notifications.PaneEvent
import dev.navide.mobile.notifications.diffRosters
import dev.navide.mobile.pairing.PairOffer
import dev.navide.mobile.pairing.parseOffer
import dev.navide.mobile.connection.helloLocale
import dev.navide.mobile.settings.ConfirmCard
import dev.navide.mobile.settings.ConfirmDecision
import dev.navide.mobile.settings.SettingsController
import dev.navide.mobile.settings.SettingsState
import dev.navide.mobile.unpair.Unpairer
import dev.navide.mobile.widgets.AgentWidgetSync
import dev.navide.mobile.widgets.FakeWidgetRelay
import dev.navide.mobile.widgets.HeldAgentWidget
import dev.navide.mobile.widgets.NoWidgetRelay
import dev.navide.mobile.widgets.WidgetRelay
import dev.navide.mobile.widgets.WidgetRelayEvent
import dev.navide.mobile.widgets.WidgetQuota
import dev.navide.mobile.widgets.WidgetSyncController
import dev.navide.mobile.widgets.WidgetSyncProblem
import dev.navide.mobile.widgets.WidgetSyncStatus
import dev.navide.mobile.widgets.WidgetTicker
import dev.navide.mobile.widgets.appRoute
import dev.navide.mobile.widgets.glance.agentWidgetStore
import dev.navide.mobile.widgets.glance.refreshAgentWidgets
import dev.navide.mobile.widgets.glance.widgetResyncStatus
import java.util.Locale
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.serialization.Serializable

private const val MAX_EVENTS = 100
private const val MAX_SENT = 100
private const val APPEARANCE = "appearance"

/** Text the phone sent to a pane, with what became of it. */
@Serializable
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
    val transport = createTransport(app)
    val demo: MockTransport? = transport as? MockTransport

    /** What goes to a computer whose Navide is too old is held here; everything else passes. */
    private val gate = VersionGate(transport)
    val statusLabels = StatusLabels(app)
    private val store = SecureStore(app)
    private val main = Handler(Looper.getMainLooper())
    private val keyLock = Mutex()
    private var keys: PhoneKeys? = null
    private val local = app.getSharedPreferences(LOCAL_PREFS, Context.MODE_PRIVATE)

    /** History writes and the unpair wipe run in order, one at a time. */
    private val historyIo = Dispatchers.IO.limitedParallelism(1)
    private var keepHistory = false

    /** Status requests for messages restored as sending, until the first session is ready. */
    private var statusPending: List<Pair<String, List<String>>> = emptyList()
    private val statusAsked = mutableMapOf<String, List<String>>()

    /** This phone's own look; not shared with the computer. */
    var appearance by mutableStateOf(
        Appearance.entries.firstOrNull { it.name == local.getString(APPEARANCE, null) } ?: Appearance.System,
    )
        private set

    /** This phone's notification, text size and read-aloud choices; not shared with the computer. */
    var localPrefs by mutableStateOf(LocalPrefs.fromMap(local.all))
        private set
    val replyReader = ReplyReader(app)

    /** Debug builds, for screenshots: the in-app language list even where the phone has its own page. */
    var debugInAppLanguage = false

    var phase by mutableStateOf(Phase.Loading)
        private set
    var credential by mutableStateOf<Credential?>(null)
        private set
    var connection by mutableStateOf(ConnectionState.Offline)
        private set
    var roster by mutableStateOf<List<DesktopRoster>>(emptyList())
        private set

    /** The computers whose Navide is too old for this app, decided again on every roster. */
    val tooOld: Set<String> get() = tooOldDesktops(roster)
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

    /** Each paired computer's settings and open confirmation cards. */
    var settings by mutableStateOf(SettingsState())
        private set
    private val settingsControl = SettingsController(gate, requireSignature = demo == null, onState = { settings = it })

    /** The agent widgets this phone holds. */
    val agentWidgetStore = agentWidgetStore(app)
    var agentWidgets by mutableStateOf<List<HeldAgentWidget>>(emptyList())
        private set
    private val agentWidgetResync = widgetResyncStatus(app)

    /** The widgets need to sync again: the Agent widgets page says so at the top. */
    var agentWidgetsNeedResync by mutableStateOf(false)
        private set

    /** This phone needs to pair another computer: the Agent widgets page says so at the top. */
    var agentWidgetsNeedAnotherComputer by mutableStateOf(false)
        private set

    /** Agent widgets → Pair another computer. */
    fun pairAnotherComputer() {
        // Does nothing yet: an entry to pair another computer while paired is being designed.
    }

    /** Debug builds, for screenshots: puts the demo computer's widgets in or out of needing another computer. */
    fun debugNeedsAnotherComputer(on: Boolean) {
        if (!BuildConfig.DEBUG || demo == null) return
        viewModelScope.launch(widgetIo) { widgetControl.debugNeedsAnotherComputer(on) }
    }

    /** The widget sync and the relay it talks to run here, one step at a time. */
    private val widgetIo = Dispatchers.IO.limitedParallelism(1)

    /** The widget and account frames: the server session, or the demo computer's stand-in relay in debug builds. */
    private val widgetRelay: WidgetRelay = (transport as? ServerTransport)?.widgets
        ?: if (BuildConfig.DEBUG && demo != null) FakeWidgetRelay() else NoWidgetRelay
    private val widgetTicker = WidgetTicker { ms, block ->
        val job = viewModelScope.launch(widgetIo) {
            while (true) {
                delay(ms)
                block()
            }
        }
        val stop: () -> Unit = { job.cancel() }
        stop
    }
    private val widgetControl = WidgetSyncController(
        widgetRelay,
        widgetTicker,
        onStatus = { main.post { widgetSync = it } },
        onChanged = {
            main.post {
                reloadAgentWidgets()
                refreshAgentWidgets(getApplication())
            }
        },
        // The relay refused a widget frame and the account frames say signed out too: as for a 4401.
        onSignedOut = { accountSignedOut() },
    )

    /** The phoneId the running widget sync was made for; read and written on [widgetIo] only. */
    private var widgetSyncFor: String? = null
    private val unsubscribeWidgets = widgetRelay.subscribe { e ->
        viewModelScope.launch(widgetIo) { widgetControl.onEvent(e) }
        // A sign-out the relay did not hear is told now, on the session that carried its token.
        if (e is WidgetRelayEvent.Connection && e.connected) viewModelScope.launch(Dispatchers.IO) { cloudAccount.logOutPending() }
        // 4401 on a session without pairing: the account token no longer works.
        if (e is WidgetRelayEvent.Connection && !e.connected && e.signedIn == false) accountSignedOut()
    }

    /** The relay holds this phone as signed out: signed out here too, with nothing left to log out. */
    private fun accountSignedOut() {
        viewModelScope.launch {
            withContext(Dispatchers.IO) { cloudAccount.tokenRejected() }
            cloudChanged()
        }
    }

    /** The widget sync as data; the Agent widgets page shows its quota and "nothing from this account yet". */
    var widgetSync by mutableStateOf(WidgetSyncStatus())
        private set

    /** This phone's own Navide Cloud sign-in, apart from the pairing. */
    private val cloudAccount: CloudAccount = CloudAccount(createCloudTransport(transport as? ServerTransport) { cloudAccount.accountToken }, store) {
        stopWidgetSync()
        forgetAccountWidgets(agentWidgetStore, store::clearWidgetKeys)
    }
    var cloud by mutableStateOf<CloudCredential?>(cloudAccount.credential)
        private set
    var cloudBusy by mutableStateOf(false)
        private set

    /** Debug builds, for screenshots: the Navide Cloud page to open (signin, account, signout, delete, widgets). */
    var debugCloudScreen: String? = null

    /** Debug builds, for screenshots: the room the Agent widgets page shows (usage, widgetsFull, storageFull, both). */
    var debugWidgetSpace by mutableStateOf<String?>(null)

    /** Debug builds, for screenshots: the Agent widgets page says nothing came from this account yet. */
    var debugNoKey by mutableStateOf(false)

    /** The demo: what the widgets the phone holds take up, in bytes. */
    private var demoHeldBytes by mutableStateOf(0L)

    /** The widget sync as the Agent widgets page shows it. */
    val agentWidgetsSync: WidgetSyncStatus
        get() = if (BuildConfig.DEBUG && demo != null) {
            demoWidgetSync(widgetSync, agentWidgets.size.toLong(), demoHeldBytes, debugWidgetSpace, debugNoKey)
        } else {
            widgetSync
        }

    /** An in-app route a widget was tapped for (navide://…), waiting for the screen to open it. */
    var openRoute by mutableStateOf<String?>(null)
        private set

    /** The app language last sent in `mobile.hello`. */
    private var locale = helloLocale(Locale.getDefault())

    /** The language the app shows, for reading replies aloud. */
    var appLocale: Locale = Locale.getDefault()
        private set

    /** Tells each computer this phone unpaired, now or on a later start or connection. */
    private val unpairer = Unpairer(store) { pending, timeoutMs -> transport.unpair(pending, locale, timeoutMs) }

    private var previous: List<DesktopRoster>? = null
    private val unsubscribe = gate.subscribe { event -> main.post { handle(event) } }

    init {
        (transport as? ServerTransport)?.accountToken = { cloudAccount.accountToken }
        reloadAgentWidgets()
        viewModelScope.launch {
            val c = withContext(Dispatchers.IO) { store.loadCredential() }
            if (c != null) {
                val h = withContext(historyIo) { decodeHistory(store.loadHistory()) }
                sent = h.sent
                replies = h.replies
                statusPending = statusRequests(h.sent)
                keepHistory = true
                credential = c
                phase = Phase.Paired
                transport.connect(c, locale)
                runWidgetSync()
            } else {
                phase = Phase.Unpaired
                logOutPending()
            }
            sendUnpair()
        }
    }

    /** Frames from an earlier unpair that the relay has not taken yet. */
    private fun sendUnpair() {
        viewModelScope.launch(Dispatchers.IO) { unpairer.flush() }
    }

    private fun handle(event: TransportEvent) {
        when (event) {
            is TransportEvent.State -> {
                connection = event.state
                (widgetRelay as? FakeWidgetRelay)?.let { fake ->
                    val online = event.state == ConnectionState.Online
                    viewModelScope.launch(widgetIo) { if (online) fake.connect() else fake.disconnect() }
                }
                if (event.state == ConnectionState.Online) askStatuses()
                if (event.state == ConnectionState.Online) sendUnpair()
                if (event.state == ConnectionState.Online) credential?.let(settingsControl::refresh) else settingsControl.offline()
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
                    alertFor(fresh, localPrefs)?.let {
                        latest = it
                        playAlert(getApplication(), localPrefs)
                    }
                }
            }
            is TransportEvent.Dispatch -> {
                sent = sent.map {
                    if (it.msgKey == event.msgKey) it.copy(state = event.state, reason = event.reason) else it
                }
                saveHistory()
            }
            is TransportEvent.PromptOpened -> prompts = prompts.filter { it.promptId != event.prompt.promptId } + event.prompt
            is TransportEvent.PromptCleared -> prompts = prompts.filterNot { it.promptId == event.promptId && it.deviceId == event.deviceId }
            is TransportEvent.Answer -> answers = answers + (event.promptId to AnswerStatus(event.state, event.reason))
            is TransportEvent.Reply -> {
                val isNew = replies.none { it.replyId == event.reply.replyId }
                if (isNew && localPrefs.readAloud) replyReader.speak(event.reply.text, localPrefs, appLocale)
                val acks = mutableListOf<String>()
                replies = receiveReply(replies, event.reply) { acks += it }
                // Acknowledged only once kept, so a reply is never lost between the two.
                saveHistory { acks.forEach(transport::ackReply) }
            }
            is TransportEvent.DispatchStatuses -> if (statusAsked.remove(event.reqId) != null) {
                sent = applyStatuses(sent, event.items)
                saveHistory()
            }
            is TransportEvent.RequestError -> {
                val keys = statusAsked.remove(event.reqId)
                if (keys == null) settingsControl.handle(event)
                if (keys != null && event.code == "desktop_offline") {
                    sent = markUnknown(sent, keys)
                    saveHistory()
                }
            }
            is TransportEvent.SettingsView, is TransportEvent.SettingsSetResult, is TransportEvent.SettingsActionResult,
            is TransportEvent.Confirm, is TransportEvent.ConfirmCleared, is TransportEvent.ConfirmAnswerResult,
            -> settingsControl.handle(event)
            TransportEvent.Revoked -> {
                revoked = true
                forget { store.clearCredential() }
            }
        }
    }

    /** Once per launch: ask each computer about the messages that were still sending when the app stopped. */
    private fun askStatuses() {
        val requests = statusPending
        statusPending = emptyList()
        for ((deviceId, msgKeys) in requests) {
            val reqId = newNonce()
            statusAsked[reqId] = msgKeys
            transport.dispatchStatus(reqId, deviceId, msgKeys)
        }
    }

    private fun saveHistory(then: () -> Unit = {}) {
        if (!keepHistory) return
        val raw = encodeHistory(History(sent, replies))
        viewModelScope.launch {
            withContext(historyIo) { store.saveHistory(raw) }
            then()
        }
    }

    fun chooseAppearance(value: Appearance) {
        appearance = value
        local.edit().putString(APPEARANCE, value.name).apply()
        value.applyNightMode(getApplication())
    }

    fun updateLocalPrefs(value: LocalPrefs) {
        localPrefs = value
        local.edit().apply {
            for ((k, v) in value.toMap()) {
                when (v) {
                    null -> remove(k)
                    is Boolean -> putBoolean(k, v)
                    is Float -> putFloat(k, v)
                    else -> putString(k, v.toString())
                }
            }
        }.apply()
    }

    fun previewVoice(text: String) = replyReader.speak(text, localPrefs, appLocale)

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
            withContext(Dispatchers.IO) {
                unpairer.forget(c.desktops.map { it.deviceId })
                store.saveCredential(c)
            }
            keepHistory = true
            revoked = false
            credential = c
            phase = Phase.Paired
            transport.connect(c, locale)
            runWidgetSync()
        }
    }

    /**
     * Runs the widget sync while this phone is paired and signed in to Navide
     * Cloud: with K it catches up, without it asks a paired computer for one.
     */
    private fun runWidgetSync() {
        val c = credential
        val signedIn = cloud != null
        viewModelScope.launch(widgetIo) {
            (widgetRelay as? FakeWidgetRelay)?.signedIn = signedIn
            if (c == null || !signedIn) {
                widgetControl.stop()
                widgetSyncFor = null
                return@launch
            }
            if (widgetSyncFor == c.phoneId) return@launch
            val k = keys()
            widgetControl.start(
                AgentWidgetSync(
                    agentWidgetStore,
                    c.phoneId,
                    { c.desktops },
                    k::sign,
                    store::loadWidgetKey,
                    store::saveWidgetKey,
                    store::loadOrCreateWidgetExchangeKey,
                ),
            )
            widgetSyncFor = c.phoneId
        }
    }

    /** Signing out, deleting the account or unpairing: the sync stops and K leaves memory before anything else is cleared. */
    private suspend fun stopWidgetSync() = withContext(widgetIo) {
        widgetControl.stop()
        widgetSyncFor = null
    }

    /** The user unpaired: every computer is told, and nothing of the pairing stays but those frames until sent. */
    fun unpair() {
        val c = credential ?: return
        forget {
            unpairer.begin(c, keys(), System.currentTimeMillis(), ::newNonce)
            sendUnpair()
        }
    }

    /** Clears the pairing on this phone; [wipe] runs after pending history writes. */
    private fun forget(wipe: suspend () -> Unit) {
        gate.disconnect()
        keepHistory = false
        viewModelScope.launch {
            stopWidgetSync()
            withContext(historyIo) { wipe() }
            previous = null
            statusPending = emptyList()
            statusAsked.clear()
            credential = null
            roster = emptyList()
            events = emptyList()
            latest = null
            sent = emptyList()
            prompts = emptyList()
            answers = emptyMap()
            replies = emptyList()
            settingsControl.clear()
            phase = Phase.Unpaired
            logOutPending()
        }
    }

    fun resume() {
        transport.resume()
        sendUnpair()
    }

    fun dismissLatest() {
        latest = null
    }

    fun send(deviceId: String, pane: PaneSummary, text: String, mode: DispatchMode) {
        viewModelScope.launch {
            val k = keys()
            val msgKey = newNonce()
            sent = capPerPane(
                listOf(SentMessage(msgKey, paneKey(deviceId, pane), text, mode, DispatchState.Pending, at = System.currentTimeMillis())) + sent,
                MAX_SENT,
            ) { it.paneKey }
            saveHistory()
            gate.dispatch(DispatchRequest(msgKey, deviceId, pane.workspace, pane.name, text, mode), k)
        }
    }

    fun answer(prompt: Prompt, choice: AnswerChoice) {
        viewModelScope.launch {
            gate.answer(AnswerRequest(prompt.deviceId, prompt.promptId, choice, prompt.digest), keys())
        }
    }

    /** The app language changed: a new `mobile.hello` so the computer words its settings in it. */
    fun localeChanged(value: Locale) {
        appLocale = value
        val tag = helloLocale(value)
        if (tag == locale) return
        locale = tag
        credential?.let { transport.connect(it, tag) }
    }

    fun setSetting(deviceId: String, id: String, rowId: String, valueJson: String, noteKey: String) {
        viewModelScope.launch { settingsControl.set(deviceId, id, rowId, valueJson, noteKey, keys()) }
    }

    fun runAction(deviceId: String, actionId: String, rowId: String, noteKey: String) {
        viewModelScope.launch { settingsControl.action(deviceId, actionId, rowId, noteKey, keys()) }
    }

    fun createShare(deviceId: String, actionId: String, target: String, noteKey: String) {
        viewModelScope.launch { settingsControl.createShare(deviceId, actionId, target, noteKey, keys()) }
    }

    fun answerCard(card: ConfirmCard, decision: ConfirmDecision, selected: List<String>? = null) {
        viewModelScope.launch { settingsControl.answer(card, decision, keys(), selected) }
    }

    fun expireCards() = settingsControl.expire(System.currentTimeMillis())

    fun reloadAgentWidgets() {
        viewModelScope.launch {
            agentWidgets = withContext(Dispatchers.IO) { agentWidgetStore.held() }
            if (BuildConfig.DEBUG && demo != null) demoHeldBytes = withContext(Dispatchers.IO) { agentWidgetStore.heldBytes() }
            agentWidgetsNeedResync = withContext(Dispatchers.IO) { agentWidgetResync.needsResync }
            agentWidgetsNeedAnotherComputer = withContext(Dispatchers.IO) { agentWidgetResync.needsAnotherComputer }
        }
    }

    /** Removes a widget from this phone and from the home screen, and tells the account when the sync runs. */
    fun removeAgentWidget(id: String) {
        viewModelScope.launch {
            agentWidgets = withContext(widgetIo) {
                if (widgetControl.sync != null) widgetControl.remove(id) else agentWidgetStore.remove(id)
                agentWidgetStore.held()
            }
            refreshAgentWidgets(getApplication())
        }
    }

    private fun cloudCall(block: suspend () -> Unit, done: (CloudError?) -> Unit) {
        if (cloudBusy) return
        cloudBusy = true
        viewModelScope.launch {
            val error = try {
                withContext(Dispatchers.IO) { block() }
                null
            } catch (e: CloudException) {
                e.error
            }
            cloudBusy = false
            cloudChanged()
            done(error)
        }
    }

    private fun cloudChanged() {
        val signedOut = cloud != null && cloudAccount.credential == null
        cloud = cloudAccount.credential
        runWidgetSync()
        if (signedOut) {
            reloadAgentWidgets()
            refreshAgentWidgets(getApplication())
        }
    }

    /** Not paired: a sign-out the relay did not hear goes on a session of the account's own. */
    private fun logOutPending() {
        viewModelScope.launch(Dispatchers.IO) { cloudAccount.logOutPending() }
    }

    fun cloudSignIn(email: String, password: String, done: (CloudError?) -> Unit) = cloudCall({ cloudAccount.signIn(email, password) }, done)

    fun cloudSignOut() = cloudCall({ cloudAccount.signOut() }) {}

    fun cloudDelete(password: String, done: (CloudError?) -> Unit) = cloudCall({ cloudAccount.deleteAccount(password) }, done)

    /** A link a widget opened; only the routes a widget may lead to are kept. */
    fun openLink(link: String?) {
        openRoute = link?.let(::appRoute) ?: return
    }

    fun routeOpened() {
        openRoute = null
    }

    override fun onCleared() {
        unsubscribe()
        unsubscribeWidgets()
        transport.disconnect()
        replyReader.shutdown()
    }
}

/**
 * The demo in debug builds. Its stand-in relay holds no keys, so it answers a
 * key request with `not_found`; the demo computer stands for a working computer
 * of the same account, so the page never says nothing came from it, and the
 * room counts what the phone holds. For screenshots: a made-up room, and
 * "nothing from this account yet" on purpose.
 */
internal fun demoWidgetSync(status: WidgetSyncStatus, held: Long, heldBytes: Long, space: String?, noKey: Boolean): WidgetSyncStatus {
    val limit = 5_000_000L
    val demo = status.copy(
        problems = status.problems - WidgetSyncProblem.NoKeyFromAccount,
        quota = status.quota?.copy(usedWidgets = held, usedStorageBytes = heldBytes),
    )
    var s = when (space) {
        "usage" -> demo.copy(quota = WidgetQuota(limit, 10, 30, limit * 62 / 100, 8), quotaFull = emptySet())
        "widgetsFull" -> demo.copy(quota = WidgetQuota(limit, 10, 30, limit * 71 / 100, 10), quotaFull = setOf("widgets"))
        "storageFull" -> demo.copy(quota = WidgetQuota(limit, 10, 30, limit, 7), quotaFull = setOf("storage"))
        "both" -> demo.copy(quota = WidgetQuota(limit, 10, 30, limit, 10), quotaFull = setOf("widgets", "storage"))
        else -> demo
    }
    if (noKey) s = s.copy(problems = s.problems + WidgetSyncProblem.NoKeyFromAccount)
    return s
}
