package dev.navide.mobile.pairing

import dev.navide.mobile.crypto.concatBytes
import dev.navide.mobile.crypto.fromBase64Url
import dev.navide.mobile.crypto.hex
import dev.navide.mobile.crypto.hmacSha256
import dev.navide.mobile.crypto.sha256
import dev.navide.mobile.crypto.toBase64Url
import dev.navide.mobile.crypto.utf8

private const val SAS_DOMAIN = "navide/mobile-pair/v1"
private const val PROOF_DOMAIN = "navide/mobile-proof/v1"

/** What the phone sends instead of the pairing code itself. */
fun codeHash(code: String): String = hex(sha256(utf8(code)))

/**
 * Proves this phone read the QR code, for this phone's key and nonce, without
 * sending the code: the desktop recomputes it from the code it made.
 */
fun codeProof(code: String, phoneKey: String, phoneNonce: String): String =
    toBase64Url(hmacSha256(utf8(code), concatBytes(utf8(PROOF_DOMAIN), fromBase64Url(phoneKey), utf8(phoneNonce))))

/**
 * The six digits both screens show. They are derived from both public keys
 * and both nonces, so a relay that swapped the phone's key on the way to the
 * desktop makes the two screens disagree.
 */
fun pairingCode(desktopKey: String, phoneKey: String, desktopNonce: String, phoneNonce: String): String {
    val d = sha256(
        concatBytes(
            utf8(SAS_DOMAIN),
            fromBase64Url(desktopKey),
            fromBase64Url(phoneKey),
            utf8(desktopNonce),
            utf8(phoneNonce),
        ),
    )
    val n = ((d[0].toLong() and 0xff) shl 24) or ((d[1].toLong() and 0xff) shl 16) or
        ((d[2].toLong() and 0xff) shl 8) or (d[3].toLong() and 0xff)
    return (n % 1_000_000).toString().padStart(6, '0')
}

/** The exact bytes the desktop signs when the user presses "Trust" (v1). */
fun approvalMessage(desktopId: String, phoneKey: String, phoneNonce: String): ByteArray =
    utf8("navide/mobile-approval/v1\n$desktopId\n$phoneKey\n$phoneNonce")

/** v2 also binds the issued phone id and an expiry. */
fun approvalMessageV2(desktopId: String, phoneId: String, phoneKey: String, phoneNonce: String, expiresAt: Long): ByteArray =
    utf8("navide/mobile-approval/v2\n$desktopId\n$phoneId\n$phoneKey\n$phoneNonce\n$expiresAt")
