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
                               "actions": [["actionId": "del", "label": "Delete", "confirmText": "Delete?", "destructive": true], "bare"]]]],
                    ["id": "a.wipe", "label": "Revoke all", "type": "action", "actionId": "x.wipe", "writable": true, "tier": "b", "destructive": true],
                ]],
            ]],
            ["id": "empty", "label": "Empty", "groups": [["id": "x", "label": "", "items": []]]],
        ],
    ]

    /// A test computer's key, made at run time.
    private let seed = sha256(utf8("settings-tests-" + String(42)))
    private var key: String { toBase64Url(Ed25519.publicKey(seed: seed)) }

    /// A frame as the computer sends it: content in a signed body.
    private func signed(_ f: JSONObject) -> JSONObject {
        let verb = f["type"] as! String, deviceId = f["deviceId"] as! String
        let reqId = verb == "mobile.settings.changed" ? "" : (f["reqId"] as? String ?? "")
        var content = f
        for k in ["type", "deviceId", "reqId"] { content[k] = nil }
        let body = encodeFrame(content)
        let sig = toBase64Url(Ed25519.sign(seed: seed, message: settingsViewMessage(verb: verb, deviceId: deviceId, phoneId: "p1", reqId: reqId, body: body)))
        return ["type": verb, "deviceId": deviceId, "reqId": reqId, "body": body, "sig": sig]
    }

    /// The verified event for a frame signed by the test computer.
    private func opened(_ f: JSONObject) -> TransportEvent? {
        guard case .settingsView(let v)? = sessionEvent(signed(f)) else { return nil }
        return v.open(key: key, phoneId: "p1")
    }

    func testCatalogKeepsKnownItemsAndMakesUnsafeOnesReadOnly() throws {
        guard case .settingsCatalog(let c, let reqId)? = opened(catalogFrame) else { return XCTFail() }
        XCTAssertEqual(reqId, "q")
        XCTAssertEqual(c.rev, 3)
        XCTAssertEqual(c.sections.map(\.id), ["general"])
        let items = c.sections[0].groups[0].items
        XCTAssertEqual(items.map(\.id), ["a.bool", "a.int", "a.state", "a.c", "list", "a.wipe"])
        XCTAssertFalse(try XCTUnwrap(c.item("a.state")).writable)
        XCTAssertFalse(try XCTUnwrap(c.item("a.c")).writable)
        XCTAssertEqual(c.item("a.int")?.unit, "minutes")
        let row = try XCTUnwrap(c.item("list")?.rows.first)
        XCTAssertEqual(row.actions, [RowAction(actionId: "del", label: "Delete", confirmText: "Delete?", destructive: true)])
        XCTAssertEqual(c.item("a.wipe")?.destructive, true)
        XCTAssertEqual(c.item("a.bool")?.destructive, false)
    }

    func testPushedChangesApplyAndKeepReadOnly() throws {
        guard case .settingsCatalog(let c, _)? = opened(catalogFrame) else { return XCTFail() }
        let pushed: JSONObject = ["type": "mobile.settings.changed", "deviceId": "d", "rev": 4,
                                  "items": [["id": "a.bool", "value": false, "writable": true], ["id": "a.c", "value": true, "writable": true]]]
        guard case .settingsChanged(_, let rev, let items, let reread, _)? = opened(pushed) else { return XCTFail() }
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

    func testApprovingSomeItemsSignsV2() throws {
        XCTAssertEqual(String(decoding: confirmMessage(confirmId: "gate:1", phoneId: "p", deviceId: "d", decision: .approve, sentAt: 5, digest: "g",
                                                       selected: ["i0", "i2"]), as: UTF8.self),
                       "navide/mobile-confirm/v2\ngate:1\np\nd\napprove\n5\ng\ni0,i2")
        let items = ["i0", "i1", "i2"].map { SettingOption(value: $0, label: $0.uppercased()) }
        let card = ConfirmCard(deviceId: "d", confirmId: "gate:1", title: "T", body: "B", items: items, expiresAt: 9, selectable: true)
        XCTAssertTrue(card.allows(["i2", "i0"]))
        XCTAssertFalse(card.allows([]))
        XCTAssertFalse(card.allows(["i0", "i0"]))
        XCTAssertFalse(card.allows(["i9"]))
        XCTAssertFalse(ConfirmCard(deviceId: "d", confirmId: "c", title: "T", body: "", items: items, expiresAt: 9).allows(["i0"]))
        XCTAssertEqual(card.selection(["i2", "i0"]), ["i0", "i2"])
        XCTAssertNil(card.selection(["i1", "i2", "i0"]))
        XCTAssertTrue(card.canApprove(unticked: ["i0", "i1"]))
        XCTAssertFalse(card.canApprove(unticked: ["i0", "i1", "i2"]))
        let revokeAll = ConfirmCard(deviceId: "d", confirmId: "c", title: "T", body: "B", items: [], expiresAt: 9)
        XCTAssertTrue(revokeAll.canApprove(unticked: []), "a card with no items can always be approved")

        let keys = PhoneKeys(secretKey: (0..<32).map { UInt8($0) })
        let f = try XCTUnwrap(parseFrame(SettingsRequest.confirm(reqId: "q", card: card, decision: .approve, selected: ["i0", "i2"])
            .frame(phoneId: "p", sentAt: 9) { keys.sign($0) }))
        XCTAssertEqual(f["selected"] as? [String], ["i0", "i2"])
        let message = confirmMessage(confirmId: "gate:1", phoneId: "p", deviceId: "d", decision: .approve, sentAt: 9, digest: card.digest, selected: ["i0", "i2"])
        XCTAssertTrue(Ed25519.verify(publicKey: try XCTUnwrap(fromBase64Url(keys.publicKey)), message: message,
                                     signature: try XCTUnwrap(fromBase64Url(str(f["sig"]) ?? ""))))
        // Without a selection: v1, and no selected field.
        let all = try XCTUnwrap(parseFrame(SettingsRequest.confirm(reqId: "q", card: card, decision: .approve).frame(phoneId: "p", sentAt: 9) { keys.sign($0) }))
        XCTAssertNil(all["selected"])
    }

    func testChangeCardsComeToEveryPhoneAndMaySelect() {
        guard case .confirmOpened(let card)? = sessionEvent(["type": "mobile.confirm", "deviceId": "d", "confirmId": "gate:abc", "title": "T", "body": "B",
                                                              "items": [["id": "i0", "label": "A"], ["id": "i1", "label": "B"]], "expiresAt": 10,
                                                              "selectable": true]) else { return XCTFail() }
        XCTAssertTrue(card.selectable)
        guard case .confirmOpened(let one)? = sessionEvent(["type": "mobile.confirm", "deviceId": "d", "confirmId": "gate:x", "title": "T",
                                                             "items": [["id": "i0", "label": "A"]], "expiresAt": 10, "selectable": true]) else { return XCTFail() }
        XCTAssertFalse(one.selectable)
        XCTAssertFalse(card.destructive)
        for (value, red) in [(true, true), (false, false), ("true", false), (1, false)] as [(Any, Bool)] {
            guard case .confirmOpened(let c)? = sessionEvent(["type": "mobile.confirm", "deviceId": "d", "confirmId": "c-revoke", "title": "T",
                                                               "expiresAt": 10, "destructive": value]) else { return XCTFail() }
            XCTAssertEqual(c.destructive, red, "only a JSON true makes Approve red: \(value)")
        }
        XCTAssertEqual(sessionEvent(["type": "mobile.confirm.cleared", "deviceId": "d", "confirmId": "gate:abc", "outcome": "decided_elsewhere"]),
                       .confirmCleared(deviceId: "d", confirmId: "gate:abc", outcome: "decided_elsewhere"))
    }

    func testConfirmDigest() {
        let card = ConfirmCard(deviceId: "d", confirmId: "c", title: "T", body: "B",
                               items: [SettingOption(value: "x", label: "X: 1 → 2"), SettingOption(value: "y", label: "Y")], expiresAt: 1_700_000_000_000)
        XCTAssertEqual(card.digest, sha256hex("T\nB\nx\tX: 1 → 2\ny\tY\n1700000000000"))
        let empty = ConfirmCard(deviceId: "d", confirmId: "c", title: "T", body: "B", items: [], expiresAt: 7)
        XCTAssertEqual(empty.digest, sha256hex("T\nB\n\n7"))
    }

    /// A notice-only card: only a JSON true counts, nothing on it is pickable, and the digest is
    /// what it was (noticeOnly is not signed).
    func testANoticeOnlyCardIsReadOnlyOnAJsonTrue() throws {
        let items: [Any] = [["id": "x", "label": "X"], ["id": "y", "label": "Y"]]
        for (value, notice) in [(true, true), (false, false), ("true", false), (1, false)] as [(Any, Bool)] {
            let f: JSONObject = ["type": "mobile.confirm", "deviceId": "d", "confirmId": "c", "title": "T", "body": "B", "items": items,
                                 "expiresAt": 10, "selectable": true, "noticeOnly": value]
            guard case .confirmOpened(let c)? = sessionEvent(f) else { return XCTFail() }
            XCTAssertEqual(c.noticeOnly, notice, "\(value)")
            XCTAssertEqual(c.selectable, !notice, "\(value)")
            XCTAssertFalse(c.noticeOnly && c.allows(["x"]))
        }
        guard case .confirmOpened(let notice)? = sessionEvent(["type": "mobile.confirm", "deviceId": "d", "confirmId": "c", "title": "T", "body": "B",
                                                                "items": items, "expiresAt": 10, "noticeOnly": true]),
              case .confirmOpened(let plain)? = sessionEvent(["type": "mobile.confirm", "deviceId": "d", "confirmId": "c", "title": "T", "body": "B",
                                                               "items": items, "expiresAt": 10]) else { return XCTFail() }
        XCTAssertEqual(notice.digest, plain.digest)
        // Refused as read-only by the computer: said so.
        XCTAssertEqual(settingResultText(SettingsResult(reqId: "q", state: "failed", reason: "read_only")), L("settings_reason_read_only"))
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
        XCTAssertNil(sessionEvent(["type": "mobile.settings.catalog", "reqId": "q", "deviceId": "d", "body": "{}", "sig": "x", "error": "failed"]))
        // A status answer with an error and no items changes no message (asked again on the next connection).
        XCTAssertEqual(sessionEvent(["type": "mobile.dispatch.statuses", "reqId": "q", "deviceId": "d", "items": [], "error": "bad_request"]),
                       .dispatchStatuses(reqId: "q", items: []))
    }

    func testOnlyTheComputersSignatureOpensAView() throws {
        var frame = signed(catalogFrame)
        guard case .settingsView(let view)? = sessionEvent(frame) else { return XCTFail() }
        XCTAssertNotNil(view.open(key: key, phoneId: "p1"))
        // Another key, a changed body, a changed reqId or verb: nothing is shown.
        // Signed for another phone: a view relayed to this one does not open.
        XCTAssertNil(view.open(key: key, phoneId: "p2"))
        XCTAssertNil(view.open(key: toBase64Url(Ed25519.publicKey(seed: sha256(utf8("other")))), phoneId: "p1"))
        frame["body"] = (frame["body"] as! String).replacingOccurrences(of: "Accounts", with: "Accountz")
        guard case .settingsView(let tampered)? = sessionEvent(frame) else { return XCTFail() }
        XCTAssertNil(tampered.open(key: key, phoneId: "p1"))
        XCTAssertNil(SignedView(verb: view.verb, deviceId: view.deviceId, reqId: "other", body: view.body, sig: view.sig).open(key: key, phoneId: "p1"))
        XCTAssertNil(SignedView(verb: "mobile.settings.values", deviceId: view.deviceId, reqId: view.reqId, body: view.body, sig: view.sig).open(key: key, phoneId: "p1"))
        XCTAssertNil(SignedView(verb: view.verb, deviceId: "d2", reqId: view.reqId, body: view.body, sig: view.sig).open(key: key, phoneId: "p1"))
        // A frame without body and sig (the old shape) is not a view at all.
        XCTAssertNil(sessionEvent(catalogFrame))
    }

    func testViewMessageLayout() {
        XCTAssertEqual(String(decoding: settingsViewMessage(verb: "mobile.settings.changed", deviceId: "d", phoneId: "p", reqId: "", body: "{}"), as: UTF8.self),
                       "navide/mobile-settings-view/v1\nmobile.settings.changed\nd\np\n\n" + sha256hex("{}"))
    }
}

