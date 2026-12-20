package dev.navide.mobile.settings

import dev.navide.mobile.crypto.concatBytes
import dev.navide.mobile.crypto.fromBase64Url
import dev.navide.mobile.crypto.hex
import dev.navide.mobile.crypto.sha256
import dev.navide.mobile.crypto.toBase64Url
import dev.navide.mobile.crypto.utf8
import dev.navide.mobile.identity.verify
import java.net.URI
import java.security.SecureRandom
import javax.crypto.Cipher
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec
import org.bouncycastle.crypto.agreement.X25519Agreement
import org.bouncycastle.crypto.digests.SHA256Digest
import org.bouncycastle.crypto.generators.HKDFBytesGenerator
import org.bouncycastle.crypto.params.HKDFParameters
import org.bouncycastle.crypto.params.X25519PrivateKeyParameters
import org.bouncycastle.crypto.params.X25519PublicKeyParameters

/** A share link sealed to the phone's one-request key (protocol.md "Creating a share link"). */
data class SealedShareUrl(val epk: String, val nonce: String, val ct: String, val sig: String) {
    override fun toString(): String = "SealedShareUrl"
}

data class ShareUrlContext(
    /** The `share.create` action's own reqId. */
    val reqId: String,
    val phoneId: String,
    val deviceId: String,
)

/** The phone's key pair for one share request. Dropped once the link arrives or the card expires. */
class ReplyKeyPair(val privateKey: ByteArray) {
    val publicKey: ByteArray = X25519PrivateKeyParameters(privateKey, 0).generatePublicKey().encoded

    override fun toString(): String = "ReplyKeyPair"

    companion object {
        fun generate(random: SecureRandom = SecureRandom()): ReplyKeyPair = ReplyKeyPair(X25519PrivateKeyParameters(random).encoded)
    }
}

fun shareUrlInfo(c: ShareUrlContext): ByteArray = utf8("navide/mobile-share-url/v1\n${c.reqId}\n${c.phoneId}\n${c.deviceId}")

/** The exact bytes the computer signs over a sealed link; `replyKey` is the phone's public half, base64url. */
fun sealedShareMessage(c: ShareUrlContext, replyKey: String, sealed: SealedShareUrl): ByteArray = utf8(
    listOf(
        "navide/mobile-share-sealed/v1",
        c.deviceId,
        c.phoneId,
        c.reqId,
        replyKey,
        sealed.epk,
        sealed.nonce,
        hex(sha256(fromBase64Url(sealed.ct))),
    ).joinToString("\n"),
)

/** Only a link on the share site is kept: https, host exactly share.navide.dev, path under /s/. */
fun isShareLink(url: String): Boolean = try {
    val u = URI(url)
    u.scheme == "https" && u.rawAuthority == "share.navide.dev" && u.rawUserInfo == null && u.port == -1 &&
        (u.rawPath ?: "").startsWith("/s/")
} catch (_: Exception) {
    false
}

/** AES-256-GCM key from the X25519 shared secret: salt = epk ‖ replyKey. */
fun shareUrlKey(shared: ByteArray, epk: ByteArray, replyKey: ByteArray, info: ByteArray): ByteArray {
    val gen = HKDFBytesGenerator(SHA256Digest())
    gen.init(HKDFParameters(shared, concatBytes(epk, replyKey), info))
    return ByteArray(32).also { gen.generateBytes(it, 0, 32) }
}

/**
 * Opens a sealed share link with the phone's one-request key pair, after
 * checking `sig` against the computer key pinned at pairing. Null (drop it,
 * show nothing) when the signature fails, anything differs or the link is
 * not on the share site.
 */
fun openShareUrl(sealed: SealedShareUrl, reply: ReplyKeyPair, c: ShareUrlContext, computerKey: String): String? {
    if (!verify(computerKey, sealedShareMessage(c, toBase64Url(reply.publicKey), sealed), sealed.sig)) return null
    return try {
        val epk = fromBase64Url(sealed.epk)
        if (epk.size != 32) return null
        val shared = ByteArray(32)
        X25519Agreement().apply { init(X25519PrivateKeyParameters(reply.privateKey, 0)) }
            .calculateAgreement(X25519PublicKeyParameters(epk, 0), shared, 0)
        val info = shareUrlInfo(c)
        val key = shareUrlKey(shared, epk, reply.publicKey, info)
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, SecretKeySpec(key, "AES"), GCMParameterSpec(128, fromBase64Url(sealed.nonce)))
        cipher.updateAAD(info)
        val url = String(cipher.doFinal(fromBase64Url(sealed.ct)), Charsets.UTF_8)
        if (isShareLink(url)) url else null
    } catch (_: Exception) {
        null
    }
}
