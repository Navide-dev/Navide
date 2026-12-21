package dev.navide.mobile.settings

import dev.navide.mobile.connection.ConfirmAnswerRequest
import dev.navide.mobile.connection.SettingsActionRequest
import dev.navide.mobile.connection.SettingsLink
import dev.navide.mobile.connection.SettingsSetRequest
import dev.navide.mobile.connection.TransportEvent
import dev.navide.mobile.crypto.newNonce
import dev.navide.mobile.crypto.toBase64Url
import dev.navide.mobile.identity.Credential
import dev.navide.mobile.identity.credentialFor
import dev.navide.mobile.identity.PhoneKeys
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/** Why a change did not go through, as the user is told. */
enum class ResultReason {
    ReadOnly, Unknown, InvalidValue, Blocked, NoWindow, Stale, Replay, BadSignature, Failed,
    DesktopOffline, RateLimited, Offline,

    /** Card outcomes and answers that changed nothing. */
    Declined, Expired, Gone, Changed,

    /** This phone has no key to sign with right now (it could not be saved): nothing was sent. */
    E2eUnavailable,
}

/** Maps a `reason` or error `code` from the computer or the relay to what the user is told. */
fun resultReason(code: String?): ResultReason = when (code) {
    "read_only" -> ResultReason.ReadOnly
    "unknown" -> ResultReason.Unknown
    "invalid_value" -> ResultReason.InvalidValue
    "blocked" -> ResultReason.Blocked
    "no_window" -> ResultReason.NoWindow
    "stale" -> ResultReason.Stale
    "replay" -> ResultReason.Replay
    "bad_signature" -> ResultReason.BadSignature
    "desktop_offline" -> ResultReason.DesktopOffline
    "rate_limited" -> ResultReason.RateLimited
    "offline" -> ResultReason.Offline
    "changed" -> ResultReason.Changed
    else -> ResultReason.Failed
}

/** The short line under a row or card. */
sealed interface RowNote {
    data object Sending : RowNote
    data class Refused(val reason: ResultReason) : RowNote

    /** A line the computer already worded (an action's `message`). */
    data class Message(val text: String) : RowNote
}

/** What the phone shows for one computer. [sections] is null until a verified catalog arrived. */
data class ComputerSettings(
    val sections: List<SettingSection>? = null,
    val loading: Boolean = false,
    /** The last catalog asked for failed its checks. */
    val unverified: Boolean = false,
    /** By [noteKey]: the line under an item or a list row. */
    val notes: Map<String, RowNote> = emptyMap(),
    /** A share link that passed every check, ready to copy. */
    val shareLink: String? = null,
)

/** What is shown in place of a computer's settings before a verified catalog arrived. */
enum class SettingsStandIn { Loading, Offline, Unverified }

/** Null once [ComputerSettings.sections] can be shown. */
fun ComputerSettings.standIn(): SettingsStandIn? = when {
    sections != null -> null
    loading -> SettingsStandIn.Loading
    unverified -> SettingsStandIn.Unverified
    else -> SettingsStandIn.Offline
}

data class SettingsState(
    val computers: Map<String, ComputerSettings> = emptyMap(),
    val cards: List<ConfirmCard> = emptyList(),
    /** By confirmId: the [noteKey] of the row the card belongs under. */
    val cardOrigin: Map<String, String> = emptyMap(),
    /** By confirmId: the line under a card while its answer is on its way or was refused. */
    val cardNotes: Map<String, RowNote> = emptyMap(),
)

/** Cards still waiting for an answer at [now]: the count on the Settings tab. */
fun SettingsState.waitingCards(now: Long): Int = cards.count { it.expiresAt > now }

/** Where a note is shown: an item (rowId "") or one row of a list. */
fun noteKey(id: String, rowId: String = ""): String = "$id\u0000$rowId"

private class PendingOp(val deviceId: String, val noteKey: String, val id: String, val rowId: String, val value: JsonElement?)

private class ShareRequest(val deviceId: String, val reqId: String, val reply: ReplyKeyPair) {
    var confirmId: String? = null
    var expiresAt: Long? = null
}

/**
 * The phone's side of Settings (v2): which views to trust, what was sent and
 * what came back. Runs on one thread. [requireSignature] is false only for
 * the demo computer, which is local and sends unsigned views.
 */
