package dev.navide.mobile.unpair

import dev.navide.mobile.identity.Credential
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/**
 * Computers leaving this phone one at a time (the user unpaired one, or a
 * computer removed it) while others stay. Each is written against the pairings
 * of the moment the write runs, never those of the moment it was asked for, so
 * a second removal cannot write the first one back. A removal whose write
 * fails stays pending and goes with the next write.
 */
internal class PairingDrops {
    /** [byUser]: the user unpaired it, so the computer is told with a signed frame. */
    class Drop(val gone: Credential, val byUser: Boolean)

    /** What one write took off: [left] stays paired. */
    class Written(val left: List<Credential>, val drops: List<Drop>)

    private val lock = Mutex()
    private val pending = LinkedHashMap<String, Drop>()

    @Synchronized
    fun add(gone: Credential, byUser: Boolean) {
        pending[gone.phoneId] = Drop(gone, byUser || pending[gone.phoneId]?.byUser == true)
    }

    /** The phoneIds still waiting for their write. */
    @Synchronized
    fun pendingIds(): Set<String> = pending.keys.toSet()

    @Synchronized
    fun clear() = pending.clear()

    @Synchronized
    private fun snapshot(): List<Drop> = pending.values.toList()

    @Synchronized
    private fun done(drops: List<Drop>) {
        for (d in drops) if (pending[d.gone.phoneId] === d) pending.remove(d.gone.phoneId)
    }

    /** Every write of the pairings (a removal, a pairing, forgetting them all) runs here, one at a time. */
    suspend fun <T> serialized(block: suspend () -> T): T = lock.withLock { block() }

    /**
     * Inside [serialized]: writes every pending removal against [current], the
     * pairings now. Null when none is pending; a write that throws leaves them
     * all pending and throws.
     */
    suspend fun writePending(
        current: List<Credential>,
        write: suspend (left: List<Credential>, toldByUser: List<Credential>) -> Unit,
    ): Written? {
        val drops = snapshot()
        if (drops.isEmpty()) return null
        val ids = drops.map { it.gone.phoneId }.toSet()
        val left = current.filterNot { it.phoneId in ids }
        write(left, drops.filter { it.byUser }.map { it.gone })
        done(drops)
        return Written(left, drops)
    }
}
