package dev.navide.mobile.connection

import dev.navide.mobile.crypto.newNonce
import dev.navide.mobile.dispatch.AnswerFields
import dev.navide.mobile.dispatch.DispatchFields
import dev.navide.mobile.dispatch.DispatchMode
import dev.navide.mobile.dispatch.PromptOption
import dev.navide.mobile.dispatch.answerMessage
import dev.navide.mobile.dispatch.dispatchMessage
import dev.navide.mobile.identity.Credential
import dev.navide.mobile.identity.PairedDesktop
import dev.navide.mobile.identity.PhoneKeys
import dev.navide.mobile.model.AnswerState
import dev.navide.mobile.model.AwaitingKind
import dev.navide.mobile.model.DesktopRoster
import dev.navide.mobile.model.PaneReply
import dev.navide.mobile.model.PaneSummary
import dev.navide.mobile.model.Prompt
import dev.navide.mobile.model.parseConfirmWording
import dev.navide.mobile.model.parsePrompt
import dev.navide.mobile.pairing.PairOffer
import dev.navide.mobile.pairing.pairingCode
import dev.navide.mobile.model.str
import dev.navide.mobile.settings.ConfirmAnswerFields
import dev.navide.mobile.settings.ConfirmCard
import dev.navide.mobile.settings.ConfirmDecision
import dev.navide.mobile.settings.ConfirmItem
import dev.navide.mobile.settings.SettingsActionFields
import dev.navide.mobile.settings.SettingsSetFields
import dev.navide.mobile.settings.SettingsViewVerb
import dev.navide.mobile.settings.confirmAnswerMessage
import dev.navide.mobile.unpair.PendingUnpair
import dev.navide.mobile.unpair.UnpairOutcome
import dev.navide.mobile.settings.settingsActionMessage
import dev.navide.mobile.settings.settingsSetMessage
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/**
 * A stand-in server for the demo computer: no network, fictional names.
 * Pairing is approved a few seconds after the code is shown, and pane states
 * rotate so the overview and the in-app notifications have something to show.
 *
 * Offer codes "rate-limited", "expired", "desktop-offline", "timed-out" and
 * "rejected" exercise the error screens.
 */
val MOCK_OFFER = PairOffer(desktopId = "mock-desktop", desktopKey = "A".repeat(43), desktopNonce = "mock-nonce", code = "mock")

private const val DEMO_COMPUTER = "Studio Mac"
private const val MOCK_PHONE = "mock-phone"

private fun JsonObject.str(key: String): String? = this[key].str()

private fun pane(name: String, agent: String, status: String, kind: AwaitingKind?, workspace: String) =
    PaneSummary(name, agent, status, kind, workspace)

/** The two panes that always wait on the user: a multi-select question and one answered with raw keys. */
private val WAITING_EXTRAS = listOf(
    pane("Release notes", "claude", "awaiting", AwaitingKind.Question, "demo-site"),
    pane("Migrations", "gemini", "awaiting", AwaitingKind.Question, "demo-site"),
)

private val SCRIPT: List<List<PaneSummary>> = listOf(
    listOf(
        pane("API tests", "codex", "idle", null, "sample-app"),
        pane("Refactor", "claude", "running", null, "demo-site"),
    ) + WAITING_EXTRAS,
    listOf(
        pane("API tests", "codex", "running", null, "sample-app"),
        pane("Refactor", "claude", "awaiting", AwaitingKind.Permission, "demo-site"),
    ) + WAITING_EXTRAS,
    listOf(
        pane("API tests", "codex", "awaiting", AwaitingKind.Question, "sample-app"),
        pane("Refactor", "claude", "running", null, "demo-site"),
    ) + WAITING_EXTRAS,
)

/** Steps (6 s each) per "Docs writer finished" cycle, so its banner shows about every 48 s. */
private const val DOCS_CYCLE = 8

