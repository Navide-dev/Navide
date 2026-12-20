package dev.navide.mobile

import dev.navide.mobile.connection.TransportEvent
import dev.navide.mobile.connection.parseFrame
import dev.navide.mobile.connection.sessionEvent
import dev.navide.mobile.dispatch.PromptOption
import dev.navide.mobile.model.CardWarning
import dev.navide.mobile.model.WarningTone
import dev.navide.mobile.model.cardChoices
import dev.navide.mobile.model.parsePrompt
import dev.navide.mobile.model.parseWarning
import dev.navide.mobile.model.warningTone
import dev.navide.mobile.settings.ConfirmCard
import dev.navide.mobile.settings.approveText
import dev.navide.mobile.settings.rejectText
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** The plain-words permission card: its fields, the warning tones, and every option still on the card. */
class PermissionCardTest {
    private fun obj(text: String): JsonObject = Json.parseToJsonElement(text).jsonObject

    private val options = """[{"id":"yes","label":"Yes"},{"id":"always","label":"Yes, and don't ask again"},{"id":"no","label":"No"}]"""

    private val card = """{"title":"Allow lead to upload a file?","reason":"lead wants to send report.xlsx.",
        "destination":"https://files.example.com/upload","warning":{"tone":"danger","text":"Sends a file to an outside website"},
        "notes":["This pane read an outside web page."],"allowLabel":"Allow upload (just this once)","rejectLabel":"Don't upload"}"""

    private fun frame(extra: String = "", kind: String = "permission", opts: String = options) = obj(
        """{"type":"mobile.prompt","deviceId":"d1","paneName":"lead","promptId":"p1","kind":"$kind","title":"Run this command?",
        "body":"curl -F file=@report.xlsx https://files.example.com/upload","options":$opts$extra}""",
    )

    private val withCard = frame(""","card":$card,"moreOptions":[{"id":"always","label":"Don't ask again in this project"}]""")

    @Test
    fun readsCardAndMoreOptions() {
        val p = parsePrompt(withCard)!!
        val c = p.card!!
        assertEquals("Allow lead to upload a file?", c.title)
        assertEquals("lead wants to send report.xlsx.", c.reason)
        assertEquals("https://files.example.com/upload", c.destination)
        assertEquals(CardWarning(WarningTone.Danger, "Sends a file to an outside website"), c.warning)
        assertEquals(listOf("This pane read an outside web page."), c.notes)
        assertEquals("Allow upload (just this once)", c.allowLabel)
        assertEquals("Don't upload", c.rejectLabel)
        assertEquals(listOf(PromptOption("always", "Don't ask again in this project")), p.moreOptions)
    }

    @Test
    fun noCardKeepsTheClassicCard() {
        val p = parsePrompt(frame())!!
        assertNull(p.card)
        assertTrue(p.moreOptions.isEmpty())
        assertNull(cardChoices(p))
    }

    @Test
    fun cardDoesNotChangeTheSignedDigest() {
        assertEquals(parsePrompt(frame())!!.digest, parsePrompt(withCard)!!.digest)
    }

    @Test
    fun theSessionFrameCarriesTheCard() {
        val e = sessionEvent(withCard) as TransportEvent.PromptOpened
        assertNotNull(e.prompt.card)
    }

    @Test
    fun warningTones() {
        assertEquals(WarningTone.Danger, warningTone("danger"))
        assertEquals(WarningTone.Warn, warningTone("warn"))
        assertEquals(WarningTone.Info, warningTone("info"))
        assertNull(warningTone(""))
        assertNull(warningTone(null))
        assertNull(warningTone("loud"))
        assertNull(parseWarning(obj("""{"tone":"","text":"x"}""")))
        assertNull(parseWarning(obj("""{"tone":"warn","text":""}""")))
        assertNull(parseWarning(null))
        assertEquals(CardWarning(WarningTone.Info, "Changes files in the project"), parseWarning(obj("""{"tone":"info","text":"Changes files in the project"}""")))
    }

    @Test
    fun everyOptionStaysOnTheCard() {
        val p = parsePrompt(withCard)!!
        val ch = cardChoices(p)!!
        assertEquals("yes", ch.allow.id)
        assertEquals("Allow upload (just this once)", ch.allow.label)
        assertEquals("no", ch.reject!!.id)
        assertEquals("Don't upload", ch.reject!!.label)
        assertEquals(listOf(PromptOption("always", "Don't ask again in this project")), ch.more)
        val offered = listOf(ch.allow.id, ch.reject!!.id) + ch.more.map { it.id }
        assertEquals(p.options.map { it.id }.sorted(), offered.sorted())
    }

    @Test
    fun extraOptionsGoBehindMoreOptions() {
        val opts = """[{"id":"1","label":"Yes"},{"id":"2","label":"Yes, for this session"},{"id":"3","label":"Yes, always"},{"id":"4","label":"No"}]"""
        val p = parsePrompt(frame(""","card":$card,"moreOptions":[{"id":"3","label":"Always"},{"id":"9","label":"Not offered"}]""", opts = opts))!!
        val ch = cardChoices(p)!!
        assertEquals("1", ch.allow.id)
        assertEquals("4", ch.reject!!.id)
        assertEquals(listOf("2", "3"), ch.more.map { it.id })
        assertEquals("Always", ch.more[1].label)
        assertEquals(p.options.map { it.id }.toSet(), (listOf(ch.allow.id, ch.reject!!.id) + ch.more.map { it.id }).toSet())
    }

    @Test
    fun blankLabelsFallBackToTheOptions() {
        val p = parsePrompt(frame(""","card":{"title":"Allow?"}"""))!!
        val ch = cardChoices(p)!!
        assertEquals("Yes", ch.allow.label)
        assertEquals("No", ch.reject!!.label)
        assertNull(p.card!!.warning)
    }

    @Test
    fun questionsKeepTheClassicCard() {
        assertNull(cardChoices(parsePrompt(frame(""","card":$card""", kind = "question"))!!))
    }

    private fun confirm(extra: String = "") = sessionEvent(
        parseFrame("""{"type":"mobile.confirm","deviceId":"d1","confirmId":"c1","title":"Revoke these 2 share links?","body":"",
            "items":[{"id":"i0","label":"A"},{"id":"i1","label":"B"}],"expiresAt":4102444800000$extra}""")!!,
    ) as TransportEvent.Confirm

    @Test
    fun confirmCardWording() {
        val card = confirm(""","warning":{"tone":"danger","text":"Can't be undone"},"approveLabel":"Revoke 2 links","rejectLabel":"Don't revoke","paneName":"lead"""").card
        assertEquals(CardWarning(WarningTone.Danger, "Can't be undone"), card.wording.warning)
        assertEquals("lead", card.wording.paneName)
        assertEquals("Revoke 2 links", card.approveText("Approve"))
        assertEquals("Don't revoke", card.rejectText("Reject"))
        assertEquals(confirm().card.digest, card.digest)
    }

    @Test
    fun confirmCardLabelsFallBack() {
        val card: ConfirmCard = confirm(""","approveLabel":"","warning":{"tone":"","text":"x"}""").card
        assertNull(card.wording.warning)
        assertNull(card.wording.paneName)
        assertEquals("Approve", card.approveText("Approve"))
        assertEquals("Reject", card.rejectText("Reject"))
    }

    @Test
    fun noticeOnlyCardIsNeverSelectable() {
        val card = confirm(""","noticeOnly":true,"selectable":true""").card
        assertTrue(card.noticeOnly)
        assertFalse(card.selectable)
    }
}
