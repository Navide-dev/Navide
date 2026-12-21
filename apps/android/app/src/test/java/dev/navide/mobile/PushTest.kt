package dev.navide.mobile

import dev.navide.mobile.connection.DispatchState
import dev.navide.mobile.local.LocalPrefs
import dev.navide.mobile.notifications.PaneEventKind
import dev.navide.mobile.push.NOTIFICATIONS_ROUTE
import dev.navide.mobile.push.PushMessage
import dev.navide.mobile.push.PushTokens
import dev.navide.mobile.push.needsNotificationPermission
import dev.navide.mobile.push.notificationsNote
import dev.navide.mobile.push.pushUsable
import dev.navide.mobile.push.pushBody
import dev.navide.mobile.push.pushKinds
import dev.navide.mobile.push.pushLocale
import dev.navide.mobile.push.pushMessage
import dev.navide.mobile.push.pushNotificationId
import dev.navide.mobile.push.pushNotifies
import dev.navide.mobile.push.pushRoute
import dev.navide.mobile.push.pushTitle
import dev.navide.mobile.push.pushTransportFor
import dev.navide.mobile.push.turnedNotificationOn
import dev.navide.mobile.widgets.NoWidgetPush
import dev.navide.mobile.widgets.WidgetPushRegistration
import dev.navide.mobile.widgets.WidgetPushTransport
import dev.navide.mobile.widgets.paneKeyOfRoute
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test

class PushTest {
    private fun pane(kind: String, vararg extra: Pair<String, String>) =
        mapOf("kind" to kind, "deviceId" to "dev-1", "workspace" to "proj", "paneName" to "build bot") + extra

    @Test
    fun aPanePushOpensItsPane() {
        for (kind in listOf("awaiting", "completed", "dispatch", "reply")) {
            val route = pushRoute(pane(kind))
            assertEquals(kind, "dev-1\u0000proj\u0000build bot", paneKeyOfRoute(route))
        }
    }

    @Test
    fun everythingElseOpensTheNotifications() {
        assertEquals(NOTIFICATIONS_ROUTE, pushRoute(mapOf("kind" to "confirm", "deviceId" to "dev-1")))
        assertEquals(NOTIFICATIONS_ROUTE, pushRoute(mapOf("kind" to "awaiting", "deviceId" to "dev-1", "workspace" to "proj")))
        assertEquals(NOTIFICATIONS_ROUTE, pushRoute(pane("completed", "paneName" to "")))
        assertEquals(NOTIFICATIONS_ROUTE, pushRoute(pane("something-new")))
        // Too long for a pane route.
        assertEquals(NOTIFICATIONS_ROUTE, pushRoute(pane("reply", "paneName" to "x".repeat(2000))))
    }

    @Test
    fun theKindsMapToTheNotificationSwitches() {
        assertEquals(PaneEventKind.Question, (pushMessage(pane("awaiting", "awaitingKind" to "question")) as PushMessage.Pane).kind)
        assertEquals(PaneEventKind.Approval, (pushMessage(pane("awaiting", "awaitingKind" to "permission")) as PushMessage.Pane).kind)
        assertEquals(PaneEventKind.Approval, (pushMessage(pane("awaiting")) as PushMessage.Pane).kind)
        assertEquals(PaneEventKind.Done, (pushMessage(pane("completed", "eventKind" to "completed")) as PushMessage.Pane).kind)
        assertEquals(PushMessage.Reply("build bot", "proj"), pushMessage(pane("reply")))
        assertEquals(PushMessage.Dispatch("build bot", "proj", DispatchState.Delivered), pushMessage(pane("dispatch", "state" to "delivered")))
        assertEquals(PushMessage.Dispatch("build bot", "proj", null), pushMessage(pane("dispatch", "state" to "made-up")))
        assertEquals(PushMessage.Confirm("dev-1"), pushMessage(mapOf("kind" to "confirm", "deviceId" to "dev-1")))
        assertNull(pushMessage(mapOf("kind" to "confirm")))
        assertNull(pushMessage(mapOf("kind" to "widgets")))
        assertNull(pushMessage(emptyMap()))
    }

