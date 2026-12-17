import CryptoKit
import XCTest
@testable import Navide

/// A fake computer and relay: everything the computer would seal and sign,
/// with keys made at run time.
private struct FakeComputer {
    let deviceId = "dev-1"
    let seed = randomBytes(32)
    let k = randomBytes(32)
    let dataPriv = Curve25519.KeyAgreement.PrivateKey()
    var desktop: PairedDesktop { PairedDesktop(deviceId: deviceId, deviceName: "Studio Mac", signingKey: toBase64Url(Ed25519.publicKey(seed: seed))) }
    var key: WidgetContentKey { WidgetContentKey(k)! }

    func seal(_ key: SymmetricKey, _ plain: Data, aad: String) -> (nonce: String, ct: String) {
        let box = try! AES.GCM.seal(plain, using: key, authenticating: Data(aad.utf8))
        return (toBase64Url(Array(box.nonce)), toBase64Url(Array(box.ciphertext + box.tag)))
    }

    func envelope(id: String, kind: String, rev: Int64, body: String, agent: String = "release · codex",
                  wid: String? = nil, signAgent: String? = nil, by: String? = nil) -> JSONObject {
        let wid = wid ?? key.hid("widget:" + id), by = by ?? deviceId
        let sig = toBase64Url(Ed25519.sign(seed: seed, message: widgetSignedMessage(by: by, wid: wid, kind: kind, rev: rev, body: body, agent: signAgent ?? agent)))
        let payload = try! JSONSerialization.data(withJSONObject: ["id": id, "body": body, "by": by, "agent": agent, "sig": sig])
        let s = seal(key.key, payload, aad: "navide/widget/v1\n\(wid)\n\(kind)\n\(rev)")
        return ["wid": wid, "kind": kind, "rev": rev, "nonce": s.nonce, "ct": s.ct]
    }

    var dataKey: JSONObject {
        let pub = toBase64Url(Array(dataPriv.publicKey.rawRepresentation))
        let s = seal(key.key, dataPriv.rawRepresentation, aad: "navide/widget-datakey/v1\n" + pub)
        return ["pub": pub, "nonce": s.nonce, "ct": s.ct]
    }

    /// What an outside writer does: it holds only the data public key and the kid.
    func value(_ name: String, rev: Int64, _ json: String) -> JSONObject {
        let kid = key.hid(name), eph = Curve25519.KeyAgreement.PrivateKey()
        let shared = try! eph.sharedSecretFromKeyAgreement(with: dataPriv.publicKey)
        let info = widgetKVInfo(kid: kid, rev: rev)
        let aes = shared.hkdfDerivedSymmetricKey(using: SHA256.self, salt: Data(), sharedInfo: Data(info.utf8), outputByteCount: 32)
        let s = seal(aes, Data(json.utf8), aad: info)
        return ["kid": kid, "rev": rev, "epk": toBase64Url(Array(eph.publicKey.rawRepresentation)), "nonce": s.nonce, "ct": s.ct]
    }

    /// The computer's answer to mobile.widgetKey.request.
    func grant(_ request: JSONObject, phoneId: String, signWith: [UInt8]? = nil) -> JSONObject {
        let reqId = request["reqId"] as! String, xpub = request["xpub"] as! String
        let eph = Curve25519.KeyAgreement.PrivateKey()
        let peer = try! Curve25519.KeyAgreement.PublicKey(rawRepresentation: fromBase64Url(xpub)!)
        let info = widgetKeyInfo(phoneId: phoneId, reqId: reqId)
        let aes = try! eph.sharedSecretFromKeyAgreement(with: peer)
            .hkdfDerivedSymmetricKey(using: SHA256.self, salt: Data(), sharedInfo: Data(info.utf8), outputByteCount: 32)
        let s = seal(aes, Data(k), aad: info)
        let epk = toBase64Url(Array(eph.publicKey.rawRepresentation))
        let sig = Ed25519.sign(seed: signWith ?? seed, message: widgetKeyGrantMessage(deviceId: deviceId, phoneId: phoneId, reqId: reqId, xpub: xpub, epk: epk, nonce: s.nonce, ct: s.ct))
        return ["type": "mobile.widgetKey", "reqId": reqId, "deviceId": deviceId, "epk": epk, "nonce": s.nonce, "ct": s.ct, "sig": toBase64Url(sig)]
    }
}

