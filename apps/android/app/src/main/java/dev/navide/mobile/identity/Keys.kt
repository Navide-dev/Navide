package dev.navide.mobile.identity

import dev.navide.mobile.crypto.fromBase64Url
import dev.navide.mobile.crypto.toBase64Url
import org.bouncycastle.crypto.params.Ed25519PrivateKeyParameters
import org.bouncycastle.crypto.params.Ed25519PublicKeyParameters
import org.bouncycastle.crypto.signers.Ed25519Signer

/** The phone's Ed25519 pairing key. [secretKey] is the 32-byte seed. */
class PhoneKeys(val secretKey: ByteArray) {
    private val private = Ed25519PrivateKeyParameters(secretKey, 0)

    /** base64url of the 32-byte public key. */
    val publicKey: String = toBase64Url(private.generatePublicKey().encoded)

    fun sign(message: ByteArray): String {
        val signer = Ed25519Signer()
        signer.init(true, private)
        signer.update(message, 0, message.size)
        return toBase64Url(signer.generateSignature())
    }

    override fun toString(): String = "PhoneKeys($publicKey)"
}

fun verify(publicKey: String, message: ByteArray, signature: String): Boolean = try {
    val key = fromBase64Url(publicKey)
    val sig = fromBase64Url(signature)
    if (key.size != 32 || sig.size != 64) {
        false
    } else {
        val verifier = Ed25519Signer()
        verifier.init(false, Ed25519PublicKeyParameters(key, 0))
        verifier.update(message, 0, message.size)
        verifier.verifySignature(sig)
    }
} catch (_: Exception) {
    false
}
