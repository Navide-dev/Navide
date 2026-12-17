package dev.navide.mobile

import dev.navide.mobile.cloud.CloudAccount
import dev.navide.mobile.cloud.CloudCredential
import dev.navide.mobile.cloud.CloudError
import dev.navide.mobile.cloud.CloudException
import dev.navide.mobile.cloud.CloudStore
import dev.navide.mobile.cloud.CloudTransport
import dev.navide.mobile.cloud.WebSocketCloudTransport
import dev.navide.mobile.cloud.cloudError
import dev.navide.mobile.cloud.cloudErrorMessage
import dev.navide.mobile.cloud.forgetAccountWidgets
import dev.navide.mobile.widgets.AgentWidgetStore
import dev.navide.mobile.widgets.WIDGET_SYNC_STATE
import dev.navide.mobile.widgets.WidgetResyncStatus
import java.io.File
import java.nio.file.Files
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

class CloudAccountTest {
    /** Answers each request type from a table and records what was asked. */
    private class FakeCloud : CloudTransport {
        val answers = mutableMapOf<String, () -> JsonObject>()
        val calls = mutableListOf<Triple<String, JsonObject, String?>>()
        val hellos = mutableListOf<JsonObject>()

        override suspend fun call(type: String, payload: JsonObject, credential: String?, hello: JsonObject): JsonObject {
            calls += Triple(type, payload, credential)
            hellos += hello
            return (answers[type] ?: { JsonObject(emptyMap()) })()
        }

        fun fail(type: String, error: CloudError) {
            answers[type] = { throw CloudException(error) }
        }
    }

    /** The phone's sealed store, in memory, with the widget keys signing out removes. */
    private class FakeStore : CloudStore {
        var saved: CloudCredential? = null
        var deviceId: String? = null
        var widgetKey: String? = "k-and-epoch"
        var exchangeKey: String? = "x25519"

        override fun loadCloudCredential() = saved
        override fun saveCloudCredential(credential: CloudCredential) {
            saved = credential
        }
        override fun clearCloudCredential() {
            saved = null
        }
        override fun loadOrCreateCloudDeviceId() = deviceId ?: "android-test-device".also { deviceId = it }
        fun clearWidgetKeys() {
            widgetKey = null
            exchangeKey = null
        }
    }

    // Built at run time, so no fixture holds a token or password.
    private val token = listOf("tok", "en", "-", "1").joinToString("")
    private val password = listOf("pa", "ss").joinToString("")

    private fun obj(vararg pairs: Pair<String, Any>) = JsonObject(pairs.associate { (k, v) -> k to if (v is Boolean) JsonPrimitive(v) else JsonPrimitive(v.toString()) })

    private fun account(cloud: FakeCloud, store: FakeStore, forget: suspend () -> Unit = {}) =
        CloudAccount(cloud, store, "navide-android" to "0.1.0", { "Pixel" }, forget)

    private fun signedIn(cloud: FakeCloud, store: FakeStore, forget: suspend () -> Unit = {}): CloudAccount {
        cloud.answers["auth.login"] = { obj("token" to token) }
        return account(cloud, store, forget).also { runBlocking { it.signIn("a@example.com", password) } }
    }

    private inline fun expectError(error: CloudError, block: () -> Unit): CloudException {
        try {
            block()
        } catch (e: CloudException) {
            assertEquals(error, e.error)
            return e
        }
        fail("no error")
        throw AssertionError()
    }

    // Sign-in state machine

