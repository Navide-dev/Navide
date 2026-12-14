import Foundation

/// The offer behind "Use the demo computer".
let mockOffer = PairOffer(desktopId: "mock-desktop", desktopKey: String(repeating: "A", count: 43), desktopNonce: "mock-nonce", code: "mock")

private let demoComputer = "Studio Mac"
private let mockPhone = "mock-phone"

private func pane(_ name: String, _ agent: String, _ status: String, _ kind: AwaitingKind?, _ workspace: String) -> PaneSummary {
    PaneSummary(name: name, agentKey: agent, status: status, awaitingKind: kind, workspace: workspace)
}

/// The two panes that always wait on the user: a multi-select question and one answered with raw keys.
private let waitingExtras = [
    pane("Release notes", "claude", "awaiting", .question, "demo-site"),
    pane("Migrations", "gemini", "awaiting", .question, "demo-site"),
]

private let script: [[PaneSummary]] = [
    [pane("API tests", "codex", "idle", nil, "sample-app"), pane("Refactor", "claude", "running", nil, "demo-site")] + waitingExtras,
    [pane("API tests", "codex", "running", nil, "sample-app"), pane("Refactor", "claude", "awaiting", .permission, "demo-site")] + waitingExtras,
    [pane("API tests", "codex", "awaiting", .question, "sample-app"), pane("Refactor", "claude", "running", nil, "demo-site")] + waitingExtras,
]

/// Steps (6 s each) per "Docs writer finished" cycle, so its banner shows about every 48 s.
private let docsCycle = 8

/// The demo panes at one step of the script. Docs writer works most of the time and finishes once a cycle.
private func scriptAt(_ step: Int) -> [PaneSummary] {
    let docs = pane("Docs writer", "claude", step % docsCycle == docsCycle - 1 ? "idle" : "running", nil, "sample-app")
    return [docs] + script[step % script.count]
}

private struct PromptTemplate {
    let kind: AwaitingKind
    let title: String
    let body: String
    let options: [PromptOption]
    var allowText = false
    var multiSelect = false
    var allowKeys = false
}

private func opts(_ pairs: (String, String)...) -> [PromptOption] { pairs.map { PromptOption(id: $0.0, label: $0.1) } }

/// Fictional prompts for the panes the script parks on the user, with the CLI's own choices.
private let prompts: [String: PromptTemplate] = [
    "Refactor": PromptTemplate(
        kind: .permission,
        title: "Run this command?",
        body: "npm run build",
        options: opts(("yes", "Yes"), ("always", "Yes, and don't ask again for this command"), ("no", "No"))
    ),
    "API tests": PromptTemplate(
        kind: .question,
        title: "Which database should the tests use?",
        body: "The suite can run against SQLite or the PostgreSQL container.",
        options: opts(("1", "SQLite (faster)"), ("2", "PostgreSQL (same as production)")),
        allowText: true
    ),
    "Release notes": PromptTemplate(
        kind: .question,
        title: "Which sections should the release notes include?",
        body: "",
        options: opts(("1", "New features"), ("2", "Bug fixes"), ("3", "Breaking changes"), ("4", "Contributors")),
        allowText: true,
        multiSelect: true
    ),
    "Migrations": PromptTemplate(
        kind: .question,
        title: "Apply 3 pending migrations?",
        body: "> Apply all\n  Review one by one\n  Skip for now",
        options: opts(("1", "Apply all"), ("2", "Review one by one"), ("3", "Skip for now")),
        allowKeys: true
    ),
]

private let replyText = "Got it. I will take care of that next."

/// A stand-in server for the demo computer: no network, fictional names.
/// Pairing is approved a few seconds after the code is shown, and pane states
/// rotate so the overview and the in-app notifications have something to show.
///
/// Offer codes "rate-limited", "expired", "desktop-offline", "timed-out" and
/// "rejected" exercise the error screens.
final class MockTransport: Transport {
    private let emitter = Emitter()
    /// One serial queue, like the JavaScript event loop the reference mock ran on.
    private let queue = DispatchQueue(label: "dev.navide.mock")
    /// Bumped on stop, so a timer from an earlier connection does nothing.
    private var generation = 0
    private var step = 0
    /// Open prompts by pane name. A pane with one stays waiting until it is answered.
    private var open: [String: Prompt] = [:]
    /// Panes answered while the script still has them waiting.
    private var answered = Set<String>()
    private var deviceId = "mock-desktop"
    /// Seconds between roster steps (tests shorten it).
    var stepSeconds = 6.0

    func subscribe(_ listener: @escaping (TransportEvent) -> Void) -> () -> Void { emitter.subscribe(listener) }

    private func after(_ seconds: Double, _ body: @escaping () -> Void) {
        queue.asyncAfter(deadline: .now() + seconds, execute: body)
    }

