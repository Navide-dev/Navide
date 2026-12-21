package dev.navide.mobile

import dev.navide.mobile.cloud.AccountCloudTransport
import dev.navide.mobile.cloud.CloudAccount
import dev.navide.mobile.cloud.CloudCredential
import dev.navide.mobile.cloud.CloudError
import dev.navide.mobile.cloud.CloudException
import dev.navide.mobile.cloud.CloudStore
import dev.navide.mobile.cloud.CloudTransport
import dev.navide.mobile.cloud.RelayCloudTransport
import dev.navide.mobile.cloud.cloudError
import dev.navide.mobile.cloud.cloudErrorMessage
import dev.navide.mobile.cloud.forgetAccountWidgets
import dev.navide.mobile.widgets.AgentWidgetStore
import dev.navide.mobile.widgets.FakeWidgetRelay
import dev.navide.mobile.widgets.WidgetRelayEvent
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
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

class CloudAccountTest {
    /** Answers each frame type from a table, as the relay would on the phone's session, and records what was sent. */
    private class FakeCloud : CloudTransport {
        val answers = mutableMapOf<String, (JsonObject) -> JsonObject>()
        val sent = mutableListOf<JsonObject>()
        val types get() = sent.map { it["type"]!!.jsonPrimitive.content }

        override suspend fun request(frame: JsonObject): JsonObject {
            sent += frame
            val type = frame["type"]!!.jsonPrimitive.content
            return (answers[type] ?: { f -> reply(f, DEFAULT[type] ?: "error") })(frame)
        }

        fun fail(type: String, error: CloudError) {
            answers[type] = { throw CloudException(error) }
        }

        /** `{type:"error", code, reqId}`, as the relay answers on the phone's session. */
        fun refuse(type: String, code: String) {
            answers[type] = { f -> reply(f, "error", "code" to code) }
        }

        companion object {
            val DEFAULT = mapOf(
                "mobile.account.status" to "mobile.account",
                "mobile.account.logout" to "mobile.account.loggedOut",
                "mobile.account.delete" to "mobile.account.deleted",
            )
        }
    }

    /** The phone's sealed store, in memory, with the widget keys signing out removes. */
    private class FakeStore : CloudStore {
        var saved: CloudCredential? = null
        var pendingLogout: String? = null
        var widgetKey: String? = "k-and-epoch"
        var exchangeKey: String? = "x25519"

        override fun loadCloudCredential() = saved
        override fun saveCloudCredential(credential: CloudCredential) {
            saved = credential
        }
        override fun clearCloudCredential() {
            saved = null
        }
        override fun loadPendingLogout() = pendingLogout
        override fun savePendingLogout(token: String) {
            pendingLogout = token
        }
        override fun clearPendingLogout() {
            pendingLogout = null
        }
        fun clearWidgetKeys() {
            widgetKey = null
            exchangeKey = null
        }
    }

    // Built at run time, so no fixture holds a token or password.
    private val token = listOf("tok", "en", "-", "1").joinToString("")
    private val password = listOf("pa", "ss").joinToString("")

    private fun obj(vararg pairs: Pair<String, Any>) = JsonObject(pairs.associate { (k, v) -> k to if (v is Boolean) JsonPrimitive(v) else JsonPrimitive(v.toString()) })

    private fun account(cloud: FakeCloud, store: FakeStore, forget: suspend () -> Unit = {}) = CloudAccount(cloud, store, forget)

    private fun signedIn(cloud: FakeCloud, store: FakeStore, forget: suspend () -> Unit = {}): CloudAccount {
        cloud.answers["mobile.account.login"] = { f -> reply(f, "mobile.account", "token" to token) }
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
        cloud.answers["mobile.account.login"] = { f -> reply(f, "mobile.account", "token" to token, "tokenId" to "t1", "email" to "a@example.com", "displayName" to "A") }
        cloud.answers["mobile.account.status"] = { f -> reply(f, "mobile.account", "email" to "a@example.com", "displayName" to "Ann") }
        val account = account(cloud, store)
        assertFalse(account.signedIn)

        account.signIn("a@example.com", password)

        assertEquals(listOf("mobile.account.login", "mobile.account.status"), cloud.types)
        val login = cloud.sent[0]
        assertEquals(setOf("type", "reqId", "email", "password"), login.keys)
        assertEquals(password, login["password"]?.jsonPrimitive?.content)
        assertEquals("the status rides the signed-in session: no token in the frame", setOf("type", "reqId"), cloud.sent[1].keys)
        assertNotEquals(login["reqId"], cloud.sent[1]["reqId"])
        assertTrue(account.signedIn)
        assertEquals(CloudCredential(token, "a@example.com", "Ann"), account.credential)
        assertEquals(account.credential, store.saved)
        assertEquals("the next mobile.hello carries it", token, account.accountToken)
        assertEquals("still signed in after a restart", account.credential, account(cloud, store).credential)
    }

