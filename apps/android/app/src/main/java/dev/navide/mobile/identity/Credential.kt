package dev.navide.mobile.identity

import kotlinx.serialization.Serializable

/** [pairingId] is what the computer made for this pairing; "" for one paired before it sent one. */
@Serializable
data class PairedDesktop(val deviceId: String, val deviceName: String, val signingKey: String, val pairingId: String = "")

/** What a desktop issued when it trusted this phone. */
@Serializable
data class Credential(val phoneId: String, val token: String, val desktops: List<PairedDesktop>) {
    override fun toString(): String = "Credential(phoneId=$phoneId, desktops=${desktops.size})"
}
