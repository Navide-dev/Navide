import XCTest
@testable import Navide

final class ModelTests: XCTestCase {
    // A fake public key (bytes 0..31), built at run time.
    private let key = toBase64Url((0..<32).map { UInt8($0) })

    private func frame(_ json: String) -> JSONObject { parseFrame(json)! }

    func testParsesADesktopPairingLink() {
        XCTAssertEqual(parseOffer("navide://pair?v=1&d=dev-1&k=\(key)&n=nonce&c=code"), PairOffer(desktopId: "dev-1", desktopKey: key, desktopNonce: "nonce", code: "code"))
        XCTAssertEqual(parseOffer("navide://pair?v=1&d=dev+1&k=\(key)&n=n%2F1&c=c&c=other"), PairOffer(desktopId: "dev 1", desktopKey: key, desktopNonce: "n/1", code: "c"))
    }

    func testRefusesAnythingElse() {
        XCTAssertNil(parseOffer("https://example.com"))
        XCTAssertNil(parseOffer("navide://pair?v=2&d=dev-1&k=\(key)&n=nonce&c=code"))
        XCTAssertNil(parseOffer("navide://pair?v=1&d=dev-1&k=short&n=nonce&c=code"))
        XCTAssertNil(parseOffer("navide://pair?v=1&k=\(key)&n=nonce&c=code"))
        XCTAssertNil(parseOffer("navide://pair?v=1&d=dev-1&k=\(key)&c=code"))
        XCTAssertNil(parseOffer("navide://pair?v=1&d=%zz&k=\(key)&n=nonce&c=code"))
    }

    func testBackoffGrowsAndCapsAt30s() {
        XCTAssertEqual(reconnectDelay(attempt: 0) { 1.0 }, 1_000)
        XCTAssertEqual(reconnectDelay(attempt: 3) { 1.0 }, 8_000)
        XCTAssertEqual(reconnectDelay(attempt: 20) { 1.0 }, 30_000)
        XCTAssertEqual(reconnectDelay(attempt: 20) { 0.0 }, 500)
    }

    func testReleaseBuildsAcceptOnlyWss() {
        XCTAssertTrue(isAllowedServerUrl("wss://example.com/ws", dev: false))
        XCTAssertFalse(isAllowedServerUrl("ws://example.com/ws", dev: false))
        XCTAssertFalse(isAllowedServerUrl("https://example.com", dev: false))
        XCTAssertFalse(isAllowedServerUrl("", dev: false))
        XCTAssertTrue(isAllowedServerUrl("ws://localhost:8080", dev: true))
        XCTAssertFalse(isAllowedServerUrl("http://localhost:8080", dev: true))
    }

    private func pane(_ status: String, _ kind: AwaitingKind? = nil, name: String = "a", workspace: String = "w") -> PaneSummary {
        PaneSummary(name: name, agentKey: "claude", status: status, awaitingKind: kind, workspace: workspace)
    }

    private func roster(_ panes: PaneSummary...) -> [DesktopRoster] { [DesktopRoster(deviceId: "d", deviceName: "Desk", panes: panes)] }

    func testGroupsDesktopStatusWords() {
        XCTAssertEqual(paneState(pane("running")), .busy)
        XCTAssertEqual(paneState(pane("starting")), .busy)
        XCTAssertEqual(paneState(pane("idle")), .idle)
        XCTAssertEqual(paneState(pane("waiting")), .idle)
        XCTAssertEqual(paneState(pane("disconnected")), .offline)
        XCTAssertEqual(paneState(pane("awaiting")), .attention)
        XCTAssertEqual(paneState(pane("running", .permission)), .attention)
    }