    @Test
    fun aFailedSignInKeepsNothing() = runBlocking<Unit> {
        val cases = listOf(
            Triple("mobile.account.login", "auth_rejected", CloudError.Rejected),
            Triple("mobile.account.login", "rate_limited", CloudError.TooManyTries),
            Triple("mobile.account.status", "device_limit", CloudError.DeviceLimit),
            Triple("mobile.account.status", "bad_request", CloudError.Unreachable),
        )
        for ((failing, code, error) in cases) {
            val cloud = FakeCloud()
            val store = FakeStore()
            cloud.answers["mobile.account.login"] = { f -> reply(f, "mobile.account", "token" to token) }
            cloud.refuse(failing, code)
            val account = account(cloud, store)
            expectError(error) { account.signIn("a@example.com", password) }
            assertFalse(account.signedIn)
            assertNull(store.saved)
        }
        // Not connected: the transport cannot reach the relay.
        val cloud = FakeCloud()
        cloud.fail("mobile.account.login", CloudError.Unreachable)
        expectError(CloudError.Unreachable) { account(cloud, FakeStore()).signIn("a@example.com", password) }
    }

    @Test
    fun aLoginWithoutATokenIsUnreachable() = runBlocking {
        val cloud = FakeCloud()
        cloud.answers["mobile.account.login"] = { f -> reply(f, "mobile.account") }
        val account = account(cloud, FakeStore())
        expectError(CloudError.Unreachable) { account.signIn("a@example.com", password) }
        assertEquals(listOf("mobile.account.login"), cloud.types)
    }

    @Test
    fun whenTheStatusFailsTheIssuedTokenIsLoggedOut() = runBlocking<Unit> {
        val cloud = FakeCloud()
        cloud.answers["mobile.account.login"] = { f -> reply(f, "mobile.account", "token" to token) }
        cloud.refuse("mobile.account.status", "device_limit")
        expectError(CloudError.DeviceLimit) { account(cloud, FakeStore()).signIn("a@example.com", password) }
        assertEquals("a token the phone will not keep is revoked", listOf("mobile.account.login", "mobile.account.status", "mobile.account.logout"), cloud.types)
    }

    @Test
    fun theStatusErrorIsShownEvenWhenTheLogoutFails() = runBlocking<Unit> {
        val cloud = FakeCloud()
        cloud.answers["mobile.account.login"] = { f -> reply(f, "mobile.account", "token" to token) }
        cloud.refuse("mobile.account.status", "rate_limited")
        cloud.fail("mobile.account.logout", CloudError.Unreachable)
        expectError(CloudError.TooManyTries) { account(cloud, FakeStore()).signIn("a@example.com", password) }
        assertEquals("mobile.account.logout", cloud.types.last())
    }

    // The five messages

