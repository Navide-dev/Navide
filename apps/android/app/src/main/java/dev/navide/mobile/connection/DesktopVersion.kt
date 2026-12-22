package dev.navide.mobile.connection

import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.model.AnswerState
import dev.navide.mobile.model.DesktopRoster
import kotlinx.serialization.json.JsonElement

/**
 * The lowest `mobileProtocol` a computer needs for this app; also the value
 * this app was built for, sent in `mobile.hello`.
 */
const val MIN_MOBILE_PROTOCOL = 1

/** The desktop Navide that first shipped [MIN_MOBILE_PROTOCOL]; for the notice text only, never compared. */
const val MIN_DESKTOP_VERSION = "0.2.60"

/** A `mobileProtocol` value: an integer 1–1000; anything else counts as absent. */
fun JsonElement?.mobileProtocol(): Int? = millis()?.takeIf { it in 1L..1000L }?.toInt()

/** Missing or lower than [MIN_MOBILE_PROTOCOL]. A higher value is fine. */
fun protocolTooOld(mobileProtocol: Int?): Boolean = mobileProtocol == null || mobileProtocol < MIN_MOBILE_PROTOCOL

/** Every pane arrives as `disconnected` while the computer is offline. */
fun desktopOffline(d: DesktopRoster): Boolean = d.panes.isNotEmpty() && d.panes.all { it.status == "disconnected" }

/**
 * A computer in the roster whose Navide is too old. An offline one with no
 * `mobileProtocol` is only offline: the relay may not have seen it since it
 * learned the field, so it is decided when it next comes online.
 */
fun desktopTooOld(d: DesktopRoster): Boolean =
    if (d.mobileProtocol == null && desktopOffline(d)) false else protocolTooOld(d.mobileProtocol)

fun tooOldDesktops(roster: List<DesktopRoster>): Set<String> = roster.filter(::desktopTooOld).map { it.deviceId }.toSet()

/** The reason a frame held for a too-old computer is reported with. */
const val REASON_DESKTOP_TOO_OLD = "desktop_too_old"

/**
 * Holds what a computer whose Navide is too old cannot handle: work, prompt
 * answers, setting changes and actions (share links included) and card
 * answers. Desktops before 0.2.59 have no code for these frames, so they
 * would fail silently; each held request is answered at once as failed.
 * Everything else (viewing, status questions, unpairing) passes through.
 * Decided again on every roster.
 */
class VersionGate(private val inner: Transport) : Transport by inner {
    @Volatile
    var tooOld: Set<String> = emptySet()
        private set

    private val held = Emitter()

    // Subscribed before anyone else, so a roster is applied here before the app sees it.
    init {
        inner.subscribe { e -> if (e is TransportEvent.Roster) tooOld = tooOldDesktops(e.desktops) }
    }

    override fun subscribe(listener: (TransportEvent) -> Unit): () -> Unit {
        val a = inner.subscribe(listener)
        val b = held.subscribe(listener)
        return {
            a()
            b()
        }
    }

    override fun disconnect() {
        tooOld = emptySet()
        inner.disconnect()
    }

    override fun dispatch(request: DispatchRequest, keys: PhoneKeys) {
        if (request.deviceId in tooOld) {
            held.emit(TransportEvent.Dispatch(request.msgKey, DispatchState.Failed, REASON_DESKTOP_TOO_OLD))
        } else {
            inner.dispatch(request, keys)
        }
    }

    override fun answer(request: AnswerRequest, keys: PhoneKeys) {
        if (request.deviceId in tooOld) {
            held.emit(TransportEvent.Answer(request.promptId, AnswerState.Failed, REASON_DESKTOP_TOO_OLD))
        } else {
            inner.answer(request, keys)
        }
    }

    override fun settingsSet(request: SettingsSetRequest, keys: PhoneKeys) {
        if (request.deviceId in tooOld) held.emit(TransportEvent.RequestError(request.reqId, REASON_DESKTOP_TOO_OLD)) else inner.settingsSet(request, keys)
    }

    override fun settingsAction(request: SettingsActionRequest, keys: PhoneKeys) {
        if (request.deviceId in tooOld) held.emit(TransportEvent.RequestError(request.reqId, REASON_DESKTOP_TOO_OLD)) else inner.settingsAction(request, keys)
    }

    override fun confirmAnswer(request: ConfirmAnswerRequest, keys: PhoneKeys) {
        if (request.deviceId in tooOld) held.emit(TransportEvent.RequestError(request.reqId, REASON_DESKTOP_TOO_OLD)) else inner.confirmAnswer(request, keys)
    }
}
