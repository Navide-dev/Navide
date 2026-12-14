import XCTest
@testable import Navide

final class SettingsTests: XCTestCase {
    private let catalogFrame: JSONObject = [
        "type": "mobile.settings.catalog", "reqId": "q", "deviceId": "d", "rev": 3,
        "sections": [
            ["id": "general", "label": "General", "groups": [
                ["id": "g", "label": "Behavior", "items": [
                    ["id": "a.bool", "label": "On", "type": "bool", "value": true, "writable": true, "tier": "b"],
                    ["id": "a.int", "label": "Minutes", "type": "int", "value": 30, "writable": true, "tier": "a", "min": 5, "max": 60, "unit": "minutes"],
                    ["id": "a.state", "label": "Guard", "type": "state", "value": "On", "writable": true, "tier": "a"],
                    ["id": "a.c", "label": "C", "type": "bool", "value": false, "writable": true, "tier": "c"],
                    ["id": "a.weird", "label": "?", "type": "slider", "value": 1, "writable": true, "tier": "a"],
                    ["id": "a.act", "label": "Act", "type": "action", "writable": true, "tier": "a"],
                    ["id": "list", "label": "Accounts", "type": "list", "writable": true, "tier": "a", "reorder": true,
                     "fields": [["id": "label", "label": "Name", "type": "text", "value": "", "writable": true, "tier": "a", "maxLength": 40]],
                     "rows": [["rowId": "r1", "label": "Work", "values": ["label": "Work"],
                               "actions": [["actionId": "del", "label": "Delete", "confirmText": "Delete?"], "bare"]]]],
                ]],
            ]],
            ["id": "empty", "label": "Empty", "groups": [["id": "x", "label": "", "items": []]]],
        ],
    ]

    func testCatalogKeepsKnownItemsAndMakesUnsafeOnesReadOnly() throws {
        guard case .settingsCatalog(let c)? = sessionEvent(catalogFrame) else { return XCTFail() }
        XCTAssertEqual(c.rev, 3)
        XCTAssertEqual(c.sections.map(\.id), ["general"])
        let items = c.sections[0].groups[0].items
        XCTAssertEqual(items.map(\.id), ["a.bool", "a.int", "a.state", "a.c", "list"])
        XCTAssertFalse(try XCTUnwrap(c.item("a.state")).writable)
        XCTAssertFalse(try XCTUnwrap(c.item("a.c")).writable)
        XCTAssertEqual(c.item("a.int")?.unit, "minutes")
        let row = try XCTUnwrap(c.item("list")?.rows.first)
        XCTAssertEqual(row.actions, [RowAction(actionId: "del", label: "Delete", confirmText: "Delete?")])
    }

    func testPushedChangesApplyAndKeepReadOnly() throws {
        guard case .settingsCatalog(let c)? = sessionEvent(catalogFrame) else { return XCTFail() }
        let pushed: JSONObject = ["type": "mobile.settings.changed", "deviceId": "d", "rev": 4,
                                  "items": [["id": "a.bool", "value": false, "writable": true], ["id": "a.c", "value": true, "writable": true]]]
        guard case .settingsChanged(_, let rev, let items, let reread)? = sessionEvent(pushed) else { return XCTFail() }
        XCTAssertFalse(reread)
        let next = c.applying(items, rev: rev)
        XCTAssertEqual(next.item("a.bool")?.value, .bool(false))
        XCTAssertEqual(next.item("a.c")?.value, .bool(true))
        XCTAssertFalse(try XCTUnwrap(next.item("a.c")).writable)
    }

    func testValueJsonText() {
        XCTAssertEqual(SettingValue.bool(true).jsonText, "true")
        XCTAssertEqual(SettingValue.int(30).jsonText, "30")
        XCTAssertEqual(SettingValue.string("auto").jsonText, "\"auto\"")
        XCTAssertEqual(SettingValue.null.jsonText, "null")
        XCTAssertEqual(SettingValue.strings(["r2", "r1"]).jsonText, "[\"r2\",\"r1\"]")
        XCTAssertEqual(SettingValue.string("a/b \"q\"").jsonText, "\"a/b \\\"q\\\"\"")
    }

