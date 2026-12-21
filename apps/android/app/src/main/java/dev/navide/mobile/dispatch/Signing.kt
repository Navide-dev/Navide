package dev.navide.mobile.dispatch

import dev.navide.mobile.crypto.sha256hex
import dev.navide.mobile.crypto.utf8

enum class DispatchMode(val wire: String) { Queue("queue"), Interrupt("interrupt") }

data class DispatchFields(
    val msgKey: String,
    val phoneId: String,
    val deviceId: String,
    val workspace: String,
    val paneName: String,
    val mode: DispatchMode,
    val sentAt: Long,
    val text: String,
)

/** The exact bytes the phone signs for a dispatch; the desktop rebuilds them. */
fun dispatchMessage(f: DispatchFields): ByteArray = utf8(
    listOf(
        "navide/mobile-dispatch/v1",
        f.msgKey,
        f.phoneId,
        f.deviceId,
        f.workspace,
        f.paneName,
        f.mode.wire,
        f.sentAt.toString(),
        sha256hex(f.text),
    ).joinToString("\n"),
)

/** How a prompt is answered: one choice, several (multi-select), free text, or raw keys. */
sealed class AnswerChoice(val wire: String) {
    data class Option(val optionId: String) : AnswerChoice("option")
    /** Multi-select: 0–10 checked ids plus the free-text row (when the prompt allows text); at least one non-empty. */
    data class Options(val optionIds: List<String>, val text: String? = null) : AnswerChoice("options")
    data class Text(val text: String) : AnswerChoice("text")
    data class Keys(val keys: List<String>) : AnswerChoice("keys")

    /** The option ids this answer carries (empty for text and keys). */
    val chosenIds: List<String>
        get() = when (this) {
            is Option -> listOf(optionId)
            is Options -> optionIds
            else -> emptyList()
        }

    /** The text whose hash is signed: the reply text (also for options), or the keys joined by spaces. */
    val payloadText: String
        get() = when (this) {
            is Text -> text
            is Options -> text.orEmpty()
            is Keys -> keys.joinToString(" ")
            else -> ""
        }
}

/** Named keys the phone may send; anything else must be one printable character. */
val NAMED_KEYS = listOf("Up", "Down", "Left", "Right", "Enter", "Tab", "Space", "Escape", "Backspace")
const val MAX_KEYS = 32
const val MAX_OPTIONS = 10

fun isValidKey(token: String): Boolean =
    token in NAMED_KEYS || (token.codePointCount(0, token.length) == 1 && !Character.isISOControl(token.codePointAt(0)))

data class PromptOption(val id: String, val label: String)

/**
 * Binds an answer to the prompt the phone displayed: the desktop rebuilds it
 * from what it published and refuses an answer to anything else. [card] is
 * the encoded card and moreOptions (cardDigestText), appended after a "\n"
 * only when the prompt carries either; without them the input is unchanged.
 */
fun promptDigest(
    title: String,
    body: String,
    options: List<PromptOption>,
    multiSelect: Boolean,
    allowText: Boolean,
    allowKeys: Boolean,
    card: String? = null,
): String {
    val flags = listOf(multiSelect, allowText, allowKeys).joinToString("") { if (it) "1" else "0" }
    val extra = if (card == null) "" else "\n$card"
    return sha256hex("$title\n$body\n${options.joinToString("\n") { "${it.id}\t${it.label}" }}\n$flags$extra")
}

data class AnswerFields(
    val promptId: String,
    val phoneId: String,
    val deviceId: String,
    val sentAt: Long,
    val answer: AnswerChoice,
    /** promptDigest() of the prompt as the phone showed it. */
    val digest: String,
)

/** The exact bytes the phone signs when it answers a prompt (v2). */
fun answerMessage(f: AnswerFields): ByteArray = utf8(
    listOf(
        "navide/mobile-answer/v2",
        f.promptId,
        f.phoneId,
        f.deviceId,
        f.answer.wire,
        f.answer.chosenIds.joinToString(","),
        f.sentAt.toString(),
        sha256hex(f.answer.payloadText),
        f.digest,
    ).joinToString("\n"),
)

/** Dispatch text limit, matching the server. */
const val MAX_TEXT_BYTES = 64 * 1024

fun textTooLong(text: String): Boolean = utf8(text).size > MAX_TEXT_BYTES
