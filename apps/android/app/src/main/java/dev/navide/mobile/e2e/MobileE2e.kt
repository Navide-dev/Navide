package dev.navide.mobile.e2e

import dev.navide.mobile.crypto.concatBytes
import dev.navide.mobile.crypto.fromBase64Url
import dev.navide.mobile.crypto.hex
import dev.navide.mobile.crypto.sha256
import dev.navide.mobile.crypto.sha256hex
import dev.navide.mobile.crypto.toBase64Url
import dev.navide.mobile.crypto.utf8
import dev.navide.mobile.identity.PhoneKeys
import java.math.BigInteger
import java.security.SecureRandom
import javax.crypto.Cipher
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import org.bouncycastle.crypto.agreement.X25519Agreement
import org.bouncycastle.crypto.digests.SHA256Digest
import org.bouncycastle.crypto.generators.HKDFBytesGenerator
import org.bouncycastle.crypto.params.Ed25519PublicKeyParameters
import org.bouncycastle.crypto.params.HKDFParameters
import org.bouncycastle.crypto.params.X25519PrivateKeyParameters
import org.bouncycastle.crypto.params.X25519PublicKeyParameters
import org.bouncycastle.crypto.signers.Ed25519Signer

/*
 * End-to-end encryption of mobile.prompt / mobile.reply (desktop to phone, d2p)
 * and mobile.dispatch / mobile.prompt.answer (phone to desktop, p2d): plan
 * 0-2-59_56ea32 sections 1.5 and 2. Same building blocks as the share link
 * (ShareSeal.kt): one-time X25519, HKDF-SHA256, AES-256-GCM, Ed25519.
 */

enum class E2eDirection(val wire: String) { D2P("d2p"), P2D("p2d") }

enum class E2eKind(val wire: String, val direction: E2eDirection) {
    PROMPT("prompt", E2eDirection.D2P),
    REPLY("reply", E2eDirection.D2P),
    DISPATCH("dispatch", E2eDirection.P2D),
    ANSWER("answer", E2eDirection.P2D),
}

/** The phone's own X25519 E2E key (`navide.phone.e2eKey`): one per phone, shared by every pairing. */
class E2eKeyPair(val privateKey: ByteArray, val createdAt: Long) {
    val publicKey: ByteArray = X25519PrivateKeyParameters(privateKey, 0).generatePublicKey().encoded
    val encKey: String get() = toBase64Url(publicKey)
    val kid: String get() = e2eKid(publicKey)

    override fun toString(): String = "E2eKeyPair($kid)"

    companion object {
        fun generate(createdAt: Long, random: SecureRandom = SecureRandom()): E2eKeyPair =
            E2eKeyPair(X25519PrivateKeyParameters(random).encoded, createdAt)
    }
}

/** The shared `e2e` object (2.1) without `sig`: d2p carries `sig` inside it, p2d in the frame's top-level `sig`. */
data class E2eEnvelope(val v: Int, val kid: String, val epk: String, val nonce: String, val ct: String) {
    override fun toString(): String = "E2eEnvelope($kid)"
}

/** A sealed envelope and the exact bytes its sender signs (2.4). */
class E2eSealed(val envelope: E2eEnvelope, val signatureMessage: ByteArray)

/**
 * The ten AAD values (2.3), each already parsed or kept by the receiver.
 * [messageId]: promptId (prompt, answer), replyId (reply) or msgKey (dispatch).
 * [time]: at (prompt, reply) or sentAt (dispatch, answer), epoch ms.
 * [extra]: the prompt kind, the dispatch mode, inReplyTo ("" when none) or "" for an answer.
 */
data class E2eAadFields(
    val kind: E2eKind,
    val deviceId: String,
    val phoneId: String,
    val messageId: String,
    val workspace: String,
    val paneName: String,
    val time: Long,
    val recipientKid: String,
    val extra: String,
)

/** What opening gave; [reason] is the wire reason (2.7). */
sealed class E2eOpenResult(val reason: String) {
    class Ok(val inner: String) : E2eOpenResult("ok") {
        override fun toString(): String = "Ok"
    }
    object StaleKey : E2eOpenResult("e2e_stale_key")
    object BadSignature : E2eOpenResult("bad_signature")
    object OpenFailed : E2eOpenResult("e2e_open_failed")

