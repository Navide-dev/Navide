import CryptoKit
import XCTest
@testable import Navide

/// mobile-e2e/v1 on the phone, from spec 0-2-59_56ea32 sections 1.4, 1.5 and 2, until the shared
/// vectors arrive. Every key is made at run time from a fixed seed (test values, not real keys).
final class MobileE2ETests: XCTestCase {
    private let desktopSeed = sha256(utf8("mobile-e2e-tests desktop " + String(1)))
    private var desktopSigningKey: String { toBase64Url(Ed25519.publicKey(seed: desktopSeed)) }
    private let phoneSeed = sha256(utf8("mobile-e2e-tests phone " + String(1)))
    private var phoneSigningKey: String { toBase64Url(Ed25519.publicKey(seed: phoneSeed)) }
    private lazy var phoneKey = try! PhoneE2EKey(raw: sha256(utf8("mobile-e2e-tests phone enc " + String(1))), createdAt: 1_766_300_000_000)
    private lazy var phone2Key = try! PhoneE2EKey(raw: sha256(utf8("mobile-e2e-tests phone enc " + String(2))), createdAt: 1_766_300_000_000)
    private lazy var desktopKey = try! PhoneE2EKey(raw: sha256(utf8("mobile-e2e-tests desktop enc " + String(1))), createdAt: 1_766_200_000_000)
    private var desktop: PairedDesktop { PairedDesktop(deviceId: "desk-1", deviceName: "Desk", signingKey: desktopSigningKey) }

    private func promptContext(_ kid: String, paneName: String = "api", workspace: String = "navide") -> E2EContext {
        E2EContext(kind: .prompt, deviceId: "desk-1", phoneId: "phone-1", messageId: "p1", workspace: workspace, paneName: paneName,
                   at: 1_766_300_000_500, kid: kid, extra: "permission")
    }

    /// What the computer does: seal to the phone, sign with its pairing key.
    private func desktopSeal(_ inner: String, to key: PhoneE2EKey, context: E2EContext, info: [UInt8]? = nil, direction: E2EDirection? = nil) throws -> E2EBox {
        let sealed = try e2eSeal(utf8(inner), to: key.encKey, context: context, direction: direction, info: info)
        var box = sealed.box
        box.sig = toBase64Url(Ed25519.sign(seed: desktopSeed, message: sealed.signedMessage))
        return box
    }

    private func promptFrame(_ box: E2EBox, paneName: String = "api", workspace: String = "navide") -> JSONObject {
        ["type": "mobile.prompt", "deviceId": "desk-1", "workspace": workspace, "paneName": paneName, "promptId": "p1",
         "kind": "permission", "at": 1_766_300_000_500, "e2e": box.json]
    }

    private let promptInner = #"{"title":"Run tests?","body":"npm test","options":[{"id":"1","label":"Yes"},{"id":"2","label":"No"}],"allowText":false,"multiSelect":false,"allowKeys":true}"#

    // MARK: - Strings of spec 2

    func testTheDomainsTheAADAndTheKidAreThoseOfTheSpec() {
        XCTAssertEqual(String(decoding: e2eInfo(.d2p, .prompt), as: UTF8.self), "navide/mobile-e2e/v1/key/d2p\nprompt")
        XCTAssertEqual(String(decoding: e2eInfo(.p2d, .answer), as: UTF8.self), "navide/mobile-e2e/v1/key/p2d\nanswer")
        let aad = e2eAAD(E2EContext(kind: .reply, deviceId: "d", phoneId: "p", messageId: "r", workspace: "w\nx", paneName: "名前",
                                    at: 17, kid: "kkkkkkkkkkk", extra: ""))
        XCTAssertEqual(aad, ["navide/mobile-e2e/v1/aad/d2p", "reply", "d", "p", "r", sha256hex("w\nx"), sha256hex("名前"), "17", "kkkkkkkkkkk", ""].joined(separator: "\n"))
        XCTAssertFalse(aad.hasSuffix("\n\n"))
        let raw = [UInt8](repeating: 9, count: 32)
        XCTAssertEqual(e2eKid(raw), toBase64Url(Array(sha256(raw).prefix(8))))
        XCTAssertEqual(e2eKid(raw).count, 11)
        let signed = String(decoding: e2eSignedMessage(.d2p, aad: "A", epk: "E", nonce: "N", ct: "AAAA"), as: UTF8.self)
        XCTAssertEqual(signed, "navide/mobile-e2e/v1/sig/d2p\nA\nE\nN\n" + hex(sha256([0, 0, 0])))
        XCTAssertEqual(E2EKind.prompt.direction, .d2p)
        XCTAssertEqual(E2EKind.reply.direction, .d2p)
        XCTAssertEqual(E2EKind.dispatch.direction, .p2d)
        XCTAssertEqual(E2EKind.answer.direction, .p2d)
    }

