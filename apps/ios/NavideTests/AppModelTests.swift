import XCTest
@testable import Navide

/// The demo computer end to end: pair, see panes, get prompts, send work and answer.
@MainActor
final class AppModelTests: XCTestCase {
    private var store: SecureStore!

    override func setUp() async throws {
        store = SecureStore(service: "dev.navide.mobile.tests.\(UUID().uuidString)")
    }

    private var conversationStore = ConversationStore(url: FileManager.default.temporaryDirectory.appendingPathComponent("conversation-\(UUID().uuidString).json"))

    override func tearDown() async throws {
        conversationStore.clear()
        store.clearAll()
    }

    private func waitUntil(_ timeout: TimeInterval = 10, _ condition: () -> Bool) async {
        let end = Date().addingTimeInterval(timeout)
        while !condition() && Date() < end { try? await Task.sleep(nanoseconds: 50_000_000) }
    }

    func testAComputerWhoseNavideIsTooOldIsNotPairedWith() async throws {
        let mock = MockTransport()
        mock.desktopProtocol = nil
        let model = AppModel(transport: mock, store: store, widgets: WidgetSync(save: { _ in }, reload: {}), conversation: conversationStore)
        let session = try await model.startPairing(mockOffer)
        do {
            _ = try await session.approved()
            XCTFail("paired with a computer whose Navide is too old")
        } catch {
            XCTAssertEqual(error as? PairErrorCode, .desktopTooOld)
        }
        XCTAssertNil(store.loadCredential())
    }

    func testNothingIsSentToAComputerWhoseNavideIsTooOldUntilItIsUpdated() async throws {
        let mock = MockTransport()
        mock.stepSeconds = 0.2
        let model = AppModel(transport: mock, store: store, widgets: WidgetSync(save: { _ in }, reload: {}), conversation: conversationStore)
        XCTAssertTrue(model.tooOld.isEmpty)
        model.paired(try await model.startPairing(mockOffer).approved())
        await waitUntil { model.connection == .online && !model.roster.isEmpty }
        XCTAssertTrue(model.tooOld.isEmpty)

        mock.desktopProtocol = nil
        await waitUntil { !model.tooOld.isEmpty }
        let desk = try XCTUnwrap(model.roster.first)
        XCTAssertEqual(model.tooOld, [desk.deviceId])
        // Viewing goes on: the panes and their prompts are still there.
        XCTAssertFalse(desk.panes.isEmpty)
        await waitUntil { !model.prompts.isEmpty }

        // Every request that needs the newer computer fails at once instead of waiting.
        let pane = try XCTUnwrap(desk.panes.first)
        model.send(deviceId: desk.deviceId, pane: pane, text: "run the tests", mode: .queue)
        XCTAssertEqual(model.sent.first?.state, .failed)
        XCTAssertEqual(model.sent.first?.reason, desktopTooOldReason)
        let prompt = try XCTUnwrap(model.prompts.first)
        model.answer(prompt, .option(prompt.options.first?.id ?? "1"))
        XCTAssertEqual(model.answers[prompt.promptId]?.state, .failed)
        model.setSetting(desk.deviceId, id: "x", value: .bool(true))
        XCTAssertEqual(model.settingResults[settingKey(desk.deviceId, "x")]?.state, "failed")
        model.createShareLink(desk.deviceId, target: "pane")
        XCTAssertEqual(model.settingResults[settingKey(desk.deviceId, shareCreateAction)]?.state, "failed")

        // Updated: the next roster lifts it by itself.
        mock.desktopProtocol = 1
        await waitUntil { model.tooOld.isEmpty }
        XCTAssertTrue(model.tooOld.isEmpty)
    }

    func testDemoPairingRosterPromptsAndRevoke() async throws {
        let mock = MockTransport()
        mock.stepSeconds = 0.2
        let model = AppModel(transport: mock, store: store, widgets: WidgetSync(save: { _ in }, reload: {}), conversation: conversationStore)
        XCTAssertEqual(model.phase, .unpaired)

        let session = try await model.startPairing(mockOffer)
        XCTAssertEqual(session.code.count, 6)
        model.paired(try await session.approved())
        XCTAssertEqual(model.phase, .paired)
        XCTAssertNotNil(store.loadCredential())

        await waitUntil { model.connection == .online && !model.roster.isEmpty }
        XCTAssertEqual(model.roster.first?.deviceName, "Studio Mac")
        await waitUntil { model.prompts.contains { $0.paneName == "Release notes" } }
        let notes = try XCTUnwrap(model.prompts.first { $0.paneName == "Release notes" })
        XCTAssertTrue(notes.multiSelect)

        model.answer(notes, .options(["1", "2"], text: "and docs"))
        await waitUntil { model.answers[notes.promptId]?.state == .delivered }
        XCTAssertEqual(model.answers[notes.promptId]?.state, .delivered)
        await waitUntil { !model.prompts.contains { $0.promptId == notes.promptId } }

        let desk = try XCTUnwrap(model.roster.first)
        let pane = try XCTUnwrap(desk.panes.first { $0.name == "API tests" })
        model.send(deviceId: desk.deviceId, pane: pane, text: "run the tests", mode: .queue)
        await waitUntil { model.replies.contains { $0.paneName == "API tests" } }
        XCTAssertEqual(model.sent.first?.state, .delivered)
        XCTAssertEqual(model.replies.first?.inReplyTo, model.sent.first?.msgKey)

        mock.simulateRevoke()
        await waitUntil { model.phase == .unpaired }
        XCTAssertTrue(model.revoked)
        XCTAssertNil(store.loadCredential())
    }

    func testABusyPaneQueuesOrIsInterrupted() async throws {
        let mock = MockTransport()
        let model = AppModel(transport: mock, store: store, widgets: WidgetSync(save: { _ in }, reload: {}), conversation: conversationStore)
        let session = try await model.startPairing(mockOffer)
        model.paired(try await session.approved())
        await waitUntil { !model.roster.isEmpty }
        let desk = try XCTUnwrap(model.roster.first)
        let docs = try XCTUnwrap(desk.panes.first { $0.name == "Docs writer" })
        XCTAssertEqual(paneState(docs), .busy)

        model.send(deviceId: desk.deviceId, pane: docs, text: "after this", mode: .queue)
        let queued = try XCTUnwrap(model.sent.first?.msgKey)
        await waitUntil { model.sent.first { $0.msgKey == queued }?.state == .queued }
        XCTAssertEqual(model.sent.first { $0.msgKey == queued }?.state, .queued)

        model.send(deviceId: desk.deviceId, pane: docs, text: "stop and do this", mode: .interrupt)
        let now = try XCTUnwrap(model.sent.first?.msgKey)
        XCTAssertEqual(model.sent.first?.mode, .interrupt)
        await waitUntil { model.sent.first { $0.msgKey == now }?.state == .delivered }
        XCTAssertEqual(model.sent.first { $0.msgKey == now }?.state, .delivered)
    }

    func testAnswersArePermanentOptionsAndKeys() async throws {
        let mock = MockTransport()
        mock.stepSeconds = 0.2
        let model = AppModel(transport: mock, store: store, widgets: WidgetSync(save: { _ in }, reload: {}), conversation: conversationStore)
        let session = try await model.startPairing(mockOffer)
        model.paired(try await session.approved())
        await waitUntil { model.prompts.contains { $0.paneName == "Migrations" } }
        let migrations = try XCTUnwrap(model.prompts.first { $0.paneName == "Migrations" })
        XCTAssertTrue(migrations.allowKeys)
        model.answer(migrations, .keys(["Down", "Enter"]))
        await waitUntil { model.answers[migrations.promptId]?.state == .delivered }
        XCTAssertEqual(model.answers[migrations.promptId]?.state, .delivered)

        await waitUntil(20) { model.prompts.contains { $0.paneName == "Refactor" } }
        let refactor = try XCTUnwrap(model.prompts.first { $0.paneName == "Refactor" })
        model.answer(refactor, .option("always"))
        await waitUntil { model.answers[refactor.promptId]?.state == .delivered }
        XCTAssertEqual(model.answers[refactor.promptId]?.state, .delivered)
    }

