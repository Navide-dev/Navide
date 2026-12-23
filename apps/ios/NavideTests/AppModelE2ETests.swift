import Security
import XCTest
@testable import Navide

/// The app's side of mobile-e2e/v1: a computer whose roster carries a signed encKey is pinned,
/// work and answers to it are sealed, its sealed prompts open, and nothing in the clear is taken from it.
@MainActor
final class AppModelE2ETests: XCTestCase {
    private var store: SecureStore!
    private var transport: RecordingTransport!
    private var model: AppModel!
    private let replySeen = ReplySeenStore(url: FileManager.default.temporaryDirectory.appendingPathComponent("reply-seen-\(UUID().uuidString).json"))
    private let conversationStore = ConversationStore(url: FileManager.default.temporaryDirectory.appendingPathComponent("conversation-\(UUID().uuidString).json"))
    private let desktopSeed = sha256(utf8("app-e2e-tests desktop " + String(1)))
    private lazy var desktopKey = try! PhoneE2EKey(raw: sha256(utf8("app-e2e-tests desktop enc " + String(1))), createdAt: 1_766_200_000_000)
    private let pane = PaneSummary(name: "api", agentKey: "claude", status: "idle", awaitingKind: nil, workspace: "navide")

    /// The system Keychain, with reads of chosen items failing as on a locked phone.
    private final class ToggleKeychain: KeychainBackend {
        var failing = Set<String>()
        var added: [String] = []
        private let system = SystemKeychain()
        private func account(_ q: [String: Any]) -> String { q[kSecAttrAccount as String] as? String ?? "" }
        func copyMatching(_ query: [String: Any], _ result: inout AnyObject?) -> OSStatus {
            failing.contains(account(query)) ? errSecInteractionNotAllowed : system.copyMatching(query, &result)
        }
        func add(_ attributes: [String: Any]) -> OSStatus {
            added.append(account(attributes))
            return failing.contains(account(attributes)) ? errSecInteractionNotAllowed : system.add(attributes)
        }
        func update(_ query: [String: Any], _ attributes: [String: Any]) -> OSStatus {
            failing.contains(account(query)) ? errSecInteractionNotAllowed : system.update(query, attributes)
        }
        func delete(_ query: [String: Any]) -> OSStatus { system.delete(query) }
    }
    private let keychain = ToggleKeychain()

    override func setUp() async throws {
        store = SecureStore(service: "dev.navide.mobile.tests.\(UUID().uuidString)", keychain: keychain)
        transport = RecordingTransport()
        model = AppModel(transport: transport, store: store, widgets: WidgetSync(save: { _ in }, reload: {}), conversation: conversationStore,
                         makeTransport: { RecordingTransport() }, replySeen: replySeen)
        let desk = PairedDesktop(deviceId: "desk-1", deviceName: "Desk", signingKey: toBase64Url(Ed25519.publicKey(seed: desktopSeed)))
        model.paired(Credential(phoneId: "phone-1", token: "fake-" + "token", desktops: [desk]))
        model.handle(.state(.online))
    }

    override func tearDown() async throws {
        conversationStore.clear()
        replySeen.clear()
        store.clearAll()
        // Items set aside (".unreadable-<ts>") are not in clearAll: everything of this test's service goes.
        _ = SecItemDelete([kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: store.service] as CFDictionary)
    }

    private func roster(e2e: DesktopEncKey?) -> TransportEvent {
        .roster([DesktopRoster(deviceId: "desk-1", deviceName: "Desk", panes: [pane], mobileProtocol: phoneMobileProtocol, e2e: e2e)])
    }

    private lazy var rotatedKey = try! PhoneE2EKey(raw: sha256(utf8("app-e2e-tests desktop enc " + String(2))), createdAt: 1_766_300_000_000)