/** The demo panes at one step of the script. Docs writer works most of the time and finishes once a cycle. */
private fun scriptAt(step: Int): List<PaneSummary> {
    val docs = pane("Docs writer", "claude", if (step % DOCS_CYCLE == DOCS_CYCLE - 1) "idle" else "running", null, "sample-app")
    return listOf(docs) + SCRIPT[step % SCRIPT.size]
}

private class PromptTemplate(
    val kind: AwaitingKind,
    val title: String,
    val body: String,
    val options: List<PromptOption>,
    val allowText: Boolean = false,
    val multiSelect: Boolean = false,
    val allowKeys: Boolean = false,
)

private fun opts(vararg pairs: Pair<String, String>) = pairs.map { PromptOption(it.first, it.second) }

/** Fictional prompts for the panes the script parks on the user, with the CLI's own choices. */
private val PROMPTS = mapOf(
    "Refactor" to PromptTemplate(
        AwaitingKind.Permission,
        "Run this command?",
        "npm run build",
        opts("yes" to "Yes", "always" to "Yes, and don't ask again for this command", "no" to "No"),
    ),
    "API tests" to PromptTemplate(
        AwaitingKind.Question,
        "Which database should the tests use?",
        "The suite can run against SQLite or the PostgreSQL container.",
        opts("1" to "SQLite (faster)", "2" to "PostgreSQL (same as production)"),
        allowText = true,
    ),
    "Release notes" to PromptTemplate(
        AwaitingKind.Question,
        "Which sections should the release notes include?",
        "",
        opts("1" to "New features", "2" to "Bug fixes", "3" to "Breaking changes", "4" to "Contributors"),
        allowText = true,
        multiSelect = true,
    ),
    "Migrations" to PromptTemplate(
        AwaitingKind.Question,
        "Apply 3 pending migrations?",
        "> Apply all\n  Review one by one\n  Skip for now",
        opts("1" to "Apply all", "2" to "Review one by one", "3" to "Skip for now"),
        allowKeys = true,
    ),
)

/** Demo actions that need a yes on a card, as tier b actions do on the computer. */
private val DEMO_CARD_ACTIONS = setOf("updates.install", "cli_profiles.set_default", "cli_profiles.delete", "channels.remove", "channels.unbind")
private val DEMO_REMOVE_ACTIONS = setOf("cli_profiles.delete", "channels.remove", "channels.unbind")
private val DEMO_MESSAGES = mapOf(
    "resources.reclaimNow" to "Reclaimed 3; skipped 2: 1 used by a schedule, 1 still running a background program",
    "usage.refresh" to "Up to date", "updates.check" to "Up to date", "sync.now" to "Synced", "updates.download" to "Downloaded")

private val WORDED_KEYS = setOf("label", "help", "detail", "confirmText")

/** Debug extras' fields that are ids or names, never words. */
private val UNWORDED_KEYS = setOf("confirmId", "id", "tone", "paneName", "agent", "workspace", "subject")

private const val REPLY = "Got it. I will take care of that next."

@OptIn(ExperimentalCoroutinesApi::class)
class MockTransport(private val loadAsset: (String) -> String? = { null }) : Transport {
    private val emitter = Emitter()