    /** An e2e frame that also carries the plaintext fields of a v1/v2-signed frame ([carriesPlaintext]). */
    object PlaintextDowngrade : E2eOpenResult("plaintext_downgrade")
}

/** The plaintext fields a v1/v2-signed frame of [kind] carries; none may sit next to `e2e`. */
fun e2ePlaintextFields(kind: E2eKind): Set<String> = when (kind) {
    E2eKind.PROMPT -> setOf("title", "body", "options", "allowText", "multiSelect", "allowKeys", "card", "moreOptions")
    E2eKind.REPLY, E2eKind.DISPATCH -> setOf("text")
    E2eKind.ANSWER -> setOf("text", "optionId", "choice", "optionIds", "keys", "promptDigest")
}

/** True when an e2e [frame] of [kind] also carries plaintext fields: refused as [E2eOpenResult.PlaintextDowngrade]. */
fun carriesPlaintext(kind: E2eKind, frame: JsonObject): Boolean = e2ePlaintextFields(kind).any { it in frame }

const val E2E_VERSION = 1
private const val PREFIX = "navide/mobile-e2e/v1/"
private const val KEY_BYTES = 32
private const val NONCE_BYTES = 12
private const val TAG_BYTES = 16

/** Shortest ct: inner `{}` (2 bytes) plus the tag. */
private const val MIN_CT_BYTES = 2 + TAG_BYTES
private const val PUB_CHARS = 43
private const val NONCE_CHARS = 16
private const val KID_CHARS = 11
private const val SIG_CHARS = 86
private const val MAX_SAFE_INTEGER = 9_007_199_254_740_991L

/** base64url of the first 8 bytes of SHA-256 over the raw 32-byte encKey: 11 characters. */
fun e2eKid(encKeyRaw: ByteArray): String {
    require(encKeyRaw.size == KEY_BYTES) { "encKey must be 32 bytes" }
    return toBase64Url(sha256(encKeyRaw).copyOf(8))
}

fun e2eInfo(direction: E2eDirection, kind: E2eKind): ByteArray = utf8("${PREFIX}key/${direction.wire}\n${kind.wire}")

/** The time line: a positive safe integer as plain decimal; anything else is refused. */
fun e2eTime(time: Long): String {
    require(time in 1..MAX_SAFE_INTEGER) { "time must be a positive safe integer" }
    return time.toString()
}

/**
 * The ten AAD lines joined by "\n", no trailing newline. A raw field with a
 * line break (deviceId, phoneId, message id, extra) is refused, as is a bad time.
 */
fun e2eAad(f: E2eAadFields): String {
    require(listOf(f.deviceId, f.phoneId, f.messageId, f.extra).none { '\n' in it }) { "AAD field with a line break" }
    return aadLines(f)
}

private fun aadLines(f: E2eAadFields): String = listOf(
    "${PREFIX}aad/${f.kind.direction.wire}",
    f.kind.wire,
    f.deviceId,
    f.phoneId,
    f.messageId,
    sha256hex(f.workspace),
    sha256hex(f.paneName),
    e2eTime(f.time),
    f.recipientKid,
    f.extra,
).joinToString("\n")

/** What the sender signs: domain, AAD, epk, nonce and sha256hex of the raw ct. */
fun e2eSignatureMessage(direction: E2eDirection, aad: String, epk: String, nonce: String, ctRaw: ByteArray): ByteArray =
    utf8(listOf("${PREFIX}sig/${direction.wire}", aad, epk, nonce, hex(sha256(ctRaw))).joinToString("\n"))

/**
 * Seals [inner] (UTF-8 JSON) to [recipientEncKey] (raw 32 bytes). [aad] must be
 * built for the same kind and the recipient's kid. [ephPrivate] and [nonce]
 * are for tests only; otherwise both are fresh per message.
 */
