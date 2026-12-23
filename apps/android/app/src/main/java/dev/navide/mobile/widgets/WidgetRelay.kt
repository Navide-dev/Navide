package dev.navide.mobile.widgets

import kotlinx.serialization.json.JsonObject

// The connection the widget frames travel on (protocol.md "Agent widgets →
// Frames"): the phone's relay session (`mobile.hello` answered by
// `mobile.ready`), as the account the phone signed in to Navide Cloud with.

sealed interface WidgetRelayEvent {
    /**
     * The session is ready (`mobile.ready`), or it ended. [signedIn]: what
     * `mobile.ready` said of the `accountToken` in `mobile.hello`; null when
     * none was sent.
     */
    data class Connection(val connected: Boolean, val signedIn: Boolean? = null) : WidgetRelayEvent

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

/** No relay (the demo computer in a release build): never connects, sends nothing. */
object NoWidgetRelay : WidgetRelay {
    override val connected: Boolean = false

    override fun send(frame: JsonObject) = Unit

    override fun subscribe(listener: (WidgetRelayEvent) -> Unit): () -> Unit = {}
}
