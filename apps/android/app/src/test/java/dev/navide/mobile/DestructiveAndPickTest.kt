package dev.navide.mobile

import dev.navide.mobile.connection.ConfirmAnswerRequest
import dev.navide.mobile.connection.SettingsActionRequest
import dev.navide.mobile.connection.SettingsLink
import dev.navide.mobile.connection.SettingsSetRequest
import dev.navide.mobile.connection.TransportEvent
import dev.navide.mobile.connection.confirmAnswerFrame
import dev.navide.mobile.connection.parseFrame
import dev.navide.mobile.connection.sessionEvent
import dev.navide.mobile.identity.Credential
import dev.navide.mobile.identity.PairedDesktop
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.settings.ConfirmAnswerFields
import dev.navide.mobile.settings.ConfirmCard
import dev.navide.mobile.settings.ConfirmDecision
import dev.navide.mobile.settings.ConfirmItem
import dev.navide.mobile.settings.SettingsController
import dev.navide.mobile.settings.confirmAnswerMessage
import dev.navide.mobile.settings.parseCatalogBody
import dev.navide.mobile.settings.selection
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.long
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Destructive rows, and change cards whose items can be unticked (protocol.md "Catalog", "Confirmation cards"). */
class DestructiveAndPickTest {
    @Test
    fun destructiveIsReadOnActionsAndRowActionsAndFalseWhenAbsent() {
        val body = """{"rev":1,"sections":[{"id":"sharing","label":"Sharing","groups":[{"id":"share-links","label":"Share links","items":[""" +
            """{"id":"share.links","label":"Links","type":"list","value":null,"writable":true,"tier":"a","reorder":false,"fields":[],""" +
            """"rows":[{"rowId":"s1","label":"Plan","values":{},"actions":[{"actionId":"share.revoke","label":"Revoke"},""" +
            """{"actionId":"x.remove","label":"Remove","destructive":true}]}]},""" +
            """{"id":"share.create","label":"Create","type":"action","value":null,"writable":true,"tier":"b","actionId":"share.create"},""" +
            """{"id":"share.revoke_all","label":"Revoke all","type":"action","value":null,"writable":true,"tier":"b","actionId":"share.revoke_all","destructive":true}""" +
            """]}]}]}"""
        val items = parseCatalogBody(body)!!.sections.single().groups.single().items.associateBy { it.id }
        assertTrue(items.getValue("share.revoke_all").destructive)
        assertFalse(items.getValue("share.create").destructive)
        assertFalse(items.getValue("share.links").destructive)
        val actions = items.getValue("share.links").rows.single().actions
        assertEquals(listOf(false, true), actions.map { it.destructive })
    }

