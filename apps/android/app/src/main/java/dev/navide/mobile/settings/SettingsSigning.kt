package dev.navide.mobile.settings

import dev.navide.mobile.crypto.sha256hex
import dev.navide.mobile.crypto.utf8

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
fun confirmDigest(title: String, body: String, items: List<ConfirmItem>, expiresAt: Long): String =
    sha256hex("$title\n$body\n${items.joinToString("\n") { "${it.id}\t${it.label}" }}\n$expiresAt")

enum class ConfirmDecision(val wire: String) { Approve("approve"), Reject("reject") }

data class ConfirmAnswerFields(
    val confirmId: String,
    val phoneId: String,
    val deviceId: String,
    val decision: ConfirmDecision,
    val sentAt: Long,
    /** confirmDigest() of the card as the phone showed it. */
    val digest: String,
)

/** The exact bytes the phone signs for `mobile.confirm.answer`. */
fun confirmAnswerMessage(f: ConfirmAnswerFields): ByteArray = utf8(
    listOf(
        "navide/mobile-confirm/v1",
        f.confirmId,
        f.phoneId,
        f.deviceId,
        f.decision.wire,
        f.sentAt.toString(),
        f.digest,
    ).joinToString("\n"),
)
