package dev.navide.mobile.connection

import dev.navide.mobile.BuildConfig
import dev.navide.mobile.dispatch.AnswerChoice
import dev.navide.mobile.e2e.E2eHello
import dev.navide.mobile.e2e.parseDesktopE2e
import dev.navide.mobile.model.AnswerState
import dev.navide.mobile.model.DesktopRoster
import dev.navide.mobile.model.PaneReply
import dev.navide.mobile.model.parseConfirmWording
import dev.navide.mobile.model.parsePrompt
import dev.navide.mobile.model.pickPaneSummary
import dev.navide.mobile.model.str
import dev.navide.mobile.settings.ConfirmCard
import dev.navide.mobile.settings.ConfirmItem
import dev.navide.mobile.settings.SealedShareUrl
import dev.navide.mobile.settings.SettingsViewVerb
import java.util.Locale
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonObjectBuilder
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray

fun parseFrame(text: String): JsonObject? = try {
    Json.parseToJsonElement(text) as? JsonObject
} catch (_: Exception) {
    null
}

/** An integer number of milliseconds, or null. */
fun JsonElement?.millis(): Long? {
    val p = this as? JsonPrimitive ?: return null
    if (p.isString) return null
    p.content.toLongOrNull()?.let { return it }
    val d = p.doubleOrNull ?: return null
    return if (d == Math.floor(d) && !d.isInfinite()) d.toLong() else null
}

fun parseRoster(raw: JsonElement?): List<DesktopRoster> {
    val list = raw as? JsonArray ?: return emptyList()
    return list.mapNotNull { d ->
        val r = d as? JsonObject ?: return@mapNotNull null
        val deviceId = r["deviceId"].str() ?: return@mapNotNull null
        val panes = r["panes"] as? JsonArray ?: return@mapNotNull null
        DesktopRoster(
            deviceId,
            r["deviceName"].str() ?: deviceId,
            panes.mapNotNull(::pickPaneSummary),
            r["navideVersion"].str(),
            r["mobileProtocol"].mobileProtocol(),
            parseDesktopE2e(r["e2e"]),
        )
    }
}

private val ANSWER_STATES = mapOf(
    "delivered" to AnswerState.Delivered,
    "gone" to AnswerState.Gone,
    "rejected" to AnswerState.Rejected,
    // The server says desktop_offline; the app calls that state offline.
    "desktop_offline" to AnswerState.Offline,
    "offline" to AnswerState.Offline,
)

/** The computer's own delivery record for a message, as mobile.dispatch.statuses reports it. */
private val STATUS_STATES = mapOf(
    "delivered" to DispatchState.Delivered,
    "queued" to DispatchState.Queued,
    "failed" to DispatchState.Failed,
    "rejected" to DispatchState.Rejected,
    "unknown" to DispatchState.Unknown,
)