    private func published(_ key: PhoneE2EKey? = nil, at: Int64 = 1_766_200_000_000) -> DesktopEncKey {
        let encKey = (key ?? desktopKey).encKey
        return DesktopEncKey(encKey: encKey, encKeyAt: at,
                             sig: toBase64Url(Ed25519.sign(seed: desktopSeed, message: desktopEncKeyMessage(deviceId: "desk-1", encKey: encKey, encKeyAt: at))))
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

    /// A sealed reply from desk-1; `tamperCt` makes one signed by the computer that does not open,
    /// `forge` one signed by someone else.
    private func sealedReply(_ replyId: String, text: String, tamperCt: Bool = false, forge: Bool = false) throws -> String {
        let at = nowMillis()
        let ctx = E2EContext(kind: .reply, deviceId: "desk-1", phoneId: "phone-1", messageId: replyId, workspace: "navide", paneName: "api",
                             at: at, kid: try store.loadOrCreateE2EKey().kid, extra: "m1")
        let sealed = try e2eSeal(utf8(#"{"text":"\#(text)"}"#), to: try store.loadOrCreateE2EKey().encKey, context: ctx)
        var box = sealed.box
        if tamperCt {
            var ct = try XCTUnwrap(strictBase64Url(box.ct))
            ct[0] ^= 1
            box.ct = toBase64Url(ct)
        }
        let seed = forge ? sha256(utf8("someone else")) : desktopSeed
        box.sig = toBase64Url(Ed25519.sign(seed: seed, message: e2eSignedMessage(.d2p, aad: sealed.aad, epk: box.epk, nonce: box.nonce, ct: box.ct)))
        return encodeFrame(["type": "mobile.reply", "deviceId": "desk-1", "workspace": "navide", "paneName": "api", "replyId": replyId,
                            "inReplyTo": "m1", "at": at, "e2e": box.json])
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

    func testABoxSignedByTheComputerThatCannotBeOpenedShowsANoticeAndCannotBeAnswered() throws {
        model.handle(roster(e2e: published()))
        var f = try XCTUnwrap(parseFrame(try sealedPrompt(to: try store.loadOrCreateE2EKey())))
        var box = try XCTUnwrap(E2EBox(json: f["e2e"]))
        var ct = try XCTUnwrap(strictBase64Url(box.ct))
        ct[0] ^= 1
        box.ct = toBase64Url(ct)
        let aad = e2eAAD(E2EContext(kind: .prompt, deviceId: "desk-1", phoneId: "phone-1", messageId: "p1", workspace: "navide", paneName: "api",
                                    at: 1_766_300_000_000, kid: box.kid, extra: "permission"))
        box.sig = toBase64Url(Ed25519.sign(seed: desktopSeed, message: e2eSignedMessage(.d2p, aad: aad, epk: box.epk, nonce: box.nonce, ct: box.ct)))
        f["e2e"] = box.json
        model.handle(.sealed(.prompt, encodeFrame(f)))
        let p = try XCTUnwrap(model.prompts.first)
        XCTAssertTrue(p.unreadable)
        XCTAssertEqual(p.title, "")
        model.answer(p, .option("1"))
        XCTAssertTrue(transport.answers.isEmpty)
    }

    func testAFrameNotVerifiedAsTheComputersShowsNothing() throws {
        model.handle(roster(e2e: published()))
        // Signed by the computer but for a kid this phone does not hold (kid mismatch): the signature
        // is never checked, so it is dropped without a notice (spec 1.6, 5.3).
        let other = try PhoneE2EKey(raw: sha256(utf8("another phone")), createdAt: 1)
        let frame = try sealedPrompt(to: other)
        let desk = try XCTUnwrap(storedDesktop())
        guard case .failure(.staleKey) = openPromptFrame(try XCTUnwrap(parseFrame(frame)), phoneId: "phone-1", desktop: desk,
                                                         keys: [try store.loadOrCreateE2EKey()]) else { return XCTFail("not a kid mismatch") }
        model.handle(.sealed(.prompt, frame))
        XCTAssertTrue(model.prompts.isEmpty)
        let replyId = "r-\(UUID().uuidString)"
        var r = try XCTUnwrap(parseFrame(try sealedReply(replyId, text: "x")))
        var box = try XCTUnwrap(E2EBox(json: r["e2e"]))
        box.kid = other.kid
        r["e2e"] = box.json
        model.handle(.sealed(.reply, encodeFrame(r)))
        XCTAssertTrue(model.replies.isEmpty)
        XCTAssertNil(replySeen.load()[replyId])
        model.handle(.sealed(.reply, try sealedReply("r-forged-\(UUID().uuidString)", text: "x", forge: true)))
        XCTAssertTrue(model.replies.isEmpty)
    }

    func testAForgedFrameNeitherReplacesAPromptNorBlocksALaterReply() throws {
        model.handle(roster(e2e: published()))
        model.handle(.sealed(.prompt, try sealedPrompt(to: try store.loadOrCreateE2EKey())))
        XCTAssertEqual(model.prompts.map(\.title), ["Secret title"])
        // The same promptId, signed by someone else and sealed to a key this phone does not hold.
        var f = try XCTUnwrap(parseFrame(try sealedPrompt(to: try PhoneE2EKey(raw: sha256(utf8("another phone")), createdAt: 1))))
        var box = try XCTUnwrap(E2EBox(json: f["e2e"]))
        box.sig = toBase64Url(Ed25519.sign(seed: sha256(utf8("someone else")), message: utf8("x")))
        f["e2e"] = box.json
        model.handle(.sealed(.prompt, encodeFrame(f)))
        XCTAssertEqual(model.prompts.map(\.title), ["Secret title"])
        XCTAssertFalse(model.prompts[0].unreadable)
        // Even one the computer did sign does not replace what is already open.
        let replyId = "r-\(UUID().uuidString)"
        model.handle(.sealed(.reply, try sealedReply(replyId, text: "Done")))
        model.handle(.sealed(.reply, try sealedReply(replyId, text: "Done", tamperCt: true)))
        XCTAssertEqual(model.replies.map(\.text), ["Done"])

        // A forged reply first, then the genuine one with that id: the genuine one shows.
        let later = "r-\(UUID().uuidString)"
        model.handle(.sealed(.reply, try sealedReply(later, text: "Forged", forge: true)))
        XCTAssertNil(replySeen.load()[later], "nothing remembered for a forged reply")
        model.handle(.sealed(.reply, try sealedReply(later, text: "Real")))
        XCTAssertEqual(model.replies.first { $0.replyId == later }?.text, "Real")
    }

    func testASealedPromptWithPlainFieldsShowsNothing() throws {
        model.handle(roster(e2e: published()))
        var f = try XCTUnwrap(parseFrame(try sealedPrompt(to: try store.loadOrCreateE2EKey())))
        f["title"] = "Shown in the clear"
        model.handle(.sealed(.prompt, encodeFrame(f)))
        XCTAssertTrue(model.prompts.isEmpty, "a downgrade is dropped, not shown as a notice")
    }

    func testAStaleKeyIsNotSentAgainWhileTheKeyIsTheSame() throws {
        model.handle(roster(e2e: published()))
        model.send(deviceId: "desk-1", pane: pane, text: "run", mode: .queue)
        let msgKey = try XCTUnwrap(transport.dispatches.first?.msgKey)
        model.handle(.dispatch(msgKey: msgKey, state: .rejected, reason: e2eStaleKeyReason))
        XCTAssertEqual(transport.dispatches.count, 1)
        XCTAssertEqual(model.sent.first?.state, .rejected)
        XCTAssertEqual(model.sent.first?.reason, e2eStaleKeyReason)

        model.handle(.sealed(.prompt, try sealedPrompt(to: try store.loadOrCreateE2EKey())))
        model.answer(try XCTUnwrap(model.prompts.first), .option("1"))
        model.handle(.answer(promptId: "p1", state: .rejected, reason: e2eStaleKeyReason))
        XCTAssertEqual(transport.answers.count, 1)
        XCTAssertEqual(model.answers["p1"], AnswerStatus(state: .rejected, reason: e2eStaleKeyReason))

        // The roster again with the same key: still nothing sent.
        model.handle(roster(e2e: published()))
        XCTAssertEqual(transport.dispatches.count, 1)
        XCTAssertEqual(transport.answers.count, 1)
        XCTAssertEqual(model.sent.first?.state, .rejected)
        // The failure was shown (the user may have sent it again): a new key now does not send it.
        model.handle(roster(e2e: published(rotatedKey, at: 1_766_300_000_000)))
        XCTAssertEqual(transport.dispatches.count, 1)
        XCTAssertEqual(transport.answers.count, 1)
        XCTAssertEqual(model.sent.first?.state, .rejected)
        XCTAssertEqual(model.answers["p1"]?.state, .rejected)
    }

    func testAStaleKeyIsSentOnceMoreUnderTheSameMsgKeyWhenANewerKeyIsPinned() throws {
        model.handle(roster(e2e: published()))
        model.send(deviceId: "desk-1", pane: pane, text: "run", mode: .queue)
        let msgKey = try XCTUnwrap(transport.dispatches.first?.msgKey)
        model.handle(.sealed(.prompt, try sealedPrompt(to: try store.loadOrCreateE2EKey())))
        model.answer(try XCTUnwrap(model.prompts.first), .option("1"))
        // The computer's new key arrives before the rejections: each goes once more, sealed to it, under the same id.
        model.handle(roster(e2e: published(rotatedKey, at: 1_766_300_000_000)))
        model.handle(.dispatch(msgKey: msgKey, state: .rejected, reason: e2eStaleKeyReason))
        model.handle(.answer(promptId: "p1", state: .rejected, reason: e2eStaleKeyReason))
        XCTAssertEqual(transport.dispatches.map(\.msgKey), [msgKey, msgKey])
        XCTAssertEqual(transport.dispatches.last?.encKey, rotatedKey.encKey)
        XCTAssertEqual(model.sent.first?.state, .pending)
        XCTAssertEqual(transport.answers.map(\.promptId), ["p1", "p1"])
        XCTAssertEqual(transport.answers.last?.encKey, rotatedKey.encKey)

        // Refused again (the relay can forge it): no third send, even with yet another key.
        model.handle(roster(e2e: published(desktopKey, at: 1_766_400_000_000)))
        model.handle(.dispatch(msgKey: msgKey, state: .rejected, reason: e2eStaleKeyReason))
        model.handle(.answer(promptId: "p1", state: .rejected, reason: e2eStaleKeyReason))
        XCTAssertEqual(transport.dispatches.count, 2)
        XCTAssertEqual(transport.answers.count, 2)
        XCTAssertEqual(model.sent.first?.state, .rejected)
        XCTAssertEqual(model.answers["p1"]?.state, .rejected)
    }

    func testAnAnswerIsForgottenOnceItsResultIsFinal() throws {
        model.handle(roster(e2e: published()))
        model.handle(.sealed(.prompt, try sealedPrompt(to: try store.loadOrCreateE2EKey())))
        model.answer(try XCTUnwrap(model.prompts.first), .option("1"))
        model.handle(.answer(promptId: "p1", state: .pending, reason: nil))
        model.handle(.answer(promptId: "p1", state: .delivered, reason: nil))
        // Nothing of it is left to send again, even with a new key pinned and a stale_key.
        model.handle(roster(e2e: published(rotatedKey, at: 1_766_300_000_000)))
        model.handle(.answer(promptId: "p1", state: .rejected, reason: e2eStaleKeyReason))
        XCTAssertEqual(transport.answers.count, 1)
    }

    func testAnUnreadableE2EKeyStopsSendingAndReceivingAndIsReadAgainLater() throws {
        model.handle(roster(e2e: published()))
        let ownKey = try store.loadOrCreateE2EKey()
        model.handle(.sealed(.prompt, try sealedPrompt(to: ownKey)))
        let prompt = try XCTUnwrap(model.prompts.first)
        let reply = try sealedReply("r-\(UUID().uuidString)", text: "hidden")

        keychain.failing = ["navide.phone.e2eKey"]
        keychain.added = []
        model.send(deviceId: "desk-1", pane: pane, text: "run", mode: .queue)
        XCTAssertTrue(transport.dispatches.isEmpty, "nothing sent, sealed or in the clear")
        XCTAssertEqual(model.sent.first?.reason, keyUnavailableReason)
        model.answer(prompt, .option("1"))
        XCTAssertTrue(transport.answers.isEmpty)
        XCTAssertEqual(model.answers[prompt.promptId]?.reason, keyUnavailableReason)
        model.handle(.sealed(.prompt, try sealedPrompt(to: ownKey, promptId: "p2")))
        XCTAssertEqual(model.prompts.map(\.promptId), ["p1"], "nothing received, not even a notice")
        model.handle(.sealed(.reply, reply))
        XCTAssertTrue(model.replies.isEmpty)
        XCTAssertFalse(keychain.added.contains("navide.phone.e2eKey"), "the key is not made again")
        XCTAssertEqual(storedDesktop()?.isE2EPinned, true, "the pin is untouched")
        XCTAssertEqual(storedDesktop()?.desktopEncKey, desktopKey.encKey)

        // Readable again: the same key, read anew, and everything works.
        keychain.failing = []
        XCTAssertEqual(try store.loadOrCreateE2EKey().encKey, ownKey.encKey)
        model.send(deviceId: "desk-1", pane: pane, text: "run", mode: .queue)
        XCTAssertEqual(transport.dispatches.last?.encKey, desktopKey.encKey)
        model.handle(.sealed(.prompt, try sealedPrompt(to: ownKey, promptId: "p2")))
        XCTAssertEqual(model.prompts.map(\.promptId), ["p1", "p2"])
    }

    func testUnreadablePairingsSendNothingAndAreLeftAsTheyAre() throws {
        model.handle(roster(e2e: published()))
        let before = store.loadPairings()
        keychain.failing = ["navide.phone.credential"]
        let locked = AppModel(transport: transport, store: store, widgets: WidgetSync(save: { _ in }, reload: {}), conversation: conversationStore,
                              makeTransport: { RecordingTransport() }, replySeen: replySeen)
        XCTAssertEqual(locked.phase, .loading)
        locked.send(deviceId: "desk-1", pane: pane, text: "run", mode: .queue)
        XCTAssertTrue(transport.dispatches.isEmpty)
        XCTAssertEqual(locked.sent.first?.reason, keyUnavailableReason)
        keychain.failing = []
        XCTAssertEqual(store.loadPairings(), before, "the pin is not overwritten")
        // Read again when the app comes back.
        locked.resume()
        XCTAssertEqual(locked.phase, .paired)
        locked.send(deviceId: "desk-1", pane: pane, text: "again", mode: .queue)
        XCTAssertEqual(transport.dispatches.last?.encKey, desktopKey.encKey)
    }

    func testAKeyThatNoLongerMatchesThePinSaysSoUntilPairedAgain() throws {
        model.handle(roster(e2e: published()))
        XCTAssertTrue(model.e2eKeyChanged.isEmpty)
        // A newer key not signed with the key pinned at pairing (the computer was set up again).
        let other = sha256(utf8("app-e2e-tests desktop reinstalled"))
        let at: Int64 = 1_766_400_000_000
        let foreign = DesktopEncKey(encKey: rotatedKey.encKey, encKeyAt: at,
                                    sig: toBase64Url(Ed25519.sign(seed: other, message: desktopEncKeyMessage(deviceId: "desk-1", encKey: rotatedKey.encKey, encKeyAt: at))))
        model.handle(roster(e2e: foreign))
        XCTAssertEqual(model.e2eKeyChanged, ["desk-1"])
        XCTAssertEqual(storedDesktop()?.desktopEncKey, desktopKey.encKey, "the pin is kept")
        XCTAssertTrue(model.e2eOld.isEmpty)
        // Paired again: the notice goes.
        let desk = PairedDesktop(deviceId: "desk-1", deviceName: "Desk", signingKey: toBase64Url(Ed25519.publicKey(seed: other)))
        model.paired(Credential(phoneId: "phone-2", token: "fake-" + "token", desktops: [desk]))
        XCTAssertTrue(model.e2eKeyChanged.isEmpty)
    }

    func testPairingsThatDoNotDecodeAreRebuiltAndTheUserIsAskedToPairAgain() throws {
        store.debugCorruptPairings()
        let rebuilt = AppModel(transport: RecordingTransport(), store: store, widgets: WidgetSync(save: { _ in }, reload: {}),
                               conversation: conversationStore, makeTransport: { RecordingTransport() }, replySeen: replySeen)
        XCTAssertEqual(rebuilt.phase, .unpaired)
        XCTAssertTrue(rebuilt.pairingRebuilt)
        rebuilt.paired(Credential(phoneId: "phone-3", token: "fake-" + "token", desktops: [PairedDesktop(deviceId: "desk-1", deviceName: "Desk", signingKey: "k")]))
        XCTAssertFalse(rebuilt.pairingRebuilt)
        XCTAssertFalse(store.pairingRebuilt())
    }

    func testAnE2EKeyThatIsNotAKeyIsRebuiltAndTheUserIsAskedToPairAgain() throws {
        model.handle(roster(e2e: published()))
        store.debugCorruptE2EKey()
        model.send(deviceId: "desk-1", pane: pane, text: "run", mode: .queue)
        XCTAssertEqual(transport.dispatches.count, 1, "a new key is made; the computer's pin is unchanged")
        model.handle(roster(e2e: published()))
        XCTAssertTrue(model.pairingRebuilt)
        XCTAssertEqual(storedDesktop()?.desktopEncKey, desktopKey.encKey)
    }

    func testAReadErrorIsNotARebuild() throws {
        model.handle(roster(e2e: published()))
        keychain.failing = ["navide.phone.e2eKey", "navide.phone.credential"]
        model.send(deviceId: "desk-1", pane: pane, text: "run", mode: .queue)
        model.handle(roster(e2e: published()))
        XCTAssertFalse(model.pairingRebuilt)
        XCTAssertTrue(transport.dispatches.isEmpty)
        XCTAssertFalse(keychain.added.contains { $0.contains(".unreadable-") })
    }

    private func answeredPrompt(timeout: Double = 0.05) throws -> Prompt {
        model.resultTimeoutSeconds = timeout
        model.handle(roster(e2e: published()))
        model.handle(.sealed(.prompt, try sealedPrompt(to: try store.loadOrCreateE2EKey())))
        let p = try XCTUnwrap(model.prompts.first)
        model.answer(p, .option("1"))
        model.handle(.answer(promptId: "p1", state: .pending, reason: nil))
        return p
    }

    private func sentMessage(timeout: Double = 0.05) throws -> String {
        model.resultTimeoutSeconds = timeout
        model.handle(roster(e2e: published()))
        model.send(deviceId: "desk-1", pane: pane, text: "run", mode: .queue)
        let msgKey = try XCTUnwrap(transport.dispatches.last?.msgKey)
        model.handle(.dispatch(msgKey: msgKey, state: .pending, reason: nil))
        return msgKey
    }

    func testTheResultTimeoutIsAMinuteByDefault() {
        XCTAssertEqual(model.resultTimeoutSeconds, 60)
    }

    func testAnAnswerWithNoResultBecomesUncertainAndCanBeAnsweredAgain() async throws {
        let p = try answeredPrompt()
        try await Task.sleep(for: .milliseconds(400))
        XCTAssertEqual(model.answers["p1"], AnswerStatus(state: .uncertain, reason: nil))
        XCTAssertEqual(answerText(try XCTUnwrap(model.answers["p1"])), L("prompt_state_uncertain"))
        // Its request is gone: a stale_key with a newer key pinned does not send it.
        model.handle(roster(e2e: published(rotatedKey, at: 1_766_300_000_000)))
        model.handle(.answer(promptId: "p1", state: .rejected, reason: e2eStaleKeyReason))
        XCTAssertEqual(transport.answers.count, 1)
        // Answered again.
        model.answer(p, .option("1"))
        XCTAssertEqual(transport.answers.count, 2)
    }

    func testAnAnswerResultInTimeEndsItsTimeout() async throws {
        _ = try answeredPrompt()
        model.handle(.answer(promptId: "p1", state: .delivered, reason: nil))
        try await Task.sleep(for: .milliseconds(400))
        XCTAssertEqual(model.answers["p1"], AnswerStatus(state: .delivered, reason: nil))
    }

    func testALateAnswerResultStillCounts() async throws {
        _ = try answeredPrompt()
        try await Task.sleep(for: .milliseconds(400))
        XCTAssertEqual(model.answers["p1"]?.state, .uncertain)
        model.handle(.answer(promptId: "p1", state: .delivered, reason: nil))
        XCTAssertEqual(model.answers["p1"], AnswerStatus(state: .delivered, reason: nil))
    }

    func testAStaleKeyResendStartsTheTimeoutAgain() async throws {
        _ = try answeredPrompt(timeout: 1.0)
        let msgKey = try sentMessage(timeout: 1.0)
        try await Task.sleep(for: .milliseconds(600))
        model.handle(roster(e2e: published(rotatedKey, at: 1_766_300_000_000)))
        model.handle(.answer(promptId: "p1", state: .rejected, reason: e2eStaleKeyReason))
        model.handle(.dispatch(msgKey: msgKey, state: .rejected, reason: e2eStaleKeyReason))
        XCTAssertEqual(transport.answers.count, 2)
        XCTAssertEqual(transport.dispatches.count, 2)
        // Past the first send's timeout, not yet the resend's.
        try await Task.sleep(for: .milliseconds(600))
        XCTAssertEqual(model.answers["p1"]?.state, .pending)
        XCTAssertEqual(model.sent.first?.state, .pending)
        try await Task.sleep(for: .milliseconds(900))
        XCTAssertEqual(model.answers["p1"]?.state, .uncertain)
        XCTAssertEqual(model.sent.first?.state, .unsure)
    }

    func testAMessageWithNoResultBecomesUnsureAndALateResultStillCounts() async throws {
        let msgKey = try sentMessage()
        try await Task.sleep(for: .milliseconds(400))
        XCTAssertEqual(model.sent.first?.state, .unsure)
        model.handle(.dispatch(msgKey: msgKey, state: .delivered, reason: nil))
        XCTAssertEqual(model.sent.first?.state, .delivered)
    }

    func testAMessageResultInTimeEndsItsTimeout() async throws {
        let msgKey = try sentMessage()
        model.handle(.dispatch(msgKey: msgKey, state: .queued, reason: nil))
        try await Task.sleep(for: .milliseconds(400))
        XCTAssertEqual(model.sent.first?.state, .queued)
    }

    func testAReconnectAsksOnceAboutMessagesStillWaiting() async throws {
        let msgKey = try sentMessage()
        try await Task.sleep(for: .milliseconds(400))
        XCTAssertEqual(model.sent.first?.state, .unsure)
        model.handle(.state(.offline))
        model.handle(.state(.online))
        XCTAssertEqual(transport.statusQueries, [[msgKey]])
        // The computer's answer settles it; the next reconnect asks nothing.
        model.handle(.dispatchStatuses(reqId: "ignored", items: [DispatchStatus(msgKey: msgKey, state: .delivered)]))
        XCTAssertEqual(model.sent.first?.state, .delivered)
        model.handle(.state(.offline))
        model.handle(.state(.online))
        XCTAssertEqual(transport.statusQueries.count, 1)
    }

    func testAStatusAnswerOfStillPendingStartsTheTimeoutAgain() async throws {
        let msgKey = try sentMessage(timeout: 0.3)
        try await Task.sleep(for: .milliseconds(500))
        XCTAssertEqual(model.sent.first?.state, .unsure)
        model.handle(.state(.offline))
        model.handle(.state(.online))
        model.handle(.dispatchStatuses(reqId: "ignored", items: [DispatchStatus(msgKey: msgKey, state: .pending)]))
        XCTAssertEqual(model.sent.first?.state, .pending)
        // Not left sending: unsure again once the new timeout passes, and asked about on the next connection.
        try await Task.sleep(for: .milliseconds(500))
        XCTAssertEqual(model.sent.first?.state, .unsure)
        model.handle(.state(.offline))
        model.handle(.state(.online))
        XCTAssertEqual(transport.statusQueries, [[msgKey], [msgKey]])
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
    private(set) var statusQueries: [[String]] = []
    func dispatchStatus(reqId: String, deviceId: String, msgKeys: [String]) { statusQueries.append(msgKeys) }
    func sendSigned(_ frames: [String]) {}
}