    func pair(offer: PairOffer, keys: PhoneKeys, deviceName: String) async throws -> PairSession {
        try await Task.sleep(nanoseconds: 400_000_000)
        switch offer.code {
        case "rate-limited": throw PairErrorCode.rateLimited
        case "expired": throw PairErrorCode.expired
        case "desktop-offline": throw PairErrorCode.desktopOffline
        default: break
        }
        let approved = Deferred<Credential>()
        let cancelled = Locked(false)
        after(4) {
            guard !cancelled.get() else { return }
            switch offer.code {
            case "rejected": approved.complete(.failure(PairErrorCode.rejected))
            case "timed-out": approved.complete(.failure(PairErrorCode.timedOut))
            default:
                approved.complete(.success(Credential(
                    phoneId: mockPhone,
                    token: "mock",
                    desktops: [PairedDesktop(deviceId: offer.desktopId, deviceName: demoComputer, signingKey: offer.desktopKey)]
                )))
            }
        }
        return PairSession(
            code: pairingCode(desktopKey: offer.desktopKey, phoneKey: keys.publicKey, desktopNonce: offer.desktopNonce, phoneNonce: newNonce()),
            wait: { try await approved.value() },
            cancel: {
                cancelled.set(true)
                approved.complete(.failure(CancellationError()))
            }
        )
    }

    func connect(_ credential: Credential) {
        queue.async {
            self.stop()
            self.emitter.emit(.state(.connecting))
            self.deviceId = credential.desktops.first?.deviceId ?? "mock-desktop"
            let gen = self.generation
            self.after(0.3) {
                guard gen == self.generation else { return }
                self.emitter.emit(.state(.online))
                self.tick(gen)
            }
        }
    }

    private func tick(_ gen: Int) {
        guard gen == generation else { return }
        publish()
        after(stepSeconds) { self.tick(gen) }
    }

    func disconnect() { queue.async { self.stop() } }

    func resume() {}

    private func stop() {
        generation += 1
        open.removeAll()
        answered.removeAll()
    }

    private func publish() {
        let panes = scriptAt(step).map(withPrompt)
        step += 1
        emitter.emit(.roster([DesktopRoster(deviceId: deviceId, deviceName: demoComputer, panes: panes)]))
    }

    /// Keeps a pane waiting while its prompt is open, and opens one when the script parks it.
    private func withPrompt(_ p: PaneSummary) -> PaneSummary {
        var pane = p
        if let prompt = open[pane.name] {
            pane.status = "awaiting"
            pane.awaitingKind = prompt.kind
            return pane
        }
        if pane.status != "awaiting" {
            answered.remove(pane.name)
            return pane
        }
        if answered.contains(pane.name) {
            pane.status = "running"
            pane.awaitingKind = nil
            return pane
        }
        guard let t = prompts[pane.name] else { return pane }
        let prompt = Prompt(
            deviceId: deviceId, workspace: pane.workspace, paneName: pane.name, promptId: newNonce(), kind: t.kind,
            title: t.title, body: t.body, options: t.options, allowText: t.allowText, multiSelect: t.multiSelect, allowKeys: t.allowKeys
        )
        open[pane.name] = prompt
        emitter.emit(.promptOpened(prompt))
        pane.awaitingKind = prompt.kind
        return pane
    }

    func answer(_ request: AnswerRequest, keys: PhoneKeys) {
        queue.async {
            _ = keys.sign(answerMessage(AnswerFields(
                promptId: request.promptId, phoneId: mockPhone, deviceId: request.deviceId, sentAt: nowMillis(),
                answer: request.answer, digest: request.digest
            )))
            self.emitter.emit(.answer(promptId: request.promptId, state: .pending, reason: nil))
            let entry = self.open.values.first { $0.promptId == request.promptId }
            self.after(0.7) {
                guard let entry, self.open[entry.paneName]?.promptId == entry.promptId else {
                    return self.emitter.emit(.answer(promptId: request.promptId, state: .gone, reason: nil))
                }
                self.open[entry.paneName] = nil
                self.answered.insert(entry.paneName)
                self.emitter.emit(.answer(promptId: request.promptId, state: .delivered, reason: nil))
                self.emitter.emit(.promptCleared(deviceId: entry.deviceId, promptId: entry.promptId))
            }
        }
    }

    /// Signs like the real transport, then answers: a busy pane queues the text
    /// in "queue" mode, everything else is delivered. The pane replies shortly after.
    func dispatch(_ request: DispatchRequest, keys: PhoneKeys) {
        queue.async {
            _ = keys.sign(dispatchMessage(DispatchFields(
                msgKey: request.msgKey, phoneId: mockPhone, deviceId: request.deviceId, workspace: request.workspace,
                paneName: request.paneName, mode: request.mode, sentAt: nowMillis(), text: request.text
            )))
            let emit = { (s: DispatchState) in self.emitter.emit(.dispatch(msgKey: request.msgKey, state: s, reason: nil)) }
            emit(.pending)
            let p = scriptAt(max(self.step - 1, 0)).first { $0.name == request.paneName }
            let queued = p?.status == "running" && request.mode == .queue
            let reply = {
                self.emitter.emit(.reply(PaneReply(
                    replyId: newNonce(), deviceId: self.deviceId, workspace: request.workspace, paneName: request.paneName,
                    inReplyTo: request.msgKey, text: replyText, at: nowMillis()
                )))
            }
            if queued {
                self.after(0.6) { emit(.queued) }
                self.after(3.0) { emit(.delivered) }
                self.after(5.0, reply)
            } else {
                self.after(0.6) { emit(.delivered) }
                self.after(2.5, reply)
            }
        }
    }

    /// Demo only: behave as if the desktop removed this phone.
    func simulateRevoke() {
        queue.async {
            self.stop()
            self.emitter.emit(.revoked)
        }
    }
}
