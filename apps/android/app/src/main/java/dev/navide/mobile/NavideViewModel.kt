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
import androidx.work.WorkManager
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
import dev.navide.mobile.connection.E2E_UNAVAILABLE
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
import dev.navide.mobile.e2e.E2eRead
import dev.navide.mobile.e2e.PhoneE2e
import dev.navide.mobile.e2e.e2eNotes
import dev.navide.mobile.e2e.store.E2eStore
import dev.navide.mobile.i18n.StatusLabels
import dev.navide.mobile.identity.Credential
import dev.navide.mobile.identity.PairedDesktop
import dev.navide.mobile.identity.addPairing
import dev.navide.mobile.identity.credentialFor
import dev.navide.mobile.identity.pairedDesktops
import dev.navide.mobile.identity.PhoneKeyCache
import dev.navide.mobile.unpair.PairingDrops
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.identity.SecureStore
import dev.navide.mobile.local.LOCAL_PREFS
import dev.navide.mobile.local.LocalPrefs
import dev.navide.mobile.local.ReplyReader
import dev.navide.mobile.local.alertFor
import dev.navide.mobile.local.appLanguageFor
import dev.navide.mobile.local.inPickedLanguage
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
import dev.navide.mobile.push.PushHub
import dev.navide.mobile.push.pushRosterStore
import dev.navide.mobile.push.pushKinds
import dev.navide.mobile.push.pushLocale
import dev.navide.mobile.push.pushTransport
import dev.navide.mobile.connection.helloLocale
import dev.navide.mobile.settings.ConfirmCard
import dev.navide.mobile.settings.ConfirmDecision
import dev.navide.mobile.settings.SettingsController
import dev.navide.mobile.settings.SettingsState
import dev.navide.mobile.unpair.Unpairer
import dev.navide.mobile.widgets.FakeWidgetRelay
import dev.navide.mobile.widgets.HeldAgentWidget
import dev.navide.mobile.widgets.NoWidgetRelay
import dev.navide.mobile.widgets.WidgetPushRegistration
import dev.navide.mobile.widgets.WidgetRelay
import dev.navide.mobile.widgets.WidgetRelayEvent
import dev.navide.mobile.widgets.WidgetQuota
import dev.navide.mobile.widgets.WidgetSyncController
import dev.navide.mobile.widgets.WidgetSyncProblem
import dev.navide.mobile.widgets.WidgetSyncStatus
import dev.navide.mobile.widgets.WidgetTicker
import dev.navide.mobile.widgets.WidgetWrites
import dev.navide.mobile.widgets.WIDGET_CATCH_UP_WORK
import dev.navide.mobile.widgets.appRoute
import dev.navide.mobile.widgets.markNeedsAnotherComputer
import dev.navide.mobile.widgets.unknownComputerCards
import dev.navide.mobile.widgets.widgetSyncOn
import dev.navide.mobile.widgets.widgetAccountScope
import dev.navide.mobile.widgets.widgetSyncScope
import dev.navide.mobile.widgets.glance.agentWidgetStore
import dev.navide.mobile.widgets.glance.refreshAgentWidgets
import dev.navide.mobile.widgets.glance.widgetResyncStatus
import java.util.Locale
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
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

/** Runs [write], then [then] only once it is on disk: a write that throws (a failed commit) skips it. */
internal suspend fun afterWritten(write: suspend () -> Unit, then: () -> Unit): Boolean {
    try {
        write()
    } catch (e: CancellationException) {
        throw e
    } catch (_: Exception) {
        return false
    }
    then()
    return true
}

/** App-wide state: the credential, the live roster and in-app notifications. */
class NavideViewModel(app: Application) : AndroidViewModel(app) {
    val transport = createTransport(app)
    val demo: MockTransport? = transport as? MockTransport

    /** What goes to a computer whose Navide is too old is held here; everything else passes. */
    private val gate = VersionGate(transport)
    val statusLabels = StatusLabels(app)
    private val store = SecureStore(app)

    /** This phone's E2E key and pins: the main app only, never widget code. */
    private val e2eStore by lazy { E2eStore.open(app) }
    private val main = Handler(Looper.getMainLooper())
    /** Computers leaving one at a time, written in order. */
    private val drops = PairingDrops()
    private val keyCache = PhoneKeyCache.shared(app).also { PhoneKeyCache.markPairingsLost = { E2eStore.open(app).markAllLost() } }
    private val local = app.getSharedPreferences(LOCAL_PREFS, Context.MODE_PRIVATE)