    func testPairingErrorsFromTheDemoComputer() async {
        let model = AppModel(transport: MockTransport(), store: store, widgets: WidgetSync(save: { _ in }, reload: {}), conversation: conversationStore)
        do {
            _ = try await model.startPairing(PairOffer(desktopId: "x", desktopKey: mockOffer.desktopKey, desktopNonce: "n", code: "rate-limited"))
            XCTFail("expected an error")
        } catch {
            XCTAssertEqual(error as? PairErrorCode, .rateLimited)
        }
    }

    /// A Keychain that cannot be read right now, as when the phone is locked.
    private struct LockedKeychain: KeychainBackend {
        func copyMatching(_ query: [String: Any], _ result: inout AnyObject?) -> OSStatus { errSecInteractionNotAllowed }
        func add(_ attributes: [String: Any]) -> OSStatus { errSecInteractionNotAllowed }
        func update(_ query: [String: Any], _ attributes: [String: Any]) -> OSStatus { errSecInteractionNotAllowed }
        func delete(_ query: [String: Any]) -> OSStatus { errSecInteractionNotAllowed }
    }

    func testALockedPhoneSendsNothingAndSaysSo() async {
        let model = AppModel(transport: MockTransport(), store: SecureStore(service: "s", keychain: LockedKeychain()), widgets: WidgetSync(save: { _ in }, reload: {}), conversation: conversationStore)
        do {
            _ = try await model.startPairing(mockOffer)
            XCTFail("paired without a key")
        } catch {
            XCTAssertEqual(error as? PairErrorCode, .keyUnavailable)
        }

        let pane = PaneSummary(name: "Docs writer", agentKey: "claude", status: "idle", awaitingKind: nil, workspace: "w")
        model.send(deviceId: "d", pane: pane, text: "hi", mode: .queue)
        XCTAssertEqual(model.sent.first?.state, .failed)
        XCTAssertEqual(model.sent.first?.reason, keyUnavailableReason)

        let prompt = Prompt(deviceId: "d", workspace: "w", paneName: "Docs writer", promptId: "p1", kind: .question, title: "t", body: "", options: [PromptOption(id: "1", label: "Yes")], allowText: false, multiSelect: false, allowKeys: false)
        model.answer(prompt, .option("1"))
        XCTAssertEqual(model.answers["p1"]?.state, .failed)
    }

    func testAShareLinkComesBackSealedAndOpensOnlyAfterApproval() async throws {
        let mock = MockTransport()
        mock.stepSeconds = 60
        let model = AppModel(transport: mock, store: store, widgets: WidgetSync(save: { _ in }, reload: {}), conversation: conversationStore)
        model.paired(try await model.startPairing(mockOffer).approved())
        await waitUntil { model.connection == .online }
        let d = try XCTUnwrap(model.credential?.desktops.first?.deviceId)
        model.loadSettings(d)
        await waitUntil { model.settings[d] != nil }
        let create = try XCTUnwrap(model.settings[d]?.item(shareCreateAction))
        XCTAssertEqual(create.choices.count, 3)
        let key = settingKey(d, shareCreateAction)

        // Rejected: no link.
        model.createShareLink(d, target: create.choices[0].value)
        await waitUntil { !model.confirms.isEmpty }
        model.answerConfirm(try XCTUnwrap(model.confirms.first), .reject)
        await waitUntil { model.confirms.isEmpty && model.settingResults[key]?.state == "rejected" }
        XCTAssertNil(model.shareLinks[key])

        // Approved: the link arrives sealed to this request's key and opens here.
        model.createShareLink(d, target: create.choices[1].value)
        await waitUntil { !model.confirms.isEmpty }
        XCTAssertNil(model.shareLinks[key])
        model.answerConfirm(try XCTUnwrap(model.confirms.first), .approve)
        await waitUntil { model.shareLinks[key] != nil }
        XCTAssertTrue(try XCTUnwrap(model.shareLinks[key]).hasPrefix("https://share.navide.dev/s/demo-"))
    }

    func testSettingsFromTheDemoComputer() async throws {
        let mock = MockTransport()
        mock.stepSeconds = 60
        let model = AppModel(transport: mock, store: store, widgets: WidgetSync(save: { _ in }, reload: {}), conversation: conversationStore)
        model.paired(try await model.startPairing(mockOffer).approved())
        await waitUntil { model.connection == .online }
        let d = try XCTUnwrap(model.credential?.desktops.first?.deviceId)
        model.loadSettings(d)
        await waitUntil { model.settings[d] != nil }
        let catalog = try XCTUnwrap(model.settings[d])
        XCTAssertFalse(try XCTUnwrap(catalog.item("guard.enabled")).writable)

        // Tier a: applied at once.
        model.setSetting(d, id: "agentTeam.resources.alerts", value: .bool(false))
        await waitUntil { model.settings[d]?.item("agentTeam.resources.alerts")?.value == .bool(false) }
        XCTAssertEqual(model.settings[d]?.item("agentTeam.resources.alerts")?.value, .bool(false))

        // Tier b: a card, answered on the phone.
        model.setSetting(d, id: "agent_message_log.retention_days", value: .int(90))
        await waitUntil { !model.confirms.isEmpty }
        XCTAssertEqual(model.settingResults[settingKey(d, "agent_message_log.retention_days")]?.state, "needs_confirm")
        model.answerConfirm(try XCTUnwrap(model.confirms.first), .approve)
        await waitUntil { model.confirms.isEmpty }
        XCTAssertEqual(model.settings[d]?.item("agent_message_log.retention_days")?.value, .int(90))

        // A list: rename a row field and reorder.
        model.setSetting(d, id: rowFieldId("cli_profiles", "label"), rowId: "r1", value: .string("Main"))
        await waitUntil { model.settings[d]?.item("cli_profiles")?.rows.first?.label == "Main" }
        model.setSetting(d, id: "cli_profiles", value: .strings(["r2", "r1", "r3"]))
        await waitUntil { model.settings[d]?.item("cli_profiles")?.rows.first?.rowId == "r2" }
        XCTAssertEqual(model.settings[d]?.item("cli_profiles")?.rows.map(\.rowId), ["r2", "r1", "r3"])

        // An action reports its message.
        model.runAction(d, actionId: "updates.check")
        await waitUntil { model.settingResults[settingKey(d, "updates.check")]?.state == "done" }
        XCTAssertNotNil(model.settingResults[settingKey(d, "updates.check")]?.message)
    }

    func testTheDemoComputerWordsItsSettingsInTheAppLanguage() async throws {
        let saved = UserDefaults.standard.string(forKey: AppLanguage.storageKey)
        defer { UserDefaults.standard.set(saved, forKey: AppLanguage.storageKey) }
        UserDefaults.standard.set(AppLanguage.traditionalChinese.rawValue, forKey: AppLanguage.storageKey)
        let mock = MockTransport()
        mock.stepSeconds = 60
        let model = AppModel(transport: mock, store: store, widgets: WidgetSync(save: { _ in }, reload: {}), conversation: conversationStore)
        model.paired(try await model.startPairing(mockOffer).approved())
        await waitUntil { model.connection == .online }
        let d = try XCTUnwrap(model.credential?.desktops.first?.deviceId)
        model.loadSettings(d)
        await waitUntil { model.settings[d] != nil }
        XCTAssertEqual(model.settings[d]?.sections.first?.label, "一般")
        XCTAssertEqual(model.settings[d]?.sections.last?.label, "更新")

        // Picked English: the next read is the file's own words.
        UserDefaults.standard.set(AppLanguage.english.rawValue, forKey: AppLanguage.storageKey)
        model.loadSettings(d)
        await waitUntil { model.settings[d]?.sections.first?.label == "General" }
        XCTAssertEqual(model.settings[d]?.sections.last?.label, "Updates")
    }

