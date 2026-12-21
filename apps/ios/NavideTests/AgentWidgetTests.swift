import XCTest
@testable import Navide

/// The shared fixtures in apps/docs/mobile/widget-fixtures: every valid one
/// draws, and each invalid one gets the phone's answer for it.
final class AgentWidgetTests: XCTestCase {
    private let fixtures = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        .appendingPathComponent("docs/mobile/widget-fixtures")

    private func parse(_ folder: String, _ name: String) throws -> AgentWidgetParse {
        parseAgentWidget(try Data(contentsOf: fixtures.appendingPathComponent(folder).appendingPathComponent(name)))
    }

    private func widget(_ p: AgentWidgetParse, file: StaticString = #filePath, line: UInt = #line) throws -> AgentWidgetDefinition {
        guard case .widget(let w) = p else { XCTFail("not a widget: \(p)", file: file, line: line); throw XCTSkip() }
        return w
    }

    func testEveryValidFixtureDrawsEverySizeItLaysOut() throws {
        let names = try FileManager.default.contentsOfDirectory(atPath: fixtures.appendingPathComponent("valid").path).filter { $0.hasSuffix(".json") }
        XCTAssertEqual(names.count, 5)
        for name in names {
            let raw = try JSONSerialization.jsonObject(with: Data(contentsOf: fixtures.appendingPathComponent("valid/\(name)"))) as? [String: Any]
            let w = try widget(try parse("valid", name))
            XCTAssertEqual(Set(w.layouts.keys.map(\.rawValue)), Set((raw?["layouts"] as? [String: Any])?.keys.map { $0 } ?? []), name)
        }
    }

    func testTheBuildStatusFixtureBindsAndLeadsToItsOwnPage() throws {
        let w = try widget(try parse("valid", "build-status.json"))
        XCTAssertEqual(w.route.absoluteString, "navide://widget/build-status")
        guard case .stack(.v, let children, .s, .start)? = w.layouts[.small] else { return XCTFail("small layout") }
        XCTAssertEqual(children.count, 4)
        guard case .progress(.bound(let path), true, .accent) = children[2] else { return XCTFail("progress") }
        XCTAssertEqual(path.resolve(data: w.data, row: nil), .number(0.6))
    }

    func testTimelineThenKeyValueThenData() throws {
        let w = try widget(try parse("valid", "countdown-timeline.json"))
        XCTAssertEqual(w.dataInForce(now: 0, kvValue: nil)["left"], .number(3))
        XCTAssertEqual(w.dataInForce(now: 0, kvValue: .object(["left": .number(9)]))["left"], .number(9))
        XCTAssertEqual(w.dataInForce(now: 1797638400000, kvValue: .object(["left": .number(9)]))["left"], .number(1))
        XCTAssertEqual(w.dataInForce(now: 9_999_999_999_999, kvValue: nil)["label"], .string("Release day"))
        let kv = try widget(try parse("valid", "kv-ref.json"))
        XCTAssertEqual(kv.dataRef, "kv:ci/main")
    }

    func testListRowsBindToTheRow() throws {
        let w = try widget(try parse("valid", "task-list.json"))
        guard case .stack(_, let children, _, _)? = w.layouts[.medium], case .list(let path, let item, 4) = children[2],
              case .stack(.h, let cells, _, _) = item, case .text(.bound(let name), _, _, _, _) = cells[1] else { return XCTFail("list") }
        let rows = path.resolve(data: w.data, row: nil)?.array ?? []
        XCTAssertEqual(rows.map { name.resolve(data: w.data, row: $0) }, [.string("fake-codex"), .string("release")])
    }

    func testEachInvalidFixtureGetsThePhonesAnswer() throws {
        func invalid(_ name: String, _ code: String, line: UInt = #line) throws {
            XCTAssertEqual(try parse("invalid", name), .invalid(code), name, line: line)
        }
        try invalid("bad-id.json", "bad_id")
        try invalid("no-layout.json", "no_layout")
        try invalid("unknown-size.json", "no_layout")
        // Left out on the phone, which leaves nothing to draw.
        try invalid("bind-expression.json", "no_layout")
        try invalid("image-url-node.json", "no_layout")
        try invalid("text-and-bind.json", "no_layout")
        try invalid("unknown-icon.json", "no_layout")
        // Over a limit: nothing is drawn.
        try invalid("chart-too-many-values.json", "too_large")
        try invalid("list-too-many-rows.json", "too_large")
        XCTAssertEqual(try parse("invalid", "version-2.json"), .needsUpdate(id: "x", title: "x"))
        // A colour value or an outside route is ignored, the widget still draws.
        let hex = try widget(try parse("invalid", "hex-color.json"))
        guard case .text(_, _, .default, _, _)? = hex.layouts[.small] else { return XCTFail("colour") }
        XCTAssertEqual(try widget(try parse("invalid", "external-route.json")).route.absoluteString, "navide://widget/x")
    }

