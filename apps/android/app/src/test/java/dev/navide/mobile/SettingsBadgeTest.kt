package dev.navide.mobile

import dev.navide.mobile.connection.ConfirmAnswerRequest
import dev.navide.mobile.connection.SettingsActionRequest
import dev.navide.mobile.connection.SettingsLink
import dev.navide.mobile.connection.SettingsSetRequest
import dev.navide.mobile.connection.TransportEvent
import dev.navide.mobile.identity.Credential
import dev.navide.mobile.identity.PairedDesktop
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.settings.ConfirmCard
import dev.navide.mobile.settings.ConfirmDecision
import dev.navide.mobile.settings.SettingsController
import dev.navide.mobile.settings.waitingCards
import org.junit.Assert.assertEquals
import org.junit.Test

/** The count on the Settings tab: confirmation cards still waiting for an answer. */
class SettingsBadgeTest {
    private val phone = PhoneKeys(ByteArray(32) { (it + 3).toByte() })
    private val link = object : SettingsLink {
        override fun settingsList(reqId: String, deviceId: String) = Unit
        override fun settingsSet(request: SettingsSetRequest, keys: PhoneKeys) = Unit
        override fun settingsAction(request: SettingsActionRequest, keys: PhoneKeys) = Unit
        override fun confirmAnswer(request: ConfirmAnswerRequest, keys: PhoneKeys) = Unit
    }
    private var n = 0
    private val control = SettingsController(link, requireSignature = false, onState = {}, newReqId = { "req-${++n}" }).apply {
        refresh(Credential("phone-1", "t", listOf(PairedDesktop("dev-1", "Studio", "k"))))
    }

    private fun card(id: String, expiresAt: Long = 10_000) = ConfirmCard("dev-1", id, "T", "B", emptyList(), expiresAt)
    private fun count(now: Long = 0) = control.state.waitingCards(now)

    @Test
    fun countsWaitingCardsUntilAnsweredClearedOrExpired() {
        assertEquals(0, count())
        control.handle(TransportEvent.Confirm(card("a")))
        control.handle(TransportEvent.Confirm(card("b")))
        control.handle(TransportEvent.Confirm(card("c", expiresAt = 500)))
        control.handle(TransportEvent.Confirm(card("a")))
        assertEquals(3, count())

        // Answered: still waiting while the answer is on its way, gone once approved.
        control.answer(control.state.cards.first { it.confirmId == "a" }, ConfirmDecision.Approve, phone)
        assertEquals(3, count())
        control.handle(TransportEvent.ConfirmAnswerResult("req-$n", "a", "approved", null, null))
        assertEquals(2, count())

        // Past its time it no longer counts, even before it is dropped.
        assertEquals(1, count(now = 600))
        control.expire(600)
        assertEquals(1, count())

        control.handle(TransportEvent.ConfirmCleared("dev-1", "b", "approved"))
        assertEquals(0, count())
    }

    @Test
    fun clearedWhenTheConnectionDropsOrThePhoneUnpairs() {
        control.handle(TransportEvent.Confirm(card("a")))
        control.offline()
        assertEquals(0, count())
        control.handle(TransportEvent.Confirm(card("a")))
        control.clear()
        assertEquals(0, count())
    }
}