    func testANoticeOnlyCardIsNeverAnsweredFromThePhone() {
        let model = AppModel(transport: StatusTransport(), store: store, widgets: WidgetSync(save: { _ in }, reload: {}), conversation: conversationStore)
        var card = ConfirmCard(deviceId: "d1", confirmId: "gate:n", title: "T", body: "", items: [], expiresAt: nowMillis() + 600_000)
        card.noticeOnly = true
        model.handle(.confirmOpened(card))
        model.answerConfirm(card, .approve)
        model.answerConfirm(card, .reject)
        XCTAssertNil(model.settingResults["gate:n"])
        XCTAssertEqual(model.confirms.map(\.confirmId), ["gate:n"])
    }

    func testACardSentAgainUnderItsIdReplacesItInPlace() {
        let model = AppModel(transport: StatusTransport(), store: store, widgets: WidgetSync(save: { _ in }, reload: {}), conversation: conversationStore)
        let far = nowMillis() + 600_000
        func card(_ id: String, _ title: String) -> ConfirmCard { ConfirmCard(deviceId: "d1", confirmId: id, title: title, body: "", items: [], expiresAt: far) }
        model.handle(.confirmOpened(card("gate:a", "A")))
        model.handle(.confirmOpened(card("gate:b", "B")))
        // The computer reconnects and sends every open card again.
        model.handle(.confirmOpened(card("gate:a", "A again")))
        model.handle(.confirmOpened(card("gate:b", "B")))
        XCTAssertEqual(model.confirms.map(\.confirmId), ["gate:a", "gate:b"])
        XCTAssertEqual(model.confirms.first?.title, "A again")
    }

    func testARejectedOrExpiredCardSaysNothingChangedAndLeavesTheCount() async throws {
        let mock = MockTransport()
        mock.stepSeconds = 60
        let model = AppModel(transport: mock, store: store, widgets: WidgetSync(save: { _ in }, reload: {}), conversation: conversationStore)
        model.paired(try await model.startPairing(mockOffer).approved())
        await waitUntil { model.connection == .online }
        let d = try XCTUnwrap(model.credential?.desktops.first?.deviceId)
        model.loadSettings(d)
        await waitUntil { model.settings[d] != nil }

        // Rejected on the phone: the card goes, the row says nothing changed.
        let rejected = settingKey(d, "agent_message_log.retention_days")
        model.setSetting(d, id: "agent_message_log.retention_days", value: .int(90))
        await waitUntil { !model.confirms.isEmpty }
        XCTAssertEqual(model.waitingConfirms(), 1)
        model.answerConfirm(try XCTUnwrap(model.confirms.first), .reject)
        await waitUntil { model.confirms.isEmpty }
        XCTAssertEqual(model.settingResults[rejected]?.state, "rejected")
        XCTAssertEqual(settingResultText(try XCTUnwrap(model.settingResults[rejected])), L("settings_state_rejected"))
        XCTAssertTrue(settingResultFailed(try XCTUnwrap(model.settingResults[rejected])))

        // Past its time: not counted, then gone, and its row says so.
        model.setSetting(d, id: "agent_message_log.retention_days", value: .int(30))
        await waitUntil { !model.confirms.isEmpty }
        let card = try XCTUnwrap(model.confirms.first)
        XCTAssertEqual(model.waitingConfirms(now: card.expiresAt - 1), 1)
        XCTAssertEqual(model.waitingConfirms(now: card.expiresAt), 0)
        model.expireConfirms(now: card.expiresAt - 1)
        XCTAssertEqual(model.confirms.count, 1)
        model.expireConfirms(now: card.expiresAt)
        XCTAssertTrue(model.confirms.isEmpty)
        XCTAssertEqual(model.settingResults[rejected]?.state, "expired")
        XCTAssertEqual(settingResultText(try XCTUnwrap(model.settingResults[rejected])), L("settings_state_expired"))
    }

    func testResultLinesInRedOnlyWhenNothingHappened() {
        for state in ["pending", "needs_confirm", "applied", "unchanged", "approved", "done", "started"] {
            XCTAssertFalse(settingResultFailed(SettingsResult(reqId: "r", state: state)), state)
        }
        for state in ["refused", "failed", "offline", "rejected", "expired", "gone"] {
            XCTAssertTrue(settingResultFailed(SettingsResult(reqId: "r", state: state)), state)
        }
        XCTAssertEqual(settingResultText(SettingsResult(reqId: "r", state: "refused", reason: "bad_signature")), L("settings_reason_bad_signature"))
    }

    func testSentMessagesAndRepliesSurviveARestartAndGoOnUnpair() async throws {
        let mock = MockTransport()
        mock.stepSeconds = 60
        let model = AppModel(transport: mock, store: store, widgets: WidgetSync(save: { _ in }, reload: {}), conversation: conversationStore)
        model.paired(try await model.startPairing(mockOffer).approved())
        await waitUntil { model.connection == .online && !model.roster.isEmpty }
        let d = try XCTUnwrap(model.roster.first)
        let pane = try XCTUnwrap(d.panes.first { $0.name == "API tests" })
        model.send(deviceId: d.deviceId, pane: pane, text: "run the suite", mode: .queue)
        await waitUntil { !model.replies.isEmpty }
        model.transport.disconnect()

        let again = AppModel(transport: MockTransport(), store: store, widgets: WidgetSync(save: { _ in }, reload: {}), conversation: conversationStore)
        XCTAssertEqual(again.sent.map(\.text), ["run the suite"])
        XCTAssertEqual(again.sent.first?.state, .delivered)
        XCTAssertEqual(again.replies.map(\.inReplyTo), [model.sent.first?.msgKey])
        again.unpair()
        XCTAssertEqual(conversationStore.load(), ConversationStore.Saved(sent: [], replies: []))
    }

    func testAPairLinkStartsPairingAndOncePairedPairsAnotherComputer() async throws {
        let model = AppModel(transport: MockTransport(), store: store, widgets: WidgetSync(save: { _ in }, reload: {}), conversation: conversationStore)
        model.offerLink(try XCTUnwrap(URL(string: "https://example.com/pair")))
        XCTAssertNil(model.linkedOffer)
        let link = try XCTUnwrap(URL(string: "navide://pair?v=1&d=desk&k=" + String(repeating: "A", count: 43) + "&n=nonce&c=code&name=Studio%20Mac"))
        model.offerLink(link)
        XCTAssertEqual(model.linkedOffer?.desktopId, "desk")
        XCTAssertEqual(model.linkedOffer?.displayName, "Studio Mac")
        XCTAssertEqual(model.takeLinkedOffer()?.code, "code")
        XCTAssertNil(model.linkedOffer)

        model.paired(try await model.startPairing(mockOffer).approved())
        model.offerLink(link)
        XCTAssertEqual(model.linkedOffer?.desktopId, "desk")
    }

    /// Records status questions and lets the test answer them.
    private final class StatusTransport: Transport {
        var listener: ((TransportEvent) -> Void)?
        var asked: [(reqId: String, deviceId: String, msgKeys: [String])] = []
        func pair(offer: PairOffer, keys: PhoneKeys, deviceName: String) async throws -> PairSession { throw PairErrorCode.network }
        func connect(_ credential: Credential) { connectedWith = credential; connects += 1 }
        func disconnect() { disconnected = true }
        var connects = 0
        func subscribe(_ listener: @escaping (TransportEvent) -> Void) -> () -> Void { self.listener = listener; return {} }
        func resume() {}
        var dispatched: [String] = []
        func dispatch(_ request: DispatchRequest, keys: PhoneKeys) { dispatched.append(request.deviceId) }
        var answered: [String] = []
        func answer(_ request: AnswerRequest, keys: PhoneKeys) { answered.append(request.deviceId) }
        var reads: [String] = []
        var readFrom: [String] = []
        func settings(_ request: SettingsRequest, keys: PhoneKeys?) {
            if case .list(let reqId, let deviceId) = request { reads.append(reqId); readFrom.append(deviceId) }
        }
        func dispatchStatus(reqId: String, deviceId: String, msgKeys: [String]) { asked.append((reqId, deviceId, msgKeys)) }
        var connectedWith: Credential?
        var disconnected = false
        var signedSent: [String] = []
        func sendSigned(_ frames: [String]) { signedSent += frames }
    }