final class WidgetEnvelopeTests: XCTestCase {
    private let fixtures = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        .deletingLastPathComponent().appendingPathComponent("mobile/docs/widget-fixtures/valid")
    private var dir: URL!
    private let computer = FakeComputer()
    private let phoneSeed = randomBytes(32)
    private var savedKey: [UInt8]?

    override func setUp() {
        dir = FileManager.default.temporaryDirectory.appendingPathComponent("widget-sync-\(UUID().uuidString)")
        savedKey = nil
    }

    override func tearDown() { try? FileManager.default.removeItem(at: dir) }

    private func fixture(_ name: String) throws -> String { try String(contentsOf: fixtures.appendingPathComponent(name + ".json"), encoding: .utf8) }

    private func sync(key: [UInt8]? = nil) -> AgentWidgetSync {
        let c = computer, seed = phoneSeed
        return AgentWidgetSync(store: AgentWidgetStore(directory: dir), phoneId: "phone-1", desktops: { [c.desktop] },
                               sign: { toBase64Url(Ed25519.sign(seed: seed, message: $0)) },
                               loadKey: { key }, saveKey: { [weak self] in self?.savedKey = $0 }, now: { 1_797_000_000_000 })
    }

    private func held(_ s: AgentWidgetSync) -> [String] { HeldAgentWidget.all(s.store).map(\.id).sorted() }

    func testHashedIdsDependOnTheKeyAndTheName() {
        let a = WidgetContentKey(computer.k)!, b = WidgetContentKey(randomBytes(32))!
        XCTAssertEqual(a.hid("widget:ci"), WidgetContentKey(computer.k)!.hid("widget:ci"))
        XCTAssertNotEqual(a.hid("widget:ci"), a.hid("kv:ci"))
        XCTAssertNotEqual(a.hid("widget:ci"), b.hid("widget:ci"))
        XCTAssertEqual(fromBase64Url(a.hid("widget:ci"))?.count, 32)
        XCTAssertNil(WidgetContentKey(randomBytes(16)))
    }

    func testThePhoneGetsTheKeyFromAPairedComputerAndThenCatchesUp() throws {
        let s = sync()
        let out = s.start()
        XCTAssertEqual(out.count, 1)
        let request = out[0]
        XCTAssertEqual(str(request["type"]), "mobile.widgetKey.request")
        XCTAssertEqual(str(request["deviceId"]), "dev-1")
        let signed = widgetKeyRequestMessage(reqId: str(request["reqId"])!, phoneId: "phone-1", deviceId: "dev-1",
                                             xpub: str(request["xpub"])!, sentAt: millis(request["sentAt"])!)
        XCTAssertTrue(verifySignature(publicKey: toBase64Url(Ed25519.publicKey(seed: phoneSeed)), message: signed, signature: str(request["sig"])!))

        // A grant signed by anyone but the paired computer is ignored.
        XCTAssertTrue(s.handle(computer.grant(request, phoneId: "phone-1", signWith: randomBytes(32))).isEmpty)
        XCTAssertNil(savedKey)
        // So is one for another phone.
        XCTAssertTrue(s.handle(computer.grant(request, phoneId: "phone-2")).isEmpty)

        let next = s.handle(computer.grant(request, phoneId: "phone-1"))
        XCTAssertEqual(savedKey, computer.k)
        XCTAssertEqual(next.map { str($0["type"]) }, ["mobile.widgets.sync"])
        XCTAssertEqual(millis(next[0]["cursor"]), 0)
        // The request is used up.
        XCTAssertTrue(s.handle(computer.grant(request, phoneId: "phone-1")).isEmpty)
    }

