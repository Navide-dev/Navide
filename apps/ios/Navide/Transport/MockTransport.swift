import Foundation

/// The offer behind "Use the demo computer".
/// The demo computer's signing seed. Not a secret: it only signs the demo's own settings.
private let demoSeed = sha256(utf8("navide demo computer"))
/// The demo computer's published E2E key, so the demo looks like a computer that supports it.
/// Its private half is never used: the demo reads the requests themselves.
func demoEncKey(_ deviceId: String) -> DesktopEncKey {
    let key = (try? PhoneE2EKey(raw: sha256(utf8("navide demo computer e2e")), createdAt: 1_766_300_000_000))?.encKey ?? ""
    let at: Int64 = 1_766_300_000_000
    return DesktopEncKey(encKey: key, encKeyAt: at,
                         sig: toBase64Url(Ed25519.sign(seed: demoSeed, message: desktopEncKeyMessage(deviceId: deviceId, encKey: key, encKeyAt: at))))
}
let mockOffer = PairOffer(desktopId: "mock-desktop", desktopKey: toBase64Url(Ed25519.publicKey(seed: demoSeed)), desktopNonce: "mock-nonce", code: "mock")

/// A settings view frame signed as the demo computer signs it.
private func demoView(_ verb: String, deviceId: String, reqId: String, content: JSONObject) -> JSONObject {
    let body = encodeFrame(content)
    let sig = toBase64Url(Ed25519.sign(seed: demoSeed, message: settingsViewMessage(verb: verb, deviceId: deviceId, phoneId: mockPhone, reqId: reqId, body: body)))
    return ["type": verb, "deviceId": deviceId, "reqId": reqId, "body": body, "sig": sig]
}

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
    /// The demo computer's `mobileProtocol`; nil plays a computer whose Navide is too old.
    var desktopProtocol: Int? = phoneMobileProtocol
    #if DEBUG
    /// Debug builds, for screenshots: the plain-words permission prompts and change cards are on
    /// (nil off; empty all of them, else only those pane names and card ids).
    var permissionCards: Set<String>?

    private func showsDemo(_ name: String) -> Bool { permissionCards.map { $0.isEmpty || $0.contains(name) } ?? false }
    /// Debug builds, for screenshots: "plain" plays a computer without E2E (prompts and replies in the
    /// clear), "unreadable" one whose prompts cannot be opened here, "stripped" one pinned at launch
    /// whose roster no longer carries its key, "keyChanged" one pinned at launch whose roster offers a key
    /// the pin does not accept.
    var e2eDemo: String?
    /// Debug builds, for screenshots: answers and messages get no result (as from a computer that restarted).
    var withholdResults = false
    #endif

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
            case _ where desktopTooOld(self.desktopProtocol): approved.complete(.failure(PairErrorCode.desktopTooOld))
            default:
                approved.complete(.success(Credential(
                    phoneId: mockPhone,
                    token: "mock",
                    desktops: [PairedDesktop(deviceId: offer.desktopId, deviceName: demoComputer, signingKey: offer.desktopKey, pairingId: newNonce())]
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
                #if DEBUG
                for f in demoPermissionConfirms(deviceId: self.deviceId) where self.showsDemo(str(f["confirmId"])!) {
                    if let card = parseConfirm(f) { self.emitter.emit(.confirmOpened(card)) }
                }
                #endif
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
        pendingCards.removeAll()
        open.removeAll()
        answered.removeAll()
    }

    private func publish() {
        var panes = scriptAt(step)
        #if DEBUG
        panes += demoPermissionPrompts.filter { showsDemo(str($0["paneName"])!) }
            .map { pane(str($0["paneName"])!, str($0["agent"])!, "awaiting", .permission, str($0["workspace"])!) }
        #endif
        panes = panes.map(withPrompt)
        step += 1
        var e2e: DesktopEncKey? = demoEncKey(deviceId)
        #if DEBUG
        if e2eDemo == "plain" || e2eDemo == "stripped" { e2e = nil }
        if e2eDemo == "keyChanged", let key = e2e {
            // A newer key signed by a computer set up again (not the key pinned at pairing).
            let other = sha256(utf8("navide demo computer, set up again"))
            let at = key.encKeyAt + 1
            e2e = DesktopEncKey(encKey: key.encKey, encKeyAt: at,
                                sig: toBase64Url(Ed25519.sign(seed: other, message: desktopEncKeyMessage(deviceId: deviceId, encKey: key.encKey, encKeyAt: at))))
        }
        #endif
        emitter.emit(.roster([DesktopRoster(deviceId: deviceId, deviceName: demoComputer, panes: panes, mobileProtocol: desktopProtocol,
                                               e2e: e2e)]))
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
        #if DEBUG
        if showsDemo(pane.name), var f = demoPermissionPrompts.first(where: { str($0["paneName"]) == pane.name }) {
            f["deviceId"] = deviceId
            f["promptId"] = newNonce()
            f["kind"] = "permission"
            if let prompt = parsePrompt(f) {
                open[pane.name] = prompt
                emitter.emit(.promptOpened(prompt))
                pane.awaitingKind = prompt.kind
            }
            return pane
        }
        #endif
        guard let t = prompts[pane.name] else { return pane }
        var prompt = Prompt(
            deviceId: deviceId, workspace: pane.workspace, paneName: pane.name, promptId: newNonce(), kind: t.kind,
            title: t.title, body: t.body, options: t.options, allowText: t.allowText, multiSelect: t.multiSelect, allowKeys: t.allowKeys
        )
        #if DEBUG
        if e2eDemo == "plain" { prompt.plain = true }
        if e2eDemo == "unreadable" {
            prompt = Prompt(deviceId: deviceId, workspace: pane.workspace, paneName: pane.name, promptId: prompt.promptId, kind: t.kind,
                            title: "", body: "", options: [], allowText: false, multiSelect: false, allowKeys: false, unreadable: true)
        }
        #endif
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
            #if DEBUG
            if self.withholdResults { return }
            #endif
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
            #if DEBUG
            if self.withholdResults { return }
            #endif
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

    /// The demo computer delivered everything.
    func dispatchStatus(reqId: String, deviceId: String, msgKeys: [String]) {
        after(0.3) {
            self.emitter.emit(.dispatchStatuses(reqId: reqId, items: msgKeys.map { DispatchStatus(msgKey: $0, state: .delivered) }))
        }
    }

    // MARK: - Settings

    /// The demo computer's settings, kept as a catalog frame and changed in place.
    private var settingsFrame: JSONObject?
    private var settingsRev: Int64 = 1
    /// Open demo cards: what each one changes when approved.
    private var pendingCards: [String: (card: ConfirmCard, id: String, rowId: String, fieldId: String, value: SettingValue)] = [:]
    /// Open demo share cards: the action's reqId, the file and the phone's reply key.
    private var pendingShares: [String: (reqId: String, label: String, replyKey: String)] = [:]

    /// The language the kept frame is worded in, and the demo's English words by key.
    private var settingsLanguage = ""
    private var englishWords: [String: String] = [:]

    /// Worded in the app's language, as a real computer words its catalog in the phone's
    /// (re-worded on the first request after the language changes).
    private func demoCatalog() -> JSONObject {
        let lang = demoSettingsLanguage(appHelloLocale())
        if let f = settingsFrame, lang == settingsLanguage { return f }
        var f: JSONObject
        if let kept = settingsFrame {
            f = kept
        } else {
            let url = Bundle.main.url(forResource: "demoSettings", withExtension: "json")
            f = url.flatMap { try? Data(contentsOf: $0) }.flatMap { try? JSONSerialization.jsonObject(with: $0) as? JSONObject } ?? [:]
            f["deviceId"] = deviceId
            f = wordDemoCatalog(f) { key, en in self.englishWords[key] = en; return en }
        }
        let words = demoSettingsLabels[lang] ?? [:]
        f = wordDemoCatalog(f) { key, current in words[key] ?? self.englishWords[key] ?? current }
        settingsLanguage = lang
        settingsFrame = f
        return f
    }

    private func emitFrame(_ f: JSONObject) {
        if let e = settingsEvent(f) { emitter.emit(e) }
    }

    private func result(_ reqId: String, _ state: String, _ extra: JSONObject = [:]) -> JSONObject {
        var f: JSONObject = ["type": "mobile.settings.set.result", "reqId": reqId, "state": state]
        f.merge(extra) { _, new in new }
        return f
    }

    /// Writes a value into the demo catalog and pushes it as a change.
    private func applyDemo(id: String, rowId: String, fieldId: String, value: SettingValue) {
        guard var catalog = parseCatalog(demoCatalog()), var item = catalog.item(id) else { return }
        settingsRev += 1
        var update = SettingUpdate(id: id, value: value, writable: item.writable)
        if item.type == .list {
            if case .strings(let order) = value, rowId.isEmpty {
                item.rows = order.compactMap { r in item.rows.first { $0.rowId == r } }
            } else if let i = item.rows.firstIndex(where: { $0.rowId == rowId }) {
                item.rows[i].values[fieldId] = value
                if fieldId == "label" || fieldId == "name", case .string(let label) = value {
                    item.rows[i] = SettingRow(rowId: rowId, label: label, detail: item.rows[i].detail, values: item.rows[i].values, actions: item.rows[i].actions)
                }
            }
            update = SettingUpdate(id: id, value: .null, writable: item.writable, rows: item.rows)
        }
        catalog = catalog.applying([update], rev: settingsRev)
        settingsFrame = settingsFrameJSON(catalog)
        emitFrame(demoView("mobile.settings.changed", deviceId: deviceId, reqId: "", content: ["rev": settingsRev, "items": [updateJSON(update)]]))
    }

    /// The demo relay holds every unpair notice at once.
    func sendSigned(_ frames: [String]) {
        queue.async {
            for f in frames.compactMap(parseFrame) where str(f["type"]) == "mobile.unpair" {
                guard let reqId = str(f["reqId"]), let deviceId = str(f["deviceId"]) else { continue }
                self.after(0.2) { self.emitter.emit(.unpairAccepted(reqId: reqId, deviceId: deviceId)) }
            }
        }
    }

    func settings(_ request: SettingsRequest, keys: PhoneKeys?) {
        queue.async {
            _ = request.frame(phoneId: mockPhone, sentAt: nowMillis()) { keys?.sign($0) ?? "" }
            switch request {
            case .list(let reqId, _):
                let f = demoView("mobile.settings.catalog", deviceId: self.deviceId, reqId: reqId,
                                 content: ["rev": self.settingsRev, "sections": self.demoCatalog()["sections"] ?? []])
                self.after(0.3) { self.emitFrame(f) }
            case .set(let reqId, _, let id, let rowId, let value):
                let listId = rowId.isEmpty ? id : String(id.split(separator: ".").dropLast().joined(separator: "."))
                let fieldId = rowId.isEmpty ? "" : String(id.split(separator: ".").last ?? "")
                guard let item = parseCatalog(self.demoCatalog())?.item(listId), item.writable else {
                    return self.after(0.3) { self.emitFrame(self.result(reqId, "refused", ["reason": "read_only"])) }
                }
                if item.tier == .a || value == .bool(false) {
                    self.after(0.3) {
                        self.applyDemo(id: listId, rowId: rowId, fieldId: fieldId, value: value)
                        self.emitFrame(self.result(reqId, "applied", ["value": value.jsonObject]))
                    }
                    return
                }
                let confirmId = newNonce()
                let card = ConfirmCard(deviceId: self.deviceId, confirmId: confirmId, title: "Change this setting?", body: "",
                                       items: [SettingOption(value: id, label: "\(item.label): \(demoText(item.value, item)) → \(demoText(value, item))")],
                                       expiresAt: nowMillis() + 600_000)
                self.pendingCards[confirmId] = (card, listId, rowId, fieldId, value)
                self.after(0.3) {
                    self.emitFrame(self.result(reqId, "needs_confirm", ["confirmId": confirmId]))
                    self.emitter.emit(.confirmOpened(card))
                }
            case .action(let reqId, _, let actionId, _, let argsJson) where actionId == shareCreateAction:
                // Tier b: the demo computer asks first, then seals the link to the phone's key.
                let args = (try? JSONSerialization.jsonObject(with: Data(argsJson.utf8))) as? JSONObject ?? [:]
                let choices = parseCatalog(self.demoCatalog())?.item(shareCreateAction)?.choices ?? []
                guard let target = str(args["target"]), let replyKey = str(args["replyKey"]),
                      let choice = choices.first(where: { $0.value == target }) else {
                    return self.after(0.3) { self.emitFrame(["type": "mobile.settings.action.result", "reqId": reqId, "state": "failed", "reason": "bad_request"]) }
                }
                let confirmId = newNonce()
                let card = ConfirmCard(deviceId: self.deviceId, confirmId: confirmId, title: "Create a share link?", body: "",
                                       items: [SettingOption(value: target, label: choice.label)], expiresAt: nowMillis() + 600_000)
                self.pendingShares[confirmId] = (reqId, choice.label, replyKey)
                self.after(0.3) {
                    self.emitFrame(["type": "mobile.settings.action.result", "reqId": reqId, "state": "needs_confirm", "confirmId": confirmId])
                    self.emitter.emit(.confirmOpened(card))
                }
            case .action(let reqId, _, let actionId, _, _):
                let message = actionId == "updates.check" ? "Up to date" : nil
                self.after(0.5) {
                    var f: JSONObject = ["type": "mobile.settings.action.result", "reqId": reqId, "state": "done"]
                    if let message { f["message"] = message }
                    self.emitFrame(f)
                }
            case .confirm(let reqId, let card, let decision, _) where self.pendingShares[card.confirmId] != nil:
                let share = self.pendingShares.removeValue(forKey: card.confirmId)!
                self.after(0.4) {
                    let approved = decision == .approve
                    var f: JSONObject = ["type": "mobile.confirm.answer.result", "reqId": reqId, "confirmId": card.confirmId, "state": approved ? "approved" : "rejected"]
                    if approved, let sealed = sealShareLink("https://share.navide.dev/s/demo-" + newNonce().prefix(8), replyKey: share.replyKey,
                                                            reqId: share.reqId, phoneId: mockPhone, deviceId: self.deviceId, signingSeed: demoSeed) {
                        f["sealed"] = ["epk": sealed.epk, "nonce": sealed.nonce, "ct": sealed.ct, "sig": sealed.sig]
                    }
                    self.emitFrame(f)
                    self.emitter.emit(.confirmCleared(deviceId: card.deviceId, confirmId: card.confirmId, outcome: approved ? "approved" : "rejected"))
                }
            case .confirm(let reqId, let card, let decision, _):
                guard let pending = self.pendingCards.removeValue(forKey: card.confirmId) else {
                    return self.after(0.3) { self.emitFrame(["type": "mobile.confirm.answer.result", "reqId": reqId, "confirmId": card.confirmId, "state": "gone"]) }
                }
                self.after(0.4) {
                    let approved = decision == .approve
                    if approved { self.applyDemo(id: pending.id, rowId: pending.rowId, fieldId: pending.fieldId, value: pending.value) }
                    self.emitFrame(["type": "mobile.confirm.answer.result", "reqId": reqId, "confirmId": card.confirmId, "state": approved ? "approved" : "rejected"])
                    self.emitter.emit(.confirmCleared(deviceId: card.deviceId, confirmId: card.confirmId, outcome: approved ? "approved" : "rejected"))
                }
            }
        }
    }

    /// Demo only: behave as if the desktop removed this phone.
    func simulateRevoke() {
        queue.async {
            self.stop()
            self.emitter.emit(.revoked(deviceId: nil))
        }
    }
}

/// The demo catalog's words in each language but English, by key
/// (generated by apps/ios/scripts/gen_demo_settings_labels.py).
let demoSettingsLabels: [String: [String: String]] = Bundle.main.url(forResource: "demoSettingsLabels", withExtension: "json")
    .flatMap { try? Data(contentsOf: $0) }.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: [String: String]] } ?? [:]