    func testSignedMessagesFollowTheProtocolLayout() {
        XCTAssertEqual(String(decoding: settingsSetMessage(reqId: "q", phoneId: "p", deviceId: "d", id: "cli_profiles.label", rowId: "r1", sentAt: 5, valueJson: "\"Work\""), as: UTF8.self),
                       "navide/mobile-settings-set/v1\nq\np\nd\ncli_profiles.label\nr1\n5\n" + sha256hex("\"Work\""))
        XCTAssertEqual(String(decoding: settingsActionMessage(reqId: "q", phoneId: "p", deviceId: "d", actionId: "sync.now", rowId: "", sentAt: 5, argsJson: "{}"), as: UTF8.self),
                       "navide/mobile-settings-action/v1\nq\np\nd\nsync.now\n\n5\n" + sha256hex("{}"))
        XCTAssertEqual(String(decoding: confirmMessage(confirmId: "c", phoneId: "p", deviceId: "d", decision: .approve, sentAt: 5, digest: "g"), as: UTF8.self),
                       "navide/mobile-confirm/v1\nc\np\nd\napprove\n5\ng")
    }

    func testConfirmDigest() {
        let card = ConfirmCard(deviceId: "d", confirmId: "c", title: "T", body: "B",
                               items: [SettingOption(value: "x", label: "X: 1 → 2"), SettingOption(value: "y", label: "Y")], expiresAt: 1_700_000_000_000)
        XCTAssertEqual(card.digest, sha256hex("T\nB\nx\tX: 1 → 2\ny\tY\n1700000000000"))
        let empty = ConfirmCard(deviceId: "d", confirmId: "c", title: "T", body: "B", items: [], expiresAt: 7)
        XCTAssertEqual(empty.digest, sha256hex("T\nB\n\n7"))
    }

    func testSetFrameIsSignedOverItsOwnFields() throws {
        let keys = PhoneKeys(secretKey: (0..<32).map { UInt8($0) })
        let req = SettingsRequest.set(reqId: "q", deviceId: "d", id: "cli_profiles", rowId: "", value: .strings(["r2", "r1"]))
        let f = try XCTUnwrap(parseFrame(req.frame(phoneId: "p", sentAt: 9) { keys.sign($0) }))
        XCTAssertEqual(str(f["type"]), "mobile.settings.set")
        XCTAssertEqual(str(f["valueJson"]), "[\"r2\",\"r1\"]")
        let sig = try XCTUnwrap(fromBase64Url(str(f["sig"]) ?? ""))
        let message = settingsSetMessage(reqId: "q", phoneId: "p", deviceId: "d", id: "cli_profiles", rowId: "", sentAt: 9, valueJson: "[\"r2\",\"r1\"]")
        XCTAssertTrue(Ed25519.verify(publicKey: try XCTUnwrap(fromBase64Url(keys.publicKey)), message: message, signature: sig))
    }

    func testResultsCardsAndErrors() {
        XCTAssertEqual(sessionEvent(["type": "mobile.settings.set.result", "reqId": "q", "state": "needs_confirm", "confirmId": "c"]),
                       .settingsResult(SettingsResult(reqId: "q", state: "needs_confirm", confirmId: "c")))
        XCTAssertEqual(sessionEvent(["type": "error", "reqId": "q", "code": "desktop_offline"]),
                       .settingsResult(SettingsResult(reqId: "q", state: "offline", reason: "desktop_offline")))
        guard case .confirmOpened(let card)? = sessionEvent(["type": "mobile.confirm", "deviceId": "d", "confirmId": "c", "title": "T", "body": "",
                                                              "items": [["id": "x", "label": "X"]], "expiresAt": 10]) else { return XCTFail() }
        XCTAssertEqual(card.items.count, 1)
        XCTAssertNil(sessionEvent(["type": "mobile.confirm", "deviceId": "d", "title": "T", "expiresAt": 10]))
    }

    func testHelloLocaleIsThePickedLanguageOrThePhones() {
        XCTAssertEqual(appHelloLocale(.system, preferred: ["zh-Hant-TW"]), "zh-Hant-TW")
        XCTAssertEqual(appHelloLocale(.english, preferred: ["zh-Hant-TW"]), "en-US")
        XCTAssertEqual(appHelloLocale(.traditionalChinese, preferred: ["en-US"]), "zh-TW")
    }

    func testAComputerErrorNeverReplacesTheCatalogShown() {
        XCTAssertNil(sessionEvent(["type": "mobile.settings.catalog", "reqId": "q", "deviceId": "d", "rev": 0, "sections": [], "error": "failed"]))
        // A status answer with an error and no items changes no message (asked again on the next connection).
        XCTAssertEqual(sessionEvent(["type": "mobile.dispatch.statuses", "reqId": "q", "deviceId": "d", "items": [], "error": "bad_request"]),
                       .dispatchStatuses(reqId: "q", items: []))
    }
}

