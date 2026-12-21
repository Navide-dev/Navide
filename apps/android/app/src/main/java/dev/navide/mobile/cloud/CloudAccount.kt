package dev.navide.mobile.cloud

import dev.navide.mobile.R
import dev.navide.mobile.crypto.newNonce
import dev.navide.mobile.model.str
import dev.navide.mobile.widgets.AgentWidgetStore
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

// Signing in to Navide Cloud on this phone (protocol.md "Agent widgets →
// Frames"): the account a phone belongs to comes from its own sign-in, made
// with `mobile.account.*` frames on its relay session.

/** Where a forgotten Navide Cloud password is reset. */
const val PASSWORD_RESET_URL = "https://cloud.navide.dev/account/reset"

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

/**
 * Carries only the [CloudError]: no message, no cause, so nothing sent or
 * received can end up in a log or crash report. [signedOut]: the relay
 * answered `signed_out` (the session holds no account).
 */
class CloudException(val error: CloudError, val signedOut: Boolean = false) : Exception(error.name, null, false, false)

/** The relay's error codes, as the phone gets them (`auth_rejected`) or a computer does (`AUTH_REJECTED`). */
fun cloudError(code: String?): CloudError = when (code?.uppercase()) {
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

/**
 * One request on the phone's relay session (`mobile.hello` answered by
 * `mobile.ready`): sends [frame] and returns the frame answering its `reqId`,
 * an `error` included. Throws [CloudException] when there is no answer.
 */
fun interface CloudTransport {
    suspend fun request(frame: JsonObject): JsonObject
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

    /** The account token of a sign-out the relay has not heard yet; used only to log it out. */
    fun loadPendingLogout(): String?
    fun savePendingLogout(token: String)
    fun clearPendingLogout()
}

/**
 * Navide Cloud on this phone: sign in, sign out, delete the account, all with
 * `mobile.account.*` frames on the phone's own relay session. The phone never
 * sends the computer's auth hello frame: that registers a computer.
 */
class CloudAccount(
    private val transport: CloudTransport,
    private val store: CloudStore,
    /** Called after signing out or deleting the account: the account's data leaves this phone. */
    private val forget: suspend () -> Unit,
) {
    var credential: CloudCredential? = store.loadCloudCredential()
        private set
    val signedIn: Boolean get() = credential != null

    /**
     * What `mobile.hello` carries as `accountToken`: the signed-in account's
     * token, or one still to be logged out (then nothing but
     * `mobile.account.logout` is sent on that session).
     */
    val accountToken: String? get() = credential?.token ?: store.loadPendingLogout()

    /** Only a [CloudException] comes out, so no text from the connection reaches a log or crash report. */
    private suspend fun call(type: String, answer: String, vararg fields: Pair<String, String>): JsonObject {
        val frame = JsonObject(mapOf("type" to JsonPrimitive(type), "reqId" to JsonPrimitive(newNonce())) + fields.map { (k, v) -> k to JsonPrimitive(v) })
        val reply = try {
            transport.request(frame)
        } catch (e: CloudException) {
            throw e
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            throw CloudException(CloudError.Unreachable)
        }
        when (reply["type"].str()) {
            answer -> return reply
            "error" -> reply["code"].str().let { throw CloudException(cloudError(it), signedOut = it == "signed_out") }
            else -> throw CloudException(CloudError.Unreachable)
        }
    }

    /** Signs in; nothing is kept unless the server took this phone as one of the account's devices. */
    suspend fun signIn(email: String, password: String) {
        val login = call("mobile.account.login", "mobile.account", "email" to email, "password" to password)
        val token = login["token"].str()?.takeIf { it.isNotEmpty() } ?: throw CloudException(CloudError.Unreachable)
        val status = try {
            call("mobile.account.status", "mobile.account")
        } catch (e: CloudException) {
            // The server already issued a token this phone will not keep: revoke it.
            logOut()
            throw e
        }
        val c = CloudCredential(
            token,
            status["email"].str() ?: login["email"].str() ?: email,
            status["displayName"].str() ?: login["displayName"].str() ?: "",
        )
        store.saveCloudCredential(c)
        // Signing in on the session revoked whatever token it carried before.
        store.clearPendingLogout()
        credential = c
    }

    /**
     * Signs out here whatever the server says. The relay must hear it: a
     * token it could not be told about is kept only to log it out on the next
     * connection ([logOutPending]).
     */
    suspend fun signOut() {
        val c = credential ?: return
        if (!logOut()) store.savePendingLogout(c.token)
        clear()
    }

    /** On every `mobile.ready`: logs out a token a sign-out could not, and then forgets it. */
    suspend fun logOutPending() {
        if (credential != null || store.loadPendingLogout() == null) return
        if (logOut()) store.clearPendingLogout()
    }

    /** `mobile.account.logout`; true once the relay holds the token as ended (`signed_out`: it already was). */
    private suspend fun logOut(): Boolean = try {
        call("mobile.account.logout", "mobile.account.loggedOut")
        true
    } catch (e: CloudException) {
        e.signedOut
    }

    /**
     * The relay closed a session without pairing with 4401: the token no
     * longer works. Signed out here, with nothing left to log out.
     */
    suspend fun tokenRejected() {
        store.clearPendingLogout()
        if (credential != null) clear()
    }

    /** Deletes the account for good. A wrong password throws [CloudError.Rejected] and changes nothing. */
    suspend fun deleteAccount(password: String) {
        credential ?: return
        call("mobile.account.delete", "mobile.account.deleted", "password" to password)
        clear()
    }

    /** The account's data goes first: if it cannot, this phone stays signed in and the sign-out can be tried again. */
    private suspend fun clear() {
        forget()
        store.clearCloudCredential()
        credential = null
    }
}

/** After signing out or deleting the account: its widgets, K with its epoch, and the X25519 widget key leave this phone. */
fun forgetAccountWidgets(widgets: AgentWidgetStore, clearWidgetKeys: () -> Unit) {
    widgets.clear()
    clearWidgetKeys()
}
