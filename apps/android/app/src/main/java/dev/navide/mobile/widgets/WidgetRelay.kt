package dev.navide.mobile.widgets

import kotlinx.serialization.json.JsonObject

// The connection the widget frames travel on (protocol.md "Agent widgets →
// Frames"): the phone's relay session (`mobile.hello` answered by
// `mobile.ready`), as the account the phone signed in to Navide Cloud with.

sealed interface WidgetRelayEvent {
    /** The session is ready (`mobile.ready`), or it ended. */
    data class Connection(val connected: Boolean) : WidgetRelayEvent

    /** A frame from the relay. */
    data class Frame(val frame: JsonObject) : WidgetRelayEvent
}

/** Sends the phone's widget frames and hands over the relay's. */
interface WidgetRelay {
    val connected: Boolean

    /** Sends [frame]; dropped while not connected (the sync sends again on the next connection). */
    fun send(frame: JsonObject)

    /** Calls [listener] with every event; returns how to stop listening. */
    fun subscribe(listener: (WidgetRelayEvent) -> Unit): () -> Unit
}

/**
 * The relay's real connection, still to be finished: until the relay serves
 * widget frames it never connects and sends nothing.
 */
class ServerWidgetRelay : WidgetRelay {
    override val connected: Boolean = false

    override fun send(frame: JsonObject) = Unit

    override fun subscribe(listener: (WidgetRelayEvent) -> Unit): () -> Unit = {}
}
