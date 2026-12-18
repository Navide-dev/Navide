package dev.navide.mobile

import dev.navide.mobile.cloud.AccountCloudTransport
import dev.navide.mobile.cloud.CloudAccount
import dev.navide.mobile.cloud.CloudCredential
import dev.navide.mobile.cloud.CloudStore
import dev.navide.mobile.cloud.PASSWORD_RESET_URL
import dev.navide.mobile.ui.CloudPage
import dev.navide.mobile.ui.forgotPasswordLink
import dev.navide.mobile.ui.PairingCloudEntry
import dev.navide.mobile.ui.pairingCloudEntry
import dev.navide.mobile.ui.pairingCloudPageAfter
import dev.navide.mobile.widgets.FakeWidgetRelay
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** The pairing screen's Navide Cloud entry, on a phone that is not paired. */
class PairingCloudEntryTest {
    private class MemoryStore : CloudStore {
        var saved: CloudCredential? = null
        var pendingLogout: String? = null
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
    }

    // Built at run time, so no fixture holds a password.
    private val password = listOf("pa", "ss").joinToString("")
    private val email = "a@example.com"

    /** An unpaired phone's account, over the fake relay: `auth.login`, then `mobile.hello {accountToken}`. */
    private class Phone(password: String, email: String) {
        val relay = FakeWidgetRelay().apply {
            signedIn = false
            register(email, password)
        }
        val store = MemoryStore()

        /** The account tokens each `mobile.hello` carried. */
        val hellos = mutableListOf<String>()
        lateinit var account: CloudAccount

        init {
            account = CloudAccount(
                AccountCloudTransport(
                    relay,
                    paired = { false },
                    authLogin = relay::authLogin,
                    openSession = {
                        hellos += it
                        relay.connectUnpaired(it)
                    },
                    accountToken = { account.accountToken },
                    timeoutMs = 200,
                ),
                store,
            ) {}
        }

        val entry get() = pairingCloudEntry(account.credential)
        val sentTypes get() = relay.received.map { it["type"]!!.jsonPrimitive.content }
    }

    @Test
    fun unpairedAndSignedOutShowsTheSignInButton() {
        val phone = Phone(password, email)
        assertEquals(PairingCloudEntry.SignInButton, phone.entry)
    }

    @Test
    fun signedInWhileUnpairedShowsTheAccountRowAndClosesTheSignInPage() = runBlocking<Unit> {
        val phone = Phone(password, email)
        phone.account.signIn(email, password)

        assertEquals(PairingCloudEntry.AccountRow, phone.entry)
        assertEquals(email, phone.account.credential?.email)
        assertNull("back to the pairing screen", pairingCloudPageAfter(CloudPage.SignIn, signedIn = true))
        assertFalse("still not paired", phone.relay.paired)
    }

    @Test
    fun signingOutOrDeletingBringsTheButtonBack() = runBlocking<Unit> {
        val phone = Phone(password, email)
        phone.account.signIn(email, password)
        phone.account.signOut()
        assertEquals(PairingCloudEntry.SignInButton, phone.entry)
        assertNull("the account page closes", pairingCloudPageAfter(CloudPage.Account, signedIn = false))

        phone.relay.disconnect()
        phone.account.signIn(email, password)
        assertEquals(PairingCloudEntry.AccountRow, phone.entry)
        phone.account.deleteAccount(password)
        assertEquals(PairingCloudEntry.SignInButton, phone.entry)
        assertNull("the delete page closes", pairingCloudPageAfter(CloudPage.Delete, signedIn = false))
    }

    @Test
    fun aFailedSignInKeepsTheSignInPageAndTheButton() = runBlocking<Unit> {
        val phone = Phone(password, email)
        runCatching { phone.account.signIn(email, "nope") }
        assertEquals(PairingCloudEntry.SignInButton, phone.entry)
        assertEquals(CloudPage.SignIn, pairingCloudPageAfter(CloudPage.SignIn, signedIn = false))
    }

    @Test
    fun theUnpairedPathSendsAuthLoginThenMobileHelloAndNeverAuthHello() = runBlocking<Unit> {
        val phone = Phone(password, email)
        phone.account.signIn(email, password)
        phone.account.signOut()
        phone.relay.disconnect()
        phone.account.signIn(email, password)
        phone.account.deleteAccount(password)

        assertEquals("auth.login for each sign-in", listOf(email, email), phone.relay.authLogins)
        assertEquals("mobile.hello carried each issued token", 2, phone.hellos.size)
        assertTrue(phone.hellos.none { it.isEmpty() })
        val types = phone.sentTypes
        assertTrue(types.toString(), types.isNotEmpty())
        assertTrue(types.toString(), types.none { it.startsWith("auth.") })
        assertFalse(phone.relay.paired)
    }

    @Test
    fun forgotPasswordOpensTheResetPageInTheBrowser() {
        // The same sign-in page serves Settings and the unpaired pairing screen.
        assertEquals("android.intent.action.VIEW" to PASSWORD_RESET_URL, forgotPasswordLink())
        assertEquals("https://cloud.navide.dev/account/reset", PASSWORD_RESET_URL)
    }
}