    /// One case worked by hand from spec 2.2: X25519, HKDF-SHA256 (salt epk ‖ encKey), AES-256-GCM over the AAD.
    func testTheBoxIsTheConstructionOfTheSpec() throws {
        let eph = sha256(utf8("eph " + String(1)))
        let nonce = Array(sha256(utf8("nonce")).prefix(12))
        let context = promptContext(phoneKey.kid)
        let sealed = try e2eSeal(utf8(promptInner), to: phoneKey.encKey, context: context, ephemeral: eph, nonce: nonce)
        let ephKey = try Curve25519.KeyAgreement.PrivateKey(rawRepresentation: eph)
        let shared = try ephKey.sharedSecretFromKeyAgreement(with: phoneKey.agreement.publicKey).withUnsafeBytes { Array($0) }
        XCTAssertEqual(sealed.shared, shared)
        let salt = Array(ephKey.publicKey.rawRepresentation) + phoneKey.publicKeyBytes
        XCTAssertEqual(sealed.salt, salt)
        // HKDF by hand: PRK = HMAC(salt, shared); OKM = HMAC(PRK, info ‖ 0x01).
        let prk = hmacSha256(key: salt, message: shared)
        let okm = hmacSha256(key: prk, message: e2eInfo(.d2p, .prompt) + [1])
        XCTAssertEqual(sealed.key, okm)
        let box = try AES.GCM.seal(Data(utf8(promptInner)), using: SymmetricKey(data: okm), nonce: AES.GCM.Nonce(data: nonce), authenticating: Data(utf8(e2eAAD(context))))
        XCTAssertEqual(sealed.box.ct, toBase64Url(Array(box.ciphertext + box.tag)))
        XCTAssertEqual(sealed.box.nonce, toBase64Url(nonce))
        XCTAssertEqual(sealed.box.kid, phoneKey.kid)
        XCTAssertEqual(sealed.box.epk, toBase64Url(Array(ephKey.publicKey.rawRepresentation)))
    }

    // MARK: - Opening (d2p)

    func testAPromptSealedToThisPhoneOpens() throws {
        let box = try desktopSeal(promptInner, to: phoneKey, context: promptContext(phoneKey.kid))
        let prompt = try openPromptFrame(promptFrame(box), phoneId: "phone-1", desktop: desktop, keys: [phoneKey]).get()
        XCTAssertEqual(prompt.title, "Run tests?")
        XCTAssertEqual(prompt.options, [PromptOption(id: "1", label: "Yes"), PromptOption(id: "2", label: "No")])
        XCTAssertEqual(prompt.paneName, "api")
        XCTAssertEqual(prompt.workspace, "navide")
        XCTAssertEqual(prompt.deviceId, "desk-1")
        XCTAssertTrue(prompt.allowKeys)
        XCTAssertFalse(prompt.allowText)
    }

    func testUnicodeAndNewlinesInNamesOpen() throws {
        let inner = #"{"title":"確認しますか 👩🏽‍💻 é","body":"中文","options":[],"allowText":true,"multiSelect":false,"allowKeys":false}"#
        let ctx = promptContext(phoneKey.kid, paneName: "分格\n2", workspace: "工作區\r\nx")
        let box = try desktopSeal(inner, to: phoneKey, context: ctx)
        let prompt = try openPromptFrame(promptFrame(box, paneName: "分格\n2", workspace: "工作區\r\nx"), phoneId: "phone-1", desktop: desktop, keys: [phoneKey]).get()
        XCTAssertEqual(prompt.title, "確認しますか 👩🏽‍💻 é")
        XCTAssertEqual(prompt.paneName, "分格\n2")
    }

    func testABoxForTheOtherPhoneIsAStaleKey() throws {
        let box = try desktopSeal(promptInner, to: phone2Key, context: promptContext(phone2Key.kid))
        XCTAssertEqual(failure(openPromptFrame(promptFrame(box), phoneId: "phone-1", desktop: desktop, keys: [phoneKey])), .staleKey)
    }

    func testEveryChangedAADFieldIsABadSignature() throws {
        let box = try desktopSeal(promptInner, to: phoneKey, context: promptContext(phoneKey.kid))
        let base = promptFrame(box)
        var changes: [JSONObject] = []
        for (k, v) in [("paneName", "other"), ("workspace", "other"), ("promptId", "p2"), ("kind", "question")] as [(String, Any)] {
            var f = base; f[k] = v; changes.append(f)
        }
        var at = base; at["at"] = 1_766_300_000_501; changes.append(at)
        for f in changes {
            XCTAssertEqual(failure(openPromptFrame(f, phoneId: "phone-1", desktop: desktop, keys: [phoneKey])), .badSignature, "\(f)")
        }
        // Another phone id or computer id (the values this phone keeps).
        XCTAssertEqual(failure(openPromptFrame(base, phoneId: "phone-2", desktop: desktop, keys: [phoneKey])), .badSignature)
        var otherDesk = base; otherDesk["deviceId"] = "desk-2"
        XCTAssertEqual(failure(openPromptFrame(otherDesk, phoneId: "phone-1", desktop: PairedDesktop(deviceId: "desk-2", deviceName: "", signingKey: desktopSigningKey), keys: [phoneKey])), .badSignature)
        // A frame naming another computer than the pairing's is not taken.
        XCTAssertEqual(failure(openPromptFrame(otherDesk, phoneId: "phone-1", desktop: desktop, keys: [phoneKey])), .badSignature)
    }