/// An app language tag as one of the overlay's languages ("" for English or one it has
/// none of), mapped as the computer maps the hello's `locale` (mobile_settings.map_locale).
func demoSettingsLanguage(_ tag: String?) -> String {
    let parts = (tag ?? "").lowercased().replacingOccurrences(of: "_", with: "-").split(separator: "-").map(String.init)
    guard let lang = parts.first else { return "" }
    if lang == "zh" { return Set(parts.dropFirst()).isDisjoint(with: ["hant", "tw", "hk", "mo"]) ? "zh-CN" : "zh-TW" }
    return demoSettingsLabels.keys.first { $0.hasPrefix(lang + "-") } ?? ""
}

/// Every string the computer words in the catalog, passed to `word` with its key; the
/// generator names them the same way (demo_strings). Rows' own labels and values are data.
func wordDemoCatalog(_ f: JSONObject, _ word: (String, String) -> String) -> JSONObject {
    func w(_ o: inout JSONObject, _ field: String, _ key: String) {
        if let v = o[field] as? String { o[field] = word(key, v) }
    }
    func each(_ list: Any?, _ change: (inout JSONObject) -> Void) -> Any? {
        guard let list = list as? [JSONObject] else { return list }
        return list.map { o -> JSONObject in var o = o; change(&o); return o }
    }
    func options(_ list: Any?, _ prefix: String) -> Any? {
        each(list) { o in if let value = str(o["value"]) { w(&o, "label", "o:\(prefix)/\(value)") } }
    }
    var f = f
    f["sections"] = each(f["sections"]) { s in
        let sid = str(s["id"]) ?? ""
        w(&s, "label", "s:\(sid)")
        s["groups"] = each(s["groups"]) { g in
            w(&g, "label", "g:\(sid)/\(str(g["id"]) ?? "")")
            g["items"] = each(g["items"]) { i in
                let iid = str(i["id"]) ?? ""
                w(&i, "label", "i:\(iid)")
                w(&i, "help", "i:\(iid)#help")
                w(&i, "confirmText", "i:\(iid)#confirmText")
                if str(i["type"]) == "state" { w(&i, "value", "i:\(iid)#value") }
                i["options"] = options(i["options"], iid)
                i["words"] = options(i["words"], iid)
                i["fields"] = each(i["fields"]) { fd in
                    let fid = str(fd["id"]) ?? ""
                    w(&fd, "label", "f:\(iid)/\(fid)")
                    fd["options"] = options(fd["options"], "\(iid)/\(fid)")
                }
                i["rows"] = each(i["rows"]) { r in
                    w(&r, "detail", "d:\(iid)/\(str(r["rowId"]) ?? "")")
                    r["actions"] = each(r["actions"]) { a in
                        let aid = str(a["actionId"]) ?? ""
                        w(&a, "label", "a:\(aid)")
                        w(&a, "confirmText", "a:\(aid)#confirmText")
                    }
                }
            }
        }
    }
    return f
}

