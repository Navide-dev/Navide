package dev.navide.mobile.model

import dev.navide.mobile.dispatch.PromptOption
import dev.navide.mobile.dispatch.promptDigest
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull

/** A pane waiting on the user, as the phone receives it. */
data class Prompt(
    val deviceId: String,
    val workspace: String,
    val paneName: String,
    val promptId: String,
    val kind: AwaitingKind,
    val title: String,
    val body: String,
    val options: List<PromptOption>,
    val allowText: Boolean,
    /** Options are checkboxes: pick several, then send. */
    val multiSelect: Boolean,
    /** The phone may send raw keys when no option fits. */
    val allowKeys: Boolean,
    /** The computer's plain-words card; null from older computers. In [digest] when present. */
    val card: PermissionCard? = null,
    /** The permanent-allow choices, by ids in [options]; null when not sent. In [digest] when present. */
    val moreOptions: List<PromptOption>? = null,
) {
    /** What an answer to this prompt signs, so the desktop can refuse an answer to anything else. */
    val digest: String get() = promptDigest(title, body, options, multiSelect, allowText, allowKeys, cardDigestText(card, moreOptions))
}

enum class AnswerState { Pending, Delivered, Gone, Rejected, Offline, Failed, Unknown }

private fun JsonObject.flag(name: String): Boolean = (this[name] as? JsonPrimitive)?.booleanOrNull == true

/** Keeps only well-formed prompt frames; anything else is dropped. */
fun parsePrompt(raw: JsonObject): Prompt? {
    val deviceId = raw["deviceId"].str()?.takeIf { it.isNotEmpty() } ?: return null
    val paneName = raw["paneName"].str()?.takeIf { it.isNotEmpty() } ?: return null
    val promptId = raw["promptId"].str()?.takeIf { it.isNotEmpty() } ?: return null
    val options = (raw["options"] as? JsonArray).orEmpty().mapNotNull { o ->
        val r = o as? JsonObject ?: return@mapNotNull null
        val id = r["id"].str() ?: return@mapNotNull null
        val label = r["label"].str() ?: return@mapNotNull null
        PromptOption(id, label)
    }
    return Prompt(
        deviceId = deviceId,
        workspace = raw["workspace"].str() ?: "",
        paneName = paneName,
        promptId = promptId,
        kind = if (raw["kind"].str() == "question") AwaitingKind.Question else AwaitingKind.Permission,
        title = raw["title"].str() ?: "",
        body = raw["body"].str() ?: "",
        options = options,
        allowText = raw.flag("allowText"),
        multiSelect = raw.flag("multiSelect"),
        allowKeys = raw.flag("allowKeys"),
        card = parsePermissionCard(raw),
        moreOptions = parseMoreOptions(raw),
    )
}

/** A pane's reply to something this phone sent it. */
@Serializable
data class PaneReply(
    val replyId: String,
    val deviceId: String,
    val workspace: String,
    val paneName: String,
    /** The dispatch msgKey it answers, or empty. */
    val inReplyTo: String,
    val text: String,
    val at: Long,
)
