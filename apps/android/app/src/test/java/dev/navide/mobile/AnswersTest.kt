package dev.navide.mobile

import dev.navide.mobile.dispatch.AnswerChoice
import dev.navide.mobile.dispatch.PromptOption
import dev.navide.mobile.model.AwaitingKind
import dev.navide.mobile.model.PaneReply
import dev.navide.mobile.model.Prompt
import dev.navide.mobile.model.ReplyItem
import dev.navide.mobile.model.SentItem
import dev.navide.mobile.model.addReply
import dev.navide.mobile.model.conversation
import dev.navide.mobile.model.repliesFor
import dev.navide.mobile.prompts.addKey
import dev.navide.mobile.prompts.addTyped
import dev.navide.mobile.prompts.keysAnswer
import dev.navide.mobile.prompts.multiAnswer
import dev.navide.mobile.prompts.optionAnswer
import dev.navide.mobile.prompts.textAnswer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class AnswersTest {
    private fun prompt(multiSelect: Boolean = false, allowText: Boolean = false, allowKeys: Boolean = false) = Prompt(
        deviceId = "d",
        workspace = "w",
        paneName = "n",
        promptId = "q",
        kind = AwaitingKind.Question,
        title = "t",
        body = "",
        options = listOf(PromptOption("1", "A"), PromptOption("2", "B"), PromptOption("3", "C")),
        allowText = allowText,
        multiSelect = multiSelect,
        allowKeys = allowKeys,
    )

    @Test
    fun singleOptionOnlyForOfferedIds() {
        assertEquals(AnswerChoice.Option("2"), optionAnswer(prompt(), "2"))
        assertNull(optionAnswer(prompt(), "9"))
    }

    @Test
    fun multiSelectSendsTickedIdsInPromptOrderPlusText() {
        val p = prompt(multiSelect = true, allowText = true)
        assertEquals(AnswerChoice.Options(listOf("1", "3"), null), multiAnswer(p, setOf("3", "1"), ""))
        assertEquals(AnswerChoice.Options(listOf("2"), "also docs"), multiAnswer(p, setOf("2"), "also docs"))
        assertEquals(AnswerChoice.Options(emptyList(), "only text"), multiAnswer(p, emptySet(), "only text"))
        assertNull(multiAnswer(p, emptySet(), "   "))
        // Ids the prompt never offered are dropped.
        assertNull(multiAnswer(p, setOf("x"), ""))
        // Without a text row the text is ignored.
        assertEquals(AnswerChoice.Options(listOf("1"), null), multiAnswer(prompt(multiSelect = true), setOf("1"), "ignored"))
        assertNull(multiAnswer(prompt(), setOf("1"), ""))
    }

    @Test
    fun freeTextOnlyOnSingleChoicePromptsThatAllowIt() {
        assertEquals(AnswerChoice.Text("use sqlite"), textAnswer(prompt(allowText = true), "use sqlite"))
        assertNull(textAnswer(prompt(allowText = true), " "))
        assertNull(textAnswer(prompt(), "x"))
        assertNull(textAnswer(prompt(multiSelect = true, allowText = true), "x"))
    }

    @Test
    fun keysPadAddsNamedKeysAndTypedCharactersUpTo32() {
        var keys = addKey(emptyList(), "Down")
        keys = addKey(keys, "Enter")
        keys = addKey(keys, "NotAKey")
        assertEquals(listOf("Down", "Enter"), keys)
        assertEquals(listOf("Down", "Enter", "y", "中"), addTyped(keys, "y\n中"))
        assertEquals(32, addTyped(emptyList(), "a".repeat(40)).size)
        assertEquals(32, (1..40).fold(emptyList<String>()) { acc, _ -> addKey(acc, "Up") }.size)
        assertEquals(AnswerChoice.Keys(listOf("Down", "Enter")), keysAnswer(prompt(allowKeys = true), keys))
        assertNull(keysAnswer(prompt(allowKeys = true), emptyList()))
        assertNull(keysAnswer(prompt(), keys))
    }

    private fun reply(id: String, at: Long, pane: String = "n") = PaneReply(id, "d", "w", pane, "", "hi $id", at)

    @Test
    fun repliesAreDedupedNewestFirstAndCapped() {
        var list = addReply(emptyList(), reply("a", 1))
        list = addReply(list, reply("b", 2))
        list = addReply(list, reply("a", 3))
        assertEquals(listOf("b", "a"), list.map { it.replyId })
        val capped = (1..105).fold(emptyList<PaneReply>()) { acc, i -> addReply(acc, reply("r$i", i.toLong())) }
        assertEquals(100, capped.size)
        assertEquals("r105", capped.first().replyId)
    }

    @Test
    fun conversationMergesSentAndRepliesNewestFirst() {
        data class Sent(val key: String, val at: Long)
        val items = conversation(listOf(Sent("s1", 10), Sent("s2", 30)), listOf(reply("r1", 20)), { it.key }, { it.at })
        assertEquals(listOf("s2", "reply:r1", "s1"), items.map { it.key })
        assertTrue(items[1] is ReplyItem)
        assertTrue(items[0] is SentItem<*>)
        // A reply stamped earlier than its own question (phone clock ahead) still sorts after it.
        val skewed = conversation(listOf(Sent("s1", 10), Sent("s2", 30)), listOf(reply("r1", 25).copy(inReplyTo = "s2")), { it.key }, { it.at })
        assertEquals(listOf("reply:r1", "s2", "s1"), skewed.map { it.key })
        assertEquals(listOf("a"), repliesFor(listOf(reply("a", 1), reply("b", 2, pane = "other")), "d", "w", "n").map { it.replyId })
    }
}