class SettingsController(
    private val link: SettingsLink,
    private val requireSignature: Boolean,
    private val onState: (SettingsState) -> Unit,
    private val newReqId: () -> String = ::newNonce,
) {
    var state = SettingsState()
        private set

    /** Each connected credential, by phoneId: a computer's views are checked with the phoneId of the credential it belongs to. */
    private val credentials = LinkedHashMap<String, Credential>()

    private fun owner(deviceId: String): Credential? = credentialFor(credentials.values, deviceId)

    /** reqId → deviceId of a catalog or values request still open. */
    private val pendingViews = HashMap<String, String>()

    /** Highest rev taken from each computer. */
    private val revs = HashMap<String, Long>()
    private val pendingOps = HashMap<String, PendingOp>()
    private val shares = HashMap<String, ShareRequest>()

    /** reqId → confirmId of an answer on its way. */
    private val answering = HashMap<String, String>()

    private fun update(f: (SettingsState) -> SettingsState) {
        state = f(state)
        onState(state)
    }

    private fun computer(deviceId: String, f: (ComputerSettings) -> ComputerSettings) =
        update { it.copy(computers = it.computers + (deviceId to f(it.computers[deviceId] ?: ComputerSettings()))) }

    private fun note(deviceId: String, key: String, note: RowNote?) =
        computer(deviceId) { it.copy(notes = if (note == null) it.notes - key else it.notes + (key to note)) }

    /** [c]'s connection is up (again): read its computers' settings again. */
    fun refresh(c: Credential) {
        credentials[c.phoneId] = c
        for (d in c.desktops) {
            val reqId = newReqId()
            pendingViews[reqId] = d.deviceId
            computer(d.deviceId) { it.copy(loading = true, unverified = false) }
            link.settingsList(reqId, d.deviceId)
        }
    }

    /**
     * A connection dropped: open requests to its computers ([deviceIds]; null
     * for every computer) will not be answered. Open cards are sent again after
     * reconnecting.
     */
    fun offline(deviceIds: Set<String>? = null) {
        val hit = { id: String -> deviceIds == null || id in deviceIds }
        val gone = state.cards.filter { hit(it.deviceId) }.map { it.confirmId }.toSet()
        pendingViews.values.removeAll(hit)
        pendingOps.values.removeAll { hit(it.deviceId) }
        if (deviceIds == null) answering.clear() else answering.values.removeAll { it in gone }
        shares.values.removeAll { it.confirmId == null && hit(it.deviceId) }
        update { s ->
            s.copy(
                computers = s.computers.mapValues { (id, v) -> if (hit(id)) v.copy(loading = false, notes = v.notes.filterValues { it != RowNote.Sending }) else v },
                cards = s.cards.filterNot { it.confirmId in gone },
                cardNotes = if (deviceIds == null) emptyMap() else s.cardNotes - gone,
            )
        }
    }

    /** The credential [c] has ended: its computers' settings and cards go. */
    fun forget(c: Credential) {
        credentials.remove(c.phoneId)
        val ids = c.desktops.map { it.deviceId }.toSet()
        offline(ids)
        shares.values.removeAll { it.deviceId in ids }
        ids.forEach(revs::remove)
        update { s -> s.copy(computers = s.computers - ids) }
    }

    fun clear() {
        credentials.clear()
        pendingViews.clear()
        revs.clear()
        pendingOps.clear()
        shares.clear()
        answering.clear()
        update { SettingsState() }
    }

    fun handle(e: TransportEvent): Boolean {
        when (e) {
            is TransportEvent.SettingsView -> onView(e)
            is TransportEvent.SettingsSetResult -> onSetResult(e)
            is TransportEvent.SettingsActionResult -> onActionResult(e)
            is TransportEvent.Confirm -> onCard(e.card)
            is TransportEvent.ConfirmCleared -> onCleared(e)
            is TransportEvent.ConfirmAnswerResult -> onAnswerResult(e)
            is TransportEvent.RequestError -> return onRequestError(e)
            else -> return false
        }
        return true
    }

    private fun onView(e: TransportEvent.SettingsView) {
        val c = owner(e.deviceId) ?: return
        val desktop = c.desktops.firstOrNull { it.deviceId == e.deviceId } ?: return
        val reqId = if (e.verb == SettingsViewVerb.Changed) "" else e.reqId
        if (requireSignature) {
            val sig = e.sig
            if (sig == null || !verifySettingsView(desktop.signingKey, SettingsViewFields(e.verb, e.deviceId, c.phoneId, reqId, e.body), sig)) {
                if (e.verb != SettingsViewVerb.Changed && pendingViews.remove(reqId) != null) {
                    computer(e.deviceId) { it.copy(loading = false, unverified = true) }
                }
                return
            }
        }
        when (e.verb) {
            SettingsViewVerb.Catalog -> {
                if (pendingViews[reqId] != e.deviceId) return
                pendingViews.remove(reqId)
                val catalog = parseCatalogBody(e.body)
                if (catalog == null) {
                    computer(e.deviceId) { it.copy(loading = false, unverified = true) }
                    return
                }
                revs[e.deviceId] = maxOf(revs[e.deviceId] ?: Long.MIN_VALUE, catalog.rev)
                computer(e.deviceId) { it.copy(sections = catalog.sections, loading = false) }
            }
            SettingsViewVerb.Values -> {
                if (pendingViews[reqId] != e.deviceId) return
                pendingViews.remove(reqId)
                val values = parseValuesBody(e.body) ?: return
                revs[e.deviceId] = maxOf(revs[e.deviceId] ?: Long.MIN_VALUE, values.rev)
                computer(e.deviceId) { it.copy(sections = it.sections?.let { s -> applyUpdates(s, values.items) }) }
            }
            SettingsViewVerb.Changed -> {
                val values = parseValuesBody(e.body) ?: return
                if (values.rev <= (revs[e.deviceId] ?: Long.MIN_VALUE)) return
                revs[e.deviceId] = values.rev
                computer(e.deviceId) { it.copy(sections = it.sections?.let { s -> applyUpdates(s, values.items) }) }
            }
        }
    }

    fun set(deviceId: String, id: String, rowId: String, valueJson: String, noteKey: String, keys: PhoneKeys) {
        val reqId = newReqId()
        val value = try {
            Json.parseToJsonElement(valueJson)
        } catch (_: Exception) {
            null
        }
        pendingOps[reqId] = PendingOp(deviceId, noteKey, id, rowId, value)
        note(deviceId, noteKey, RowNote.Sending)
        link.settingsSet(SettingsSetRequest(reqId, deviceId, id, rowId, valueJson), keys)
    }

    fun action(deviceId: String, actionId: String, rowId: String, noteKey: String, keys: PhoneKeys) {
        val reqId = newReqId()
        pendingOps[reqId] = PendingOp(deviceId, noteKey, actionId, rowId, null)
        note(deviceId, noteKey, RowNote.Sending)
        link.settingsAction(SettingsActionRequest(reqId, deviceId, actionId, rowId, "{}"), keys)
    }

    /** `share.create` for one of its choices, with a fresh key pair the link comes back sealed to. */
    fun createShare(deviceId: String, actionId: String, target: String, noteKey: String, keys: PhoneKeys) {
        val reqId = newReqId()
        val reply = ReplyKeyPair.generate()
        shares[reqId] = ShareRequest(deviceId, reqId, reply)
        pendingOps[reqId] = PendingOp(deviceId, noteKey, actionId, "", null)
        note(deviceId, noteKey, RowNote.Sending)
        computer(deviceId) { it.copy(shareLink = null) }
        val args = buildJsonObject {
            put("target", target)
            put("replyKey", toBase64Url(reply.publicKey))
        }.toString()
        link.settingsAction(SettingsActionRequest(reqId, deviceId, actionId, "", args), keys)
    }

    private fun waitForCard(op: PendingOp, confirmId: String?) {
        note(op.deviceId, op.noteKey, null)
        if (confirmId != null) update { it.copy(cardOrigin = it.cardOrigin + (confirmId to op.noteKey)) }
    }

    private fun onSetResult(e: TransportEvent.SettingsSetResult) {
        val op = pendingOps.remove(e.reqId) ?: return
        when (e.state) {
            "applied", "unchanged" -> {
                note(op.deviceId, op.noteKey, null)
                val value = e.value ?: op.value
                if (value != null) computer(op.deviceId) { it.copy(sections = it.sections?.let { s -> applySet(s, op.id, op.rowId, value) }) }
            }
            "needs_confirm" -> waitForCard(op, e.confirmId)
            else -> note(op.deviceId, op.noteKey, RowNote.Refused(resultReason(e.reason)))
        }
    }

    private fun onActionResult(e: TransportEvent.SettingsActionResult) {
        val op = pendingOps.remove(e.reqId) ?: return
        val share = shares[e.reqId]
        when (e.state) {
            "done", "started" -> {
                note(op.deviceId, op.noteKey, e.message?.takeIf { it.isNotBlank() }?.let { RowNote.Message(it) })
                if (share != null) {
                    shares.remove(e.reqId)
                    takeLink(share, e.sealed, e.demoUrl)
                }
            }
            "needs_confirm" -> {
                share?.confirmId = e.confirmId
                share?.expiresAt = state.cards.firstOrNull { it.confirmId == e.confirmId }?.expiresAt
                if (share != null && e.confirmId == null) shares.remove(e.reqId)
                waitForCard(op, e.confirmId)
            }
            else -> {
                shares.remove(e.reqId)
                note(op.deviceId, op.noteKey, RowNote.Refused(resultReason(e.reason)))
            }
        }
    }

    /** Keeps a link only once it is verified, opened and on the share site; the key pair is dropped either way. */
    private fun takeLink(share: ShareRequest, sealed: SealedShareUrl?, demoUrl: String?) {
        val c = owner(share.deviceId) ?: return
        val url = when {
            sealed != null -> {
                val key = c.desktops.firstOrNull { it.deviceId == share.deviceId }?.signingKey ?: return
                openShareUrl(sealed, share.reply, ShareUrlContext(share.reqId, c.phoneId, share.deviceId), key)
            }
            !requireSignature && demoUrl != null && isShareLink(demoUrl) -> demoUrl
            else -> null
        } ?: return
        computer(share.deviceId) { it.copy(shareLink = url) }
    }

    private fun onCard(card: ConfirmCard) {
        if (owner(card.deviceId) == null) return
        shares.values.filter { it.confirmId == card.confirmId }.forEach { it.expiresAt = card.expiresAt }
        // A card sent again (each reconnect) replaces itself where it is, never a second one.
        update { s ->
            val known = s.cards.any { it.confirmId == card.confirmId }
            s.copy(cards = if (known) s.cards.map { if (it.confirmId == card.confirmId) card else it } else s.cards + card)
        }
    }

    private fun dropCard(confirmId: String, outcome: ResultReason?) {
        val card = state.cards.firstOrNull { it.confirmId == confirmId }
        val origin = state.cardOrigin[confirmId]
        update { s -> s.copy(cards = s.cards.filterNot { it.confirmId == confirmId }, cardOrigin = s.cardOrigin - confirmId, cardNotes = s.cardNotes - confirmId) }
        if (card != null && origin != null && outcome != null) note(card.deviceId, origin, RowNote.Refused(outcome))
        if (outcome != null) shares.values.removeAll { it.confirmId == confirmId }
    }

    private fun onCleared(e: TransportEvent.ConfirmCleared) {
        if (state.cards.none { it.confirmId == e.confirmId && it.deviceId == e.deviceId }) return
        dropCard(
            e.confirmId,
            when (e.outcome) {
                "rejected" -> ResultReason.Declined
                "expired" -> ResultReason.Expired
                else -> null
            },
        )
    }

    /** A change or action under [noteKey] that could not go: this phone has no key to sign it with now. */
    fun keyUnavailable(deviceId: String, noteKey: String) = note(deviceId, noteKey, RowNote.Refused(ResultReason.E2eUnavailable))

    /** The same for an answer to [card]. */
    fun keyUnavailable(card: ConfirmCard) {
        if (card.noticeOnly) return
        update { it.copy(cardNotes = it.cardNotes + (card.confirmId to RowNote.Refused(ResultReason.E2eUnavailable))) }
    }

    /** [selected]: from [ConfirmCard.selection], only with an approval; null answers for every item. */
    fun answer(card: ConfirmCard, decision: ConfirmDecision, keys: PhoneKeys, selected: List<String>? = null) {
        if (card.noticeOnly) return // only the computer answers it
        update { it.copy(cardNotes = it.cardNotes + (card.confirmId to RowNote.Sending)) }
        val reqId = newReqId()
        answering[reqId] = card.confirmId
        val pick = selected?.takeIf { decision == ConfirmDecision.Approve && card.selectable }
        link.confirmAnswer(ConfirmAnswerRequest(reqId, card.deviceId, card.confirmId, decision, card.digest, pick), keys)
    }

    private fun onAnswerResult(e: TransportEvent.ConfirmAnswerResult) {
        answering.remove(e.reqId)
        when (e.state) {
            "approved" -> {
                val share = shares.values.firstOrNull { it.confirmId == e.confirmId }
                dropCard(e.confirmId, null)
                if (share != null) {
                    shares.remove(share.reqId)
                    takeLink(share, e.sealed, e.demoUrl)
                }
            }
            "rejected" -> dropCard(e.confirmId, ResultReason.Declined)
            "gone" -> dropCard(e.confirmId, ResultReason.Gone)
            else -> update { it.copy(cardNotes = it.cardNotes + (e.confirmId to RowNote.Refused(resultReason(e.reason)))) }
        }
    }

    private fun onRequestError(e: TransportEvent.RequestError): Boolean {
        pendingViews.remove(e.reqId)?.let { deviceId ->
            computer(deviceId) { it.copy(loading = false) }
            return true
        }
        pendingOps.remove(e.reqId)?.let { op ->
            shares.remove(e.reqId)
            note(op.deviceId, op.noteKey, RowNote.Refused(resultReason(e.code)))
            return true
        }
        val confirmId = answering.remove(e.reqId) ?: return false
        update { it.copy(cardNotes = it.cardNotes + (confirmId to RowNote.Refused(resultReason(e.code)))) }
        return true
    }

    /** Cards past their time are gone; a share request waiting on one drops its key. */
    fun expire(now: Long) {
        for (card in state.cards.filter { it.expiresAt <= now }) dropCard(card.confirmId, ResultReason.Expired)
        shares.values.removeAll { (it.expiresAt ?: Long.MAX_VALUE) <= now }
    }
}
