package dev.navide.mobile

import dev.navide.mobile.identity.Credential
import dev.navide.mobile.identity.PairedDesktop
import dev.navide.mobile.pairing.PairingGate
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class PairingGateTest {
    private val credential = Credential("phone-1", "fake-token", listOf(PairedDesktop("desk-1", "Desk", "A".repeat(43))))
    private val stored = mutableListOf<Credential>()

    private fun gate(linked: Boolean) = PairingGate("042917", entryRequired = linked, store = { stored += it })

    @Test
    fun linkHoldsApprovalUntilTheDigitsMatch() {
        val g = gate(linked = true)
        g.approved(credential)
        assertTrue(stored.isEmpty())
        assertTrue(g.enter("042917"))
        assertEquals(listOf(credential), stored)
    }

    @Test
    fun linkStoresAnApprovalThatArrivesAfterTheDigitsMatch() {
        val g = gate(linked = true)
        assertTrue(g.enter("042917"))
        assertTrue(stored.isEmpty())
        g.approved(credential)
        assertEquals(listOf(credential), stored)
    }

    @Test
    fun wrongDigitsEndThePairingAndStoreNothing() {
        val g = gate(linked = true)
        g.approved(credential)
        assertFalse(g.enter("042918"))
        assertTrue(g.ended)
        // Neither the right digits nor a later approval revive it.
        assertFalse(g.enter("042917"))
        g.approved(credential)
        assertTrue(stored.isEmpty())
    }

    @Test
    fun wrongDigitsBeforeTheApprovalStoreNothing() {
        val g = gate(linked = true)
        assertFalse(g.enter("000000"))
        g.approved(credential)
        assertTrue(stored.isEmpty())
    }

    @Test
    fun leavingDropsAHeldApproval() {
        val g = gate(linked = true)
        g.approved(credential)
        g.end()
        assertFalse(g.enter("042917"))
        assertTrue(stored.isEmpty())
    }

    @Test
    fun scanStoresTheApprovalAsSoonAsItArrives() {
        val g = gate(linked = false)
        g.approved(credential)
        assertEquals(listOf(credential), stored)
        g.approved(credential)
        assertEquals(1, stored.size)
    }

    @Test
    fun aWrongEntryAndAnApprovalAtTheSameMomentStoreNothing() {
        repeat(500) {
            val got = java.util.Collections.synchronizedList(mutableListOf<Any>())
            val g = dev.navide.mobile.pairing.PairingGate("042917", entryRequired = true) { got.add(it) }
            val start = java.util.concurrent.CountDownLatch(1)
            val a = Thread { start.await(); g.approved(credential) }
            val b = Thread { start.await(); g.enter("000000") }
            a.start(); b.start(); start.countDown(); a.join(); b.join()
            assertTrue(got.isEmpty())
            assertFalse(g.enter("042917"))
            assertTrue(got.isEmpty())
        }
    }
}
