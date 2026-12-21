import XCTest
@testable import Navide

/// The app's side of mobile-e2e/v1: a computer whose roster carries a signed encKey is pinned,
/// work and answers to it are sealed, its sealed prompts open, and nothing in the clear is taken from it.
@MainActor
final class AppModelE2ETests: XCTestCase {
    private var store: SecureStore!
    private var transport: RecordingTransport!
    private var model: AppModel!
    private let conversationStore = ConversationStore(url: FileManager.default.temporaryDirectory.appendingPathComponent("conversation-\(UUID().uuidString).json"))
    private let desktopSeed = sha256(utf8("app-e2e-tests desktop " + String(1)))
    private lazy var desktopKey = try! PhoneE2EKey(raw: sha256(utf8("app-e2e-tests desktop enc " + String(1))), createdAt: 1_766_200_000_000)
    private let pane = PaneSummary(name: "api", agentKey: "claude", status: "idle", awaitingKind: nil, workspace: "navide")

    override func setUp() async throws {
        store = SecureStore(service: "dev.navide.mobile.tests.\(UUID().uuidString)")
        transport = RecordingTransport()
        model = AppModel(transport: transport, store: store, widgets: WidgetSync(save: { _ in }, reload: {}), conversation: conversationStore,
                         makeTransport: { RecordingTransport() })
        let desk = PairedDesktop(deviceId: "desk-1", deviceName: "Desk", signingKey: toBase64Url(Ed25519.publicKey(seed: desktopSeed)))
        model.paired(Credential(phoneId: "phone-1", token: "fake-" + "token", desktops: [desk]))
        model.handle(.state(.online))
    }

    override func tearDown() async throws {
        conversationStore.clear()
        store.clearAll()
    }

    private func roster(e2e: DesktopEncKey?) -> TransportEvent {
        .roster([DesktopRoster(deviceId: "desk-1", deviceName: "Desk", panes: [pane], mobileProtocol: phoneMobileProtocol, e2e: e2e)])
    }

    private func published(at: Int64 = 1_766_200_000_000) -> DesktopEncKey {
        DesktopEncKey(encKey: desktopKey.encKey, encKeyAt: at,
                      sig: toBase64Url(Ed25519.sign(seed: desktopSeed, message: desktopEncKeyMessage(deviceId: "desk-1", encKey: desktopKey.encKey, encKeyAt: at))))
    }

    private func storedDesktop() -> PairedDesktop? {
        guard case .found(let all) = store.loadPairings() else { return nil }
        return all.first?.desktops.first
    }

    private func plainPrompt(_ id: String) -> Prompt {
        var p = Prompt(deviceId: "desk-1", workspace: "navide", paneName: "api", promptId: id, kind: .permission, title: "T", body: "",
                       options: [PromptOption(id: "1", label: "Yes")], allowText: false, multiSelect: false, allowKeys: false)
        p.plain = true
        return p
    }

