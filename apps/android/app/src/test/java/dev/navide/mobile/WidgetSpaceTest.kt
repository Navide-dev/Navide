package dev.navide.mobile

import dev.navide.mobile.ui.AgentWidgetsNotice
import dev.navide.mobile.ui.WidgetSpace
import dev.navide.mobile.ui.agentWidgetsNotices
import dev.navide.mobile.ui.agentWidgetsShowEmpty
import dev.navide.mobile.ui.noKeyBody
import dev.navide.mobile.ui.storagePercent
import dev.navide.mobile.ui.widgetSpace
import dev.navide.mobile.widgets.NoWidgetRelay
import dev.navide.mobile.widgets.WidgetQuota
import dev.navide.mobile.widgets.WidgetRelayEvent
import dev.navide.mobile.widgets.WidgetSyncController
import dev.navide.mobile.widgets.WidgetSyncProblem
import dev.navide.mobile.widgets.WidgetSyncStatus
import dev.navide.mobile.widgets.WidgetTicker
import dev.navide.mobile.widgets.widgetQuota
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/** The Agent widgets page's Space card, its full warnings and "nothing from this account yet". */
class WidgetSpaceTest {
    private val control = WidgetSyncController(NoWidgetRelay, WidgetTicker { _, _ -> {} })

    private fun quotaFrame(storage: Long, widgets: Long, usedStorage: Long, usedWidgets: Long) = buildJsonObject {
        put("type", "mobile.widgets.quota")
        put("limits", buildJsonObject { put("storageBytes", storage); put("widgets", widgets); put("writesPerMinute", 30) })
        put("used", buildJsonObject { put("storageBytes", usedStorage); put("widgets", usedWidgets) })
    }

    private fun full(which: String) = buildJsonObject {
        put("type", "mobile.widgets.quotaFull")
        put("which", which)
    }

    private fun frame(f: JsonObject) = control.onEvent(WidgetRelayEvent.Frame(f))

    private fun notices(status: WidgetSyncStatus = control.status, resync: Boolean = false, held: Int = 0, another: Boolean = false) =
        agentWidgetsNotices(status, resync, another, held)

    @Test
    fun theQuotaFrameIsParsed() {
        assertEquals(WidgetQuota(5_000_000, 10, 30, 3_100_000, 8), widgetQuota(quotaFrame(5_000_000, 10, 3_100_000, 8)))
        assertNull(widgetQuota(buildJsonObject { put("type", "mobile.widgets.quota") }))
        assertNull(widgetQuota(buildJsonObject { put("limits", buildJsonObject { put("widgets", 10) }); put("used", JsonObject(emptyMap())) }))
        assertNull(widgetQuota(buildJsonObject { put("limits", buildJsonObject { put("storageBytes", "5"); put("widgets", 10); put("writesPerMinute", 30) }); put("used", buildJsonObject { put("storageBytes", 1); put("widgets", 1) }) }))
    }

    @Test
    fun aBadQuotaFrameKeepsTheLastOne() {
        frame(quotaFrame(5_000_000, 10, 100, 1))
        frame(buildJsonObject { put("type", "mobile.widgets.quota"); put("limits", JsonObject(emptyMap())) })
        assertEquals(1L, control.status.quota!!.usedWidgets)
    }

    @Test
    fun theSpaceCardIsHiddenWithoutData() {
        assertNull(widgetSpace(WidgetSyncStatus()))
        assertNull(widgetSpace(WidgetSyncStatus(quotaFull = setOf("storage"))))
        assertEquals(emptyList<AgentWidgetsNotice>(), notices(WidgetSyncStatus()))
    }

    @Test
    fun theQuotaMapsToTheSpaceCard() {
        frame(quotaFrame(5_000_000, 10, 3_100_000, 8))
        assertEquals(WidgetSpace(8, 10, 62, widgetsFull = false, storageFull = false), widgetSpace(control.status))
        assertEquals(emptyList<AgentWidgetsNotice>(), notices())
        frame(quotaFrame(5_000_000, 10, 0, 0))
        assertEquals(WidgetSpace(0, 10, 0, widgetsFull = false, storageFull = false), widgetSpace(control.status))
    }

    @Test
    fun thePercentRoundsDownAndIsClamped() {
        assertEquals(0, storagePercent(0, 5_000_000))
        assertEquals(1, storagePercent(1, 5_000_000))
        assertEquals(62, storagePercent(3_124_999, 5_000_000))
        assertEquals(99, storagePercent(4_999_999, 5_000_000))
        assertEquals(100, storagePercent(5_000_000, 5_000_000))
        assertEquals(100, storagePercent(9_000_000, 5_000_000))
        assertEquals(0, storagePercent(-3, 5_000_000))
        assertEquals(100, storagePercent(1, 0))
        assertEquals(0, storagePercent(0, 0))
    }