    /** History writes and the unpair wipe run in order, one at a time. */
    private val historyIo = Dispatchers.IO.limitedParallelism(1)

    /** The panes a push is named by while the app is not running; written on [historyIo]. */
    private val pushRoster = pushRosterStore(app)
    private var keepHistory = false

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
    /** Every credential this phone holds, one per computer, in pairing order. */
    var pairings by mutableStateOf<List<Credential>>(emptyList())
        private set

    /** The first credential. */
    val credential: Credential? get() = pairings.firstOrNull()

    /** Every paired computer, each once. */
    val pairedComputers: List<PairedDesktop> get() = pairedDesktops(pairings)

    /**
     * Computers that removed this phone while others stay paired, by name, for
     * a notice in Settings. Kept in memory only: gone the next time the app opens.
     */
    var removedComputers by mutableStateOf<List<String>>(emptyList())
        private set
    var connection by mutableStateOf(ConnectionState.Offline)
        private set
    var roster by mutableStateOf<List<DesktopRoster>>(emptyList())
        private set

    /** The computers whose Navide is too old for this app, decided again on every roster. */
    val tooOld: Set<String> get() = tooOldDesktops(roster)

    /** Computers reached in the clear (no verified E2E key), decided again on every roster. */
    var e2eOld by mutableStateOf<Set<String>>(emptySet())
        private set

    /** Pinned computers whose E2E key changed outside a signed rotation: they need pairing again. */
    var e2eKeyChanged by mutableStateOf<Set<String>>(emptySet())
        private set

    /** Computers whose pin cannot be read now: nothing is sent to them. */
    var e2eUnreadable by mutableStateOf<Set<String>>(emptySet())
        private set

    /** The E2E store was rebuilt from damaged data: a notice on the Settings page until dismissed. */
    var e2eRebuilt by mutableStateOf(false)
        private set

    fun dismissE2eRebuilt() {
        e2eRebuilt = false
        if (demo != null) {
            debugE2eRebuilt = false
            return
        }
        viewModelScope.launch(Dispatchers.IO) { runCatching { e2eStore.dismissRebuiltNotice() } }
    }

    private var e2eNotes: Job? = null

    /** The notes on each computer's row, from [event]; the pins are read off the main thread. */
    private fun refreshE2eNotes(event: TransportEvent.Roster) {
        e2eNotes?.cancel()
        e2eNotes = viewModelScope.launch {
            val pins = withContext(Dispatchers.IO) { event.desktops.associate { it.deviceId to pinState(it.deviceId) } }
            e2eRebuilt = if (demo != null) debugE2eRebuilt else withContext(Dispatchers.IO) { runCatching { e2eStore.rebuiltNotice() }.getOrDefault(false) }
            val notes = e2eNotes(event.desktops, event.offline, pins)
            e2eOld = notes.old
            e2eUnreadable = notes.unreadable
            e2eKeyChanged = if (demo != null && debugDesktopKeyChanged) {
                event.desktops.map { it.deviceId }.toSet()
            } else {
                event.keyChanged + pins.filterValues { it == E2eRead.Lost }.keys
            }
        }
    }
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

    /** Computers this phone has not paired with that signed widgets: the Agent widgets page shows a card for each. */
    var agentWidgetsUnknownComputers by mutableStateOf(0)
        private set

    /** The pairing screen is open over the app to pair another computer. */
    var pairingAnother by mutableStateOf(false)
        private set

    /** Settings → Pair Another Computer, and Agent widgets → Pair another computer. */
    fun pairAnotherComputer() {
        pairingAnother = true
    }

    /** The pairing screen for another computer closed (back, cancel or done). */
    fun closePairAnother() {
        pairingAnother = false
        linkedOffer = null
    }

    /** Debug builds, for screenshots: puts the demo computer's widgets in or out of needing another computer. */
    fun debugNeedsAnotherComputer(on: Boolean) {
        if (!BuildConfig.DEBUG || demo == null) return
        viewModelScope.launch(widgetIo) { WidgetWrites.write { widgetControl.debugNeedsAnotherComputer(on) } }
    }