/** What a session frame means to the app, or null for frames it ignores. */
fun sessionEvent(f: JsonObject, now: Long = System.currentTimeMillis()): TransportEvent? {
    val type = f["type"].str()
    return when {
        type == "mobile.ready" -> TransportEvent.State(ConnectionState.Online)
        type == "mobile.roster" -> TransportEvent.Roster(parseRoster(f["desktops"]))
        // It names no computer: a deviceId, if present, is ignored.
        type == "mobile.revoked" -> TransportEvent.Revoked()
        type == "mobile.dispatch.result" -> {
            val msgKey = f["msgKey"].str() ?: return null
            val state = DispatchState.entries.firstOrNull { it.wire == f["state"].str() && it != DispatchState.Offline && it != DispatchState.Unknown }
                ?: return null
            TransportEvent.Dispatch(msgKey, state, f["reason"].str())
        }
        type == "mobile.prompt" -> parsePrompt(f)?.let { TransportEvent.PromptOpened(it) }
        type == "mobile.prompt.cleared" -> {
            val deviceId = f["deviceId"].str() ?: return null
            val promptId = f["promptId"].str() ?: return null
            TransportEvent.PromptCleared(deviceId, promptId)
        }
        type == "mobile.prompt.answer.result" -> {
            val promptId = f["promptId"].str() ?: return null
            val state = ANSWER_STATES[f["state"].str()] ?: return null
            TransportEvent.Answer(promptId, state, f["reason"].str())
        }
        type == "mobile.reply" -> {
            val replyId = f["replyId"].str().orEmpty()
            val deviceId = f["deviceId"].str().orEmpty()
            val paneName = f["paneName"].str().orEmpty()
            val text = f["text"].str() ?: return null
            if (replyId.isEmpty() || deviceId.isEmpty() || paneName.isEmpty()) return null
            TransportEvent.Reply(
                PaneReply(
                    replyId = replyId,
                    deviceId = deviceId,
                    workspace = f["workspace"].str().orEmpty(),
                    paneName = paneName,
                    inReplyTo = f["inReplyTo"].str().orEmpty(),
                    text = text,
                    at = f["at"].millis() ?: now,
                ),
            )
        }
        type == "mobile.dispatch.statuses" -> {
            val reqId = f["reqId"].str() ?: return null
            val items = (f["items"] as? JsonArray).orEmpty().mapNotNull { raw ->
                val o = raw as? JsonObject ?: return@mapNotNull null
                val msgKey = o["msgKey"].str() ?: return@mapNotNull null
                val state = STATUS_STATES[o["state"].str()] ?: return@mapNotNull null
                DispatchStatus(msgKey, state, o["reason"].str())
            }
            TransportEvent.DispatchStatuses(reqId, f["deviceId"].str().orEmpty(), items)
        }
        type != null && SettingsViewVerb.entries.any { it.wire == type } -> {
            val verb = SettingsViewVerb.entries.single { it.wire == type }
            val deviceId = f["deviceId"].str() ?: return null
            val body = f["body"].str() ?: return null
            val sig = f["sig"].str() ?: return null
            TransportEvent.SettingsView(verb, deviceId, f["reqId"].str().orEmpty(), body, sig)
        }
        type == "mobile.settings.set.result" -> TransportEvent.SettingsSetResult(
            f["reqId"].str() ?: return null,
            f["state"].str() ?: return null,
            f["value"],
            f["confirmId"].str(),
            f["reason"].str(),
        )
        type == "mobile.settings.action.result" -> TransportEvent.SettingsActionResult(
            f["reqId"].str() ?: return null,
            f["state"].str() ?: return null,
            f["confirmId"].str(),
            f["reason"].str(),
            f["message"].str(),
            parseSealed(f["sealed"]),
        )
        type == "mobile.confirm" -> {
            val deviceId = f["deviceId"].str() ?: return null
            val confirmId = f["confirmId"].str() ?: return null
            val items = (f["items"] as? JsonArray).orEmpty().map { raw ->
                val o = raw as? JsonObject ?: return null
                ConfirmItem(o["id"].str() ?: return null, o["label"].str() ?: return null)
            }
            val noticeOnly = (f["noticeOnly"] as? JsonPrimitive)?.takeIf { !it.isString }?.booleanOrNull == true
            val selectable = (f["selectable"] as? JsonPrimitive)?.takeIf { !it.isString }?.booleanOrNull == true && items.size > 1 && !noticeOnly
            val destructive = (f["destructive"] as? JsonPrimitive)?.takeIf { !it.isString }?.booleanOrNull == true
            TransportEvent.Confirm(
                ConfirmCard(deviceId, confirmId, f["title"].str() ?: return null, f["body"].str().orEmpty(), items, f["expiresAt"].millis() ?: return null, selectable, destructive, noticeOnly, parseConfirmWording(f)),
            )
        }
        type == "mobile.confirm.cleared" -> TransportEvent.ConfirmCleared(
            f["deviceId"].str() ?: return null,
            f["confirmId"].str() ?: return null,
            f["outcome"].str().orEmpty(),
        )
        type == "mobile.confirm.answer.result" -> TransportEvent.ConfirmAnswerResult(
            f["reqId"].str().orEmpty(),
            f["confirmId"].str() ?: return null,
            f["state"].str() ?: return null,
            f["reason"].str(),
            parseSealed(f["sealed"]),
        )
        type == "error" && f["promptId"].str() != null ->
            TransportEvent.Answer(f["promptId"].str()!!, AnswerState.Failed, (f["code"] as? JsonPrimitive)?.content.orEmpty())
        type == "error" && f["msgKey"].str() != null -> {
            val code = f["code"].str() ?: "bad_request"
            TransportEvent.Dispatch(
                f["msgKey"].str()!!,
                if (code == "desktop_offline") DispatchState.Offline else DispatchState.Failed,
                code,
            )
        }
        type == "error" && f["reqId"].str() != null -> TransportEvent.RequestError(f["reqId"].str()!!, f["code"].str().orEmpty())
        else -> null
    }
}

/** Messages a status request may name at once. */
const val MAX_STATUS_KEYS = 50

fun dispatchStatusFrame(reqId: String, deviceId: String, msgKeys: List<String>): String = buildJsonObject {
    put("type", "mobile.dispatch.status")
    put("reqId", reqId)
    put("deviceId", deviceId)
    putJsonArray("msgKeys") { msgKeys.forEach { add(JsonPrimitive(it)) } }
}.toString()

fun replyAckFrame(replyId: String): String = buildJsonObject {
    put("type", "mobile.reply.ack")
    put("replyId", replyId)
}.toString()

fun dispatchFrame(r: DispatchRequest, sentAt: Long, sig: String): String = buildJsonObject {
    put("type", "mobile.dispatch")
    put("msgKey", r.msgKey)
    put("deviceId", r.deviceId)
    put("workspace", r.workspace)
    put("paneName", r.paneName)
    put("text", r.text)
    put("mode", r.mode.wire)
    put("sentAt", sentAt)
    put("sig", sig)
}.toString()

