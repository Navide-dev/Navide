import CryptoKit
import XCTest
@testable import Navide

/// mobile-e2e-v1.json, the shared vectors the computer's generator writes (spec 0-2-59_56ea32 section 7),
/// read in place from apps/docs/mobile/vectors and pinned by its SHA-256: a changed file turns this red
/// until the pin is moved after review. Every key in it derives from a public test seed label, not a real key.
///
/// Cases the phone receives (prompts, replies) and seals (dispatches, answers, its hello) run through the
/// app's own code. The computer's receiving side (dispatch and answer opening, its clock, replay and
/// promptDigest records, its previous key) runs through a small reference opener built from the same
/// primitives, so that every case is checked byte for byte here too. Each case prints `VECTOR <name>: <result>`.
final class MobileE2EVectorTests: XCTestCase {
    private static let repo = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
    private static let file = repo.appendingPathComponent("docs/mobile/vectors/mobile-e2e-v1.json")
    /// The SHA-256 (lowercase hex) of the reviewed copy (desktop commit ff752d938).
    private static let pinnedSha256 = "878075ef561a933dd6aa7dac86469b9dc93dff34fae7db5b32493f6f30ef8d02"

    private func bytes(_ hex: String) -> [UInt8] {
        stride(from: 0, to: hex.count, by: 2).map { i in
            let s = hex.index(hex.startIndex, offsetBy: i)
            return UInt8(hex[s..<hex.index(s, offsetBy: 2)], radix: 16) ?? 0
        }
    }