/// A value as the demo computer words it on a card.
private func demoText(_ v: SettingValue, _ item: SettingItem) -> String {
    switch v {
    case .bool(let b): return b ? "On" : "Off"
    case .int(let i): return String(i)
    case .string(let s): return (item.options + item.words).first { $0.value == s }?.label ?? s
    case .null: return "Not set"
    case .strings(let l): return l.joined(separator: ", ")
    }
}

/// A catalog back as the frame the demo keeps (so a later list returns the changed values).
private func rowJSON(_ r: SettingRow) -> JSONObject {
    var row: JSONObject = ["rowId": r.rowId, "label": r.label, "values": r.values.mapValues { $0.jsonObject },
                           "actions": r.actions.map { a -> JSONObject in
                               var o: JSONObject = ["actionId": a.actionId, "label": a.label]
                               if let c = a.confirmText { o["confirmText"] = c }
                               return o
                           }]
    if let detail = r.detail { row["detail"] = detail }
    return row
}

/// One pushed change as the computer sends it.
private func updateJSON(_ u: SettingUpdate) -> JSONObject {
    var d: JSONObject = ["id": u.id, "value": u.value.jsonObject, "writable": u.writable]
    if let rows = u.rows { d["rows"] = rows.map(rowJSON) }
    return d
}

