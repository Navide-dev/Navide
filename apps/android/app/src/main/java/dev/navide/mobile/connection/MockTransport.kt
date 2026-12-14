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
import dev.navide.mobile.pairing.PairOffer
import dev.navide.mobile.pairing.pairingCode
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

private const val REPLY = "Got it. I will take care of that next."

@OptIn(ExperimentalCoroutinesApi::class)
class MockTransport : Transport {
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

    override fun subscribe(listener: (TransportEvent) -> Unit): () -> Unit = emitter.subscribe(listener)

    override suspend fun pair(offer: PairOffer, keys: PhoneKeys, deviceName: String): PairSession {
        delay(400)
        when (offer.code) {
            "rate-limited" -> throw PairError(PairErrorCode.RateLimited)
            "expired" -> throw PairError(PairErrorCode.Expired)
            "desktop-offline" -> throw PairError(PairErrorCode.DesktopOffline)
        }
        val approved = CompletableDeferred<Credential>()
        val timer = scope.launch {
            delay(4_000)
            when (offer.code) {
                "rejected" -> approved.completeExceptionally(PairError(PairErrorCode.Rejected))
                "timed-out" -> approved.completeExceptionally(PairError(PairErrorCode.TimedOut))
                else -> approved.complete(
                    Credential(MOCK_PHONE, "mock", listOf(PairedDesktop(offer.desktopId, DEMO_COMPUTER, offer.desktopKey))),
                )
            }
        }
        return PairSession(
            code = pairingCode(offer.desktopKey, keys.publicKey, offer.desktopNonce, newNonce()),
            approved = approved,
            cancel = { timer.cancel() },
        )
    }

    override fun connect(credential: Credential) {
        scope.launch {
            stop()
            emitter.emit(TransportEvent.State(ConnectionState.Connecting))
            deviceId = credential.desktops.firstOrNull()?.deviceId ?: "mock-desktop"
            running = scope.launch {
                delay(300)
                emitter.emit(TransportEvent.State(ConnectionState.Online))
                while (true) {
                    publish()
                    delay(6_000)
                }
            }
        }
    }

    override fun disconnect() {
        scope.launch { stop() }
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

    private fun publish() {
        val panes = scriptAt(step).map(::withPrompt)
        step++
        emitter.emit(TransportEvent.Roster(listOf(DesktopRoster(deviceId, DEMO_COMPUTER, panes))))
    }

    /** Keeps a pane waiting while its prompt is open, and opens one when the script parks it. */
    private fun withPrompt(pane: PaneSummary): PaneSummary {
        prompts[pane.name]?.let { return pane.copy(status = "awaiting", awaitingKind = it.kind) }
        if (pane.status != "awaiting") {
            answered.remove(pane.name)
            return pane
        }
        if (pane.name in answered) return pane.copy(status = "running", awaitingKind = null)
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
            val sentAt = System.currentTimeMillis()
            keys.sign(
                dispatchMessage(
                    DispatchFields(request.msgKey, MOCK_PHONE, request.deviceId, request.workspace, request.paneName, request.mode, sentAt, request.text),
                ),
            )
            fun emit(state: DispatchState) = emitter.emit(TransportEvent.Dispatch(request.msgKey, state))
            emit(DispatchState.Pending)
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

    /** Demo only: behave as if the desktop removed this phone. */
    fun simulateRevoke() {
        scope.launch {
            stop()
            emitter.emit(TransportEvent.Revoked)
        }
    }
}
