package dev.navide.mobile.cloud

import dev.navide.mobile.R
import dev.navide.mobile.model.str
import dev.navide.mobile.widgets.AgentWidgetStore
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

// Signing in to Navide Cloud on this phone (protocol.md "Agent widgets →
// Frames"): the account a phone belongs to comes from its own sign-in. The
// server's account RPC: `{type, id, payload}` → `{type: "<type>.result", id,
// ok, payload | error: {code, message, details}}` over wss://…/ws.

/** Why a call to Navide Cloud did not go through. */
enum class CloudError {
    /** AUTH_REJECTED: a wrong email or password, or a token that no longer works. */
    Rejected,

    /** RATE_LIMITED. */
    TooManyTries,

    /** DEVICE_LIMIT: the account already has as many devices as it may. */
    DeviceLimit,

    /** Could not reach the server, or it answered something unexpected. */
    Unreachable,
}

/** Carries only the [CloudError]: no message, no cause, so nothing sent or received can end up in a log or crash report. */
class CloudException(val error: CloudError) : Exception(error.name, null, false, false)

fun cloudError(code: String?): CloudError = when (code) {
    "AUTH_REJECTED" -> CloudError.Rejected
    "RATE_LIMITED" -> CloudError.TooManyTries
    "DEVICE_LIMIT" -> CloudError.DeviceLimit
    else -> CloudError.Unreachable
}

/** What the user is told; on the delete page a rejection means the password. */
fun cloudErrorMessage(error: CloudError, deleting: Boolean = false): Int = when (error) {
    CloudError.Rejected -> if (deleting) R.string.cloud_error_wrongPassword else R.string.cloud_error_rejected
    CloudError.TooManyTries -> R.string.cloud_error_tooManyTries
    CloudError.DeviceLimit -> R.string.cloud_error_deviceLimit
    CloudError.Unreachable -> R.string.cloud_error_unreachable
}

/** One request on a fresh connection. With [credential], the connection signs in with `auth.hello` first. Throws [CloudException]. */
fun interface CloudTransport {
    suspend fun call(type: String, payload: JsonObject, credential: String?, hello: JsonObject): JsonObject
}

/** What this phone keeps about its Navide Cloud sign-in, in [CloudStore] only. */
@Serializable
data class CloudCredential(val token: String, val email: String, val displayName: String) {
    override fun toString(): String = "CloudCredential($email)"
}

/** Where the sign-in is kept (Android Keystore-sealed in the app). */
interface CloudStore {
    fun loadCloudCredential(): CloudCredential?
    fun saveCloudCredential(credential: CloudCredential)
    fun clearCloudCredential()

    /** The id this phone gives Navide Cloud as a device; made once and kept across sign-ins. */
    fun loadOrCreateCloudDeviceId(): String
}

/** Navide Cloud on this phone: sign in, sign out, delete the account. */
class CloudAccount(
    private val transport: CloudTransport,
    private val store: CloudStore,
    private val client: Pair<String, String>,
    private val deviceName: () -> String,
    /** Called after signing out or deleting the account: the account's data leaves this phone. */
    private val forget: suspend () -> Unit,
) {
    var credential: CloudCredential? = store.loadCloudCredential()
        private set
    val signedIn: Boolean get() = credential != null

    private fun hello(): JsonObject = JsonObject(
        mapOf(
            "deviceId" to JsonPrimitive(store.loadOrCreateCloudDeviceId()),
            "client" to JsonPrimitive(client.first),
            "clientVersion" to JsonPrimitive(client.second),
            "deviceName" to JsonPrimitive(deviceName().take(80)),
        ),
    )

    /** Only a [CloudException] comes out, so no text from the connection reaches a log or crash report. */
    private suspend fun call(type: String, payload: JsonObject, credential: String?): JsonObject = try {
        transport.call(type, payload, credential, hello())
    } catch (e: CloudException) {
        throw e
    } catch (e: CancellationException) {
        throw e
    } catch (_: Exception) {
        throw CloudException(CloudError.Unreachable)
    }

    /** Signs in; nothing is kept unless the server took this phone as one of the account's devices. */
    suspend fun signIn(email: String, password: String) {
        val payload = JsonObject(mapOf("email" to JsonPrimitive(email), "password" to JsonPrimitive(password)))
        val login = call("auth.login", payload, null)
        val token = login["token"].str()?.takeIf { it.isNotEmpty() } ?: throw CloudException(CloudError.Unreachable)
        val status = try {
            call("account.status", EMPTY, token)
        } catch (e: CloudException) {
            // The server already issued a token this phone will not keep: revoke it.
            runCatching { call("auth.logout", EMPTY, token) }
            throw e
        }
        val c = CloudCredential(
            token,
            status["email"].str() ?: login["email"].str() ?: email,
            status["displayName"].str() ?: login["displayName"].str() ?: "",
        )
        store.saveCloudCredential(c)
        credential = c
    }

    /** Signs out here whatever the server says: the token is revoked when it can be reached. */
    suspend fun signOut() {
        val c = credential ?: return
        runCatching { call("auth.logout", EMPTY, c.token) }
        clear()
    }

    /** Deletes the account for good. A wrong password throws [CloudError.Rejected] and changes nothing. */
    suspend fun deleteAccount(password: String) {
        val c = credential ?: return
        call("account.delete", JsonObject(mapOf("password" to JsonPrimitive(password))), c.token)
        clear()
    }

    private suspend fun clear() {
        store.clearCloudCredential()
        credential = null
        forget()
    }

    private companion object {
        val EMPTY = JsonObject(emptyMap())
    }
}

/** After signing out or deleting the account: its widgets, K with its epoch, and the X25519 widget key leave this phone. */
fun forgetAccountWidgets(widgets: AgentWidgetStore, clearWidgetKeys: () -> Unit) {
    widgets.clear()
    clearWidgetKeys()
}