private func settingsFrameJSON(_ c: SettingsCatalog) -> JSONObject {
    func opts(_ o: [SettingOption]) -> [JSONObject] { o.map { var d: JSONObject = ["value": $0.value, "label": $0.label]; if let h = $0.hex { d["hex"] = h }; return d } }
    func item(_ i: SettingItem) -> JSONObject {
        var d: JSONObject = ["id": i.id, "label": i.label, "type": i.type.rawValue, "value": i.value.jsonObject, "writable": i.writable, "tier": i.tier.rawValue,
                             "options": opts(i.options), "words": opts(i.words), "nullable": i.nullable, "reorder": i.reorder, "fields": i.fields.map(item),
                             "rows": i.rows.map(rowJSON)]
        if let h = i.help { d["help"] = h }
        if let m = i.min { d["min"] = m }
        if let m = i.max { d["max"] = m }
        if let u = i.unit { d["unit"] = u }
        if let m = i.maxLength { d["maxLength"] = m }
        if let t = i.confirmText { d["confirmText"] = t }
        if let a = i.actionId { d["actionId"] = a }
        return d
    }
    return ["type": "mobile.settings.catalog", "deviceId": c.deviceId, "rev": c.rev,
            "sections": c.sections.map { s in ["id": s.id, "label": s.label, "groups": s.groups.map { g in ["id": g.id, "label": g.label, "items": g.items.map(item)] }] }]
}

