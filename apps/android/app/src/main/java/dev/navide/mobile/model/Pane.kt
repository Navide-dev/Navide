package dev.navide.mobile.model

import dev.navide.mobile.e2e.DesktopE2e
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/**
 * The pane summary a paired phone receives. These five fields are the whole
 * contract: the app must not depend on anything else a roster frame carries.
 */
enum class AwaitingKind(val wire: String) { Permission("permission"), Question("question") }

data class PaneSummary(
    /** The pane's name as shown in the desktop sidebar. */
    val name: String,
    /** Which CLI runs in the pane (e.g. "claude", "codex"). */
    val agentKey: String,
    /** The desktop's own status word for the pane. */
    val status: String,
    /** Set while the pane is waiting on the user. */
    val awaitingKind: AwaitingKind?,
    /** The workspace folder name (never the full path). */
    val workspace: String,
)

/** [navideVersion] is for display only; [mobileProtocol] decides whether the computer's Navide is too old. */
data class DesktopRoster(
    val deviceId: String,
    val deviceName: String,
    val panes: List<PaneSummary>,
    val navideVersion: String? = null,
    val mobileProtocol: Int? = null,
    /** The computer's published E2E key; checked against the pairing before it is used. */
    val e2e: DesktopE2e? = null,
)

/** How the app groups the desktop's many status words. */
enum class PaneState { Busy, Attention, Idle, Offline }

private val BUSY = setOf("running", "starting")
private val OFFLINE = setOf("disconnected", "exited", "stopped", "error")

fun paneState(pane: PaneSummary): PaneState = when {
    pane.awaitingKind != null || pane.status == "awaiting" -> PaneState.Attention
    pane.status in BUSY -> PaneState.Busy
    pane.status in OFFLINE -> PaneState.Offline
    else -> PaneState.Idle
}

/** Identity of a pane within one desktop. Panes carry no id on the wire. */
fun paneKey(deviceId: String, pane: PaneSummary): String = "$deviceId\u0000${pane.workspace}\u0000${pane.name}"

/** A JSON string value, or null for anything else (numbers, null, objects). */
fun JsonElement?.str(): String? = (this as? JsonPrimitive)?.takeIf { it.isString }?.content

/** Keeps exactly the five contract fields, dropping anything else. */
fun pickPaneSummary(raw: JsonElement?): PaneSummary? {
    val r = raw as? JsonObject ?: return null
    val name = r["name"].str() ?: return null
    val status = r["status"].str() ?: return null
    return PaneSummary(
        name = name,
        agentKey = r["agentKey"].str() ?: "",
        status = status,
        awaitingKind = AwaitingKind.entries.firstOrNull { it.wire == r["awaitingKind"].str() },
        workspace = r["workspace"].str() ?: "",
    )
}
