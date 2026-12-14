package dev.navide.mobile.pairing

import dev.navide.mobile.identity.Credential

/**
 * Decides when a verified approval may be stored.
 *
 * A pairing scanned in the app stores the approval as soon as it arrives: the
 * user compares the six digits on both screens. A pairing opened from a
 * navide://pair link (anyone can make one) must first have the user type the
 * digits shown on the computer; until they match [code], an approval that
 * arrives is only held here, in memory. A wrong entry or [end] drops it.
 * Whether digits are needed is fixed by how the pairing began, never by the
 * screen shown, and the calls are serialized, so an approval arriving at the
 * same moment as a wrong entry is never stored.
 */
class PairingGate(
    private val code: String,
    entryRequired: Boolean,
    private val store: (Credential) -> Unit,
) {
    private var matched = !entryRequired
    private var held: Credential? = null

    var ended = false
        private set

    /** The approval arrived; stored now only once the digits matched. */
    @Synchronized
    fun approved(credential: Credential) {
        if (ended) return
        if (matched) {
            ended = true
            store(credential)
        } else {
            held = credential
        }
    }

    /** The user's six digits. A wrong entry ends the pairing; returns whether they matched. */
    @Synchronized
    fun enter(digits: String): Boolean {
        if (ended) return false
        if (digits != code) {
            end()
            return false
        }
        matched = true
        val h = held
        held = null
        if (h != null) approved(h)
        return true
    }

    /** The user left or the pairing failed: drop anything held. */
    @Synchronized
    fun end() {
        ended = true
        held = null
    }
}