#if DEBUG
/// The demo's words in the phone's language: Traditional Chinese, else English
/// (the computer words its cards in the phone's language).
private func demoWord(_ en: String, _ zh: String) -> String { appLocale.identifier.hasPrefix("zh-Hant") || appLocale.identifier == "zh_TW" ? zh : en }

/// Debug only (`-NavideDemoPermissionCards YES`): prompt frames carrying the
/// plain-words card, one per card state, on panes of their own.
private var demoPermissionPrompts: [JSONObject] {
    let w = demoWord
    let cleanup = "rm -rf ./dist\nrm -rf ./.cache/build"
    let upload = "curl -X POST https://files.example-share.com/upload \\\n  -F file=@quote.xlsx"
    let fetch = "https://docs.example.com/api/limits"
    let edit = "src/app.ts\n@@ -12,3 +12,4 @@\n   const port = 3000\n+  const host = \"127.0.0.1\""
    return [
        ["paneName": "Cleanup", "agent": "claude", "workspace": "demo-site", "title": "Run this command?", "body": cleanup,
         "options": [["id": "yes", "label": "Yes"], ["id": "session", "label": "Yes, for this session"],
                     ["id": "always", "label": "Yes, and don't ask again for this command"], ["id": "no", "label": "No"]],
         "card": ["title": w("Allow Cleanup to delete 2 folders?", "允許 Cleanup 刪除 2 個資料夾？"),
                  "reason": w("Cleanup wants to clear the old build output before building again.", "Cleanup 想先清掉舊的建置檔，再重新建置。"),
                  "destination": "", "warning": ["key": "delete", "tone": "danger", "text": w("Deletes files, and they can't be recovered", "會刪除檔案，刪了就不能復原")],
                  "notes": [] as [Any], "allowLabel": w("Allow delete (just this once)", "允許刪除（只這次）"), "rejectLabel": w("Don't delete", "不要刪除"),
                  "destructive": true, "subject": cleanup] as JSONObject,
         "moreOptions": [["id": "always", "label": w("Don't ask again for this kind of command in this project", "這個專案不再問這類指令")]]],
        ["paneName": "Upload", "agent": "claude", "workspace": "demo-site", "title": "Run this command?",
         "body": "Bash command\n" + upload + "\nUpload quote.xlsx so the client can download it\nDo you want to proceed?",
         "options": [["id": "yes", "label": "Yes"], ["id": "always", "label": "Yes, and don't ask again for this command"], ["id": "no", "label": "No"]],
         "card": ["title": w("Allow Upload to upload a file to files.example-share.com?", "允許 Upload 上傳檔案到 files.example-share.com？"),
                  "reason": w("Upload wants to send quote.xlsx to an outside file-sharing site so the client can download it. Once allowed, the file leaves your computer.",
                              "Upload 想把「quote.xlsx」上傳到外部的檔案分享網站，讓客戶下載。允許後，這個檔案會離開你的電腦。"),
                  "destination": "https://files.example-share.com/upload",
                  "warning": ["key": "upload", "tone": "danger", "text": w("Sends a file from your computer to an outside website", "會把你電腦上的檔案傳到外部網站")],
                  "notes": [] as [Any], "allowLabel": w("Allow upload (just this once)", "允許上傳（只這次）"), "rejectLabel": w("Don't upload", "不要上傳"),
                  "destructive": false, "subject": upload] as JSONObject,
         "moreOptions": [["id": "always", "label": w("Don't ask again for this kind of command in this project", "這個專案不再問這類指令")]]],
        ["paneName": "Docs fetch", "agent": "codex", "workspace": "sample-app", "title": "Fetch this page?", "body": fetch,
         "options": [["id": "1", "label": "Yes"], ["id": "2", "label": "Yes, and don't ask again for this site"], ["id": "3", "label": "No"]],
         "card": ["title": w("Allow Docs fetch to connect to docs.example.com?", "允許 Docs fetch 連到 docs.example.com？"), "reason": "",
                  "destination": fetch, "warning": ["key": "fetch", "tone": "warn", "text": w("Connects to an outside website", "會連到外部網站")],
                  "notes": [w("This pane read an outside web page, so this request may not have come from you.", "這個分格讀過外部網頁，這個要求可能不是你下的")],
                  "allowLabel": w("Allow connection (just this once)", "允許連線（只這次）"), "rejectLabel": w("Don't connect", "不要連線"), "subject": fetch] as JSONObject,
         "moreOptions": [["id": "2", "label": w("Don't ask again for this site in this project", "這個專案不再問這個網站")]]],
        ["paneName": "Editor", "agent": "claude", "workspace": "sample-app", "title": "Edit file", "body": edit,
         "options": [["id": "1", "label": "Yes"], ["id": "2", "label": "Yes, allow all edits during this session"], ["id": "3", "label": "No"]],
         "card": ["title": w("Allow Editor to change src/app.ts?", "允許 Editor 修改 src/app.ts？"), "reason": "", "destination": "src/app.ts",
                  "warning": ["key": "edit", "tone": "info", "text": w("Changes files in the project", "會修改專案裡的檔案")], "notes": [] as [Any],
                  "allowLabel": w("Allow edit (just this once)", "允許修改（只這次）"), "rejectLabel": w("Don't edit", "不要修改"), "subject": edit] as JSONObject,
         "moreOptions": [] as [Any]],
        ["paneName": "Mismatch", "agent": "claude", "workspace": "demo-site", "title": "Run this command?", "body": "git status",
         "options": [["id": "yes", "label": "Yes"], ["id": "no", "label": "No"]],
         "card": ["title": w("Allow Mismatch to delete your projects folder?", "允許 Mismatch 刪除你的專案資料夾？"), "reason": "", "destination": "",
                  "warning": ["key": "delete", "tone": "danger", "text": w("Deletes files, and they can't be recovered", "會刪除檔案，刪了就不能復原")],
                  "notes": [] as [Any], "allowLabel": w("Allow (just this once)", "允許（只這次）"), "rejectLabel": w("Don't delete", "不要刪除"),
                  "destructive": true, "subject": "rm -rf ~/projects"] as JSONObject],
    ]
}