    func testLimitsStopTheWholeWidget() {
        func def(_ small: Any, extra: [String: Any] = [:]) -> Data {
            var o: [String: Any] = ["v": 1, "id": "x", "title": "x", "layouts": ["small": small]]
            o.merge(extra) { $1 }
            return try! JSONSerialization.data(withJSONObject: o)
        }
        let leaf: [String: Any] = ["type": "spacer"]
        let wide: [String: Any] = ["type": "vstack", "children": Array(repeating: ["type": "hstack", "children": Array(repeating: leaf, count: 4)], count: 12)]
        XCTAssertEqual(parseAgentWidget(def(wide)), .invalid("too_many_nodes"))
        var deep: [String: Any] = leaf
        for _ in 0..<6 { deep = ["type": "vstack", "children": [deep]] }
        XCTAssertEqual(parseAgentWidget(def(deep)), .invalid("too_deep"))
        XCTAssertEqual(parseAgentWidget(def(["type": "text", "text": String(repeating: "a", count: 201)])), .invalid("too_large"))
        XCTAssertEqual(parseAgentWidget(def(["type": "text", "text": "a\u{0007}"])), .invalid("too_large"))
        XCTAssertEqual(parseAgentWidget(def(["type": "number", "value": 1, "unit": "123456789"])), .invalid("too_large"))
        XCTAssertEqual(parseAgentWidget(def(leaf, extra: ["data": ["s": String(repeating: "a", count: 17 * 1024)]])), .invalid("too_large"))
        XCTAssertEqual(parseAgentWidget(Data(repeating: 0x20, count: 32 * 1024 + 1)), .invalid("too_large"))
        let late: [String: Any] = ["at": 2, "data": [:] as [String: Any]], early: [String: Any] = ["at": 1, "data": [:] as [String: Any]]
        XCTAssertEqual(parseAgentWidget(def(leaf, extra: ["timeline": [late, early]])), .invalid("bad_timeline"))
    }

    func testBindPathsAreOnlyPaths() {
        XCTAssertNotNil(WPath("$"))
        XCTAssertNotNil(WPath("$.build.steps[0].label"))
        XCTAssertNotNil(WPath("@.name"))
        for bad in ["", "x", "$.", "$.1a", "$[100]", "$.a.b.c.d.e.f.g", "$.a+1", "$..a", "$[0", "$.a b"] {
            XCTAssertNil(WPath(bad), bad)
        }
    }

    func testOnlyInAppRoutes() {
        for ok in ["navide://panes", "navide://notifications", "navide://pane/dev-1%00ws%00a%20b", "navide://widget/build-status"] {
            XCTAssertNotNil(agentWidgetRoute(ok), ok)
        }
        for bad in ["https://example.test", "navide://settings", "navide://pair?x=1", "javascript:alert(1)", "navide://widget/Bad",
                    "navide://pane/abc", "navide://pane/d%00w%00中"] {
            XCTAssertNil(agentWidgetRoute(bad), bad)
        }
    }

    func testTheStoreKeepsDrawableWidgetsUpToTheLimit() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("agent-widgets-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: dir) }
        let store = AgentWidgetStore(directory: dir)
        XCTAssertTrue(store.save(try Data(contentsOf: fixtures.appendingPathComponent("valid/build-status.json"))))
        XCTAssertFalse(store.save(try Data(contentsOf: fixtures.appendingPathComponent("invalid/bad-id.json"))))
        XCTAssertNotNil(store.load("build-status"))
        for i in 1..<AgentWidgetLimits.widgetsPerAccount {
            XCTAssertTrue(store.save(Data("{\"v\":1,\"id\":\"w\(i)\",\"title\":\"w\",\"layouts\":{\"small\":{\"type\":\"spacer\"}}}".utf8)))
        }
        XCTAssertFalse(store.save(Data("{\"v\":1,\"id\":\"one-more\",\"title\":\"w\",\"layouts\":{\"small\":{\"type\":\"spacer\"}}}".utf8)))
        XCTAssertTrue(store.save(try Data(contentsOf: fixtures.appendingPathComponent("valid/build-status.json"))), "replacing is not adding")
        store.remove("build-status")
        XCTAssertNil(store.load("build-status"))
        XCTAssertEqual(store.all().count, AgentWidgetLimits.widgetsPerAccount - 1)
    }

    private func excludedFromBackup(_ url: URL) throws -> Bool {
        try XCTUnwrap(url.resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup)
    }

    /// Widget definitions, their data and the store's other files stay out of backups: the store's folder is excluded.
    func testTheStoreIsExcludedFromBackupAfterEachSave() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("agent-widgets-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: dir) }
        let saves: [(AgentWidgetStore) throws -> Void] = [
            { XCTAssertTrue($0.save(try Data(contentsOf: self.fixtures.appendingPathComponent("valid/build-status.json")))) },
            { $0.saveData("build-status", Data("{}".utf8)) },
            { $0.saveKVValues(["ci": 1]) },
            { $0.saveResyncSince(1) },
            { $0.saveNeedsAnotherComputer(true) },
            { $0.saveUnknownComputerWidgets(["build-status": "dev-9"]) },
        ]
        for save in saves {
            try? FileManager.default.removeItem(at: dir)
            try save(AgentWidgetStore(directory: dir))
            XCTAssertTrue(try excludedFromBackup(dir))
        }
    }

