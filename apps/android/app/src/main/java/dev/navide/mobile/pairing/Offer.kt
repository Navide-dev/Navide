package dev.navide.mobile.pairing

import dev.navide.mobile.crypto.fromBase64Url
import java.net.URLDecoder

/**
 * What the desktop's "Mobile App" page puts in its QR code. It carries no
 * account credential: a one-time code that expires within minutes, the
 * desktop's id, its public signing key and a nonce. The key arrives out of
 * band (the camera), so the relay cannot substitute it.
 */
data class PairOffer(
    val desktopId: String,
    val desktopKey: String,
    val desktopNonce: String,
    val code: String,
    /** The computer's name to show, already cleaned by [displayName]; proves nothing. */
    val name: String = desktopId,
) {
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
    return PairOffer(desktopId, desktopKey, desktopNonce, code, displayName(q["name"], desktopId))
}

private const val MAX_NAME = 64

/**
 * The link's computer name made safe to show: drops control and format
 * characters (Unicode Cc and Cf, bidi overrides included), collapses
 * whitespace runs to one space, trims, cuts to 64 code points, and falls back
 * to the id when nothing is left.
 */
fun displayName(raw: String?, desktopId: String): String {
    if (raw == null) return desktopId
    val kept = StringBuilder()
    var space = false
    raw.codePoints().forEach { cp ->
        val type = Character.getType(cp)
        if (Character.isWhitespace(cp) || Character.isSpaceChar(cp)) {
            space = true
        } else if (type == Character.CONTROL.toInt() || type == Character.FORMAT.toInt()) {
            return@forEach
        } else {
            if (space && kept.isNotEmpty()) kept.append(' ')
            space = false
            kept.appendCodePoint(cp)
        }
    }
    val text = kept.toString()
    val cut = if (text.codePointCount(0, text.length) > MAX_NAME) text.substring(0, text.offsetByCodePoints(0, MAX_NAME)) else text
    return cut.trimEnd().ifEmpty { desktopId }
}