    private func sealedPrompt(to key: PhoneE2EKey, promptId: String = "p1") throws -> String {
        let ctx = E2EContext(kind: .prompt, deviceId: "desk-1", phoneId: "phone-1", messageId: promptId, workspace: "navide", paneName: "api",
                             at: 1_766_300_000_000, kid: key.kid, extra: "permission")
        let sealed = try e2eSeal(utf8(#"{"title":"Secret title","body":"b","options":[{"id":"1","label":"Yes"}],"allowText":false,"multiSelect":false,"allowKeys":false}"#),
                                 to: key.encKey, context: ctx)
        var box = sealed.box
        box.sig = toBase64Url(Ed25519.sign(seed: desktopSeed, message: sealed.signedMessage))
        return encodeFrame(["type": "mobile.prompt", "deviceId": "desk-1", "workspace": "navide", "paneName": "api", "promptId": promptId,
                            "kind": "permission", "at": 1_766_300_000_000, "e2e": box.json])
    }

    func testAComputerWithASignedKeyIsPinnedAndEverythingToItIsSealed() throws {
        XCTAssertTrue(model.e2eOld.isEmpty, "no roster yet")
        model.handle(roster(e2e: published()))
        XCTAssertEqual(storedDesktop()?.isE2EPinned, true)
        XCTAssertEqual(storedDesktop()?.desktopEncKey, desktopKey.encKey)
        XCTAssertTrue(model.e2eOld.isEmpty)

        model.send(deviceId: "desk-1", pane: pane, text: "run the tests", mode: .queue)
        XCTAssertEqual(transport.dispatches.last?.encKey, desktopKey.encKey)

        // Sealed prompts open; plain ones from it are refused.
        model.handle(.sealed(.prompt, try sealedPrompt(to: try store.loadOrCreateE2EKey())))
        XCTAssertEqual(model.prompts.map(\.title), ["Secret title"])
        XCTAssertFalse(model.prompts[0].plain)
        model.handle(.promptOpened(plainPrompt("p2")))
        XCTAssertEqual(model.prompts.map(\.promptId), ["p1"])
        model.handle(.reply(PaneReply(replyId: "r1", deviceId: "desk-1", workspace: "navide", paneName: "api", inReplyTo: "", text: "x", at: 1, plain: true)))
        XCTAssertTrue(model.replies.isEmpty)

        model.answer(model.prompts[0], .option("1"))
        let answer = try XCTUnwrap(transport.answers.last)
        XCTAssertEqual(answer.encKey, desktopKey.encKey)
        XCTAssertEqual(answer.workspace, "navide")
        XCTAssertEqual(answer.paneName, "api")

    }

    func testAPinnedComputerWhoseRosterLosesItsKeyIsNotSentToAtAll() throws {
        model.handle(roster(e2e: published()))
        model.handle(.sealed(.prompt, try sealedPrompt(to: try store.loadOrCreateE2EKey())))
        let prompt = try XCTUnwrap(model.prompts.first)
        model.send(deviceId: "desk-1", pane: pane, text: "first", mode: .queue)
        XCTAssertEqual(transport.dispatches.count, 1)

        // The roster no longer carries the key (an older relay, or one that strips it).
        model.handle(roster(e2e: nil))
        XCTAssertEqual(storedDesktop()?.isE2EPinned, true, "the pin stays")
        XCTAssertEqual(storedDesktop()?.desktopEncKey, desktopKey.encKey)
        XCTAssertTrue(model.e2eOld.isEmpty, "never shown as an older computer")
        XCTAssertTrue(model.e2eBlocked("desk-1"))
        model.send(deviceId: "desk-1", pane: pane, text: "second", mode: .queue)
        XCTAssertEqual(transport.dispatches.count, 1, "nothing sent, sealed or in the clear")
        XCTAssertEqual(model.sent.first?.state, .failed)
        XCTAssertEqual(model.sent.first?.reason, e2eUnavailableReason)
        model.answer(prompt, .option("1"))
        XCTAssertTrue(transport.answers.isEmpty)
        XCTAssertEqual(model.answers[prompt.promptId]?.reason, e2eUnavailableReason)
        // A stale-key resend is not sent either.
        model.handle(.dispatch(msgKey: try XCTUnwrap(transport.dispatches.first?.msgKey), state: .rejected, reason: e2eStaleKeyReason))
        XCTAssertEqual(transport.dispatches.count, 1)

        // The key is back: sealed again.
        model.handle(roster(e2e: published()))
        XCTAssertFalse(model.e2eBlocked("desk-1"))
        model.send(deviceId: "desk-1", pane: pane, text: "third", mode: .queue)
        XCTAssertEqual(transport.dispatches.count, 2)
        XCTAssertEqual(transport.dispatches.last?.encKey, desktopKey.encKey)
    }

    func testABoxThatCannotBeOpenedShowsANoticeAndCannotBeAnswered() throws {
        model.handle(roster(e2e: published()))
        let other = try PhoneE2EKey(raw: sha256(utf8("another phone")), createdAt: 1)
        model.handle(.sealed(.prompt, try sealedPrompt(to: other)))
        let p = try XCTUnwrap(model.prompts.first)
        XCTAssertTrue(p.unreadable)
        XCTAssertEqual(p.title, "")
        model.answer(p, .option("1"))
        XCTAssertTrue(transport.answers.isEmpty)
    }

    func testASealedPromptWithPlainFieldsShowsNothing() throws {
        model.handle(roster(e2e: published()))
        var f = try XCTUnwrap(parseFrame(try sealedPrompt(to: try store.loadOrCreateE2EKey())))
        f["title"] = "Shown in the clear"
        model.handle(.sealed(.prompt, encodeFrame(f)))
        XCTAssertTrue(model.prompts.isEmpty, "a downgrade is dropped, not shown as a notice")
    }

    func testAStaleKeyIsSentOnceMoreUnderTheSameMsgKey() throws {
        model.handle(roster(e2e: published()))
        model.send(deviceId: "desk-1", pane: pane, text: "run", mode: .queue)
        let msgKey = try XCTUnwrap(transport.dispatches.first?.msgKey)
        model.handle(.dispatch(msgKey: msgKey, state: .rejected, reason: e2eStaleKeyReason))
        XCTAssertEqual(transport.dispatches.map(\.msgKey), [msgKey, msgKey])
        XCTAssertEqual(model.sent.first?.state, .pending)
        // Forged again: no third send, the rejection shows.
        model.handle(.dispatch(msgKey: msgKey, state: .rejected, reason: e2eStaleKeyReason))
        XCTAssertEqual(transport.dispatches.count, 2)
        XCTAssertEqual(model.sent.first?.state, .rejected)

        model.handle(.sealed(.prompt, try sealedPrompt(to: try store.loadOrCreateE2EKey())))
        model.answer(try XCTUnwrap(model.prompts.first), .option("1"))
        model.handle(.answer(promptId: "p1", state: .rejected, reason: e2eStaleKeyReason))
        model.handle(.answer(promptId: "p1", state: .rejected, reason: e2eStaleKeyReason))
        XCTAssertEqual(transport.answers.map(\.promptId), ["p1", "p1"])
        XCTAssertEqual(model.answers["p1"]?.state, .rejected)
    }

    func testAnOlderComputerIsReachedInTheClearAndSaysSo() throws {
        model.handle(roster(e2e: nil))
        XCTAssertEqual(model.e2eOld, ["desk-1"])
        XCTAssertEqual(storedDesktop()?.isE2EPinned, false)
        model.send(deviceId: "desk-1", pane: pane, text: "run", mode: .queue)
        XCTAssertNil(transport.dispatches.last?.encKey)
        model.handle(.promptOpened(plainPrompt("p2")))
        XCTAssertEqual(model.prompts.first?.plain, true)
        // A forged key is not taken.
        var forged = published()
        forged = DesktopEncKey(encKey: forged.encKey, encKeyAt: forged.encKeyAt + 1, sig: forged.sig)
        model.handle(roster(e2e: forged))
        XCTAssertEqual(model.e2eOld, ["desk-1"])
    }

    func testPlainFramesAreMarkedAndSealedOnesAreHandedToTheApp() throws {
        guard case .promptOpened(let p)? = sessionEvent(["type": "mobile.prompt", "deviceId": "d", "paneName": "a", "promptId": "p", "title": "T"]) else { return XCTFail() }
        XCTAssertTrue(p.plain)
        guard case .reply(let r)? = sessionEvent(["type": "mobile.reply", "deviceId": "d", "paneName": "a", "replyId": "r", "text": "t", "at": 5]) else { return XCTFail() }
        XCTAssertEqual(r.plain, true)
        let box: JSONObject = ["v": 1, "kid": "k", "epk": "e", "nonce": "n", "ct": "c", "sig": "s"]
        guard case .sealed(.prompt, let text)? = sessionEvent(["type": "mobile.prompt", "deviceId": "d", "paneName": "a", "promptId": "p", "e2e": box]) else { return XCTFail() }
        XCTAssertNotNil(parseFrame(text)?["e2e"])
        guard case .sealed(.reply, _)? = sessionEvent(["type": "mobile.reply", "deviceId": "d", "paneName": "a", "replyId": "r", "at": 5, "e2e": box]) else { return XCTFail() }
        // The roster's e2e entry is read.
        let parsed = parseRoster([["deviceId": "d", "panes": [], "e2e": ["v": 1, "encKey": "K", "encKeyAt": 7, "sig": "S"]]])
        XCTAssertEqual(parsed.first?.e2e, DesktopEncKey(encKey: "K", encKeyAt: 7, sig: "S"))
        XCTAssertNil(parseRoster([["deviceId": "d", "panes": [], "e2e": ["v": 2, "encKey": "K", "encKeyAt": 7, "sig": "S"]]]).first?.e2e)
    }
}

/// A transport that records what the app asks it to send.
final class RecordingTransport: Transport {
    private let emitter = Emitter()
    private(set) var dispatches: [DispatchRequest] = []
    private(set) var answers: [AnswerRequest] = []

    func pair(offer: PairOffer, keys: PhoneKeys, deviceName: String) async throws -> PairSession { throw PairErrorCode.network }
    func connect(_ credential: Credential) {}
    func disconnect() {}
    func subscribe(_ listener: @escaping (TransportEvent) -> Void) -> () -> Void { emitter.subscribe(listener) }
    func resume() {}
    func dispatch(_ request: DispatchRequest, keys: PhoneKeys) { dispatches.append(request) }
    func answer(_ request: AnswerRequest, keys: PhoneKeys) { answers.append(request) }
    func settings(_ request: SettingsRequest, keys: PhoneKeys?) {}
    func dispatchStatus(reqId: String, deviceId: String, msgKeys: [String]) {}
    func sendSigned(_ frames: [String]) {}
}
