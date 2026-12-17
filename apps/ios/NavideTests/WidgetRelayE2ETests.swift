import XCTest
@testable import Navide

/// End to end against the local relay, with the relay's desktop driver as the computer
/// (TEST_RUNNER_NAVIDE_E2E_DIR=<the shared folder>; skipped otherwise). The driver writes
/// offer.json (a throwaway account made at run time) and acts on the files this test makes.
@MainActor
final class WidgetRelayE2ETests: XCTestCase {
    private struct Logged: Encodable { let dir: String; let type: String?; let code: String?; let reqId: String?; let ke: Int64?; let cursor: Int64? }

    func testPairKeySyncRemoveAndAFullRotation() async throws {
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
        try await account.signIn(email: email, password: password)
        XCTAssertEqual(account.credential?.email, email)

        let session = try await server.pair(offer: offer, keys: keys, deviceName: "iOS e2e")
        let credential = try await session.approved()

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
            if str(f["type"]) == "mobile.widgetKey", str(f["reqId"])?.hasPrefix("rotate:") == true, !sawStaleKey {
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

        // K from the computer, then the catch-up.
        try await until("K and the catch-up") { sync.ke == 1 && held() == ["build-status", "waiting-panes"] }
        XCTAssertEqual(link.status, .current)

        // A removal the relay holds.
        link.remove("waiting-panes")
        try await until("the removal to be accepted") { sync.state.pendingRemoves.isEmpty }
        XCTAssertEqual(held(), ["build-status"])

        // Rotation begins: a removal is refused with rotating and stays pending.
        touch("rotate-start")
        try await Task.sleep(for: .seconds(3))
        link.remove("build-status")
        try await until("rotating") { log.contains { $0.type == "error" && $0.reqId != nil && sync.state.pendingRemoves[$0.reqId!] != nil } }
        XCTAssertEqual(sync.state.pendingRemoves.count, 1)

        // The rotation commits; a minute later the removal goes again under the old K: stale_key,
        // fetch, the grant, then the removal sealed again under K 2 and a sync from scratch.
        touch("rotate-commit")
        try await Task.sleep(for: .seconds(3))
        offset = 61_000
        link.tick()
        try await until("the change-over", 30) { sync.ke == 2 && sync.state.pendingRemoves.isEmpty && sync.state.newerKe == nil }
        XCTAssertTrue(sawStaleKey)
        XCTAssertTrue(log.contains { $0.dir == "out" && $0.type == "mobile.widgetKey.fetch" && $0.ke == 2 })
        try await until("the reset catch-up") { log.contains { $0.dir == "in" && $0.type == "mobile.widgets" && $0.cursor != nil } && held() == [] }
        XCTAssertEqual(link.status, .current)
        XCTAssertNil(sync.store.resyncSince())
    }
}