    /** Debug builds, for screenshots: marks widget [id] as from a computer not paired yet; null clears the marks. */
    fun debugUnknownComputer(id: String?) {
        if (!BuildConfig.DEBUG || demo == null) return
        viewModelScope.launch(widgetIo) { WidgetWrites.write { widgetControl.debugUnknownComputer(id) } }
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
                WidgetWrites.write(block)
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

    /** The last [TransportEvent.WidgetCarrier]; null until the connections said (the demo never does). */
    private var carrier: TransportEvent.WidgetCarrier? = null

    /** A credential just paired next to others while signed in: the sync resets once its computers are pinned. */
    private var resetAfterPairing: String? = null

    /**
     * The computers whose widgets this phone takes: the carrying credential's
     * first, then those of every other credential that may be on the same
     * account. Read by the sync on [widgetIo].
     */
    @Volatile
    private var widgetDesktops: List<PairedDesktop> = emptyList()

    /** The computers a new account signing key may come from (see [runWidgetSync]); read by the sync on [widgetIo]. */
    @Volatile
    private var widgetAccountComputers: List<PairedDesktop> = emptyList()
    private val unsubscribeWidgets = widgetRelay.subscribe { e ->
        viewModelScope.launch(widgetIo) { WidgetWrites.write { widgetControl.onEvent(e) } }
        // A sign-out the relay did not hear is told now, on the session that carried its token.
        if (e is WidgetRelayEvent.Connection && e.connected) viewModelScope.launch(Dispatchers.IO) { runCatching { cloudAccount.logOutPending() } }
        // 4401 on a session without pairing: the account token no longer works.
        if (e is WidgetRelayEvent.Connection && !e.connected && e.signedIn == false) accountSignedOut()
    }

    /** The relay holds this phone as signed out: signed out here too, with nothing left to log out. */
    private fun accountSignedOut() {
        viewModelScope.launch {
            withContext(Dispatchers.IO) { runCatching { cloudAccount.tokenRejected() } }
            cloudChanged()
        }
    }

    /** The widget sync as data; the Agent widgets page shows its quota and "nothing from this account yet". */
    var widgetSync by mutableStateOf(WidgetSyncStatus())
        private set

    /** This phone's own Navide Cloud sign-in, apart from the pairing. */
    private val cloudAccount: CloudAccount = CloudAccount(createCloudTransport(transport as? ServerTransport) { cloudAccount.accountToken }, store) {
        stopWidgetSync()
        WidgetWrites.write { forgetAccountWidgets(agentWidgetStore, store::clearWidgetKeys) }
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

    /** Debug builds, for screenshots: the demo computer is reached without E2E. */
    var debugDesktopNoE2e by mutableStateOf(false)

    /** Debug builds, for screenshots: the demo computer's E2E key changed and it needs pairing again. */
    var debugDesktopKeyChanged by mutableStateOf(false)

    /** Debug builds, for screenshots: the demo computer's pin cannot be read. */
    var debugPinUnreadable by mutableStateOf(false)

    /** Debug builds, for screenshots: the E2E store was rebuilt from damaged data. */
    var debugE2eRebuilt = false
        set(value) {
            field = value
            e2eRebuilt = value
        }

    /**
     * The pairing with [deviceId]'s pin, read from the store (off the main thread);
     * the demo computer's is pinned unless [debugDesktopNoE2e] or [debugPinUnreadable].
     */
    private fun pinState(deviceId: String): E2eRead<Any> {
        if (demo != null) {
            return when {
                debugPinUnreadable -> E2eRead.Unreadable
                debugDesktopNoE2e -> E2eRead.Absent
                else -> E2eRead.Value(Unit)
            }
        }
        val phoneId = pairings.firstOrNull { c -> c.desktops.any { it.deviceId == deviceId } }?.phoneId ?: return E2eRead.Absent
        return runCatching { e2eStore.loadPin(phoneId) }.getOrDefault(E2eRead.Unreadable)
    }

    /** A pin goes with its pairing: unpairing drops it; pairing again gets a new phoneId and none. */
    private fun keepE2ePins(left: List<Credential>) {
        if (demo != null) return
        val ids = left.map { it.phoneId }.toSet()
        viewModelScope.launch(Dispatchers.IO) { runCatching { e2eStore.keepPins(ids) } }
    }

    /** Debug builds, for screenshots: Settings without the demo's own rows. */
    var debugHideDemo by mutableStateOf(false)

    /** Debug builds, for screenshots: the demo shows a second paired computer named [name] (not saved, never connected). */
    fun debugSecondComputer(name: String) {
        if (!BuildConfig.DEBUG || demo == null || pairings.isEmpty()) return
        val id = "demo-second"
        if (pairings.any { c -> c.desktops.any { it.deviceId == id } }) return
        pairings = pairings + Credential("demo-phone-2", "demo-" + newNonce(), listOf(PairedDesktop(id, name, "", newNonce())))
    }

    /** Debug builds, for screenshots: Settings says [name] removed this phone. */
    fun debugRemovedComputer(name: String) {
        if (!BuildConfig.DEBUG || demo == null) return
        removedComputers = removedComputers + name
    }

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

    /** A token went to the relay; until then every ready connection tries again. */
    @Volatile
    private var pushSent = false

    /** Keeps the relay told about this phone's push token, from the first ready connection on. */
    private val pushRegistration = WidgetPushRegistration(
        pushTransport(app),
        { pushLocale(appLanguageFor(appLocale)?.tag) },
        { frame ->
            pushSent = true
            transport.registerPush(frame)
        },
        { pushKinds(localPrefs) },
    )

    private var pushJob: Job? = null

    /** Sends the token now and on every new one; a start still waiting for its token gives way. */
    private fun registerPush() {
        pushJob?.cancel()
        pushJob = viewModelScope.launch { pushRegistration.start() }
    }

    /** Just paired: the screen asks to allow notifications (Android 13 and later). */
    var askNotifications by mutableStateOf(false)
        private set

    fun notificationsAsked() {
        askNotifications = false
    }

    private var previous: List<DesktopRoster>? = null
    private val unsubscribe = gate.subscribe { event -> main.post { handle(event) } }

    init {
        // A widget push while the app runs: reconnect now, and the widget sync catches up once ready
        // (at once when still connected). The app's own connection: no second one is opened.
        PushHub.sync = {
            main.post { resume() }
            viewModelScope.launch(widgetIo) { WidgetWrites.write { widgetControl.syncNow() } }
        }
        (transport as? ServerTransport)?.accountToken = { cloudAccount.accountToken }
        (transport as? ServerTransport)?.e2e = PhoneE2e(
            { keyCache.get() ?: error("phone key unavailable") },
            { e2eStore.loadOrCreateKey() },
            { e2eStore.loadPin(it) },
            { id, pin -> e2eStore.savePin(id, pin) },
        ) { app.inPickedLanguage().getString(R.string.e2e_unreadable) }
        // The app is open: a background catch-up still queued or running gives way before the first sync.
        WorkManager.getInstance(app).cancelUniqueWork(WIDGET_CATCH_UP_WORK)
        reloadAgentWidgets()
        viewModelScope.launch {
            val all = withContext(Dispatchers.IO) { store.loadCredentials() }
            if (all.isNotEmpty()) {
                val h = withContext(historyIo) { decodeHistory(store.loadHistory()) }
                sent = h.sent
                replies = h.replies
                keepHistory = true
                pairings = all
                keepE2ePins(all)
                phase = Phase.Paired
                transport.connect(all, locale)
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
        viewModelScope.launch(Dispatchers.IO) { runCatching { unpairer.flush() } }
    }

    private fun handle(event: TransportEvent) {
        when (event) {
            is TransportEvent.State -> {
                connection = event.state
                if (event.state == ConnectionState.Online && !pushSent) registerPush()
                (widgetRelay as? FakeWidgetRelay)?.let { fake ->
                    val online = event.state == ConnectionState.Online
                    viewModelScope.launch(widgetIo) { if (online) fake.connect() else fake.disconnect() }
                }
            }
            is TransportEvent.PairingState -> {
                val c = pairings.firstOrNull { it.phoneId == event.phoneId } ?: return
                val ids = c.desktops.map { it.deviceId }.toSet()
                if (event.state == ConnectionState.Online) {
                    askStatuses(ids)
                    sendUnpair()
                    settingsControl.refresh(c)
                } else {
                    settingsControl.offline(ids)
                    // A fresh connection starts a fresh baseline, so a reconnect never
                    // replays changes that happened while the phone was away.
                    previous = previous?.filterNot { it.deviceId in ids }
                    // Open prompts are sent again once the connection is ready.
                    prompts = prompts.filterNot { it.deviceId in ids }
                }
            }
            is TransportEvent.WidgetCarrier -> {
                carrier = event
                runWidgetSync()
                // Its computers are pinned now: widgets it signed that were skipped before come back.
                if (resetAfterPairing != null && resetAfterPairing in event.pinned) {
                    resetAfterPairing = null
                    viewModelScope.launch(widgetIo) { WidgetWrites.write { widgetControl.resetSync() } }
                }
                if (event.otherAccountOnly && cloud != null) needsAnotherComputer()
            }
            is TransportEvent.Roster -> {
                val fresh = diffRosters(previous, event.desktops)
                // A computer whose connection is down is shown offline, never compared.
                previous = event.desktops.filterNot { it.deviceId in event.offline }
                roster = event.desktops
                val paired = pairings
                viewModelScope.launch(historyIo) { pushRoster.synced(paired, event.desktops) }
                refreshE2eNotes(event)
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
            is TransportEvent.Revoked -> {
                val gone = pairings.firstOrNull { it.phoneId == event.phoneId } ?: return
                val pending = drops.pendingIds()
                val left = pairings.filterNot { it == gone || it.phoneId in pending }
                if (left.isEmpty()) {
                    // The last one: back to the pairing screen, and the widgets say to pair another computer.
                    revoked = true
                    forget {
                        store.clearCredential()
                        WidgetWrites.write { markNeedsAnotherComputer(agentWidgetStore.directory) }
                        refreshWidgetFaces()
                    }
                } else {
                    dropPairing(gone, byUser = false)
                }
            }
        }
    }

    /**
     * Each time a connection comes up: ask its computers about the messages
     * still sending, from before the app stopped or before the connection dropped.
     */
    private fun askStatuses(deviceIds: Set<String>) {
        val requests = statusRequests(sent.filter { it.deviceId() in deviceIds })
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
            // Not written: nothing that waits on it being kept (a reply's ack) goes.
            if (withContext(historyIo) { runCatching { store.saveHistory(raw) } }.isSuccess) then()
        }
    }

    fun chooseAppearance(value: Appearance) {
        appearance = value
        local.edit().putString(APPEARANCE, value.name).apply()
        value.applyNightMode(getApplication())
    }

    fun updateLocalPrefs(value: LocalPrefs) {
        val kinds = pushKinds(localPrefs)
        localPrefs = value
        // The relay is told which kinds to push; nothing waits for its answer.
        if (pushSent && pushKinds(value) != kinds) registerPush()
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

    /** For paths that already treat a throw as a failure (pairing, unpairing). */
    private suspend fun keys(): PhoneKeys = phoneKeys() ?: error("phone key unavailable")

    /** Null while the key cannot be read or saved; the next call tries again. */
    private suspend fun phoneKeys(): PhoneKeys? = withContext(Dispatchers.IO) { keyCache.get() }

    private fun deviceName(): String =
        Settings.Global.getString(getApplication<Application>().contentResolver, Settings.Global.DEVICE_NAME)
            ?.takeIf { it.isNotBlank() } ?: Build.MODEL ?: "Phone"

    /** A pairing offer opened as a navide://pair link, waiting for the pairing screen. */
    var linkedOffer by mutableStateOf<PairOffer?>(null)
        private set

    /** Same offer as a scan would produce; ignored when not an offer. Once paired it opens the pairing screen for another computer. */
    fun offerLink(link: String?) {
        if (link == null) return
        linkedOffer = parseOffer(link) ?: return
        if (phase == Phase.Paired) pairingAnother = true
    }

    fun takeLinkedOffer(): PairOffer? = linkedOffer.also { linkedOffer = null }

    suspend fun startPairing(offer: PairOffer): PairSession = transport.pair(offer, keys(), deviceName())

    /**
     * A computer trusted this phone: its credential joins the others. The same
     * computer paired again replaces its old credential, which is unpaired.
     * When it cannot be written, nothing changes on screen and [notSaved] runs.
     */
    fun paired(c: Credential, notSaved: () -> Unit = {}) {
        viewModelScope.launch { drops.serialized { pairedNow(c, notSaved) } }
    }

    /** Inside [PairingDrops.serialized]: removals still pending are written first, then the pairing. */
    private suspend fun pairedNow(c: Credential, notSaved: () -> Unit) {
        writeDrops()
        val another = pairings.isNotEmpty()
        val added = addPairing(pairings, c)
        // Before it connects: pins lost to damaged data do not cover a pairing made now.
        if (demo == null) withContext(Dispatchers.IO) { runCatching { e2eStore.repaired(c.phoneId) } }
        val saved = withContext(historyIo) {
            runCatching {
                if (added.replaced.isEmpty()) store.saveCredentials(added.credentials)
                else unpairer.replace(added.replaced, added.credentials, keys(), System.currentTimeMillis(), ::newNonce)
            }
        }.isSuccess
        if (!saved) return notSaved()
        // Paired again: its computers leave this phone's own `removed`.
        val ids = c.desktops.map { it.deviceId }.toSet()
        withContext(widgetIo) {
            runCatching { store.saveWidgetRemoved(store.loadWidgetRemoved() - ids) }
            widgetControl.repaired(ids)
        }
        keepHistory = true
        revoked = false
        askNotifications = true
        pairings = added.credentials
        keepE2ePins(added.credentials)
        phase = Phase.Paired
        // Another computer that may be on the account: read the widgets again once it is pinned.
        if (another && cloud != null) resetAfterPairing = c.phoneId
        transport.connect(added.credentials, locale)
        if (added.replaced.isNotEmpty()) sendUnpair()
        runWidgetSync()
    }

    /**
     * Unpairs one computer only; the others stay. No screen offers it yet: a
     * button per computer waits for the user's decision.
     */
    fun unpairComputer(deviceId: String) {
        // Computers already leaving do not count as staying; the one asked for again does.
        val pending = drops.pendingIds()
        val step = unpairOneStep(pairings.filter { it.phoneId !in pending || it.desktops.any { d -> d.deviceId == deviceId } }, deviceId)
        if (step == UnpairOneStep.All) return unpair()
        val (gone, _) = (step as? UnpairOneStep.One) ?: return
        dropPairing(gone, byUser = true)
    }

    /**
     * A computer removed this phone ([byUser] false), or the user unpaired one,
     * and other computers stay paired: only [gone] goes, with its conversations.
     */
    private fun dropPairing(gone: Credential, byUser: Boolean) {
        unpairNotSavedFor = unpairNotSavedFor - gone.desktops.map { it.deviceId }.toSet()
        drops.add(gone, byUser)
        viewModelScope.launch { drops.serialized { writeDrops() } }
    }

    /** A removal not written yet: tried again when the app comes back (a pairing writes it first too). */
    private fun retryDrops() {
        if (drops.pendingIds().isEmpty()) return
        viewModelScope.launch { drops.serialized { writeDrops() } }
    }

    /**
     * Inside [PairingDrops.serialized]: every pending removal, against the
     * pairings now. Only once what stays is on disk does the screen change; a
     * failed write keeps each one, on screen and with its pin, with a note under it.
     */
    private suspend fun writeDrops() {
        var written: PairingDrops.Written? = null
        val ok = afterWritten({
            written = drops.writePending(pairings) { left, told ->
                withContext(historyIo) {
                    if (told.isEmpty()) store.saveCredentials(left)
                    else unpairer.replace(told, left, keys(), System.currentTimeMillis(), ::newNonce)
                }
            }
        }) { written?.let { keepE2ePins(it.left) } }
        if (!ok) {
            val pending = drops.pendingIds()
            unpairNotSavedFor = unpairNotSavedFor + pairings.filter { it.phoneId in pending }.flatMap { c -> c.desktops.map { it.deviceId } }
            return
        }
        val w = written ?: return
        for (d in w.drops) {
            val ids = d.gone.desktops.map { it.deviceId }.toSet()
            unpairNotSavedFor = unpairNotSavedFor - ids
            if (!d.byUser) removedComputers = withRemovedComputer(removedComputers, d.gone)
            settingsControl.forget(d.gone)
            prompts = prompts.filterNot { it.deviceId in ids }
            previous = previous?.filterNot { it.deviceId in ids }
            sent = sent.filterNot { m -> ids.any { m.paneKey.startsWith(it + "\u0000") } }
            replies = replies.filterNot { it.deviceId in ids }
        }
        pairings = w.left
        viewModelScope.launch(historyIo) { pushRoster.keepOnly(w.left) }
        saveHistory()
        transport.connect(w.left, locale)
        runWidgetSync()
        if (w.drops.any { it.byUser }) sendUnpair()
    }

    /**
     * Runs the widget sync while this phone is paired and signed in to Navide
     * Cloud: with K it catches up, without it asks a paired computer for one.
     */
    private fun runWidgetSync() {
        // Until the connections say which one carries it (and always for the demo), the first credential.
        val (c, desktops) = widgetSyncScope(pairings, carrier)
        widgetDesktops = desktops
        // A new account signing key is taken only from these: this credential's computers and those last said to be on the account.
        widgetAccountComputers = widgetAccountScope(pairings, carrier)
        val signedIn = cloud != null
        viewModelScope.launch(widgetIo) {
            (widgetRelay as? FakeWidgetRelay)?.signedIn = signedIn
            if (c == null || !signedIn) {
                widgetControl.stop()
                widgetSyncFor = null
                return@launch
            }
            if (widgetSyncFor == c.phoneId) return@launch
            // No key yet: the sync starts on the next run.
            val k = phoneKeys() ?: return@launch
            WidgetWrites.write { widgetControl.start(widgetSyncOn(store, agentWidgetStore, c.phoneId, { widgetDesktops }, { widgetAccountComputers }, k)) }
            widgetSyncFor = c.phoneId
        }
    }

    /** Signing out, deleting the account or unpairing: the sync stops and K leaves memory before anything else is cleared. */
    private suspend fun stopWidgetSync() = withContext(widgetIo) {
        widgetControl.stop()
        widgetSyncFor = null
    }

    /** An unpairing that could not be written: a note under the unpair row in Settings. */
    var unpairNotSaved by mutableStateOf(false)
        private set

    /** Computers, by deviceId, whose own unpairing could not be written: a note under each one's row. */
    var unpairNotSavedFor by mutableStateOf(emptySet<String>())
        private set

    /** Debug builds, for screenshots: the note an unpairing that was not written leaves. */
    fun debugUnpairNotSaved() {
        if (demo != null) unpairNotSaved = true
    }

    /** Debug builds, for screenshots: the note under the demo's second computer when unpairing it was not written. */
    fun debugUnpairOneNotSaved() {
        if (demo != null) unpairNotSavedFor = unpairNotSavedFor + "demo-second"
    }

    /** The user unpaired: every computer is told, and nothing of the pairing stays but those frames until sent. */
    fun unpair() {
        val all = pairings.takeIf { it.isNotEmpty() } ?: return
        forget {
            unpairer.beginAll(all, keys(), System.currentTimeMillis(), ::newNonce)
            sendUnpair()
        }
    }

    /**
     * Needs to pair another computer, with no sync to take a grant: the last
     * credential ended, or none is on the signed-in account. K goes and the
     * placed widgets show the notice.
     */
    private fun needsAnotherComputer() {
        viewModelScope.launch {
            val changed = withContext(widgetIo) {
                WidgetWrites.write {
                    widgetControl.stop()
                    widgetSyncFor = null
                    runCatching(store::clearWidgetContentKey)
                    markNeedsAnotherComputer(agentWidgetStore.directory)
                }
            }
            if (changed) refreshWidgetFaces()
        }
    }

    /** The widgets page and the placed widgets read their face again. */
    private fun refreshWidgetFaces() {
        main.post {
            reloadAgentWidgets()
            refreshAgentWidgets(getApplication())
        }
    }

    /** Clears the pairing on this phone; [wipe] runs after pending history writes. */
    private fun forget(wipe: suspend () -> Unit) {
        gate.disconnect()
        keepHistory = false
        unpairNotSaved = false
        viewModelScope.launch {
            stopWidgetSync()
            // Not written: the pairings stay, on disk and on screen, with their pins, and Settings says so.
            val wiped = drops.serialized {
                afterWritten({ withContext(historyIo) { wipe() } }) {
                    drops.clear()
                    keepE2ePins(emptyList())
                    viewModelScope.launch(historyIo) { pushRoster.clear() }
                }
            }
            if (!wiped) {
                keepHistory = true
                unpairNotSaved = true
                transport.connect(pairings, locale)
                runWidgetSync()
                return@launch
            }
            previous = null
            statusAsked.clear()
            pairings = emptyList()
            removedComputers = emptyList()
            carrier = null
            resetAfterPairing = null
            pairingAnother = false
            roster = emptyList()
            e2eNotes?.cancel()
            e2eOld = emptySet()
            e2eKeyChanged = emptySet()
            e2eUnreadable = emptySet()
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
        retryDrops()
        sendUnpair()
    }

    fun dismissLatest() {
        latest = null
    }

    fun send(deviceId: String, pane: PaneSummary, text: String, mode: DispatchMode) {
        viewModelScope.launch {
            val k = phoneKeys()
            val msgKey = newNonce()
            // No key to sign with (it could not be saved): refused as when the E2E key cannot be read; the next send tries again.
            val state = if (k == null) DispatchState.Failed else DispatchState.Pending
            val reason = if (k == null) E2E_UNAVAILABLE else null
            sent = capPerPane(
                listOf(SentMessage(msgKey, paneKey(deviceId, pane), text, mode, state, reason, at = System.currentTimeMillis())) + sent,
                MAX_SENT,
            ) { it.paneKey }
            saveHistory()
            if (k != null) gate.dispatch(DispatchRequest(msgKey, deviceId, pane.workspace, pane.name, text, mode), k)
        }
    }

    fun answer(prompt: Prompt, choice: AnswerChoice) {
        viewModelScope.launch {
            val k = phoneKeys()
            if (k == null) {
                answers = answers + (prompt.promptId to AnswerStatus(AnswerState.Failed, E2E_UNAVAILABLE))
                return@launch
            }
            gate.answer(AnswerRequest(prompt.deviceId, prompt.promptId, choice, prompt.digest, prompt.workspace, prompt.paneName), k)
        }
    }

    /** The app language changed: a new `mobile.hello` so the computer words its settings in it. */
    fun localeChanged(value: Locale) {
        val push = pushLocale(appLanguageFor(appLocale)?.tag)
        appLocale = value
        // The push text follows the app language: the token goes again with the new one.
        if (pushSent && pushLocale(appLanguageFor(value)?.tag) != push) registerPush()
        val tag = helloLocale(value)
        if (tag == locale) return
        locale = tag
        if (pairings.isNotEmpty()) transport.connect(pairings, tag)
    }

    fun setSetting(deviceId: String, id: String, rowId: String, valueJson: String, noteKey: String) {
        viewModelScope.launch {
            val k = phoneKeys() ?: return@launch settingsControl.keyUnavailable(deviceId, noteKey)
            settingsControl.set(deviceId, id, rowId, valueJson, noteKey, k)
        }
    }

    fun runAction(deviceId: String, actionId: String, rowId: String, noteKey: String) {
        viewModelScope.launch {
            val k = phoneKeys() ?: return@launch settingsControl.keyUnavailable(deviceId, noteKey)
            settingsControl.action(deviceId, actionId, rowId, noteKey, k)
        }
    }

    fun createShare(deviceId: String, actionId: String, target: String, noteKey: String) {
        viewModelScope.launch {
            val k = phoneKeys() ?: return@launch settingsControl.keyUnavailable(deviceId, noteKey)
            settingsControl.createShare(deviceId, actionId, target, noteKey, k)
        }
    }

    fun answerCard(card: ConfirmCard, decision: ConfirmDecision, selected: List<String>? = null) {
        viewModelScope.launch {
            val k = phoneKeys() ?: return@launch settingsControl.keyUnavailable(card)
            settingsControl.answer(card, decision, k, selected)
        }
    }

    fun expireCards() = settingsControl.expire(System.currentTimeMillis())

    fun reloadAgentWidgets() {
        viewModelScope.launch {
            agentWidgets = withContext(Dispatchers.IO) { agentWidgetStore.held() }
            if (BuildConfig.DEBUG && demo != null) demoHeldBytes = withContext(Dispatchers.IO) { agentWidgetStore.heldBytes() }
            agentWidgetsNeedResync = withContext(Dispatchers.IO) { agentWidgetResync.needsResync }
            agentWidgetsNeedAnotherComputer = withContext(Dispatchers.IO) { agentWidgetResync.needsAnotherComputer }
            agentWidgetsUnknownComputers = withContext(Dispatchers.IO) { unknownComputerCards(agentWidgetResync.unknownWidgets) }
        }
    }

    /** Removes a widget from this phone and from the home screen, and tells the account when the sync runs. */
    fun removeAgentWidget(id: String) {
        viewModelScope.launch {
            agentWidgets = withContext(widgetIo) {
                WidgetWrites.write { if (widgetControl.sync != null) widgetControl.remove(id) else agentWidgetStore.remove(id) }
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
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                // This phone could not write the result down: shown as the call not going through.
                CloudError.Unreachable
            }
            cloudBusy = false
            cloudChanged()
            done(error)
        }
    }

    private fun cloudChanged() {
        val signedOut = cloud != null && cloudAccount.credential == null
        cloud = cloudAccount.credential
        (transport as? ServerTransport)?.accountChanged()
        runWidgetSync()
        if (signedOut) {
            reloadAgentWidgets()
            refreshAgentWidgets(getApplication())
        }
    }

    /** Not paired: a sign-out the relay did not hear goes on a session of the account's own. */
    private fun logOutPending() {
        viewModelScope.launch(Dispatchers.IO) { runCatching { cloudAccount.logOutPending() } }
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
        PushHub.sync = null
        pushRegistration.stop()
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

/** One notice per computer that removed this phone, in the order they did. */
internal fun withRemovedComputer(names: List<String>, gone: Credential): List<String> =
    names + gone.desktops.map { it.deviceName }.filterNot { it in names }

/** What unpairing one computer does: only its credential, or, for the last one, the full unpair. */
internal sealed interface UnpairOneStep {
    data object None : UnpairOneStep
    data object All : UnpairOneStep
    data class One(val gone: Credential, val left: List<Credential>) : UnpairOneStep
}

internal fun unpairOneStep(pairings: List<Credential>, deviceId: String): UnpairOneStep {
    val gone = credentialFor(pairings, deviceId) ?: return UnpairOneStep.None
    val left = pairings - gone
    return if (left.isEmpty()) UnpairOneStep.All else UnpairOneStep.One(gone, left)
}
