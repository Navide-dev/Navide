import CryptoKit
import XCTest
@testable import Navide

/// A fake computer and relay: everything the computer would seal and sign,
/// with keys made at run time.
struct FakeComputer {
    var deviceId = "dev-1"
    var seed = randomBytes(32)
    /// The account signing key's seed (from R on a real computer).
    var accountSeed = randomBytes(32)
    var ke: Int64 = 1
    var k = randomBytes(32)
    var dataPriv = Curve25519.KeyAgreement.PrivateKey()
    /// The computer's widget key-exchange public key, which a rotation's cert also covers.
    var exchangeXpub = toBase64Url(Array(Curve25519.KeyAgreement.PrivateKey().publicKey.rawRepresentation))
    var desktop: PairedDesktop { PairedDesktop(deviceId: deviceId, deviceName: "Studio Mac", signingKey: signingKey) }
    var signingKey: String { toBase64Url(Ed25519.publicKey(seed: seed)) }
    var accountSignPub: String { toBase64Url(Ed25519.publicKey(seed: accountSeed)) }
    var key: WidgetContentKey { WidgetContentKey(k)! }

    /// The same account after a rotation: a new K and data key, the next epoch.
    func rotated() -> FakeComputer {
        var c = self
        c.ke += 1
        c.k = randomBytes(32)
        c.dataPriv = Curve25519.KeyAgreement.PrivateKey()
        return c
    }

    func seal(_ key: SymmetricKey, _ plain: Data, aad: String) -> (nonce: String, ct: String) {
        let box = try! AES.GCM.seal(plain, using: key, authenticating: Data(aad.utf8))
        return (toBase64Url(Array(box.nonce)), toBase64Url(Array(box.ciphertext + box.tag)))
    }

    func envelope(id: String, kind: String, rev: Int64, body: String, agent: String = "release · codex",
                  wid: String? = nil, signAgent: String? = nil, by: String? = nil) -> JSONObject {
        let wid = wid ?? key.hid("widget:" + id), by = by ?? deviceId
        let sig = toBase64Url(Ed25519.sign(seed: seed, message: widgetSignedMessage(by: by, wid: wid, ke: ke, kind: kind, rev: rev, body: body, agent: signAgent ?? agent)))
        let payload = try! JSONSerialization.data(withJSONObject: ["id": id, "body": body, "by": by, "agent": agent, "sig": sig])
        let s = seal(key.key, payload, aad: widgetEnvelopeAAD(wid: wid, ke: ke, kind: kind, rev: rev))
        return ["wid": wid, "ke": ke, "kind": kind, "rev": rev, "nonce": s.nonce, "ct": s.ct]
    }

    var dataKey: JSONObject {
        let pub = toBase64Url(Array(dataPriv.publicKey.rawRepresentation))
        let s = seal(key.key, dataPriv.rawRepresentation, aad: "navide/widget-datakey/v1\n\(ke)\n\(pub)")
        return ["ke": ke, "pub": pub, "nonce": s.nonce, "ct": s.ct]
    }

    /// The account's notice of this epoch's data public key, signed by the account signing key.
    func notice(signWith: [UInt8]? = nil) -> JSONObject {
        let pub = toBase64Url(Array(dataPriv.publicKey.rawRepresentation))
        let sig = Ed25519.sign(seed: signWith ?? accountSeed, message: utf8("navide/widget-datakey-notice/v1\n\(ke)\n\(pub)"))
        return ["ke": ke, "pub": pub, "sig": toBase64Url(sig)]
    }

    /// What an outside writer does: it holds only the data public key and the kid.
    func value(_ name: String, rev: Int64, _ json: String) -> JSONObject {
        let kid = key.hid(name), eph = Curve25519.KeyAgreement.PrivateKey()
        let shared = try! eph.sharedSecretFromKeyAgreement(with: dataPriv.publicKey)
        let info = widgetKVInfo(kid: kid, rev: rev)
        let aes = shared.hkdfDerivedSymmetricKey(using: SHA256.self, salt: Data(), sharedInfo: Data(info.utf8), outputByteCount: 32)
        let s = seal(aes, Data(json.utf8), aad: info)
        return ["kid": kid, "ke": ke, "rev": rev, "epk": toBase64Url(Array(eph.publicKey.rawRepresentation)), "nonce": s.nonce, "ct": s.ct]
    }

    /// The computer's answer to mobile.widgetKey.request, or (`reqId` `rotate:<ke>`, `certify`)
    /// a grant a rotation made ahead of time for the phone's `xpub`.
    func grant(reqId: String, xpub: String, phoneId: String, signWith: [UInt8]? = nil, accountSignPub: String? = nil,
               certify: Bool = false, certifyWith: [UInt8]? = nil, certifyV1: Bool = false, certifyXpub: String?? = .none,
               removed: [String] = []) -> JSONObject {
        let eph = Curve25519.KeyAgreement.PrivateKey()
        let peer = try! Curve25519.KeyAgreement.PublicKey(rawRepresentation: fromBase64Url(xpub)!)
        let info = widgetKeyInfo(phoneId: phoneId, reqId: reqId, ke: ke)
        let aes = try! eph.sharedSecretFromKeyAgreement(with: peer)
            .hkdfDerivedSymmetricKey(using: SHA256.self, salt: Data(), sharedInfo: Data(info.utf8), outputByteCount: 32)
        let s = seal(aes, Data(k), aad: info)
        let epk = toBase64Url(Array(eph.publicKey.rawRepresentation)), pub = accountSignPub ?? self.accountSignPub
        let sig = Ed25519.sign(seed: signWith ?? seed, message: widgetKeyGrantMessage(deviceId: deviceId, phoneId: phoneId, reqId: reqId, xpub: xpub,
                                                                                      epk: epk, ke: ke, nonce: s.nonce, ct: s.ct, accountSignPub: pub,
                                                                                      removed: removed))
        var f: JSONObject = ["type": "mobile.widgetKey", "reqId": reqId, "deviceId": deviceId, "ke": ke, "epk": epk,
                             "nonce": s.nonce, "ct": s.ct, "sig": toBase64Url(sig), "accountSignPub": pub]
        f["removed"] = removed
        if certify {
            // `certifyXpub`: .none sends this computer's key, .some(nil) leaves the field out.
            let byXpub = certifyXpub ?? exchangeXpub
            let text = certifyV1 ? utf8(["navide/widget-grant-by/v1", String(ke), deviceId, signingKey].joined(separator: "\n"))
                                 : widgetGrantByMessage(ke: ke, deviceId: deviceId, signingKey: signingKey, xpub: byXpub ?? exchangeXpub)
            var by: JSONObject = ["deviceId": deviceId, "signingKey": signingKey,
                                  "sig": toBase64Url(Ed25519.sign(seed: certifyWith ?? accountSeed, message: text))]
            if let byXpub { by["xpub"] = byXpub }
            f["grantBy"] = by
        }
        return f
    }

    /// This computer's entry on the keyring's `computers` list for epoch `ke`.
    func cert(signWith: [UInt8]? = nil, ke: Int64? = nil, v1: Bool = false) -> JSONObject {
        let ke = ke ?? self.ke
        let text = v1 ? utf8(["navide/widget-grant-by/v1", String(ke), deviceId, signingKey].joined(separator: "\n"))
                      : widgetGrantByMessage(ke: ke, deviceId: deviceId, signingKey: signingKey, xpub: exchangeXpub)
        return ["deviceId": deviceId, "signingKey": signingKey, "xpub": exchangeXpub,
                "sig": toBase64Url(Ed25519.sign(seed: signWith ?? accountSeed, message: text))]
    }

    func grant(_ request: JSONObject, phoneId: String, signWith: [UInt8]? = nil, accountSignPub: String? = nil) -> JSONObject {
        grant(reqId: request["reqId"] as! String, xpub: request["xpub"] as! String, phoneId: phoneId, signWith: signWith, accountSignPub: accountSignPub)
    }
}

final class WidgetEnvelopeTests: XCTestCase {
    private let fixtures = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        .deletingLastPathComponent().appendingPathComponent("docs/mobile/widget-fixtures/valid")
    private var dir: URL!
    private let computer = FakeComputer()
    private let phoneSeed = randomBytes(32)
    private var savedKey: HeldWidgetKey?
    private var keyCleared = false
    private let exchange = Curve25519.KeyAgreement.PrivateKey()
    private var xpub: String { toBase64Url(Array(exchange.publicKey.rawRepresentation)) }

    override func setUp() {
        dir = FileManager.default.temporaryDirectory.appendingPathComponent("widget-sync-\(UUID().uuidString)")
        savedKey = nil
    }

    override func tearDown() { try? FileManager.default.removeItem(at: dir) }