    func testRemovingAWidgetForgetsWhereItCameFrom() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("agent-widgets-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: dir) }
        let store = AgentWidgetStore(directory: dir)
        let meta = AgentWidgetMeta(by: "dev-1", agent: "release · codex", updatedAt: 1_797_000_000_000)
        XCTAssertTrue(store.save(try Data(contentsOf: fixtures.appendingPathComponent("valid/build-status.json")), meta: meta))
        XCTAssertEqual(store.meta("build-status"), meta)
        XCTAssertEqual(HeldAgentWidget.all(store).map(\.id), ["build-status"])
        store.remove("build-status")
        XCTAssertNil(store.meta("build-status"))
        XCTAssertTrue(HeldAgentWidget.all(store).isEmpty)
        XCTAssertTrue(try FileManager.default.contentsOfDirectory(atPath: dir.appendingPathComponent("widgets").path).isEmpty)
    }

    func testNumbersAreFormattedForTheirKind() {
        XCTAssertEqual(agentWidgetNumber(0.6, .percent, decimals: 0, unit: nil).filter(\.isNumber), "60")
        XCTAssertEqual(agentWidgetNumber(3, .plain, decimals: 0, unit: "days"), "3 days")
        XCTAssertFalse(agentWidgetNumber(4800, .duration, decimals: 0, unit: nil).isEmpty)
        XCTAssertTrue(agentWidgetNumber(1_834_000, .compact, decimals: 0, unit: nil).hasPrefix("1.8"))
    }

    /// While the phone needs another computer, its card shows alone: no full warning, no Space card.
    func testNeedingAnotherComputerHidesTheRoomAndTheFullWarnings() {
        let full = AgentWidgetQuota(limits: ["widgets": 10, "storageBytes": 1000], used: ["widgets": 10, "storageBytes": 1000], full: ["widgets", "storage"])
        XCTAssertNil(agentWidgetsRoom(full, needsAnotherComputer: true))
        XCTAssertEqual(agentWidgetsRoom(full, needsAnotherComputer: false), full)
        XCTAssertEqual(agentWidgetsRoom(full, needsAnotherComputer: false)?.widgetsFull, true)
        XCTAssertEqual(agentWidgetsRoom(full, needsAnotherComputer: false)?.storageFull, true)
    }

    /// One card for each computer whose widgets wait for it, none while the phone needs another computer.
    func testEachComputerNotPairedGetsOneCard() {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("agent-widgets-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: dir) }
        let store = AgentWidgetStore(directory: dir)
        XCTAssertEqual(agentWidgetsUnpairedComputers(store), [])
        store.saveUnknownComputerWidgets(["build-status": "dev-9", "deploys": "dev-9", "backups": "dev-8"])
        XCTAssertEqual(agentWidgetsUnpairedComputers(store), ["dev-8", "dev-9"])
        store.saveNeedsAnotherComputer(true)
        XCTAssertEqual(agentWidgetsUnpairedComputers(store), [])
        store.saveUnknownComputerWidgets([:])
        XCTAssertTrue(store.unknownComputerWidgets().isEmpty)
    }

    /// `-NavideNeedsAnotherComputer` holds for this launch only: nothing is written to the store's folder.
    func testDebugNeedsAnotherComputerIsNotWrittenToTheStore() {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("agent-widgets-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: dir); AgentWidgetStore.debugNeedsAnotherComputer = false }
        let store = AgentWidgetStore(directory: dir)
        AgentWidgetStore.debugNeedsAnotherComputer = true
        XCTAssertTrue(store.needsAnotherComputer())
        XCTAssertEqual(agentWidgetsUnpairedComputers(store), [])
        XCTAssertFalse(FileManager.default.fileExists(atPath: dir.path))
        // The next launch (the in-memory value gone) starts as before.
        AgentWidgetStore.debugNeedsAnotherComputer = false
        XCTAssertFalse(AgentWidgetStore(directory: dir).needsAnotherComputer())
    }

    /// Japanese is cut off at the large title size on a phone, so that page shows it inline; the others stay large.
    func testAgentWidgetsTitleFitsLargeExceptJapaneseOnAPhone() {
        XCTAssertFalse(agentWidgetsTitleFitsLarge("エージェントウィジェット", width: 402))
        XCTAssertTrue(agentWidgetsTitleFitsLarge("Agent 小工具", width: 402))
        XCTAssertTrue(agentWidgetsTitleFitsLarge("Agent widgets", width: 402))
    }

    func testPairAnotherComputerOpensPairingOnTopOfTheWidgetsPage() {
        XCTAssertEqual(pairingAnother(from: [.agentWidgets]), [.agentWidgets, .pairAnother])
        // Pressed twice: still one pairing page.
        XCTAssertEqual(pairingAnother(from: [.agentWidgets, .pairAnother]), [.agentWidgets, .pairAnother])
    }
}