    @Test
    fun aConfirmCardIsDestructiveOnlyWhenTheFrameSaysTrue() {
        fun card(extra: String) = (sessionEvent(parseFrame(
            """{"type":"mobile.confirm","deviceId":"dev-1","confirmId":"gate:1","title":"T","body":"B","items":[{"id":"i0","label":"A"},{"id":"i1","label":"B"}],"expiresAt":5$extra}""",
        )!!) as TransportEvent.Confirm).card
        assertTrue(card(""","destructive":true""").destructive)
        assertFalse(card("").destructive)
        assertFalse(card(""","destructive":false""").destructive)
        assertFalse(card(""","destructive":"true"""").destructive)
        // Display only: the digest and the other fields are the same either way.
        val marked = card(""","destructive":true,"selectable":true""")
        val plain = card(""","selectable":true""")
        assertEquals(plain.digest, marked.digest)
        assertEquals(plain, marked.copy(destructive = false))
        assertTrue(marked.selectable)
    }

    private val three = listOf(ConfirmItem("i0", "A"), ConfirmItem("i1", "B"), ConfirmItem("i2", "C"))
    private fun gate(selectable: Boolean = true, id: String = "gate:1", title: String = "T") =
        ConfirmCard("dev-1", id, title, "B", three, Long.MAX_VALUE, selectable)

    @Test
    fun allTickedIsAPlainAnswerSomeTickedNamesThemInCardOrderNoneTickedCannotApprove() {
        assertNull(gate().selection(setOf("i0", "i1", "i2")))
        assertEquals(listOf("i0", "i2"), gate().selection(setOf("i2", "i0")))
        assertEquals(emptyList<String>(), gate().selection(emptySet()))
        assertNull(gate(selectable = false).selection(setOf("i0")))
    }

    @Test
    fun selectableIsReadFromTheFrameOnlyWithMoreThanOneItem() {
        fun frame(items: String) = sessionEvent(parseFrame(
            """{"type":"mobile.confirm","deviceId":"dev-1","confirmId":"gate:abc","title":"T","body":"B","items":[$items],"expiresAt":5,"selectable":true}""",
        )!!) as TransportEvent.Confirm
        assertTrue(frame("""{"id":"i0","label":"A"},{"id":"i1","label":"B"}""").card.selectable)
        assertFalse(frame("""{"id":"i0","label":"A"}""").card.selectable)
        val plain = sessionEvent(parseFrame("""{"type":"mobile.confirm","deviceId":"dev-1","confirmId":"c","title":"T","body":"B","items":[{"id":"i0","label":"A"},{"id":"i1","label":"B"}],"expiresAt":5}""")!!) as TransportEvent.Confirm
        assertFalse(plain.card.selectable)
    }

    @Test
    fun aNoticeOnlyCardIsReadFromTheFrameAndIsNeverSelectable() {
        fun card(extra: String) = (sessionEvent(parseFrame(
            """{"type":"mobile.confirm","deviceId":"dev-1","confirmId":"gate:1","title":"T","body":"B","items":[{"id":"i0","label":"A"},{"id":"i1","label":"B"}],"expiresAt":5$extra}""",
        )!!) as TransportEvent.Confirm).card
        val notice = card(""","noticeOnly":true,"selectable":true""")
        assertTrue(notice.noticeOnly)
        assertFalse(notice.selectable)
        assertNull(notice.selection(setOf("i0")))
        assertFalse(card("").noticeOnly)
        assertFalse(card(""","noticeOnly":"true"""").noticeOnly)
        assertTrue(card(""","selectable":true""").selectable)
        // Display only: the digest is the same either way.
        assertEquals(card("").digest, notice.digest)
    }

    private val vectors: JsonObject = Json.parseToJsonElement(
        javaClass.classLoader!!.getResource("settings-signing-vectors.json")!!.readText(),
    ).jsonObject

    @Test
    fun theTickedItemsOfTheV2VectorAreSignedAndSentAsTheVectorSays() {
        val case = vectors["cases"]!!.jsonArray.map { it.jsonObject }.single { it["kind"]!!.jsonPrimitive.content == "confirmPick" }
        val i = case["inputs"]!!.jsonObject
        fun s(k: String) = i[k]!!.jsonPrimitive.content
        val items = i["items"]!!.jsonArray.map { ConfirmItem(it.jsonObject["id"]!!.jsonPrimitive.content, it.jsonObject["label"]!!.jsonPrimitive.content) }
        val card = ConfirmCard(s("deviceId"), s("confirmId"), s("title"), s("body"), items, i["expiresAt"]!!.jsonPrimitive.long, selectable = true)
        val ticked = i["selected"]!!.jsonArray.map { it.jsonPrimitive.content }
        val pick = card.selection(ticked.reversed().toSet())
        assertEquals(ticked, pick)
        val message = confirmAnswerMessage(ConfirmAnswerFields(card.confirmId, s("phoneId"), card.deviceId, ConfirmDecision.Approve, i["sentAt"]!!.jsonPrimitive.long, card.digest, pick))
        assertEquals(case["message"]!!.jsonPrimitive.content, message.toString(Charsets.UTF_8))
        val seed = vectors["seedHex"]!!.jsonPrimitive.content.chunked(2).map { it.toInt(16).toByte() }.toByteArray()
        assertEquals(case["signature"]!!.jsonPrimitive.content, PhoneKeys(seed).sign(message))
        val sent = Json.parseToJsonElement(confirmAnswerFrame(ConfirmAnswerRequest("r", card.deviceId, card.confirmId, ConfirmDecision.Approve, card.digest, pick), 1, "sig")).jsonObject
        assertEquals(ticked, sent["selected"]!!.jsonArray.map { it.jsonPrimitive.content })
        val all = Json.parseToJsonElement(confirmAnswerFrame(ConfirmAnswerRequest("r", card.deviceId, card.confirmId, ConfirmDecision.Approve, card.digest, card.selection(items.map { it.id }.toSet())), 1, "sig")).jsonObject
        assertFalse("selected" in all)
    }

    private class FakeLink : SettingsLink {
        val answers = mutableListOf<ConfirmAnswerRequest>()
        override fun settingsList(reqId: String, deviceId: String) = Unit
        override fun settingsSet(request: SettingsSetRequest, keys: PhoneKeys) = Unit
        override fun settingsAction(request: SettingsActionRequest, keys: PhoneKeys) = Unit
        override fun confirmAnswer(request: ConfirmAnswerRequest, keys: PhoneKeys) { answers += request }
    }

    private val phone = PhoneKeys(ByteArray(32) { (it + 50).toByte() })
    private val link = FakeLink()
    private var n = 0
    private val control = SettingsController(link, requireSignature = true, onState = {}, newReqId = { "req-${++n}" }).also {
        it.refresh(Credential("phone-1", "token", listOf(PairedDesktop("dev-1", "Studio", PhoneKeys(ByteArray(32) { 1 }).publicKey))))
    }

    @Test
    fun aCardSentAgainReplacesItselfInPlaceNeverASecond() {
        control.handle(TransportEvent.Confirm(gate(id = "gate:1")))
        control.handle(TransportEvent.Confirm(gate(id = "c2")))
        control.handle(TransportEvent.Confirm(gate(id = "gate:1")))
        control.handle(TransportEvent.Confirm(gate(id = "gate:1", title = "T2")))
        assertEquals(listOf("gate:1", "c2"), control.state.cards.map { it.confirmId })
        assertEquals("T2", control.state.cards.first().title)
    }

    @Test
    fun everyClearedOutcomeRemovesTheCard() {
        for (outcome in listOf("approved", "rejected", "expired", "decided_elsewhere")) {
            control.handle(TransportEvent.Confirm(gate(id = "gate:$outcome")))
            control.handle(TransportEvent.ConfirmCleared("dev-1", "gate:$outcome", outcome))
            assertTrue(outcome, control.state.cards.none { it.confirmId == "gate:$outcome" })
        }
        assertTrue(control.state.cards.isEmpty())
    }

    @Test
    fun aNoticeOnlyCardIsNeverAnsweredFromThePhone() {
        control.handle(TransportEvent.Confirm(gate(selectable = false).copy(noticeOnly = true)))
        val card = control.state.cards.single()
        control.answer(card, ConfirmDecision.Approve, phone)
        control.answer(card, ConfirmDecision.Reject, phone)
        assertTrue(link.answers.isEmpty())
        assertNull(control.state.cardNotes[card.confirmId])
        assertEquals(listOf(card), control.state.cards)
    }

    @Test
    fun aGateCardAnswerCarriesTheTickedItemsOnlyWithAnApproval() {
        control.handle(TransportEvent.Confirm(gate()))
        val card = control.state.cards.single()
        control.answer(card, ConfirmDecision.Approve, phone, card.selection(setOf("i1")))
        assertEquals(listOf("i1"), link.answers.last().selected)
        control.answer(card, ConfirmDecision.Reject, phone, listOf("i1"))
        assertNull(link.answers.last().selected)
        control.answer(card, ConfirmDecision.Approve, phone, card.selection(setOf("i0", "i1", "i2")))
        assertNull(link.answers.last().selected)
        assertEquals("gate:1", link.answers.last().confirmId)
    }
}
