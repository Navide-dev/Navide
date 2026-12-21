package dev.navide.mobile

import dev.navide.mobile.connection.DispatchState
import dev.navide.mobile.identity.Credential
import dev.navide.mobile.identity.PairedDesktop
import dev.navide.mobile.model.DesktopRoster
import dev.navide.mobile.model.PaneSummary
import dev.navide.mobile.notifications.PaneEventKind
import dev.navide.mobile.push.NOTIFICATIONS_ROUTE
import dev.navide.mobile.push.PushMessage
import dev.navide.mobile.push.PushRefs
import dev.navide.mobile.push.pushNotice
import dev.navide.mobile.push.pushRef
import dev.navide.mobile.push.pushRefs
import dev.navide.mobile.push.pushTitle
import dev.navide.mobile.push.syncedTargets
import dev.navide.mobile.widgets.paneKeyOfRoute
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Test

class PushRefTest {
    // Fake tokens, built at runtime.
    private fun token(n: Int) = "nvm_" + "test-vector_" + n

    private fun pane(name: String, workspace: String) = PaneSummary(name, "claude", "idle", null, workspace)

    private fun credential(n: Int, deviceId: String) = Credential("phone-$n", token(n), listOf(PairedDesktop(deviceId, "Computer $n", "sk")))

    @Test
    fun theSharedVectors() {
        assertEquals("ex3ZAbm8zYttor0FSi1SCg", pushRef(token(1), "dev-ascii-01", "Navide", "frontend"))
        assertEquals("W3EqqmV1tp4mrtEmyG4R_w", pushRef(token(2), "dev-cjk-02", "專案", "前端分格"))
        assertEquals("k5I40LOxEeb0_OXJsKqKBQ", pushRef(token(3), "dev-ja-03", "仕事", "テスト用ペイン"))
        assertEquals("7lAgKNMy-x8kfsswhZATqw", pushRef(token(4), "dev-path-04", "My Work/sub dir", "pane 1"))
        assertEquals("KFlblfJ0OzQduoStNcpgKw", pushRef(token(5), "dev-confirm-05"))
        assertEquals("m5mK3tMHgX-SdVbPA4iEcw", pushRef(token(6), "dev-emoji-06", "🚀 launch", "agent 🤖"))
    }

    private val ws = "secret-client-project"
    private val two = listOf(credential(1, "dev-a"), credential(2, "dev-b"))
    private val roster = listOf(
        DesktopRoster("dev-a", "A", listOf(pane("lead", ws), pane("build", ws))),
        DesktopRoster("dev-b", "B", listOf(pane("lead", "other"))),
    )
    private val refs = { pushRefs(two, syncedTargets(emptyList(), two, roster)) }

    @Test
    fun aFoundRefNamesThePaneAndOpensIt() {
        val n = pushNotice(mapOf("kind" to "awaiting", "ref" to pushRef(token(1), "dev-a", ws, "build"), "sub" to "question"), refs)!!
        assertEquals(PushMessage.Pane(PaneEventKind.Question, "build", ws), n.message)
        assertEquals("dev-a\u0000$ws\u0000build", paneKeyOfRoute(n.route!!))
        // The same pane as an earlier-shape push: one notification replaces the other.
        val old = pushNotice(mapOf("kind" to "completed", "deviceId" to "dev-a", "workspace" to ws, "paneName" to "build"), refs)!!
        assertEquals(old.id, n.id)
    }

    @Test
    fun eachComputerIsLookedUpWithItsOwnPairingToken() {
        val b = pushNotice(mapOf("kind" to "reply", "ref" to pushRef(token(2), "dev-b", "other", "lead")), refs)!!
        assertEquals(PushMessage.Reply("lead", "other"), b.message)
        assertEquals("dev-b\u0000other\u0000lead", paneKeyOfRoute(b.route!!))
        // Computer B's pane with computer A's token is no ref this phone knows.
        val wrong = pushNotice(mapOf("kind" to "reply", "ref" to pushRef(token(1), "dev-b", "other", "lead")), refs)!!
        assertEquals(PushMessage.Reply("", ""), wrong.message)
        assertNull(wrong.route)
    }

    @Test
    fun notFoundShowsTheKindAloneAndOpensTheApp() {
        val str: (Int, String?) -> String = { id, p -> if (p == null) "s$id" else "s$id($p)" }
        for (data in listOf(
            mapOf("kind" to "completed", "ref" to pushRef(token(1), "dev-a", ws, "closed pane")),
            mapOf("kind" to "completed", "ref" to "AAAAAAAAAAAAAAAAAAAAAA"),
            mapOf("kind" to "completed"),
        )) {
            val n = pushNotice(data, refs)!!
            assertEquals(PushMessage.Pane(PaneEventKind.Done, "", ""), n.message)
            assertNull(n.route)
            assertEquals("s${R.string.settings_local_notify_finished}", pushTitle(str, n.message))
        }
        // Roster not synced yet (the app is not running).
        val n = pushNotice(mapOf("kind" to "awaiting", "ref" to pushRef(token(1), "dev-a", ws, "lead")), { pushRefs(two, emptyList()) })!!
        assertEquals(PushMessage.Pane(PaneEventKind.Approval, "", ""), n.message)
        assertNull(n.route)
        assertNotEquals(
            pushNotice(mapOf("kind" to "completed", "ref" to "r1"), refs)!!.id,
            pushNotice(mapOf("kind" to "completed", "ref" to "r2"), refs)!!.id,
        )
    }

