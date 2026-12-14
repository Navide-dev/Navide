package dev.navide.mobile.connection

import dev.navide.mobile.dispatch.AnswerChoice
import dev.navide.mobile.model.AnswerState
import dev.navide.mobile.model.DesktopRoster
import dev.navide.mobile.model.PaneReply
import dev.navide.mobile.model.parsePrompt
import dev.navide.mobile.model.pickPaneSummary
import dev.navide.mobile.model.str
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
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
        DesktopRoster(deviceId, r["deviceName"].str() ?: deviceId, panes.mapNotNull(::pickPaneSummary))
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
        type == "mobile.revoked" -> TransportEvent.Revoked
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
    put("choice", r.answer.wire)
    when (val a = r.answer) {
        is AnswerChoice.Option -> putJsonArray("optionIds") { a.chosenIds.forEach { add(JsonPrimitive(it)) } }
        is AnswerChoice.Options -> {
            putJsonArray("optionIds") { a.optionIds.forEach { add(JsonPrimitive(it)) } }
            if (!a.text.isNullOrEmpty()) put("text", a.text)
        }
        is AnswerChoice.Text -> put("text", a.text)
        is AnswerChoice.Keys -> putJsonArray("keys") { a.keys.forEach { add(JsonPrimitive(it)) } }
    }
    put("sentAt", sentAt)
    put("sig", sig)
}.toString()

