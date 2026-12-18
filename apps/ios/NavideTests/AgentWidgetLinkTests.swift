import CryptoKit
import XCTest
@testable import Navide

/// The relay side of the widget frames, as the spec describes it, for one account and one phone.
/// Keys are made at run time.
private final class FakeWidgetRelay {
    var computer = FakeComputer()
    /// Whether the account still has this phone; false answers every widget frame with `signed_out`.
    var hasPhone = true
    var rotating = false
    var computerOnline = true
    private(set) var cursor: Int64 = 0
    /// Envelopes per mobile.widgets page; nil for all at once.
    var pageSize: Int?
    /// The latest envelope by `wid/kind`, with the cursor it came at.
    private var envelopes: [String: (at: Int64, envelope: JSONObject)] = [:]
    /// Whether the phone has caught up from scratch since the last rotation; until then
    /// every mobile.ready brings the rotation's grant again.
    private var resetSince = true
    /// Grants a rotation left for this phone, by epoch.
    private var grants: [Int64: JSONObject] = [:]
    /// The frame types the phone sent, in order.
    private(set) var sent: [String] = []
    let phoneId = "phone-1"

    func publish(_ id: String, body: String) {
        cursor += 1
        let e = computer.envelope(id: id, kind: "def", rev: cursor, body: body)
        envelopes["\(e["wid"]!)/def"] = (cursor, e)
    }

    /// A rotation finishing: the next epoch, every widget sealed again, and (`grantFor`) a grant left for the phone.
    func rotate(republish: [(String, String)], grantFor xpub: String?) {
        computer = computer.rotated()
        envelopes = [:]
        for (id, body) in republish { publish(id, body: body) }
        if let xpub { grants[computer.ke] = computer.grant(reqId: "rotate:\(computer.ke)", xpub: xpub, phoneId: phoneId, certify: true) }
        rotating = false
        resetSince = false
    }

    /// What the relay sends after mobile.ready: the rotation's grant, until the phone has caught up from scratch.
    func ready() -> [JSONObject] {
        var out: [JSONObject] = [["type": "mobile.ready", "signedIn": hasPhone]]
        if !resetSince, let g = grants[computer.ke] { out.append(g) }
        return out
    }

    func handle(_ f: JSONObject) -> [JSONObject] {
        let type = str(f["type"]) ?? "", reqId = str(f["reqId"]) ?? ""
        sent.append(type)
        func error(_ code: String) -> JSONObject { ["type": "error", "code": code, "reqId": reqId] }
        guard hasPhone else { return [error("signed_out")] }
        switch type {
        case "mobile.widgetKey.request":
            return computerOnline ? [computer.grant(f, phoneId: phoneId)] : [error("desktop_offline")]
        case "mobile.widgetKey.fetch":
            return grants[millis(f["ke"]) ?? 0].map { [$0] } ?? [error("not_found")]
        case "mobile.widgets.sync":
            let reset = f["reset"] as? Bool == true
            if reset { resetSince = true }
            let from = reset ? 0 : millis(f["cursor"]) ?? 0
            let due = envelopes.values.filter { $0.at > from }.sorted { $0.at < $1.at }
            let page = pageSize.map { Array(due.prefix($0)) } ?? due
            let more = page.count < due.count
            var r: JSONObject = ["type": "mobile.widgets", "reqId": reqId, "cursor": more ? page.last!.at : cursor,
                                 "envelopes": page.map(\.envelope), "dataKey": computer.dataKey, "dataKeyNotice": computer.notice()]
            if reset { r["reset"] = true }
            if more { r["more"] = true }
            return [r]
        case "mobile.widget.remove":
            if rotating { return [error("rotating")] }
            guard let e = WidgetEnvelope(json: f["envelope"]) else { return [error("bad_request")] }
            if e.ke < computer.ke {
                var r = error("stale_key")
                r["ke"] = computer.ke
                r["dataKeyNotice"] = computer.notice()
                return [r]
            }
            cursor += 1
            envelopes["\(e.wid)/def"] = nil
            envelopes["\(e.wid)/data"] = nil
            return [["type": "mobile.widget.remove.accepted", "reqId": reqId]]
        default:
            return [error("bad_request")]
        }
    }
}