    @Test
    fun aKindTurnedOffIsNotShown() {
        val off = LocalPrefs(notifyApprovals = false, notifyQuestions = false, notifyFinished = false)
        for (data in listOf(pane("awaiting"), pane("awaiting", "awaitingKind" to "question"), pane("completed"))) {
            val m = pushMessage(data)!!
            assertTrue(pushNotifies(m, LocalPrefs()))
            assertFalse(pushNotifies(m, off))
        }
        assertTrue(pushNotifies(pushMessage(pane("awaiting", "awaitingKind" to "question"))!!, LocalPrefs(notifyApprovals = false)))
        assertFalse(pushNotifies(pushMessage(pane("awaiting"))!!, LocalPrefs(notifyApprovals = false)))
        // No switch for these: always shown.
        for (data in listOf(pane("reply"), pane("dispatch", "state" to "failed"), mapOf("kind" to "confirm", "deviceId" to "dev-1"))) {
            assertTrue(pushNotifies(pushMessage(data)!!, off))
        }
    }

    @Test
    fun onePushPerPaneReplacesTheLast() {
        assertEquals(pushNotificationId(pane("awaiting")), pushNotificationId(pane("completed")))
        assertNotEquals(pushNotificationId(pane("awaiting")), pushNotificationId(pane("awaiting", "paneName" to "other")))
        assertNotEquals(
            pushNotificationId(mapOf("kind" to "confirm", "deviceId" to "dev-1")),
            pushNotificationId(mapOf("kind" to "confirm", "deviceId" to "dev-2")),
        )
    }

    @Test
    fun thePushTextIsTraditionalChineseOrEnglish() {
        assertEquals("zh-TW", pushLocale("zh-TW"))
        for (other in listOf("en", "zh-CN", "ja", null)) assertEquals("en-US", pushLocale(other))
    }

    @Test
    fun theRegisterFrameCarriesTheTokenTheLocaleAndAndroid() = runBlocking {
        val tokens = PushTokens()
        val token = "fcm-" + System.nanoTime()
        val push = object : WidgetPushTransport {
            override suspend fun token() = token
            override fun onNewToken(listener: (String) -> Unit) = tokens.subscribe(listener)
        }
        val sent = mutableListOf<JsonObject>()
        val registration = WidgetPushRegistration(push, { pushLocale("zh-TW") }, sent::add)
        registration.start()
        val f = sent.single()
        assertEquals("mobile.push.register", f["type"]!!.jsonPrimitive.content)
        assertEquals(token, f["pushToken"]!!.jsonPrimitive.content)
        assertEquals("android", f["platform"]!!.jsonPrimitive.content)
        assertEquals("zh-TW", f["locale"]!!.jsonPrimitive.content)
        tokens.changed("$token-next")
        assertEquals("$token-next", sent[1]["pushToken"]!!.jsonPrimitive.content)
        registration.stop()
        tokens.changed("$token-after")
        assertEquals(2, sent.size)
    }

    @Test
    fun withoutFirebaseInTheBuildPushIsOff() = runBlocking {
        val fcm = object : WidgetPushTransport {
            override suspend fun token() = "fcm-" + System.nanoTime()
            override fun onNewToken(listener: (String) -> Unit): () -> Unit = {}
        }
        assertSame(NoWidgetPush, pushTransportFor(false) { error("not asked without Firebase") })
        assertSame(fcm, pushTransportFor(true) { fcm })
        val sent = mutableListOf<JsonObject>()
        WidgetPushRegistration(pushTransportFor(false) { fcm }, { "en-US" }, sent::add).start()
        assertTrue(sent.isEmpty())
    }

    @Test
    fun notificationsAreAskedForOnlyWhereNeeded() {
        assertTrue(needsNotificationPermission(33, granted = false))
        assertFalse(needsNotificationPermission(33, granted = true))
        assertFalse(needsNotificationPermission(32, granted = false))
        assertTrue(turnedNotificationOn(LocalPrefs(notifyFinished = false), LocalPrefs()))
        assertFalse(turnedNotificationOn(LocalPrefs(), LocalPrefs(notifyFinished = false)))
        assertFalse(turnedNotificationOn(LocalPrefs(), LocalPrefs(sound = false)))
    }

    @Test
    fun theNotificationsNoteSaysWhetherPushReachesAClosedApp() {
        assertTrue(pushUsable(firebaseReady = true, sdk = 33, granted = true))
        assertTrue(pushUsable(firebaseReady = true, sdk = 32, granted = false))
        assertFalse(pushUsable(firebaseReady = true, sdk = 33, granted = false))
        assertFalse(pushUsable(firebaseReady = false, sdk = 33, granted = true))
        assertEquals(R.string.notifications_evenWhenClosed, notificationsNote(true))
        assertEquals(R.string.notifications_openWhileRunning, notificationsNote(false))
    }

