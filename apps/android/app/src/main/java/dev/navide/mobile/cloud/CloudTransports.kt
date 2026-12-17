package dev.navide.mobile.cloud

import dev.navide.mobile.BuildConfig
import dev.navide.mobile.crypto.newNonce
import dev.navide.mobile.model.str
import dev.navide.mobile.widgets.WidgetRelay
import dev.navide.mobile.widgets.WidgetRelayEvent
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.delay
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

private const val TIMEOUT_MS = 20_000L

/** The stand-in Navide Cloud with the demo computer (the default build); the relay session when the build sets a server. */
fun createCloudTransport(relay: WidgetRelay): CloudTransport =
    if (BuildConfig.NAVIDE_SERVER_URL.isEmpty()) DemoCloudTransport() else RelayCloudTransport(relay)

/** The account frames on the phone's relay session: the answer is the frame with the request's `reqId`. */
class RelayCloudTransport(private val relay: WidgetRelay, private val timeoutMs: Long = TIMEOUT_MS) : CloudTransport {
    override suspend fun request(frame: JsonObject): JsonObject {
        if (!relay.connected) throw CloudException(CloudError.Unreachable)
        val reqId = frame["reqId"].str()
        val reply = CompletableDeferred<JsonObject>()
        val stop = relay.subscribe { e ->
            when (e) {
                is WidgetRelayEvent.Frame -> if (e.frame["reqId"].str() == reqId) reply.complete(e.frame)
                is WidgetRelayEvent.Connection -> if (!e.connected) reply.completeExceptionally(CloudException(CloudError.Unreachable))
            }
        }
        try {
            relay.send(frame)
            return withTimeoutOrNull(timeoutMs) { reply.await() } ?: throw CloudException(CloudError.Unreachable)
        } finally {
            stop()
        }
    }
}

/**
 * A stand-in Navide Cloud on the phone, beside the demo computer, so the
 * screens can be tried without a server. The password "wrong" is refused.
 */
class DemoCloudTransport : CloudTransport {
    private var email = ""

    override suspend fun request(frame: JsonObject): JsonObject {
        delay(300)
        val reqId = frame["reqId"] ?: JsonPrimitive("")
        fun answer(type: String, vararg fields: Pair<String, String>) =
            JsonObject(mapOf("type" to JsonPrimitive(type), "reqId" to reqId) + fields.map { (k, v) -> k to JsonPrimitive(v) })
        val refused = answer("error", "code" to "auth_rejected")
        return when (frame["type"].str()) {
            "mobile.account.login" -> {
                if (frame["password"].str() == "wrong") return refused
                email = frame["email"].str() ?: ""
                answer("mobile.account", "token" to "demo-" + newNonce(), "email" to email, "displayName" to email.substringBefore('@'))
            }
            "mobile.account.status" -> answer("mobile.account", "email" to email, "displayName" to email.substringBefore('@'))
            "mobile.account.logout" -> answer("mobile.account.loggedOut")
            "mobile.account.delete" -> if (frame["password"].str() == "wrong") refused else answer("mobile.account.deleted")
            else -> answer("error", "code" to "bad_request")
        }
    }
}