final class AgentWidgetLinkTests: XCTestCase {
    private let fixtures = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        .deletingLastPathComponent().appendingPathComponent("docs/mobile/widget-fixtures/valid")
    private var dir: URL!
    private var relay: FakeWidgetRelay!
    private var link: AgentWidgetLink!
    private var outbox: [JSONObject] = []
    private var signedIn = true
    private var clock: Int64 = 1_797_000_000_000
    private var savedKey: HeldWidgetKey?
    private let exchange = Curve25519.KeyAgreement.PrivateKey()
    private var xpub: String { toBase64Url(Array(exchange.publicKey.rawRepresentation)) }

    override func setUp() {
        dir = FileManager.default.temporaryDirectory.appendingPathComponent("widget-link-\(UUID().uuidString)")
        relay = FakeWidgetRelay()
        makeLink()
    }

    override func tearDown() { try? FileManager.default.removeItem(at: dir) }

    /// A phone as it starts up: what it kept on disk and in the Keychain, nothing else.
    private func makeLink() {
        let seed = randomBytes(32), desktop = relay.computer.desktop, key = savedKey
        let sync = AgentWidgetSync(store: AgentWidgetStore(directory: dir), phoneId: relay.phoneId, desktops: { [desktop] },
                                   sign: { toBase64Url(Ed25519.sign(seed: seed, message: $0)) }, exchangeKey: exchange,
                                   loadKey: { key }, saveKey: { [weak self] in self?.savedKey = $0 }, clearKey: { [weak self] in self?.savedKey = nil },
                                   now: { [weak self] in self?.clock ?? 0 })
        link = AgentWidgetLink(sync: sync, signedIn: { [weak self] in self?.signedIn ?? false }, send: { [weak self] in self?.outbox.append($0) })
    }

    /// Delivers what the phone sent, and the relay's answers, until both are quiet.
    private func pump() {
        while !outbox.isEmpty {
            let f = outbox.removeFirst()
            relay.handle(f).forEach(link.receive)
        }
    }

    private func fixture(_ name: String) throws -> String { try String(contentsOf: fixtures.appendingPathComponent(name + ".json"), encoding: .utf8) }
    private var held: [String] { HeldAgentWidget.all(link.sync.store).map(\.id).sorted() }

    /// A new session: the relay's mobile.ready and what follows it.
    private func reconnect() {
        link.disconnected()
        relay.ready().forEach(link.receive)
        pump()
    }

    /// Signed in and synced: two widgets under the first epoch.
    private func synced() throws {
        relay.publish("build-status", body: try fixture("build-status"))
        relay.publish("waiting-panes", body: try fixture("task-list"))
        link.ready()
        pump()
        XCTAssertEqual(held, ["build-status", "waiting-panes"])
        XCTAssertEqual(link.status, .current)
    }

    func testWidgetFramesGoOnlyWhileSignedIn() throws {
        signedIn = false
        relay.publish("build-status", body: try fixture("build-status"))
        link.ready()
        pump()
        XCTAssertEqual(relay.sent, [])
        XCTAssertEqual(link.status, .signedOut)

        // Signing in on the phone: K from the paired computer, then the catch-up.
        signedIn = true
        link.signInChanged()
        XCTAssertEqual(link.status, .waitingForKey)
        pump()
        XCTAssertEqual(relay.sent, ["mobile.widgetKey.request", "mobile.widgets.sync"])
        XCTAssertEqual(held, ["build-status"])
        XCTAssertEqual(link.status, .current)

        // The account lets this phone go: the relay says signed_out, and nothing more is sent.
        relay.hasPhone = false
        link.remove("build-status")
        pump()
        XCTAssertEqual(link.status, .signedOut)
        clock += 120_000
        link.tick()
        XCTAssertTrue(outbox.isEmpty)
        link.remove("other")
        XCTAssertTrue(outbox.isEmpty)
        XCTAssertEqual(relay.sent.last, "mobile.widget.remove")
    }

