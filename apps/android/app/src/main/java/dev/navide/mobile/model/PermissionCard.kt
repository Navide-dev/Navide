package dev.navide.mobile.model

import dev.navide.mobile.dispatch.PromptOption
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject

/*
 * The plain-words permission card ("scheme B") the computer may send with a
 * prompt or a confirm card. The wire names are provisional: every one of them
 * is read in this file only, so renaming them touches nothing else.
 */

/** How loud a warning is: a red box, an orange box, or grey text with no box. */
enum class WarningTone { Danger, Warn, Info }

data class CardWarning(val tone: WarningTone, val text: String)

/** The computer's wording for a permission prompt. Display only: not in the prompt's digest. */
data class PermissionCard(
    val title: String,
    val reason: String,
    val destination: String,
    val warning: CardWarning?,
    val notes: List<String>,
    val allowLabel: String,
    val rejectLabel: String,
)

/** The tone of a wire value; null (no warning) when empty or unknown. */
fun warningTone(wire: String?): WarningTone? = when (wire) {
    "danger" -> WarningTone.Danger
    "warn" -> WarningTone.Warn
    "info" -> WarningTone.Info
    else -> null
}

/** `{tone, text}`, or null when there is nothing to show. */
fun parseWarning(raw: JsonElement?): CardWarning? {
    val o = raw as? JsonObject ?: return null
    val tone = warningTone(o["tone"].str()) ?: return null
    val text = o["text"].str()?.takeIf { it.isNotBlank() } ?: return null
    return CardWarning(tone, text)
}

/** The `card` of a prompt frame, or null when the computer sent none (older computers). */
fun parsePermissionCard(frame: JsonObject): PermissionCard? {
    val o = frame["card"] as? JsonObject ?: return null
    return PermissionCard(
        title = o["title"].str().orEmpty(),
        reason = o["reason"].str().orEmpty(),
        destination = o["destination"].str().orEmpty(),
        warning = parseWarning(o["warning"]),
        notes = (o["notes"] as? JsonArray).orEmpty().mapNotNull { it.str()?.takeIf(String::isNotBlank) },
        allowLabel = o["allowLabel"].str().orEmpty(),
        rejectLabel = o["rejectLabel"].str().orEmpty(),
    )
}

/** The `moreOptions` of a prompt frame: the permanent-allow choices, by the prompt's own option ids. */
fun parseMoreOptions(frame: JsonObject): List<PromptOption> =
    (frame["moreOptions"] as? JsonArray).orEmpty().mapNotNull { raw ->
        val o = raw as? JsonObject ?: return@mapNotNull null
        PromptOption(o["id"].str() ?: return@mapNotNull null, o["label"].str() ?: return@mapNotNull null)
    }

/** The extra wording a confirm card may carry; every field is optional. */
data class ConfirmWording(val warning: CardWarning?, val approveLabel: String?, val rejectLabel: String?, val paneName: String?)

fun parseConfirmWording(frame: JsonObject): ConfirmWording = ConfirmWording(
    warning = parseWarning(frame["warning"]),
    approveLabel = frame["approveLabel"].str()?.takeIf { it.isNotBlank() },
    rejectLabel = frame["rejectLabel"].str()?.takeIf { it.isNotBlank() },
    paneName = frame["paneName"].str()?.takeIf { it.isNotBlank() },
)

/**
 * How a prompt's options sit on the card: [allow] and [reject] as the two
 * buttons, every other option behind "More options" in the prompt's order.
 * Together they are exactly the prompt's options, so none is ever dropped.
 */
data class CardChoices(val allow: PromptOption, val reject: PromptOption?, val more: List<PromptOption>)

/**
 * Null keeps today's card: no `card`, a question, multi-select, or no options.
 * The buttons are the first and last options not named in `moreOptions`
 * (the CLI lists "yes" first and "no" last); the button text is the card's
 * when given. A `moreOptions` row shows its own label; an id the prompt does
 * not offer is ignored, since it could not be answered.
 */
fun cardChoices(prompt: Prompt): CardChoices? {
    val card = prompt.card ?: return null
    if (prompt.kind != AwaitingKind.Permission || prompt.multiSelect || prompt.options.isEmpty()) return null
    val moreLabels = prompt.moreOptions.associate { it.id to it.label }
    val main = prompt.options.filter { it.id !in moreLabels }
    val allow = main.firstOrNull() ?: return null
    val reject = main.drop(1).lastOrNull()
    val more = prompt.options.filter { it.id != allow.id && it.id != reject?.id }.map { o -> PromptOption(o.id, moreLabels[o.id] ?: o.label) }
    return CardChoices(
        allow.copy(label = card.allowLabel.ifBlank { allow.label }),
        reject?.let { it.copy(label = card.rejectLabel.ifBlank { it.label }) },
        more,
    )
}