    @Test
    fun theKindsFollowTheNotificationSwitches() {
        val always = listOf("dispatch", "reply", "confirm", "widgets")
        assertEquals(listOf("awaiting", "completed") + always, pushKinds(LocalPrefs()))
        assertEquals(listOf("awaiting", "completed") + always, pushKinds(LocalPrefs(notifyApprovals = false)))
        assertEquals(listOf("awaiting", "completed") + always, pushKinds(LocalPrefs(notifyQuestions = false)))
        assertEquals(listOf("completed") + always, pushKinds(LocalPrefs(notifyApprovals = false, notifyQuestions = false)))
        assertEquals(listOf("awaiting") + always, pushKinds(LocalPrefs(notifyFinished = false)))
        assertEquals(always, pushKinds(LocalPrefs(notifyApprovals = false, notifyQuestions = false, notifyFinished = false)))
    }

    @Test
    fun theFrameCarriesTheKindsAndGoesAgainWhenTheyChange() = runBlocking {
        val token = "fcm-" + System.nanoTime()
        val push = object : WidgetPushTransport {
            override suspend fun token() = token
            override fun onNewToken(listener: (String) -> Unit): () -> Unit = {}
        }
        var prefs = LocalPrefs()
        val sent = mutableListOf<JsonObject>()
        val registration = WidgetPushRegistration(push, { "en-US" }, sent::add) { pushKinds(prefs) }
        registration.start()
        val f = sent.single()
        assertEquals(setOf("type", "pushToken", "platform", "locale", "kinds"), f.keys)
        assertEquals(pushKinds(prefs), f["kinds"]!!.jsonArray.map { it.jsonPrimitive.content })
        // Finished turned off: the token goes again with the kinds now on.
        prefs = prefs.copy(notifyFinished = false)
        registration.start()
        assertEquals(token, sent[1]["pushToken"]!!.jsonPrimitive.content)
        assertEquals(listOf("awaiting", "dispatch", "reply", "confirm", "widgets"), sent[1]["kinds"]!!.jsonArray.map { it.jsonPrimitive.content })
    }

    @Test
    fun notificationShowsNoWorkspace() {
        val label: (Int) -> String = { "label-$it" }
        val ws = "secret-client-project"
        assertEquals(null, pushBody(label, PushMessage.Pane(PaneEventKind.Approval, "lead", ws)))
        assertEquals(null, pushBody(label, PushMessage.Pane(PaneEventKind.Done, "lead", ws)))
        assertEquals(null, pushBody(label, PushMessage.Reply("lead", ws)))
        assertEquals(null, pushBody(label, PushMessage.Confirm("computer-1")))
        assertEquals("label-${R.string.pane_state_delivered}", pushBody(label, PushMessage.Dispatch("lead", ws, DispatchState.Delivered)))
        assertEquals(null, pushBody(label, PushMessage.Dispatch("lead", ws, null)))
    }

    @Test
    fun titleNamesThePaneOrOnlyTheKind() {
        val str: (Int, String?) -> String = { id, pane -> if (pane == null) "s$id" else "s$id($pane)" }
        val ws = "secret-client-project"
        assertEquals("s${R.string.notifications_approval}(lead)", pushTitle(str, PushMessage.Pane(PaneEventKind.Approval, "lead", ws)))
        assertEquals("s${R.string.push_reply}(lead)", pushTitle(str, PushMessage.Reply("lead", ws)))
        assertEquals("lead", pushTitle(str, PushMessage.Dispatch("lead", ws, DispatchState.Delivered)))
        // No pane name: the kind alone, never the workspace (the relay's own title may fall back to it).
        assertEquals("s${R.string.panes_needsApproval}", pushTitle(str, PushMessage.Pane(PaneEventKind.Approval, "", ws)))
        assertEquals("s${R.string.panes_hasQuestion}", pushTitle(str, PushMessage.Pane(PaneEventKind.Question, "", ws)))
        assertEquals("s${R.string.settings_local_notify_finished}", pushTitle(str, PushMessage.Pane(PaneEventKind.Done, "", ws)))
        assertEquals("s${R.string.pane_sentTitle}", pushTitle(str, PushMessage.Reply("", ws)))
        assertEquals("s${R.string.app_name}", pushTitle(str, PushMessage.Dispatch("", ws, null)))
        val data = mapOf("kind" to "awaiting", "awaitingKind" to "approval", "deviceId" to "c1", "workspace" to ws, "paneName" to "")
        val m = pushMessage(data)!!
        assertFalse(pushTitle(str, m).contains(ws))
        assertEquals(null, pushBody({ "x" }, m))
    }
}
