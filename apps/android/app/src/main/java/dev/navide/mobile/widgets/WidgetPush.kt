package dev.navide.mobile.widgets

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.add
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray

// Widget push, groundwork only (protocol.md "Quota and push"): when a change
// arrives for a phone that is not connected, the relay sends an FCM data
// message `{kind:"widgets"}` that carries nothing else; the phone wakes, syncs
// and redraws its widgets. The FCM client is not in the app yet: it plugs in
// behind [WidgetPushTransport] and hands data messages to [WidgetPushHandler].

/** Where the phone's push token comes from. The real one will be FCM; until then [NoWidgetPush]. */
interface WidgetPushTransport {
    /** The current token, or null when push is not available on this phone. */
    suspend fun token(): String?

    /** Calls [listener] with each new token; returns how to stop listening. */
    fun onNewToken(listener: (String) -> Unit): () -> Unit
}

/** No push: widgets then change while the app is connected and at their timeline times. */
object NoWidgetPush : WidgetPushTransport {
    override suspend fun token(): String? = null
    override fun onNewToken(listener: (String) -> Unit): () -> Unit = {}
}

/** Redraws every agent widget on the home screen. */
fun interface WidgetRefresher {
    suspend fun refresh()
}

/**
 * Handles one push data message. A widget push asks for a catch-up ([sync],
 * which redraws again once it has applied anything) and redraws at once, so
 * timeline entries that began meanwhile show. Anything else is not for widgets.
 */
class WidgetPushHandler(private val refresher: WidgetRefresher, private val sync: () -> Unit) {
    suspend fun onDataMessage(data: Map<String, String>): Boolean {
        if (data["kind"] != "widgets") return false
        sync()
        refresher.refresh()
        return true
    }
}

/**
 * `mobile.push.register {pushToken, platform:"android", locale, kinds?}`. On
 * Android one FCM token carries notifications and widget pushes alike, so it
 * goes as `pushToken` only (`widgetPushToken` is the iOS WidgetKit token).
 * [kinds]: the push kinds the user keeps on; the relay may ignore it. Null
 * without a token.
 */
fun widgetPushRegisterFrame(token: String?, locale: String, kinds: List<String>? = null): JsonObject? {
    if (token.isNullOrEmpty()) return null
    return buildJsonObject {
        put("type", "mobile.push.register")
        put("pushToken", token)
        put("platform", "android")
        put("locale", locale)
        if (kinds != null) putJsonArray("kinds") { kinds.forEach { add(it) } }
    }
}

/**
 * Keeps the relay told about the current token: [send] gets the frame for the
 * token now and for every new one, until [stop].
 */
class WidgetPushRegistration(
    private val transport: WidgetPushTransport,
    private val locale: () -> String,
    private val send: (JsonObject) -> Unit,
    private val kinds: () -> List<String>? = { null },
) {
    private var unsubscribe: () -> Unit = {}

    suspend fun start() {
        stop()
        widgetPushRegisterFrame(transport.token(), locale(), kinds())?.let(send)
        unsubscribe = transport.onNewToken { token -> widgetPushRegisterFrame(token, locale(), kinds())?.let(send) }
    }

    fun stop() {
        unsubscribe()
        unsubscribe = {}
    }
}
