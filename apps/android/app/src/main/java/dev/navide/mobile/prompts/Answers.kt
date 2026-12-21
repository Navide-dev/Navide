package dev.navide.mobile.prompts

import dev.navide.mobile.dispatch.AnswerChoice
import dev.navide.mobile.dispatch.MAX_KEYS
import dev.navide.mobile.dispatch.MAX_OPTIONS
import dev.navide.mobile.dispatch.isValidKey
import dev.navide.mobile.model.Prompt

/** The answer a single option button sends. */
fun optionAnswer(prompt: Prompt, optionId: String): AnswerChoice.Option? =
    if (prompt.options.any { it.id == optionId }) AnswerChoice.Option(optionId) else null

/**
 * A multi-select answer: the ticked ids in the order the prompt lists them,
 * plus the free-text row when the prompt has one. Null when both are empty.
 */
fun multiAnswer(prompt: Prompt, picked: Set<String>, text: String): AnswerChoice.Options? {
    if (!prompt.multiSelect) return null
    val ids = prompt.options.map { it.id }.filter { it in picked }.take(MAX_OPTIONS)
    val extra = text.takeIf { prompt.allowText && it.isNotBlank() }
    if (ids.isEmpty() && extra == null) return null
    return AnswerChoice.Options(ids, extra)
}

/** A free-text reply on a prompt that allows text and is not multi-select. */
fun textAnswer(prompt: Prompt, text: String): AnswerChoice.Text? =
    if (prompt.allowText && !prompt.multiSelect && text.isNotBlank()) AnswerChoice.Text(text) else null

fun keysAnswer(prompt: Prompt, keys: List<String>): AnswerChoice.Keys? =
    if (prompt.allowKeys && keys.isNotEmpty()) AnswerChoice.Keys(keys.take(MAX_KEYS)) else null

/** Appends one named key, up to [MAX_KEYS]. */
fun addKey(keys: List<String>, key: String): List<String> =
    if (keys.size < MAX_KEYS && isValidKey(key)) keys + key else keys

/** Appends each typed character as its own key (control characters dropped), up to [MAX_KEYS]. */
fun addTyped(keys: List<String>, typed: String): List<String> {
    val chars = typed.codePoints().toArray().map { String(Character.toChars(it)) }.filter(::isValidKey)
    return (keys + chars).take(MAX_KEYS)
}
