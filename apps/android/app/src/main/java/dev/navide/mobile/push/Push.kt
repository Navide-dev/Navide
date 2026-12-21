package dev.navide.mobile.push

import dev.navide.mobile.R
import dev.navide.mobile.connection.DispatchState
import dev.navide.mobile.crypto.hmacSha256
import dev.navide.mobile.crypto.sha256
import dev.navide.mobile.crypto.toBase64Url
import dev.navide.mobile.crypto.utf8
import dev.navide.mobile.identity.Credential
import dev.navide.mobile.local.LocalPrefs
import dev.navide.mobile.model.DesktopRoster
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

/**
 * protocol.md "Android (FCM): an opaque ref, no names": the pane a push is about, or
 * for `confirm` the computer ([workspace] and [paneName] null), named without saying it.
 * [token] is the `nvm_` pairing token of that computer's pairing; strings are used as they are.
 */
fun pushRef(token: String, deviceId: String, workspace: String? = null, paneName: String? = null): String =
    pushRefWithKey(sha256(utf8(token)), deviceId, workspace, paneName)

private fun pushRefWithKey(key: ByteArray, deviceId: String, workspace: String?, paneName: String?): String {
    val msg = if (workspace == null || paneName == null) "navide/push-ref/v1\n$deviceId" else "navide/push-ref/v1\n$deviceId\n$workspace\n$paneName"
    return toBase64Url(hmacSha256(key, utf8(msg)).copyOf(16))
}

/** A pane a push `ref` names. */
data class PushTarget(val deviceId: String, val workspace: String, val paneName: String)

/** The refs this phone can look a push up by: panes, and computers (for `confirm`, to their deviceId). */
class PushRefs(val panes: Map<String, PushTarget>, val computers: Map<String, String>)

/** Every computer of every pairing, with its token, and the panes of those in [roster]; the first of the same ref wins. */
fun pushRefs(credentials: List<Credential>, roster: List<DesktopRoster>): PushRefs {
    val panes = LinkedHashMap<String, PushTarget>()
    val computers = LinkedHashMap<String, String>()
    for (c in credentials) {
        val key = sha256(utf8(c.token))
        for (desktop in c.desktops) {
            computers.putIfAbsent(pushRefWithKey(key, desktop.deviceId, null, null), desktop.deviceId)
            for (pane in roster.firstOrNull { it.deviceId == desktop.deviceId }?.panes.orEmpty()) {
                panes.putIfAbsent(pushRefWithKey(key, desktop.deviceId, pane.workspace, pane.name), PushTarget(desktop.deviceId, pane.workspace, pane.name))
            }
        }
    }
    return PushRefs(panes, computers)
}

/** A notification to show: what it says, where a tap leads (null: the app opens as it starts) and its id. */
data class PushNotice(val message: PushMessage, val route: String?, val id: Int)

private val DISPATCH_SUBS = setOf(DispatchState.Delivered, DispatchState.Queued, DispatchState.Failed, DispatchState.Rejected)

/**
 * The notification for a push `data`; null for the widget push and anything this app does not show.
 * A push with `deviceId` is the earlier shape that names the pane (still shown, never its workspace);
 * any other is `{kind, ref?, sub?}`, looked up in [refs] only then. Not found: the kind alone, no route.
 */
fun pushNotice(data: Map<String, String>, refs: () -> PushRefs): PushNotice? {
    if ("deviceId" in data) return pushMessage(data)?.let { PushNotice(it, pushRoute(data), pushNotificationId(data)) }
    val kind = data["kind"]
    val ref = data["ref"]
    val sub = data["sub"]
    if (kind == "confirm") {
        val deviceId = ref?.let { refs().computers[it] }
        return PushNotice(
            PushMessage.Confirm(deviceId.orEmpty()),
            if (deviceId == null) null else NOTIFICATIONS_ROUTE,
            if (deviceId == null) "confirm\u0000ref\u0000$ref".hashCode() else "confirm\u0000$deviceId".hashCode(),
        )
    }
    if (kind !in PANE_KINDS) return null
    val t = ref?.let { refs().panes[it] }
    val name = t?.paneName.orEmpty()
    val workspace = t?.workspace.orEmpty()
    val message = when (kind) {
        "awaiting" -> PushMessage.Pane(if (sub == "question") PaneEventKind.Question else PaneEventKind.Approval, name, workspace)
        "completed" -> PushMessage.Pane(PaneEventKind.Done, name, workspace)
        "reply" -> PushMessage.Reply(name, workspace)
        else -> PushMessage.Dispatch(name, workspace, DISPATCH_SUBS.firstOrNull { it.wire == sub })
    }
    if (t == null) return PushNotice(message, null, "ref\u0000$ref".hashCode())
    val key = listOf(t.deviceId, t.workspace, t.paneName).joinToString("\u0000")
    return PushNotice(message, agentWidgetRoute(paneRoute(key)) ?: NOTIFICATIONS_ROUTE, key.hashCode())
}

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

    /** The running app's roster, for naming a push's pane; empty while the app is not running. */
    @Volatile
    var roster: List<DesktopRoster> = emptyList()
}