    /** One thread, like the JavaScript event loop the reference mock ran on. */
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default.limitedParallelism(1))
    private var running: Job? = null
    private var step = 0

    /** Open prompts by pane name. A pane with one stays waiting until it is answered. */
    private val prompts = HashMap<String, Prompt>()

    /** Panes answered while the script still has them waiting. */
    private val answered = HashSet<String>()
    private var deviceId = "mock-desktop"

    /** The credential the demo computer answers on. */
    private var phoneId: String? = null

    /** What the demo computer reports as its `mobileProtocol`; debug builds set it lower or null for screenshots. */
    @Volatile
    var desktopProtocol: Int? = MIN_MOBILE_PROTOCOL

    /** Debug builds, for screenshots: work is refused as when the pinned computer's E2E key is missing. */
    @Volatile
    var e2eUnavailable = false

    /** Debug builds, for screenshots: work is refused as when the computer's E2E key changed (pair again). */
    @Volatile
    var e2eKeyChanged = false

    /** Debug builds, for screenshots: no result ever comes back, so sends and answers read as unknown. */
    @Volatile
    var noResult = false

    override fun subscribe(listener: (TransportEvent) -> Unit): () -> Unit = emitter.subscribe(listener)

    override suspend fun pair(offer: PairOffer, keys: PhoneKeys, deviceName: String): PairSession {
        delay(400)
        when (offer.code) {
            "rate-limited" -> throw PairError(PairErrorCode.RateLimited)
            "expired" -> throw PairError(PairErrorCode.Expired)
            "desktop-offline" -> throw PairError(PairErrorCode.DesktopOffline)
            "phone-limit" -> throw PairError(PairErrorCode.PhoneLimit)
        }
        val approved = CompletableDeferred<Credential>()
        val timer = scope.launch {
            delay(4_000)
            when (offer.code) {
                "rejected" -> approved.completeExceptionally(PairError(PairErrorCode.Rejected))
                "timed-out" -> approved.completeExceptionally(PairError(PairErrorCode.TimedOut))
                // The real relay adds the computer's mobileProtocol to the approval; too old is refused.
                else -> if (protocolTooOld(desktopProtocol)) {
                    approved.completeExceptionally(PairError(PairErrorCode.DesktopTooOld))
                } else {
                    approved.complete(
                        Credential(MOCK_PHONE, "mock", listOf(PairedDesktop(offer.desktopId, DEMO_COMPUTER, offer.desktopKey, newNonce()))),
                    )
                }
            }
        }
        return PairSession(
            code = pairingCode(offer.desktopKey, keys.publicKey, offer.desktopNonce, newNonce()),
            approved = approved,
            cancel = { timer.cancel() },
        )
    }

    /** The demo has one computer: it answers on the first credential's connection. */
    override fun connect(credentials: List<Credential>, locale: String) {
        val credential = credentials.firstOrNull() ?: return disconnect()
        scope.launch {
            if (locale != this@MockTransport.locale) forgetSettings()
            this@MockTransport.locale = locale
            stop()
            phoneId = credential.phoneId
            emitter.emit(TransportEvent.State(ConnectionState.Connecting))
            emitter.emit(TransportEvent.PairingState(credential.phoneId, ConnectionState.Connecting))
            deviceId = credential.desktops.firstOrNull()?.deviceId ?: "mock-desktop"
            running = scope.launch {
                delay(300)
                emitter.emit(TransportEvent.State(ConnectionState.Online))
                emitter.emit(TransportEvent.PairingState(credential.phoneId, ConnectionState.Online))
                openDebugCards()
                if (permissionCards) openDebugCards("permissionCards")
                cards.values.forEach { emitter.emit(TransportEvent.Confirm(it.card)) }
                while (true) {
                    publish()
                    delay(6_000)
                }
            }
        }
    }

    override fun disconnect() {
        scope.launch {
            stop()
            forgetSettings()
        }
    }

    override fun resume() = Unit

    override fun ackReply(replyId: String) = Unit

    /** The demo computer has every message on record as delivered. */
    override fun dispatchStatus(reqId: String, deviceId: String, msgKeys: List<String>) {
        scope.launch {
            emitter.emit(TransportEvent.DispatchStatuses(reqId, deviceId, msgKeys.map { DispatchStatus(it, DispatchState.Delivered) }))
        }
    }

    private fun stop() {
        running?.cancel()
        running = null
        prompts.clear()
        answered.clear()
    }

    /** Called on unpair, so the next demo pairing starts from the catalog as shipped. */
    private fun forgetSettings() {
        catalog = null
        words = null
        cards.clear()
    }

    private fun publish() {
        val panes = (scriptAt(step) + permissionPanes()).map(::withPrompt)
        step++
        val protocol = desktopProtocol
        emitter.emit(TransportEvent.Roster(listOf(DesktopRoster(deviceId, DEMO_COMPUTER, panes, if (protocol == null) null else MIN_DESKTOP_VERSION, protocol))))
    }

    /** Keeps a pane waiting while its prompt is open, and opens one when the script parks it. */
    private fun withPrompt(pane: PaneSummary): PaneSummary {
        prompts[pane.name]?.let { return pane.copy(status = "awaiting", awaitingKind = it.kind) }
        if (pane.status != "awaiting") {
            answered.remove(pane.name)
            return pane
        }
        if (pane.name in answered) return pane.copy(status = "running", awaitingKind = null)
        debugPrompt(pane)?.let { prompt ->
            prompts[pane.name] = prompt
            emitter.emit(TransportEvent.PromptOpened(prompt))
            return pane.copy(awaitingKind = prompt.kind)
        }
        val t = PROMPTS[pane.name] ?: return pane
        val prompt = Prompt(
            deviceId = deviceId,
            workspace = pane.workspace,
            paneName = pane.name,
            promptId = newNonce(),
            kind = t.kind,
            title = t.title,
            body = t.body,
            options = t.options,
            allowText = t.allowText,
            multiSelect = t.multiSelect,
            allowKeys = t.allowKeys,
        )
        prompts[pane.name] = prompt
        emitter.emit(TransportEvent.PromptOpened(prompt))
        return pane.copy(awaitingKind = prompt.kind)
    }

    override fun answer(request: AnswerRequest, keys: PhoneKeys) {
        scope.launch {
            keys.sign(answerMessage(AnswerFields(request.promptId, MOCK_PHONE, request.deviceId, System.currentTimeMillis(), request.answer, request.digest)))
            emitter.emit(TransportEvent.Answer(request.promptId, AnswerState.Pending))
            if (noResult) {
                delay(1_500)
                return@launch emitter.emit(TransportEvent.Answer(request.promptId, AnswerState.Unknown))
            }
            val entry = prompts.values.firstOrNull { it.promptId == request.promptId }
            delay(700)
            if (entry == null || prompts[entry.paneName]?.promptId != entry.promptId) {
                emitter.emit(TransportEvent.Answer(request.promptId, AnswerState.Gone))
                return@launch
            }
            prompts.remove(entry.paneName)
            answered += entry.paneName
            emitter.emit(TransportEvent.Answer(request.promptId, AnswerState.Delivered))
            emitter.emit(TransportEvent.PromptCleared(entry.deviceId, entry.promptId))
        }
    }

    /**
     * Signs like the real transport, then answers: a busy pane queues the text
     * in "queue" mode, everything else is delivered. The pane replies shortly after.
     */
    override fun dispatch(request: DispatchRequest, keys: PhoneKeys) {
        scope.launch {
            if (e2eUnavailable) return@launch emitter.emit(TransportEvent.Dispatch(request.msgKey, DispatchState.Failed, E2E_UNAVAILABLE))
            if (e2eKeyChanged) return@launch emitter.emit(TransportEvent.Dispatch(request.msgKey, DispatchState.Failed, E2E_KEY_CHANGED))
            val sentAt = System.currentTimeMillis()
            keys.sign(
                dispatchMessage(
                    DispatchFields(request.msgKey, MOCK_PHONE, request.deviceId, request.workspace, request.paneName, request.mode, sentAt, request.text),
                ),
            )
            fun emit(state: DispatchState) = emitter.emit(TransportEvent.Dispatch(request.msgKey, state))
            emit(DispatchState.Pending)
            if (noResult) {
                delay(1_500)
                return@launch emit(DispatchState.Unknown)
            }
            val pane = scriptAt(maxOf(step - 1, 0)).firstOrNull { it.name == request.paneName }
            val queued = pane?.status == "running" && request.mode == DispatchMode.Queue
            if (queued) {
                delay(600)
                emit(DispatchState.Queued)
                delay(2_400)
            } else {
                delay(600)
            }
            emit(DispatchState.Delivered)
            delay(if (queued) 2_000 else 1_900)
            emitter.emit(
                TransportEvent.Reply(
                    PaneReply(newNonce(), deviceId, request.workspace, request.paneName, request.msgKey, REPLY, System.currentTimeMillis()),
                ),
            )
        }
    }

    // Settings: the demo catalog is local and unsigned; changes apply to this copy only.

    private class DemoCard(val card: ConfirmCard, val apply: () -> Unit, val link: String? = null)

    private var catalog: JsonObject? = null
    private var rev = 0L
    private var locale = ""
    private var words: Map<String, String>? = null

    /** The demo computer words its settings in the phone's language, as the real one does (English and zh-TW here). */
    private fun t(text: String): String {
        val w = words ?: (if (locale.startsWith("zh")) loadAsset("demo-settings-zh-TW.json") else null)
            ?.let { raw -> Json.parseToJsonElement(raw).jsonObject.mapValues { it.value.jsonPrimitive.content } }
            .orEmpty().let { w -> if (locale.startsWith("zh")) w + debugExtras()?.get("words")?.jsonObject.orEmpty().mapValues { it.value.jsonPrimitive.content } else w }
            .also { words = it }
        return w[text] ?: text
    }

    /** Debug builds only (src/debug/assets): extra rows by group id, cards and their zh-TW words. */
    private fun debugExtras(): JsonObject? = loadAsset("demo-settings-debug.json")?.let { Json.parseToJsonElement(it).jsonObject }

    /** The debug extras' cards under [key], opened once per demo pairing. */
    private fun openDebugCards(key: String = "cards") {
        for (raw in debugExtras()?.get(key)?.jsonArray.orEmpty()) {
            val o = translated(raw).jsonObject
            val confirmId = o.str("confirmId") ?: continue
            if (confirmId in cards) continue
            val items = o["items"]?.jsonArray.orEmpty().map { val i = it.jsonObject; ConfirmItem(i.str("id")!!, t(i.str("label")!!)) }
            val selectable = (o["selectable"] as? JsonPrimitive)?.content == "true" && items.size > 1
            val destructive = (o["destructive"] as? JsonPrimitive)?.content == "true"
            val noticeOnly = (o["noticeOnly"] as? JsonPrimitive)?.content == "true"
            cards[confirmId] = DemoCard(
                ConfirmCard(deviceId, confirmId, t(o.str("title")!!), t(o.str("body").orEmpty()), items, System.currentTimeMillis() + 60 * 60_000, selectable && !noticeOnly, destructive, noticeOnly, parseConfirmWording(o)),
                {},
            )
        }
    }

    /** Debug builds, for screenshots: the plain-words permission prompts and cards of the debug extras are on. */
    @Volatile
    private var permissionCards = false

    /** Debug builds only: adds the debug extras' permission prompts to the script and opens their cards. */
    fun showPermissionCards() {
        scope.launch {
            permissionCards = true
            val before = cards.keys.toSet()
            openDebugCards("permissionCards")
            cards.filterKeys { it !in before }.values.forEach { emitter.emit(TransportEvent.Confirm(it.card)) }
        }
    }

    /** The panes the debug extras' permission prompts park on the user. */
    private fun permissionPanes(): List<PaneSummary> = if (!permissionCards) emptyList() else
        debugExtras()?.get("prompts")?.jsonArray.orEmpty().map {
            val o = it.jsonObject
            pane(o.str("paneName")!!, o.str("agent") ?: "claude", "awaiting", AwaitingKind.Permission, o.str("workspace") ?: "demo-site")
        }

    /** A debug extras' permission prompt for [pane], read the way a real prompt frame is. */
    private fun debugPrompt(pane: PaneSummary): Prompt? {
        if (!permissionCards) return null
        val raw = debugExtras()?.get("prompts")?.jsonArray.orEmpty().map { it.jsonObject }.firstOrNull { it.str("paneName") == pane.name } ?: return null
        val frame = translated(raw).jsonObject + mapOf(
            "deviceId" to JsonPrimitive(deviceId),
            "promptId" to JsonPrimitive(newNonce()),
            "kind" to JsonPrimitive("permission"),
        )
        return parsePrompt(JsonObject(frame))
    }

    /** Every text of a debug extra in the phone's language; ids, tones and names stay as they are. */
    private fun translated(e: JsonElement, key: String? = null): JsonElement = when (e) {
        is JsonArray -> JsonArray(e.map { translated(it, key) })
        is JsonObject -> JsonObject(e.mapValues { (k, v) -> translated(v, k) })
        is JsonPrimitive -> if (e.isString && key !in UNWORDED_KEYS) JsonPrimitive(t(e.content)) else e
    }

    private fun worded(e: JsonElement): JsonElement = when (e) {
        is JsonArray -> JsonArray(e.map { worded(it) })
        is JsonObject -> {
            val state = e.str("type") == "state"
            JsonObject(
                e.mapValues { (k, v) ->
                    when {
                        k in WORDED_KEYS && v is JsonPrimitive && v.isString -> JsonPrimitive(t(v.content))
                        k == "value" && state && v is JsonPrimitive && v.isString -> JsonPrimitive(t(v.content))
                        else -> worded(v)
                    }
                },
            )
        }
        else -> e
    }
    private val cards = HashMap<String, DemoCard>()

    private fun catalog(): JsonObject = catalog ?: Json.parseToJsonElement(loadAsset("demo-settings-catalog.json") ?: """{"rev":1,"sections":[]}""").jsonObject.let { o ->
        rev = o["rev"].millis() ?: 1
        val extra = debugExtras()?.get("items")?.jsonObject.orEmpty()
        val sections = (o["sections"] as? JsonArray ?: JsonArray(emptyList())).map { s ->
            val so = s.jsonObject
            JsonObject(so + ("groups" to JsonArray(so["groups"]!!.jsonArray.map { g ->
                val go = g.jsonObject
                val more = go.str("id")?.let { extra[it] }?.jsonArray ?: return@map g
                JsonObject(go + ("items" to JsonArray(go["items"]!!.jsonArray + more)))
            })))
        }
        JsonObject(mapOf("rev" to JsonPrimitive(rev), "sections" to worded(JsonArray(sections))))
    }.also { catalog = it }

    private fun items(): List<JsonObject> = catalog()["sections"]!!.jsonArray.flatMap { s ->
        s.jsonObject["groups"]!!.jsonArray.flatMap { g -> g.jsonObject["items"]!!.jsonArray.map { it.jsonObject } }
    }

    /** Replaces one item in the copy and tells the phone, as the computer would after any change. */
    private fun edit(id: String, f: (JsonObject) -> JsonObject) {
        val sections = catalog()["sections"]!!.jsonArray.map { s ->
            val so = s.jsonObject
            JsonObject(so + ("groups" to JsonArray(so["groups"]!!.jsonArray.map { g ->
                val go = g.jsonObject
                JsonObject(go + ("items" to JsonArray(go["items"]!!.jsonArray.map { i -> if (i.jsonObject.str("id") == id) f(i.jsonObject) else i })))
            })))
        }
        rev++
        catalog = JsonObject(mapOf("rev" to JsonPrimitive(rev), "sections" to JsonArray(sections)))
        val item = items().first { it.str("id") == id }
        val changed = buildJsonObject {
            put("rev", rev)
            putJsonArray("items") {
                add(buildJsonObject {
                    put("id", id)
                    put("value", item["value"] ?: JsonNull)
                    put("writable", item["writable"] ?: JsonPrimitive(false))
                    item["rows"]?.let { put("rows", it) }
                })
            }
        }
        emitter.emit(TransportEvent.SettingsView(SettingsViewVerb.Changed, deviceId, "", changed.toString(), null))
    }

    private fun rows(item: JsonObject) = item["rows"]!!.jsonArray.map { it.jsonObject }

    private fun editRows(listId: String, f: (List<JsonObject>) -> List<JsonObject>) =
        edit(listId) { JsonObject(it + ("rows" to JsonArray(f(rows(it))))) }

    private fun applySet(r: SettingsSetRequest, value: JsonElement) {
        val list = items().firstOrNull { it.str("type") == "list" && (it.str("id") == r.id || r.id.startsWith(it.str("id") + ".")) }
        when {
            list == null -> edit(r.id) { JsonObject(it + ("value" to value)) }
            r.rowId.isEmpty() -> {
                val order = value.jsonArray.map { it.jsonPrimitive.content }
                editRows(r.id) { rs -> order.mapNotNull { id -> rs.firstOrNull { it.str("rowId") == id } } }
            }
            else -> {
                val field = r.id.removePrefix(list.str("id") + ".")
                editRows(list.str("id")!!) { rs ->
                    rs.map { row -> if (row.str("rowId") == r.rowId) JsonObject(row + ("values" to JsonObject(row["values"]!!.jsonObject + (field to value)))) else row }
                }
            }
        }
    }

    private fun shown(item: JsonObject, value: JsonElement?): String {
        val p = value as? JsonPrimitive ?: return "—"
        if (p is JsonNull) return t("No limit")
        (item["options"] as? JsonArray)?.map { it.jsonObject }?.firstOrNull { it.str("value") == p.content }?.let { return it.str("label")!! }
        return when (p.content) { "true" -> t("On"); "false" -> t("Off"); else -> p.content }
    }

    private fun openCard(title: String, body: String, items: List<ConfirmItem>, apply: () -> Unit, link: String? = null): String {
        val confirmId = newNonce()
        val card = ConfirmCard(deviceId, confirmId, title, body, items, System.currentTimeMillis() + 5 * 60_000)
        cards[confirmId] = DemoCard(card, apply, link)
        emitter.emit(TransportEvent.Confirm(card))
        return confirmId
    }

    override fun settingsList(reqId: String, deviceId: String) {
        scope.launch {
            delay(300)
            emitter.emit(TransportEvent.SettingsView(SettingsViewVerb.Catalog, deviceId, reqId, catalog().toString(), null))
        }
    }

    override fun settingsSet(request: SettingsSetRequest, keys: PhoneKeys) {
        scope.launch {
            keys.sign(settingsSetMessage(SettingsSetFields(request.reqId, MOCK_PHONE, request.deviceId, request.id, request.rowId, System.currentTimeMillis(), request.valueJson)))
            delay(400)
            fun result(state: String, value: JsonElement? = null, confirmId: String? = null, reason: String? = null) =
                emitter.emit(TransportEvent.SettingsSetResult(request.reqId, state, value, confirmId, reason))
            val all = items()
            val list = all.firstOrNull { it.str("type") == "list" && request.rowId.isNotEmpty() && request.id.startsWith(it.str("id") + ".") }
            val target = list?.get("fields")?.jsonArray?.map { it.jsonObject }?.firstOrNull { list.str("id") + "." + it.str("id") == request.id }
                ?: all.firstOrNull { it.str("id") == request.id }
            val value = try { Json.parseToJsonElement(request.valueJson) } catch (_: Exception) { null }
            when {
                target == null -> result("refused", reason = "unknown")
                value == null -> result("refused", reason = "invalid_value")
                target["writable"]?.jsonPrimitive?.content != "true" || target.str("tier") == "c" -> result("refused", reason = "read_only")
                target.str("tier") == "b" -> {
                    val old = if (list != null) rows(list).firstOrNull { it.str("rowId") == request.rowId }?.get("values")?.jsonObject?.get(target.str("id")) else target["value"]
                    val label = target.str("label")!!
                    val confirmId = openCard(label, t("Approve this change?"), listOf(ConfirmItem(request.id, "$label: ${shown(target, old)} → ${shown(target, value)}")), { applySet(request, value) })
                    result("needs_confirm", confirmId = confirmId)
                }
                else -> {
                    applySet(request, value)
                    result("applied", value)
                }
            }
        }
    }

    override fun settingsAction(request: SettingsActionRequest, keys: PhoneKeys) {
        scope.launch {
            keys.sign(settingsActionMessage(SettingsActionFields(request.reqId, MOCK_PHONE, request.deviceId, request.actionId, request.rowId, System.currentTimeMillis(), request.argsJson)))
            delay(400)
            fun result(state: String, confirmId: String? = null, reason: String? = null, message: String? = null) =
                emitter.emit(TransportEvent.SettingsActionResult(request.reqId, state, confirmId, reason, message, null))
            val all = items()
            val list = all.firstOrNull { l -> l.str("type") == "list" && rows(l).any { it.str("rowId") == request.rowId } }
            val row = list?.let { l -> rows(l).first { it.str("rowId") == request.rowId } }
            val label = row?.get("actions")?.jsonArray?.map { it.jsonObject }?.firstOrNull { it.str("actionId") == request.actionId }?.str("label")
                ?: all.firstOrNull { it.str("actionId") == request.actionId }?.str("label")
            fun removeRow() = editRows(list!!.str("id")!!) { rs -> rs.filterNot { it.str("rowId") == request.rowId } }
            when {
                label == null -> result("refused", reason = "unknown")
                request.actionId == "appLock.lockNow" -> result("refused", reason = "no_window")
                request.actionId == "share.revoke" -> {
                    removeRow()
                    result("done")
                }
                request.actionId == "share.create" -> {
                    val target = (Json.parseToJsonElement(request.argsJson).jsonObject["target"] as? JsonPrimitive)?.content
                    val choice = all.first { it.str("actionId") == "share.create" }["choices"]?.jsonArray?.map { it.jsonObject }?.firstOrNull { it.str("value") == target }
                    if (choice == null) {
                        result("refused", reason = "invalid_value")
                    } else {
                        val id = newNonce().take(10)
                        val confirmId = openCard(label, t("Anyone with the link can open it for 7 days."), listOf(ConfirmItem(target!!, choice.str("label")!!)), {
                            editRows("share.links") { rs ->
                                rs + buildJsonObject {
                                    put("rowId", id)
                                    put("label", choice.str("label")!!)
                                    put("detail", t("Expires in 7 days"))
                                    put("values", JsonObject(emptyMap()))
                                    putJsonArray("actions") { add(buildJsonObject { put("actionId", "share.revoke"); put("label", t("Revoke")); put("confirmText", t("Revoke this link?")) }) }
                                }
                            }
                        }, link = "https://share.navide.dev/s/$id#k=demo")
                        result("needs_confirm", confirmId = confirmId)
                    }
                }
                request.actionId in DEMO_CARD_ACTIONS -> {
                    val subject = row?.str("label")
                    val confirmId = openCard(label, subject ?: t("Approve this?"), emptyList(), {
                        if (request.actionId in DEMO_REMOVE_ACTIONS) removeRow()
                    })
                    result("needs_confirm", confirmId = confirmId)
                }
                else -> result("done", message = DEMO_MESSAGES[request.actionId]?.let(::t))
            }
        }
    }

    override fun confirmAnswer(request: ConfirmAnswerRequest, keys: PhoneKeys) {
        scope.launch {
            keys.sign(confirmAnswerMessage(ConfirmAnswerFields(request.confirmId, MOCK_PHONE, request.deviceId, request.decision, System.currentTimeMillis(), request.digest, request.selected)))
            delay(400)
            val card = cards.remove(request.confirmId)
            if (card == null) {
                emitter.emit(TransportEvent.ConfirmAnswerResult(request.reqId, request.confirmId, "gone", null, null))
                return@launch
            }
            val approved = request.decision == ConfirmDecision.Approve
            if (approved) card.apply()
            emitter.emit(TransportEvent.ConfirmAnswerResult(request.reqId, request.confirmId, if (approved) "approved" else "rejected", null, null, if (approved) card.link else null))
            emitter.emit(TransportEvent.ConfirmCleared(deviceId, request.confirmId, if (approved) "approved" else "rejected"))
        }
    }

    /** The demo relay takes every unpair frame at once. */
    override suspend fun unpair(pending: PendingUnpair, locale: String, timeoutMs: Long): UnpairOutcome =
        UnpairOutcome(pending.frames.map { it.reqId }.toSet())

    /** Demo only: behave as if the desktop removed this phone. */
    fun simulateRevoke() {
        scope.launch {
            stop()
            emitter.emit(TransportEvent.Revoked(phoneId = phoneId))
        }
    }
}