    func testSyncOpensDefinitionsDataAndValues() throws {
        let s = sync(key: computer.k)
        _ = s.handle(["type": "mobile.widgets", "reqId": "r", "cursor": 7, "dataKey": computer.dataKey,
                      "envelopes": [computer.envelope(id: "ci-status", kind: "def", rev: 10, body: try fixture("kv-ref")),
                                    computer.envelope(id: "build-status", kind: "def", rev: 11, body: try fixture("build-status")),
                                    computer.envelope(id: "build-status", kind: "data", rev: 12, body: #"{"data":{"name":"Nightly","percent":0.9}}"#)],
                      "values": [computer.value("kv:ci/main", rev: 5, #"{"branch":"main","state":"Passing","seconds":42}"#)]])
        XCTAssertEqual(s.state.cursor, 7)
        XCTAssertEqual(held(s), ["build-status", "ci-status"])
        guard case .widget(let build)? = s.store.load("build-status") else { return XCTFail() }
        XCTAssertEqual(build.data["name"], .string("Nightly"))
        XCTAssertEqual(s.store.meta("build-status"), AgentWidgetMeta(by: "dev-1", agent: "release · codex", updatedAt: 12))
        XCTAssertEqual(s.store.kvValue("kv:ci/main")?["state"], .string("Passing"))
    }

    func testEnvelopesThatDoNotCheckOutAreDropped() throws {
        let s = sync(key: computer.k)
        let body = try fixture("build-status")
        var tampered = computer.envelope(id: "build-status", kind: "def", rev: 1, body: body, agent: "x", signAgent: "release · codex")
        _ = s.handle(["type": "mobile.widgets", "cursor": 1, "envelopes": [
            // Sealed under another id's wid.
            computer.envelope(id: "build-status", kind: "def", rev: 1, body: body, wid: computer.key.hid("widget:other")),
            // agent changed after signing.
            tampered,
            // From a computer this phone has not paired with.
            computer.envelope(id: "build-status", kind: "def", rev: 1, body: body, by: "dev-9"),
        ]])
        XCTAssertTrue(held(s).isEmpty)
        XCTAssertEqual(s.unknownComputers, ["dev-9"])
        // Ciphertext changed in transit.
        tampered = computer.envelope(id: "build-status", kind: "def", rev: 2, body: body)
        tampered["ct"] = toBase64Url(Array(fromBase64Url(tampered["ct"] as! String)!.reversed()))
        _ = s.handle(["type": "mobile.widgets.changed", "cursor": 2, "envelopes": [tampered]])
        XCTAssertTrue(held(s).isEmpty)
        // Under another account's K.
        let other = WidgetContentKey(randomBytes(32))!
        XCTAssertEqual(openWidgetEnvelope(WidgetEnvelope(json: computer.envelope(id: "build-status", kind: "def", rev: 3, body: body))!,
                                          key: other, desktops: [computer.desktop]), .rejected)
    }

    func testOlderRevisionsAndGapsInTheCursor() throws {
        let s = sync(key: computer.k)
        let body = try fixture("build-status")
        _ = s.handle(["type": "mobile.widgets", "cursor": 1, "envelopes": [computer.envelope(id: "build-status", kind: "def", rev: 20, body: body)]])
        // A change two past the cursor: sync instead of applying.
        let out = s.handle(["type": "mobile.widgets.changed", "cursor": 3,
                            "envelopes": [computer.envelope(id: "build-status", kind: "removed", rev: 30, body: "{}")]])
        XCTAssertEqual(out.map { str($0["type"]) }, ["mobile.widgets.sync"])
        XCTAssertEqual(millis(out[0]["cursor"]), 1)
        XCTAssertEqual(held(s), ["build-status"])
        // A removal older than the definition changes nothing.
        _ = s.handle(["type": "mobile.widgets.changed", "cursor": 2,
                      "envelopes": [computer.envelope(id: "build-status", kind: "removed", rev: 19, body: "{}")]])
        XCTAssertEqual(held(s), ["build-status"])
        XCTAssertEqual(s.state.cursor, 2)
        // A change already seen is ignored.
        XCTAssertTrue(s.handle(["type": "mobile.widgets.changed", "cursor": 2, "envelopes": []]).isEmpty)
        _ = s.handle(["type": "mobile.widgets.changed", "cursor": 3,
                      "envelopes": [computer.envelope(id: "build-status", kind: "removed", rev: 30, body: "{}")]])
        XCTAssertTrue(held(s).isEmpty)
        // And a definition older than the removal does not bring it back.
        _ = s.handle(["type": "mobile.widgets.changed", "cursor": 4, "envelopes": [computer.envelope(id: "build-status", kind: "def", rev: 25, body: body)]])
        XCTAssertTrue(held(s).isEmpty)
    }

    func testRemovingOnThePhoneIsASignedEnvelopeSentUntilTheRelayHoldsIt() throws {
        let s = sync(key: computer.k)
        _ = s.handle(["type": "mobile.widgets", "cursor": 1, "envelopes": [computer.envelope(id: "build-status", kind: "def", rev: 1, body: try fixture("build-status"))]])
        let frame = try XCTUnwrap(s.remove("build-status"))
        XCTAssertTrue(held(s).isEmpty)
        let e = try XCTUnwrap(WidgetEnvelope(json: frame["envelope"]))
        XCTAssertEqual(e.wid, computer.key.hid("widget:build-status"))
        XCTAssertEqual(e.kind, "removed")
        XCTAssertGreaterThan(e.rev, 1)
        // What a computer does: open it under K and check the phone's own key.
        let phone = PairedDesktop(deviceId: "phone:phone-1", deviceName: "", signingKey: toBase64Url(Ed25519.publicKey(seed: phoneSeed)))
        guard case .opened(let w) = openWidgetEnvelope(e, key: computer.key, desktops: []) else { return XCTFail() }
        XCTAssertEqual(w.by, "phone:phone-1")
        XCTAssertTrue(verifySignature(publicKey: phone.signingKey,
                                      message: widgetSignedMessage(by: w.by, wid: e.wid, kind: "removed", rev: e.rev, body: w.body, agent: w.agent),
                                      signature: str(((try JSONSerialization.jsonObject(with: Data(widgetOpen(computer.key.key, nonce: e.nonce!, ct: e.ct!,
                                          aad: "navide/widget/v1\n\(e.wid)\nremoved\n\(e.rev)")!))) as! JSONObject)["sig"])!))
        // Not yet accepted: sent again on the next connection, also after a restart.
        let again = sync(key: computer.k).start()
        XCTAssertEqual(again.map { str($0["type"]) }, ["mobile.widget.remove", "mobile.widgets.sync"])
        XCTAssertEqual(str(again[0]["reqId"]), str(frame["reqId"]))
        _ = s.handle(["type": "mobile.widget.remove.accepted", "reqId": str(frame["reqId"])!, "wid": e.wid])
        XCTAssertEqual(sync(key: computer.k).start().map { str($0["type"]) }, ["mobile.widgets.sync"])
    }

    func testOnlyRemovalsMadeWithTheKeyRemoveAndNoRevRunsAhead() throws {
        let s = sync(key: computer.k)
        let tasks = try fixture("task-list")
        _ = s.handle(["type": "mobile.widgets", "cursor": 1, "envelopes": [
            computer.envelope(id: "build-status", kind: "def", rev: 1, body: try fixture("build-status")),
            computer.envelope(id: "waiting-panes", kind: "def", rev: 1, body: tasks),
        ]])
        let wid = computer.key.hid("widget:waiting-panes")
        // A marker the relay could have made itself: no ciphertext, so nothing happens and no rev is kept.
        _ = s.handle(["type": "mobile.widgets.changed", "cursor": 2, "envelopes": [["wid": wid, "kind": "removed", "rev": 9_000_000_000_000_000]]])
        XCTAssertEqual(held(s), ["build-status", "waiting-panes"])
        XCTAssertNil(s.state.revs["\(wid)/removed"])
        // A rev more than a day ahead of the phone's clock is ignored, even sealed and signed.
        let now: Int64 = 1_797_000_000_000
        _ = s.handle(["type": "mobile.widgets.changed", "cursor": 3, "envelopes": [computer.envelope(id: "waiting-panes", kind: "removed", rev: now + widgetRevAhead + 1, body: "{}")]])
        XCTAssertEqual(held(s), ["build-status", "waiting-panes"])
        // A phone may only remove: a definition "from a phone" is dropped.
        let other = randomBytes(32)
        let fake = computer.envelope(id: "build-status", kind: "def", rev: 5, body: tasks, by: "phone:phone-2")
        _ = s.handle(["type": "mobile.widgets.changed", "cursor": 4, "envelopes": [fake]])
        XCTAssertEqual(s.store.meta("build-status")?.updatedAt, 1)
        // Another phone of the account removed it: sealed under K, so it is taken.
        let removal = try XCTUnwrap(sealWidgetRemoval(id: "waiting-panes", rev: 7, key: computer.key, phoneId: "phone-2",
                                                      sign: { toBase64Url(Ed25519.sign(seed: other, message: $0)) }))
        _ = s.handle(["type": "mobile.widgets.changed", "cursor": 5, "envelopes": [removal]])
        XCTAssertEqual(held(s), ["build-status"])
        // The same made under another account's K is not.
        let foreign = try XCTUnwrap(sealWidgetRemoval(id: "build-status", rev: 8, key: WidgetContentKey(randomBytes(32))!, phoneId: "phone-2",
                                                      sign: { toBase64Url(Ed25519.sign(seed: other, message: $0)) }))
        _ = s.handle(["type": "mobile.widgets.changed", "cursor": 6, "envelopes": [foreign]])
        XCTAssertEqual(held(s), ["build-status"])
    }

    func testAResetDropsWhatIsGoneButNeverRollsBack() throws {
        let s = sync(key: computer.k)
        _ = s.handle(["type": "mobile.widgets", "cursor": 1, "envelopes": [
            computer.envelope(id: "build-status", kind: "def", rev: 1, body: try fixture("build-status")),
            computer.envelope(id: "waiting-panes", kind: "def", rev: 1, body: try fixture("task-list")),
        ]])
        // Too far behind: the relay resends everything, and what is not in it goes.
        _ = s.handle(["type": "mobile.widgets", "cursor": 90, "reset": true, "envelopes": [
            computer.envelope(id: "waiting-panes", kind: "def", rev: 50, body: try fixture("task-list")),
        ]])
        XCTAssertEqual(held(s), ["waiting-panes"])
        XCTAssertEqual(s.state.cursor, 90)
        // A reset cannot roll a widget back to an older signed version.
        _ = s.handle(["type": "mobile.widgets", "cursor": 91, "reset": true, "envelopes": [
            computer.envelope(id: "waiting-panes", kind: "def", rev: 50, body: try fixture("task-list")),
            computer.envelope(id: "build-status", kind: "def", rev: 1, body: try fixture("build-status")),
        ]])
        XCTAssertEqual(held(s), ["waiting-panes"])
    }

    func testAWidgetNamedLikeAStoreFileCannotOverwriteIt() throws {
        let store = AgentWidgetStore(directory: dir)
        store.saveKVValues(["ci/main": ["state": "Passing"]])
        var def = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(try fixture("build-status").utf8)) as? JSONObject)
        def["id"] = "kv-values"
        XCTAssertTrue(store.save(try JSONSerialization.data(withJSONObject: def)))
        XCTAssertEqual(store.kvValue("kv:ci/main")?["state"], .string("Passing"))
        XCTAssertEqual(HeldAgentWidget.all(store).map(\.id), ["kv-values"])
        // An id that is not a widget id never becomes a file name.
        store.remove("../kv-values")
        store.saveMeta("../sync", AgentWidgetMeta())
        XCTAssertEqual(store.kvValue("kv:ci/main")?["state"], .string("Passing"))
        XCTAssertFalse(FileManager.default.fileExists(atPath: dir.appendingPathComponent("sync.meta").path))
        let sneaky = WidgetEnvelope(json: computer.envelope(id: "../x", kind: "removed", rev: 3, body: "{}"))!
        XCTAssertEqual(openWidgetEnvelope(sneaky, key: computer.key, desktops: [computer.desktop]), .rejected)
    }

    func testNothingIsAppliedBeforeThePhoneHasTheKey() throws {
        let s = sync()
        _ = s.handle(["type": "mobile.widgets", "cursor": 4, "envelopes": [computer.envelope(id: "build-status", kind: "def", rev: 1, body: try fixture("build-status"))]])
        XCTAssertEqual(s.state.cursor, 0)
        XCTAssertTrue(held(s).isEmpty)
        XCTAssertNil(s.remove("build-status"))
    }
}
