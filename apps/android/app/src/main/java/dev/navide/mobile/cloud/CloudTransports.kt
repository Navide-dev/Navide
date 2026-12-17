package dev.navide.mobile.cloud

import dev.navide.mobile.BuildConfig
import dev.navide.mobile.connection.parseFrame
import dev.navide.mobile.crypto.newNonce
import dev.navide.mobile.model.str
import java.io.IOException
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.TimeoutCancellationException
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener

/** Navide Cloud's account RPC, as on iPhone. */
private const val CLOUD_URL = "wss://server.navide.dev/ws"

private const val TIMEOUT_MS = 20_000L

/** The stand-in Navide Cloud with the demo computer (the default build); the real one only when the build sets a server. */
fun createCloudTransport(): CloudTransport =
    if (BuildConfig.NAVIDE_SERVER_URL.isEmpty()) DemoCloudTransport() else WebSocketCloudTransport(CLOUD_URL)

/** The server's account RPC over a WebSocket opened for one request. */
class WebSocketCloudTransport(private val url: String) : CloudTransport {
    private val client = OkHttpClient.Builder().readTimeout(0, TimeUnit.MILLISECONDS).build()

    override suspend fun call(type: String, payload: JsonObject, credential: String?, hello: JsonObject): JsonObject {
        val inbox = Channel<String>(Channel.UNLIMITED)
        val opened = CompletableDeferred<Unit>()
        val ws = client.newWebSocket(
            Request.Builder().url(url).build(),
            object : WebSocketListener() {
                override fun onOpen(webSocket: WebSocket, response: Response) {
                    opened.complete(Unit)
                }

                override fun onMessage(webSocket: WebSocket, text: String) {
                    inbox.trySend(text)
                }

                override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                    inbox.close()
                }

                override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                    // The failure itself is dropped: only "could not reach" goes on.
                    opened.completeExceptionally(IOException())
                    inbox.close()
                }
            },
        )
        return try {
            withTimeout(TIMEOUT_MS) {
                opened.await()
                if (credential != null) request(ws, inbox, "auth.hello", JsonObject(hello + ("credential" to JsonPrimitive(credential))))
                request(ws, inbox, type, payload)
            }
        } catch (e: CloudException) {
            throw e
        } catch (_: TimeoutCancellationException) {
            throw CloudException(CloudError.Unreachable)
        } catch (e: kotlinx.coroutines.CancellationException) {
            throw e
        } catch (_: Exception) {
            throw CloudException(CloudError.Unreachable)
        } finally {
            ws.close(1000, null)
        }
    }

    private suspend fun request(ws: WebSocket, inbox: Channel<String>, type: String, payload: JsonObject): JsonObject {
        val id = newNonce()
        ws.send(buildJsonObject { put("type", type); put("id", id); put("payload", payload) }.toString())
        while (true) {
            val f = parseFrame(inbox.receive()) ?: continue
            if (f["id"].str() != id) continue
            if ((f["ok"] as? JsonPrimitive)?.booleanOrNull == true) return f["payload"] as? JsonObject ?: JsonObject(emptyMap())
            throw CloudException(cloudError((f["error"] as? JsonObject)?.get("code").str()))
        }
    }
}

/**
 * A stand-in Navide Cloud on the phone, beside the demo computer, so the
 * screens can be tried without a server. The password "wrong" is refused.
 */
class DemoCloudTransport : CloudTransport {
    override suspend fun call(type: String, payload: JsonObject, credential: String?, hello: JsonObject): JsonObject {
        delay(300)
        return when (type) {
            "auth.login" -> {
                if (payload["password"].str() == "wrong") throw CloudException(CloudError.Rejected)
                val email = payload["email"].str() ?: ""
                JsonObject(
                    mapOf(
                        "token" to JsonPrimitive("demo-" + newNonce()),
                        "email" to JsonPrimitive(email),
                        "displayName" to JsonPrimitive(email.substringBefore('@')),
                    ),
                )
            }
            "account.delete" -> {
                if (payload["password"].str() == "wrong") throw CloudException(CloudError.Rejected)
                JsonObject(mapOf("deleted" to JsonPrimitive(true)))
            }
            else -> JsonObject(emptyMap())
        }
    }
}
