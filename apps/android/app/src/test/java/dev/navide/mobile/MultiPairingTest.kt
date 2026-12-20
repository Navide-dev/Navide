package dev.navide.mobile

import dev.navide.mobile.connection.PairErrorCode
import dev.navide.mobile.connection.mergeRosters
import dev.navide.mobile.connection.pairErrorCode
import dev.navide.mobile.identity.Credential
import dev.navide.mobile.identity.PairedDesktop
import dev.navide.mobile.identity.StoredPairings
import dev.navide.mobile.identity.addPairing
import dev.navide.mobile.identity.decodePairings
import dev.navide.mobile.identity.encodePairings
import dev.navide.mobile.identity.pairedDesktops
import dev.navide.mobile.model.DesktopRoster
import dev.navide.mobile.model.PaneSummary
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** Several computers paired at once: how they are kept, added and shown. */
class MultiPairingTest {
    /** Made at run time; never a real token. */
    private fun fakeToken() = "t-" + java.util.UUID.randomUUID()

    private fun credential(phoneId: String, deviceId: String, pairingId: String = "p-$deviceId") =
        Credential(phoneId, fakeToken(), listOf(PairedDesktop(deviceId, "Name $deviceId", "key-$deviceId", pairingId)))

    @Test
    fun theStoredFormWithoutPairingsReadsAsOneCredential() {
        val c = credential("phone-a", "dev-a")
        val old = """{"phoneId":"${c.phoneId}","token":"${c.token}","desktops":[{"deviceId":"dev-a","deviceName":"Name dev-a","signingKey":"key-dev-a","pairingId":"p-dev-a"}]}"""
        assertEquals(listOf(c), decodePairings(old))
    }

    @Test
    fun everyCredentialIsKeptInOneItemFirstAtTheTop() {
        val a = credential("phone-a", "dev-a")
        val b = credential("phone-b", "dev-b")
        val stored = StoredPairings.of(listOf(a, b))!!
        assertEquals(a.phoneId, stored.phoneId)
        assertEquals(listOf(b), stored.pairings)
        assertEquals(listOf(a, b), decodePairings(encodePairings(stored)))
        assertEquals(null, StoredPairings.of(emptyList()))
    }

    @Test
    fun fieldsThisAppDoesNotKnowAreIgnored() {
        val c = credential("phone-a", "dev-a")
        val raw = encodePairings(StoredPairings.of(listOf(c))!!).dropLast(1) + ""","later":1}"""
        assertEquals(listOf(c), decodePairings(raw))
        assertEquals(emptyList<Credential>(), decodePairings("not json"))
    }

    @Test
    fun whenTheFirstEndsTheNextMovesToTheTop() {
        val a = credential("phone-a", "dev-a")
        val b = credential("phone-b", "dev-b")
        val c = credential("phone-c", "dev-c")
        val stored = StoredPairings.of(listOf(a, b, c).filterNot { it == a })!!
        assertEquals(b.phoneId, stored.phoneId)
        assertEquals(listOf(c), stored.pairings)
    }

    @Test
    fun noTokenInTheTextOfACredentialOrTheStoredForm() {
        val a = credential("phone-a", "dev-a")
        val b = credential("phone-b", "dev-b")
        val stored = StoredPairings.of(listOf(a, b))!!
        for (text in listOf(a.toString(), stored.toString(), addPairing(listOf(a), b).toString())) {
            assertFalse(text, text.contains(a.token) || text.contains(b.token))
        }
    }

    @Test
    fun anotherComputerIsAddedAndTheFirstStays() {
        val a = credential("phone-a", "dev-a")
        val b = credential("phone-b", "dev-b")
        val added = addPairing(listOf(a), b)
        assertEquals(listOf(a, b), added.credentials)
        assertTrue(added.replaced.isEmpty())
    }

    @Test
    fun theSameComputerPairedAgainReplacesItsOldCredentialInPlace() {
        val a = credential("phone-a", "dev-a")
        val b = credential("phone-b", "dev-b")
        val again = credential("phone-a2", "dev-a", pairingId = "p-new")
        val added = addPairing(listOf(a, b), again)
        assertEquals(listOf(again, b), added.credentials)
        assertEquals(listOf(a), added.replaced)
        assertEquals(listOf("dev-a", "dev-b"), pairedDesktops(added.credentials).map { it.deviceId })
    }

    @Test
    fun thePhoneLimitHasItsOwnError() {
        assertEquals(PairErrorCode.PhoneLimit, pairErrorCode("phone_limit", accepted = false))
        assertEquals(PairErrorCode.PhoneLimit, pairErrorCode("phone_limit", accepted = true))
    }

    private fun desk(id: String, status: String = "idle", awaiting: String? = null) =
        DesktopRoster(id, id, listOf(PaneSummary("p", "claude", status, awaiting?.let { dev.navide.mobile.model.AwaitingKind.Question }, "w")))

    @Test
    fun rostersMergeEachComputerOnceAndADownConnectionShowsItsComputerOffline() {
        val merged = mergeRosters(listOf(listOf(desk("a")) to true, listOf(desk("b", "busy", "q"), desk("a", "busy")) to false))
        assertEquals(listOf("a", "b"), merged.desktops.map { it.deviceId })
        assertEquals("idle", merged.desktops[0].panes.single().status)
        assertEquals("disconnected", merged.desktops[1].panes.single().status)
        assertEquals(null, merged.desktops[1].panes.single().awaitingKind)
        assertEquals(setOf("b"), merged.offline)
    }

    @Test
    fun eachComputerThatRemovedThisPhoneGetsOneNoticeInOrder() {
        val office = credential("phone-a", "dev-a")
        val home = credential("phone-b", "dev-b")
        val once = withRemovedComputer(emptyList(), office)
        assertEquals(listOf("Name dev-a"), once)
        assertEquals(once, withRemovedComputer(once, office))
        assertEquals(listOf("Name dev-a", "Name dev-b"), withRemovedComputer(once, home))
    }

    @Test
    fun unpairingOneOfTwoComputersKeepsTheOther() {
        val a = credential("phone-a", "dev-a")
        val b = credential("phone-b", "dev-b")
        assertEquals(UnpairOneStep.One(b, listOf(a)), unpairOneStep(listOf(a, b), "dev-b"))
        assertEquals(UnpairOneStep.None, unpairOneStep(listOf(a, b), "dev-x"))
    }

    @Test
    fun unpairingTheLastComputerRunsTheFullUnpair() {
        val a = credential("phone-a", "dev-a")
        assertEquals(UnpairOneStep.All, unpairOneStep(listOf(a), "dev-a"))
    }
}