    private func sending(_ key: String, _ device: String, _ state: DispatchState = .pending) -> SentMessage {
        SentMessage(msgKey: key, paneKey: "\(device)\u{0}w\u{0}p", text: key, mode: .queue, state: state, at: 1)
    }

    func testUnpairingTellsEveryComputerEvenAfterARestart() throws {
        let old = Credential(phoneId: "p", token: "fake-" + "t", desktops: [PairedDesktop(deviceId: "d1", deviceName: "A", signingKey: "k"),
                                                                            PairedDesktop(deviceId: "d2", deviceName: "B", signingKey: "k")])
        store.saveCredential(old)
        var senders: [StatusTransport] = []
        let make: () -> Transport = { let t = StatusTransport(); senders.append(t); return t }
        let model = AppModel(transport: StatusTransport(), store: store, widgets: WidgetSync(save: { _ in }, reload: {}),
                             conversation: conversationStore, makeTransport: make)
        model.unpairFromPhone()

        // Cleared at once; only the old credential and the signed notices are kept.
        XCTAssertNil(model.credential)
        XCTAssertNil(store.loadCredential())
        let pending = try XCTUnwrap(store.loadPendingUnpairs().first)
        XCTAssertEqual(pending.credential, old)
        XCTAssertEqual(pending.notices.map(\.deviceId), ["d1", "d2"])
        let sender = try XCTUnwrap(senders.last)
        XCTAssertEqual(sender.connectedWith, old)
        XCTAssertTrue(sender.signedSent.isEmpty)

        // Sent once the session is ready, signed then; each one the relay accepts is dropped.
        sender.listener?(.state(.online))
        XCTAssertEqual(sender.signedSent.compactMap { str(parseFrame($0)?["reqId"]) }, pending.notices.map(\.reqId))
        // Another computer's or another request's acceptance changes nothing.
        sender.listener?(.unpairAccepted(reqId: pending.notices[0].reqId, deviceId: "d2"))
        sender.listener?(.unpairAccepted(reqId: "other", deviceId: "d1"))
        XCTAssertEqual(store.loadPendingUnpairs().first?.notices.count, 2)
        sender.listener?(.unpairAccepted(reqId: pending.notices[0].reqId, deviceId: "d1"))
        XCTAssertEqual(store.loadPendingUnpairs().first?.notices.map(\.deviceId), ["d2"])

        // A restart sends what is left, then keeps nothing.
        let restarted = AppModel(transport: StatusTransport(), store: store, widgets: WidgetSync(save: { _ in }, reload: {}),
                                 conversation: conversationStore, makeTransport: make)
        let again = try XCTUnwrap(senders.last)
        XCTAssertFalse(again === sender)
        again.listener?(.state(.online))
        XCTAssertEqual(again.signedSent.compactMap { str(parseFrame($0)?["reqId"]) }, [pending.notices[1].reqId])
        again.listener?(.unpairAccepted(reqId: pending.notices[1].reqId, deviceId: "d2"))
        XCTAssertTrue(store.loadPendingUnpairs().isEmpty)
        XCTAssertTrue(again.disconnected)
        withExtendedLifetime(restarted) {}
    }

    func testALostConnectionKeepsTheNoticesToSendAgain() throws {
        store.saveCredential(Credential(phoneId: "p", token: "fake-" + "t", desktops: [PairedDesktop(deviceId: "d1", deviceName: "A", signingKey: "k")]))
        var senders: [StatusTransport] = []
        let model = AppModel(transport: StatusTransport(), store: store, widgets: WidgetSync(save: { _ in }, reload: {}),
                             conversation: conversationStore, makeTransport: { let t = StatusTransport(); senders.append(t); return t })
        model.unpairFromPhone()
        let sender = try XCTUnwrap(senders.last)
        sender.listener?(.state(.online))
        XCTAssertEqual(sender.signedSent.count, 1)
        // Dropped before any acceptance (network, timeout, server restart): kept, and sent again once ready.
        sender.listener?(.state(.reconnecting))
        sender.listener?(.state(.offline))
        XCTAssertEqual(store.loadPendingUnpairs().first?.notices.map(\.deviceId), ["d1"])
        XCTAssertFalse(sender.disconnected)
        sender.listener?(.state(.online))
        XCTAssertEqual(sender.signedSent.count, 2)
        XCTAssertEqual(store.loadPendingUnpairs().first?.notices.map(\.deviceId), ["d1"])
    }

    func testANoticeTheRelayCouldNotStoreIsKeptAndSentAgain() async throws {
        store.saveCredential(Credential(phoneId: "p", token: "fake-" + "t", desktops: [PairedDesktop(deviceId: "d1", deviceName: "A", signingKey: "k")]))
        var senders: [StatusTransport] = []
        let model = AppModel(transport: StatusTransport(), store: store, widgets: WidgetSync(save: { _ in }, reload: {}),
                             conversation: conversationStore, makeTransport: { let t = StatusTransport(); senders.append(t); return t })
        model.unpairRetrySeconds = 0.05
        model.unpairFromPhone()
        let sender = try XCTUnwrap(senders.last)
        sender.listener?(.state(.online))
        let reqId = try XCTUnwrap(store.loadPendingUnpairs().first?.notices.first?.reqId)
        sender.listener?(sessionEvent(["type": "error", "code": "unavailable", "reqId": reqId])!)
        XCTAssertEqual(store.loadPendingUnpairs().first?.notices.map(\.reqId), [reqId])
        await waitUntil { sender.signedSent.count == 2 }
        XCTAssertEqual(sender.signedSent.compactMap { str(parseFrame($0)?["reqId"]) }, [reqId, reqId])
        XCTAssertFalse(sender.disconnected)
    }

    func testOnly4401VoidsTheSession() {
        XCTAssertTrue(sessionVoided(code: 4401))
        // Every other close is a lost connection, 1000 (sent with "unpaired" or not) included.
        for code in [1000, 1001, 1006, 1011, 1012, 4000] { XCTAssertFalse(sessionVoided(code: code), "\(code)") }
    }

    func testEachOldCredentialKeepsItsOwnNoticesUntilItsSessionCloses() throws {
        var senders: [StatusTransport] = []
        let make: () -> Transport = { let t = StatusTransport(); senders.append(t); return t }
        let model = AppModel(transport: StatusTransport(), store: store, widgets: WidgetSync(save: { _ in }, reload: {}),
                             conversation: conversationStore, makeTransport: make)
        // Unpaired from A while offline, paired with B, unpaired from B: both are still to be told.
        model.paired(Credential(phoneId: "pa", token: "fake-" + "a", desktops: [PairedDesktop(deviceId: "A", deviceName: "A", signingKey: "k")]))
        model.unpairFromPhone()
        model.paired(Credential(phoneId: "pb", token: "fake-" + "b", desktops: [PairedDesktop(deviceId: "B", deviceName: "B", signingKey: "k")]))
        model.unpairFromPhone()
        XCTAssertEqual(Set(store.loadPendingUnpairs().map(\.credential.phoneId)), ["pa", "pb"])
        XCTAssertEqual(senders.compactMap(\.connectedWith?.phoneId), ["pa", "pb"])

        // The relay closes B's session as unpaired: B is done, A is kept.
        senders[1].listener?(.revoked(deviceId: nil))
        XCTAssertEqual(store.loadPendingUnpairs().map(\.credential.phoneId), ["pa"])
        XCTAssertTrue(senders[1].disconnected)
        XCTAssertFalse(senders[0].disconnected)
    }