    @Test
    fun signInLogsInThenChecksTheAccountAndKeepsTheToken() = runBlocking {
        val cloud = FakeCloud()
        val store = FakeStore()
        cloud.answers["auth.login"] = { obj("token" to token, "email" to "a@example.com", "displayName" to "A") }
        cloud.answers["account.status"] = { obj("email" to "a@example.com", "displayName" to "Ann") }
        val account = account(cloud, store)
        assertFalse(account.signedIn)

        account.signIn("a@example.com", password)

        assertEquals(listOf("auth.login", "account.status"), cloud.calls.map { it.first })
        assertNull(cloud.calls[0].third)
        assertEquals(password, cloud.calls[0].second["password"]?.jsonPrimitive?.content)
        assertEquals(token, cloud.calls[1].third)
        val hello = cloud.hellos[1]
        assertEquals("android-test-device", hello["deviceId"]?.jsonPrimitive?.content)
        assertEquals("navide-android", hello["client"]?.jsonPrimitive?.content)
        assertEquals("Pixel", hello["deviceName"]?.jsonPrimitive?.content)
        assertTrue(account.signedIn)
        assertEquals(CloudCredential(token, "a@example.com", "Ann"), account.credential)
        assertEquals(account.credential, store.saved)
        assertEquals("still signed in after a restart", account.credential, account(cloud, store).credential)
    }

    @Test
    fun aFailedSignInKeepsNothing() = runBlocking {
        for ((failing, error) in listOf("auth.login" to CloudError.Rejected, "auth.login" to CloudError.TooManyTries, "account.status" to CloudError.DeviceLimit, "account.status" to CloudError.Unreachable)) {
            val cloud = FakeCloud()
            val store = FakeStore()
            cloud.answers["auth.login"] = { obj("token" to token) }
            cloud.fail(failing, error)
            val account = account(cloud, store)
            expectError(error) { account.signIn("a@example.com", password) }
            assertFalse(account.signedIn)
            assertNull(store.saved)
        }
    }

    @Test
    fun aLoginWithoutATokenIsUnreachable() = runBlocking {
        val cloud = FakeCloud()
        val account = account(cloud, FakeStore())
        expectError(CloudError.Unreachable) { account.signIn("a@example.com", password) }
        assertEquals(listOf("auth.login"), cloud.calls.map { it.first })
    }

    @Test
    fun whenTheStatusFailsTheIssuedTokenIsLoggedOut() = runBlocking {
        val cloud = FakeCloud()
        cloud.answers["auth.login"] = { obj("token" to token) }
        cloud.fail("account.status", CloudError.DeviceLimit)
        expectError(CloudError.DeviceLimit) { account(cloud, FakeStore()).signIn("a@example.com", password) }
        assertEquals(listOf("auth.login", "account.status", "auth.logout"), cloud.calls.map { it.first })
        assertEquals("a token the phone will not keep is revoked", token, cloud.calls.last().third)
    }

    @Test
    fun theStatusErrorIsShownEvenWhenTheLogoutFails() = runBlocking {
        val cloud = FakeCloud()
        cloud.answers["auth.login"] = { obj("token" to token) }
        cloud.fail("account.status", CloudError.TooManyTries)
        cloud.fail("auth.logout", CloudError.Unreachable)
        expectError(CloudError.TooManyTries) { account(cloud, FakeStore()).signIn("a@example.com", password) }
        assertEquals("auth.logout", cloud.calls.last().first)
    }

    // The five messages

    @Test
    fun serverCodesMapToTheirErrors() {
        assertEquals(CloudError.Rejected, cloudError("AUTH_REJECTED"))
        assertEquals(CloudError.TooManyTries, cloudError("RATE_LIMITED"))
        assertEquals(CloudError.DeviceLimit, cloudError("DEVICE_LIMIT"))
        assertEquals(CloudError.Unreachable, cloudError("DEVICE_CONFLICT"))
        assertEquals(CloudError.Unreachable, cloudError(null))
    }

    @Test
    fun eachErrorShowsItsMessage() {
        assertEquals(R.string.cloud_error_rejected, cloudErrorMessage(CloudError.Rejected))
        assertEquals(R.string.cloud_error_tooManyTries, cloudErrorMessage(CloudError.TooManyTries))
        assertEquals(R.string.cloud_error_deviceLimit, cloudErrorMessage(CloudError.DeviceLimit))
        assertEquals(R.string.cloud_error_unreachable, cloudErrorMessage(CloudError.Unreachable))
        assertEquals("deleting, a rejection is the password", R.string.cloud_error_wrongPassword, cloudErrorMessage(CloudError.Rejected, deleting = true))
        assertEquals(R.string.cloud_error_unreachable, cloudErrorMessage(CloudError.Unreachable, deleting = true))
    }