    func testSignedRightButSealedOverOtherAADDoesNotOpen() throws {
        // ct sealed with another AAD, the signature made over the right AAD and that ct.
        var wrong = promptContext(phoneKey.kid)
        wrong.paneName = "other"
        let sealed = try e2eSeal(utf8(promptInner), to: phoneKey.encKey, context: wrong)
        var box = sealed.box
        let right = e2eSignedMessage(.d2p, aad: e2eAAD(promptContext(phoneKey.kid)), epk: box.epk, nonce: box.nonce, ct: box.ct)
        box.sig = toBase64Url(Ed25519.sign(seed: desktopSeed, message: right))
        XCTAssertEqual(failure(openPromptFrame(promptFrame(box), phoneId: "phone-1", desktop: desktop, keys: [phoneKey])), .openFailed)
    }

    func testAnotherInfoDoesNotOpen() throws {
        for info in [e2eInfo(.d2p, .reply), utf8("navide/widget-key/v1"), utf8("navide/mobile-share-url/v1\nr\nphone-1\ndesk-1")] {
            let box = try desktopSeal(promptInner, to: phoneKey, context: promptContext(phoneKey.kid), info: info)
            XCTAssertEqual(failure(openPromptFrame(promptFrame(box), phoneId: "phone-1", desktop: desktop, keys: [phoneKey])), .openFailed)
        }
    }

    func testTheWrongDirectionIsABadSignature() throws {
        let box = try desktopSeal(promptInner, to: phoneKey, context: promptContext(phoneKey.kid), direction: .p2d)
        XCTAssertEqual(failure(openPromptFrame(promptFrame(box), phoneId: "phone-1", desktop: desktop, keys: [phoneKey])), .badSignature)
    }

    func testChangedBytesAndOtherSignersAreBadSignatures() throws {
        let box = try desktopSeal(promptInner, to: phoneKey, context: promptContext(phoneKey.kid))
        var ct = try XCTUnwrap(fromBase64Url(box.ct))
        ct[3] ^= 1
        var flipped = box; flipped.ct = toBase64Url(ct)
        var cut = box; cut.ct = toBase64Url(Array(try XCTUnwrap(fromBase64Url(box.ct)).dropLast()))
        var empty = box; empty.ct = ""
        let relay = sha256(utf8("relay"))
        var other = box
        other.sig = toBase64Url(Ed25519.sign(seed: relay, message: e2eSignedMessage(.d2p, aad: e2eAAD(promptContext(phoneKey.kid)), epk: box.epk, nonce: box.nonce, ct: box.ct)))
        // S + L verifies with a lax verifier; strict refuses it.
        var sig = try XCTUnwrap(fromBase64Url(try XCTUnwrap(box.sig)))
        addL(&sig)
        var highS = box; highS.sig = toBase64Url(sig)
        for b in [flipped, cut, empty, other, highS] {
            XCTAssertEqual(failure(openPromptFrame(promptFrame(b), phoneId: "phone-1", desktop: desktop, keys: [phoneKey])), .badSignature)
        }
    }

    func testOnlyCanonicalBase64UrlAndExactLengthsAreTaken() throws {
        let box = try desktopSeal(promptInner, to: phoneKey, context: promptContext(phoneKey.kid))
        var cases: [E2EBox] = []
        var padded = box; padded.ct += "="; cases.append(padded)
        var epkBits = box; epkBits.epk = extraBits(box.epk); cases.append(epkBits)
        var nonceBits = box; nonceBits.nonce = extraBits(box.nonce); cases.append(nonceBits)
        var sigBits = box; sigBits.sig = extraBits(try XCTUnwrap(box.sig)); cases.append(sigBits)
        var ctBits = box; ctBits.ct = extraBits(box.ct); cases.append(ctBits)
        var n11 = box; n11.nonce = toBase64Url(Array(repeating: 1, count: 11)); cases.append(n11)
        var n13 = box; n13.nonce = toBase64Url(Array(repeating: 1, count: 13)); cases.append(n13)
        var std = box; std.ct = box.ct.replacingOccurrences(of: "-", with: "+").replacingOccurrences(of: "_", with: "/"); if std.ct != box.ct { cases.append(std) }
        for b in cases {
            XCTAssertEqual(failure(openPromptFrame(promptFrame(b), phoneId: "phone-1", desktop: desktop, keys: [phoneKey])), .badSignature, "\(b)")
        }
        XCTAssertNil(strictBase64Url("AA=="))
        XCTAssertNil(strictBase64Url("AB"))
        XCTAssertEqual(strictBase64Url("AA"), [0])
    }

