package dev.navide.mobile.settings

import dev.navide.mobile.connection.millis
import dev.navide.mobile.model.ConfirmWording
import dev.navide.mobile.model.confirmWordingDigestText
import dev.navide.mobile.model.WarningTone
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.intOrNull

/** One `{value, label}` choice; [hex] only for colors. */
data class SettingOption(val value: String, val label: String, val hex: String? = null)

/** [destructive]: shown in the error colour; the computer sends it only when true. */
data class RowAction(val actionId: String, val label: String, val confirmText: String? = null, val destructive: Boolean = false)

data class SettingRow(
    val rowId: String,
    val label: String,
    val detail: String?,
    val values: Map<String, JsonElement>,
    val actions: List<RowAction>,
)

/** A recent file the share feature allows, offered by `share.create`. */
data class ShareChoice(val value: String, val label: String, val kind: String, val modifiedAt: Long?)

/** An item of a section, as the computer worded it. Fields not used by [type] stay empty. */
data class SettingItem(
    val id: String,
    val label: String,
    val help: String?,
    val type: String,
    val value: JsonElement,
    val writable: Boolean,
    val tier: String,
    val options: List<SettingOption> = emptyList(),
    val min: Int? = null,
    val max: Int? = null,
    val unit: String? = null,
    val nullable: Boolean = false,
    val words: List<SettingOption> = emptyList(),
    val maxLength: Int? = null,
    val confirmText: String? = null,
    val actionId: String? = null,
    val rows: List<SettingRow> = emptyList(),
    val reorder: Boolean = false,
    val fields: List<SettingItem> = emptyList(),
    val choices: List<ShareChoice> = emptyList(),
    /** An action shown in the error colour (absent on the wire means false). */
    val destructive: Boolean = false,
) {
    /** Tier c and anything not writable is shown greyed and never sent. */
    val editable: Boolean get() = writable && tier != "c" && type != "state"
}

/** A JSON true or false, which a read-only `state` item shows as On or Off; null for any other value. */
fun stateBool(value: JsonElement): Boolean? = (value as? JsonPrimitive)?.takeIf { !it.isString }?.booleanOrNull

data class SettingGroup(val id: String, val label: String, val items: List<SettingItem>)

data class SettingSection(val id: String, val label: String, val groups: List<SettingGroup>)

/** One item of a values or changed body. */
data class ValueUpdate(val id: String, val value: JsonElement, val writable: Boolean?, val rows: List<SettingRow>?)

data class CatalogBody(val rev: Long, val sections: List<SettingSection>)

data class ValuesBody(val rev: Long, val items: List<ValueUpdate>)

private fun JsonObject.s(k: String): String? = (this[k] as? JsonPrimitive)?.takeIf { it.isString }?.content
private fun JsonObject.b(k: String): Boolean? = (this[k] as? JsonPrimitive)?.takeIf { !it.isString }?.booleanOrNull
private fun JsonObject.i(k: String): Int? = (this[k] as? JsonPrimitive)?.takeIf { !it.isString }?.intOrNull
private fun JsonObject.objs(k: String): List<JsonObject> = (this[k] as? JsonArray).orEmpty().mapNotNull { it as? JsonObject }

private fun parseOptions(list: List<JsonObject>): List<SettingOption> = list.mapNotNull { o ->
    val value = o.s("value") ?: return@mapNotNull null
    SettingOption(value, o.s("label") ?: value, o.s("hex"))
}

private fun parseRow(o: JsonObject): SettingRow? {
    val rowId = o.s("rowId") ?: return null
    return SettingRow(
        rowId = rowId,
        label = o.s("label") ?: rowId,
        detail = o.s("detail"),
        values = (o["values"] as? JsonObject).orEmpty(),
        actions = o.objs("actions").mapNotNull { a ->
            val actionId = a.s("actionId") ?: return@mapNotNull null
            RowAction(actionId, a.s("label") ?: return@mapNotNull null, a.s("confirmText"), a.b("destructive") == true)
        },
    )
}

private fun parseRows(raw: JsonElement?): List<SettingRow>? = (raw as? JsonArray)?.mapNotNull { (it as? JsonObject)?.let(::parseRow) }

fun parseItem(o: JsonObject): SettingItem? {
    val id = o.s("id") ?: return null
    val type = o.s("type") ?: return null
    return SettingItem(
        id = id,
        label = o.s("label") ?: return null,
        help = o.s("help"),
        type = type,
        value = o["value"] ?: JsonNull,
        writable = o.b("writable") ?: false,
        tier = o.s("tier") ?: "c",
        options = parseOptions(o.objs("options")),
        min = o.i("min"),
        max = o.i("max"),
        unit = o.s("unit"),
        nullable = o.b("nullable") ?: false,
        words = parseOptions(o.objs("words")),
        maxLength = o.i("maxLength"),
        confirmText = o.s("confirmText"),
        actionId = o.s("actionId"),
        rows = parseRows(o["rows"]).orEmpty(),
        reorder = o.b("reorder") ?: false,
        fields = o.objs("fields").mapNotNull(::parseItem),
        choices = o.objs("choices").mapNotNull { c ->
            val value = c.s("value") ?: return@mapNotNull null
            ShareChoice(value, c.s("label") ?: value, c.s("kind").orEmpty(), c["modifiedAt"].millis())
        },
        destructive = o.b("destructive") == true,
    )
}

private fun parseObject(body: String): JsonObject? = try {
    Json.parseToJsonElement(body) as? JsonObject
} catch (_: Exception) {
    null
}

