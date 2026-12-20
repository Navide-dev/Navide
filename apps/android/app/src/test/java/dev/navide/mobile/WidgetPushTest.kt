package dev.navide.mobile

import dev.navide.mobile.widgets.NoWidgetPush
import dev.navide.mobile.widgets.WidgetPushHandler
import dev.navide.mobile.widgets.WidgetPushRegistration
import dev.navide.mobile.widgets.WidgetPushTransport
import dev.navide.mobile.widgets.widgetPushRegisterFrame
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** A push transport made up for the test: its token and new tokens on demand. */
private class FakePush(var current: String?) : WidgetPushTransport {
    val listeners = mutableListOf<(String) -> Unit>()
    override suspend fun token() = current
    override fun onNewToken(listener: (String) -> Unit): () -> Unit {
        listeners += listener
        return { listeners -= listener }
    }
}

class WidgetPushTest {
    @Test
    fun aWidgetPushSyncsAndRedrawsAndNothingElseDoes() = runBlocking {
        var refreshed = 0
        var synced = 0
        val handler = WidgetPushHandler({ refreshed++ }, { synced++ })
        assertTrue(handler.onDataMessage(mapOf("kind" to "widgets")))
        assertEquals(1, refreshed)
        assertEquals(1, synced)
        for (other in listOf(mapOf("kind" to "awaiting", "paneName" to "x"), mapOf("kind" to "confirm"), emptyMap())) {
            assertFalse(handler.onDataMessage(other))
        }
        assertEquals(1, refreshed)
        assertEquals(1, synced)
    }

    @Test
    fun theTokenIsRegisteredNowAndWhenItChanges() = runBlocking {
        val push = FakePush("token-made-up-1")
        val sent = mutableListOf<JsonObject>()
        val registration = WidgetPushRegistration(push, { "zh-TW" }, sent::add)
        registration.start()
        assertEquals(1, sent.size)
        assertEquals("mobile.push.register", sent[0]["type"]!!.jsonPrimitive.content)
        assertEquals("android", sent[0]["platform"]!!.jsonPrimitive.content)
        assertEquals("token-made-up-1", sent[0]["pushToken"]!!.jsonPrimitive.content)
        // One FCM token serves both kinds of push on Android: no iOS WidgetKit token.
        assertNull(sent[0]["widgetPushToken"])
        assertNull(sent[0]["token"])
        assertEquals("zh-TW", sent[0]["locale"]!!.jsonPrimitive.content)
        push.listeners.toList().forEach { it("token-made-up-2") }
        assertEquals("token-made-up-2", sent[1]["pushToken"]!!.jsonPrimitive.content)
        registration.stop()
        assertTrue(push.listeners.isEmpty())
    }

    @Test
    fun withoutPushNothingIsRegistered() = runBlocking {
        val sent = mutableListOf<JsonObject>()
        WidgetPushRegistration(NoWidgetPush, { "en-US" }, sent::add).start()
        assertTrue(sent.isEmpty())
        assertNull(widgetPushRegisterFrame("", "en-US"))
    }
}