    func testTheRelaySaysInReadyWhetherTheSessionCarriesTheAccount() throws {
        relay.publish("build-status", body: try fixture("build-status"))
        // Signed in on the phone, but the hello's token was not taken: nothing goes.
        link.receive(["type": "mobile.ready", "signedIn": false])
        pump()
        XCTAssertEqual(relay.sent, [])
        XCTAssertEqual(link.status, .signedOut)
        // The next session carries it.
        link.disconnected()
        link.receive(["type": "mobile.ready", "signedIn": true])
        pump()
        XCTAssertEqual(relay.sent, ["mobile.widgetKey.request", "mobile.widgets.sync"])
        XCTAssertEqual(held, ["build-status"])
        XCTAssertEqual(link.status, .current)
    }

    func testHelloCarriesTheAccountTokenOnlyWhenSignedIn() throws {
        let out = try XCTUnwrap(parseFrame(helloFrame(phoneId: "p", token: "t", locale: nil, accountToken: "a")))
        XCTAssertEqual(str(out["accountToken"]), "a")
        XCTAssertNil(try XCTUnwrap(parseFrame(helloFrame(phoneId: "p", token: "t", locale: nil)))["accountToken"])
        XCTAssertTrue(isWidgetFrame(["type": "mobile.widgets.changed"]))
        XCTAssertFalse(isWidgetFrame(["type": "mobile.roster"]))
    }

    func testARemovalDuringARotationGoesAgainAndChangesOverToTheNewKey() throws {
        try synced()
        relay.rotating = true
        link.remove("waiting-panes")
        pump()
        XCTAssertEqual(relay.sent.last, "mobile.widget.remove")
        clock += 30_000
        link.tick()
        XCTAssertTrue(outbox.isEmpty, "not before a minute")

        // The rotation ends; the removal goes again under the old K and comes back stale_key.
        relay.rotate(republish: [("build-status", try fixture("build-status")), ("waiting-panes", try fixture("task-list"))], grantFor: xpub)
        clock += 31_000
        link.tick()
        pump()
        XCTAssertEqual(Array(relay.sent.suffix(5)),
                       ["mobile.widget.remove", "mobile.widget.remove", "mobile.widgetKey.fetch", "mobile.widget.remove", "mobile.widgets.sync"])
        XCTAssertEqual(link.sync.ke, 2)
        XCTAssertEqual(link.status, .current)
        XCTAssertNil(link.sync.state.newerKe)
        XCTAssertTrue(link.sync.state.pendingRemoves.isEmpty)
        XCTAssertNil(link.sync.store.resyncSince())
        // The catch-up from scratch holds what the new epoch holds, without the removed widget.
        XCTAssertEqual(held, ["build-status"])
    }

    func testStaleKeyWithNoGrantLeftAsksAComputerAndSaysSoAfterADay() throws {
        try synced()
        // The rotation left no grant for this phone, and the computer is offline.
        relay.rotate(republish: [("build-status", try fixture("build-status"))], grantFor: nil)
        relay.computerOnline = false
        link.remove("waiting-panes")
        pump()
        XCTAssertEqual(Array(relay.sent.suffix(3)), ["mobile.widget.remove", "mobile.widgetKey.fetch", "mobile.widgetKey.request"])
        XCTAssertEqual(link.status, .changingOver)
        XCTAssertEqual(held, ["build-status"], "the last content stays")

        clock += 24 * 3_600_000
        XCTAssertEqual(link.status, .needsResync)

        // The app restarts and reconnects with the computer back online: it asks again and changes over.
        relay.computerOnline = true
        makeLink()
        XCTAssertEqual(link.status, .needsResync)
        link.ready()
        pump()
        XCTAssertEqual(link.sync.ke, 2)
        XCTAssertEqual(link.status, .current)
        XCTAssertEqual(relay.sent.last, "mobile.widgets.sync")
        XCTAssertEqual(held, ["build-status"])
        XCTAssertTrue(link.sync.state.pendingRemoves.isEmpty)
    }