fun sealE2e(
    direction: E2eDirection,
    kind: E2eKind,
    recipientEncKey: ByteArray,
    inner: String,
    aad: E2eAadFields,
    ephPrivate: ByteArray? = null,
    nonce: ByteArray? = null,
    random: SecureRandom = SecureRandom(),
): E2eSealed {
    require(kind.direction == direction) { "kind and direction differ" }
    require(aad.kind == kind) { "AAD kind differs" }
    require(recipientEncKey.size == KEY_BYTES && !isSmallOrderX25519(recipientEncKey)) { "bad recipient encKey" }
    require(aad.recipientKid == e2eKid(recipientEncKey)) { "AAD kid is not the recipient's" }
    val eph = X25519PrivateKeyParameters(ephPrivate ?: X25519PrivateKeyParameters(random).encoded, 0)
    val iv = nonce ?: ByteArray(NONCE_BYTES).also(random::nextBytes)
    require(iv.size == NONCE_BYTES) { "nonce must be 12 bytes" }
    val epk = eph.generatePublicKey().encoded
    val shared = agree(eph, recipientEncKey)
    requireNotNull(shared) { "all-zero shared secret" }
    val aadText = e2eAad(aad)
    val key = e2eKey(shared, epk, recipientEncKey, e2eInfo(direction, kind))
    val cipher = Cipher.getInstance("AES/GCM/NoPadding")
    cipher.init(Cipher.ENCRYPT_MODE, SecretKeySpec(key, "AES"), GCMParameterSpec(TAG_BYTES * 8, iv))
    cipher.updateAAD(utf8(aadText))
    val ct = cipher.doFinal(utf8(inner))
    val envelope = E2eEnvelope(E2E_VERSION, aad.recipientKid, toBase64Url(epk), toBase64Url(iv), toBase64Url(ct))
    return E2eSealed(envelope, e2eSignatureMessage(direction, aadText, envelope.epk, envelope.nonce, ct))
}

/** The p2d signature: the phone's pairing key over [E2eSealed.signatureMessage], for the frame's top-level `sig`. */
fun signP2d(keys: PhoneKeys, sealed: E2eSealed): String = keys.sign(sealed.signatureMessage)

/**
 * Opens an envelope addressed to [own] (2.4 order): strict format checks
 * (1.5), kid, strict Ed25519 against [signerKey] (the pinned sender's
 * signing key, base64url), then X25519 / HKDF / AES-GCM. Never decrypts
 * when the signature fails. [aad] is built from the receiver's own values;
 * its recipientKid is replaced with [own]'s kid.
 */
fun openE2e(direction: E2eDirection, envelope: E2eEnvelope, sig: String, aad: E2eAadFields, own: E2eKeyPair, signerKey: String): E2eOpenResult {
    if (aad.kind.direction != direction) return E2eOpenResult.BadSignature
    if (envelope.v != E2E_VERSION) return E2eOpenResult.BadSignature
    val kid = strictB64u(envelope.kid, KID_CHARS) ?: return E2eOpenResult.BadSignature
    val epk = strictB64u(envelope.epk, PUB_CHARS) ?: return E2eOpenResult.BadSignature
    val nonce = strictB64u(envelope.nonce, NONCE_CHARS) ?: return E2eOpenResult.BadSignature
    val ct = strictB64u(envelope.ct) ?: return E2eOpenResult.BadSignature
    val sigRaw = strictB64u(sig, SIG_CHARS) ?: return E2eOpenResult.BadSignature
    val signer = strictB64u(signerKey, PUB_CHARS) ?: return E2eOpenResult.BadSignature
    if (kid.size != 8 || epk.size != KEY_BYTES || nonce.size != NONCE_BYTES || ct.size < MIN_CT_BYTES || sigRaw.size != 64) {
        return E2eOpenResult.BadSignature
    }
    if (envelope.kid != own.kid) return E2eOpenResult.StaleKey
    val aadText = try {
        e2eAad(aad.copy(recipientKid = own.kid))
    } catch (_: IllegalArgumentException) {
        return E2eOpenResult.BadSignature
    }
    if (!verifyStrict(signer, e2eSignatureMessage(direction, aadText, envelope.epk, envelope.nonce, ct), sigRaw)) {
        return E2eOpenResult.BadSignature
    }
    if (isSmallOrderX25519(epk)) return E2eOpenResult.OpenFailed
    return try {
        val shared = agree(X25519PrivateKeyParameters(own.privateKey, 0), epk) ?: return E2eOpenResult.OpenFailed
        val key = e2eKey(shared, epk, own.publicKey, e2eInfo(direction, aad.kind))
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, SecretKeySpec(key, "AES"), GCMParameterSpec(TAG_BYTES * 8, nonce))
        cipher.updateAAD(utf8(aadText))
        val inner = String(cipher.doFinal(ct), Charsets.UTF_8)
        if (Json.parseToJsonElement(inner) !is JsonObject) E2eOpenResult.OpenFailed else E2eOpenResult.Ok(inner)
    } catch (_: Exception) {
        E2eOpenResult.OpenFailed
    }
}

