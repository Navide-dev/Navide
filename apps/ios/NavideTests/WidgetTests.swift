import XCTest
@testable import Navide

final class WidgetTests: XCTestCase {
    private func pane(_ name: String, _ status: String, _ kind: AwaitingKind? = nil) -> PaneSummary {
        PaneSummary(name: name, agentKey: "claude", status: status, awaitingKind: kind, workspace: "w")
    }

    func testSnapshotListsWaitingPanesFirstWithTheirKind() {
        let roster = [DesktopRoster(deviceId: "d", deviceName: "Desk", panes: [
            pane("a", "running"), pane("b", "awaiting", .question), pane("c", "idle"), pane("e", "running", .permission),
        ])]
        let s = widgetSnapshot(roster: roster, paired: true, now: 5)
        XCTAssertEqual(s.panes.map(\.name), ["b", "e", "a", "c"])
        XCTAssertEqual(s.waiting.map(\.awaitingKind), [.question, .permission])
        XCTAssertEqual(s.count(.busy), 1)
        XCTAssertEqual(s.count(.idle), 1)
        XCTAssertEqual(s.panes[0].key, paneKey("d", roster[0].panes[1]))
        XCTAssertEqual(s.updatedAt, 5)
        XCTAssertEqual(widgetSnapshot(roster: roster, paired: false), .unpaired)
    }

    func testSnapshotRoundTripsAndHoldsNoSecrets() throws {
        let s = widgetSnapshot(roster: [DesktopRoster(deviceId: "d", deviceName: "Desk", panes: [pane("a", "idle")])], paired: true, now: 1)
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("snapshot-\(UUID().uuidString).json")
        defer { try? FileManager.default.removeItem(at: url) }
        s.save(to: url)
        XCTAssertEqual(WidgetSnapshot.load(from: url), s)
        let json = try String(contentsOf: url, encoding: .utf8)
        XCTAssertFalse(json.contains("token"))
        XCTAssertEqual(WidgetSnapshot.load(from: url.appendingPathExtension("missing")), .unpaired)
    }

    func testTheSnapshotIsExcludedFromBackupAfterEachSave() throws {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("snapshot-\(UUID().uuidString).json")
        defer { try? FileManager.default.removeItem(at: url) }
        for now in [Int64(1), 2] {
            widgetSnapshot(roster: [DesktopRoster(deviceId: "d", deviceName: "Desk", panes: [pane("a", "idle")])], paired: true, now: now).save(to: url)
            XCTAssertEqual(try url.resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup, true, "after save \(now)")
        }
    }

    func testLinksOpenTheRightPane() {
        let key = "d\u{0}my ws\u{0}Docs 中/1"
        let url = WidgetLink.url(paneKey: key)!
        XCTAssertEqual(url.scheme, "navide")
        XCTAssertEqual(WidgetLink.paneKey(from: url), key)
        XCTAssertNil(WidgetLink.paneKey(from: WidgetLink.home))
        XCTAssertNil(WidgetLink.paneKey(from: URL(string: "https://example.com/pane/x")!))
    }

    func testOnlyAsciiUnreservedCharactersStayUnencoded() throws {
        let url = try XCTUnwrap(WidgetLink.url(paneKey: "dev-1\u{0}my ws\u{0}文件/a.b~_-"))
        XCTAssertEqual(url.absoluteString, "navide://pane/dev-1%00my%20ws%00%E6%96%87%E4%BB%B6%2Fa.b~_-")
    }

    func testThePaneRouteMatchesTheComputersLiteral() throws {
        // The test vector shared with the computer and Android.
        let key = "3f2c8a1e-5b7d-4c9a-8e21-0d4b6f9a7c35\u{0}/Users/dev/專案 A/Agent-Team\u{0}開發指揮"
        let route = "navide://pane/3f2c8a1e-5b7d-4c9a-8e21-0d4b6f9a7c35%00%2FUsers%2Fdev%2F%E5%B0%88%E6%A1%88%20A%2FAgent-Team%00%E9%96%8B%E7%99%BC%E6%8C%87%E6%8F%AE"
        XCTAssertEqual(try XCTUnwrap(WidgetLink.url(paneKey: key)).absoluteString, route)
        XCTAssertEqual(WidgetLink.paneKey(from: try XCTUnwrap(URL(string: route))), key)
        // Lowercase hex decodes the same.
        XCTAssertEqual(WidgetLink.paneKey(from: try XCTUnwrap(URL(string: route.replacingOccurrences(of: "%E5%B0", with: "%e5%b0")))), key)
    }

