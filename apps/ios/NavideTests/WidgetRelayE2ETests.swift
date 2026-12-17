import XCTest
@testable import Navide

/// End to end against the local relay, with the relay's desktop driver as the computer
/// (TEST_RUNNER_NAVIDE_E2E_DIR=<the shared folder>; skipped otherwise). The driver writes
/// offer.json (a throwaway account made at run time) and acts on the files this test makes.
@MainActor
final class WidgetRelayE2ETests: XCTestCase {
    private struct Logged: Encodable { let dir: String; let type: String?; let code: String?; let reqId: String?; let ke: Int64?; let cursor: Int64? }

    func testPairPagesQuotaRemoveAndTwoRotations() async throws {
        guard let dirPath = ProcessInfo.processInfo.environment["NAVIDE_E2E_DIR"], !dirPath.isEmpty else {
            throw XCTSkip("set TEST_RUNNER_NAVIDE_E2E_DIR to run")
        }
        let dir = URL(fileURLWithPath: dirPath, isDirectory: true)
        func touch(_ name: String) { FileManager.default.createFile(atPath: dir.appendingPathComponent(name).path, contents: Data()) }
        defer { touch("done") }

        let offerFile = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(contentsOf: dir.appendingPathComponent("offer.json"))) as? JSONObject)
        let offer = try XCTUnwrap(str(offerFile["link"]).flatMap(parseOffer))
        let email = try XCTUnwrap(str(offerFile["email"])), password = try XCTUnwrap(str(offerFile["password"]))

        let store = SecureStore(service: "dev.navide.mobile.e2e.\(UUID().uuidString)")
        defer { store.clearAll() }
        let widgetDir = FileManager.default.temporaryDirectory.appendingPathComponent("e2e-widgets-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: widgetDir) }
        let keys = try store.loadOrCreateKeys()
        let server = ServerTransport(url: URL(string: "ws://127.0.0.1:8790/ws")!)
        server.accountToken = { store.loadCloudCredential()?.token ?? store.loadCloudPendingLogout() }
        defer { server.disconnect() }

        // Signed in before pairing, as an app reviewer would be.
        let account = CloudAccount(transport: SessionCloudTransport(server), store: store)
        do { try await account.signIn(email: email, password: password) } catch { return XCTFail("sign-in: \(error)") }
        XCTAssertEqual(account.credential?.email, email)

        let credential: Credential
        do {
            let session = try await server.pair(offer: offer, keys: keys, deviceName: "iOS e2e")
            credential = try await session.approved()
        } catch { return XCTFail("pairing: \(error)") }

        var log: [Logged] = []
        func note(_ dir: String, _ f: JSONObject) {
            log.append(Logged(dir: dir, type: str(f["type"]), code: str(f["code"]), reqId: str(f["reqId"]), ke: millis(f["ke"]), cursor: millis(f["cursor"])))
        }
        defer {
            let lines = log.compactMap { try? String(data: JSONEncoder().encode($0), encoding: .utf8) }.joined(separator: "\n")
            try? Data((lines + "\n").utf8).write(to: dir.appendingPathComponent("frames.jsonl"))
        }
        var offset: Int64 = 0
        let sync = AgentWidgetSync(store: AgentWidgetStore(directory: widgetDir), phoneId: credential.phoneId, desktops: { credential.desktops },
                                   sign: { keys.sign($0) }, exchangeKey: store.loadOrCreateWidgetExchangeKey(),
                                   loadKey: { store.loadWidgetKey() }, saveKey: { store.saveWidgetKey($0) },
                                   now: { Int64(Date().timeIntervalSince1970 * 1000) + offset })
        let link = AgentWidgetLink(sync: sync, signedIn: { account.signedIn }) { f in
            note("out", f)
            server.sendSigned([encodeFrame(f)])
        }
        // Until the phone has seen stale_key, the rotation's own grant is dropped as if its push
        // were lost, so the change-over goes through stale_key and fetch.
        var sawStaleKey = false
        let unsubscribe = server.subscribe { event in
            guard case .widget(let text) = event, let f = parseFrame(text) else {
                if case .state(let s) = event, s != .online { link.disconnected() }
                return
            }
            note("in", f)
            if str(f["code"]) == "stale_key" { sawStaleKey = true }
            if str(f["type"]) == "mobile.widgetKey", str(f["reqId"]) == "rotate:2", !sawStaleKey {
                note("dropped", f)
                return
            }
            link.receive(f)
        }
        defer { unsubscribe() }
        server.connect(credential)

        func held() -> [String] { HeldAgentWidget.all(sync.store).map(\.id).sorted() }
        func until(_ what: String, _ seconds: Double = 20, _ check: () -> Bool) async throws {
            let end = Date().addingTimeInterval(seconds)
            while !check() {
                if Date() > end { return XCTFail("timed out waiting for \(what); held \(held()), ke \(String(describing: sync.ke)), status \(link.status)") }
                try await Task.sleep(for: .milliseconds(200))
            }
        }

        let five = ["build-status", "ci-status", "release-countdown", "waiting-panes", "weekly-tokens"]
        func syncs() -> Int { log.filter { $0.dir == "out" && $0.type == "mobile.widgets.sync" }.count }

        // K from the computer, then the catch-up, a page per envelope.
        try await until("K and the paged catch-up") { sync.ke == 1 && held() == five }
        XCTAssertGreaterThanOrEqual(syncs(), 5)
        XCTAssertTrue(log.contains { $0.dir == "in" && $0.type == "mobile.widgets.quota" })
        XCTAssertNotNil(sync.quota)
        XCTAssertEqual(link.status, .current)

        // The computer fills the store: the phone hears which limit it hit.
        touch("fill-quota")
        try await until("quotaFull", 30) { sync.quota?.full.contains("widgets") == true && held().count == 10 }
        XCTAssertEqual(sync.quota?.used["widgets"], 10)

        // A removal the relay holds.
        link.remove("waiting-panes")
        try await until("the removal to be accepted") { sync.state.pendingRemoves.isEmpty }
        let afterRemoval = held()
        XCTAssertEqual(afterRemoval.count, 9)

        // Rotation to 2: a removal is refused with rotating and stays pending.
        touch("rotate-start-2")
        try await Task.sleep(for: .seconds(3))
        link.remove("build-status")
        try await until("rotating") { log.contains { $0.code == "rotating" } }
        XCTAssertEqual(sync.state.pendingRemoves.count, 1)

        // It commits; a minute later the removal goes again under K 1: stale_key, fetch, the grant,
        // the removal sealed again under K 2, and a paged catch-up from scratch.
        touch("rotate-commit-2")
        try await Task.sleep(for: .seconds(3))
        offset = 61_000
        link.tick()
        let kept = afterRemoval.filter { $0 != "build-status" }
        try await until("the change-over to 2", 30) {
            sync.ke == 2 && sync.state.pendingRemoves.isEmpty && sync.state.resetNext == nil && held() == kept
        }
        XCTAssertTrue(sawStaleKey)
        XCTAssertTrue(log.contains { $0.dir == "out" && $0.type == "mobile.widgetKey.fetch" && $0.ke == 2 })

        // Rotation to 3 commits while the phone is away: its grant comes again after mobile.ready.
        touch("rotate-start-3")
        try await Task.sleep(for: .seconds(3))
        server.disconnect()
        link.disconnected()
        touch("rotate-commit-3")
        try await Task.sleep(for: .seconds(3))
        let fetchesBefore = log.filter { $0.type == "mobile.widgetKey.fetch" }.count
        server.connect(credential)
        try await until("the change-over to 3", 30) { sync.ke == 3 && sync.state.resetNext == nil && held() == kept }
        XCTAssertTrue(log.contains { $0.dir == "in" && $0.type == "mobile.widgetKey" && $0.reqId == "rotate:3" })
        XCTAssertEqual(log.filter { $0.type == "mobile.widgetKey.fetch" }.count, fetchesBefore, "no fetch: the grant came with ready")
        XCTAssertEqual(link.status, .current)
        XCTAssertNil(sync.store.resyncSince())
    }
}