    @Test
    fun widgetsFullShowsItsWarningAndClearsUnderTheLimit() {
        frame(quotaFrame(5_000_000, 10, 3_550_000, 10))
        assertEquals(listOf(AgentWidgetsNotice.WidgetsFull), notices())
        assertEquals(WidgetSpace(10, 10, 71, widgetsFull = true, storageFull = false), widgetSpace(control.status))
        frame(full("widgets"))
        assertEquals(setOf("widgets"), control.status.quotaFull)
        frame(quotaFrame(5_000_000, 10, 3_550_000, 10))
        assertEquals(listOf(AgentWidgetsNotice.WidgetsFull), notices())
        frame(quotaFrame(5_000_000, 10, 3_000_000, 9))
        assertEquals(emptySet<String>(), control.status.quotaFull)
        assertEquals(emptyList<AgentWidgetsNotice>(), notices())
    }

    @Test
    fun storageFullShowsItsWarningAndClearsOnceRoomIsFreed() {
        frame(quotaFrame(5_000_000, 10, 4_990_000, 7))
        frame(full("storage"))
        assertEquals(listOf(AgentWidgetsNotice.StorageFull), notices())
        assertEquals(WidgetSpace(7, 10, 99, widgetsFull = false, storageFull = true), widgetSpace(control.status))
        // The same room, or less, keeps it.
        frame(quotaFrame(5_000_000, 10, 4_990_000, 7))
        frame(quotaFrame(5_000_000, 10, 4_995_000, 7))
        assertEquals(listOf(AgentWidgetsNotice.StorageFull), notices())
        // A widget removed frees room.
        frame(quotaFrame(5_000_000, 10, 4_000_000, 6))
        assertEquals(emptyList<AgentWidgetsNotice>(), notices())
    }

    @Test
    fun aRaisedLimitClearsStorageFull() {
        frame(quotaFrame(5_000_000, 10, 4_990_000, 7))
        frame(full("storage"))
        frame(quotaFrame(10_000_000, 10, 4_990_000, 7))
        assertEquals(emptySet<String>(), control.status.quotaFull)
    }

    @Test
    fun storageFullBeforeAnyQuotaWaitsForTheNextOne() {
        frame(full("storage"))
        assertEquals(listOf(AgentWidgetsNotice.StorageFull), notices())
        assertNull(widgetSpace(control.status))
        frame(quotaFrame(5_000_000, 10, 4_990_000, 7))
        assertEquals(listOf(AgentWidgetsNotice.StorageFull), notices())
        frame(quotaFrame(5_000_000, 10, 4_000_000, 6))
        assertEquals(emptyList<AgentWidgetsNotice>(), notices())
    }

    @Test
    fun bothFullShowBothWarningsWidgetsFirst() {
        frame(quotaFrame(5_000_000, 10, 4_990_000, 10))
        frame(full("storage"))
        frame(full("widgets"))
        assertEquals(listOf(AgentWidgetsNotice.WidgetsFull, AgentWidgetsNotice.StorageFull), notices())
        assertEquals(WidgetSpace(10, 10, 99, widgetsFull = true, storageFull = true), widgetSpace(control.status))
        // Removing one widget frees both.
        frame(quotaFrame(5_000_000, 10, 4_400_000, 9))
        assertEquals(emptyList<AgentWidgetsNotice>(), notices())
    }

    @Test
    fun tooManyWritesShowsNothingAndClearsOnTheNextQuota() {
        frame(quotaFrame(5_000_000, 10, 100, 1))
        frame(full("writes"))
        assertEquals(setOf("writes"), control.status.quotaFull)
        assertEquals(emptyList<AgentWidgetsNotice>(), notices())
        frame(quotaFrame(5_000_000, 10, 200, 1))
        assertEquals(emptySet<String>(), control.status.quotaFull)
    }

    @Test
    fun stoppingForgetsTheRoom() {
        frame(quotaFrame(5_000_000, 10, 4_990_000, 10))
        frame(full("storage"))
        control.stop()
        assertNull(control.status.quota)
        assertEquals(emptySet<String>(), control.status.quotaFull)
        assertNull(widgetSpace(control.status))
    }

    @Test
    fun nothingFromThisAccountComesFirst() {
        val status = WidgetSyncStatus(problems = setOf(WidgetSyncProblem.NoKeyFromAccount), quota = WidgetQuota(5_000_000, 10, 30, 5_000_000, 10), quotaFull = setOf("storage"))
        assertEquals(
            listOf(AgentWidgetsNotice.NoKeyFromAccount, AgentWidgetsNotice.Resync, AgentWidgetsNotice.WidgetsFull, AgentWidgetsNotice.StorageFull),
            notices(status, resync = true),
        )
        assertEquals(listOf(AgentWidgetsNotice.NoKeyFromAccount), notices(WidgetSyncStatus(problems = setOf(WidgetSyncProblem.NoKeyFromAccount))))
        assertEquals(listOf(AgentWidgetsNotice.Resync), notices(WidgetSyncStatus(problems = setOf(WidgetSyncProblem.WaitingForComputer)), resync = true))
    }