    func testSettingsAreShownOnlyWhenSignedByThePairedComputer() throws {
        let seed = sha256(utf8("app-model-tests-" + String(7)))
        func view(_ reqId: String, rev: Int, label: String, seed s: [UInt8]? = nil) -> TransportEvent {
            let body = encodeFrame(["rev": rev, "sections": [["id": "general", "label": label, "groups": [["id": "g", "label": "", "items": [
                ["id": "a", "label": "A", "type": "bool", "value": true, "writable": true, "tier": "a"]]]]]]])
            let sig = toBase64Url(Ed25519.sign(seed: s ?? seed, message: settingsViewMessage(verb: "mobile.settings.catalog", deviceId: "d1", phoneId: "p", reqId: reqId, body: body)))
            return .settingsView(SignedView(verb: "mobile.settings.catalog", deviceId: "d1", reqId: reqId, body: body, sig: sig))
        }
        store.saveCredential(Credential(phoneId: "p", token: "fake-" + "t",
                                        desktops: [PairedDesktop(deviceId: "d1", deviceName: "A", signingKey: toBase64Url(Ed25519.publicKey(seed: seed)))]))
        let t = StatusTransport()
        let model = AppModel(transport: t, store: store, widgets: WidgetSync(save: { _ in }, reload: {}), conversation: conversationStore)

        // Signed by another key, with nothing verified yet: nothing shown, only that it can't be confirmed.
        model.handle(view("q0", rev: 5, label: "Forged", seed: sha256(utf8("relay"))))
        XCTAssertNil(model.settings["d1"])
        XCTAssertTrue(model.unconfirmedSettings.contains("d1"))

        model.loadSettings("d1")
        model.handle(view(try XCTUnwrap(t.reads.last), rev: 5, label: "General"))
        XCTAssertEqual(model.settings["d1"]?.sections.first?.label, "General")
        XCTAssertFalse(model.unconfirmedSettings.contains("d1"))

        // A catalog nobody here asked for is dropped, older or newer (a replay); one answering this phone's read is taken.
        model.handle(view("someone-else", rev: 3, label: "Old"))
        model.handle(view("someone-else", rev: 8, label: "Replayed"))
        XCTAssertEqual(model.settings["d1"]?.rev, 5)
        model.loadSettings("d1")
        model.handle(view(try XCTUnwrap(t.reads.last), rev: 3, label: "Reread"))
        XCTAssertEqual(model.settings["d1"]?.sections.first?.label, "Reread")

        // A change is taken only above every rev taken so far (a replay or an old push is dropped).
        func change(_ rev: Int, _ value: Bool) -> TransportEvent {
            let body = encodeFrame(["rev": rev, "items": [["id": "a", "value": value, "writable": true]]])
            let sig = toBase64Url(Ed25519.sign(seed: seed, message: settingsViewMessage(verb: "mobile.settings.changed", deviceId: "d1", phoneId: "p", reqId: "", body: body)))
            return .settingsView(SignedView(verb: "mobile.settings.changed", deviceId: "d1", reqId: "", body: body, sig: sig))
        }
        model.handle(change(4, false))
        XCTAssertEqual(model.settings["d1"]?.item("a")?.value, .bool(true))
        model.handle(change(20, false))
        XCTAssertEqual(model.settings["d1"]?.item("a")?.value, .bool(false))
        model.handle(change(20, true))
        model.handle(change(12, true))
        XCTAssertEqual(model.settings["d1"]?.item("a")?.value, .bool(false))

        // A forged view later never replaces what was verified.
        model.handle(view("q9", rev: 9, label: "Forged", seed: sha256(utf8("relay"))))
        XCTAssertEqual(model.settings["d1"]?.sections.first?.label, "Reread")
        XCTAssertFalse(model.unconfirmedSettings.contains("d1"))
    }

    func testAfterARestartTheComputerSaysWhatBecameOfSendingMessages() throws {
        store.saveCredential(Credential(phoneId: "p", token: "fake-" + "t", desktops: [PairedDesktop(deviceId: "d1", deviceName: "A", signingKey: "k")]))
        let many = (0..<55).map { sending("m\($0)", "d1") }
        conversationStore.save(.init(sent: many + [sending("x", "d2"), sending("done", "d1", .delivered)], replies: []))
        let t = StatusTransport()
        let model = AppModel(transport: t, store: store, widgets: WidgetSync(save: { _ in }, reload: {}), conversation: conversationStore)
        model.handle(.state(.online))

        // One question per computer, at most 50 keys each; delivered ones are not asked about.
        XCTAssertEqual(t.asked.map(\.msgKeys.count).sorted(), [1, 5, 50])
        XCTAssertFalse(t.asked.flatMap(\.msgKeys).contains("done"))

        let d1 = t.asked.filter { $0.deviceId == "d1" }
        let first = try XCTUnwrap(d1.first { $0.msgKeys.count == 50 })
        model.handle(.dispatchStatuses(reqId: first.reqId, items: [
            DispatchStatus(msgKey: "m0", state: .delivered),
            DispatchStatus(msgKey: "m1", state: .failed, reason: "not_found"),
            DispatchStatus(msgKey: "m2", state: .unsure),
        ]))
        let state = { (k: String) in model.sent.first { $0.msgKey == k }?.state }
        XCTAssertEqual(state("m0"), .delivered)
        XCTAssertEqual(state("m1"), .failed)
        XCTAssertEqual(state("m2"), .unsure)

        // An offline computer: its messages become unsure.
        let d2 = try XCTUnwrap(t.asked.first { $0.deviceId == "d2" })
        model.handle(.settingsResult(SettingsResult(reqId: d2.reqId, state: "offline", reason: "desktop_offline")))
        XCTAssertEqual(state("x"), .unsure)

        // Asked once: a later reconnect does not ask about answered ones again.
        t.asked = []
        model.handle(.state(.online))
        XCTAssertFalse(t.asked.flatMap(\.msgKeys).contains("m0"))
        XCTAssertFalse(t.asked.flatMap(\.msgKeys).contains("x"))
    }

    // MARK: - More than one computer

    private func pairing(_ n: String, sameAccount: Bool? = nil) -> Credential {
        var c = Credential(phoneId: "phone-" + n, token: "fake-" + n, desktops: [PairedDesktop(deviceId: "d" + n, deviceName: "Desk " + n, signingKey: "k" + n)])
        c.sameAccount = sameAccount
        return c
    }

    private func prompt(_ deviceId: String, _ promptId: String) -> Prompt {
        Prompt(deviceId: deviceId, workspace: "w", paneName: "p", promptId: promptId, kind: .question, title: "t", body: "",
               options: [], allowText: true, multiSelect: false, allowKeys: false)
    }

    private func roster(_ n: String, _ status: String = "running") -> [DesktopRoster] {
        [DesktopRoster(deviceId: "d" + n, deviceName: "Desk " + n, panes: [PaneSummary(name: "p" + n, agentKey: "claude", status: status, awaitingKind: nil, workspace: "w")],
                       mobileProtocol: phoneMobileProtocol)]
    }

    /// A model with these pairings stored: the main connection and the ones it opened.
    private func multi(_ stored: [Credential]) -> (AppModel, StatusTransport, () -> [StatusTransport]) {
        store.savePairings(stored)
        var made: [StatusTransport] = []
        let main = StatusTransport()
        let model = AppModel(transport: main, store: store, widgets: WidgetSync(save: { _ in }, reload: {}), conversation: conversationStore,
                             makeTransport: { let t = StatusTransport(); made.append(t); return t })
        return (model, main, { made })
    }

    func testOnePairingIsOneConnectionAsBefore() {
        let (model, main, made) = multi([pairing("1")])
        XCTAssertEqual(model.pairings.count, 1)
        XCTAssertEqual(main.connectedWith?.phoneId, "phone-1")
        XCTAssertTrue(made().isEmpty)
    }

