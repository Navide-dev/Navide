package dev.navide.mobile.model

import dev.navide.mobile.dispatch.PromptOption
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull

/*
 * The plain-words permission card ("scheme B") the computer may send with a
 * prompt or a confirm card. Every wire name is read in this file only, so
 * renaming one touches nothing else. The fields are kept as sent (null when
 * absent) because the digests below tell absent from empty.
 */

/** How loud a warning is: a red box, an orange box, or grey text with no box. */
enum class WarningTone(val wire: String) { Danger("danger"), Warn("warn"), Info("info") }

data class CardWarning(val tone: WarningTone, val text: String)

/** The tone of a wire value; null (no warning) when empty or unknown. */
fun warningTone(wire: String?): WarningTone? = WarningTone.entries.firstOrNull { it.wire == wire }

/** The warning to show for a sent tone and text, or null when there is nothing to show. */
fun shownWarning(tone: String?, text: String?): CardWarning? {
    val t = warningTone(tone) ?: return null
    return CardWarning(t, text?.takeIf { it.isNotBlank() } ?: return null)
}

/** `{tone, text}`, or null when there is nothing to show. */
fun parseWarning(raw: JsonElement?): CardWarning? {
    val o = raw as? JsonObject ?: return null
    return shownWarning(o["tone"].str(), o["text"].str())
}

/** The computer's wording for a permission prompt, as sent. In the prompt's digest ([cardDigestText]). */
data class PermissionCard(
    val title: String? = null,
    val reason: String? = null,
    val destination: String? = null,
    val warningTone: String? = null,
    val warningText: String? = null,
    val notes: List<String> = emptyList(),
    val allowLabel: String? = null,
    val rejectLabel: String? = null,
    /** Allowing destroys or overwrites something. */
    val destructive: Boolean = false,
    /** The command or dialog text the card summarises; the card shows only when the prompt body contains it. */
    val subject: String? = null,
) {
    val warning: CardWarning? get() = shownWarning(warningTone, warningText)

    /** The allow button is red for a destructive action, unless its warning is milder than danger; otherwise blue. */
    val redAllow: Boolean get() = destructive && warning.let { it == null || it.tone == WarningTone.Danger }

    /** With a danger warning the whole command shows from the start; the user may still fold it. */
    val commandStartsExpanded: Boolean get() = warning?.tone == WarningTone.Danger
}

/** A command as the card shows it: [first] line always, [rest] behind "Show full command". */
data class CommandPreview(val first: String, val rest: String) {
    /** Only a command with more than its first line gets the expand row. */
    val expandable: Boolean get() = rest.isNotBlank()
}

/** The expand row's text: which string it shows, "show" while folded and "hide" while open. */
enum class CommandToggle { Show, Hide }

fun commandToggle(expanded: Boolean): CommandToggle = if (expanded) CommandToggle.Hide else CommandToggle.Show

/**
 * What the card shows of the command, always from the body's own lines in
 * their order, never from the card's text. Each body line is normalized and
 * the non-empty ones joined with one space; every body line that overlaps a
 * place where the normalized subject occurs in that text is command
 * ([CommandPreview.first], framing stripped, always shown whole, including a
 * line the subject starts or ends in the middle of). Every other body line
 * (box-drawing and blank lines left out) is [CommandPreview.rest], all the
 * expand row folds. Null when the subject does not occur in the body: the
 * phone then shows the plain card.
 */
fun commandPreview(body: String, subject: String): CommandPreview? {
    val needle = normalizeForSubject(subject)
    if (needle.isEmpty()) return null
    val lines = body.lines()
    // Where each non-empty normalized line sits in the joined text: [start, end).
    val spans = arrayOfNulls<IntRange>(lines.size)
    val joined = StringBuilder()
    lines.forEachIndexed { i, line ->
        val n = normalizeForSubject(line)
        if (n.isEmpty()) return@forEachIndexed
        if (joined.isNotEmpty()) joined.append(' ')
        spans[i] = joined.length until joined.length + n.length
        joined.append(n)
    }
    val text = joined.toString()
    val command = BooleanArray(lines.size)
    var from = text.indexOf(needle)
    if (from < 0) return null
    while (from >= 0) {
        val hit = from until from + needle.length
        spans.forEachIndexed { i, span -> if (span != null && span.first <= hit.last && hit.first <= span.last) command[i] = true }
        from = text.indexOf(needle, from + 1)
    }
    val first = mutableListOf<String>()
    val rest = mutableListOf<String>()
    lines.forEachIndexed { i, line ->
        if (spans[i] == null) return@forEachIndexed
        if (command[i]) first += line.trim { it.isWhitespace() || it.isBoxDrawing() } else rest += line
    }
    return CommandPreview(first.joinToString("\n"), rest.joinToString("\n"))
}

private fun JsonObject.flag(name: String): Boolean = (this[name] as? JsonPrimitive)?.takeIf { !it.isString }?.booleanOrNull == true

