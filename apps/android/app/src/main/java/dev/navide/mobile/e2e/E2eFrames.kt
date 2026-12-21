package dev.navide.mobile.e2e

import dev.navide.mobile.connection.AnswerRequest
import dev.navide.mobile.connection.DispatchRequest
import dev.navide.mobile.connection.putAnswerChoice
import dev.navide.mobile.crypto.utf8
import dev.navide.mobile.identity.PhoneKeys
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonObjectBuilder
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonObject

/** What the phone knows about one pairing when a d2p frame arrives on it. */
class E2eReceiver(
    /** The paired computer, from the pairing. */
    val deviceId: String,
    val phoneId: String,
    /** The computer's signing key pinned at pairing. */
    val desktopSigningKey: String,
    val own: E2eKeyPair,
    /** The computer's E2E key was verified once: plaintext from it is refused. */
    val pinned: Boolean,
    /** Shown in place of content that cannot be opened. */
    val unreadableText: String,
    /** The phone's clock, ms. */
    val now: Long = System.currentTimeMillis(),
)

/** What to do with an incoming `mobile.prompt` or `mobile.reply`. */
sealed class E2eIncoming {
    /** Plaintext from a computer never pinned: as before E2E. */
    object Plain : E2eIncoming()

    /** Refused without showing anything or touching any item: everything not verified, or not for this pairing. */
    class Dropped(val reason: String) : E2eIncoming()

    /** The frame to parse as before: opened, or, verified but not decryptable, with the fixed text. */
    class Frame(val frame: JsonObject, val result: E2eOpenResult) : E2eIncoming()
}

private const val DOWNGRADE = "plaintext_downgrade"

/** Read only from the inner; same-named fields outside are ignored. */
private val INNER_ONLY = setOf("card", "moreOptions")

/** A d2p `at` later than the phone's clock by more than this is refused as bad_signature. */
const val MAX_CLOCK_AHEAD_MS = 10 * 60_000L

/** Inner size limits before sealing (5.1). */
const val MAX_DISPATCH_INNER = 65_792
const val MAX_ANSWER_INNER = 9_216

/**
 * Opens a d2p `mobile.prompt` / `mobile.reply` ([kind]) on [receiver]'s
 * pairing. The AAD comes from the parsed frame and the phone's own values
 * (2.3); the inner's fields join the frame's plaintext ones, which win, except
 * card and moreOptions, read only from the inner. Only a verified frame that
 * fails to decrypt becomes the fixed text; every other failure is [E2eIncoming.Dropped].
 */
fun openIncoming(kind: E2eKind, f: JsonObject, receiver: E2eReceiver?): E2eIncoming {
    val sealed = f["e2e"]
    if (sealed == null) return if (receiver?.pinned == true) E2eIncoming.Dropped(DOWNGRADE) else E2eIncoming.Plain
    if (carriesPlaintext(kind, f)) return E2eIncoming.Dropped(DOWNGRADE)
    if (receiver == null || f.text("deviceId") != receiver.deviceId) return E2eIncoming.Dropped("not_for_pairing")
    val e = sealed as? JsonObject
    val at = f["at"].wireLong() ?: 0
    if (at > receiver.now + MAX_CLOCK_AHEAD_MS) return E2eIncoming.Dropped(E2eOpenResult.BadSignature.reason)
    val envelope = e?.let { E2eEnvelope(it["v"].wireLong()?.takeIf { v -> v in 0..Int.MAX_VALUE }?.toInt() ?: 0, it.text("kid"), it.text("epk"), it.text("nonce"), it.text("ct")) }
    val result = if (envelope == null) {
        E2eOpenResult.BadSignature
    } else {
        val aad = E2eAadFields(
            kind,
            receiver.deviceId,
            receiver.phoneId,
            f.text(if (kind == E2eKind.PROMPT) "promptId" else "replyId"),
            f.text("workspace"),
            f.text("paneName"),
            at,
            receiver.own.kid,
            f.text(if (kind == E2eKind.PROMPT) "kind" else "inReplyTo"),
        )
        openE2e(E2eDirection.D2P, envelope, e.text("sig"), aad, receiver.own, receiver.desktopSigningKey)
    }
    if (result !is E2eOpenResult.Ok && result !is E2eOpenResult.OpenFailed) return E2eIncoming.Dropped(result.reason)
    val plain = f.filterKeys { it != "e2e" && it !in INNER_ONLY }
    val frame = if (result is E2eOpenResult.Ok) {
        JsonObject(Json.parseToJsonElement(result.inner).jsonObject + plain)
    } else {
        // The card shows only the fixed text: no options, nothing to answer.
        val stub = if (kind == E2eKind.PROMPT) {
            mapOf("title" to JsonPrimitive(receiver.unreadableText), "body" to JsonPrimitive(""), "options" to JsonArray(emptyList()))
        } else {
            mapOf("text" to JsonPrimitive(receiver.unreadableText))
        }
        JsonObject(stub + plain)
    }
    return E2eIncoming.Frame(frame, result)
}