    func testPairingAnotherComputerAddsAConnectionAndLeavesTheFirstAlone() throws {
        let (model, main, made) = multi([pairing("1")])
        model.paired(pairing("2"))
        XCTAssertEqual(model.pairings.map(\.phoneId), ["phone-1", "phone-2"])
        XCTAssertEqual(store.loadPairings(), .found([pairing("1"), pairing("2")]))
        XCTAssertEqual(main.connects, 1)
        XCTAssertFalse(main.disconnected)
        XCTAssertEqual(made().count, 1)
        XCTAssertEqual(made().first?.connectedWith?.phoneId, "phone-2")
        XCTAssertEqual(model.desktops.map(\.deviceId), ["d1", "d2"])
    }

    func testEachComputerIsReachedOverItsOwnConnection() throws {
        let (model, main, made) = multi([pairing("1"), pairing("2")])
        let second = try XCTUnwrap(made().first)
        main.listener?(.state(.online))
        second.listener?(.state(.online))
        main.listener?(.roster(roster("1")))
        second.listener?(.roster(roster("2")))
        let pane2 = try XCTUnwrap(model.roster.first { $0.deviceId == "d2" }?.panes.first)
        model.send(deviceId: "d2", pane: pane2, text: "hi", mode: .queue)
        model.answer(prompt("d2", "q"), .text("yes"))
        model.loadSettings("d2")
        model.loadSettings("d1")
        XCTAssertEqual(second.dispatched, ["d2"])
        XCTAssertEqual(second.answered, ["d2"])
        XCTAssertEqual(second.readFrom, ["d2"])
        XCTAssertEqual(main.readFrom, ["d1"])
        XCTAssertTrue(main.dispatched.isEmpty)
    }

    func testTheRostersAreMergedEachComputerOnce() throws {
        let (model, main, made) = multi([pairing("1"), pairing("2")])
        let second = try XCTUnwrap(made().first)
        main.listener?(.roster(roster("1")))
        second.listener?(.roster(roster("2") + roster("1")))
        XCTAssertEqual(model.roster.map(\.deviceId), ["d1", "d2"])
    }

    func testALostConnectionTouchesOnlyItsComputer() throws {
        let (model, main, made) = multi([pairing("1"), pairing("2")])
        let second = try XCTUnwrap(made().first)
        main.listener?(.state(.online))
        second.listener?(.state(.online))
        second.listener?(.promptOpened(prompt("d2", "q2")))
        main.listener?(.promptOpened(prompt("d1", "q1")))
        second.listener?(.state(.reconnecting))
        XCTAssertEqual(model.connection, .online)
        XCTAssertTrue(model.isOnline("d1"))
        XCTAssertFalse(model.isOnline("d2"))
        XCTAssertEqual(model.prompts.map(\.promptId), ["q1"])
    }

    func testAComputerThatRemovesThePhoneTakesOnlyItsPairing() throws {
        let (model, main, made) = multi([pairing("1"), pairing("2"), pairing("3")])
        let links = made()
        // Always the connection's own credential (4401): a computer the relay names is ignored.
        links[0].listener?(.revoked(deviceId: "d3"))
        XCTAssertEqual(model.pairings.map(\.phoneId), ["phone-1", "phone-3"])
        XCTAssertEqual(store.loadPairings(), .found([pairing("1"), pairing("3")]))
        XCTAssertEqual(model.revokedComputers, ["Desk 2"])
        XCTAssertEqual(model.phase, .paired)
        XCTAssertFalse(model.revoked)
        XCTAssertFalse(main.disconnected)
    }

    func testTheLastComputerRemovingThePhoneNeedsAnotherComputer() {
        let widgets = AgentWidgetStore()
        defer { widgets.saveNeedsAnotherComputer(false) }
        widgets.saveNeedsAnotherComputer(false)
        let (model, main, _) = multi([pairing("1")])
        main.listener?(.revoked(deviceId: nil))
        XCTAssertEqual(model.phase, .unpaired)
        XCTAssertTrue(model.revoked)
        XCTAssertTrue(widgets.needsAnotherComputer())
        XCTAssertEqual(store.loadPairings(), .none)
    }

    func testUnpairingTheFirstOfTwoComputersByThePhoneNeedsNoOtherComputer() {
        let widgets = AgentWidgetStore()
        defer { widgets.saveNeedsAnotherComputer(false) }
        widgets.saveNeedsAnotherComputer(false)
        let (model, _, _) = multi([pairing("1"), pairing("2")])
        model.unpairFromPhone()
        XCTAssertEqual(model.phase, .unpaired)
        XCTAssertFalse(widgets.needsAnotherComputer())
        XCTAssertEqual(store.loadPendingUnpairs().map(\.credential.phoneId), ["phone-1", "phone-2"])
    }

    func testUnpairingOneComputerTellsItAndKeepsTheOthers() throws {
        let (model, main, made) = multi([pairing("1"), pairing("2")])
        let second = try XCTUnwrap(made().first)
        model.unpairComputer("phone-2")
        XCTAssertEqual(model.pairings.map(\.phoneId), ["phone-1"])
        XCTAssertTrue(second.disconnected)
        XCTAssertFalse(main.disconnected)
        XCTAssertEqual(store.loadPendingUnpairs().map(\.credential.phoneId), ["phone-2"])
        XCTAssertTrue(model.revokedComputers.isEmpty)
        XCTAssertFalse(model.revoked)
        // The last one: the phone is unpaired as before.
        model.unpairComputer("phone-1")
        XCTAssertEqual(model.phase, .unpaired)
        XCTAssertEqual(store.loadPendingUnpairs().map(\.credential.phoneId), ["phone-2", "phone-1"])
    }

    // Unpairing one computer (plan app_c53e82, section 10, phase 3), as on Android.

    func testAfterUnpairingOneComputerTheOtherKeepsItsRosterDispatchAndSettings() throws {
        let (model, main, made) = multi([pairing("1"), pairing("2")])
        let second = try XCTUnwrap(made().first)
        main.listener?(.state(.online))
        second.listener?(.state(.online))
        main.listener?(.roster(roster("1")))
        second.listener?(.roster(roster("2")))
        model.unpairComputer("phone-2")
        XCTAssertTrue(second.disconnected)
        XCTAssertFalse(main.disconnected)
        XCTAssertEqual(model.roster.map(\.deviceId), ["d1"])
        // The other computer's roster still comes through.
        main.listener?(.roster(roster("1", "idle")))
        XCTAssertEqual(model.roster.first?.panes.first?.status, "idle")
        // Dispatch and settings go to it on its connection; the one unpaired gets nothing more.
        let pane = try XCTUnwrap(model.roster.first?.panes.first)
        model.send(deviceId: "d1", pane: pane, text: "hi", mode: .queue)
        model.loadSettings("d1")
        XCTAssertEqual(main.dispatched, ["d1"])
        XCTAssertEqual(main.readFrom, ["d1"])
        XCTAssertTrue(second.dispatched.isEmpty)
        XCTAssertTrue(second.readFrom.isEmpty)
        XCTAssertFalse(model.revoked)
        XCTAssertEqual(model.phase, .paired)
    }