fun answerFrame(r: AnswerRequest, sentAt: Long, sig: String): String = buildJsonObject {
    put("type", "mobile.prompt.answer")
    put("deviceId", r.deviceId)
    put("promptId", r.promptId)
    putAnswerChoice(r.answer)
    put("sentAt", sentAt)
    put("sig", sig)
}.toString()

/** `choice` and its `optionIds` / `text` / `keys`: the frame's fields, or, sealed, the inner's. */
fun JsonObjectBuilder.putAnswerChoice(answer: AnswerChoice) {
    put("choice", answer.wire)
    when (answer) {
        is AnswerChoice.Option -> putJsonArray("optionIds") { answer.chosenIds.forEach { add(JsonPrimitive(it)) } }
        is AnswerChoice.Options -> {
            putJsonArray("optionIds") { answer.optionIds.forEach { add(JsonPrimitive(it)) } }
            if (!answer.text.isNullOrEmpty()) put("text", answer.text)
        }
        is AnswerChoice.Text -> put("text", answer.text)
        is AnswerChoice.Keys -> putJsonArray("keys") { answer.keys.forEach { add(JsonPrimitive(it)) } }
    }
}


private fun parseSealed(raw: JsonElement?): SealedShareUrl? {
    val o = raw as? JsonObject ?: return null
    return SealedShareUrl(o["epk"].str() ?: return null, o["nonce"].str() ?: return null, o["ct"].str() ?: return null, o["sig"].str() ?: return null)
}

/** The app language for `mobile.hello`: a BCP 47 tag of at most 35 characters. */
fun helloLocale(locale: Locale): String {
    val tag = locale.toLanguageTag()
    if (tag.length <= 35) return tag
    val short = Locale.Builder().setLanguage(locale.language).setScript(locale.script).setRegion(locale.country).build().toLanguageTag()
    return if (short.length <= 35) short else locale.language.take(35)
}

/**
 * [accountToken]: the phone's Navide Cloud sign-in, sent again on every connection.
 * [appVersion] and `mobileProtocol` tell the computers which app this is.
 * [e2e]: this pairing's E2E key registration (`e2e: 1`, `encKey`, `encKeyAt`, `encKeySig`).
 */
fun helloFrame(
    phoneId: String,
    token: String,
    locale: String,
    accountToken: String? = null,
    appVersion: String = BuildConfig.VERSION_NAME,
    e2e: E2eHello? = null,
): String = buildJsonObject {
    put("type", "mobile.hello")
    put("phoneId", phoneId)
    put("token", token)
    put("locale", locale)
    if (accountToken != null) put("accountToken", accountToken)
    put("appVersion", appVersion)
    put("mobileProtocol", MIN_MOBILE_PROTOCOL)
    if (e2e != null) {
        put("e2e", 1)
        put("encKey", e2e.encKey)
        put("encKeyAt", e2e.encKeyAt)
        put("encKeySig", e2e.encKeySig)
    }
}.toString()

/** A phone that is not paired: a session for its account frames only. */
fun accountHelloFrame(accountToken: String): String = buildJsonObject {
    put("type", "mobile.hello")
    put("accountToken", accountToken)
}.toString()

fun settingsListFrame(reqId: String, deviceId: String): String = buildJsonObject {
    put("type", "mobile.settings.list")
    put("reqId", reqId)
    put("deviceId", deviceId)
}.toString()

fun settingsSetFrame(r: SettingsSetRequest, sentAt: Long, sig: String): String = buildJsonObject {
    put("type", "mobile.settings.set")
    put("reqId", r.reqId)
    put("deviceId", r.deviceId)
    put("id", r.id)
    put("rowId", r.rowId)
    put("valueJson", r.valueJson)
    put("sentAt", sentAt)
    put("sig", sig)
}.toString()

fun settingsActionFrame(r: SettingsActionRequest, sentAt: Long, sig: String): String = buildJsonObject {
    put("type", "mobile.settings.action")
    put("reqId", r.reqId)
    put("deviceId", r.deviceId)
    put("actionId", r.actionId)
    put("rowId", r.rowId)
    put("argsJson", r.argsJson)
    put("sentAt", sentAt)
    put("sig", sig)
}.toString()

fun confirmAnswerFrame(r: ConfirmAnswerRequest, sentAt: Long, sig: String): String = buildJsonObject {
    put("type", "mobile.confirm.answer")
    put("reqId", r.reqId)
    put("deviceId", r.deviceId)
    put("confirmId", r.confirmId)
    put("decision", r.decision.wire)
    put("sentAt", sentAt)
    put("sig", sig)
    r.selected?.let { ids -> putJsonArray("selected") { ids.forEach { add(JsonPrimitive(it)) } } }
}.toString()