    func testACatchUpComesInPages() throws {
        relay.pageSize = 1
        for (id, file) in [("build-status", "build-status"), ("waiting-panes", "task-list"), ("ci-status", "kv-ref")] {
            relay.publish(id, body: try fixture(file))
        }
        reconnect()
        XCTAssertEqual(held, ["build-status", "ci-status", "waiting-panes"])
        XCTAssertEqual(relay.sent.filter { $0 == "mobile.widgets.sync" }.count, 3)
        XCTAssertEqual(link.sync.state.cursor, relay.cursor)
    }

    func testAGrantMissedOfflineComesAgainAfterReadyAndTheResetIsPaged() throws {
        try synced()
        relay.publish("ci-status", body: try fixture("kv-ref"))
        // The rotation commits while the phone is away; waiting-panes is not carried over.
        link.disconnected()
        relay.rotate(republish: [("build-status", try fixture("build-status")), ("ci-status", try fixture("kv-ref"))], grantFor: xpub)
        relay.pageSize = 1
        reconnect()
        XCTAssertEqual(link.sync.ke, 2)
        XCTAssertFalse(relay.sent.contains("mobile.widgetKey.fetch"), "the grant came with mobile.ready")
        // The catch-up from scratch asks for reset once, then pages on from the cursor.
        XCTAssertEqual(Array(relay.sent.suffix(2)), ["mobile.widgets.sync", "mobile.widgets.sync"])
        XCTAssertEqual(held, ["build-status", "ci-status"], "what no page held is gone, nothing a later page held")
        XCTAssertEqual(link.status, .current)
        // Caught up: the next ready brings no grant again.
        let before = relay.sent.count
        reconnect()
        XCTAssertEqual(link.sync.ke, 2)
        XCTAssertEqual(Array(relay.sent.dropFirst(before)), ["mobile.widgets.sync"])
    }

    func testAResetCutOffByTheConnectionStartsAgain() throws {
        try synced()
        relay.rotate(republish: [("build-status", try fixture("build-status"))], grantFor: xpub)
        relay.publish("ci-status", body: try fixture("kv-ref"))
        relay.pageSize = 1
        // The grant comes; the first page of the reset arrives, then the connection drops.
        link.disconnected()
        relay.ready().forEach(link.receive)
        // The grant came after the ready's own catch-up went out: the one from scratch follows it.
        let first = try XCTUnwrap(outbox.first { $0["reset"] as? Bool == true })
        XCTAssertEqual(str(first["type"]), "mobile.widgets.sync")
        outbox.removeAll()
        relay.handle(first).forEach(link.receive)
        outbox.removeAll()
        XCTAssertEqual(held, ["build-status", "waiting-panes"], "nothing is dropped before the last page")
        reconnect()
        XCTAssertEqual(held, ["build-status", "ci-status"])
        XCTAssertNil(link.sync.state.resetNext)
    }

    func testQuotaAndWhatWasFull() {
        link.ready()
        XCTAssertNil(link.sync.quota)
        link.receive(["type": "mobile.widgets.quota", "limits": ["widgets": 10, "storageBytes": 5_242_880], "used": ["widgets": 10, "storageBytes": 1295]])
        XCTAssertEqual(link.sync.quota, AgentWidgetQuota(limits: ["widgets": 10, "storageBytes": 5_242_880], used: ["widgets": 10, "storageBytes": 1295]))
        link.receive(["type": "mobile.widgets.quotaFull", "which": "widgets"])
        XCTAssertEqual(link.sync.quota?.full, ["widgets"])
        // Still at the limit: still full.
        link.receive(["type": "mobile.widgets.quota", "limits": ["widgets": 10], "used": ["widgets": 10]])
        XCTAssertEqual(link.sync.quota?.full, ["widgets"])
        // Room again.
        link.receive(["type": "mobile.widgets.quota", "limits": ["widgets": 10], "used": ["widgets": 9]])
        XCTAssertEqual(link.sync.quota?.full, [])
        XCTAssertTrue(isWidgetFrame(["type": "mobile.widgets.quota"]))
        XCTAssertTrue(isWidgetFrame(["type": "mobile.widgets.quotaFull"]))
    }