    func testKeepsOnlyTheFiveContractFields() {
        let raw = frame(#"{"name":"p","agentKey":"claude","status":"idle","awaitingKind":"other","workspace":"w","paneId":"x","path":"/secret"}"#)
        XCTAssertEqual(pickPaneSummary(raw), PaneSummary(name: "p", agentKey: "claude", status: "idle", awaitingKind: nil, workspace: "w"))
        XCTAssertNil(pickPaneSummary(frame(#"{"status":"idle"}"#)))
    }

    func testFirstSnapshotProducesNothing() {
        XCTAssertEqual(diffRosters(nil, roster(pane("awaiting", .permission))), [])
    }

    func testRosterDiffFindsFinishedTurnsApprovalsAndQuestions() {
        XCTAssertEqual(diffRosters(roster(pane("running")), roster(pane("idle")), now: 1).map(\.kind), [.done])
        XCTAssertEqual(diffRosters(roster(pane("running")), roster(pane("awaiting", .permission))).map(\.kind), [.approval])
        XCTAssertEqual(diffRosters(roster(pane("idle")), roster(pane("awaiting", .question))).map(\.kind), [.question])
        let e = diffRosters(roster(pane("running")), roster(pane("idle")), now: 7)
        XCTAssertEqual(e.count, 1)
        XCTAssertEqual(e[0].paneKey, "d\u{0}w\u{0}a")
        XCTAssertEqual(e[0].id, "d\u{0}w\u{0}a\u{0}7\u{0}done")
        XCTAssertEqual(e[0].deviceName, "Desk")
    }

    func testNoEventWhileStateHoldsForNewPanesOrIdleToOffline() {
        let waiting = pane("awaiting", .permission)
        XCTAssertTrue(diffRosters(roster(waiting), roster(waiting)).isEmpty)
        XCTAssertTrue(diffRosters(roster(pane("idle")), roster(pane("running", name: "new"))).isEmpty)
        XCTAssertTrue(diffRosters(roster(pane("idle")), roster(pane("disconnected"))).isEmpty)
    }

    func testOverviewGroupsByWorkspaceWithAttentionFirst() {
        let one = paneSections(roster(pane("running", name: "x"), pane("awaiting", .question, name: "y"), pane("idle", name: "z", workspace: "v")))
        XCTAssertEqual(one.map(\.title), ["w", "v"])
        XCTAssertEqual(one[0].items.map(\.pane.name), ["y", "x"])
        let two = paneSections(roster(pane("idle")) + [DesktopRoster(deviceId: "e", deviceName: "Laptop", panes: [pane("idle")])])
        XCTAssertEqual(two.map(\.title), ["Desk · w", "Laptop · w"])
    }

    func testKeepsAWellFormedPromptAndDropsBadOptions() {
        let p = parsePrompt(frame(#"""
        {"deviceId":"d","workspace":"w","paneName":"n","promptId":"q","kind":"question","title":"Pick one","body":"",
        "options":[{"id":"1","label":"A"},{"id":2,"label":"B"},null],"allowText":true,"multiSelect":true,"extra":"ignored"}
        """#))!
        XCTAssertEqual(p.kind, .question)
        XCTAssertEqual(p.options.map(\.id), ["1"])
        XCTAssertTrue(p.allowText)
        XCTAssertTrue(p.multiSelect)
        XCTAssertFalse(p.allowKeys)
        XCTAssertNil(parsePrompt(frame(#"{"deviceId":"d","paneName":"n"}"#)))
        let odd = parsePrompt(frame(#"{"deviceId":"d","paneName":"n","promptId":"q","kind":"x","allowText":"yes"}"#))!
        XCTAssertEqual(odd.kind, .permission)
        XCTAssertFalse(odd.allowText)
    }

    func testMillisReadsIntegersOnly() {
        XCTAssertEqual(millis(frame(#"{"a":1700000000123}"#)["a"]), 1_700_000_000_123)
        XCTAssertEqual(millis(frame(#"{"a":2.0}"#)["a"]), 2)
        XCTAssertNil(millis(frame(#"{"a":2.5}"#)["a"]))
        XCTAssertNil(millis(frame(#"{"a":"2"}"#)["a"]))
        XCTAssertNil(millis(frame(#"{"a":true}"#)["a"]))
        // Out-of-range numbers from a hostile frame are refused, not a crash.
        XCTAssertNil(millis(frame(#"{"a":1e300}"#)["a"]))
        XCTAssertNil(millis(frame(#"{"a":-1e300}"#)["a"]))
        XCTAssertNil(millis(frame(#"{"a":99999999999999999999999}"#)["a"]))
        XCTAssertNil(sessionEvent(frame(#"{"type":"mobile.reply","deviceId":"d","paneName":"n","replyId":"r","text":"t","at":1e300}"#), now: 9).flatMap { e -> Int64? in
            if case .reply(let r) = e { return r.at == 9 ? nil : r.at } else { return 0 }
        })
    }

    func testSessionFramesBecomeEvents() {
        func ev(_ json: String) -> TransportEvent? { sessionEvent(frame(json), now: 42) }
        XCTAssertEqual(ev(#"{"type":"mobile.ready"}"#), .state(.online))
        XCTAssertEqual(ev(#"{"type":"mobile.revoked"}"#), .revoked(deviceId: nil))
        XCTAssertEqual(ev(#"{"type":"mobile.revoked","deviceId":"d2"}"#), .revoked(deviceId: "d2"))
        XCTAssertEqual(
            ev(#"{"type":"mobile.roster","desktops":[{"deviceId":"d","panes":[{"name":"a","status":"idle"}]},{"deviceName":"x"}]}"#),
            .roster([DesktopRoster(deviceId: "d", deviceName: "d", panes: [PaneSummary(name: "a", agentKey: "", status: "idle", awaitingKind: nil, workspace: "")])])
        )
        XCTAssertEqual(ev(#"{"type":"mobile.dispatch.result","msgKey":"k","state":"queued"}"#), .dispatch(msgKey: "k", state: .queued, reason: nil))
        XCTAssertNil(ev(#"{"type":"mobile.dispatch.result","msgKey":"k","state":"offline"}"#))
        XCTAssertEqual(ev(#"{"type":"error","code":"desktop_offline","msgKey":"k"}"#), .dispatch(msgKey: "k", state: .offline, reason: "desktop_offline"))
        XCTAssertEqual(ev(#"{"type":"mobile.prompt.answer.result","promptId":"q","state":"desktop_offline"}"#), .answer(promptId: "q", state: .offline, reason: nil))
        XCTAssertEqual(ev(#"{"type":"mobile.prompt.answer.result","promptId":"q","state":"rejected","reason":"changed"}"#), .answer(promptId: "q", state: .rejected, reason: "changed"))
        XCTAssertEqual(ev(#"{"type":"error","code":"bad_request","promptId":"q"}"#), .answer(promptId: "q", state: .failed, reason: "bad_request"))
        XCTAssertEqual(ev(#"{"type":"mobile.prompt.cleared","deviceId":"d","promptId":"q"}"#), .promptCleared(deviceId: "d", promptId: "q"))
        guard case .reply(let reply)? = ev(#"{"type":"mobile.reply","deviceId":"d","workspace":"w","paneName":"n","replyId":"r","inReplyTo":"k","text":"ok"}"#) else {
            return XCTFail("not a reply")
        }
        XCTAssertEqual(reply.at, 42)
        XCTAssertEqual(reply.inReplyTo, "k")
        XCTAssertNil(ev(#"{"type":"mobile.reply","deviceId":"d","paneName":"n","text":"ok"}"#))
        XCTAssertNil(ev(#"{"type":"pong"}"#))
    }

    func testStatusLabelsPickTheDesktopWords() {
        let labels = StatusLabels(bundle: Bundle(for: AppModel.self))
        XCTAssertEqual(labels.label("idle", locale: Locale(identifier: "zh-Hant")), StatusLabels(bundle: Bundle(for: AppModel.self)).label("idle", locale: Locale(identifier: "zh_TW")))
        XCTAssertEqual(labels.pickLocale(Locale(identifier: "zh-Hans")), "zh-CN")
        XCTAssertEqual(labels.pickLocale(Locale(identifier: "zh-Hant-HK")), "zh-TW")
        XCTAssertEqual(labels.pickLocale(Locale(identifier: "en")), "en-US")
        XCTAssertEqual(labels.label("waiting", locale: Locale(identifier: "en")), "not opened")
        XCTAssertEqual(labels.label("brand-new", locale: Locale(identifier: "en")), "brand-new")
    }

    func testAReplySitsAboveTheMessageItAnswersWhateverTheClocks() {
        struct S { let key: String; let at: Int64 }
        let reply = PaneReply(replyId: "r1", deviceId: "d", workspace: "w", paneName: "p", inReplyTo: "s2", text: "ok", at: 25)
        let items = conversation([S(key: "s1", at: 10), S(key: "s2", at: 30)], [reply], key: \.key, at: \.at)
        XCTAssertEqual(items.map(\.key), ["reply:r1", "s2", "s1"])
        // A reply to nothing on this phone keeps its own time.
        let loose = PaneReply(replyId: "r2", deviceId: "d", workspace: "w", paneName: "p", inReplyTo: "", text: "hi", at: 20)
        XCTAssertEqual(conversation([S(key: "s1", at: 10), S(key: "s2", at: 30)], [loose], key: \.key, at: \.at).map(\.key), ["s2", "reply:r2", "s1"])
    }
}