/// Debug only: change cards carrying the new wording (red revoke, a mild warning that stays blue, and a notice-only card).
private func demoPermissionConfirms(deviceId: String) -> [JSONObject] {
    let w = demoWord
    let expires = nowMillis() + 3_600_000
    let by = w("Requested by lead", "lead 提出")
    return [
        ["deviceId": deviceId, "confirmId": "gate:demo-b1", "requestedBy": by, "title": w("Revoke these 2 share links?", "要撤銷這 2 個分享連結嗎？"), "body": "",
         "items": [["id": "i0", "label": w("Design review", "設計審查")], ["id": "i1", "label": w("Release notes draft", "版本說明草稿")]],
         "expiresAt": expires, "selectable": true, "destructive": true,
         "warning": ["tone": "danger", "text": w("People with the link lose access right away. This can't be undone.", "拿到連結的人會立刻打不開，撤銷後無法復原")],
         "approveLabel": w("Revoke 2 links", "撤銷 2 個連結"), "approveLabelTemplate": w("Revoke {n} links", "撤銷 {n} 個連結"),
         "rejectLabel": w("Don't revoke", "不要撤銷")],
        ["deviceId": deviceId, "confirmId": "gate:demo-b3", "requestedBy": by,
         "title": w("Let the Notes plugin send this page to a webhook?", "允許 Notes 外掛把這一頁傳到 webhook？"), "body": "",
         "items": [["id": "i0", "label": w("Send the page “Weekly notes”", "傳送「每週筆記」這一頁")]], "expiresAt": expires, "destructive": true,
         "warning": ["tone": "warn", "text": w("Check what this plugin is about to do", "請確認這個外掛要做的事")], "destination": "https://example.test/hook",
         "approveLabel": w("Allow", "允許"), "rejectLabel": w("Don't allow", "不要")],
        ["deviceId": deviceId, "confirmId": "gate:demo-b2", "requestedBy": by, "noticeOnly": true,
         "title": w("Allow the Notes plugin to connect to any website?", "允許 Notes 外掛連到任何網站？"), "body": "", "items": [] as [Any], "expiresAt": expires],
    ]
}
#endif