    func testUnpairingTheComputerThatCarriesTheWidgetsHandsThemToAnotherPairing() throws {
        let (model, main, made, _) = widgetMulti([pairing("1", sameAccount: true), pairing("2", sameAccount: true)])
        let second = try XCTUnwrap(made().first)
        main.listener?(.state(.online))
        second.listener?(.state(.online))
        main.listener?(.widget(readyOnAccount))
        main.listener?(.widget(#"{"type":"mobile.widgets","reqId":"r","cursor":7}"#))
        main.signedSent = []
        model.unpairComputer("phone-1")
        // The second pairing carries the widgets now, on the main connection, from the same cursor.
        XCTAssertEqual(model.pairings.map(\.phoneId), ["phone-2"])
        XCTAssertEqual(model.widgetPhoneId, "phone-2")
        XCTAssertEqual(main.connectedWith?.phoneId, "phone-2")
        main.listener?(.state(.online))
        main.listener?(.widget(readyOnAccount))
        let sync = widgetFrames(main)
        XCTAssertEqual(sync.map { str($0["type"]) }, ["mobile.widgets.sync"])
        XCTAssertEqual(millis(sync.first?["cursor"]), 7)
        // The unpaired computer is no longer pinned for the widgets.
        XCTAssertEqual(model.widgetLink?.sync.desktops().map(\.deviceId), ["d2"])
    }

    func testEarlierNoticesAreStillSentAfterUnpairingOneAndANewPairingIsLeftAlone() throws {
        store.savePendingUnpairs([PendingUnpair(credential: pairing("0"))])
        var senders: [StatusTransport] = []
        store.savePairings([pairing("1"), pairing("2")])
        let main = StatusTransport()
        let model = AppModel(transport: main, store: store, widgets: WidgetSync(save: { _ in }, reload: {}), conversation: conversationStore,
                             makeTransport: { let t = StatusTransport(); senders.append(t); return t })
        model.unpairComputer("phone-2")
        XCTAssertEqual(store.loadPendingUnpairs().map(\.credential.phoneId), ["phone-0", "phone-2"])
        // Each goes with its own credential and names only its own computer.
        for phoneId in ["phone-0", "phone-2"] {
            let sender = try XCTUnwrap(senders.last { $0.connectedWith?.phoneId == phoneId })
            sender.listener?(.state(.online))
            XCTAssertEqual(sender.signedSent.compactMap { str(parseFrame($0)?["deviceId"]) }, [phoneId == "phone-0" ? "d0" : "d2"])
        }
        // The pairing left is untouched.
        XCTAssertEqual(model.pairings.map(\.phoneId), ["phone-1"])
        XCTAssertEqual(store.loadPairings(), .found([pairing("1")]))
        XCTAssertFalse(main.disconnected)
    }

    func testANoticeEndsOnlyWhenAcceptedOrTheHelloIsRefused() throws {
        store.saveCredential(Credential(phoneId: "p", token: "fake-" + "t", desktops: [PairedDesktop(deviceId: "d1", deviceName: "A", signingKey: "k")]))
        var senders: [StatusTransport] = []
        let model = AppModel(transport: StatusTransport(), store: store, widgets: WidgetSync(save: { _ in }, reload: {}),
                             conversation: conversationStore, makeTransport: { let t = StatusTransport(); senders.append(t); return t })
        model.unpairFromPhone()
        let sender = try XCTUnwrap(senders.last)
        sender.listener?(.state(.online))
        // The computer removing the phone proves nothing about the notice: kept for the next start.
        sender.listener?(.revoked(deviceId: "d1"))
        XCTAssertEqual(store.loadPendingUnpairs().first?.notices.map(\.deviceId), ["d1"])
        XCTAssertTrue(sender.disconnected)
        // At the next start the hello is refused (4401): the relay already ended it.
        let restarted = AppModel(transport: StatusTransport(), store: store, widgets: WidgetSync(save: { _ in }, reload: {}),
                                 conversation: conversationStore, makeTransport: { let t = StatusTransport(); senders.append(t); return t })
        let again = try XCTUnwrap(senders.last)
        XCTAssertFalse(again === sender)
        again.listener?(.revoked(deviceId: nil))
        XCTAssertTrue(store.loadPendingUnpairs().first?.notices.isEmpty ?? true)
        withExtendedLifetime(restarted) {}
    }

    func testPairingTheSameComputerAgainReplacesTheOldPairingAndUnpairsIt() throws {
        let (model, main, made) = multi([pairing("1"), pairing("2")])
        var again = pairing("1")
        again = Credential(phoneId: "phone-1b", token: "fake-" + "1b", desktops: again.desktops)
        model.paired(again)
        XCTAssertEqual(model.pairings.map(\.phoneId), ["phone-1b", "phone-2"])
        XCTAssertEqual(model.desktops.map(\.deviceId), ["d1", "d2"])
        XCTAssertEqual(main.connectedWith?.phoneId, "phone-1b")
        XCTAssertEqual(store.loadPendingUnpairs().map(\.credential.phoneId), ["phone-1"])
        XCTAssertEqual(made().first?.connectedWith?.phoneId, "phone-2")
    }

    func testTheSignInMovesToAComputerOnTheSignedInAccount() throws {
        let widgets = AgentWidgetStore()
        defer { widgets.saveNeedsAnotherComputer(false) }
        widgets.saveNeedsAnotherComputer(false)
        let (model, main, made) = multi([pairing("1"), pairing("2")])
        XCTAssertEqual(model.widgetPhoneId, "phone-1")
        main.listener?(.widget(#"{"type":"mobile.ready","signedIn":true,"paired":true,"sameAccount":false}"#))
        // The main connection now carries the second pairing; the first gets one of its own.
        XCTAssertEqual(model.widgetPhoneId, "phone-2")
        XCTAssertEqual(main.connectedWith?.phoneId, "phone-2")
        XCTAssertEqual(made().last?.connectedWith?.phoneId, "phone-1")
        if case .found(let all) = store.loadPairings() { XCTAssertEqual(all.map(\.sameAccount), [false, nil]) } else { XCTFail("not stored") }
        XCTAssertFalse(widgets.needsAnotherComputer())
        // Neither is: the phone needs to pair another computer, and stays where it is.
        main.listener?(.widget(#"{"type":"mobile.ready","signedIn":true,"paired":true,"sameAccount":false}"#))
        XCTAssertTrue(widgets.needsAnotherComputer())
        XCTAssertEqual(model.widgetPhoneId, "phone-2")
    }

    func testALockedKeychainLeavesTheAppLoadingAndWritesNothing() {
        struct Locked: KeychainBackend {
            func copyMatching(_ query: [String: Any], _ result: inout AnyObject?) -> OSStatus { errSecInteractionNotAllowed }
            func add(_ attributes: [String: Any]) -> OSStatus { XCTFail("written while locked"); return errSecInteractionNotAllowed }
            func update(_ query: [String: Any], _ attributes: [String: Any]) -> OSStatus { XCTFail("written while locked"); return errSecInteractionNotAllowed }
            func delete(_ query: [String: Any]) -> OSStatus { XCTFail("deleted while locked"); return errSecInteractionNotAllowed }
        }
        let model = AppModel(transport: StatusTransport(), store: SecureStore(service: "s", keychain: Locked()),
                             widgets: WidgetSync(save: { _ in }, reload: {}), conversation: conversationStore)
        XCTAssertEqual(model.phase, .loading)
        XCTAssertTrue(model.pairings.isEmpty)
    }

    // MARK: - Agent widgets across pairings

    /// A model signed in to Navide Cloud (holding K when `key`), its widget store in a folder of its own.
    private func widgetMulti(_ stored: [Credential], key: Bool = true) -> (AppModel, StatusTransport, () -> [StatusTransport], AgentWidgetStore) {
        store.savePairings(stored)
        if key { store.saveWidgetKey(HeldWidgetKey(k: randomBytes(32), ke: 1, accountSignPub: "acct", certified: [:])) }
        let widgetStore = AgentWidgetStore(directory: FileManager.default.temporaryDirectory.appendingPathComponent("widgets-\(UUID().uuidString)"))
        var made: [StatusTransport] = []
        let main = StatusTransport()
        let model = AppModel(transport: main, store: store, widgets: WidgetSync(save: { _ in }, reload: {}), conversation: conversationStore,
                             makeTransport: { let t = StatusTransport(); made.append(t); return t }, widgetStore: widgetStore)
        model.cloudSignedIn = { true }
        return (model, main, { made }, widgetStore)
    }

    private let readyOnAccount = #"{"type":"mobile.ready","signedIn":true,"paired":true,"sameAccount":true}"#
    /// What a connection without the account token is told.
    private let readyWithoutAccount = #"{"type":"mobile.ready","signedIn":false,"paired":true}"#

    private func widgetFrames(_ t: StatusTransport) -> [JSONObject] {
        t.signedSent.compactMap(parseFrame).filter { (str($0["type"]) ?? "").hasPrefix("mobile.widget") }
    }

    func testWithTwoPairingsOfTheAccountWidgetFramesGoOverOneConnectionOnly() throws {
        let (model, main, made, _) = widgetMulti([pairing("1", sameAccount: true), pairing("2", sameAccount: true)])
        let second = try XCTUnwrap(made().first)
        main.listener?(.state(.online))
        second.listener?(.state(.online))
        main.listener?(.widget(readyOnAccount))
        second.listener?(.widget(readyWithoutAccount))
        XCTAssertEqual(widgetFrames(main).map { str($0["type"]) }, ["mobile.widgets.sync"])
        XCTAssertTrue(second.signedSent.isEmpty)
        // Nor is anything that comes over the other one taken.
        second.listener?(.widget(#"{"type":"mobile.widgets","reqId":"r","cursor":9}"#))
        XCTAssertEqual(model.widgetLink?.sync.state.cursor, 0)
    }

    func testWhenTheWidgetConnectionIsLostAnotherOfTheAccountTakesOverFromTheSameCursor() throws {
        let (model, main, made, _) = widgetMulti([pairing("1"), pairing("2")])
        let second = try XCTUnwrap(made().first)
        main.listener?(.state(.online))
        second.listener?(.state(.online))
        main.listener?(.widget(readyOnAccount))
        main.listener?(.widget(#"{"type":"mobile.widgets","reqId":"r","cursor":7}"#))
        main.signedSent = []
        main.listener?(.state(.reconnecting))
        // The main connection now carries the second pairing; the first gets one of its own.
        XCTAssertEqual(model.widgetPhoneId, "phone-2")
        XCTAssertEqual(main.connectedWith?.phoneId, "phone-2")
        XCTAssertTrue(second.disconnected)
        let first = try XCTUnwrap(made().last)
        XCTAssertEqual(first.connectedWith?.phoneId, "phone-1")
        main.listener?(.state(.online))
        main.listener?(.widget(readyOnAccount))
        // It goes on from where the lost one was: nothing again, nothing skipped.
        let sync = widgetFrames(main)
        XCTAssertEqual(sync.map { str($0["type"]) }, ["mobile.widgets.sync"])
        XCTAssertEqual(millis(sync.first?["cursor"]), 7)
        XCTAssertNil(sync.first?["reset"])
        // The first one back: the sync stays where it is, and nothing goes over the first.
        first.listener?(.state(.online))
        first.listener?(.widget(readyWithoutAccount))
        XCTAssertEqual(model.widgetPhoneId, "phone-2")
        XCTAssertTrue(first.signedSent.isEmpty)
    }

    func testALostWidgetConnectionStaysWhenNoOtherOfTheAccountIsUp() throws {
        let (model, main, made, _) = widgetMulti([pairing("1"), pairing("2", sameAccount: false)])
        let second = try XCTUnwrap(made().first)
        main.listener?(.state(.online))
        second.listener?(.state(.online))
        main.listener?(.state(.reconnecting))
        XCTAssertEqual(model.widgetPhoneId, "phone-1")
        XCTAssertEqual(main.connects, 1)
    }

    func testALostWidgetConnectionGoesToOneConnectingWhenNoneOfTheAccountIsOnline() throws {
        let (model, main, made, _) = widgetMulti([pairing("1"), pairing("2", sameAccount: false), pairing("3")])
        let links = made()
        main.listener?(.state(.online))
        links[0].listener?(.state(.online))
        links[1].listener?(.state(.connecting))
        main.listener?(.state(.reconnecting))
        XCTAssertEqual(model.widgetPhoneId, "phone-3")
        XCTAssertEqual(main.connectedWith?.phoneId, "phone-3")
    }

    func testPairingAnotherComputerSignedOutOrWithoutKAsksForNoReset() throws {
        let (model, main, _, _) = widgetMulti([pairing("1", sameAccount: true)])
        model.cloudSignedIn = { false }
        model.paired(pairing("2"))
        XCTAssertNil(model.widgetLink?.sync.state.resetNext)
        XCTAssertTrue(widgetFrames(main).isEmpty)
        store.clearAll()
        let (noKey, _, _, _) = widgetMulti([pairing("1", sameAccount: true)], key: false)
        noKey.paired(pairing("2"))
        XCTAssertNil(noKey.widgetLink?.sync.state.resetNext)
    }

    func testOnlyTheComputersOfTheAccountArePinnedForTheWidgets() {
        let (model, _, _, _) = widgetMulti([pairing("1", sameAccount: true), pairing("2", sameAccount: false), pairing("3")])
        XCTAssertEqual(model.widgetLink?.sync.desktops().map(\.deviceId), ["d1", "d3"])
    }

    func testANewComputerOfTheAccountIsCaughtUpFromScratch() throws {
        let (model, main, _, _) = widgetMulti([pairing("1", sameAccount: true)])
        main.listener?(.state(.online))
        main.listener?(.widget(readyOnAccount))
        main.signedSent = []
        model.paired(pairing("2"))
        let sync = widgetFrames(main)
        XCTAssertEqual(sync.map { str($0["type"]) }, ["mobile.widgets.sync"])
        XCTAssertEqual(sync.first?["reset"] as? Bool, true)
        XCTAssertEqual(model.widgetLink?.sync.desktops().map(\.deviceId), ["d1", "d2"])
    }

    func testAConnectionOfAnotherAccountSendsNoWidgetFrame() throws {
        let (model, main, _, _) = widgetMulti([pairing("1"), pairing("2")])
        main.listener?(.state(.online))
        main.listener?(.widget(#"{"type":"mobile.ready","signedIn":true,"paired":true,"sameAccount":false}"#))
        main.listener?(.state(.online))
        main.listener?(.widget(#"{"type":"mobile.ready","signedIn":true,"paired":true,"sameAccount":false}"#))
        // Neither is: the sync stays, and says hello again without the account token.
        XCTAssertEqual(model.widgetPhoneId, "phone-2")
        XCTAssertEqual(main.connectedWith?.phoneId, "phone-2")
        XCTAssertEqual(main.connectedWith?.sameAccount, false)
        main.listener?(.state(.online))
        main.listener?(.widget(#"{"type":"mobile.ready","signedIn":true,"paired":true,"sameAccount":false}"#))
        model.widgetLink?.tick()
        XCTAssertTrue(widgetFrames(main).isEmpty)
    }

    func testPairingAnotherComputerOfTheAccountEndsNeedingOne() throws {
        let (model, main, _, widgetStore) = widgetMulti([pairing("1")], key: false)
        main.listener?(.state(.online))
        main.listener?(.widget(#"{"type":"mobile.ready","signedIn":true,"paired":true,"sameAccount":false}"#))
        XCTAssertTrue(widgetStore.needsAnotherComputer())
        main.signedSent = []
        let computer = FakeComputer()
        model.paired(Credential(phoneId: "phone-new", token: "fake-" + "new", desktops: [computer.desktop]))
        XCTAssertEqual(model.widgetPhoneId, "phone-new")
        main.listener?(.state(.online))
        main.listener?(.widget(readyOnAccount))
        let request = try XCTUnwrap(widgetFrames(main).last)
        XCTAssertEqual(str(request["type"]), "mobile.widgetKey.request")
        XCTAssertEqual(str(request["deviceId"]), computer.deviceId)
        main.listener?(.widget(encodeFrame(computer.grant(request, phoneId: "phone-new"))))
        let sync = try XCTUnwrap(widgetFrames(main).last)
        XCTAssertEqual(str(sync["type"]), "mobile.widgets.sync")
        XCTAssertEqual(sync["reset"] as? Bool, true)
        XCTAssertTrue(widgetStore.needsAnotherComputer())
        main.listener?(.widget(#"{"type":"mobile.widgets","reqId":"r","cursor":1,"reset":true}"#))
        XCTAssertFalse(widgetStore.needsAnotherComputer())
        XCTAssertEqual(model.widgetLink?.sync.status, .current)
    }
}