/** The `card` of a prompt frame, or null when the computer sent none (older computers). */
fun parsePermissionCard(frame: JsonObject): PermissionCard? {
    val o = frame["card"] as? JsonObject ?: return null
    val warning = o["warning"] as? JsonObject
    return PermissionCard(
        title = o["title"].str(),
        reason = o["reason"].str(),
        destination = o["destination"].str(),
        warningTone = warning?.get("tone").str(),
        warningText = warning?.get("text").str(),
        notes = (o["notes"] as? JsonArray).orEmpty().mapNotNull { it.str() },
        allowLabel = o["allowLabel"].str(),
        rejectLabel = o["rejectLabel"].str(),
        destructive = o.flag("destructive"),
        subject = o["subject"].str(),
    )
}

/** U+2500–U+257F, the box-drawing characters CLIs frame their dialogs with. */
private fun Char.isBoxDrawing() = this in '\u2500'..'\u257F'

/**
 * Text as the subject check compares it: each line stripped of box-drawing
 * characters and whitespace at both ends, then every whitespace run
 * (newlines included) collapsed to one space.
 */
fun normalizeForSubject(text: String): String {
    val joined = text.lines().joinToString("\n") { line -> line.trim { it.isWhitespace() || it.isBoxDrawing() } }
    val out = StringBuilder()
    var gap = false
    for (ch in joined) {
        if (ch.isWhitespace()) {
            gap = true
            continue
        }
        if (gap && out.isNotEmpty()) out.append(' ')
        gap = false
        out.append(ch)
    }
    return out.toString()
}

/** The card belongs to this body: its subject, normalized, is part of the normalized body. A missing or blank subject never matches. */
fun subjectMatches(subject: String?, body: String): Boolean = commandPreview(body, subject ?: return false) != null

/** The `moreOptions` of a prompt frame (the permanent-allow choices, by the prompt's own option ids), or null when absent. */
fun parseMoreOptions(frame: JsonObject): List<PromptOption>? =
    (frame["moreOptions"] as? JsonArray)?.mapNotNull { raw ->
        val o = raw as? JsonObject ?: return@mapNotNull null
        PromptOption(o["id"].str() ?: return@mapNotNull null, o["label"].str() ?: return@mapNotNull null)
    }

/**
 * The extra wording a confirm card may carry, as sent; every field is
 * optional. `{n}` in [approveLabelTemplate] is the number of items ticked on
 * the phone; without a template [approveLabel] is shown as sent.
 */
data class ConfirmWording(
    /** The card had a `warning` object, even an empty one. */
    val warningSent: Boolean = false,
    val warningTone: String? = null,
    val warningText: String? = null,
    val approveLabel: String? = null,
    val rejectLabel: String? = null,
    val approveLabelTemplate: String? = null,
    /** The localized "{pane} 提出" line, shown as sent. */
    val requestedBy: String? = null,
    /** Where a plugin action goes (URL, path or service). */
    val destination: String? = null,
) {
    val warning: CardWarning? get() = shownWarning(warningTone, warningText)

    /** The "requested by" line to show, or null to hide it (not sent or empty). */
    val requestedByLine: String? get() = requestedBy?.let { shownName(it, REQUESTED_BY_MAX) }?.takeIf { it.isNotEmpty() }

    /** The destination to show, or null to hide it. */
    val destinationLine: String? get() = destination?.takeIf { it.isNotBlank() }

    /** Any field sent: only then is the wording in the card's digest. */
    val present: Boolean
        get() = warningSent || listOf(warningTone, warningText, approveLabel, rejectLabel, approveLabelTemplate, requestedBy, destination).any { it != null }
}

fun parseConfirmWording(frame: JsonObject): ConfirmWording {
    val warning = frame["warning"] as? JsonObject
    return ConfirmWording(
        warningSent = warning != null,
        warningTone = warning?.get("tone").str(),
        warningText = warning?.get("text").str(),
        approveLabel = frame["approveLabel"].str(),
        rejectLabel = frame["rejectLabel"].str(),
        approveLabelTemplate = frame["approveLabelTemplate"].str(),
        requestedBy = frame["requestedBy"].str(),
        destination = frame["destination"].str(),
    )
}

/*
 * The digest encoding of apps/docs/mobile/protocol.md ("card/v1",
 * "confirm-wording/v1"): the computer builds exactly the same input.
 *
 * enc(s): a present string is its UTF-8 byte length in decimal, ":", then the
 * string ("5:hello", "0:"); an absent one is "-". A boolean is "1" or "0"
 * (absent is "0"). A list is its count in decimal, ":", then its items.
 * Fields are concatenated with no separator.
 *
 * Prompt, only when it has `card` or `moreOptions` (a missing card encodes its
 * strings as "-" and its notes as "0:"): the promptDigest input gains
 *   "\ncard/v1\n" + enc(title) enc(reason) enc(destination) enc(warning.tone)
 *   enc(warning.text) notes(count ":" enc(note)…) enc(allowLabel)
 *   enc(rejectLabel) destructive moreOptions(count ":" (enc(id) enc(label))…)
 *   enc(subject)
 *
 * Confirm card, only when any of warning, approveLabel, rejectLabel,
 * approveLabelTemplate, requestedBy or destination is present (destructive
 * alone does not count): the confirmDigest input gains
 *   "\nconfirm-wording/v1\n" + enc(warning.tone) enc(warning.text)
 *   enc(approveLabel) enc(rejectLabel) enc(approveLabelTemplate)
 *   enc(requestedBy) enc(destination) destructive
 *
 * Without those fields both digests are byte for byte what older computers compute.
 */

