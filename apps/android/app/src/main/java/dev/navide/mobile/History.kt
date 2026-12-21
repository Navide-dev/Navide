package dev.navide.mobile

import dev.navide.mobile.connection.DispatchState
import dev.navide.mobile.connection.DispatchStatus
import dev.navide.mobile.connection.MAX_STATUS_KEYS
import dev.navide.mobile.model.PaneReply
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

/** What this phone keeps of its conversations between launches, newest first. */
@Serializable
data class History(val sent: List<SentMessage> = emptyList(), val replies: List<PaneReply> = emptyList())

private val json = Json { ignoreUnknownKeys = true }

fun encodeHistory(history: History): String = json.encodeToString(history)

/** Unreadable data restores nothing. */
fun decodeHistory(raw: String?): History {
    if (raw == null) return History()
    return try {
        json.decodeFromString<History>(raw)
    } catch (_: Exception) {
        History()
    }
}

/** The computer a sent message went to (the first part of its pane key). */
fun SentMessage.deviceId(): String = paneKey.substringBefore('\u0000')

/** Messages still sending or not known to have arrived, as (deviceId, msgKeys) requests of at most [MAX_STATUS_KEYS]. */
fun statusRequests(sent: List<SentMessage>): List<Pair<String, List<String>>> =
    sent.filter { it.state == DispatchState.Pending || it.state == DispatchState.Unknown }.groupBy { it.deviceId() }
        .flatMap { (deviceId, list) -> list.map { it.msgKey }.chunked(MAX_STATUS_KEYS).map { deviceId to it } }

/** Each message takes the state its computer reported. */
fun applyStatuses(sent: List<SentMessage>, items: List<DispatchStatus>): List<SentMessage> {
    val byKey = items.associateBy { it.msgKey }
    return sent.map { m -> byKey[m.msgKey]?.let { m.copy(state = it.state, reason = it.reason) } ?: m }
}

/** The computer could not be asked: these messages may or may not have arrived. */
fun markUnknown(sent: List<SentMessage>, msgKeys: Collection<String>): List<SentMessage> =
    sent.map { if (it.msgKey in msgKeys && it.state == DispatchState.Pending) it.copy(state = DispatchState.Unknown, reason = null) else it }