    private func fixture(_ name: String) throws -> String { try String(contentsOf: fixtures.appendingPathComponent(name + ".json"), encoding: .utf8) }

    /// The key a phone holds after its first grant from `computer`.
    private var heldKey: HeldWidgetKey { HeldWidgetKey(k: computer.k, ke: computer.ke, accountSignPub: computer.accountSignPub, certified: [:]) }

    private func sync(key: HeldWidgetKey? = nil, desktops: [PairedDesktop]? = nil, phoneId: String = "phone-1",
                      now: @escaping () -> Int64 = { 1_797_000_000_000 }) -> AgentWidgetSync {
        let paired = desktops ?? [computer.desktop], seed = phoneSeed
        return AgentWidgetSync(store: AgentWidgetStore(directory: dir), phoneId: phoneId, desktops: { paired },
                               sign: { toBase64Url(Ed25519.sign(seed: seed, message: $0)) }, exchangeKey: exchange,
                               loadKey: { key }, saveKey: { [weak self] in self?.savedKey = $0 },
                               clearKey: { [weak self] in self?.keyCleared = true }, now: now)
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

    func testAGrantWhoseSignedFieldsLeaveTheirCharsetIsRefused() throws {
        // Signed correctly by the paired computer, but a newline in phoneId could shift the joined fields.
        let s = sync(phoneId: "phone-1\n")
        let request = try XCTUnwrap(s.start().first)
        XCTAssertTrue(s.handle(computer.grant(request, phoneId: "phone-1\n")).isEmpty)
        XCTAssertNil(savedKey)

        XCTAssertTrue(isWireId("a"), "one character")
        XCTAssertTrue(isWireId(String(repeating: "A_-9", count: 16)), "64 characters")
        XCTAssertFalse(isWireId(String(repeating: "a", count: 65)))
        XCTAssertFalse(isWireId(""))
        XCTAssertFalse(isWireId("dev:1"))
        XCTAssertTrue(isKey32(xpub))
        XCTAssertFalse(isKey32(xpub + "="), "no padding")
        XCTAssertFalse(isKey32(toBase64Url(randomBytes(33))))
        XCTAssertTrue(isKey32(String(repeating: "A", count: 43)))
        XCTAssertFalse(isKey32(String(repeating: "A", count: 42) + "B"), "non-canonical trailing bits")
    }

    /// The sync state sits in the widget store's folder, which is kept out of backups.
    func testTheSyncStateIsExcludedFromBackup() throws {
        sync().paired([])
        XCTAssertTrue(FileManager.default.fileExists(atPath: dir.appendingPathComponent("sync.state").path))
        XCTAssertEqual(try dir.resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup, true)
    }

    func testTheCertMatchesTheSharedVector() {
        // The v2 cert vector shared with the computer and Android: test-only keys from fixed bytes
        // (the account signing key comes from R on the computer, so only its public half is here);
        // the message's bytes pin the derived pairing and exchange keys.
        let pairing = Array(UInt8(32)...UInt8(63))
        let exchange = try! Curve25519.KeyAgreement.PrivateKey(rawRepresentation: Array(UInt8(64)...UInt8(95)))
        let accountSignPub = "Pg14omFfwrzic21j3bsZ9sgzSEf8epu3kGk03PhRn9k", signingKey = toBase64Url(Ed25519.publicKey(seed: pairing))
        let xpub = toBase64Url(Array(exchange.publicKey.rawRepresentation))
        let message = widgetGrantByMessage(ke: 1, deviceId: "3f2c8a1e-5b7d-4c9a-8e21-0d4b6f9a7c35", signingKey: signingKey, xpub: xpub)
        XCTAssertEqual(message.map { String(format: "%02x", $0) }.joined(), "6e61766964652f7769646765742d6772616e742d62792f76320a310a33663263386131652d356237642d346339612d386532312d3064346236663961376333350a4b61793634554738797643794c6871553030304c787a5965556d304c5f684c496c3553386b794b576264630a65615978377434622d636d5045674d7333713351353642354f595f486872694d7945627369612d4670526f")
        let sig = "Qnm64ENtBUuEKaCnrPJxu0-w3j47gslkcKmnq5AC5anzwAW3M4zBDJUFW5ekvA_StpCFp-JKRyLhihLQ8Ag9Bw"
        XCTAssertTrue(verifySignature(publicKey: accountSignPub, message: message, signature: sig))
    }

    func testTheGrantMatchesTheSharedV2Vectors() {
        // protocol.md "Computers on the keyring": the pairing key of the widget vectors (seed bytes 32..63).
        let signingKey = toBase64Url(Ed25519.publicKey(seed: Array(UInt8(32)...UInt8(63))))
        let nonce = toBase64Url(Array(UInt8(0)...UInt8(11))), ct = toBase64Url(Array(UInt8(128)...UInt8(175)))
        XCTAssertEqual(hex(sha256((fromBase64Url(nonce) ?? []) + (fromBase64Url(ct) ?? []))),
                       "a27bf81813ff062b039a15e0cfafe5233914b1a3964c32b73382a8905001a7b5")
        func message(_ removed: [String]) -> [UInt8] {
            widgetKeyGrantMessage(deviceId: "3f2c8a1e-5b7d-4c9a-8e21-0d4b6f9a7c35", phoneId: "9b1d2c3e-4f5a-4b6c-8d7e-1f2a3b4c5d6e",
                                  reqId: "rotate:2", xpub: "eaYx7t4b-cmPEgMs3q3Q56B5OY_HhriMyEbsia-FpRo",
                                  epk: toBase64Url(Array(UInt8(96)...UInt8(127))), ke: 2, nonce: nonce, ct: ct,
                                  accountSignPub: "Pg14omFfwrzic21j3bsZ9sgzSEf8epu3kGk03PhRn9k", removed: removed)
        }
        XCTAssertTrue(verifySignature(publicKey: signingKey, message: message([]),
                                      signature: "u6MWl0OU4I9AlEZd5-9hxlrkScrT0tTJ2erVgEIv1IXkt4osd22FYGkWlqoqUGKQOcl-ihueMs5Z7hN-in5YCg"))
        // Sent out of order, signed sorted.
        let two = ["a1b2c3d4-0000-4000-8000-000000000002", "a1b2c3d4-0000-4000-8000-000000000001"]
        let sig2 = "e1gQI3AEYl-dCVqvg12ptV5RH38KqhgLEPKYG1Ht43NgO5SswK5q-tSy0z4BG7O7zo1no_xDcTgm9bT6YPO3DA"
        XCTAssertTrue(verifySignature(publicKey: signingKey, message: message(two), signature: sig2))
        XCTAssertFalse(verifySignature(publicKey: signingKey, message: message([two[0]]), signature: sig2))
        // Byte order: upper case before lower case.
        XCTAssertTrue(verifySignature(publicKey: signingKey, message: message(["a1b2c3d4-lower-0001", "Z9-desk.mini:01", "A1B2C3D4-UPPER-0001"]),
                                      signature: "oLu-XZhBBnaA97mws6pH72EeX4Jd2AWXZtGpiwcZaDtZz9Z0BHr7PRIGGZPADd9WE8uLzrppx0hUqY_s4_XaDg"))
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

        XCTAssertEqual(str(request["xpub"]), xpub, "the same exchange key every time")
        let next = s.handle(computer.grant(request, phoneId: "phone-1"))
        XCTAssertEqual(savedKey, heldKey)
        XCTAssertEqual(next.map { str($0["type"]) }, ["mobile.widgets.sync"])
        XCTAssertEqual(millis(next[0]["cursor"]), 0)
        // The request is used up.
        XCTAssertTrue(s.handle(computer.grant(request, phoneId: "phone-1")).isEmpty)
    }

    func testAWidgetANewlyPairedComputerSignedShowsAfterTheResetSync() throws {
        var other = FakeComputer()
        other.deviceId = "dev-2"
        other.k = computer.k
        var paired = [computer.desktop]
        let seed = phoneSeed
        let s = AgentWidgetSync(store: AgentWidgetStore(directory: dir), phoneId: "phone-1", desktops: { paired },
                                sign: { toBase64Url(Ed25519.sign(seed: seed, message: $0)) }, exchangeKey: exchange,
                                loadKey: { self.heldKey }, saveKey: { _ in }, clearKey: {})
        let e = other.envelope(id: "build-status", kind: "def", rev: 10, body: try fixture("build-status"))
        // Signed by a computer this phone has not paired with: refused, though the cursor moves on.
        _ = s.handle(["type": "mobile.widgets", "reqId": "r", "cursor": 3, "envelopes": [e]])
        XCTAssertEqual(held(s), [])
        XCTAssertEqual(s.state.cursor, 3)
        paired.append(other.desktop)
        let out = s.resetSync()
        XCTAssertEqual(out.map { str($0["type"]) }, ["mobile.widgets.sync"])
        XCTAssertEqual(out.first?["reset"] as? Bool, true)
        _ = s.handle(["type": "mobile.widgets", "reqId": "r2", "cursor": 3, "reset": true, "envelopes": [e]])
        XCTAssertEqual(held(s), ["build-status"])
        XCTAssertNil(s.state.resetNext)
    }

    func testSyncOpensDefinitionsDataAndValues() throws {
        let s = sync(key: heldKey)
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
        let s = sync(key: heldKey)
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
                                          key: other, ke: 1, desktops: [computer.desktop]), .rejected)
    }

    func testOlderRevisionsAndGapsInTheCursor() throws {
        let s = sync(key: heldKey)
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
        let s = sync(key: heldKey)
        _ = s.handle(["type": "mobile.widgets", "cursor": 1, "envelopes": [computer.envelope(id: "build-status", kind: "def", rev: 1, body: try fixture("build-status"))]])
        let frame = try XCTUnwrap(s.remove("build-status"))
        XCTAssertTrue(held(s).isEmpty)
        let e = try XCTUnwrap(WidgetEnvelope(json: frame["envelope"]))
        XCTAssertEqual(e.wid, computer.key.hid("widget:build-status"))
        XCTAssertEqual(e.kind, "removed")
        XCTAssertGreaterThan(e.rev, 1)
        // What a computer does: open it under K and check the phone's own key.
        let phone = PairedDesktop(deviceId: "phone:phone-1", deviceName: "", signingKey: toBase64Url(Ed25519.publicKey(seed: phoneSeed)))
        guard case .opened(let w) = openWidgetEnvelope(e, key: computer.key, ke: 1, desktops: []) else { return XCTFail() }
        XCTAssertEqual(w.by, "phone:phone-1")
        XCTAssertTrue(verifySignature(publicKey: phone.signingKey,
                                      message: widgetSignedMessage(by: w.by, wid: e.wid, ke: e.ke, kind: "removed", rev: e.rev, body: w.body, agent: w.agent),
                                      signature: str(((try JSONSerialization.jsonObject(with: Data(widgetOpen(computer.key.key, nonce: e.nonce!, ct: e.ct!,
                                          aad: widgetEnvelopeAAD(wid: e.wid, ke: 1, kind: "removed", rev: e.rev))!))) as! JSONObject)["sig"])!))
        // Not yet accepted: sent again on the next connection, also after a restart.
        let again = sync(key: heldKey).start()
        XCTAssertEqual(again.map { str($0["type"]) }, ["mobile.widget.remove", "mobile.widgets.sync"])
        XCTAssertEqual(str(again[0]["reqId"]), str(frame["reqId"]))
        _ = s.handle(["type": "mobile.widget.remove.accepted", "reqId": str(frame["reqId"])!, "wid": e.wid])
        XCTAssertEqual(sync(key: heldKey).start().map { str($0["type"]) }, ["mobile.widgets.sync"])
    }

    func testOnlyRemovalsMadeWithTheKeyRemoveAndNoRevRunsAhead() throws {
        let s = sync(key: heldKey)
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
        let removal = try XCTUnwrap(sealWidgetRemoval(id: "waiting-panes", rev: 7, key: computer.key, ke: 1, phoneId: "phone-2",
                                                      sign: { toBase64Url(Ed25519.sign(seed: other, message: $0)) }))
        _ = s.handle(["type": "mobile.widgets.changed", "cursor": 5, "envelopes": [removal]])
        XCTAssertEqual(held(s), ["build-status"])
        // The same made under another account's K is not.
        let foreign = try XCTUnwrap(sealWidgetRemoval(id: "build-status", rev: 8, key: WidgetContentKey(randomBytes(32))!, ke: 1, phoneId: "phone-2",
                                                      sign: { toBase64Url(Ed25519.sign(seed: other, message: $0)) }))
        _ = s.handle(["type": "mobile.widgets.changed", "cursor": 6, "envelopes": [foreign]])
        XCTAssertEqual(held(s), ["build-status"])
    }

    func testAResetDropsWhatIsGoneButNeverRollsBack() throws {
        let s = sync(key: heldKey)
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

    func testCatchingUpFromScratchClearsAnotherComputerBeforeTheWidgetsRedraw() throws {
        let s = sync(key: heldKey)
        s.store.saveNeedsAnotherComputer(true)
        var seen: [Bool] = []
        s.changed = { seen.append(s.store.needsAnotherComputer()) }
        _ = s.handle(["type": "mobile.widgets", "cursor": 90, "reset": true, "envelopes": [
            computer.envelope(id: "waiting-panes", kind: "def", rev: 50, body: try fixture("task-list")),
        ]])
        XCTAssertFalse(s.store.needsAnotherComputer())
        XCTAssertEqual(seen.last, false)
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
        XCTAssertEqual(openWidgetEnvelope(sneaky, key: computer.key, ke: 1, desktops: [computer.desktop]), .rejected)
    }

    func testNothingIsAppliedBeforeThePhoneHasTheKey() throws {
        let s = sync()
        _ = s.handle(["type": "mobile.widgets", "cursor": 4, "envelopes": [computer.envelope(id: "build-status", kind: "def", rev: 1, body: try fixture("build-status"))]])
        XCTAssertEqual(s.state.cursor, 0)
        XCTAssertTrue(held(s).isEmpty)
        XCTAssertNil(s.remove("build-status"))
    }

    // MARK: Key rotation

    func testARotationChangesOverToTheNewKeyAndSealsPendingRemovalsAgain() throws {
        let s = sync(key: heldKey)
        _ = s.handle(["type": "mobile.widgets", "cursor": 3, "envelopes": [
            computer.envelope(id: "build-status", kind: "def", rev: 1, body: try fixture("build-status")),
            computer.envelope(id: "waiting-panes", kind: "def", rev: 1, body: try fixture("task-list")),
            computer.envelope(id: "ci-status", kind: "def", rev: 1, body: try fixture("kv-ref")),
        ]])
        let r = computer.rotated()
        // Removed during the rotation: refused with `rotating`, so it stays pending.
        let removal = try XCTUnwrap(s.remove("waiting-panes"))
        XCTAssertTrue(s.handle(["type": "error", "code": "rotating", "reqId": str(removal["reqId"])!]).isEmpty)
        // Envelopes of the new epoch before the grant: nothing is applied, and their ke proves nothing.
        XCTAssertTrue(s.handle(["type": "mobile.widgets.changed", "cursor": 4, "envelopes": [r.envelope(id: "build-status", kind: "def", rev: 2, body: try fixture("build-status"))]]).isEmpty)
        XCTAssertNil(s.state.newerKe)
        XCTAssertEqual(s.store.meta("build-status")?.updatedAt, 1)
        // The account's signed notice does: the phone asks the relay for its grant.
        let fetch = s.handle(["type": "mobile.widgets", "cursor": 4, "dataKeyNotice": r.notice()])
        XCTAssertEqual(fetch.map { str($0["type"]) }, ["mobile.widgetKey.fetch"])
        XCTAssertEqual(millis(fetch[0]["ke"]), 2)
        XCTAssertEqual(s.state.newerKe, 2)

        // The grant the rotation made ahead of time for this phone's exchange key.
        let out = s.handle(r.grant(reqId: "rotate:2", xpub: xpub, phoneId: "phone-1", certify: true))
        XCTAssertEqual(savedKey, HeldWidgetKey(k: r.k, ke: 2, accountSignPub: computer.accountSignPub, certified: ["dev-1": computer.signingKey]))
        XCTAssertEqual(s.ke, 2)
        XCTAssertNil(s.state.newerKe)
        XCTAssertEqual(out.map { str($0["type"]) }, ["mobile.widget.remove", "mobile.widgets.sync"])
        XCTAssertEqual(millis(out[1]["cursor"]), 0)
        XCTAssertEqual(out[1]["reset"] as? Bool, true)
        // The pending removal now goes under the new K and wid.
        let resealed = try XCTUnwrap(WidgetEnvelope(json: out[0]["envelope"]))
        XCTAssertEqual(resealed.ke, 2)
        XCTAssertEqual(resealed.wid, r.key.hid("widget:waiting-panes"))
        guard case .opened(let w) = openWidgetEnvelope(resealed, key: r.key, ke: 2, desktops: []) else { return XCTFail() }
        XCTAssertEqual(w.id, "waiting-panes")
        XCTAssertNotEqual(str(out[0]["reqId"]), str(removal["reqId"]))
        XCTAssertEqual(s.state.pendingRemoves.count, 1)

        // The old epoch is never opened again.
        _ = s.handle(["type": "mobile.widgets.changed", "cursor": 5, "envelopes": [computer.envelope(id: "old", kind: "def", rev: 9, body: try fixture("build-status"))]])
        XCTAssertEqual(held(s), ["build-status", "ci-status"])
        // The catch-up replaces everything: what the new epoch does not hold goes.
        _ = s.handle(["type": "mobile.widgets", "cursor": 9, "dataKey": r.dataKey, "envelopes": [r.envelope(id: "build-status", kind: "def", rev: 2, body: try fixture("build-status"))]])
        XCTAssertEqual(held(s), ["build-status"])
        XCTAssertEqual(s.store.meta("build-status")?.updatedAt, 2)
        XCTAssertEqual(s.state.dataKey?.ke, 2)
    }

    /// A phone left out of a removal rotation: a newer grant, a new account key, signed by no pinned computer.
    private func leftOut() throws -> AgentWidgetSync {
        let s = sync(key: heldKey)
        _ = s.handle(["type": "mobile.widgets", "cursor": 1, "envelopes": [
            computer.envelope(id: "build-status", kind: "def", rev: 1, body: try fixture("build-status")),
        ]])
        XCTAssertEqual(held(s), ["build-status"])
        return s
    }

    func testAGrantNoPinnedComputerSignedForANewAccountKeyNeedsAnotherComputer() throws {
        let s = try leftOut()
        let revs = s.state.revs
        XCTAssertFalse(revs.isEmpty)
        var other = computer.rotated()
        other.deviceId = "dev-9"
        other.seed = randomBytes(32)
        other.accountSeed = randomBytes(32)
        // First the pinned computer is asked; the widgets stay as they are meanwhile.
        let asks = s.handle(other.grant(reqId: "rotate:2", xpub: xpub, phoneId: "phone-1", certify: true))
        XCTAssertEqual(asks.map { str($0["type"]) }, ["mobile.widgetKey.request"])
        XCTAssertEqual(str(asks[0]["deviceId"]), "dev-1")
        XCTAssertEqual(held(s), ["build-status"])
        XCTAssertFalse(keyCleared)
        // Another grant it cannot take while asking changes nothing.
        XCTAssertTrue(s.handle(other.grant(reqId: "rotate:2", xpub: xpub, phoneId: "phone-1", certify: true)).isEmpty)
        // It has none to give either.
        _ = s.handle(["type": "error", "code": "not_found", "reqId": str(asks[0]["reqId"])!])
        XCTAssertEqual(s.status, .needsAnotherComputer)
        XCTAssertTrue(s.store.needsAnotherComputer())
        XCTAssertNil(s.ke)
        XCTAssertTrue(keyCleared)
        XCTAssertEqual(held(s), [])
        XCTAssertEqual(s.state.resetNext, true)
        XCTAssertEqual(s.state.cursor, 0)
        XCTAssertTrue(s.state.values.isEmpty)
        // Kept: the newest rev seen per widget, so an older envelope is still ignored after pairing again.
        XCTAssertEqual(s.state.revs, revs)
    }

    func testAPinnedComputersDeviceIdOnAGrantItDidNotSignProvesNothing() throws {
        var clock: Int64 = 1_797_000_000_000
        let s = sync(key: heldKey, now: { clock })
        _ = s.handle(["type": "mobile.widgets", "cursor": 1, "envelopes": [
            computer.envelope(id: "build-status", kind: "def", rev: 1, body: try fixture("build-status")),
        ]])
        // The relay names the pinned computer, but neither signature is that computer's.
        var spoofed = computer.rotated()
        spoofed.seed = randomBytes(32)
        spoofed.accountSeed = randomBytes(32)
        XCTAssertEqual(spoofed.deviceId, computer.deviceId)
        let asks = s.handle(spoofed.grant(reqId: "rotate:2", xpub: xpub, phoneId: "phone-1", certify: true))
        XCTAssertEqual(asks.map { str($0["type"]) }, ["mobile.widgetKey.request"])
        // It counts as a newer epoch seen (the day-long notice), and K stays.
        XCTAssertEqual(s.state.newerKe, 2)
        XCTAssertEqual(s.ke, 1)
        // The same grant again 30 seconds later, or one for another epoch, does not start the wait over.
        clock += 30_000
        XCTAssertTrue(s.handle(spoofed.grant(reqId: "rotate:2", xpub: xpub, phoneId: "phone-1", certify: true)).isEmpty)
        let further = spoofed.rotated()
        XCTAssertTrue(s.handle(further.grant(reqId: "rotate:3", xpub: xpub, phoneId: "phone-1", certify: true)).isEmpty)
        XCTAssertEqual(s.state.newerKe, 3)
        // Time disconnected does not count; connected again, the computers are asked again.
        s.disconnected()
        clock += 3_600_000
        XCTAssertEqual(s.start().map { str($0["type"]) }, ["mobile.widgets.sync", "mobile.widgetKey.request"])
        clock += 29_000
        XCTAssertTrue(s.tick().isEmpty)
        XCTAssertEqual(held(s), ["build-status"])
        // No grant it can take within 60 seconds: it needs another computer.
        clock += 1_000
        _ = s.tick()
        XCTAssertTrue(s.store.needsAnotherComputer())
        XCTAssertEqual(held(s), [])
    }

    func testAPinnedComputersAnswerEndsTheWaitForAComputerThePhoneNeverPairedWith() throws {
        let s = try leftOut()
        // A computer this phone never paired with committed the removal rotation.
        var committer = computer.rotated()
        committer.deviceId = "dev-9"
        committer.seed = randomBytes(32)
        committer.accountSeed = randomBytes(32)
        let asks = s.handle(committer.grant(reqId: "rotate:2", xpub: xpub, phoneId: "phone-1", certify: true))
        XCTAssertEqual(asks.count, 1)
        // The pinned computer answers with the new account key and K.
        var r = computer.rotated()
        r.accountSeed = committer.accountSeed
        r.k = committer.k
        XCTAssertFalse(s.handle(r.grant(asks[0], phoneId: "phone-1")).isEmpty)
        XCTAssertEqual(s.ke, 2)
        XCTAssertEqual(savedKey?.accountSignPub, committer.accountSignPub)
        XCTAssertFalse(s.store.needsAnotherComputer())
        XCTAssertTrue(s.tick().isEmpty)
    }

    func testAReqIdIsSpentOnceAndBoundToTheComputerAsked() throws {
        var second = computer
        second.deviceId = "dev-2"
        second.seed = randomBytes(32)
        let s = sync(key: heldKey, desktops: [computer.desktop, second.desktop])
        // A computer this phone never paired with committed: both pinned computers are asked.
        var committer = computer.rotated()
        committer.deviceId = "dev-9"
        committer.seed = randomBytes(32)
        committer.accountSeed = randomBytes(32)
        let asks = s.handle(committer.grant(reqId: "rotate:2", xpub: xpub, phoneId: "phone-1", certify: true))
        XCTAssertEqual(asks.compactMap { str($0["deviceId"]) }.sorted(), ["dev-1", "dev-2"])
        let toFirst = try XCTUnwrap(asks.first { str($0["deviceId"]) == "dev-1" })
        let toSecond = try XCTUnwrap(asks.first { str($0["deviceId"]) == "dev-2" })
        var r2 = second.rotated()
        r2.accountSeed = committer.accountSeed
        // dev-2 answering the request sent to dev-1 is not taken.
        XCTAssertTrue(s.handle(r2.grant(reqId: str(toFirst["reqId"])!, xpub: xpub, phoneId: "phone-1")).isEmpty)
        XCTAssertEqual(s.ke, 1)
        // Its answer to its own request is.
        XCTAssertFalse(s.handle(r2.grant(toSecond, phoneId: "phone-1")).isEmpty)
        XCTAssertEqual(s.ke, 2)
        // That reqId is spent: a later grant carrying it is ignored.
        let r3 = r2.rotated()
        XCTAssertTrue(s.handle(r3.grant(toSecond, phoneId: "phone-1")).isEmpty)
        XCTAssertEqual(s.ke, 2)
    }

    func testAGrantMoreThan64EpochsAheadIsNotTaken() throws {
        let s = sync(key: heldKey)
        var far = computer
        far.ke = 66
        let out = s.handle(far.grant(reqId: "rotate:66", xpub: xpub, phoneId: "phone-1", certify: true))
        XCTAssertEqual(out.map { str($0["type"]) }, ["mobile.widgetKey.request"])
        XCTAssertEqual(s.ke, 1)
        // The answer to the phone's own request, from the computer asked, is taken however far ahead.
        XCTAssertFalse(s.handle(far.grant(out[0], phoneId: "phone-1")).isEmpty)
        XCTAssertEqual(s.ke, 66)
        // Within 64, an unsolicited rotation grant is taken as before.
        var near = far
        near.ke = 130
        XCTAssertFalse(s.handle(near.grant(reqId: "rotate:130", xpub: xpub, phoneId: "phone-1", certify: true)).isEmpty)
        XCTAssertEqual(s.ke, 130)
    }

    func testANewAccountKeyIsTakenFromAPinnedComputerThatWasNotRemoved() throws {
        // Two computers were pinned; dev-2 was removed, so the relay revoked its pairing here.
        var removed = computer
        removed.deviceId = "dev-2"
        removed.seed = randomBytes(32)
        let s = sync(key: heldKey, desktops: [computer.desktop])
        var r = computer.rotated()
        r.accountSeed = randomBytes(32)
        // Signed by the pinned computer, but naming another one: refused, and nothing changes.
        var renamed = r
        renamed.deviceId = "dev-3"
        XCTAssertTrue(s.handle(renamed.grant(reqId: "rotate:2", xpub: xpub, phoneId: "phone-1", certify: true)).isEmpty)
        XCTAssertEqual(s.ke, 1)
        XCTAssertFalse(s.store.needsAnotherComputer())
        // grantBy must be the new account key's: one under the old key is refused, nothing changes.
        XCTAssertTrue(s.handle(r.grant(reqId: "rotate:2", xpub: xpub, phoneId: "phone-1", certify: true, certifyWith: computer.accountSeed)).isEmpty)
        XCTAssertEqual(s.ke, 1)
        XCTAssertNil(savedKey)
        // The remaining pinned computer's grant hands over accountSignPub'.
        XCTAssertFalse(s.handle(r.grant(reqId: "rotate:2", xpub: xpub, phoneId: "phone-1", certify: true)).isEmpty)
        XCTAssertEqual(s.ke, 2)
        XCTAssertEqual(savedKey, HeldWidgetKey(k: r.k, ke: 2, accountSignPub: r.accountSignPub, certified: ["dev-1": r.signingKey]))
        XCTAssertFalse(s.store.needsAnotherComputer())
        // From then on the new key is what checks notices and certs.
        XCTAssertNil(verifiedNoticeKe(r.rotated().notice(signWith: computer.accountSeed), accountSignPub: r.accountSignPub))
        XCTAssertEqual(verifiedNoticeKe(r.rotated().notice(), accountSignPub: r.accountSignPub), 3)

        // A phone that heard from the removed computer first: no pinned computer signed, so it was left out.
        var stale = removed.rotated()
        stale.accountSeed = r.accountSeed
        let fromRemoved = sync(key: heldKey, desktops: [computer.desktop])
        let asks = fromRemoved.handle(stale.grant(reqId: "rotate:2", xpub: xpub, phoneId: "phone-1", certify: true))
        XCTAssertEqual(asks.map { str($0["deviceId"]) }, ["dev-1"])
        _ = fromRemoved.handle(["type": "error", "code": "not_found", "reqId": str(asks[0]["reqId"])!])
        XCTAssertEqual(fromRemoved.status, .needsAnotherComputer)
    }

    func testPairingAnotherComputerAndCatchingUpEndsNeedingAnotherComputer() throws {
        let s = sync()
        s.enterNeedsAnotherComputer()
        XCTAssertEqual(s.status, .needsAnotherComputer)
        let request = try XCTUnwrap(s.start().first)
        let out = s.handle(computer.grant(request, phoneId: "phone-1"))
        let ask = try XCTUnwrap(out.first { str($0["type"]) == "mobile.widgets.sync" })
        XCTAssertEqual(ask["reset"] as? Bool, true)
        _ = s.handle(["type": "mobile.widgets", "cursor": 3, "envelopes": [
            computer.envelope(id: "build-status", kind: "def", rev: 1, body: try fixture("build-status")),
        ]])
        XCTAssertFalse(s.store.needsAnotherComputer())
        XCTAssertEqual(held(s), ["build-status"])
    }

    func testAfterNeedingAnotherComputerAnOlderEnvelopeIsStillIgnoredAndANewerOneShows() throws {
        let s = sync()
        let first = try XCTUnwrap(s.start().first)
        _ = s.handle(computer.grant(first, phoneId: "phone-1"))
        let body = try fixture("build-status")
        _ = s.handle(["type": "mobile.widgets", "cursor": 1, "envelopes": [computer.envelope(id: "build-status", kind: "def", rev: 5, body: body)]])
        XCTAssertEqual(held(s), ["build-status"])

        s.enterNeedsAnotherComputer()
        XCTAssertEqual(held(s), [])
        // Paired with the same computer again.
        let again = try XCTUnwrap(s.start().first)
        _ = s.handle(computer.grant(again, phoneId: "phone-1"))
        _ = s.handle(["type": "mobile.widgets", "cursor": 2, "envelopes": [computer.envelope(id: "build-status", kind: "def", rev: 3, body: body)]])
        XCTAssertEqual(held(s), [])
        _ = s.handle(["type": "mobile.widgets", "cursor": 3, "envelopes": [computer.envelope(id: "build-status", kind: "def", rev: 7, body: body)]])
        XCTAssertEqual(held(s), ["build-status"])
    }

    func testRotationGrantsThatDoNotCheckOutAreRefused() throws {
        let s = sync(key: heldKey)
        let r = computer.rotated()
        // Not certified by the account signing key.
        XCTAssertTrue(s.handle(r.grant(reqId: "rotate:2", xpub: xpub, phoneId: "phone-1", certify: true, certifyWith: randomBytes(32))).isEmpty)
        // No grantBy at all, and not an answer to a request.
        XCTAssertTrue(s.handle(r.grant(reqId: "rotate:2", xpub: xpub, phoneId: "phone-1")).isEmpty)
        // A cert over the v1 text, without the exchange key, or with one that is not 32 bytes.
        XCTAssertTrue(s.handle(r.grant(reqId: "rotate:2", xpub: xpub, phoneId: "phone-1", certify: true, certifyV1: true)).isEmpty)
        XCTAssertTrue(s.handle(r.grant(reqId: "rotate:2", xpub: xpub, phoneId: "phone-1", certify: true, certifyXpub: .some(nil))).isEmpty)
        XCTAssertTrue(s.handle(r.grant(reqId: "rotate:2", xpub: xpub, phoneId: "phone-1", certify: true,
                                       certifyXpub: toBase64Url(randomBytes(31)))).isEmpty)
        // Without `removed`, or with a duplicate in it.
        var noRemoved = r.grant(reqId: "rotate:2", xpub: xpub, phoneId: "phone-1", certify: true)
        noRemoved["removed"] = nil
        XCTAssertTrue(s.handle(noRemoved).isEmpty)
        XCTAssertTrue(s.handle(r.grant(reqId: "rotate:2", xpub: xpub, phoneId: "phone-1", certify: true, removed: ["desk-0007", "desk-0007"])).isEmpty)
        // An entry that is not a deviceId (a comma would merge two in the signed text).
        XCTAssertTrue(s.handle(r.grant(reqId: "rotate:2", xpub: xpub, phoneId: "phone-1", certify: true, removed: ["desk-0007,desk-0008"])).isEmpty)
        XCTAssertTrue(s.handle(r.grant(reqId: "rotate:2", xpub: xpub, phoneId: "phone-1", certify: true, removed: ["short"])).isEmpty)

        // reqId for another epoch.
        XCTAssertTrue(s.handle(r.grant(reqId: "rotate:3", xpub: xpub, phoneId: "phone-1", certify: true)).isEmpty)
        // A new account key whose grantBy the new key did not sign.
        var forged = r
        forged.accountSeed = randomBytes(32)
        XCTAssertTrue(s.handle(forged.grant(reqId: "rotate:2", xpub: xpub, phoneId: "phone-1", accountSignPub: forged.accountSignPub, certify: true,
                                            certifyWith: computer.accountSeed)).isEmpty)
        XCTAssertNil(savedKey)
        XCTAssertEqual(s.ke, 1)

        let good = r.grant(reqId: "rotate:2", xpub: xpub, phoneId: "phone-1", certify: true)
        XCTAssertFalse(s.handle(good).isEmpty)
        XCTAssertEqual(s.ke, 2)
        // Never back: the same grant again, or one for the old epoch.
        savedKey = nil
        XCTAssertTrue(s.handle(good).isEmpty)
        XCTAssertTrue(s.handle(computer.grant(reqId: "rotate:1", xpub: xpub, phoneId: "phone-1", certify: true)).isEmpty)
        XCTAssertNil(savedKey)
        XCTAssertEqual(s.ke, 2)
        // Under the account key it holds, `removed` is signed but not applied.
        let r3 = r.rotated()
        XCTAssertFalse(s.handle(r3.grant(reqId: "rotate:3", xpub: xpub, phoneId: "phone-1", certify: true, removed: ["desk-0007"])).isEmpty)
        XCTAssertEqual(s.ke, 3)
        XCTAssertNil(s.state.removedComputers)
    }

    func testANewAccountKeyComesOnlyFromAComputerKnownToBeOnTheAccount() throws {
        // dev-2 is paired under another credential whose account the relay has not confirmed.
        var unconfirmed = computer.rotated()
        unconfirmed.deviceId = "dev-2"
        unconfirmed.seed = randomBytes(32)
        unconfirmed.accountSeed = randomBytes(32)
        let paired = [computer.desktop, unconfirmed.desktop]
        let s = AgentWidgetSync(store: AgentWidgetStore(directory: dir), phoneId: "phone-1", desktops: { paired },
                                accountKeyDesktops: { [paired[0]] }, sign: { _ in "" }, exchangeKey: exchange,
                                loadKey: { [heldKey] in heldKey }, saveKey: { [weak self] in self?.savedKey = $0 },
                                clearKey: { [weak self] in self?.keyCleared = true })
        XCTAssertTrue(s.handle(unconfirmed.grant(reqId: "rotate:2", xpub: xpub, phoneId: "phone-1", certify: true)).isEmpty)
        XCTAssertEqual(s.ke, 1)
        XCTAssertNil(savedKey)
        // Its signature is a pinned one, so the phone is not left out either.
        XCTAssertFalse(s.store.needsAnotherComputer())
        XCTAssertFalse(keyCleared)
    }

    func testWithNoKeyAComputerNotKnownToBeOnTheAccountIsNotAskedOrTaken() throws {
        var unconfirmed = computer
        unconfirmed.deviceId = "dev-2"
        unconfirmed.seed = randomBytes(32)
        unconfirmed.accountSeed = randomBytes(32)
        // The unconfirmed computer is listed first, as after the wait ran out.
        let paired = [unconfirmed.desktop, computer.desktop]
        let s = AgentWidgetSync(store: AgentWidgetStore(directory: dir), phoneId: "phone-1", desktops: { paired },
                                accountKeyDesktops: { [paired[1]] }, sign: { _ in "" }, exchangeKey: exchange,
                                loadKey: { nil }, saveKey: { [weak self] in self?.savedKey = $0 },
                                clearKey: { [weak self] in self?.keyCleared = true })
        let asks = s.start()
        XCTAssertEqual(asks.map { str($0["deviceId"]) }, ["dev-1"])
        // dev-2 answering that request with any account key is not taken.
        XCTAssertTrue(s.handle(unconfirmed.grant(asks[0], phoneId: "phone-1")).isEmpty)
        XCTAssertNil(savedKey)
        // dev-1's answer is.
        XCTAssertFalse(s.handle(computer.grant(asks[0], phoneId: "phone-1")).isEmpty)
        XCTAssertEqual(s.ke, 1)
    }

    func testWhileWaitingABadRequestCountsAsAnAnswer() throws {
        let s = sync(key: heldKey)
        var committer = computer.rotated()
        committer.deviceId = "dev-9"
        committer.seed = randomBytes(32)
        committer.accountSeed = randomBytes(32)
        let asks = s.handle(committer.grant(reqId: "rotate:2", xpub: xpub, phoneId: "phone-1", certify: true))
        XCTAssertTrue(s.handle(["type": "error", "code": "rate_limited", "reqId": str(asks[0]["reqId"])!]).isEmpty)
        XCTAssertFalse(s.store.needsAnotherComputer())
        _ = s.handle(["type": "error", "code": "bad_request", "reqId": str(asks[0]["reqId"])!])
        XCTAssertTrue(s.store.needsAnotherComputer())
    }

    func testWhileWaitingOnlyNoneOrABadRequestCountsAsAnAnswerAndCatchUpGoesOn() throws {
        var clock: Int64 = 1_797_000_000_000
        let s = sync(key: heldKey, now: { clock })
        var committer = computer.rotated()
        committer.deviceId = "dev-9"
        committer.seed = randomBytes(32)
        committer.accountSeed = randomBytes(32)
        let asks = s.handle(committer.grant(reqId: "rotate:2", xpub: xpub, phoneId: "phone-1", certify: true))
        XCTAssertEqual(asks.count, 1)
        XCTAssertEqual(s.leftOutRemaining, 60_000)
        // Offline is not an answer: it keeps waiting.
        XCTAssertTrue(s.handle(["type": "error", "code": "desktop_offline", "reqId": str(asks[0]["reqId"])!]).isEmpty)
        XCTAssertFalse(s.store.needsAnotherComputer())
        // Connected again, it asks again and catches up as usual (it still holds K).
        clock += 10_000
        s.disconnected()
        XCTAssertEqual(s.start().map { str($0["type"]) }, ["mobile.widgets.sync", "mobile.widgetKey.request"])
        XCTAssertEqual(s.leftOutRemaining, 50_000)
        clock += 50_000
        XCTAssertEqual(s.leftOutRemaining, 0)
        XCTAssertEqual(s.tick().map { str($0["type"]) }, ["mobile.widgetKey.request"])
        XCTAssertTrue(s.store.needsAnotherComputer())
        XCTAssertNil(s.leftOutRemaining)
    }

    func testAGrantsRemovedListDropsThoseComputersKeys() throws {
        var gone = computer
        gone.deviceId = "desk-0002"
        gone.seed = randomBytes(32)
        let s = sync(key: heldKey, desktops: [computer.desktop, gone.desktop])
        let body = try fixture("build-status")
        _ = s.handle(["type": "mobile.widgets", "cursor": 1, "envelopes": [gone.envelope(id: "build-status", kind: "def", rev: 1, body: body)]])
        XCTAssertEqual(held(s), ["build-status"])
        var r = computer.rotated()
        r.accountSeed = randomBytes(32)
        // The committer cannot name itself.
        XCTAssertTrue(s.handle(r.grant(reqId: "rotate:2", xpub: xpub, phoneId: "phone-1", certify: true, removed: ["dev-1"])).isEmpty)
        XCTAssertEqual(s.ke, 1)
        XCTAssertFalse(s.handle(r.grant(reqId: "rotate:2", xpub: xpub, phoneId: "phone-1", certify: true, removed: ["desk-0002", "Zz-unknown-01"])).isEmpty)
        XCTAssertEqual(s.ke, 2)
        // Ids it does not know are kept too, in byte order.
        XCTAssertEqual(s.state.removedComputers, ["Zz-unknown-01", "desk-0002"])
        // What it signs no longer opens, even listed on the keyring, and its grants are refused.
        var gone2 = gone
        gone2.ke = 2
        gone2.k = r.k
        gone2.accountSeed = r.accountSeed
        // (The widget it signed before stays as it was: its newer revision is not applied.)
        _ = s.handle(["type": "mobile.widgets", "cursor": 1, "envelopes": [gone2.envelope(id: "build-status", kind: "def", rev: 2, body: body)]])
        XCTAssertEqual(s.store.meta("build-status")?.updatedAt, 1)
        var later = gone2.rotated()
        later.accountSeed = randomBytes(32)
        XCTAssertTrue(s.handle(later.grant(reqId: "rotate:3", xpub: xpub, phoneId: "phone-1", certify: true)).isEmpty)
        XCTAssertEqual(s.ke, 2)
        XCTAssertFalse(s.store.needsAnotherComputer())
        // Joined again with the new recovery code: a cert for this epoch under the held account key
        // names it, so it leaves `removed` and what it signs opens again.
        _ = s.handle(["type": "mobile.widgets", "cursor": 2, "computers": [computer.cert(), gone2.cert()],
                      "envelopes": [gone2.envelope(id: "build-status", kind: "def", rev: 3, body: body)]])
        XCTAssertEqual(s.state.removedComputers, ["Zz-unknown-01"])
        XCTAssertEqual(s.store.meta("build-status")?.updatedAt, 3)
        // Paired again with a computer (the user scanned its code): it leaves `removed` too.
        s.paired(["Zz-unknown-01"])
        XCTAssertEqual(s.state.removedComputers, [])
    }

    func testThePhonesRemovedIsASetOfAtMost64() throws {
        let s = sync(key: heldKey)
        func takeover(_ c: inout FakeComputer, removed: [String]) -> [JSONObject] {
            c = c.rotated()
            c.accountSeed = randomBytes(32)
            return s.handle(c.grant(reqId: "rotate:\(c.ke)", xpub: xpub, phoneId: "phone-1", certify: true, removed: removed))
        }
        var c = computer
        XCTAssertFalse(takeover(&c, removed: ["desk-0003", "desk-0002"]).isEmpty)
        XCTAssertEqual(s.state.removedComputers, ["desk-0002", "desk-0003"])
        // An id already in it stays where it is and takes no second entry.
        XCTAssertFalse(takeover(&c, removed: ["desk-0001", "desk-0003"]).isEmpty)
        XCTAssertEqual(s.state.removedComputers, ["desk-0002", "desk-0003", "desk-0001"])
        // 64 distinct ids at most, the oldest dropped first.
        let many = (100..<163).map { String(format: "desk-%04d", $0) }
        XCTAssertFalse(takeover(&c, removed: many + ["desk-0001"]).isEmpty)
        XCTAssertEqual(s.state.removedComputers?.count, 64)
        XCTAssertEqual(s.state.removedComputers?.first, "desk-0001")
        XCTAssertEqual(s.state.removedComputers?.last, "desk-0162")
    }

    func testARemovedListTheComputerDidNotSignIsNotTaken() throws {
        var gone = computer
        gone.deviceId = "desk-0002"
        gone.seed = randomBytes(32)
        let s = sync(key: heldKey, desktops: [computer.desktop, gone.desktop])
        var r = computer.rotated()
        r.accountSeed = randomBytes(32)
        var g = r.grant(reqId: "rotate:2", xpub: xpub, phoneId: "phone-1", certify: true)
        g["removed"] = ["desk-0002"]
        // No pinned computer's signature checks out: the pinned computers are asked, nothing is taken.
        XCTAssertEqual(s.handle(g).map { str($0["type"]) }, ["mobile.widgetKey.request", "mobile.widgetKey.request"])
        XCTAssertNil(s.state.removedComputers)
        XCTAssertNil(savedKey)
    }

    func testAComputerThePhoneNeverPairedWithIsTrustedOnlyAsCertifiedForThatEpoch() throws {
        var other = computer.rotated()
        other.deviceId = "dev-2"
        other.seed = randomBytes(32)
        let s = sync(key: heldKey)
        // Before the rotation its widgets need pairing.
        _ = s.handle(["type": "mobile.widgets", "cursor": 1, "envelopes": [{ var c = computer; c.deviceId = "dev-2"; c.seed = other.seed
            return c.envelope(id: "build-status", kind: "def", rev: 1, body: try! fixture("build-status")) }()]])
        XCTAssertEqual(s.unknownComputers, ["dev-2"])
        XCTAssertFalse(s.handle(other.grant(reqId: "rotate:2", xpub: xpub, phoneId: "phone-1", certify: true)).isEmpty)
        XCTAssertEqual(savedKey?.certified, ["dev-2": other.signingKey])
        _ = s.handle(["type": "mobile.widgets", "cursor": 2, "envelopes": [other.envelope(id: "build-status", kind: "def", rev: 2, body: try fixture("build-status"))]])
        XCTAssertEqual(held(s), ["build-status"])
        XCTAssertEqual(s.store.meta("build-status")?.by, "dev-2")
        // Opened under a signer the phone trusts, it no longer asks to be paired.
        XCTAssertTrue(s.store.unknownComputerWidgets().isEmpty)
    }

    func testTheKeyringsComputersCountForTheHeldEpochOnly() throws {
        var other = computer
        other.deviceId = "dev-2"
        other.seed = randomBytes(32)
        let body = try fixture("build-status")
        let s = sync(key: heldKey)
        // Certs that do not check out: another key, the v1 text, another epoch, no xpub.
        var noXpub = other.cert()
        noXpub["xpub"] = nil
        _ = s.handle(["type": "mobile.widgets", "cursor": 1,
                      "computers": [other.cert(signWith: randomBytes(32)), other.cert(v1: true), other.cert(ke: 2), noXpub],
                      "envelopes": [other.envelope(id: "build-status", kind: "def", rev: 1, body: body)]])
        XCTAssertEqual(held(s), [])
        XCTAssertEqual(s.unknownComputers, ["dev-2"])
        // On the list, its widgets open, and the one waiting for it no longer asks to be paired.
        _ = s.handle(["type": "mobile.widgets", "cursor": 2, "computers": [computer.cert(), other.cert()],
                      "envelopes": [other.envelope(id: "build-status", kind: "def", rev: 2, body: body)]])
        XCTAssertEqual(held(s), ["build-status"])
        XCTAssertTrue(s.store.unknownComputerWidgets().isEmpty)
        // A new launch takes the list again from the first page.
        let again = sync(key: heldKey)
        _ = again.handle(["type": "mobile.widgets", "cursor": 3, "computers": [computer.cert(), other.cert()], "envelopes": [other.envelope(id: "waiting-panes", kind: "def", rev: 3, body: try fixture("task-list"))]])
        XCTAssertEqual(held(again), ["build-status", "waiting-panes"])
        // Left off the next list (removed, or signed out): what it signs no longer opens.
        _ = again.handle(["type": "mobile.widgets", "cursor": 4, "computers": [computer.cert()],
                          "envelopes": [other.envelope(id: "ci-status", kind: "def", rev: 4, body: try fixture("kv-ref"))]])
        XCTAssertEqual(held(again), ["build-status", "waiting-panes"])
        XCTAssertEqual(again.unknownComputers, ["dev-2"])
        // A first page without a list: no computer is on it any more.
        _ = again.handle(["type": "mobile.widgets", "cursor": 5, "envelopes": [other.envelope(id: "ci-status", kind: "def", rev: 6, body: try fixture("kv-ref"))]])
        XCTAssertEqual(held(again), ["build-status", "waiting-panes"])
        // The list holds across the pages of one answer.
        _ = again.handle(["type": "mobile.widgets", "cursor": 6, "more": true, "computers": [other.cert()]])
        _ = again.handle(["type": "mobile.widgets", "cursor": 7, "envelopes": [other.envelope(id: "ci-status", kind: "def", rev: 7, body: try fixture("kv-ref"))]])
        XCTAssertEqual(held(again), ["build-status", "ci-status", "waiting-panes"])
        // A list for the held epoch says nothing about the next one.
        let r = computer.rotated()
        _ = again.handle(["type": "mobile.widgets", "cursor": 5, "computers": [computer.cert(), other.cert()]])
        XCTAssertFalse(again.handle(r.grant(reqId: "rotate:2", xpub: xpub, phoneId: "phone-1", certify: true)).isEmpty)
        var other2 = other
        other2.ke = 2
        other2.k = r.k
        _ = again.handle(["type": "mobile.widgets", "cursor": 1, "envelopes": [other2.envelope(id: "weekly-tokens", kind: "def", rev: 5, body: try fixture("weekly-chart"))]])
        XCTAssertFalse(held(again).contains("weekly-tokens"))
        XCTAssertEqual(again.unknownComputers, ["dev-2"])
    }

    func testAWidgetFromAComputerNotPairedIsKeptByIdAcrossLaunches() throws {
        let s = sync(key: heldKey)
        _ = s.handle(["type": "mobile.widgets", "cursor": 2, "envelopes": [
            computer.envelope(id: "build-status", kind: "def", rev: 1, body: try fixture("build-status"), by: "dev-9"),
            computer.envelope(id: "deploys", kind: "def", rev: 2, body: try fixture("build-status"), by: "dev-9"),
        ]])
        XCTAssertTrue(held(s).isEmpty)
        XCTAssertEqual(s.store.unknownComputerWidgets(), ["build-status": "dev-9", "deploys": "dev-9"])
        XCTAssertEqual(sync(key: heldKey).unknownComputers, ["dev-9"])
    }

    func testARemovalOfThatWidgetEndsItsRecord() throws {
        let s = sync(key: heldKey)
        _ = s.handle(["type": "mobile.widgets", "cursor": 2, "envelopes": [
            computer.envelope(id: "build-status", kind: "def", rev: 1, body: try fixture("build-status"), by: "dev-9"),
            computer.envelope(id: "deploys", kind: "def", rev: 2, body: try fixture("build-status"), by: "dev-9"),
        ]])
        _ = s.handle(["type": "mobile.widgets", "cursor": 3, "envelopes": [
            computer.envelope(id: "build-status", kind: "removed", rev: 3, body: "{}", by: "dev-9"),
        ]])
        XCTAssertEqual(s.store.unknownComputerWidgets(), ["deploys": "dev-9"])
    }

    func testAComputerNotPairedNeverPutsThePromptOverAVerifiedWidget() throws {
        let s = sync(key: heldKey)
        let body = try fixture("build-status")
        _ = s.handle(["type": "mobile.widgets", "cursor": 1, "envelopes": [computer.envelope(id: "build-status", kind: "def", rev: 1, body: body)]])
        _ = s.handle(["type": "mobile.widgets", "cursor": 2, "envelopes": [
            computer.envelope(id: "build-status", kind: "def", rev: 2, body: body, by: "dev-9"),
            // A removal from it adds nothing.
            computer.envelope(id: "deploys", kind: "removed", rev: 3, body: "{}", by: "dev-9"),
        ]])
        XCTAssertTrue(s.store.unknownComputerWidgets().isEmpty)
        XCTAssertEqual(held(s), ["build-status"])
    }

    func testAtMostTheAccountsWidgetLimitWaitsForAComputer() throws {
        let s = sync(key: heldKey)
        let body = try fixture("build-status"), limit = AgentWidgetLimits.unknownComputerWidgets
        _ = s.handle(["type": "mobile.widgets", "cursor": 1, "envelopes": (0...limit).map {
            computer.envelope(id: "w\($0)", kind: "def", rev: Int64($0 + 1), body: body, by: "dev-9")
        }])
        XCTAssertEqual(s.store.unknownComputerWidgets().count, limit)
        XCTAssertNil(s.store.unknownComputerWidgets()["w\(limit)"])
        // One already kept follows the computer that signed it last.
        _ = s.handle(["type": "mobile.widgets", "cursor": 2, "envelopes": [computer.envelope(id: "w0", kind: "def", rev: 100, body: body, by: "dev-8")]])
        XCTAssertEqual(s.store.unknownComputerWidgets()["w0"], "dev-8")
    }

    func testNeedingAnotherComputerEndsEveryRecord() throws {
        let s = sync(key: heldKey)
        _ = s.handle(["type": "mobile.widgets", "cursor": 1, "envelopes": [
            computer.envelope(id: "build-status", kind: "def", rev: 1, body: try fixture("build-status"), by: "dev-9")]])
        s.enterNeedsAnotherComputer()
        XCTAssertTrue(s.store.unknownComputerWidgets().isEmpty)
    }

    func testPairingThatComputerEndsAllItsRecords() throws {
        let s = sync(key: heldKey)
        _ = s.handle(["type": "mobile.widgets", "cursor": 3, "envelopes": [
            computer.envelope(id: "build-status", kind: "def", rev: 1, body: try fixture("build-status"), by: "dev-9"),
            computer.envelope(id: "deploys", kind: "def", rev: 2, body: try fixture("build-status"), by: "dev-9"),
            computer.envelope(id: "backups", kind: "def", rev: 3, body: try fixture("build-status"), by: "dev-8"),
        ]])
        let paired = sync(key: heldKey, desktops: [computer.desktop, PairedDesktop(deviceId: "dev-9", deviceName: "Mini", signingKey: computer.signingKey)])
        _ = paired.start()
        XCTAssertEqual(paired.store.unknownComputerWidgets(), ["backups": "dev-8"])
        _ = sync(key: heldKey, desktops: [computer.desktop, PairedDesktop(deviceId: "dev-8", deviceName: "Air", signingKey: computer.signingKey)]).resetSync()
        XCTAssertTrue(paired.store.unknownComputerWidgets().isEmpty)
    }

    func testOnlyAPinnedComputerSetsTheAccountSigningKey() throws {
        let s = sync(key: heldKey)
        let r = computer.rotated()
        // The relay says the account moved on, with the signed notice: fetch the grant; none held, ask the paired computer.
        let fetch = s.handle(["type": "error", "code": "stale_key", "reqId": "x", "ke": 2, "dataKeyNotice": r.notice()])
        XCTAssertEqual(fetch.map { str($0["type"]) }, ["mobile.widgetKey.fetch"])
        let ask = s.handle(["type": "error", "code": "not_found", "reqId": str(fetch[0]["reqId"])!])
        XCTAssertEqual(ask.map { str($0["type"]) }, ["mobile.widgetKey.request"])
        // The pinned computer it asked may hand over a new account signing key (a removal replaced R).
        let newAccount = toBase64Url(Ed25519.publicKey(seed: randomBytes(32)))
        XCTAssertFalse(s.handle(r.grant(ask[0], phoneId: "phone-1", accountSignPub: newAccount)).isEmpty)
        XCTAssertEqual(s.ke, 2)
        XCTAssertEqual(savedKey?.accountSignPub, newAccount)

        // A phone with no key yet takes it from the computer it pinned, never from a rotation grant.
        let fresh = sync()
        let request = fresh.start()[0]
        XCTAssertTrue(fresh.handle(r.grant(reqId: "rotate:2", xpub: xpub, phoneId: "phone-1", certify: true)).isEmpty)
        var stranger = r
        stranger.seed = randomBytes(32)
        XCTAssertTrue(fresh.handle(stranger.grant(request, phoneId: "phone-1")).isEmpty)
        XCTAssertFalse(fresh.handle(r.grant(request, phoneId: "phone-1")).isEmpty)
    }

    func testWidgetsSayTheyNeedToSyncADayAfterANewerEpochWithNoGrant() throws {
        var clock: Int64 = 1_797_000_000_000
        let s = sync(key: heldKey, now: { clock })
        let r = computer.rotated()
        // A ke the relay wrote on a value, or a notice not signed by the account key, records nothing.
        var far = r
        far.ke = 99
        _ = s.handle(["type": "mobile.widgets", "cursor": 1, "values": [far.value("kv:ci/main", rev: 5, "1")], "dataKeyNotice": far.notice(signWith: randomBytes(32))])
        _ = s.handle(["type": "error", "code": "stale_key", "reqId": "x", "ke": 99, "dataKeyNotice": far.notice(signWith: randomBytes(32))])
        XCTAssertNil(s.state.newerKe)
        clock += widgetStaleKeyLimit
        XCTAssertFalse(s.needsResync)
        // A signed notice for a later epoch than the grant that comes: changing over still clears it.
        _ = s.handle(["type": "mobile.widgets", "cursor": 2, "dataKeyNotice": far.notice()])
        XCTAssertEqual(s.state.newerKe, 99)
        XCTAssertFalse(s.needsResync)
        // The widgets read when it started, to say they need to sync a day later.
        XCTAssertEqual(s.store.resyncSince(), clock)
        XCTAssertEqual(s.store.resyncFrom(), Date(timeIntervalSince1970: Double(clock + agentWidgetResyncAfter) / 1000))
        clock += widgetStaleKeyLimit - 1
        XCTAssertFalse(s.needsResync)
        clock += 1
        XCTAssertTrue(s.needsResync)
        _ = s.handle(r.grant(reqId: "rotate:2", xpub: xpub, phoneId: "phone-1", certify: true))
        XCTAssertFalse(s.needsResync)
        XCTAssertNil(s.state.newerKe)
        XCTAssertNil(s.state.newerKeSince)
        XCTAssertNil(s.store.resyncSince())
    }

    func testAReconnectAsksAgainWhateverTheLastConnectionLeftUnanswered() throws {
        let s = sync(key: heldKey)
        let r = computer.rotated()
        let first = s.handle(["type": "mobile.widgets", "cursor": 1, "dataKeyNotice": r.notice()])
        XCTAssertEqual(first.map { str($0["type"]) }, ["mobile.widgetKey.fetch"])
        // The connection drops before the relay answers; the next one fetches again.
        let again = s.start().filter { str($0["type"]) == "mobile.widgetKey.fetch" }
        XCTAssertEqual(again.count, 1)
        XCTAssertNotEqual(str(again[0]["reqId"]), str(first[0]["reqId"]))
        XCTAssertEqual(millis(again[0]["ke"]), 2)

        // The same for a key request to a computer.
        let fresh = sync()
        let request = fresh.start()
        XCTAssertEqual(request.map { str($0["type"]) }, ["mobile.widgetKey.request"])
        let retry = fresh.start()
        XCTAssertEqual(retry.map { str($0["type"]) }, ["mobile.widgetKey.request"])
        XCTAssertNotEqual(str(retry[0]["reqId"]), str(request[0]["reqId"]))
        // The answer to the old one is no longer taken; the new one is.
        XCTAssertTrue(fresh.handle(computer.grant(request[0], phoneId: "phone-1")).isEmpty)
        XCTAssertFalse(fresh.handle(computer.grant(retry[0], phoneId: "phone-1")).isEmpty)
    }

    func testARemovalRefusedDuringARotationGoesAgainAfterAMinute() throws {
        var clock: Int64 = 1_797_000_000_000
        let s = sync(key: heldKey, now: { clock })
        _ = s.handle(["type": "mobile.widgets", "cursor": 1, "envelopes": [computer.envelope(id: "build-status", kind: "def", rev: 1, body: try fixture("build-status"))]])
        let frame = try XCTUnwrap(s.remove("build-status"))
        _ = s.handle(["type": "error", "code": "rotating", "reqId": str(frame["reqId"])!])
        clock += 59_999
        XCTAssertTrue(s.tick().isEmpty)
        clock += 1
        // The rotation ended without a commit: the same K, so the same frame goes again.
        XCTAssertEqual(s.tick().map { str($0["reqId"]) }, [str(frame["reqId"])])
        XCTAssertTrue(s.tick().isEmpty)
    }
}