    func testASmallOrderEpkDoesNotOpen() throws {
        let zero = [UInt8](repeating: 0, count: 32)
        XCTAssertTrue(isSmallOrderX25519(zero))
        XCTAssertTrue(isSmallOrderX25519([0xec] + [UInt8](repeating: 0xff, count: 31)))
        XCTAssertFalse(isSmallOrderX25519(phoneKey.publicKeyBytes))
        let real = try desktopSeal(promptInner, to: phoneKey, context: promptContext(phoneKey.kid))
        var box = real
        box.epk = toBase64Url([1] + [UInt8](repeating: 0, count: 31))
        box.sig = toBase64Url(Ed25519.sign(seed: desktopSeed, message: e2eSignedMessage(.d2p, aad: e2eAAD(promptContext(phoneKey.kid)), epk: box.epk, nonce: box.nonce, ct: box.ct)))
        XCTAssertEqual(failure(openPromptFrame(promptFrame(box), phoneId: "phone-1", desktop: desktop, keys: [phoneKey])), .openFailed)
        XCTAssertNil(validEncKey(toBase64Url(zero)))
    }

    func testAnInnerThatIsNotAJSONObjectDoesNotOpen() throws {
        for inner in ["not json", "[1]", #"{"title":1}"#] {
            let box = try desktopSeal(inner, to: phoneKey, context: promptContext(phoneKey.kid))
            let result = openPromptFrame(promptFrame(box), phoneId: "phone-1", desktop: desktop, keys: [phoneKey])
            if inner == #"{"title":1}"# {
                // A JSON object with a non-string title still parses (the title is empty), as a plain frame does.
                XCTAssertEqual(try result.get().title, "")
            } else {
                XCTAssertEqual(failure(result), .openFailed, inner)
            }
        }
    }

    func testASealedFrameThatAlsoCarriesPlainFieldsIsADowngrade() throws {
        let box = try desktopSeal(promptInner, to: phoneKey, context: promptContext(phoneKey.kid))
        for field in plainPromptFields {
            var f = promptFrame(box)
            f[field] = field == "options" ? [["id": "1", "label": "Yes"]] : "x"
            XCTAssertEqual(failure(openPromptFrame(f, phoneId: "phone-1", desktop: desktop, keys: [phoneKey])), .plaintextDowngrade, field)
        }
        // Even with a box that would not verify: the plain field decides.
        var broken = box; broken.sig = String(repeating: "A", count: 86)
        var f = promptFrame(broken); f["title"] = "Run tests?"
        XCTAssertEqual(failure(openPromptFrame(f, phoneId: "phone-1", desktop: desktop, keys: [phoneKey])), .plaintextDowngrade)
        // Without plain fields, a bad signature is only that.
        XCTAssertEqual(failure(openPromptFrame(promptFrame(broken), phoneId: "phone-1", desktop: desktop, keys: [phoneKey])), .badSignature)
        // Fields outside the plain set (routing) are not a downgrade.
        var extra = promptFrame(box); extra["somethingElse"] = "x"
        XCTAssertNoThrow(try openPromptFrame(extra, phoneId: "phone-1", desktop: desktop, keys: [phoneKey]).get())

        let ctx = E2EContext(kind: .reply, deviceId: "desk-1", phoneId: "phone-1", messageId: "r1", workspace: "navide", paneName: "api",
                             at: 1_766_300_001_000, kid: phoneKey.kid, extra: "")
        let replyBox = try desktopSeal(#"{"text":"done"}"#, to: phoneKey, context: ctx)
        var reply: JSONObject = ["type": "mobile.reply", "deviceId": "desk-1", "workspace": "navide", "paneName": "api", "replyId": "r1",
                                 "at": 1_766_300_001_000, "e2e": replyBox.json]
        XCTAssertNoThrow(try openReplyFrame(reply, phoneId: "phone-1", desktop: desktop, keys: [phoneKey]).get())
        reply["text"] = "done"
        XCTAssertEqual(failure(openReplyFrame(reply, phoneId: "phone-1", desktop: desktop, keys: [phoneKey])), .plaintextDowngrade)
    }

    func testATimeThatIsNotAPositiveSafeIntegerIsABadSignature() throws {
        let box = try desktopSeal(promptInner, to: phoneKey, context: promptContext(phoneKey.kid))
        for at in [0, -1, 9_007_199_254_740_992, 1.5, "1766300000500", NSNull()] as [Any] {
            var f = promptFrame(box); f["at"] = at
            XCTAssertEqual(failure(openPromptFrame(f, phoneId: "phone-1", desktop: desktop, keys: [phoneKey])), .badSignature, "\(at)")
        }
        var f = promptFrame(box); f["at"] = nil
        XCTAssertEqual(failure(openPromptFrame(f, phoneId: "phone-1", desktop: desktop, keys: [phoneKey])), .badSignature)
        var ctx = promptContext(phoneKey.kid); ctx.at = 0
        XCTAssertThrowsError(try e2eSeal(utf8("{}"), to: phoneKey.encKey, context: ctx))
    }

    func testAnInnerOfJSONButNotAnObjectDoesNotOpen() throws {
        for inner in ["10", "\"x\"", "null", "true", "[]"] {
            let box = try desktopSeal(inner, to: phoneKey, context: promptContext(phoneKey.kid))
            XCTAssertEqual(failure(openPromptFrame(promptFrame(box), phoneId: "phone-1", desktop: desktop, keys: [phoneKey])), .openFailed, inner)
        }
    }

    func testTheTopBitIsIgnoredForSmallOrderPoints() {
        XCTAssertTrue(isSmallOrderX25519([UInt8](repeating: 0, count: 31) + [0x80]))
        XCTAssertTrue(isSmallOrderX25519([1] + [UInt8](repeating: 0, count: 30) + [0x80]))
        XCTAssertTrue(isSmallOrderX25519([0xed] + [UInt8](repeating: 0xff, count: 31)))
        XCTAssertTrue(isSmallOrderX25519([0xe0, 0xeb, 0x7a, 0x7c, 0x3b, 0x41, 0xb8, 0xae, 0x16, 0x56, 0xe3, 0xfa, 0xf1, 0x9f, 0xc4, 0x6a,
                                          0xda, 0x09, 0x8d, 0xeb, 0x9c, 0x32, 0xb1, 0xfd, 0x86, 0x62, 0x05, 0x16, 0x5f, 0x49, 0xb8, 0x80]))
        XCTAssertNil(validEncKey(toBase64Url([UInt8](repeating: 0, count: 31) + [0x80])))
        XCTAssertFalse(isSmallOrderX25519([2] + [UInt8](repeating: 0, count: 31)))
    }

    func testANewlineInARawAADValueIsABadSignature() throws {
        // Sealed by a sender that did not check, so the box itself is right for those values.
        func sealedRaw(_ ctx: E2EContext) throws -> E2EBox {
            var ok = ctx; ok.deviceId = "x"; ok.phoneId = "x"; ok.messageId = "x"; ok.extra = "x"
            var box = try e2eSeal(utf8(promptInner), to: phoneKey.encKey, context: ok).box
            box.sig = toBase64Url(Ed25519.sign(seed: desktopSeed, message: e2eSignedMessage(.d2p, aad: e2eAAD(ctx), epk: box.epk, nonce: box.nonce, ct: box.ct)))
            return box
        }
        var idCtx = promptContext(phoneKey.kid); idCtx.messageId = "p\n1"
        var f = promptFrame(try sealedRaw(idCtx)); f["promptId"] = "p\n1"
        XCTAssertEqual(failure(openPromptFrame(f, phoneId: "phone-1", desktop: desktop, keys: [phoneKey])), .badSignature)
        var kindCtx = promptContext(phoneKey.kid); kindCtx.extra = "permission\nx"
        f = promptFrame(try sealedRaw(kindCtx)); f["kind"] = "permission\nx"
        XCTAssertEqual(failure(openPromptFrame(f, phoneId: "phone-1", desktop: desktop, keys: [phoneKey])), .badSignature)
        var phoneCtx = promptContext(phoneKey.kid); phoneCtx.phoneId = "phone\n1"
        XCTAssertEqual(failure(openPromptFrame(promptFrame(try sealedRaw(phoneCtx)), phoneId: "phone\n1", desktop: desktop, keys: [phoneKey])), .badSignature)
        var deskCtx = promptContext(phoneKey.kid); deskCtx.deviceId = "desk\r\n1"
        f = promptFrame(try sealedRaw(deskCtx)); f["deviceId"] = "desk\r\n1"
        let crlfDesk = PairedDesktop(deviceId: "desk\r\n1", deviceName: "", signingKey: desktopSigningKey)
        XCTAssertEqual(failure(openPromptFrame(f, phoneId: "phone-1", desktop: crlfDesk, keys: [phoneKey])), .badSignature)
        // Nor sealed by this phone.
        let r = DispatchRequest(msgKey: "m\n1", deviceId: "desk-1", workspace: "", paneName: "api", text: "x", mode: .queue)
        XCTAssertThrowsError(try sealedDispatchFrame(r, phoneId: "phone-1", sentAt: 1, desktopEncKey: desktopKey.encKey, sign: { _ in "" }))
        // Newlines in workspace and pane names are fine: they are hashed.
        XCTAssertTrue(e2eContextWellFormed(promptContext(phoneKey.kid, paneName: "a\nb", workspace: "c\nd")))
    }

    func testAReplyOpensWithItsInReplyToBound() throws {
        let ctx = E2EContext(kind: .reply, deviceId: "desk-1", phoneId: "phone-1", messageId: "r1", workspace: "navide", paneName: "api",
                             at: 1_766_300_001_000, kid: phoneKey.kid, extra: "m1")
        let box = try desktopSeal(#"{"text":"done"}"#, to: phoneKey, context: ctx)
        var f: JSONObject = ["type": "mobile.reply", "deviceId": "desk-1", "workspace": "navide", "paneName": "api", "replyId": "r1",
                             "inReplyTo": "m1", "at": 1_766_300_001_000, "e2e": box.json]
        let reply = try openReplyFrame(f, phoneId: "phone-1", desktop: desktop, keys: [phoneKey]).get()
        XCTAssertEqual(reply.text, "done")
        XCTAssertEqual(reply.inReplyTo, "m1")
        f["inReplyTo"] = "m2"
        XCTAssertEqual(failure(openReplyFrame(f, phoneId: "phone-1", desktop: desktop, keys: [phoneKey])), .badSignature)
    }

    func testAReplyOfExactly64KiBOpensAndALargerInnerIsNotSealed() throws {
        let text = String(repeating: "a", count: 65_536)
        let ctx = E2EContext(kind: .reply, deviceId: "desk-1", phoneId: "phone-1", messageId: "r1", workspace: "", paneName: "api",
                             at: 1_766_300_001_000, kid: phoneKey.kid, extra: "")
        let box = try desktopSeal(encodeFrame(["text": text]), to: phoneKey, context: ctx)
        let f: JSONObject = ["type": "mobile.reply", "deviceId": "desk-1", "workspace": "", "paneName": "api", "replyId": "r1",
                             "at": 1_766_300_001_000, "e2e": box.json]
        XCTAssertEqual(try openReplyFrame(f, phoneId: "phone-1", desktop: desktop, keys: [phoneKey]).get().text.count, 65_536)
        XCTAssertThrowsError(try e2eSeal([UInt8](repeating: 0x61, count: 65_793), to: phoneKey.encKey, context: ctx)) {
            XCTAssertEqual($0 as? E2EFailure, .tooLarge)
        }
    }

    // MARK: - Sealing (p2d)

    func testADispatchIsSealedToTheComputerAndSignedWithThePhoneKey() throws {
        let r = DispatchRequest(msgKey: "m1", deviceId: "desk-1", workspace: "navide", paneName: "api", text: "run the tests", mode: .queue)
        let frame = try XCTUnwrap(parseFrame(try sealedDispatchFrame(r, phoneId: "phone-1", sentAt: 1_766_300_002_000, desktopEncKey: desktopKey.encKey,
                                                                     sign: { toBase64Url(Ed25519.sign(seed: self.phoneSeed, message: $0)) })))
        XCTAssertNil(frame["text"], "no text in the clear")
        XCTAssertEqual(frame["mode"] as? String, "queue")
        let box = try XCTUnwrap(E2EBox(json: frame["e2e"]))
        XCTAssertNil(box.sig, "p2d signs at the top level")
        XCTAssertEqual(box.kid, desktopKey.kid)
        // The computer's side: rebuild the AAD, verify with the phone key, open.
        let ctx = E2EContext(kind: .dispatch, deviceId: "desk-1", phoneId: "phone-1", messageId: "m1", workspace: "navide", paneName: "api",
                             at: 1_766_300_002_000, kid: box.kid, extra: "queue")
        let inner = try e2eOpen(box, context: ctx, keys: [desktopKey], signerKey: phoneSigningKey, signature: str(frame["sig"])).get()
        XCTAssertEqual(inner["text"] as? String, "run the tests")
        var interrupt = ctx; interrupt.extra = "interrupt"
        XCTAssertEqual(failure(e2eOpen(box, context: interrupt, keys: [desktopKey], signerKey: phoneSigningKey, signature: str(frame["sig"]))), .badSignature)
        let tooLong = DispatchRequest(msgKey: "m2", deviceId: "desk-1", workspace: "", paneName: "api", text: String(repeating: "a", count: maxTextBytes + 1), mode: .queue)
        XCTAssertThrowsError(try sealedDispatchFrame(tooLong, phoneId: "phone-1", sentAt: 1, desktopEncKey: desktopKey.encKey, sign: { _ in "" }))
        XCTAssertThrowsError(try sealedDispatchFrame(r, phoneId: "phone-1", sentAt: 1, desktopEncKey: toBase64Url([UInt8](repeating: 0, count: 32)), sign: { _ in "" }))
    }

    func testAnAnswerCarriesItsChoiceAndDigestOnlyInsideTheBox() throws {
        let answers: [AnswerChoice] = [.option("1"), .options(["1", "2"], text: "and docs"), .text("yes please"), .keys(["Up", "Enter"])]
        for choice in answers {
            let r = AnswerRequest(deviceId: "desk-1", promptId: "p1", answer: choice, digest: "d1g", workspace: "navide", paneName: "api")
            let frame = try XCTUnwrap(parseFrame(try sealedAnswerFrame(r, phoneId: "phone-1", sentAt: 1_766_300_003_000, desktopEncKey: desktopKey.encKey,
                                                                       sign: { toBase64Url(Ed25519.sign(seed: self.phoneSeed, message: $0)) })))
            for k in ["choice", "optionIds", "text", "keys", "promptDigest", "workspace", "paneName"] { XCTAssertNil(frame[k], k) }
            let box = try XCTUnwrap(E2EBox(json: frame["e2e"]))
            let ctx = E2EContext(kind: .answer, deviceId: "desk-1", phoneId: "phone-1", messageId: "p1", workspace: "navide", paneName: "api",
                                 at: 1_766_300_003_000, kid: box.kid, extra: "")
            let inner = try e2eOpen(box, context: ctx, keys: [desktopKey], signerKey: phoneSigningKey, signature: str(frame["sig"])).get()
            XCTAssertEqual(inner["choice"] as? String, choice.wire)
            XCTAssertEqual(inner["promptDigest"] as? String, "d1g")
            XCTAssertEqual(NSDictionary(dictionary: inner), NSDictionary(dictionary: answerInner(r)))
        }
    }

    // MARK: - Pinning (spec 1.4)

    private func published(_ key: PhoneE2EKey, at: Int64, seed: [UInt8]? = nil, deviceId: String = "desk-1") -> DesktopEncKey {
        DesktopEncKey(encKey: key.encKey, encKeyAt: at,
                      sig: toBase64Url(Ed25519.sign(seed: seed ?? desktopSeed, message: desktopEncKeyMessage(deviceId: deviceId, encKey: key.encKey, encKeyAt: at))))
    }

    func testAVerifiedComputerKeyIsPinnedAndNeverWalkedBack() throws {
        XCTAssertFalse(desktop.isE2EPinned)
        XCTAssertNil(desktop.taking(nil))
        let pinned = try XCTUnwrap(desktop.taking(published(desktopKey, at: 100)))
        XCTAssertTrue(pinned.isE2EPinned)
        XCTAssertEqual(pinned.desktopEncKey, desktopKey.encKey)
        XCTAssertEqual(pinned.desktopEncKeyAt, 100)
        // The same again: nothing to do. Stripped, forged, older or a same-time other key: kept as it is.
        XCTAssertNil(pinned.taking(published(desktopKey, at: 100)))
        XCTAssertNil(pinned.taking(nil))
        XCTAssertNil(pinned.taking(published(phoneKey, at: 200, seed: sha256(utf8("relay")))))
        XCTAssertNil(pinned.taking(published(phoneKey, at: 99)))
        XCTAssertNil(pinned.taking(published(phoneKey, at: 100)))
        XCTAssertNil(pinned.taking(published(desktopKey, at: 101)), "the same key with another time")
        XCTAssertNil(pinned.taking(published(phoneKey, at: 200, deviceId: "desk-2")), "signed for another computer")
        var tampered = published(phoneKey, at: 200); tampered = DesktopEncKey(encKey: phone2Key.encKey, encKeyAt: 200, sig: tampered.sig)
        XCTAssertNil(pinned.taking(tampered))
        // A newer key, signed: taken.
        XCTAssertEqual(pinned.taking(published(phoneKey, at: 200))?.desktopEncKey, phoneKey.encKey)
        // A small-order key is never taken, even signed.
        let zero = DesktopEncKey(encKey: toBase64Url([UInt8](repeating: 0, count: 32)), encKeyAt: 300,
                                 sig: toBase64Url(Ed25519.sign(seed: desktopSeed, message: desktopEncKeyMessage(deviceId: "desk-1", encKey: toBase64Url([UInt8](repeating: 0, count: 32)), encKeyAt: 300))))
        XCTAssertNil(pinned.taking(zero))
        XCTAssertNil(desktop.taking(zero))
    }

    func testAPinnedComputerIsNeverTakenOrSentInTheClear() throws {
        let pinned = try XCTUnwrap(desktop.taking(published(desktopKey, at: 100)))
        XCTAssertFalse(plainFrameAllowed(from: pinned))
        XCTAssertTrue(plainFrameAllowed(from: desktop))
        XCTAssertTrue(plainFrameAllowed(from: nil))
    }

    func testAnOlderStoredPairingReadsAsNeverPinned() throws {
        let old = #"{"deviceId":"d","deviceName":"D","signingKey":"k"}"#
        let d = try JSONDecoder().decode(PairedDesktop.self, from: Data(old.utf8))
        XCTAssertFalse(d.isE2EPinned)
        let pinned = try XCTUnwrap(desktop.taking(published(desktopKey, at: 100)))
        XCTAssertEqual(try JSONDecoder().decode(PairedDesktop.self, from: JSONEncoder().encode(pinned)), pinned)
    }

    // MARK: - Helpers

    private func failure<T>(_ r: Result<T, E2EFailure>) -> E2EFailure? {
        if case .failure(let e) = r { return e }
        return nil
    }

    /// The same bytes with a non-zero bit in the unused tail of the last character.
    private func extraBits(_ text: String) -> String {
        let alphabet = Array("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")
        guard text.count % 4 != 0, let last = text.last, let i = alphabet.firstIndex(of: last) else { return text + "A" }
        return String(text.dropLast()) + String(alphabet[i | 1])
    }

    /// sig[32..<64] += L (little-endian), which a verifier that does not check S < L still takes.
    private func addL(_ sig: inout [UInt8]) {
        let l: [UInt8] = [0xed, 0xd3, 0xf5, 0x5c, 0x1a, 0x63, 0x12, 0x58, 0xd6, 0x9c, 0xf7, 0xa2, 0xde, 0xf9, 0xde, 0x14,
                          0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0x10]
        var carry = 0
        for i in 0..<32 {
            let s = Int(sig[32 + i]) + Int(l[i]) + carry
            sig[32 + i] = UInt8(s & 0xff)
            carry = s >> 8
        }
    }
}

/// Sealed replies are taken once per replyId for 24 hours, remembered on disk; older ones are dropped.
final class ReplySeenStoreTests: XCTestCase {
    private let store = ReplySeenStore(url: FileManager.default.temporaryDirectory.appendingPathComponent("reply-seen-\(UUID().uuidString).json"))

    override func tearDown() {
        store.clear()
        super.tearDown()
    }

    func testAReplyIsTakenOnceAndForgottenAfter24Hours() {
        let now: Int64 = 1_766_300_000_000
        XCTAssertNil(store.take(replyId: "r1", at: now - 1000, now: now))
        XCTAssertEqual(store.take(replyId: "r1", at: now - 1000, now: now + 1), .replay)
        // Remembered across a restart (a new store on the same file).
        XCTAssertEqual(ReplySeenStore(url: store.url).take(replyId: "r1", at: now, now: now + 2), .replay)
        XCTAssertEqual(store.take(replyId: "r2", at: now - e2eReplyWindowMs - 1, now: now), .stale)
        XCTAssertNil(store.take(replyId: "r3", at: now - e2eReplyWindowMs, now: now))
        // Kept by time, not by count: 24 hours later r1 is dropped from the list.
        _ = store.take(replyId: "r4", at: now + e2eReplyWindowMs + 5, now: now + e2eReplyWindowMs + 5)
        XCTAssertNil(store.load()["r1"])
        XCTAssertNotNil(store.load()["r4"])
    }

    func testAReplyDatedInTheFutureCannotBeReplayedAfterThePrunePoint() {
        let now: Int64 = 1_766_300_000_000
        let at = now + e2eReplyMaxFutureMs
        XCTAssertNil(store.take(replyId: "future", at: at, now: now))
        XCTAssertEqual(store.load()["future"], at, "kept from max(now, at)")
        // Past the point where a record kept from `now` would have been pruned: still a replay.
        XCTAssertEqual(store.take(replyId: "future", at: at, now: now + e2eReplyWindowMs + 1), .replay)
        // Once `at` itself is over 24 hours old it is stale anyway.
        XCTAssertEqual(store.take(replyId: "future", at: at, now: at + e2eReplyWindowMs + 1), .stale)
    }

    func testAReplyMoreThanTenMinutesAheadIsRefused() {
        let now: Int64 = 1_766_300_000_000
        XCTAssertEqual(e2eReplyMaxFutureMs, 600_000)
        XCTAssertNil(store.take(replyId: "nine", at: now + 9 * 60_000, now: now))
        XCTAssertEqual(store.take(replyId: "eleven", at: now + 11 * 60_000, now: now), .badSignature)
        XCTAssertNil(store.take(replyId: "edge", at: now + 600_000, now: now))
        XCTAssertEqual(store.take(replyId: "over", at: now + 600_001, now: now), .badSignature)
        XCTAssertNil(store.load()["over"], "a refused reply is not remembered")
        // Once the clock catches up it can be taken.
        XCTAssertNil(store.take(replyId: "over", at: now + 600_001, now: now + 1))
    }

    func testManyRepliesAreAllKept() {
        let now: Int64 = 1_766_300_000_000
        for i in 0..<600 { XCTAssertNil(store.take(replyId: "r\(i)", at: now, now: now + Int64(i))) }
        XCTAssertEqual(store.load().count, 600)
        XCTAssertEqual(store.take(replyId: "r0", at: now, now: now + 700), .replay)
    }
}