/** One field of the digest encoding (see above). */
fun enc(s: String?): String = if (s == null) "-" else "${s.toByteArray(Charsets.UTF_8).size}:$s"

private fun bit(b: Boolean) = if (b) "1" else "0"

/** What a prompt's card adds to its digest input after "\n", or null when it has neither `card` nor `moreOptions`. */
fun cardDigestText(card: PermissionCard?, moreOptions: List<PromptOption>?): String? {
    if (card == null && moreOptions == null) return null
    val c = card ?: PermissionCard()
    val more = moreOptions.orEmpty()
    return "card/v1\n" + enc(c.title) + enc(c.reason) + enc(c.destination) + enc(c.warningTone) + enc(c.warningText) +
        "${c.notes.size}:" + c.notes.joinToString("") { enc(it) } +
        enc(c.allowLabel) + enc(c.rejectLabel) + bit(c.destructive) +
        "${more.size}:" + more.joinToString("") { enc(it.id) + enc(it.label) } +
        enc(c.subject)
}

/** What a confirm card's wording adds to its digest input after "\n", or null when it has none. */
fun confirmWordingDigestText(wording: ConfirmWording, destructive: Boolean): String? {
    if (!wording.present) return null
    return "confirm-wording/v1\n" + enc(wording.warningTone) + enc(wording.warningText) + enc(wording.approveLabel) +
        enc(wording.rejectLabel) + enc(wording.approveLabelTemplate) + enc(wording.requestedBy) + enc(wording.destination) + bit(destructive)
}

/** A button or row on the card: the text shown, and the option it answers with. */
data class CardOption(val option: PromptOption, val label: String) {
    /** The option's own label when the card shows other text, so the user sees which choice is sent. */
    val signedLabel: String? get() = option.label.takeIf { it != label }
}

/**
 * How a prompt's options sit on the card: [allow] and [reject] as the two
 * buttons, every other option behind "More options" in the prompt's order.
 * Together they are exactly the prompt's options, so none is ever dropped.
 */
data class CardChoices(val allow: CardOption, val reject: CardOption?, val more: List<CardOption>)

/**
 * Null keeps today's card: no `card`, a subject the body does not contain, a
 * question, multi-select, or no options.
 * The buttons are the first and last options not named in `moreOptions`
 * (the CLI lists "yes" first and "no" last); the button text is the card's
 * when given. A `moreOptions` row shows its own label; an id the prompt does
 * not offer is ignored, since it could not be answered.
 */
fun cardChoices(prompt: Prompt): CardChoices? {
    val card = prompt.card ?: return null
    if (!subjectMatches(card.subject, prompt.body)) return null
    if (prompt.kind != AwaitingKind.Permission || prompt.multiSelect || prompt.options.isEmpty()) return null
    val moreLabels = prompt.moreOptions.orEmpty().associate { it.id to it.label }
    val main = prompt.options.filter { it.id !in moreLabels }
    val allow = main.firstOrNull() ?: return null
    val reject = main.drop(1).lastOrNull()
    val more = prompt.options.filter { it.id != allow.id && it.id != reject?.id }.map { o -> CardOption(o, moreLabels[o.id] ?: o.label) }
    return CardChoices(
        CardOption(allow, card.allowLabel?.takeIf { it.isNotBlank() } ?: allow.label),
        reject?.let { CardOption(it, card.rejectLabel?.takeIf { l -> l.isNotBlank() } ?: it.label) },
        more,
    )
}

/** The longest pane name a card shows. */
const val PANE_NAME_MAX = 40

/** The longest "requested by" line a card shows. */
const val REQUESTED_BY_MAX = 80

/**
 * A name as a card may show it: control, format (bidi included) and line or
 * paragraph separator characters become spaces, spacing collapses, and past
 * [max] characters it is cut with "…". Display only: digests, matching and
 * parsing use the text as sent.
 */
fun shownName(name: String, max: Int): String {
    val spaced = buildString {
        var i = 0
        while (i < name.length) {
            val cp = name.codePointAt(i)
            val hidden = when (Character.getType(cp)) {
                Character.CONTROL.toInt(), Character.FORMAT.toInt(),
                Character.LINE_SEPARATOR.toInt(), Character.PARAGRAPH_SEPARATOR.toInt() -> true
                else -> false
            }
            if (hidden) append(' ') else appendCodePoint(cp)
            i += Character.charCount(cp)
        }
    }
    val clean = spaced.split(Regex("\\s+")).filter { it.isNotEmpty() }.joinToString(" ")
    val count = clean.codePointCount(0, clean.length)
    return if (count > max) clean.substring(0, clean.offsetByCodePoints(0, max)) + "…" else clean
}
