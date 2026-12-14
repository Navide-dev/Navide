package dev.navide.mobile.pairing

import dev.navide.mobile.crypto.fromBase64Url
import java.net.URLDecoder

/**
 * What the desktop's "Mobile App" page puts in its QR code. It carries no
 * account credential: a one-time code that expires within minutes, the
 * desktop's id, its public signing key and a nonce. The key arrives out of
 * band (the camera), so the relay cannot substitute it.
 */
data class PairOffer(val desktopId: String, val desktopKey: String, val desktopNonce: String, val code: String) {
    override fun toString(): String = "PairOffer(desktopId=$desktopId)"
}

private const val PREFIX = "navide://pair?"

/** Query string parsing with URLSearchParams semantics: first value wins, `+` is a space. */
private fun query(text: String): Map<String, String> {
    val out = LinkedHashMap<String, String>()
    for (part in text.split('&')) {
        if (part.isEmpty()) continue
        val eq = part.indexOf('=')
        val k = if (eq < 0) part else part.substring(0, eq)
        val v = if (eq < 0) "" else part.substring(eq + 1)
        val name = URLDecoder.decode(k, "UTF-8")
        if (name !in out) out[name] = URLDecoder.decode(v, "UTF-8")
    }
    return out
}

fun parseOffer(text: String): PairOffer? {
    if (!text.startsWith(PREFIX)) return null
    val q = try {
        query(text.substring(PREFIX.length))
    } catch (_: IllegalArgumentException) {
        return null
    }
    if (q["v"] != "1") return null
    val desktopId = q["d"].orEmpty()
    val desktopKey = q["k"].orEmpty()
    val desktopNonce = q["n"].orEmpty()
    val code = q["c"].orEmpty()
    if (desktopId.isEmpty() || code.isEmpty() || desktopNonce.isEmpty()) return null
    val key = try {
        fromBase64Url(desktopKey)
    } catch (_: IllegalArgumentException) {
        return null
    }
    if (key.size != 32) return null
    return PairOffer(desktopId, desktopKey, desktopNonce, code)
}