/** `{rev, sections}` of a verified catalog body, or null. */
fun parseCatalogBody(body: String): CatalogBody? {
    val o = parseObject(body) ?: return null
    val rev = o["rev"].millis() ?: return null
    val sections = (o["sections"] as? JsonArray ?: return null).mapNotNull { raw ->
        val s = raw as? JsonObject ?: return@mapNotNull null
        SettingSection(
            id = s.s("id") ?: return@mapNotNull null,
            label = s.s("label") ?: return@mapNotNull null,
            groups = s.objs("groups").mapNotNull { g ->
                SettingGroup(
                    id = g.s("id") ?: return@mapNotNull null,
                    label = g.s("label") ?: return@mapNotNull null,
                    items = g.objs("items").mapNotNull(::parseItem),
                )
            },
        )
    }
    return CatalogBody(rev, sections)
}

/** `{rev, items}` of a verified values or changed body, or null. */
fun parseValuesBody(body: String): ValuesBody? {
    val o = parseObject(body) ?: return null
    val rev = o["rev"].millis() ?: return null
    val items = (o["items"] as? JsonArray ?: return null).mapNotNull { raw ->
        val v = raw as? JsonObject ?: return@mapNotNull null
        ValueUpdate(v.s("id") ?: return@mapNotNull null, v["value"] ?: JsonNull, v.b("writable"), parseRows(v["rows"]))
    }
    return ValuesBody(rev, items)
}

private fun List<SettingSection>.mapItems(f: (SettingItem) -> SettingItem): List<SettingSection> =
    map { s -> s.copy(groups = s.groups.map { g -> g.copy(items = g.items.map(f)) }) }

/** Values and changed frames update the matching items in place. */
fun applyUpdates(sections: List<SettingSection>, updates: List<ValueUpdate>): List<SettingSection> {
    if (updates.isEmpty()) return sections
    val byId = updates.associateBy { it.id }
    return sections.mapItems { item ->
        val u = byId[item.id] ?: return@mapItems item
        item.copy(value = u.value, writable = u.writable ?: item.writable, rows = u.rows ?: item.rows)
    }
}

/**
 * The value now in force after a set: an item's own value, a field of one
 * row (`"<listId>.<fieldId>"` with its rowId), or a list's row order.
 */
fun applySet(sections: List<SettingSection>, id: String, rowId: String, value: JsonElement): List<SettingSection> =
    sections.mapItems { item ->
        when {
            item.id == id && rowId.isEmpty() && item.type == "list" -> {
                val order = (value as? JsonArray)?.mapNotNull { (it as? JsonPrimitive)?.content } ?: return@mapItems item
                val byRow = item.rows.associateBy { it.rowId }
                item.copy(rows = order.mapNotNull { byRow[it] } + item.rows.filter { it.rowId !in order })
            }
            item.id == id && rowId.isEmpty() -> item.copy(value = value)
            item.type == "list" && rowId.isNotEmpty() && id.startsWith(item.id + ".") -> {
                val field = id.removePrefix(item.id + ".")
                item.copy(rows = item.rows.map { r -> if (r.rowId == rowId) r.copy(values = r.values + (field to value)) else r })
            }
            else -> item
        }
    }

/** A card the computer sends when a change needs the user's yes; [digest] binds the answer to what was shown. */
data class ConfirmCard(
    val deviceId: String,
    val confirmId: String,
    val title: String,
    val body: String,
    val items: List<ConfirmItem>,
    val expiresAt: Long,
    /** The user may untick items before approving (a change card with more than one item). */
    val selectable: Boolean = false,
    /** Approving runs a destructive action: Approve is shown in the error colour. In [digest] only with [wording]. */
    val destructive: Boolean = false,
    /** Only the computer answers it: shown as a notice with no Approve or Decline. Display only, not in [digest]. */
    val noticeOnly: Boolean = false,
    /** The computer's wording: warning box, button text and the asking pane. In [digest] when it has any. */
    val wording: ConfirmWording = ConfirmWording(),
) {
    val digest: String get() = confirmDigest(title, body, items, expiresAt, confirmWordingDigestText(wording, destructive))
}

/**
 * The Approve button text with [ticked] items ticked: the computer's template
 * with `{n}` filled in, else its fixed text, else [default].
 */
fun ConfirmCard.approveText(ticked: Int, default: String): String =
    wording.approveLabelTemplate?.takeIf { it.isNotBlank() }?.replace("{n}", ticked.toString())
        ?: wording.approveLabel?.takeIf { it.isNotBlank() } ?: default

/** The Reject button text: the computer's when it sent one, else [default]. */
fun ConfirmCard.rejectText(default: String): String = wording.rejectLabel?.takeIf { it.isNotBlank() } ?: default

/** A card with the computer's wording (scheme B) keeps a neutral frame; an older card keeps the attention frame. */
val ConfirmCard.neutralFrame: Boolean get() = wording.present

/** Approve is red for a destructive card, unless the computer marks its warning as less than danger. */
val ConfirmCard.redApprove: Boolean get() = destructive && wording.warning.let { it == null || it.tone == WarningTone.Danger }

/**
 * What `selected` carries when [this] card is approved with [ticked] items:
 * null for a plain answer (not selectable, or every item ticked), otherwise
 * the ticked ids in card order. Empty means there is nothing to approve.
 */
fun ConfirmCard.selection(ticked: Set<String>): List<String>? {
    if (!selectable) return null
    val ids = items.map { it.id }.filter { it in ticked }
    return if (ids.size == items.size) null else ids
}