    @Test
    fun serverCodesMapToTheirErrors() {
        assertEquals(CloudError.Rejected, cloudError("auth_rejected"))
        assertEquals(CloudError.TooManyTries, cloudError("rate_limited"))
        assertEquals(CloudError.Unreachable, cloudError("signed_out"))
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
        assertEquals(23, keys.size)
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
    fun anOnlineSignOutLogsOutBeforeClearing() = runBlocking {
        val cloud = FakeCloud()
        val store = FakeStore()
        val widgets = widgetStore()
        var sentFirst: List<String>? = null
        val account = signedIn(cloud, store) {
            sentFirst = cloud.types
            forgetAccountWidgets(widgets, store::clearWidgetKeys)
        }

        account.signOut()

        assertEquals("mobile.account.logout", sentFirst?.last())
        assertFalse(account.signedIn)
        assertNull(store.saved)
        assertNull("the relay ended the token: nothing kept", store.pendingLogout)
        assertNull(account.accountToken)
        assertTrue(widgets.all().isEmpty())
        assertNull(widgets.kvValue("kv:a"))
        assertNull("K and its epoch", store.widgetKey)
        assertNull("the X25519 widget key", store.exchangeKey)
        assertEquals("home-screen widgets stay placed, showing the widget is gone", mapOf(7 to "w1"), widgets.placements())
    }

    @Test
    fun anOfflineSignOutClearsAtOnceAndLogsOutOnTheNextConnection() = runBlocking {
        val cloud = FakeCloud()
        val store = FakeStore()
        val widgets = widgetStore()
        val account = signedIn(cloud, store) { forgetAccountWidgets(widgets, store::clearWidgetKeys) }
        cloud.fail("mobile.account.logout", CloudError.Unreachable)

        account.signOut()

        // What the user sees is the same as online: signed out, widgets and keys gone.
        assertFalse(account.signedIn)
        assertNull(store.saved)
        assertTrue(widgets.all().isEmpty())
        assertNull(store.widgetKey)
        assertNull(store.exchangeKey)
        // The token is kept only to be logged out.
        assertEquals(token, store.pendingLogout)
        assertEquals("the next mobile.hello carries it", token, account.accountToken)
        assertEquals("a restart keeps it pending", token, account(cloud, store).accountToken)

        // Still unreachable on the next connection: kept.
        account.logOutPending()
        assertEquals(token, store.pendingLogout)

        // Reachable: logged out, then forgotten.
        cloud.answers.remove("mobile.account.logout")
        val before = cloud.sent.size
        account.logOutPending()
        assertEquals(listOf("mobile.account.logout"), cloud.types.drop(before))
        assertNull(store.pendingLogout)
        assertNull(account.accountToken)

        // Nothing pending: nothing sent.
        account.logOutPending()
        assertEquals(before + 1, cloud.sent.size)
    }

    @Test
    fun aPendingLogoutTheRelayAlreadyEndedIsForgotten() = runBlocking {
        val cloud = FakeCloud()
        val store = FakeStore()
        val account = signedIn(cloud, store)
        cloud.fail("mobile.account.logout", CloudError.Unreachable)
        account.signOut()
        // The token no longer signs the session in: signed_out.
        cloud.refuse("mobile.account.logout", "signed_out")
        account.logOutPending()
        assertNull(store.pendingLogout)
    }

    @Test
    fun aSignOutWhoseWidgetKeysCannotBeClearedStaysSignedInAndCanBeTriedAgain() = runBlocking {
        val cloud = FakeCloud()
        val store = FakeStore()
        var failing = true
        val account = signedIn(cloud, store) { check(!failing) { "not written" } }
        assertTrue(runCatching { account.signOut() }.isFailure)
        assertTrue(account.signedIn)
        assertNotNull(store.loadCloudCredential())
        failing = false
        account.signOut()
        assertFalse(account.signedIn)
        assertNull(store.loadCloudCredential())
    }

    @Test
    fun signingInAgainReplacesAPendingLogout() = runBlocking {
        val cloud = FakeCloud()
        val store = FakeStore()
        val account = signedIn(cloud, store)
        cloud.fail("mobile.account.logout", CloudError.Unreachable)
        account.signOut()
        assertEquals(token, store.pendingLogout)
        // A login on the session ends the token it carried.
        account.signIn("a@example.com", password)
        assertNull(store.pendingLogout)
        assertEquals(token, account.accountToken)
        val before = cloud.sent.size
        account.logOutPending()
        assertEquals("signed in: no logout", before, cloud.sent.size)
    }

    @Test
    fun aPendingTokenIsNeverUsedForSyncOrAccountFrames() = runBlocking {
        val relay = FakeWidgetRelay()
        relay.signedIn = false
        relay.register("a@example.com", password)
        relay.connect()
        val store = FakeStore()
        val onRelay = CloudAccount(RelayCloudTransport(relay), store) {}
        onRelay.signIn("a@example.com", password)
        val issued = store.saved!!.token
        relay.disconnect()
        onRelay.signOut()
        assertEquals(issued, store.pendingLogout)
        assertTrue("the relay never heard it", relay.tokenValid(issued))

        val before = relay.received.size
        relay.connect(accountToken = onRelay.accountToken)
        onRelay.logOutPending()
        assertEquals("only the logout went", listOf("mobile.account.logout"), relay.received.drop(before).map { it["type"]!!.jsonPrimitive.content })
        assertFalse(relay.tokenValid(issued))
        assertNull(store.pendingLogout)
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

        account.deleteAccount(password)

        val sent = cloud.sent.last()
        assertEquals("mobile.account.delete", sent["type"]?.jsonPrimitive?.content)
        assertEquals(password, sent["password"]?.jsonPrimitive?.content)
        assertFalse(account.signedIn)
        assertNull(store.saved)
        assertNull(store.pendingLogout)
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

        cloud.refuse("mobile.account.delete", "auth_rejected")
        expectError(CloudError.Rejected) { account.deleteAccount("nope") }
        assertEquals("nope", cloud.sent.last()["password"]?.jsonPrimitive?.content)
        assertTrue(account.signedIn)
        assertNotNull(store.saved)
        assertEquals(0, forgot)

        // Offline: deleting needs the relay, so nothing changes.
        cloud.fail("mobile.account.delete", CloudError.Unreachable)
        expectError(CloudError.Unreachable) { account.deleteAccount(password) }
        assertTrue(account.signedIn)

        cloud.answers.remove("mobile.account.delete")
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
        account.logOutPending()
        assertTrue(cloud.sent.isEmpty())
        assertEquals(0, forgot)
    }

    @Test
    fun thePhoneNeverSendsAuthHello() = runBlocking<Unit> {
        // Every path through the account, over the fake relay's session.
        val relay = FakeWidgetRelay()
        relay.signedIn = false
        relay.register("a@example.com", password)
        relay.connect()
        val store = FakeStore()
        val account = CloudAccount(RelayCloudTransport(relay), store) {}
        relay.failNext("mobile.account.login", "rate_limited")
        expectError(CloudError.TooManyTries) { account.signIn("a@example.com", password) }
        expectError(CloudError.Rejected) { account.signIn("a@example.com", "nope") }
        account.signIn("a@example.com", password)
        account.signOut()
        account.signIn("a@example.com", password)
        relay.disconnect()
        account.signOut()
        relay.connect(accountToken = account.accountToken)
        account.logOutPending()
        account.signIn("a@example.com", password)
        account.deleteAccount(password)
        val types = relay.received.map { it["type"]!!.jsonPrimitive.content }
        assertTrue(types.isNotEmpty())
        assertTrue(types.toString(), types.none { it.startsWith("auth.") })

        // And no code of the app can send one.
        val src = listOf(File("src/main/java"), File("app/src/main/java")).first { it.isDirectory }
        for (f in src.walkTopDown().filter { it.extension == "kt" }) assertFalse(f.name, f.readText().contains("auth.hello"))
    }

    // A phone that is not paired

    private class Unpaired(val relay: FakeWidgetRelay, val store: FakeStore = FakeStore(), forget: suspend () -> Unit = {}) {
        /** False: the relay cannot be reached. */
        var online = true
        val events = mutableListOf<WidgetRelayEvent.Connection>()
        lateinit var account: CloudAccount

        init {
            relay.subscribe { if (it is WidgetRelayEvent.Connection) events += it }
            account = CloudAccount(
                AccountCloudTransport(
                    relay,
                    paired = { false },
                    authLogin = { e, p -> if (online) relay.authLogin(e, p) else throw java.io.IOException() },
                    openSession = { if (online) relay.connectUnpaired(it) },
                    accountToken = { account.accountToken },
                    timeoutMs = 200,
                ),
                store,
                forget,
            )
        }
    }

    private fun unpairedRelay() = FakeWidgetRelay().apply {
        signedIn = false
        register("a@example.com", password)
    }

    @Test
    fun anUnpairedPhoneSignsInWithAuthLoginThenSaysHelloWithItsToken() = runBlocking<Unit> {
        val u = Unpaired(unpairedRelay())
        u.relay.failNext("auth.login", "RATE_LIMITED")
        expectError(CloudError.TooManyTries) { u.account.signIn("a@example.com", password) }
        expectError(CloudError.Rejected) { u.account.signIn("a@example.com", "nope") }
        assertFalse(u.relay.connected)

        u.account.signIn("a@example.com", password)

        assertEquals(listOf("a@example.com", "a@example.com", "a@example.com"), u.relay.authLogins)
        assertTrue(u.relay.connected)
        assertFalse(u.relay.paired)
        assertEquals("the status went on the session the token opened", listOf("mobile.account.status"), u.relay.received.map { it["type"]!!.jsonPrimitive.content })
        assertTrue(u.account.signedIn)
        assertTrue(u.relay.tokenValid(u.store.saved!!.token))
    }

    @Test
    fun anUnpairedHelloWithTheAccountTokenIsReadyAndSignedIn() = runBlocking<Unit> {
        val u = Unpaired(unpairedRelay())
        u.account.signIn("a@example.com", password)
        u.relay.disconnect()
        u.events.clear()
        u.relay.connectUnpaired(u.account.accountToken!!)
        assertEquals(listOf(WidgetRelayEvent.Connection(true, signedIn = true)), u.events)
        assertFalse(u.relay.paired)
    }

    @Test
    fun widgetFramesOnAnUnpairedSessionGetNotFound() = runBlocking<Unit> {
        val u = Unpaired(unpairedRelay())
        u.account.signIn("a@example.com", password)
        val answers = mutableListOf<JsonObject>()
        u.relay.subscribe { if (it is WidgetRelayEvent.Frame) answers += it.frame }
        u.relay.send(obj("type" to "mobile.widgets.sync", "reqId" to "s1", "cursor" to 0))
        u.relay.send(obj("type" to "mobile.widget.remove", "reqId" to "s2"))
        u.relay.send(obj("type" to "mobile.pair.redeem", "reqId" to "s3"))
        assertEquals(listOf("not_found", "not_found", "unsupported"), answers.map { it["code"]!!.jsonPrimitive.content })
    }

    @Test
    fun a4401MeansSignedOut() = runBlocking<Unit> {
        var forgot = 0
        val u = Unpaired(unpairedRelay(), forget = { forgot++ })
        u.account.signIn("a@example.com", password)
        val issued = u.store.saved!!.token
        u.relay.disconnect()
        u.relay.revokeToken(issued)

        // The relay closes the hello with 4401.
        u.events.clear()
        u.relay.connectUnpaired(issued)
        assertEquals(listOf(WidgetRelayEvent.Connection(false, signedIn = false)), u.events)
        u.account.tokenRejected()
        assertFalse(u.account.signedIn)
        assertNull(u.store.saved)
        assertNull(u.account.accountToken)
        assertEquals(1, forgot)

        // Signing out with a token the relay refuses: nothing left pending.
        val v = Unpaired(unpairedRelay())
        v.account.signIn("a@example.com", password)
        v.relay.disconnect()
        v.relay.revokeToken(v.store.saved!!.token)
        v.account.signOut()
        assertFalse(v.account.signedIn)
        assertNull(v.store.pendingLogout)
    }

    @Test
    fun aPendingLogoutGoesOnAnUnpairedSession() = runBlocking<Unit> {
        val u = Unpaired(unpairedRelay())
        u.account.signIn("a@example.com", password)
        val issued = u.store.saved!!.token
        u.relay.disconnect()
        u.online = false

        u.account.signOut()
        assertFalse(u.account.signedIn)
        assertEquals(issued, u.store.pendingLogout)

        u.online = true
        val before = u.relay.received.size
        u.account.logOutPending()
        assertFalse(u.relay.paired)
        assertEquals(listOf("mobile.account.logout"), u.relay.received.drop(before).map { it["type"]!!.jsonPrimitive.content })
        assertFalse(u.relay.tokenValid(issued))
        assertNull(u.store.pendingLogout)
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
        for (failing in listOf("mobile.account.status", "mobile.account.logout", "mobile.account.delete")) {
            val cloud = FakeCloud()
            val store = FakeStore()
            cloud.answers["mobile.account.login"] = { f -> reply(f, "mobile.account", "token" to token) }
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
        // The relay session, not connected: its failure carries no token or password.
        val real = RelayCloudTransport(FakeWidgetRelay())
        try {
            real.request(obj("type" to "mobile.account.delete", "reqId" to "r1", "password" to password))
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

/** The relay's answer to [f]: same reqId. */
private fun reply(f: JsonObject, type: String, vararg fields: Pair<String, String>) =
    JsonObject(mapOf("type" to JsonPrimitive(type), "reqId" to f["reqId"]!!) + fields.map { (k, v) -> k to JsonPrimitive(v) } + (if (type == "error" && fields.isEmpty()) mapOf("code" to JsonPrimitive("bad_request")) else emptyMap()))
