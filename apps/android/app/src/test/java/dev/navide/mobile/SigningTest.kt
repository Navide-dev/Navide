package dev.navide.mobile

import dev.navide.mobile.connection.AnswerRequest
import dev.navide.mobile.connection.answerFrame
import dev.navide.mobile.connection.parseFrame
import dev.navide.mobile.crypto.sha256hex
import dev.navide.mobile.dispatch.AnswerChoice
import dev.navide.mobile.dispatch.AnswerFields
import dev.navide.mobile.dispatch.DispatchFields
import dev.navide.mobile.dispatch.DispatchMode
import dev.navide.mobile.dispatch.PromptOption
import dev.navide.mobile.dispatch.answerMessage
import dev.navide.mobile.dispatch.dispatchMessage
import dev.navide.mobile.dispatch.isValidKey
import dev.navide.mobile.dispatch.promptDigest
import dev.navide.mobile.dispatch.textTooLong
import dev.navide.mobile.identity.PhoneKeys
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SigningTest {
    private val phone = PhoneKeys(ByteArray(32) { (0xa0 + it).toByte() })
    private fun text(b: ByteArray) = b.toString(Charsets.UTF_8)

    @Test
    fun sha256hexOfEmptyAndUnicode() {
        assertEquals("e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855", sha256hex(""))
        assertEquals("ccea74df1ecd991cfc6efb09b9b11a2f3d726a6547e627c37d17dba75694d485", sha256hex("修 bug ✓"))
    }

    @Test
    fun dispatchMessageListsEveryFieldInOrder() {
        val m = text(dispatchMessage(DispatchFields("k", "p", "d", "w", "n", DispatchMode.Queue, 1_700_000_000_000, "")))
        assertEquals("navide/mobile-dispatch/v1\nk\np\nd\nw\nn\nqueue\n1700000000000\n${sha256hex("")}", m)
    }

    @Test
    fun dispatchSignatureMatchesTypeScript() {
        val m = dispatchMessage(DispatchFields("k1", "p1", "d1", "w", "Docs 中", DispatchMode.Interrupt, 1_700_000_000_123, "修 bug ✓"))
        assertEquals("32wzH2fL55dm8pOEhwQIn3V6EMAkxIWsOnWIgleGv0Y0NxQiET6Xw3o3E90g5AOd8wjUS6CLtoJx2av8ZMQaDQ", phone.sign(m))
    }

    @Test
    fun answerMessageTextOptionsAndKeys() {
        fun msg(a: AnswerChoice) = text(answerMessage(AnswerFields("q", "p", "d", 5, a, "g")))
        assertEquals("navide/mobile-answer/v2\nq\np\nd\ntext\n\n5\n${sha256hex("yes")}\ng", msg(AnswerChoice.Text("yes")))
        assertEquals("navide/mobile-answer/v2\nq\np\nd\noptions\n1,3\n5\n${sha256hex("")}\ng", msg(AnswerChoice.Options(listOf("1", "3"))))
        assertEquals(
            "navide/mobile-answer/v2\nq\np\nd\noptions\n2\n5\n${sha256hex("also docs")}\ng",
            msg(AnswerChoice.Options(listOf("2"), "also docs")),
        )
        assertEquals("navide/mobile-answer/v2\nq\np\nd\noptions\n\n5\n${sha256hex("only text")}\ng", msg(AnswerChoice.Options(emptyList(), "only text")))
        assertEquals("navide/mobile-answer/v2\nq\np\nd\noption\n2\n5\n${sha256hex("")}\ng", msg(AnswerChoice.Option("2")))
        assertEquals("navide/mobile-answer/v2\nq\np\nd\nkeys\n\n5\n${sha256hex("Down Enter")}\ng", msg(AnswerChoice.Keys(listOf("Down", "Enter"))))
    }

    @Test
    fun promptDigestCoversTitleBodyOptionsAndFlags() {
        val opts = listOf(PromptOption("1", "A"))
        assertEquals(sha256hex("t\nb\n1\tA\n101"), promptDigest("t", "b", opts, multiSelect = true, allowText = false, allowKeys = true))
        assertNotEquals(
            promptDigest("t", "b", opts, true, false, true),
            promptDigest("t", "b", listOf(PromptOption("1", "B")), true, false, true),
        )
        // Same value as the TypeScript sha256hex of the protocol string.
        assertEquals(
            "9575ba60baab555ed2e0af1f39394d03b1777bd342686c2f6dc2f6cc8c6e12ef",
            promptDigest("t", "b", listOf(PromptOption("1", "A"), PromptOption("2", "B 中")), true, false, true),
        )
    }

    @Test
    fun answerSignatureMatchesTypeScript() {
        val digest = "9575ba60baab555ed2e0af1f39394d03b1777bd342686c2f6dc2f6cc8c6e12ef"
        val m = answerMessage(AnswerFields("q1", "p1", "d1", 5, AnswerChoice.Keys(listOf("Down", "Enter")), digest))
        assertEquals("9tJdLSqIVOwlR4uVmw9RE6MSWMiMflxuLJrY1fuNbMnSPUDTFhgqrj3bDCjy6Sm3-eQzIl0sCGaB3xaEvX9QDQ", phone.sign(m))
    }

    @Test
    fun answerFrameCarriesOnlyTheFieldsOfItsChoice() {
        val keys = parseFrame(answerFrame(AnswerRequest("d", "q", AnswerChoice.Keys(listOf("Up", "x")), "g"), 5, "s"))!!
        assertEquals("keys", keys["choice"]!!.jsonPrimitive.content)
        assertEquals(listOf("Up", "x"), (keys["keys"] as JsonArray).map { it.jsonPrimitive.content })
        assertNull(keys["optionIds"])
        assertNull(keys["digest"])
        val one = parseFrame(answerFrame(AnswerRequest("d", "q", AnswerChoice.Option("2"), "g"), 5, "s"))!!
        assertEquals(listOf("2"), (one["optionIds"] as JsonArray).map { it.jsonPrimitive.content })
        assertNull(one["text"])
        val multi = parseFrame(answerFrame(AnswerRequest("d", "q", AnswerChoice.Options(listOf("1", "3"), "more"), "g"), 5, "s"))!!
        assertEquals(listOf("1", "3"), (multi["optionIds"] as JsonArray).map { it.jsonPrimitive.content })
        assertEquals("more", multi["text"]!!.jsonPrimitive.content)
        assertNull(parseFrame(answerFrame(AnswerRequest("d", "q", AnswerChoice.Options(listOf("1")), "g"), 5, "s"))!!["text"])
    }

    @Test
    fun keyTokens() {
        assertTrue(isValidKey("Enter"))
        assertTrue(isValidKey("y"))
        assertTrue(isValidKey("中"))
        assertFalse(isValidKey("ab"))
        assertFalse(isValidKey("\n"))
        assertFalse(isValidKey(""))
    }

    @Test
    fun textLimitCountsBytes() {
        assertFalse(textTooLong("a".repeat(64 * 1024)))
        assertTrue(textTooLong("中".repeat(22 * 1024)))
    }
}