    @Test
    fun samePaneNameInOneWorkspaceOpensTheFirst() {
        val dup = listOf(DesktopRoster("dev-a", "A", listOf(pane("lead", ws), pane("lead", ws))))
        val r = pushRefs(two, syncedTargets(emptyList(), two, dup))
        assertEquals(1, r.panes.size)
        val n = pushNotice(mapOf("kind" to "completed", "ref" to pushRef(token(1), "dev-a", ws, "lead")), { r })!!
        assertEquals("dev-a\u0000$ws\u0000lead", paneKeyOfRoute(n.route!!))
    }

    @Test
    fun confirmIsLookedUpPerComputer() {
        val n = pushNotice(mapOf("kind" to "confirm", "ref" to pushRef(token(2), "dev-b")), refs)!!
        assertEquals(PushMessage.Confirm("dev-b"), n.message)
        assertEquals(NOTIFICATIONS_ROUTE, n.route)
        assertEquals(pushNotice(mapOf("kind" to "confirm", "deviceId" to "dev-b"), refs)!!.id, n.id)
        // Needs no roster.
        assertEquals(PushMessage.Confirm("dev-a"), pushNotice(mapOf("kind" to "confirm", "ref" to pushRef(token(1), "dev-a")), { pushRefs(two, emptyList()) })!!.message)
        val unknown = pushNotice(mapOf("kind" to "confirm", "ref" to pushRef(token(2), "dev-a")), refs)!!
        assertEquals(PushMessage.Confirm(""), unknown.message)
        assertNull(unknown.route)
    }

    @Test
    fun onlyTheFixedSubValuesCount() {
        val ref = pushRef(token(1), "dev-a", ws, "lead")
        fun kind(sub: String?) = (pushNotice(mapOf("kind" to "awaiting", "ref" to ref) + (sub?.let { mapOf("sub" to it) } ?: emptyMap()), refs)!!.message as PushMessage.Pane).kind
        assertEquals(PaneEventKind.Question, kind("question"))
        assertEquals(PaneEventKind.Approval, kind("permission"))
        assertEquals(PaneEventKind.Approval, kind(null))
        assertEquals(PaneEventKind.Approval, kind("Question"))
        fun state(sub: String) = (pushNotice(mapOf("kind" to "dispatch", "ref" to ref, "sub" to sub), refs)!!.message as PushMessage.Dispatch).state
        assertEquals(DispatchState.Delivered, state("delivered"))
        assertEquals(DispatchState.Queued, state("queued"))
        assertEquals(DispatchState.Failed, state("failed"))
        assertEquals(DispatchState.Rejected, state("rejected"))
        // Real states, but not ones a push carries.
        assertNull(state("pending"))
        assertNull(state("offline"))
        assertNull(state("unknown"))
        assertEquals(PaneEventKind.Done, (pushNotice(mapOf("kind" to "completed", "ref" to ref, "sub" to "failed"), refs)!!.message as PushMessage.Pane).kind)
    }

    @Test
    fun theEarlierShapeStillWorksAndReadsNoTokens() {
        val noRefs: () -> PushRefs = { error("an earlier-shape push looks nothing up") }
        val n = pushNotice(mapOf("kind" to "awaiting", "awaitingKind" to "question", "deviceId" to "dev-1", "workspace" to ws, "paneName" to "lead"), noRefs)!!
        assertEquals(PushMessage.Pane(PaneEventKind.Question, "lead", ws), n.message)
        assertEquals("dev-1\u0000$ws\u0000lead", paneKeyOfRoute(n.route!!))
        assertEquals(NOTIFICATIONS_ROUTE, pushNotice(mapOf("kind" to "confirm", "deviceId" to "dev-1"), noRefs)!!.route)
        assertNull(pushNotice(mapOf("kind" to "widgets"), noRefs))
        assertNull(pushNotice(mapOf("kind" to "something-new", "ref" to "x"), noRefs))
    }

    @Test
    fun theWorkspaceIsNeverShown() {
        val str: (Int, String?) -> String = { id, p -> if (p == null) "s$id" else "s$id($p)" }
        for (kind in listOf("awaiting", "completed", "reply", "dispatch")) {
            val found = pushNotice(mapOf("kind" to kind, "ref" to pushRef(token(1), "dev-a", ws, "lead"), "sub" to "delivered"), refs)!!
            assertFalse(kind, pushTitle(str, found.message).contains(ws))
            val old = pushNotice(mapOf("kind" to kind, "deviceId" to "dev-a", "workspace" to ws, "paneName" to ""), refs)!!
            assertFalse(kind, pushTitle(str, old.message).contains(ws))
        }
    }
}