/** A `mobile.dispatch` sealed to [pin]: `{text}` inside, the frame's top-level `sig` by [keys]. Null when too large. */
fun sealedDispatchFrame(r: DispatchRequest, phoneId: String, sentAt: Long, pin: E2ePin, keys: PhoneKeys): String? {
    val inner = buildJsonObject { put("text", r.text) }.toString()
    if (utf8(inner).size > MAX_DISPATCH_INNER) return null
    val aad = E2eAadFields(E2eKind.DISPATCH, r.deviceId, phoneId, r.msgKey, r.workspace, r.paneName, sentAt, pin.kid, r.mode.wire)
    val sealed = sealE2e(E2eDirection.P2D, E2eKind.DISPATCH, strictB64u(pin.desktopEncKey)!!, inner, aad)
    return buildJsonObject {
        put("type", "mobile.dispatch")
        put("msgKey", r.msgKey)
        put("deviceId", r.deviceId)
        put("workspace", r.workspace)
        put("paneName", r.paneName)
        put("mode", r.mode.wire)
        put("sentAt", sentAt)
        put("sig", signP2d(keys, sealed))
        putEnvelope(sealed.envelope)
    }.toString()
}

/** A `mobile.prompt.answer` sealed to [pin]: `{choice, optionIds?, text?, keys?, promptDigest}` inside. Null when too large. */
fun sealedAnswerFrame(r: AnswerRequest, phoneId: String, sentAt: Long, pin: E2ePin, keys: PhoneKeys): String? {
    val inner = buildJsonObject {
        putAnswerChoice(r.answer)
        put("promptDigest", r.digest)
    }.toString()
    if (utf8(inner).size > MAX_ANSWER_INNER) return null
    val aad = E2eAadFields(E2eKind.ANSWER, r.deviceId, phoneId, r.promptId, r.workspace, r.paneName, sentAt, pin.kid, "")
    val sealed = sealE2e(E2eDirection.P2D, E2eKind.ANSWER, strictB64u(pin.desktopEncKey)!!, inner, aad)
    return buildJsonObject {
        put("type", "mobile.prompt.answer")
        put("deviceId", r.deviceId)
        put("promptId", r.promptId)
        put("sentAt", sentAt)
        put("sig", signP2d(keys, sealed))
        putEnvelope(sealed.envelope)
    }.toString()
}

private fun JsonObjectBuilder.putEnvelope(e: E2eEnvelope) {
    putJsonObject("e2e") {
        put("v", e.v)
        put("kid", e.kid)
        put("epk", e.epk)
        put("nonce", e.nonce)
        put("ct", e.ct)
    }
}

/** A string field, or "" when missing or not a string. */
private fun JsonObject.text(key: String): String = (this[key] as? JsonPrimitive)?.takeIf { it.isString }?.content.orEmpty()