    private val res = listOf(File("src/main/res"), File("app/src/main/res")).first { it.isDirectory }

    private fun strings(dir: String): Map<String, String> =
        Regex("<string name=\"([^\"]+)\">(.*?)</string>").findAll(File(res, "$dir/strings.xml").readText()).associate { it.groupValues[1] to it.groupValues[2] }

    @Test
    fun theFiveMessagesAreTheApprovedWordsInEveryLanguage() {
        val en = strings("values")
        assertEquals("The email or password is incorrect.", en["cloud_error_rejected"])
        assertEquals("Too many tries. Try again later.", en["cloud_error_tooManyTries"])
        assertEquals("This account is already signed in on as many devices as it can be.", en["cloud_error_deviceLimit"])
        assertEquals("Can’t reach Navide Cloud. Try again later.", en["cloud_error_unreachable"])
        assertEquals("The password is incorrect.", en["cloud_error_wrongPassword"])
        assertEquals("Email 或密碼不正確。", strings("values-zh-rTW")["cloud_error_rejected"])
        val keys = en.keys.filter { it.startsWith("cloud_") } + "agentWidgets_signedOut"
        assertEquals(22, keys.size)
        for (dir in res.list()!!.filter { File(res, "$it/strings.xml").isFile }) {
            val s = strings(dir)
            for (k in keys) assertTrue("$dir lacks $k", !s[k].isNullOrBlank())
            if (dir != "values") assertTrue("$dir is not translated", keys.any { s[it] != en[it] })
        }
        // French: a no-break space before : ; ? !
        for ((k, v) in strings("values-fr").filterKeys { it in keys }) assertFalse(k, Regex(" [:;?!]").containsMatchIn(v))
    }

    // Signing out and deleting

    private fun widgetStore(): AgentWidgetStore {
        val store = AgentWidgetStore(Files.createTempDirectory("cloud").toFile())
        for (id in listOf("w1", "w2")) assertTrue(store.save("""{"v":1,"id":"$id","title":"$id","layouts":{"small":{"type":"spacer"}}}""".toByteArray()))
        store.saveKVValues(mapOf("a" to JsonPrimitive(1)))
        store.place(7, "w1")
        return store
    }

    @Test
    fun signOutRemovesTheWidgetsAndKeysEvenWhenTheServerCannotBeReached() = runBlocking {
        val cloud = FakeCloud()
        val store = FakeStore()
        val widgets = widgetStore()
        val account = signedIn(cloud, store) { forgetAccountWidgets(widgets, store::clearWidgetKeys) }
        cloud.fail("auth.logout", CloudError.Unreachable)

        account.signOut()

        assertEquals("auth.logout", cloud.calls.last().first)
        assertEquals(token, cloud.calls.last().third)
        assertFalse(account.signedIn)
        assertNull(store.saved)
        assertTrue(widgets.all().isEmpty())
        assertNull(widgets.kvValue("kv:a"))
        assertNull("K and its epoch", store.widgetKey)
        assertNull("the X25519 widget key", store.exchangeKey)
        assertEquals("home-screen widgets stay placed, showing the widget is gone", mapOf(7 to "w1"), widgets.placements())
    }

    @Test
    fun signingOutAlsoEndsTheNeedsResyncNotice() = runBlocking {
        val cloud = FakeCloud()
        val store = FakeStore()
        val widgets = widgetStore()
        File(widgets.directory, WIDGET_SYNC_STATE).writeText("""{"newerKe":2,"newerKeSeenAt":0}""")
        val resync = WidgetResyncStatus(widgets.directory, { if (store.widgetKey != null) 1L else null }, now = { Long.MAX_VALUE / 2 })
        assertTrue("signed in, a newer epoch pending for a day", resync.needsResync)
        val account = signedIn(cloud, store) { forgetAccountWidgets(widgets, store::clearWidgetKeys) }

        account.signOut()

        assertFalse("signed out, no notice to sync again", resync.needsResync)
        assertNull(resync.dueAt())
    }

