package dev.navide.mobile.identity

import kotlinx.serialization.Serializable

/** [pairingId] is what the computer made for this pairing; "" for one paired before it sent one. */
@Serializable
data class PairedDesktop(val deviceId: String, val deviceName: String, val signingKey: String, val pairingId: String = "")

/** What a desktop issued when it trusted this phone. One credential is bound to one computer. */
@Serializable
data class Credential(val phoneId: String, val token: String, val desktops: List<PairedDesktop>) {
    override fun toString(): String = "Credential(phoneId=$phoneId, desktops=${desktops.size})"
}

/**
 * Every credential this phone holds, as stored: the first at the top level
 * (the form kept before a phone could pair more than one computer), the
 * others in [pairings], in the order they were paired.
 */
@Serializable
data class StoredPairings(
    val phoneId: String,
    val token: String,
    val desktops: List<PairedDesktop>,
    val pairings: List<Credential> = emptyList(),
) {
    val all: List<Credential> get() = listOf(Credential(phoneId, token, desktops)) + pairings

    override fun toString(): String = "StoredPairings(${all.size})"

    companion object {
        /** Null for none: nothing is stored then. */
        fun of(credentials: List<Credential>): StoredPairings? =
            credentials.firstOrNull()?.let { StoredPairings(it.phoneId, it.token, it.desktops, credentials.drop(1)) }
    }
}

/** What adding a credential leaves: the credentials to keep, and those it replaced, to unpair. */
data class AddedPairing(val credentials: List<Credential>, val replaced: List<Credential>)

/**
 * Adds [added] to [credentials]. A credential for a computer [added] is also
 * for (the same computer paired again) is replaced in its place and returned
 * in [AddedPairing.replaced], so each computer is listed once.
 */
fun addPairing(credentials: List<Credential>, added: Credential): AddedPairing {
    val ids = added.desktops.map { it.deviceId }.toSet()
    val replaced = credentials.filter { c -> c.phoneId != added.phoneId && c.desktops.any { it.deviceId in ids } }
    val kept = credentials.filterNot { it.phoneId == added.phoneId }
    val at = kept.indexOfFirst { it in replaced }
    val next = if (at < 0) kept + added else kept.take(at) + added + kept.drop(at + 1).filterNot { it in replaced }
    return AddedPairing(next, replaced)
}

/** The computers of [credentials], each once. */
fun pairedDesktops(credentials: List<Credential>): List<PairedDesktop> = credentials.flatMap { it.desktops }.distinctBy { it.deviceId }

/** The credential [deviceId] belongs to, or null. */
fun credentialFor(credentials: Collection<Credential>, deviceId: String): Credential? =
    credentials.firstOrNull { c -> c.desktops.any { it.deviceId == deviceId } }
