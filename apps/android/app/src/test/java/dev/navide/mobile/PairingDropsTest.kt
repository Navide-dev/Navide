package dev.navide.mobile

import dev.navide.mobile.identity.Credential
import dev.navide.mobile.identity.PairedDesktop
import dev.navide.mobile.unpair.PairingDrops
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.yield
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class PairingDropsTest {
    // Built at run time, so no fixture holds a token.
    private fun pairing(name: String) =
        Credential("phone-$name", listOf("tok", name).joinToString("-"), listOf(PairedDesktop("dev-$name", name, "", "p-$name")))

    private val a = pairing("a")
    private val b = pairing("b")
    private val c = pairing("c")

    /** The view model's side: the pairings on screen, those on disk, and a write that may fail. */
    private inner class Phone(vararg start: Credential) {
        val drops = PairingDrops()
        var pairings = start.toList()
        var disk = start.toList()
        var failing = false
        val toldByUser = mutableListOf<String>()

        suspend fun writeDrops(): Boolean = try {
            val w = drops.writePending(pairings) { left, told ->
                // A slow disk: a second removal asked meanwhile waits its turn.
                delay(20)
                check(!failing) { "not written" }
                disk = left
                toldByUser += told.map { it.phoneId }
            }
            if (w != null) pairings = w.left
            true
        } catch (_: IllegalStateException) {
            false
        }

        suspend fun drop(gone: Credential, byUser: Boolean = true): Boolean {
            drops.add(gone, byUser)
            return drops.serialized { writeDrops() }
        }
    }

    @Test
    fun twoRemovalsBackToBackLeaveNeitherOnDiskNorOnScreen() = runBlocking {
        val phone = Phone(a, b, c)
        // Asked one right after the other, each with the list of its own moment: the second never writes the first back.
        listOf(async { phone.drop(a) }, async { yield(); phone.drop(b, byUser = false) }).awaitAll()
        assertEquals(listOf(c), phone.disk)
        assertEquals(listOf(c), phone.pairings)
        assertEquals(listOf("phone-a"), phone.toldByUser)
        assertTrue(phone.drops.pendingIds().isEmpty())
    }

    @Test
    fun aRemovalNotWrittenStaysAndGoesWithTheNextWriteOrTheRetry() = runBlocking {
        val phone = Phone(a, b, c)
        phone.failing = true
        assertEquals(false, phone.drop(a))
        // Still paired, on disk and on screen, and still waiting.
        assertEquals(listOf(a, b, c), phone.disk)
        assertEquals(listOf(a, b, c), phone.pairings)
        assertEquals(setOf("phone-a"), phone.drops.pendingIds())
        // The next removal takes it along.
        phone.failing = false
        assertEquals(true, phone.drop(b))
        assertEquals(listOf(c), phone.disk)
        assertEquals(listOf(c), phone.pairings)
        assertEquals(listOf("phone-a", "phone-b"), phone.toldByUser)
        // Or the retry when the app comes back, alone.
        val again = Phone(a, b)
        again.failing = true
        again.drop(a)
        again.failing = false
        assertEquals(true, again.drops.serialized { again.writeDrops() })
        assertEquals(listOf(b), again.disk)
        assertEquals(listOf(b), again.pairings)
        assertTrue(again.drops.pendingIds().isEmpty())
    }

    @Test
    fun aPairingWritesThePendingRemovalsFirst() = runBlocking {
        val phone = Phone(a, b)
        phone.failing = true
        phone.drop(a)
        phone.failing = false
        // A pairing: the pending removal is written first, then the new list from the pairings of that moment.
        phone.drops.serialized {
            phone.writeDrops()
            phone.pairings = phone.pairings + c
            phone.disk = phone.pairings
        }
        assertEquals(listOf(b, c), phone.disk)
        assertEquals(listOf(b, c), phone.pairings)
    }
}
