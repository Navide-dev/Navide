package dev.navide.mobile.cloud

import dev.navide.mobile.BuildConfig
import dev.navide.mobile.connection.ServerTransport
import dev.navide.mobile.crypto.newNonce
import dev.navide.mobile.model.str
import dev.navide.mobile.widgets.WidgetRelay
import dev.navide.mobile.widgets.WidgetRelayEvent
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.delay
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull

private const val TIMEOUT_MS = 20_000L

/** The stand-in Navide Cloud with the demo computer (the default build); the relay when the build sets a server. */
fun createCloudTransport(server: ServerTransport?, accountToken: () -> String?): CloudTransport =
    if (server == null || BuildConfig.NAVIDE_SERVER_URL.isEmpty()) {
        DemoCloudTransport()
    } else {
        AccountCloudTransport(server.widgets, { server.paired }, server::authLogin, server::connectAccount, accountToken)
    }

/**
 * The account frames whether or not the phone is paired. Paired, they go on
 * the pairing's session. Not paired, the phone signs in with `auth.login` on
 * a connection of its own, then says hello with just the account token
 * ([openSession]) and sends the rest there.
 */
class AccountCloudTransport(
    private val relay: WidgetRelay,
    private val paired: () -> Boolean,
    /** `auth.login`, answered by the `auth.login.result` envelope. */
    private val authLogin: suspend (email: String, password: String) -> JsonObject,
    private val openSession: (token: String) -> Unit,
    private val accountToken: () -> String?,
    private val timeoutMs: Long = TIMEOUT_MS,
) : CloudTransport {
    private val onSession = RelayCloudTransport(relay, timeoutMs)

    override suspend fun request(frame: JsonObject): JsonObject {
        val reqId = frame["reqId"] ?: JsonPrimitive("")
        if (!relay.connected && !paired()) {
            if (frame["type"].str() == "mobile.account.login") {
                val result = authLogin(frame["email"].str() ?: "", frame["password"].str() ?: "")
                if ((result["ok"] as? JsonPrimitive)?.booleanOrNull != true) {
                    val code = ((result["error"] as? JsonObject)?.get("code")).str()?.lowercase() ?: "bad_request"
                    return JsonObject(mapOf("type" to JsonPrimitive("error"), "code" to JsonPrimitive(code), "reqId" to reqId))
                }
                val payload = result["payload"] as? JsonObject ?: throw CloudException(CloudError.Unreachable)
                payload["token"].str()?.let { session(it) }
                return JsonObject(payload + mapOf("type" to JsonPrimitive("mobile.account"), "reqId" to reqId))
            }
            val token = accountToken() ?: throw CloudException(CloudError.Unreachable)
            // The token no longer works (4401): nothing is signed in to log out.
            if (!session(token)) return JsonObject(mapOf("type" to JsonPrimitive("error"), "code" to JsonPrimitive("signed_out"), "reqId" to reqId))
        }
        return onSession.request(frame)
    }

    /** Opens the session without pairing; false when the relay refused the token. */
    private suspend fun session(token: String): Boolean {
        val ready = CompletableDeferred<Boolean>()
        val stop = relay.subscribe { e ->
            when {
                e !is WidgetRelayEvent.Connection -> Unit
                e.connected -> ready.complete(true)
                e.signedIn == false -> ready.complete(false)
                else -> ready.completeExceptionally(CloudException(CloudError.Unreachable))
            }
        }
        try {
            openSession(token)
            if (relay.connected) return true
            return withTimeoutOrNull(timeoutMs) { ready.await() } ?: throw CloudException(CloudError.Unreachable)
        } finally {
            stop()
        }
    }
}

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