    private func load() throws -> JSONObject {
        // A missing file fails the run: the vectors are part of the repo.
        let data = try XCTUnwrap(try? Data(contentsOf: Self.file), "mobile-e2e-v1.json is missing from apps/docs/mobile/vectors")
        XCTAssertEqual(hex(sha256([UInt8](data))), Self.pinnedSha256, "mobile-e2e-v1.json changed: review it, then move the pin")
        return try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? JSONObject)
    }

    // MARK: - Keys

    private struct Keys {
        var desktopSignSeed: [UInt8] = []
        var desktopSignPub = ""
        var phoneSignSeed: [UInt8] = []
        var phoneSignPub = ""
        var desktopEnc: PhoneE2EKey!
        var desktopPrevEnc: PhoneE2EKey!
        var phoneEnc: PhoneE2EKey!
        var phone2Enc: PhoneE2EKey!
    }

    /// seed = SHA-256(labelPrefix + label); X25519 private keys are the seed clamped.
    private func derive(_ k: JSONObject, _ name: String, x25519: Bool) throws -> [UInt8] {
        let prefix = try XCTUnwrap(str(k["labelPrefix"]))
        var seed = sha256(utf8(prefix + (try XCTUnwrap(str(k[name + "SeedLabel"]), name))))
        if x25519 {
            seed[0] &= 248
            seed[31] &= 127
            seed[31] |= 64
            XCTAssertEqual(hex(seed), str(k[name + "PrivHex"]), name)
        } else {
            XCTAssertEqual(hex(seed), str(k[name + "SeedHex"]), name)
            XCTAssertEqual(toBase64Url(Ed25519.publicKey(seed: seed)), str(k[name + "Pub"]), name)
        }
        return seed
    }

    private func keys(_ k: JSONObject) throws -> Keys {
        var out = Keys()
        out.desktopSignSeed = try derive(k, "desktopSign", x25519: false)
        out.desktopSignPub = try XCTUnwrap(str(k["desktopSignPub"]))
        out.phoneSignSeed = try derive(k, "phoneSign", x25519: false)
        out.phoneSignPub = try XCTUnwrap(str(k["phoneSignPub"]))
        _ = try derive(k, "otherSign", x25519: false)
        func enc(_ name: String) throws -> PhoneE2EKey {
            let key = try PhoneE2EKey(raw: try derive(k, name, x25519: true), createdAt: 1)
            XCTAssertEqual(key.encKey, str(k[name + "Pub"]), name)
            XCTAssertEqual(key.kid, str(k[name + "Kid"]), name)
            return key
        }
        out.desktopEnc = try enc("desktopEnc")
        out.desktopPrevEnc = try enc("desktopPrevEnc")
        out.phoneEnc = try enc("phoneEnc")
        out.phone2Enc = try enc("phone2Enc")
        return out
    }

    private func recipientKey(_ name: String?, _ k: Keys) -> PhoneE2EKey {
        switch name {
        case "phone2": return k.phone2Enc
        case "desktop": return k.desktopEnc
        default: return k.phoneEnc
        }
    }

    // MARK: - Running

    /// Every mismatch of one case, so each case reports pass or fail.
    private var failures: [String] = []

    private func check(_ ok: Bool, _ what: String, _ name: String, file: StaticString = #filePath, line: UInt = #line) {
        guard !ok else { return }
        failures.append(what)
        XCTFail("\(name): \(what)", file: file, line: line)
    }

    private func eq<T: Equatable>(_ a: T?, _ b: T?, _ what: String, _ name: String, file: StaticString = #filePath, line: UInt = #line) {
        check(a == b, "\(what): got \(a.map { "\($0)" } ?? "nil"), want \(b.map { "\($0)" } ?? "nil")", name, file: file, line: line)
    }

    func testEveryCaseMatchesByteForByte() throws {
        let file = try load()
        XCTAssertEqual(millis(file["version"]), 1)
        let k = try keys(try XCTUnwrap(file["keys"] as? JSONObject))
        let cases = try XCTUnwrap(file["cases"] as? [JSONObject])
        var report: [(String, String)] = []
        for c in cases {
            let name = str(c["name"]) ?? "?"
            if c["pending"] as? Bool == true {
                report.append((name, "placeholder"))
                continue
            }
            failures = []
            try run(c, name: name, keys: k)
            report.append((name, failures.isEmpty ? "pass" : "fail"))
        }
        for (name, result) in report { print("VECTOR \(name): \(result)") }
        let passed = report.filter { $0.1 == "pass" }.count, placeholders = report.filter { $0.1 == "placeholder" }.count
        print("VECTOR total: \(report.count), pass: \(passed), fail: \(report.count - passed - placeholders), placeholder: \(placeholders)")
    }

    private func run(_ c: JSONObject, name: String, keys k: Keys) throws {
        let kind = str(c["kind"]) ?? ""
        let expect = (c["expect"] as? JSONObject) ?? [:]
        switch kind {
        case "kid":
            let input = (c["input"] as? JSONObject) ?? [:]
            eq(e2eKid(strictBase64Url(str(input["encKey"]) ?? "", count: 32) ?? []), str(expect["kid"]), "kid", name)
        case "encKeyReg":
            encKeyReg(c, name: name, keys: k)
        case "desktopEncKey":
            let p = (c["publish"] as? JSONObject) ?? [:]
            let deviceId = str(c["deviceId"]) ?? ""
            let offered = DesktopEncKey(encKey: str(p["encKey"]) ?? "", encKeyAt: millis(p["encKeyAt"]) ?? 0, sig: str(p["sig"]) ?? "")
            if let m = str(c["sigMessageUtf8"]), str(c["open"]) == "ok" {
                eq(String(decoding: desktopEncKeyMessage(deviceId: deviceId, encKey: offered.encKey, encKeyAt: offered.encKeyAt), as: UTF8.self), m, "signed bytes", name)
            }
            let result = checkDesktopEncKey(offered, deviceId: deviceId, signingKey: k.desktopSignPub, held: held(c))
            eq(keyResult(result), str(c["open"]), "open", name)
        case "pinState":
            // A pinned peer's hello stripped of its key: what is held stays, still pinned.
            let cur = ((c["state"] as? JSONObject)?["current"] as? JSONObject) ?? [:]
            var d = PairedDesktop(deviceId: "d", deviceName: "", signingKey: k.desktopSignPub)
            d.desktopEncKey = str(cur["encKey"])
            d.desktopEncKeyAt = millis(cur["encKeyAt"])
            d.e2ePinned = cur["e2ePinned"] as? Bool
            let hello = (c["hello"] as? JSONObject) ?? [:]
            let next = d.taking(parseDesktopEncKey(hello["e2e"]))
            eq(next == nil ? "rejected_key" : "ok", str(c["open"]), "open", name)
            let want = ((expect["state"] as? JSONObject) ?? [:])
            eq(d.desktopEncKey, str(want["encKey"]), "kept key", name)
            eq(d.desktopEncKeyAt, millis(want["encKeyAt"]), "kept time", name)
            eq(d.isE2EPinned, want["e2ePinned"] as? Bool, "still pinned", name)
            eq(plainFrameAllowed(from: d), false, "never treated as old", name)
        case "prompt", "reply", "dispatch", "answer":
            let e2eKind = E2EKind(rawValue: kind)!
            if let copies = c["copies"] as? JSONObject {
                for (_, copy) in copies { if let copy = copy as? JSONObject { seal(copy, kind: e2eKind, name: name, keys: k) } }
            } else {
                seal(c, kind: e2eKind, name: name, keys: k)
            }
            if let steps = c["steps"] as? [JSONObject] {
                var state = ReceiverState(c, name: name)
                let want = (c["open"] as? [String]) ?? []
                for (i, step) in steps.enumerated() {
                    eq(receive(step["receive"] as? JSONObject ?? [:], kind: e2eKind, c: c, state: &state, keys: k), str(step["open"]) ?? want[safe: i], "step \(i + 1)", name)
                }
            } else if let r = c["receive"] as? JSONObject {
                var state = ReceiverState(c, name: name)
                eq(receive(r, kind: e2eKind, c: c, state: &state, keys: k), str(c["open"]), "open", name)
            }
        case "pairProof", "pairDigits", "approvalV3":
            pairing(c, kind: kind, name: name, keys: k)
        default:
            check(false, "unknown kind \(kind)", name)
        }
    }

    /// Cases 35-37: proof v2, the six digits v2 and approval v3, through the app's pairing functions.
    private func pairing(_ c: JSONObject, kind: String, name: String, keys k: Keys) {
        let i = (c["inputs"] as? JSONObject) ?? [:], expect = (c["expect"] as? JSONObject) ?? [:]
        let tampered = (c["tampered"] as? [JSONObject]) ?? []
        let s = { (key: String) in str(i[key]) ?? "" }
        switch kind {
        case "pairProof":
            let v2 = codeProofV2(code: s("code"), phoneKey: s("phoneKey"), phoneNonce: s("phoneNonce"), encKey: s("encKey"))
            eq(codeProof(code: s("code"), phoneKey: s("phoneKey"), phoneNonce: s("phoneNonce")), str(expect["proofV1"]), "proof v1", name)
            eq(v2, str(expect["proofV2"]), "proof v2", name)
            for t in tampered {
                let tn = str(t["name"]) ?? "?"
                let recomputed = tn == "e2e-stripped" ? codeProof(code: s("code"), phoneKey: s("phoneKey"), phoneNonce: s("phoneNonce"))
                    : codeProofV2(code: s("code"), phoneKey: s("phoneKey"), phoneNonce: s("phoneNonce"), encKey: str(t["encKey"]) ?? "")
                eq(v2, str(t["sent"]), "\(tn) sent", name)
                eq(recomputed, str(t["recomputed"]), "\(tn) recomputed", name)
                eq(recomputed == v2 ? "ok" : "bad_proof", str(t["result"]), tn, name)
            }
        case "pairDigits":
            eq(pairingCode(desktopKey: s("desktopKey"), phoneKey: s("phoneKey"), desktopNonce: s("desktopNonce"), phoneNonce: s("phoneNonce")),
               str(expect["digitsV1"]), "digits v1", name)
            eq(pairingCodeV2(desktopKey: s("desktopKey"), phoneKey: s("phoneKey"), encKey: s("encKey"), desktopNonce: s("desktopNonce"), phoneNonce: s("phoneNonce")),
               str(expect["digitsV2"]), "digits v2", name)
            eq(pairingCodeV2(desktopKey: s("desktopKey"), phoneKey: s("phoneKey"), encKey: k.phone2Enc.encKey, desktopNonce: s("desktopNonce"), phoneNonce: s("phoneNonce")),
               str(expect["digitsV2EncKeySwapped"]), "digits v2, encKey swapped", name)
        default:
            let expiresAt = millis(i["expiresAt"]) ?? 0, encKeyAt = millis(i["encKeyAt"]) ?? 0
            let desktopEncKeyAt = millis(i["desktopEncKeyAt"]) ?? 0
            let message = approvalMessageV3(desktopId: s("deviceId"), phoneKey: s("phoneKey"), phoneNonce: s("phoneNonce"), phoneId: s("phoneId"),
                                            expiresAt: expiresAt, phoneEncKey: s("encKey"), phoneEncKeyAt: encKeyAt,
                                            desktopEncKey: s("desktopEncKey"), desktopEncKeyAt: desktopEncKeyAt)
            eq(String(decoding: message, as: UTF8.self), str(expect["messageUtf8"]), "message", name)
            eq(toBase64Url(Ed25519.sign(seed: k.desktopSignSeed, message: message)), str(expect["sig"]), "sig", name)
            // Through acceptApproval, as the phone that scanned an e2e=1 offer.
            let offer = PairOffer(desktopId: s("deviceId"), desktopKey: k.desktopSignPub, desktopNonce: "n", code: "c", e2e: true)
            let raw = [UInt8](k.phoneEnc.agreement.rawRepresentation)
            let phoneKey = try? PhoneE2EKey(raw: raw, createdAt: encKeyAt)
            eq(phoneKey?.encKey, s("encKey"), "phone encKey", name)
            let frame: JSONObject = ["signature": str(expect["sig"]) ?? "", "token": "t", "phoneId": s("phoneId"), "signatureVersion": 3,
                                     "expiresAt": expiresAt, "desktopEncKey": s("desktopEncKey"), "desktopEncKeyAt": desktopEncKeyAt]
            let now = expiresAt - 60_000
            let accepted = acceptApproval(offer: offer, phoneKey: s("phoneKey"), phoneNonce: s("phoneNonce"), frame: frame, now: now, e2eKey: phoneKey)
            eq(accepted == nil ? "abort" : "ok", str(c["open"]), "accept", name)
            eq(accepted?.desktops.first?.desktopEncKey, s("desktopEncKey"), "pinned desktop key", name)
            for t in tampered {
                let tn = str(t["name"]) ?? "?"
                var f = frame, key = phoneKey
                if let m = str(t["messageUtf8"]) {
                    // v2 after an e2e=1 QR: its own message is what the app builds for v2, and it is still refused.
                    eq(String(decoding: approvalMessageV2(desktopId: s("deviceId"), phoneId: s("phoneId"), phoneKey: s("phoneKey"),
                                                          phoneNonce: s("phoneNonce"), expiresAt: expiresAt), as: UTF8.self), m, "\(tn) message", name)
                    f["signatureVersion"] = 2
                    f["signature"] = str(t["sig"]) ?? ""
                    f["desktopEncKey"] = nil
                    f["desktopEncKeyAt"] = nil
                }
                if let swapped = str(t["encKey"]) {
                    key = try? PhoneE2EKey(raw: [UInt8](k.phone2Enc.agreement.rawRepresentation), createdAt: encKeyAt)
                    eq(key?.encKey, swapped, "\(tn) key", name)
                }
                let r = acceptApproval(offer: offer, phoneKey: s("phoneKey"), phoneNonce: s("phoneNonce"), frame: f, now: now, e2eKey: key)
                eq(r == nil ? "abort" : "ok", str(t["result"]), tn, name)
            }
        }
    }

    private func held(_ c: JSONObject) -> (encKey: String, at: Int64)? {
        guard let cur = (c["state"] as? JSONObject)?["current"] as? JSONObject, let e = str(cur["encKey"]), let at = millis(cur["encKeyAt"]) else { return nil }
        return (e, at)
    }

    private func keyResult(_ u: EncKeyUpdate) -> String {
        switch u {
        case .accept: return "ok"
        case .unchanged: return "same"
        case .reject: return "rejected_key"
        }
    }

    /// The phone's hello registration: the phone makes the same bytes and signature; the computer's check gives `open`.
    private func encKeyReg(_ c: JSONObject, name: String, keys k: Keys) {
        let hello = (c["hello"] as? JSONObject) ?? [:]
        let deviceId = str(c["deviceId"]) ?? "", phoneId = str(c["phoneId"]) ?? ""
        let encKey = str(hello["encKey"]) ?? "", at = millis(hello["encKeyAt"]) ?? 0, sig = str(hello["encKeySig"]) ?? ""
        let message = phoneEncKeyMessage(deviceId: deviceId, phoneId: phoneId, encKey: encKey, encKeyAt: at)
        let verified = strictVerify(publicKey: k.phoneSignPub, message: message, signature: sig)
        if verified, encKey == k.phoneEnc.encKey {
            // What this phone sends in its hello, byte for byte.
            let key = try! PhoneE2EKey(raw: Array(k.phoneEnc.stored.prefix(32)), createdAt: at)
            let fields = e2eHelloFields(key: key, deviceId: deviceId, phoneId: phoneId) { toBase64Url(Ed25519.sign(seed: k.phoneSignSeed, message: $0)) }
            eq(fields["encKeySig"] as? String, sig, "encKeySig", name)
            eq(fields["encKey"] as? String, encKey, "encKey", name)
        }
        if verified, let m = str(c["sigMessageUtf8"]) { eq(String(decoding: message, as: UTF8.self), m, "signed bytes", name) }
        let result = verified ? keyResult(encKeyUpdate(held: held(c), offered: encKey, at: at)) : "rejected_key"
        eq(result, str(c["open"]), "open", name)
    }

    private func inner(_ c: JSONObject) -> [UInt8]? {
        if let s = str(c["innerUtf8"]) { return utf8(s) }
        guard let g = c["innerGen"] as? JSONObject, let r = str(g["repeat"]), let n = millis(g["count"]) else { return nil }
        return utf8((str(g["prefix"]) ?? "") + String(repeating: r, count: Int(n)) + (str(g["suffix"]) ?? ""))
    }

    /// The AAD context of a frame as its receiver rebuilds it (deviceId and phoneId stand for the receiver's
    /// values); `prompt` gives an answer's workspace and pane.
    private func context(_ kind: E2EKind, _ f: JSONObject, kid: String, prompt: JSONObject? = nil) -> E2EContext? {
        let id: String?, at: Int64?, extra: String
        switch kind {
        case .prompt: id = str(f["promptId"]); at = millis(f["at"]); extra = str(f["kind"]) ?? ""
        case .reply: id = str(f["replyId"]); at = millis(f["at"]); extra = str(f["inReplyTo"]) ?? ""
        case .dispatch: id = str(f["msgKey"]); at = millis(f["sentAt"]); extra = str(f["mode"]) ?? ""
        case .answer: id = str(f["promptId"]); at = millis(f["sentAt"]); extra = ""
        }
        guard let id, let at else { return nil }
        let names = kind == .answer ? (prompt ?? [:]) : f
        return E2EContext(kind: kind, deviceId: str(f["deviceId"]) ?? "", phoneId: str(f["phoneId"]) ?? "", messageId: id,
                          workspace: str(names["workspace"]) ?? "", paneName: str(names["paneName"]) ?? "", at: at, kid: kid, extra: extra)
    }

    /// Sealing: the same AAD, info, salt, shared secret, key, ct and signature, byte for byte.
    private func seal(_ c: JSONObject, kind: E2EKind, name: String, keys k: Keys) {
        guard let frame = c["frame"] as? JSONObject, let inner = inner(c) else { return }
        let recipient = recipientKey(str(c["recipient"]) ?? (kind.direction == .d2p ? "phone" : "desktop"), k)
        let prompt = (c["state"] as? JSONObject)?["prompt"] as? JSONObject
        guard let ctx = context(kind, frame, kid: recipient.kid, prompt: prompt) else { return check(false, "frame", name) }
        guard let eph = str(c["ephPrivHex"]), let nonceText = str(c["nonceB64u"]) else {
            // Only a refusal has no randomness given.
            do {
                _ = try e2eSeal(inner, to: recipient.encKey, context: ctx)
                check(false, "sealed, want \(str(c["open"]) ?? "")", name)
            } catch {
                eq((error as? E2EFailure)?.rawValue, str(c["open"]), "refused", name)
            }
            return
        }
        let expect = (c["expect"] as? JSONObject) ?? [:]
        do {
            let sealed = try e2eSeal(inner, to: recipient.encKey, context: ctx, ephemeral: bytes(eph), nonce: fromBase64Url(nonceText))
            eq(sealed.aad, str(expect["aadUtf8"]), "aad", name)
            eq(String(decoding: sealed.info, as: UTF8.self), str(expect["info"]), "info", name)
            eq(hex(sealed.salt), str(expect["saltHex"]), "salt", name)
            eq(hex(sealed.shared), str(expect["sharedHex"]), "shared", name)
            eq(hex(sealed.key), str(expect["keyHex"]), "key", name)
            if let ct = str(expect["ct"]) { eq(sealed.box.ct, ct, "ct", name) }
            if let s = str(expect["ctSha256"]) { eq(hex(sha256(utf8(sealed.box.ct))), s, "ct sha256", name) }
            eq(String(decoding: sealed.signedMessage, as: UTF8.self), str(expect["sigMessageUtf8"]), "signed bytes", name)
            let seed = kind.direction == .d2p ? k.desktopSignSeed : k.phoneSignSeed
            let sig = toBase64Url(Ed25519.sign(seed: seed, message: sealed.signedMessage))
            eq(sig, str(expect["sig"]), "sig", name)
            if let box = expect["e2e"] as? JSONObject {
                eq(sealed.box.kid, str(box["kid"]), "e2e.kid", name)
                eq(sealed.box.epk, str(box["epk"]), "e2e.epk", name)
                eq(sealed.box.nonce, str(box["nonce"]), "e2e.nonce", name)
                if kind.direction == .d2p { eq(sig, str(box["sig"]), "e2e.sig", name) }
            }
            // The phone's own frames, through the app's builders: the same box and signature.
            if kind == .dispatch, let text = (try? JSONSerialization.jsonObject(with: Data(inner))) as? JSONObject, encodeFrame(text) == String(decoding: inner, as: UTF8.self) {
                let r = DispatchRequest(msgKey: ctx.messageId, deviceId: ctx.deviceId, workspace: ctx.workspace, paneName: ctx.paneName,
                                        text: str(text["text"]) ?? "", mode: DispatchMode(rawValue: ctx.extra) ?? .queue)
                let built = parseFrame(try sealedDispatchFrame(r, phoneId: ctx.phoneId, sentAt: ctx.at, desktopEncKey: recipient.encKey,
                                                               sign: { toBase64Url(Ed25519.sign(seed: k.phoneSignSeed, message: $0)) },
                                                               ephemeral: bytes(eph), nonce: fromBase64Url(nonceText)))
                eq(str(built?["sig"]), str(expect["sig"]), "dispatch frame sig", name)
                eq(str((built?["e2e"] as? JSONObject)?["ct"]), str(expect["ct"]), "dispatch frame ct", name)
            }
        } catch {
            check(false, "sealing failed: \(error)", name)
        }
    }

    // MARK: - Receiving

    /// What a receiver has on record before the case (spec 2.6).
    private struct ReceiverState {
        var pinned: Bool
        var now: Int64
        var seen: Set<String>
        var answered: Set<String>
        var prompt: JSONObject?
        var currentKeyPublishedAt: Int64?
        let replies: ReplySeenStore

        init(_ c: JSONObject, name: String) {
            let s = (c["state"] as? JSONObject) ?? [:]
            pinned = s["pinned"] as? Bool ?? false
            now = millis(s["now"]) ?? 1_766_300_000_000
            seen = Set((s["seen"] as? [String]) ?? [])
            answered = Set((s["answered"] as? [String]) ?? [])
            prompt = s["prompt"] as? JSONObject
            currentKeyPublishedAt = millis(s["currentKeyPublishedAt"])
            replies = ReplySeenStore(url: FileManager.default.temporaryDirectory.appendingPathComponent("vector-replies-\(UUID().uuidString).json"))
            for id in seen { _ = replies.take(replyId: id, at: now, now: now) }
        }
    }

    private func receive(_ f: JSONObject, kind: E2EKind, c: JSONObject, state: inout ReceiverState, keys k: Keys) -> String {
        kind.direction == .d2p ? phoneReceives(f, kind: kind, c: c, state: &state, keys: k) : desktopReceives(f, kind: kind, state: &state, keys: k)
    }

    /// The phone, through the app's own functions.
    private func phoneReceives(_ f: JSONObject, kind: E2EKind, c: JSONObject, state: inout ReceiverState, keys k: Keys) -> String {
        defer { state.replies.clear() }
        var desktop = PairedDesktop(deviceId: str(f["deviceId"]) ?? "", deviceName: "", signingKey: k.desktopSignPub)
        if state.pinned {
            desktop.e2ePinned = true
            desktop.desktopEncKey = k.desktopEnc.encKey
            desktop.desktopEncKeyAt = 1
        }
        let phoneId = str(f["phoneId"]) ?? ""
        let key = recipientKey(str(c["recipient"]), k)
        guard f["e2e"] != nil else { return plainFrameAllowed(from: desktop) ? "ok" : E2EFailure.plaintextDowngrade.rawValue }
        switch kind {
        case .prompt:
            switch openPromptFrame(f, phoneId: phoneId, desktop: desktop, keys: [key], now: state.now) {
            case .success: return "ok"
            case .failure(let e): return e.rawValue
            }
        default:
            switch openReplyFrame(f, phoneId: phoneId, desktop: desktop, keys: [key], now: state.now) {
            case .success(let reply): return state.replies.take(replyId: reply.replyId, at: reply.at, now: state.now)?.rawValue ?? "ok"
            case .failure(let e): return e.rawValue
            }
        }
    }

    /// The computer's side, a reference built from the same primitives, in the vectors' order:
    /// downgrade, format, kid, signature, open, clock, replay, promptDigest.
    private func desktopReceives(_ f: JSONObject, kind: E2EKind, state: inout ReceiverState, keys k: Keys) -> String {
        let plainFields = kind == .dispatch ? ["text"] : ["text", "optionId", "choice", "optionIds", "keys", "promptDigest"]
        guard f["e2e"] != nil else { return state.pinned ? E2EFailure.plaintextDowngrade.rawValue : "ok" }
        if plainFields.contains(where: { f[$0] != nil }) { return E2EFailure.plaintextDowngrade.rawValue }
        guard let box = E2EBox(json: f["e2e"]) else { return E2EFailure.badSignature.rawValue }
        var keys: [PhoneE2EKey] = [k.desktopEnc]
        if let published = state.currentKeyPublishedAt, state.now <= published + 24 * 60 * 60 * 1000 { keys.append(k.desktopPrevEnc) }
        guard let ctx = context(kind, f, kid: box.kid, prompt: state.prompt) else { return E2EFailure.badSignature.rawValue }
        let inner: JSONObject
        switch e2eOpen(box, context: ctx, keys: keys, signerKey: k.phoneSignPub, signature: str(f["sig"])) {
        case .failure(let e): return e.rawValue
        case .success(let o): inner = o
        }
        guard ctx.at <= state.now + e2eMaxFutureMs else { return E2EFailure.badSignature.rawValue }
        guard abs(ctx.at - state.now) <= 5 * 60 * 1000 else { return E2EFailure.stale.rawValue }
        if kind == .dispatch {
            guard state.seen.insert(ctx.messageId).inserted else { return E2EFailure.replay.rawValue }
            return "ok"
        }
        guard !state.answered.contains(ctx.messageId), let p = state.prompt, str(p["promptId"]) == ctx.messageId else { return "gone" }
        let options: [PromptOption] = ((p["options"] as? [JSONObject]) ?? []).map { PromptOption(id: str($0["id"]) ?? "", label: str($0["label"]) ?? "") }
        let digest = promptDigest(title: str(p["title"]) ?? "", body: str(p["body"]) ?? "", options: options, multiSelect: flag(p["multiSelect"]),
                                  allowText: flag(p["allowText"]), allowKeys: flag(p["allowKeys"]))
        guard str(inner["promptDigest"]) == digest else { return "changed" }
        state.answered.insert(ctx.messageId)
        return "ok"
    }
}

private extension Array {
    subscript(safe i: Int) -> Element? { indices.contains(i) ? self[i] : nil }
}
