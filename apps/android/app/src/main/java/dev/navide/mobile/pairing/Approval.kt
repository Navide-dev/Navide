package dev.navide.mobile.pairing

import dev.navide.mobile.connection.PairError
import dev.navide.mobile.connection.PairErrorCode
import dev.navide.mobile.connection.millis
import dev.navide.mobile.connection.mobileProtocol
import dev.navide.mobile.connection.protocolTooOld
import dev.navide.mobile.identity.Credential
import dev.navide.mobile.identity.PairedDesktop
import dev.navide.mobile.identity.verify
import dev.navide.mobile.model.str
import kotlinx.serialization.json.JsonObject

/**
 * Checks a `mobile.pair.approved` frame against the key from the QR code
 * before anything is stored. v1 signs desktopId, phoneKey and phoneNonce; v2
 * also binds the issued phoneId and an expiry that must not have passed.
 * Returns null when the approval must be refused.
 */
fun acceptApproval(offer: PairOffer, phoneKey: String, phoneNonce: String, f: JsonObject, now: Long): Credential? {
    val signature = f["signature"].str() ?: return null
    val token = f["token"].str() ?: return null
    val phoneId = f["phoneId"].str() ?: return null
    val message = when (f["signatureVersion"].millis()) {
        null, 1L -> approvalMessage(offer.desktopId, phoneKey, phoneNonce)
        2L -> {
            val expiresAt = f["expiresAt"].millis() ?: return null
            if (expiresAt <= now) return null
            approvalMessageV2(offer.desktopId, phoneId, phoneKey, phoneNonce, expiresAt)
        }
        else -> return null
    }
    if (!verify(offer.desktopKey, message, signature)) return null
    return Credential(
        phoneId = phoneId,
        token = token,
        desktops = listOf(PairedDesktop(offer.desktopId, f["deviceName"].str() ?: offer.desktopId, offer.desktopKey, f["pairingId"].str().orEmpty())),
    )
}

/**
 * [acceptApproval], then the version check: an approval from a computer whose
 * Navide is too old is refused like a bad one, and its token is dropped.
 */
fun checkApproval(offer: PairOffer, phoneKey: String, phoneNonce: String, f: JsonObject, now: Long): Credential {
    val c = acceptApproval(offer, phoneKey, phoneNonce, f, now) ?: throw PairError(PairErrorCode.BadApproval)
    if (protocolTooOld(f["mobileProtocol"].mobileProtocol())) throw PairError(PairErrorCode.DesktopTooOld)
    return c
}
