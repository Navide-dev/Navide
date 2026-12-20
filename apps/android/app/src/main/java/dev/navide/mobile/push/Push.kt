package dev.navide.mobile.push

import dev.navide.mobile.R
import dev.navide.mobile.connection.DispatchState
import dev.navide.mobile.local.LocalPrefs
import dev.navide.mobile.notifications.PaneEventKind
import dev.navide.mobile.widgets.NoWidgetPush
import dev.navide.mobile.widgets.WidgetPushTransport
import dev.navide.mobile.widgets.agentWidgetRoute
import dev.navide.mobile.widgets.paneRoute
import java.util.concurrent.CopyOnWriteArraySet

// Push notifications (protocol.md "Push"): the relay pushes only the kind of
// event and the pane it is about, in FCM `data`; the phone words and shows the
// notification itself. `{kind:"widgets"}` is the widget push (see WidgetPush.kt).

/** Where the in-app list opens when a push names no pane. */
const val NOTIFICATIONS_ROUTE = "navide://notifications"

/** What a push asks the phone to show. */
sealed interface PushMessage {
    data class Pane(val kind: PaneEventKind, val paneName: String, val workspace: String) : PushMessage
    data class Reply(val paneName: String, val workspace: String) : PushMessage

    /** [state] is null when the relay sent one this app does not know. */
    data class Dispatch(val paneName: String, val workspace: String, val state: DispatchState?) : PushMessage

    /** A new confirmation card in Settings. */
    data class Confirm(val deviceId: String) : PushMessage
}

/** The message a push `data` stands for; null for the widget push and anything this app does not show. */
fun pushMessage(data: Map<String, String>): PushMessage? {
    val pane = data["paneName"].orEmpty()
    val workspace = data["workspace"].orEmpty()
    return when (data["kind"]) {
        "awaiting" -> PushMessage.Pane(
            if (data["awaitingKind"] == "question") PaneEventKind.Question else PaneEventKind.Approval,
            pane,
            workspace,
        )
        "completed" -> PushMessage.Pane(PaneEventKind.Done, pane, workspace)
        "reply" -> PushMessage.Reply(pane, workspace)
        "dispatch" -> PushMessage.Dispatch(pane, workspace, DispatchState.entries.firstOrNull { it.wire == data["state"] })
        "confirm" -> data["deviceId"]?.takeIf { it.isNotEmpty() }?.let(PushMessage::Confirm)
        else -> null
    }
}

/**
 * Whether the user keeps this kind on (Settings → This phone → Notification
 * kinds). Replies, sent messages and confirmation cards have no switch there and always show.
 */
fun pushNotifies(message: PushMessage, prefs: LocalPrefs): Boolean =
    message !is PushMessage.Pane || prefs.notifies(message.kind)

/**
 * Where a tap on the notification leads: the pane it is about (`navide://pane/<paneKey>`,
 * paneKey deviceId\0workspace\0paneName), else the Notifications tab. Settings has no
 * route of its own, so a confirmation card opens the Notifications tab too.
 */
fun pushRoute(data: Map<String, String>): String {
    if (data["kind"] in PANE_KINDS) {
        val parts = listOf(data["deviceId"], data["workspace"], data["paneName"])
        if (parts.all { !it.isNullOrEmpty() }) {
            agentWidgetRoute(paneRoute(parts.joinToString("\u0000")))?.let { return it }
        }
    }
    return NOTIFICATIONS_ROUTE
}

private val PANE_KINDS = setOf("awaiting", "completed", "dispatch", "reply")

/** One notification per pane (a newer one replaces it), and one per computer's confirmation cards. */
fun pushNotificationId(data: Map<String, String>): Int =
    if (data["kind"] == "confirm") "confirm\u0000${data["deviceId"]}".hashCode()
    else listOf(data["deviceId"], data["workspace"], data["paneName"]).joinToString("\u0000").hashCode()

/**
 * The push kinds to ask the relay for (protocol names): `awaiting` while
 * Approvals or Questions is on (the relay does not tell them apart), `completed`
 * while Finished is on; `dispatch`, `reply` and `confirm` have no switch, and
 * `widgets` is always wanted.
 */
fun pushKinds(prefs: LocalPrefs): List<String> = buildList {
    if (prefs.notifyApprovals || prefs.notifyQuestions) add("awaiting")
    if (prefs.notifyFinished) add("completed")
    addAll(listOf("dispatch", "reply", "confirm", "widgets"))
}

/** The language of the push text the relay sends: Traditional Chinese, else English. */
fun pushLocale(appLanguageTag: String?): String = if (appLanguageTag == "zh-TW") "zh-TW" else "en-US"

/** FCM when Firebase is set up in this build; otherwise no push ([NoWidgetPush]). */
fun pushTransportFor(firebaseReady: Boolean, fcm: () -> WidgetPushTransport): WidgetPushTransport =
    if (firebaseReady) fcm() else NoWidgetPush

/**
 * Notifications reach the phone while the app is closed: Firebase is set up in
 * this build and notifications are allowed (or need no permission, below Android 13).
 */
fun pushUsable(firebaseReady: Boolean, sdk: Int, granted: Boolean): Boolean =
    firebaseReady && !needsNotificationPermission(sdk, granted)

/** The note at the top of the Notifications page. */
fun notificationsNote(pushUsable: Boolean): Int =
    if (pushUsable) R.string.notifications_evenWhenClosed else R.string.notifications_openWhileRunning

/** Android 13 and later ask before an app may post notifications. */
fun needsNotificationPermission(sdk: Int, granted: Boolean): Boolean = sdk >= 33 && !granted

/** A kind of notification the user just turned on: the moment to ask for the permission. */
fun turnedNotificationOn(before: LocalPrefs, after: LocalPrefs): Boolean =
    after.notifiedKinds().any { it !in before.notifiedKinds() }

/** New push tokens from the messaging service, for whoever registers them. */
class PushTokens {
    private val listeners = CopyOnWriteArraySet<(String) -> Unit>()

    fun subscribe(listener: (String) -> Unit): () -> Unit {
        listeners += listener
        return { listeners -= listener }
    }

    fun changed(token: String) = listeners.forEach { it(token) }
}

/** What the messaging service and the running app share. */
object PushHub {
    val tokens = PushTokens()

    /** Catches the widgets up after a widget push on the app's own connection; null while the app is not running. */
    @Volatile
    var sync: (() -> Unit)? = null
}
