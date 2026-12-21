import XCTest
@testable import Navide

/// mobile-e2e-v1.json, the shared vectors the computer's generator writes (spec 0-2-59_56ea32 section 7),
/// read in place from apps/docs/mobile/vectors and pinned by its SHA-256: a changed file turns this red
/// until the pin is moved after review. Every key in it is a fixed test value, not a real key.
final class MobileE2EVectorTests: XCTestCase {
    private static let repo = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
    private static let file = repo.appendingPathComponent("docs/mobile/vectors/mobile-e2e-v1.json")
    /// The SHA-256 (lowercase hex) of the reviewed copy. Empty until the computer's first file arrives.
    private static let pinnedSha256 = ""

    private func bytes(_ hex: String) -> [UInt8] {
        stride(from: 0, to: hex.count, by: 2).map { i in
            let s = hex.index(hex.startIndex, offsetBy: i)
            return UInt8(hex[s..<hex.index(s, offsetBy: 2)], radix: 16) ?? 0
        }
    }

    private func load() throws -> JSONObject {
        guard let data = try? Data(contentsOf: Self.file) else {
            throw XCTSkip("mobile-e2e-v1.json is not in apps/docs/mobile/vectors yet (the computer's generator writes it); these vectors run once it is there")
        }
        let sha = hex(sha256([UInt8](data)))
        XCTAssertFalse(Self.pinnedSha256.isEmpty, "pin mobile-e2e-v1.json after review: pinnedSha256 = \"\(sha)\"")
        if !Self.pinnedSha256.isEmpty { XCTAssertEqual(sha, Self.pinnedSha256, "mobile-e2e-v1.json changed: review it, then move the pin") }
        return try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? JSONObject)
    }

    private struct Keys {
        let desktopSignSeed: [UInt8]
        let desktopSignPub: String
        let phoneSignSeed: [UInt8]
        let phoneSignPub: String
        let desktopEnc: PhoneE2EKey
        let phoneEnc: [PhoneE2EKey]
    }

    private func keys(_ k: JSONObject) throws -> Keys {
        func s(_ name: String) throws -> String { try XCTUnwrap(str(k[name]), name) }
        let desktopEnc = try PhoneE2EKey(raw: bytes(try s("desktopEncPrivHex")), createdAt: 1)
        XCTAssertEqual(desktopEnc.encKey, try s("desktopEncPub"))
        XCTAssertEqual(desktopEnc.kid, try s("desktopEncKid"))
        var phones: [PhoneE2EKey] = []
        for p in ["phone", "phone2"] {
            let key = try PhoneE2EKey(raw: bytes(try s(p + "EncPrivHex")), createdAt: 1)
            XCTAssertEqual(key.encKey, try s(p + "EncPub"), p)
            XCTAssertEqual(key.kid, try s(p + "EncKid"), p)
            phones.append(key)
        }
        let dSeed = bytes(try s("desktopSignSeedHex")), pSeed = bytes(try s("phoneSignSeedHex"))
        XCTAssertEqual(toBase64Url(Ed25519.publicKey(seed: dSeed)), try s("desktopSignPub"))
        XCTAssertEqual(toBase64Url(Ed25519.publicKey(seed: pSeed)), try s("phoneSignPub"))
        return Keys(desktopSignSeed: dSeed, desktopSignPub: try s("desktopSignPub"), phoneSignSeed: pSeed, phoneSignPub: try s("phoneSignPub"),
                    desktopEnc: desktopEnc, phoneEnc: phones)
    }

    /// The AAD context of a case's frame, as the receiver rebuilds it.
    private func context(_ kind: E2EKind, _ f: JSONObject, kid: String) -> E2EContext {
        let id: String, at: Int64, extra: String
        switch kind {
        case .prompt: id = str(f["promptId"]) ?? ""; at = millis(f["at"]) ?? 0; extra = str(f["kind"]) ?? ""
        case .reply: id = str(f["replyId"]) ?? ""; at = millis(f["at"]) ?? 0; extra = str(f["inReplyTo"]) ?? ""
        case .dispatch: id = str(f["msgKey"]) ?? ""; at = millis(f["sentAt"]) ?? 0; extra = str(f["mode"]) ?? ""
        case .answer: id = str(f["promptId"]) ?? ""; at = millis(f["sentAt"]) ?? 0; extra = ""
        }
        return E2EContext(kind: kind, deviceId: str(f["deviceId"]) ?? "", phoneId: str(f["phoneId"]) ?? "", messageId: id,
                          workspace: str(f["workspace"]) ?? "", paneName: str(f["paneName"]) ?? "", at: at, kid: kid, extra: extra)
    }

    private func inner(_ c: JSONObject) -> [UInt8]? {
        if let s = str(c["innerUtf8"]) { return utf8(s) }
        guard let g = c["innerGen"] as? JSONObject, let r = str(g["repeat"]), let n = millis(g["count"]) else { return nil }
        return utf8(String(repeating: r, count: Int(n)))
    }

    /// `mutate: {field: "frame.x" | "e2e.x", to}` applied to the frame and box before opening.
    private func mutated(_ c: JSONObject, frame: JSONObject, box: JSONObject) -> (JSONObject, JSONObject) {
        guard let m = c["mutate"] as? JSONObject, let field = str(m["field"]) else { return (frame, box) }
        var f = frame, b = box
        let parts = field.split(separator: ".", maxSplits: 1).map(String.init)
        guard parts.count == 2 else { return (frame, box) }
        if parts[0] == "frame" { f[parts[1]] = m["to"] } else if parts[0] == "e2e" { b[parts[1]] = m["to"] }
        return (f, b)
    }

    func testEveryCaseMatchesByteForByte() throws {
        let file = try load()
        XCTAssertEqual(millis(file["version"]), 1)
        let k = try keys(try XCTUnwrap(file["keys"] as? JSONObject))
        let cases = try XCTUnwrap(file["cases"] as? [JSONObject])
        XCTAssertGreaterThanOrEqual(cases.count, 38)
        var notOnThePhone: [String] = []
        for c in cases {
            let name = str(c["name"]) ?? "?"
            let caseKind = str(c["kind"]) ?? ""
            let expect = (c["expect"] as? JSONObject) ?? [:]
            if let kind = E2EKind(rawValue: caseKind) {
                try runBox(c, kind: kind, expect: expect, keys: k, name: name)
            } else if caseKind == "kid" {
                // Each key's kid is checked in keys(); a case may also list them.
                for (pub, kid) in (expect["kids"] as? [String: String]) ?? [:] {
                    XCTAssertEqual(e2eKid(try XCTUnwrap(strictBase64Url(pub, count: 32), name)), kid, name)
                }
            } else if caseKind == "desktopEncKey" {
                let f = (c["frame"] as? JSONObject) ?? [:]
                let offered = DesktopEncKey(encKey: str(f["encKey"]) ?? "", encKeyAt: millis(f["encKeyAt"]) ?? 0, sig: str(f["sig"]) ?? "")
                var held: (encKey: String, at: Int64)?
                if let st = c["state"] as? JSONObject, let e = str(st["encKey"]), let at = millis(st["encKeyAt"]) { held = (e, at) }
                let result = checkDesktopEncKey(offered, deviceId: str(f["deviceId"]) ?? "", signingKey: k.desktopSignPub, held: held)
                XCTAssertEqual(result == .reject ? "rejected_key" : "ok", str(c["open"]), name)
            } else if caseKind == "encKeyReg" {
                // The phone makes this one: the same bytes and signature as the vector.
                let f = (c["frame"] as? JSONObject) ?? [:]
                guard str(c["open"]) == "ok" else { notOnThePhone.append(name); continue }
                let message = phoneEncKeyMessage(deviceId: str(f["deviceId"]) ?? "", phoneId: str(f["phoneId"]) ?? "",
                                                 encKey: str(f["encKey"]) ?? "", encKeyAt: millis(f["encKeyAt"]) ?? 0)
                if let m = str(expect["sigMessageUtf8"]) { XCTAssertEqual(String(decoding: message, as: UTF8.self), m, name) }
                if let sig = str(expect["sig"]) ?? str(f["encKeySig"]) {
                    XCTAssertEqual(toBase64Url(Ed25519.sign(seed: k.phoneSignSeed, message: message)), sig, name)
                }
            } else {
                // pairProof, pairDigits, approvalV3 and pinState run with the pairing stage.
                notOnThePhone.append(name)
            }
        }
        if !notOnThePhone.isEmpty { print("mobile-e2e-v1: not run here: \(notOnThePhone)") }
    }

    private func runBox(_ c: JSONObject, kind: E2EKind, expect: JSONObject, keys k: Keys, name: String) throws {
        let frame = (c["frame"] as? JSONObject) ?? [:]
        let dir = E2EDirection(rawValue: str(c["direction"]) ?? "") ?? kind.direction
        let box = (expect["e2e"] as? JSONObject) ?? [:]
        let kid = str(box["kid"]) ?? ""
        let recipients: [PhoneE2EKey] = kind.direction == .d2p ? k.phoneEnc : [k.desktopEnc]

        // Sealing: the same AAD, info, key, ct and signature byte for byte.
        if let inner = inner(c), let eph = str(c["ephPrivHex"]), let nonce = str(c["nonceB64u"]),
           let recipient = recipients.first(where: { $0.kid == kid }) {
            let ctx = context(kind, frame, kid: kid)
            do {
                let info = str(expect["info"]).map(utf8)
                let sealed = try e2eSeal(inner, to: recipient.encKey, context: ctx, direction: dir, info: info,
                                         ephemeral: bytes(eph), nonce: try XCTUnwrap(fromBase64Url(nonce), name))
                if let v = str(expect["aadUtf8"]) { XCTAssertEqual(sealed.aad, v, name) }
                if let v = str(expect["info"]) { XCTAssertEqual(String(decoding: sealed.info, as: UTF8.self), v, name) }
                if let v = str(expect["saltHex"]) { XCTAssertEqual(hex(sealed.salt), v, name) }
                if let v = str(expect["sharedHex"]) { XCTAssertEqual(hex(sealed.shared), v, name) }
                if let v = str(expect["keyHex"]) { XCTAssertEqual(hex(sealed.key), v, name) }
                if let v = str(expect["ct"]) { XCTAssertEqual(sealed.box.ct, v, name) }
                if let v = str(expect["sigMessageUtf8"]) { XCTAssertEqual(String(decoding: sealed.signedMessage, as: UTF8.self), v, name) }
                let seed = dir == .d2p ? k.desktopSignSeed : k.phoneSignSeed
                if let v = str(expect["sig"]) { XCTAssertEqual(toBase64Url(Ed25519.sign(seed: seed, message: sealed.signedMessage)), v, name) }
            } catch let e as E2EFailure {
                XCTAssertEqual(e.rawValue, str(c["open"]), name)
                return
            }
        }

        // Opening: the receiver's steps on expect.e2e give `open`.
        guard let want = str(c["open"]), !box.isEmpty else { return }
        let (f, b) = mutated(c, frame: frame, box: box)
        // A sealed frame that also carries v1/v2-signed plain fields is a downgrade, before anything else.
        let plain: [String]
        switch kind {
        case .prompt: plain = plainPromptFields
        case .reply: plain = plainReplyFields
        case .dispatch: plain = ["text"]
        case .answer: plain = ["text", "optionId", "choice", "optionIds", "keys", "promptDigest"]
        }
        if plain.contains(where: { f[$0] != nil }) { return XCTAssertEqual(want, E2EFailure.plaintextDowngrade.rawValue, name) }
        guard let e2e = E2EBox(json: b) else { return XCTAssertEqual(want, E2EFailure.badSignature.rawValue, name) }
        let signer = kind.direction == .d2p ? k.desktopSignPub : k.phoneSignPub
        let signature = kind.direction == .d2p ? e2e.sig : (str(f["sig"]) ?? str(expect["sig"]))
        let result = e2eOpen(e2e, context: context(kind, f, kid: e2e.kid), keys: kind.direction == .d2p ? [k.phoneEnc[0]] : [k.desktopEnc],
                             signerKey: signer, signature: signature)
        switch result {
        case .success(let opened):
            if ["ok", "replay", "stale", "gone", "changed", "plaintext_downgrade"].contains(want) {
                // States after a good open belong to the receiver's records (replay, time, prompts).
                if want == "ok", let v = str(c["innerUtf8"]) {
                    XCTAssertEqual(NSDictionary(dictionary: opened), NSDictionary(dictionary: (try? JSONSerialization.jsonObject(with: Data(utf8(v)))) as? JSONObject ?? [:]), name)
                }
            } else {
                XCTFail("\(name): opened, expected \(want)")
            }
        case .failure(let e):
            XCTAssertEqual(e.rawValue, want, name)
        }
    }
}
