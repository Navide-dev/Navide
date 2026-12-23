package dev.navide.mobile

import dev.navide.mobile.connection.ConnectionState
import dev.navide.mobile.connection.DispatchState
import dev.navide.mobile.connection.TransportEvent
import dev.navide.mobile.connection.isAllowedServerUrl
import dev.navide.mobile.connection.parseFrame
import dev.navide.mobile.connection.reconnectDelay
import dev.navide.mobile.connection.sessionEvent
import dev.navide.mobile.model.AnswerState
import dev.navide.mobile.model.AwaitingKind
import dev.navide.mobile.model.DesktopRoster
import dev.navide.mobile.model.PaneState
import dev.navide.mobile.model.PaneSummary
import dev.navide.mobile.model.paneState
import dev.navide.mobile.model.parsePrompt
import dev.navide.mobile.model.pickPaneSummary
import dev.navide.mobile.notifications.PaneEventKind
import dev.navide.mobile.notifications.diffRosters
import dev.navide.mobile.pairing.PairOffer
import dev.navide.mobile.pairing.parseOffer
import dev.navide.mobile.ui.paneSections
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ModelTest {
    // A fake public key (bytes 0..31), built at run time.
    private val key = java.util.Base64.getUrlEncoder().withoutPadding().encodeToString(ByteArray(32) { it.toByte() })

    @Test
    fun parsesADesktopPairingLink() {
        assertEquals(PairOffer("dev-1", key, "nonce", "code"), parseOffer("navide://pair?v=1&d=dev-1&k=$key&n=nonce&c=code"))
        assertEquals(PairOffer("dev 1", key, "n/1", "c"), parseOffer("navide://pair?v=1&d=dev+1&k=$key&n=n%2F1&c=c&c=other"))
    }

    @Test
    fun refusesAnythingElse() {
        assertNull(parseOffer("https://example.com"))
        assertNull(parseOffer("navide://pair?v=2&d=dev-1&k=$key&n=nonce&c=code"))
        assertNull(parseOffer("navide://pair?v=1&d=dev-1&k=short&n=nonce&c=code"))
        assertNull(parseOffer("navide://pair?v=1&k=$key&n=nonce&c=code"))
        assertNull(parseOffer("navide://pair?v=1&d=dev-1&k=$key&c=code"))
        assertNull(parseOffer("navide://pair?v=1&d=%zz&k=$key&n=nonce&c=code"))
    }

    @Test
    fun backoffGrowsAndCapsAt30s() {
        assertEquals(1_000L, reconnectDelay(0) { 1.0 })
        assertEquals(8_000L, reconnectDelay(3) { 1.0 })
        assertEquals(30_000L, reconnectDelay(20) { 1.0 })
        assertEquals(500L, reconnectDelay(20) { 0.0 })
    }

    @Test
    fun releaseBuildsAcceptOnlyWss() {
        assertTrue(isAllowedServerUrl("wss://example.com/ws", false))
        assertFalse(isAllowedServerUrl("ws://example.com/ws", false))
        assertFalse(isAllowedServerUrl("https://example.com", false))
        assertFalse(isAllowedServerUrl("", false))
        assertTrue(isAllowedServerUrl("ws://localhost:8080", true))
        assertFalse(isAllowedServerUrl("http://localhost:8080", true))
    }

    private fun pane(status: String, kind: AwaitingKind? = null, name: String = "a", workspace: String = "w") =
        PaneSummary(name, "claude", status, kind, workspace)

    private fun roster(vararg panes: PaneSummary) = listOf(DesktopRoster("d", "Desk", panes.toList()))

    @Test
    fun groupsDesktopStatusWords() {
        assertEquals(PaneState.Busy, paneState(pane("running")))
        assertEquals(PaneState.Busy, paneState(pane("starting")))
        assertEquals(PaneState.Idle, paneState(pane("idle")))
        assertEquals(PaneState.Idle, paneState(pane("waiting")))
        assertEquals(PaneState.Offline, paneState(pane("disconnected")))
        assertEquals(PaneState.Attention, paneState(pane("awaiting")))
        assertEquals(PaneState.Attention, paneState(pane("running", AwaitingKind.Permission)))
    }

    @Test
    fun keepsOnlyTheFiveContractFields() {
        val raw = parseFrame("""{"name":"p","agentKey":"claude","status":"idle","awaitingKind":"other","workspace":"w","paneId":"x","path":"/secret"}""")
        assertEquals(PaneSummary("p", "claude", "idle", null, "w"), pickPaneSummary(raw))
        assertNull(pickPaneSummary(parseFrame("""{"status":"idle"}""")))
    }

    @Test
    fun firstSnapshotProducesNothing() {
        assertEquals(emptyList<Any>(), diffRosters(null, roster(pane("awaiting", AwaitingKind.Permission))))
    }

    @Test
    fun rosterDiffFindsFinishedTurnsApprovalsAndQuestions() {
        assertEquals(listOf(PaneEventKind.Done), diffRosters(roster(pane("running")), roster(pane("idle")), 1).map { it.kind })
        assertEquals(
            listOf(PaneEventKind.Approval),
            diffRosters(roster(pane("running")), roster(pane("awaiting", AwaitingKind.Permission))).map { it.kind },
        )
        assertEquals(
            listOf(PaneEventKind.Question),
            diffRosters(roster(pane("idle")), roster(pane("awaiting", AwaitingKind.Question))).map { it.kind },
        )
        val e = diffRosters(roster(pane("running")), roster(pane("idle")), 7).single()
        assertEquals("d\u0000w\u0000a", e.paneKey)
        assertEquals("d\u0000w\u0000a\u00007\u0000done", e.id)
        assertEquals("Desk", e.deviceName)
    }

    @Test
    fun noEventWhileStateHoldsForNewPanesOrIdleToOffline() {
        val waiting = pane("awaiting", AwaitingKind.Permission)
        assertTrue(diffRosters(roster(waiting), roster(waiting)).isEmpty())
        assertTrue(diffRosters(roster(pane("idle")), roster(pane("running", name = "new"))).isEmpty())
        assertTrue(diffRosters(roster(pane("idle")), roster(pane("disconnected"))).isEmpty())
    }

    @Test
    fun overviewGroupsByWorkspaceWithAttentionFirst() {
        val one = paneSections(roster(pane("running", name = "x"), pane("awaiting", AwaitingKind.Question, name = "y"), pane("idle", name = "z", workspace = "v")))
        assertEquals(listOf("w", "v"), one.map { it.title })
        assertEquals(listOf("y", "x"), one[0].items.map { it.pane.name })
        val two = paneSections(roster(pane("idle")) + DesktopRoster("e", "Laptop", listOf(pane("idle"))))
        assertEquals(listOf("Desk · w", "Laptop · w"), two.map { it.title })
    }

    @Test
    fun keepsAWellFormedPromptAndDropsBadOptions() {
        val p = parsePrompt(
            parseFrame(
                """{"deviceId":"d","workspace":"w","paneName":"n","promptId":"q","kind":"question","title":"Pick one","body":"",
                "options":[{"id":"1","label":"A"},{"id":2,"label":"B"},null],"allowText":true,"multiSelect":true,"extra":"ignored"}""",
            )!!,
        )!!
        assertEquals(AwaitingKind.Question, p.kind)
        assertEquals(listOf("1"), p.options.map { it.id })
        assertTrue(p.allowText)
        assertTrue(p.multiSelect)
        assertFalse(p.allowKeys)
        assertNull(parsePrompt(parseFrame("""{"deviceId":"d","paneName":"n"}""")!!))
        val odd = parsePrompt(parseFrame("""{"deviceId":"d","paneName":"n","promptId":"q","kind":"x","allowText":"yes"}""")!!)!!
        assertEquals(AwaitingKind.Permission, odd.kind)
        assertFalse(odd.allowText)
    }

    @Test
    fun sessionFramesBecomeEvents() {
        fun ev(json: String) = sessionEvent(parseFrame(json)!!, now = 42)
        assertEquals(TransportEvent.State(ConnectionState.Online), ev("""{"type":"mobile.ready"}"""))
        assertEquals(TransportEvent.Revoked(), ev("""{"type":"mobile.revoked"}"""))
        // A deviceId, if present, is ignored: the connection's own credential ends.
        assertEquals(TransportEvent.Revoked(), ev("""{"type":"mobile.revoked","deviceId":"dev-b"}"""))
        val r = ev("""{"type":"mobile.roster","desktops":[{"deviceId":"d","panes":[{"name":"a","status":"idle"}]},{"deviceName":"x"}]}""")
        assertEquals(TransportEvent.Roster(listOf(DesktopRoster("d", "d", listOf(PaneSummary("a", "", "idle", null, ""))))), r)
        assertEquals(TransportEvent.Dispatch("k", DispatchState.Queued, null), ev("""{"type":"mobile.dispatch.result","msgKey":"k","state":"queued"}"""))
        assertNull(ev("""{"type":"mobile.dispatch.result","msgKey":"k","state":"offline"}"""))
        assertEquals(TransportEvent.Dispatch("k", DispatchState.Offline, "desktop_offline"), ev("""{"type":"error","code":"desktop_offline","msgKey":"k"}"""))
        assertEquals(TransportEvent.Answer("q", AnswerState.Offline, null), ev("""{"type":"mobile.prompt.answer.result","promptId":"q","state":"desktop_offline"}"""))
        assertEquals(TransportEvent.Answer("q", AnswerState.Rejected, "changed"), ev("""{"type":"mobile.prompt.answer.result","promptId":"q","state":"rejected","reason":"changed"}"""))
        assertEquals(TransportEvent.Answer("q", AnswerState.Failed, "bad_request"), ev("""{"type":"error","code":"bad_request","promptId":"q"}"""))
        assertEquals(TransportEvent.PromptCleared("d", "q"), ev("""{"type":"mobile.prompt.cleared","deviceId":"d","promptId":"q"}"""))
        val reply = ev("""{"type":"mobile.reply","deviceId":"d","workspace":"w","paneName":"n","replyId":"r","inReplyTo":"k","text":"ok"}""") as TransportEvent.Reply
        assertEquals(42L, reply.reply.at)
        assertEquals("k", reply.reply.inReplyTo)
        assertNull(ev("""{"type":"mobile.reply","deviceId":"d","paneName":"n","text":"ok"}"""))
        assertNull(ev("""{"type":"pong"}"""))
    }
}
