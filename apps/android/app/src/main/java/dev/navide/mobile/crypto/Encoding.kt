package dev.navide.mobile.crypto

import java.security.MessageDigest
import java.util.Base64
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

/** Unpadded base64url, the encoding of every key, nonce and signature on the wire. */
fun toBase64Url(bytes: ByteArray): String = Base64.getUrlEncoder().withoutPadding().encodeToString(bytes)

/** Accepts base64url or standard base64, padded or not (like the TypeScript client). */
fun fromBase64Url(text: String): ByteArray {
    val b64 = text.replace('-', '+').replace('_', '/')
    return Base64.getDecoder().decode(b64 + "=".repeat((4 - b64.length % 4) % 4))
}

fun utf8(text: String): ByteArray = text.toByteArray(Charsets.UTF_8)

fun concatBytes(vararg parts: ByteArray): ByteArray {
    val out = ByteArray(parts.sumOf { it.size })
    var at = 0
    for (p in parts) {
        p.copyInto(out, at)
        at += p.size
    }
    return out
}

fun hex(bytes: ByteArray): String = bytes.joinToString("") { "%02x".format(it.toInt() and 0xff) }

fun sha256(bytes: ByteArray): ByteArray = MessageDigest.getInstance("SHA-256").digest(bytes)

/** Lowercase hex SHA-256 of the UTF-8 bytes of [text]. */
fun sha256hex(text: String): String = hex(sha256(utf8(text)))

fun hmacSha256(key: ByteArray, message: ByteArray): ByteArray {
    val mac = Mac.getInstance("HmacSHA256")
    mac.init(SecretKeySpec(key, "HmacSHA256"))
    return mac.doFinal(message)
}