    /// The relay says a limit is full at most once a day: a storage warning stays until there is
    /// more room than when it came, and one that came before any quota counts from the next.
    func testAStorageWarningClearsOnlyOnceThereIsMoreRoomThanWhenItCame() {
        link.ready()
        link.receive(["type": "mobile.widgets.quota", "limits": ["widgets": 10, "storageBytes": 1000], "used": ["widgets": 3, "storageBytes": 900]])
        link.receive(["type": "mobile.widgets.quotaFull", "which": "storage"])
        XCTAssertEqual(link.sync.quota?.full, ["storage"])
        XCTAssertEqual(link.sync.quota?.storageFull, true)
        link.receive(["type": "mobile.widgets.quota", "limits": ["widgets": 10, "storageBytes": 1000], "used": ["widgets": 3, "storageBytes": 950]])
        XCTAssertEqual(link.sync.quota?.full, ["storage"], "less room than then")
        link.receive(["type": "mobile.widgets.quota", "limits": ["widgets": 10, "storageBytes": 1000], "used": ["widgets": 3, "storageBytes": 900]])
        XCTAssertEqual(link.sync.quota?.full, ["storage"], "the same room as then")
        link.receive(["type": "mobile.widgets.quota", "limits": ["widgets": 10, "storageBytes": 1000], "used": ["widgets": 2, "storageBytes": 899]])
        XCTAssertEqual(link.sync.quota?.full, [])
        XCTAssertEqual(link.sync.quota?.storageFull, false)
    }

    func testAWarningBeforeAnyQuotaCountsFromTheNextAndWritesClearAtOnce() {
        link.ready()
        link.receive(["type": "mobile.widgets.quotaFull", "which": "storage"])
        link.receive(["type": "mobile.widgets.quotaFull", "which": "writes"])
        XCTAssertEqual(link.sync.quota?.full, ["storage", "writes"])
        link.receive(["type": "mobile.widgets.quota", "limits": ["widgets": 10, "storageBytes": 1000], "used": ["widgets": 3, "storageBytes": 990]])
        XCTAssertEqual(link.sync.quota?.full, ["storage"], "writes free themselves within a minute")
        link.receive(["type": "mobile.widgets.quota", "limits": ["widgets": 10, "storageBytes": 1000], "used": ["widgets": 3, "storageBytes": 990]])
        XCTAssertEqual(link.sync.quota?.full, ["storage"])
        // The limit raised is more room too.
        link.receive(["type": "mobile.widgets.quota", "limits": ["widgets": 10, "storageBytes": 2000], "used": ["widgets": 3, "storageBytes": 990]])
        XCTAssertEqual(link.sync.quota?.full, [])
    }

    func testContentUsedIsRoundedDownButNeverZeroOrFullWhileThereIsRoom() {
        func percent(_ used: Int64) -> Int { AgentWidgetQuota(limits: ["storageBytes": 1000], used: ["storageBytes": used]).storagePercent }
        XCTAssertEqual(percent(0), 0)
        XCTAssertEqual(percent(1), 1)
        XCTAssertEqual(percent(505), 50)
        XCTAssertEqual(percent(999), 99)
        XCTAssertEqual(percent(1000), 100)
    }

    func testAPageThatGoesNowhereIsNotAskedForAgain() throws {
        try synced()
        reconnect()
        let syncs = relay.sent.filter { $0 == "mobile.widgets.sync" }.count
        // The catch-up asked from the cursor; a page that says more but ends where it was asked from.
        link.receive(["type": "mobile.widgets", "cursor": link.sync.state.cursor, "more": true, "envelopes": [Any]()])
        XCTAssertTrue(outbox.isEmpty)
        XCTAssertEqual(relay.sent.filter { $0 == "mobile.widgets.sync" }.count, syncs)
        XCTAssertEqual(held, ["build-status", "waiting-panes"])
    }
}
