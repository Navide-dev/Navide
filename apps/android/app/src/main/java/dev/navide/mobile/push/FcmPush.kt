package dev.navide.mobile.push

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import com.google.firebase.FirebaseApp
import com.google.firebase.messaging.FirebaseMessaging
import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage
import dev.navide.mobile.MainActivity
import dev.navide.mobile.R
import dev.navide.mobile.connection.DispatchState
import dev.navide.mobile.local.LOCAL_PREFS
import dev.navide.mobile.local.LocalPrefs
import dev.navide.mobile.local.inPickedLanguage
import dev.navide.mobile.notifications.PaneEventKind
import dev.navide.mobile.widgets.WidgetPushHandler
import dev.navide.mobile.widgets.WidgetPushTransport
import dev.navide.mobile.widgets.glance.GlanceWidgetRefresher
import dev.navide.mobile.widgets.onWidgetPush
import kotlin.coroutines.resume
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.suspendCancellableCoroutine

private const val CHANNEL = "agents"

/** Push for this phone: FCM when this build has a Firebase project, else none. */
fun pushTransport(context: Context): WidgetPushTransport =
    pushTransportFor(FirebaseApp.getApps(context).isNotEmpty()) { FcmPushTransport }

/** The FCM token, and new ones as the messaging service hears of them. */
object FcmPushTransport : WidgetPushTransport {
    override suspend fun token(): String? = suspendCancellableCoroutine { cont ->
        try {
            FirebaseMessaging.getInstance().token.addOnCompleteListener { task ->
                cont.resume(if (task.isSuccessful) task.result?.takeIf { it.isNotEmpty() } else null)
            }
        } catch (_: IllegalStateException) {
            // Firebase is not initialised.
            cont.resume(null)
        }
    }

    override fun onNewToken(listener: (String) -> Unit): () -> Unit = PushHub.tokens.subscribe(listener)
}

/** Receives FCM messages: widget pushes wake the widgets, the others become notifications. */
class NavideMessagingService : FirebaseMessagingService() {
    override fun onNewToken(token: String) = PushHub.tokens.changed(token)

    override fun onMessageReceived(message: RemoteMessage) {
        val data = message.data
        if (data["kind"] == "widgets") {
            val handler = WidgetPushHandler(GlanceWidgetRefresher(applicationContext)) { onWidgetPush(applicationContext) }
            // On FCM's own background thread, which may take a few seconds: redrawn before it returns.
            runBlocking { handler.onDataMessage(data) }
            return
        }
        val m = pushMessage(data) ?: return
        val prefs = LocalPrefs.fromMap(getSharedPreferences(LOCAL_PREFS, Context.MODE_PRIVATE).all)
        if (!pushNotifies(m, prefs)) return
        // The text is always the app's own, built from data; a notification block, if any, is not used.
        // The switches above apply to one that arrives here too (the app is in the foreground). One that
        // arrives while the app is in the background is shown by the system itself and cannot be filtered.
        val text = inPickedLanguage()
        showNotification(pushTitle(text, m), pushBody(text, m), pushRoute(data), pushNotificationId(data), silent = !prefs.sound && !prefs.vibration)
    }

    private fun showNotification(title: String, body: String?, route: String, id: Int, silent: Boolean) {
        // Android 13 and later: not allowed, nothing is shown (the app works without it).
        val granted = ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED
        if (needsNotificationPermission(Build.VERSION.SDK_INT, granted)) return
        val manager = getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(
            NotificationChannel(CHANNEL, inPickedLanguage().getString(R.string.push_channel), NotificationManager.IMPORTANCE_HIGH),
        )
        val open = PendingIntent.getActivity(
            this,
            id,
            Intent(Intent.ACTION_VIEW, Uri.parse(route), this, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val notification = NotificationCompat.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.aw_icon_bell)
            .setContentTitle(title)
            .setContentText(body)
            .setContentIntent(open)
            .setAutoCancel(true)
            .setSilent(silent)
            .build()
        NotificationManagerCompat.from(this).notify(id, notification)
    }
}

private fun pushTitle(c: Context, m: PushMessage): String = when (m) {
    is PushMessage.Pane -> c.getString(
        when (m.kind) {
            PaneEventKind.Done -> R.string.notifications_done
            PaneEventKind.Approval -> R.string.notifications_approval
            PaneEventKind.Question -> R.string.notifications_question
        },
        m.paneName,
    )
    is PushMessage.Reply -> c.getString(R.string.push_reply, m.paneName)
    is PushMessage.Dispatch -> m.paneName
    is PushMessage.Confirm -> c.getString(R.string.push_confirm)
}

private fun pushBody(c: Context, m: PushMessage): String? = when (m) {
    is PushMessage.Pane -> m.workspace.ifEmpty { null }
    is PushMessage.Reply -> m.workspace.ifEmpty { null }
    is PushMessage.Dispatch -> m.state?.let { c.getString(dispatchLabel(it)) }
    is PushMessage.Confirm -> null
}

private fun dispatchLabel(state: DispatchState): Int = when (state) {
    DispatchState.Pending -> R.string.pane_state_pending
    DispatchState.Delivered -> R.string.pane_state_delivered
    DispatchState.Queued -> R.string.pane_state_queued
    DispatchState.Failed -> R.string.pane_state_failed
    DispatchState.Rejected -> R.string.pane_state_rejected
    DispatchState.Offline -> R.string.pane_state_offline
    DispatchState.Unknown -> R.string.pane_state_unknown
}