/**
 * Canonical unpadded base64url only: no '=', no other alphabet, no trailing
 * bits (decode then encode gives the input back), and [chars] long when given.
 */
fun strictB64u(text: String, chars: Int? = null): ByteArray? {
    if (text.isEmpty() || (chars != null && text.length != chars)) return null
    if (!text.all { it in 'A'..'Z' || it in 'a'..'z' || it in '0'..'9' || it == '-' || it == '_' }) return null
    val raw = try {
        fromBase64Url(text)
    } catch (_: IllegalArgumentException) {
        return null
    }
    return if (toBase64Url(raw) == text) raw else null
}

/** libsodium's X25519 small-order blocklist; the top bit of the last byte is ignored, as libsodium does. */
private val SMALL_ORDER = listOf(
    "0000000000000000000000000000000000000000000000000000000000000000",
    "0100000000000000000000000000000000000000000000000000000000000000",
    "e0eb7a7c3b41b8ae1656e3faf19fc46ada098deb9c32b1fd866205165f49b800",
    "5f9c95bca3508c24b1d0b1559c83ef5b04445cc4581c8e86d8224eddd09f1157",
    "ecffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f",
    "edffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f",
    "eeffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff7f",
)

fun isSmallOrderX25519(pub: ByteArray): Boolean {
    if (pub.size != KEY_BYTES) return true
    val masked = pub.copyOf().also { it[31] = (it[31].toInt() and 0x7f).toByte() }
    return hex(masked) in SMALL_ORDER
}

/** Ed25519 group order L. */
private val ED25519_L: BigInteger = BigInteger.ONE.shiftLeft(252).add(BigInteger("27742317777372353535851937790883648493"))

/** Strict Ed25519: a non-canonical S (S ≥ L) is refused before verifying. */
fun verifyStrict(publicKey: ByteArray, message: ByteArray, signature: ByteArray): Boolean {
    if (publicKey.size != KEY_BYTES || signature.size != 64) return false
    val s = BigInteger(1, signature.copyOfRange(32, 64).reversedArray())
    if (s >= ED25519_L) return false
    return try {
        val verifier = Ed25519Signer()
        verifier.init(false, Ed25519PublicKeyParameters(publicKey, 0))
        verifier.update(message, 0, message.size)
        verifier.verifySignature(signature)
    } catch (_: Exception) {
        false
    }
}

/** X25519; null when the shared secret is all zero. */
internal fun agree(priv: X25519PrivateKeyParameters, pub: ByteArray): ByteArray? {
    val shared = ByteArray(KEY_BYTES)
    return try {
        X25519Agreement().apply { init(priv) }.calculateAgreement(X25519PublicKeyParameters(pub, 0), shared, 0)
        if (shared.all { it == 0.toByte() }) null else shared
    } catch (_: IllegalStateException) {
        null
    }
}

/** HKDF-SHA256(ikm = shared, salt = epk ‖ recipient encKey, info, 32). */
internal fun e2eKey(shared: ByteArray, epk: ByteArray, recipientEncKey: ByteArray, info: ByteArray): ByteArray {
    val gen = HKDFBytesGenerator(SHA256Digest())
    gen.init(HKDFParameters(shared, concatBytes(epk, recipientEncKey), info))
    return ByteArray(32).also { gen.generateBytes(it, 0, 32) }
}