    func testMalformedPaneRoutesAreRefused() {
        let over = "navide://pane/d%00w%00" + String(repeating: "a", count: 1021)  // 4 + 1021 units
        for bad in [
            "navide://pane/abc",                       // not three parts
            "navide://pane/d%00w",                     // two parts
            "navide://pane/d%00w%00p%00q",             // four parts
            "navide://pane/%00w%00p",                  // empty deviceId
            "navide://pane/d%00%00p",                  // empty workspace
            "navide://pane/d%00w%00",                  // empty pane name
            "navide://pane/d%00w%00p%0A",              // another control character
            "navide://pane/d%00w%00p%7F",              // DEL
            "navide://pane/d%00w%00%C2%85",            // a C1 control
            "navide://pane/d%00w%00%FF",               // not UTF-8
            "navide://pane/d%00w%00p%2",               // truncated escape
            "navide://pane/d%00w%00a+b",               // a character outside the set
            over,                                      // over 1024 units
        ] {
            XCTAssertNil(URL(string: bad).flatMap(WidgetLink.paneKey(from:)), bad)
        }
        XCTAssertEqual(WidgetLink.paneKey(from: URL(string: "navide://pane/d%00w%00" + String(repeating: "a", count: 1020))!),
                       "d\u{0}w\u{0}" + String(repeating: "a", count: 1020), "exactly 1024 units")
    }

    func testSyncWritesOnlyWhenThePanesChange() {
        var saved = 0, reloads = 0
        let sync = WidgetSync(save: { _ in saved += 1 }, reload: { reloads += 1 })
        let roster = [DesktopRoster(deviceId: "d", deviceName: "Desk", panes: [pane("a", "idle")])]
        sync.update(widgetSnapshot(roster: roster, paired: true, now: 1))
        sync.update(widgetSnapshot(roster: roster, paired: true, now: 2))
        XCTAssertEqual(saved, 1)
        XCTAssertEqual(reloads, 1)
        sync.update(widgetSnapshot(roster: [DesktopRoster(deviceId: "d", deviceName: "Desk", panes: [pane("a", "running")])], paired: true, now: 3))
        XCTAssertEqual(saved, 2)
        sync.update(.unpaired)
        XCTAssertEqual(reloads, 3)
    }

    func testWidgetsFollowTheLanguagePickedInTheApp() {
        let defaults = UserDefaults.standard
        let shared = UserDefaults(suiteName: WidgetSnapshot.appGroup)
        let before = defaults.string(forKey: AppLanguage.storageKey)
        defer {
            if let before { defaults.set(before, forKey: AppLanguage.storageKey) } else { defaults.removeObject(forKey: AppLanguage.storageKey) }
            shareLanguageWithWidgets()
        }
        defaults.set(AppLanguage.english.rawValue, forKey: AppLanguage.storageKey)
        shareLanguageWithWidgets()
        XCTAssertEqual(shared?.string(forKey: WidgetSnapshot.languageKey), "en-US")
        XCTAssertEqual(WL("widget_name"), "Panes")
        defaults.set(AppLanguage.traditionalChinese.rawValue, forKey: AppLanguage.storageKey)
        shareLanguageWithWidgets()
        XCTAssertEqual(WL("widget_name"), "分格狀態")
        defaults.set(AppLanguage.system.rawValue, forKey: AppLanguage.storageKey)
        shareLanguageWithWidgets()
        XCTAssertNil(shared?.string(forKey: WidgetSnapshot.languageKey))
    }

    func testPickingALanguageRedrawsEveryWidgetKind() {
        var reloaded: [String] = []
        shareLanguageWithWidgets(reload: { reloaded.append($0) })
        XCTAssertEqual(Set(reloaded), [WidgetSnapshot.widgetKind, AgentWidgetStore.widgetKind])
    }
}