    @Test
    fun deleteRemovesTheWidgetsAndKeys() = runBlocking {
        val cloud = FakeCloud()
        val store = FakeStore()
        val widgets = widgetStore()
        val account = signedIn(cloud, store) { forgetAccountWidgets(widgets, store::clearWidgetKeys) }
        cloud.answers["account.delete"] = { obj("deleted" to true) }

        account.deleteAccount(password)

        assertEquals(Triple("account.delete", obj("password" to password), token), cloud.calls.last())
        assertFalse(account.signedIn)
        assertNull(store.saved)
        assertTrue(widgets.all().isEmpty())
        assertNull(store.widgetKey)
        assertNull(store.exchangeKey)
    }

    @Test
    fun deleteNeedsTheRightPasswordAndAWrongOneChangesNothing() = runBlocking {
        val cloud = FakeCloud()
        val store = FakeStore()
        var forgot = 0
        val account = signedIn(cloud, store) { forgot++ }

        cloud.fail("account.delete", CloudError.Rejected)
        expectError(CloudError.Rejected) { account.deleteAccount("nope") }
        assertEquals("nope", cloud.calls.last().second["password"]?.jsonPrimitive?.content)
        assertTrue(account.signedIn)
        assertNotNull(store.saved)
        assertEquals(0, forgot)

        cloud.answers["account.delete"] = { obj("deleted" to true) }
        account.deleteAccount(password)
        assertFalse(account.signedIn)
        assertEquals(1, forgot)
    }

    @Test
    fun signedOutThereIsNothingToSignOutOrDelete() = runBlocking {
        val cloud = FakeCloud()
        var forgot = 0
        val account = account(cloud, FakeStore()) { forgot++ }
        account.signOut()
        account.deleteAccount(password)
        assertTrue(cloud.calls.isEmpty())
        assertEquals(0, forgot)
    }

    // The token stays in the store

    @Test
    fun theTokenAppearsInNoTextAndOnlyInTheStore() = runBlocking {
        val texts = mutableListOf<String>()
        fun keep(e: Throwable) {
            texts += e.toString()
            texts += e.stackTraceToString()
            texts += e.message.orEmpty()
            texts += e.localizedMessage.orEmpty()
        }
        for (failing in listOf("account.status", "auth.logout", "account.delete")) {
            val cloud = FakeCloud()
            val store = FakeStore()
            cloud.answers["auth.login"] = { obj("token" to token) }
            // A transport whose own failures quote the token: none of it may come through.
            cloud.answers[failing] = { throw IllegalStateException("$failing failed for $token with $password") }
            val account = account(cloud, store)
            try {
                account.signIn("a@example.com", password)
                texts += account.credential.toString()
                texts += store.saved.toString()
                account.signOut()
                account.signIn("a@example.com", password)
                account.deleteAccount(password)
            } catch (e: CloudException) {
                keep(e)
            }
        }
        // The real connection, to a local port nothing listens on: its failure carries no token or password.
        val real = WebSocketCloudTransport("ws://127.0.0.1:9/ws")
        try {
            real.call("account.delete", obj("password" to password), token, obj("deviceId" to "d"))
            fail("connected")
        } catch (e: CloudException) {
            assertEquals(CloudError.Unreachable, e.error)
            assertNull("no cause to print", e.cause)
            keep(e)
        }
        assertTrue(texts.isNotEmpty())
        for (t in texts) {
            assertFalse(t, t.contains(token))
            assertFalse(t, t.contains(password))
        }
        val store = FakeStore()
        signedIn(FakeCloud(), store)
        assertEquals(token, store.saved?.token)
    }

    @Test
    fun noCloudCodeLogsOrShowsRawText() {
        val src = listOf(File("src/main/java"), File("app/src/main/java")).first { it.isDirectory }
        val files = File(src, "dev/navide/mobile/cloud").listFiles()!!.toList() + File(src, "dev/navide/mobile/ui/CloudScreens.kt")
        for (f in files) {
            val text = f.readText()
            for (bad in listOf("Log.", "println", "Toast", "printStackTrace", ".token}", "\$token", "e.message")) {
                assertFalse("${f.name} uses $bad", text.contains(bad))
            }
        }
    }
}