    @Test
    fun nothingFromThisAccountHidesTheEmptyList() {
        assertEquals(true, agentWidgetsShowEmpty(0, emptyList()))
        assertEquals(true, agentWidgetsShowEmpty(0, listOf(AgentWidgetsNotice.Resync, AgentWidgetsNotice.StorageFull)))
        assertEquals(false, agentWidgetsShowEmpty(0, listOf(AgentWidgetsNotice.NoKeyFromAccount)))
        assertEquals(false, agentWidgetsShowEmpty(2, emptyList()))
        // Widgets already held keep showing with the notice above them.
        assertEquals(false, agentWidgetsShowEmpty(2, listOf(AgentWidgetsNotice.NoKeyFromAccount)))
        // The page follows the sync: no key from this account and nothing held, no empty line.
        val notices = agentWidgetsNotices(WidgetSyncStatus(problems = setOf(WidgetSyncProblem.NoKeyFromAccount)), needsResync = false, needsAnotherComputer = false, held = 0)
        assertEquals(false, agentWidgetsShowEmpty(0, notices))
    }

    @Test
    fun nothingFromThisAccountOnlyWhileNoWidgetIsHeld() {
        val status = WidgetSyncStatus(problems = setOf(WidgetSyncProblem.NoKeyFromAccount), quota = WidgetQuota(5_000_000, 10, 30, 5_000_000, 3), quotaFull = setOf("storage"))
        assertEquals(listOf(AgentWidgetsNotice.NoKeyFromAccount, AgentWidgetsNotice.StorageFull), notices(status, held = 0))
        assertEquals(listOf(AgentWidgetsNotice.Resync, AgentWidgetsNotice.StorageFull), notices(status, resync = true, held = 3))
        // With widgets held the empty line stays hidden as before.
        assertEquals(false, agentWidgetsShowEmpty(3, notices(status, held = 3)))
    }

    @Test
    fun theDemoComputerHoldsAKeyAndCountsWhatThePhoneHolds() {
        val relay = WidgetSyncStatus(problems = setOf(WidgetSyncProblem.NoKeyFromAccount), quota = WidgetQuota(5_000_000, 10, 30, 0, 0))
        val demo = demoWidgetSync(relay, held = 3, heldBytes = 6_000, space = null, noKey = false)
        assertEquals(emptySet<WidgetSyncProblem>(), demo.problems)
        assertEquals(WidgetSpace(3, 10, 1, widgetsFull = false, storageFull = false), widgetSpace(demo))
        assertEquals(emptyList<AgentWidgetsNotice>(), notices(demo, held = 0))
        // No quota yet: still no card.
        assertNull(widgetSpace(demoWidgetSync(WidgetSyncStatus(), held = 3, heldBytes = 6_000, space = null, noKey = false)))
        // The screenshot switches.
        assertEquals(WidgetSpace(8, 10, 62, widgetsFull = false, storageFull = false), widgetSpace(demoWidgetSync(relay, 3, 6_000, "usage", false)))
        assertEquals(listOf(AgentWidgetsNotice.WidgetsFull), notices(demoWidgetSync(relay, 3, 6_000, "widgetsFull", false), held = 3))
        assertEquals(listOf(AgentWidgetsNotice.StorageFull), notices(demoWidgetSync(relay, 3, 6_000, "storageFull", false), held = 3))
        assertEquals(listOf(AgentWidgetsNotice.WidgetsFull, AgentWidgetsNotice.StorageFull), notices(demoWidgetSync(relay, 3, 6_000, "both", false), held = 3))
        assertEquals(listOf(AgentWidgetsNotice.NoKeyFromAccount), notices(demoWidgetSync(relay, 0, 0, null, true), held = 0))
    }

    @Test
    fun needingAnotherComputerKeepsItsTopSlotAndRules() {
        val status = WidgetSyncStatus(quota = WidgetQuota(5_000_000, 10, 30, 100, 10))
        // As on its own: shown alone over the resync and the room, with or without widgets held.
        assertEquals(listOf(AgentWidgetsNotice.NeedsAnotherComputer), notices(status, resync = true, another = true, held = 0))
        assertEquals(listOf(AgentWidgetsNotice.NeedsAnotherComputer), notices(status, resync = true, another = true, held = 3))
        assertEquals(listOf(AgentWidgetsNotice.NeedsAnotherComputer), notices(WidgetSyncStatus(), another = true, held = 3))
        // It and "nothing from this account yet" share the slot.
        val noKey = WidgetSyncStatus(problems = setOf(WidgetSyncProblem.NoKeyFromAccount))
        assertEquals(listOf(AgentWidgetsNotice.NeedsAnotherComputer), notices(noKey, another = true, held = 0))
        // Its own empty-line rule stays.
        assertEquals(false, agentWidgetsShowEmpty(0, notices(WidgetSyncStatus(), another = true)))
        assertEquals(true, agentWidgetsShowEmpty(0, notices(WidgetSyncStatus(), resync = true)))
    }

    @Test
    fun nothingFromThisAccountNamesTheEmailWhenKnown() {
        assertEquals(R.string.agentWidgets_noKeyBody, noKeyBody("you@example.com"))
        assertEquals(R.string.agentWidgets_noKeyBodyNoEmail, noKeyBody(null))
        assertEquals(R.string.agentWidgets_noKeyBodyNoEmail, noKeyBody(" "))
    }
}
