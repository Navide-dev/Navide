package dev.navide.mobile.settings

import dev.navide.mobile.crypto.sha256hex
import dev.navide.mobile.crypto.utf8
import dev.navide.mobile.identity.verify

data class SettingsSetFields(
    val reqId: String,
    val phoneId: String,
    val deviceId: String,
    /** Item id, `"<listId>.<fieldId>"` for a row field, or the list id to reorder. */
    val id: String,
    /** `""` outside a list and for a reorder. */
    val rowId: String,
    val sentAt: Long,
    /** The new value as JSON text, exactly as sent in the frame. */
    val valueJson: String,
)

/** The exact bytes the phone signs for `mobile.settings.set`. */
fun settingsSetMessage(f: SettingsSetFields): ByteArray = utf8(
    listOf(
        "navide/mobile-settings-set/v1",
        f.reqId,
        f.phoneId,
        f.deviceId,
        f.id,
        f.rowId,
        f.sentAt.toString(),
        sha256hex(f.valueJson),
    ).joinToString("\n"),
)

data class SettingsActionFields(
    val reqId: String,
    val phoneId: String,
    val deviceId: String,
    val actionId: String,
    /** `""` unless the action belongs to a list row. */
    val rowId: String,
    val sentAt: Long,
    /** `"{}"` unless the action says otherwise. */
    val argsJson: String = "{}",
)

/** The exact bytes the phone signs for `mobile.settings.action`. */
fun settingsActionMessage(f: SettingsActionFields): ByteArray = utf8(
    listOf(
        "navide/mobile-settings-action/v1",
        f.reqId,
        f.phoneId,
        f.deviceId,
        f.actionId,
        f.rowId,
        f.sentAt.toString(),
        sha256hex(f.argsJson),
    ).joinToString("\n"),
)

data class ConfirmItem(val id: String, val label: String)

/** Binds an answer to the card the phone displayed; the desktop rebuilds it from the card it sent. */
/** [wording]: the card's canonical wording text (confirmWordingDigestText), appended after a "\n" only when the card has any. */
fun confirmDigest(title: String, body: String, items: List<ConfirmItem>, expiresAt: Long, wording: String? = null): String =
    sha256hex("$title\n$body\n${items.joinToString("\n") { "${it.id}\t${it.label}" }}\n$expiresAt" + if (wording == null) "" else "\n$wording")

enum class ConfirmDecision(val wire: String) { Approve("approve"), Reject("reject") }

data class ConfirmAnswerFields(
    val confirmId: String,
    val phoneId: String,
    val deviceId: String,
    val decision: ConfirmDecision,
    val sentAt: Long,
    /** confirmDigest() of the card as the phone showed it. */
    val digest: String,
    /** A `selectable` card's ticked item ids, in the order sent; only with approve. Null: every item. */
    val selected: List<String>? = null,
)

/** The exact bytes the phone signs for `mobile.confirm.answer` (v2 when it names the ticked items). */
fun confirmAnswerMessage(f: ConfirmAnswerFields): ByteArray {
    val head = listOf(f.confirmId, f.phoneId, f.deviceId, f.decision.wire, f.sentAt.toString(), f.digest)
    val parts = if (f.selected == null) listOf("navide/mobile-confirm/v1") + head
    else listOf("navide/mobile-confirm/v2") + head + f.selected.joinToString(",")
    return utf8(parts.joinToString("\n"))
}

enum class SettingsViewVerb(val wire: String) {
    Catalog("mobile.settings.catalog"),
    Values("mobile.settings.values"),
    Changed("mobile.settings.changed"),
}

data class SettingsViewFields(
    val verb: SettingsViewVerb,
    val deviceId: String,
    /** The receiving phone's own id: a view signed for another phone fails. */
    val phoneId: String,
    /** The phone's own `reqId`; `""` for `mobile.settings.changed`. */
    val reqId: String,
    /** The frame's `body`, exactly as received. */
    val body: String,
)

/** The exact bytes the computer signs over a settings view it sends. */
fun settingsViewMessage(f: SettingsViewFields): ByteArray = utf8(
    listOf("navide/mobile-settings-view/v1", f.verb.wire, f.deviceId, f.phoneId, f.reqId, sha256hex(f.body)).joinToString("\n"),
)

/**
 * Checks a settings view against the computer key the phone pinned when it
 * paired (never a key sent later). Parse `body` only after this returns true.
 */
fun verifySettingsView(computerKey: String, f: SettingsViewFields, sig: String): Boolean =
    verify(computerKey, settingsViewMessage(f), sig)
