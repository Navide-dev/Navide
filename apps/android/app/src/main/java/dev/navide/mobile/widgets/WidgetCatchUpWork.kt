package dev.navide.mobile.widgets

import android.content.Context
import android.os.Build
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.OutOfQuotaPolicy
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import dev.navide.mobile.BuildConfig
import dev.navide.mobile.connection.ServerTransport
import dev.navide.mobile.connection.TransportEvent
import dev.navide.mobile.connection.helloLocale
import dev.navide.mobile.identity.Credential
import dev.navide.mobile.identity.PairedDesktop
import dev.navide.mobile.identity.PhoneKeyCache
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.identity.SecureStore
import dev.navide.mobile.push.PushHub
import dev.navide.mobile.widgets.glance.GlanceWidgetRefresher
import dev.navide.mobile.widgets.glance.agentWidgetStore
import java.security.SecureRandom
import java.util.Locale
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.bouncycastle.crypto.params.X25519PrivateKeyParameters

/** The unique work name: one background catch-up queued or running at a time. */
const val WIDGET_CATCH_UP_WORK = "widget-catch-up"

/** How long a catch-up that did not finish waits before its one retry. */
private const val RETRY_AFTER_MS = 30_000L

/** The widget sync on the keys [store] keeps, as [phoneId]: the app and the background catch-up make it alike. */
fun widgetSyncOn(
    store: SecureStore,
    widgets: AgentWidgetStore,
    phoneId: String,
    desktops: () -> List<PairedDesktop>,
    accountComputers: () -> List<PairedDesktop>,
    keys: PhoneKeys,
) =
    AgentWidgetSync(
        widgets,
        phoneId,
        desktops,
        keys::sign,
        store::loadWidgetKey,
        // A write that does not reach disk is not saved, as before: the widgets ask for it again, and nothing stops.
        { runCatching { store.saveWidgetKey(it) } },
        { runCatching(store::loadOrCreateWidgetExchangeKey).getOrElse { X25519PrivateKeyParameters(SecureRandom()).encoded } },
        dropKey = { runCatching(store::clearWidgetContentKey) },
        accountComputers = accountComputers,
        loadRemoved = store::loadWidgetRemoved,
        saveRemoved = { runCatching { store.saveWidgetRemoved(it) } },
    )

/** A widget push: the running app catches up on its own connection; otherwise a short background job does. */
fun onWidgetPush(context: Context) {
    val live = PushHub.sync
    val work = WorkManager.getInstance(context)
    when (widgetPushRoute(appRunning = live != null, jobPending = live == null && catchUpPending(work))) {
        WidgetPushRoute.Live -> live?.invoke()
        WidgetPushRoute.Queue -> queueCatchUp(work)
        // The one queued or running catches up once more if it already ran past this change.
        WidgetPushRoute.AlreadyQueued -> WidgetWrites.pushedDuringRun.set(true)
    }
}

/** On the messaging service's own thread, which may wait for the answer. */
private fun catchUpPending(work: WorkManager): Boolean = runCatching {
    work.getWorkInfosForUniqueWork(WIDGET_CATCH_UP_WORK).get().any { !it.state.isFinished }
}.getOrDefault(false)

/**
 * Expedited from Android 12 on, so it runs at once while the push's network
 * window is open; out of expedited quota, and before Android 12 (where
 * expedited work needs a foreground notification), it runs as normal work.
 * Either way only with a network, and KEEP leaves one already queued or running.
 */
private fun queueCatchUp(work: WorkManager) {
    val request = OneTimeWorkRequestBuilder<WidgetCatchUpWorker>()
        .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
        .setBackoffCriteria(BackoffPolicy.LINEAR, RETRY_AFTER_MS, TimeUnit.MILLISECONDS)
        .apply { if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) setExpedited(OutOfQuotaPolicy.RUN_AS_NON_EXPEDITED_WORK_REQUEST) }
        .build()
    work.enqueueUniqueWork(WIDGET_CATCH_UP_WORK, ExistingWorkPolicy.KEEP, request)
}

/**
 * One catch-up while the app is not running, with the pairing and Navide Cloud
 * sign-in this phone already keeps. Nothing is shown and nothing is logged:
 * a run that times out or fails is tried once more, then ends quietly. A push
 * during the run makes it catch up once more first ([catchUpWithFollowUp]).
 */
class WidgetCatchUpWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        // The app started meanwhile: its own connection catches up.
        PushHub.sync?.let {
            it()
            return Result.success()
        }
        val app = applicationContext
        val url = BuildConfig.NAVIDE_SERVER_URL
        // The demo computer has no relay.
        if (url.isEmpty()) return Result.success()
        val outcome = withContext(Dispatchers.IO) {
            catchUpWithFollowUp(WidgetWrites.pushedDuringRun) { catchUpOnce(app, url) }
        }
        if (outcome.changed) GlanceWidgetRefresher(app).refresh()
        return when (catchUpEnd(outcome.done, runAttemptCount)) {
            CatchUpEnd.Done -> Result.success()
            CatchUpEnd.Retry -> Result.retry()
            CatchUpEnd.GiveUp -> Result.failure()
        }
    }
}

/** One catch-up on a connection of its own; a failure is a run that did not finish. */
private suspend fun catchUpOnce(app: Context, url: String): WidgetCatchUp.Outcome = try {
    val store = SecureStore(app)
    val pairings = store.loadCredentials()
    // The app runs the widget sync only while paired and signed in; so does this.
    val token = store.loadCloudCredential()?.token
    if (pairings.isEmpty() || token == null) {
        WidgetCatchUp.Outcome(done = true, changed = false)
    } else {
        // The process's one key cache; no key yet is a run that did not finish.
        val keys = PhoneKeyCache.shared(app).get() ?: error("phone key unavailable")
        val transport = ServerTransport(url, dev = BuildConfig.DEBUG).apply { accountToken = { token } }
        val widgets = agentWidgetStore(app)
        WidgetCatchUp(
            ServerCatchUpLink(transport, pairings, helloLocale(Locale.getDefault())),
            pairings,
            newSync = { c, desktops, account -> widgetSyncOn(store, widgets, c.phoneId, desktops, account, keys) },
        ).run()
    }
} catch (e: CancellationException) {
    throw e
} catch (_: Exception) {
    WidgetCatchUp.Outcome(done = false, changed = false)
}

/** The app's own [ServerTransport], made for this one catch-up and closed after it. */
private class ServerCatchUpLink(
    private val transport: ServerTransport,
    private val pairings: List<Credential>,
    private val locale: String,
) : WidgetCatchUpLink {
    private var unsubscribe: () -> Unit = {}

    override val widgets: WidgetRelay get() = transport.widgets

    override fun open(carrier: (TransportEvent.WidgetCarrier) -> Unit) {
        unsubscribe = transport.subscribe { if (it is TransportEvent.WidgetCarrier) carrier(it) }
        transport.connect(pairings, locale)
    }

    override fun close() {
        unsubscribe()
        transport.close()
    }
}
