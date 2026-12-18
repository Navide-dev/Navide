import XCTest
@testable import Navide

/// Expected values were produced by the TypeScript client (apps/mobile, the removed Expo app, see git history) from the
/// same inputs (the Android PairingCryptoTest vectors). The keys come from
/// obviously fake fixed seeds (1..32 and 0xa0..0xbf), never real keys.
final class PairingCryptoTests: XCTestCase {
    private let desk = PhoneKeys(secretKey: (0..<32).map { UInt8($0 + 1) })
    private let phone = PhoneKeys(secretKey: (0..<32).map { UInt8(0xa0 + $0) })
    // The desktop vectors' fake public keys: bytes 0..31 and 32..63, built at run time.
    private let bytes0to31 = toBase64Url((0..<32).map { UInt8($0) })
    private let bytes32to63 = toBase64Url((32..<64).map { UInt8($0) })

    func testPublicKeysMatchTypeScript() {
        XCTAssertEqual(desk.publicKey, "ebVWLo_mVPlAeLES6KmLp5AfhTrmlb7X4OORC60ElmQ")
        XCTAssertEqual(phone.publicKey, "T9CZzNR9eJPf6ewkQU7LDZtUICMqrTDZHEZb4zy-ZcQ")
    }

    func testPairingCodeMatchesDesktopVector() {
        XCTAssertEqual(pairingCode(desktopKey: bytes0to31, phoneKey: bytes32to63, desktopNonce: "desktop-nonce", phoneNonce: "phone-nonce"), "888618")
        XCTAssertEqual(pairingCode(desktopKey: desk.publicKey, phoneKey: phone.publicKey, desktopNonce: "desk-nonce", phoneNonce: "phone-nonce-1"), "019212")
        XCTAssertEqual(pairingCode(desktopKey: String(repeating: "A", count: 43), phoneKey: phone.publicKey, desktopNonce: "mock-nonce", phoneNonce: "xyz"), "534850")
    }

    func testCodeProofMatchesDesktopVector() {
        XCTAssertEqual(codeProof(code: "one-time-code", phoneKey: bytes32to63, phoneNonce: "phone-nonce"), "jGKtwg-i10QOa8Gjvuz2b5wPYccyYdz44ECVwOsuRTM")
        XCTAssertEqual(codeProof(code: "ABCD-1234", phoneKey: phone.publicKey, phoneNonce: "phone-nonce-1"), "YtLB7PfLV-X2ldDFIaZ_h_EGHItyvOFcXuhH8FHGSnM")
    }

    func testCodeHashIsHexSha256() {
        XCTAssertEqual(codeHash("abc"), "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
        XCTAssertEqual(codeHash("ABCD-1234"), "01ce39a48e5f5e14ef4a9074f5dfce4eea6d27d766ce554f6a9f92cf078e936b")
    }

    func testApprovalV1SignatureFromTypeScriptVerifies() {
        let tsSig = "W_DLE4RR-0T07ChzgGa-5A-1g_wYJh8_i-ylAXQC0j9UZsRzToE-k9z_CKYJReXEQ3XC2wlGazlHCCfVxRlOAA"
        let msg = approvalMessage(desktopId: "desk-1", phoneKey: phone.publicKey, phoneNonce: "phone-nonce-1")
        XCTAssertEqual(desk.sign(msg), tsSig)
        XCTAssertTrue(verifySignature(publicKey: desk.publicKey, message: msg, signature: tsSig))
        XCTAssertFalse(verifySignature(publicKey: desk.publicKey, message: approvalMessage(desktopId: "desk-2", phoneKey: phone.publicKey, phoneNonce: "phone-nonce-1"), signature: tsSig))
        XCTAssertFalse(verifySignature(publicKey: phone.publicKey, message: msg, signature: tsSig))
        XCTAssertFalse(verifySignature(publicKey: desk.publicKey, message: msg, signature: "not-a-signature"))
    }

    func testApprovalV2SignatureFromTypeScriptVerifies() {
        let tsSig = "gDn66XOYKs8hUBZGZmlgzjGz49x2GcEMMhG_jbxByoxPKQ6nL0ix0aaE4hP_jK8fbvXSy2fDZR-uiA8mO__YDw"
        let msg = approvalMessageV2(desktopId: "desk-1", phoneId: "phone-9", phoneKey: phone.publicKey, phoneNonce: "phone-nonce-1", expiresAt: 1_900_000_000_000)
        XCTAssertEqual(desk.sign(msg), tsSig)
        XCTAssertTrue(verifySignature(publicKey: desk.publicKey, message: msg, signature: tsSig))
    }

    private var offer: PairOffer { PairOffer(desktopId: "desk-1", desktopKey: desk.publicKey, desktopNonce: "desk-nonce", code: "ABCD-1234") }

    private func approved(_ sig: String, _ version: Int?, phoneId: String = "phone-9", expiresAt: Int64? = nil) -> JSONObject {
        var f: JSONObject = ["type": "mobile.pair.approved", "phoneId": phoneId, "token": "fake-" + "token", "deviceName": "Desk", "signature": sig]
        if let version { f["signatureVersion"] = version }
        if let expiresAt { f["expiresAt"] = expiresAt }
        // Round-trip through JSON so the values have the types a real frame has.
        return parseFrame(encodeFrame(f))!
    }

    func testAcceptsV1Approval() {
        let sig = desk.sign(approvalMessage(desktopId: "desk-1", phoneKey: phone.publicKey, phoneNonce: "phone-nonce-1"))
        let c = acceptApproval(offer: offer, phoneKey: phone.publicKey, phoneNonce: "phone-nonce-1", frame: approved(sig, nil), now: 0)
        XCTAssertEqual(c?.phoneId, "phone-9")
        XCTAssertEqual(c?.desktops.first?.deviceName, "Desk")
        XCTAssertEqual(c?.desktops.first?.signingKey, desk.publicKey)
        XCTAssertNil(c?.desktops.first?.pairingId)
        // A signature for another nonce is refused.
        XCTAssertNil(acceptApproval(offer: offer, phoneKey: phone.publicKey, phoneNonce: "other-nonce", frame: approved(sig, nil), now: 0))
    }

    func testThePairingIdIsKeptWithTheComputer() {
        let sig = desk.sign(approvalMessage(desktopId: "desk-1", phoneKey: phone.publicKey, phoneNonce: "phone-nonce-1"))
        var frame = approved(sig, nil)
        frame["pairingId"] = "pair-" + String(9)
        XCTAssertEqual(acceptApproval(offer: offer, phoneKey: phone.publicKey, phoneNonce: "phone-nonce-1", frame: frame, now: 0)?.desktops.first?.pairingId, "pair-9")
    }

    func testTheStoredComputerNameIsCleaned() {
        let sig = desk.sign(approvalMessage(desktopId: "desk-1", phoneKey: phone.publicKey, phoneNonce: "phone-nonce-1"))
        var frame = approved(sig, nil)
        frame["deviceName"] = "\u{202E}Evil\nDesk"
        // The relayed name is cleaned like the link's.
        XCTAssertEqual(acceptApproval(offer: offer, phoneKey: phone.publicKey, phoneNonce: "phone-nonce-1", frame: frame, now: 0)?.desktops.first?.deviceName, "Evil Desk")
        // The name the user saw on the confirm screen wins.
        var named = offer
        named.desktopName = "Studio Mac"
        XCTAssertEqual(acceptApproval(offer: named, phoneKey: phone.publicKey, phoneNonce: "phone-nonce-1", frame: frame, now: 0)?.desktops.first?.deviceName, "Studio Mac")
    }

    func testAcceptsV2ApprovalOnlyBeforeExpiryAndForTheSignedPhoneId() {
        let exp: Int64 = 1_900_000_000_000
        let sig = desk.sign(approvalMessageV2(desktopId: "desk-1", phoneId: "phone-9", phoneKey: phone.publicKey, phoneNonce: "phone-nonce-1", expiresAt: exp))
        XCTAssertNotNil(acceptApproval(offer: offer, phoneKey: phone.publicKey, phoneNonce: "phone-nonce-1", frame: approved(sig, 2, expiresAt: exp), now: exp - 1))
        XCTAssertNil(acceptApproval(offer: offer, phoneKey: phone.publicKey, phoneNonce: "phone-nonce-1", frame: approved(sig, 2, expiresAt: exp), now: exp))
        XCTAssertNil(acceptApproval(offer: offer, phoneKey: phone.publicKey, phoneNonce: "phone-nonce-1", frame: approved(sig, 2, phoneId: "phone-x", expiresAt: exp), now: 0))
        XCTAssertNil(acceptApproval(offer: offer, phoneKey: phone.publicKey, phoneNonce: "phone-nonce-1", frame: approved(sig, 2), now: 0))
        // A v2 signature presented as v1 does not verify.
        XCTAssertNil(acceptApproval(offer: offer, phoneKey: phone.publicKey, phoneNonce: "phone-nonce-1", frame: approved(sig, nil, expiresAt: exp), now: 0))
        XCTAssertNil(acceptApproval(offer: offer, phoneKey: phone.publicKey, phoneNonce: "phone-nonce-1", frame: approved(sig, 3, expiresAt: exp), now: 0))
    }

    func testServerErrorCodesMapToPairingErrors() {
        XCTAssertEqual(pairRejectedCode("bad_proof"), .badProof)
        XCTAssertEqual(pairRejectedCode("declined"), .rejected)
        XCTAssertEqual(pairRejectedCode(nil), .rejected)
        XCTAssertEqual(pairRejectedCode("something_new"), .rejected)
        XCTAssertEqual(pairErrorCode("rate_limited", accepted: false), .rateLimited)
        XCTAssertEqual(pairErrorCode("invalid_code", accepted: false), .invalidCode)
        XCTAssertEqual(pairErrorCode("desktop_offline", accepted: false), .desktopOffline)
        XCTAssertEqual(pairErrorCode("phone_limit", accepted: false), .phoneLimit)
        XCTAssertEqual(pairErrorCode("phone_limit", accepted: true), .phoneLimit)
        XCTAssertEqual(pairErrorCode("something_new", accepted: false), .network)
        XCTAssertEqual(pairErrorCode("expired", accepted: false), .expired)
        XCTAssertEqual(pairErrorCode("expired", accepted: true), .timedOut)
    }

    func testTheComputerNameIsCleanedForShowingOnly() throws {
        let key = String(repeating: "A", count: 43)
        let base = "navide://pair?v=1&d=desk-1&k=\(key)&n=nonce&c=code"
        let plain = try XCTUnwrap(parseOffer(base + "&name=Studio%20Mac"))
        XCTAssertEqual(plain.displayName, "Studio Mac")
        XCTAssertEqual(plain.code, "code")
        XCTAssertEqual(try XCTUnwrap(parseOffer(base)).displayName, "desk-1")

        // Bidi overrides, isolates, marks and control characters go; whitespace runs become one space.
        let tricky = "\u{202E}Evil\u{2066} \u{200F}\t\n Mac\u{0007}\u{200E}"
        XCTAssertEqual(cleanDesktopName(tricky), "Evil Mac")
        XCTAssertNil(cleanDesktopName("\u{202A}\u{202B}  \u{2069}"))
        // Line breaks and tabs are spaces, not dropped.
        XCTAssertEqual(cleanDesktopName("Studio\nMac"), "Studio Mac")
        XCTAssertEqual(cleanDesktopName("Studio\t\u{0085}Mac"), "Studio Mac")
        XCTAssertEqual(try XCTUnwrap(parseOffer(base + "&name=%E2%80%AE%20%20")).displayName, "desk-1")

        // At most 64 code points, as Android cuts it.
        let long = String(repeating: "工", count: 70)
        XCTAssertEqual(cleanDesktopName(long)?.unicodeScalars.count, 64)
        XCTAssertEqual(cleanDesktopName(String(repeating: "🖥️", count: 40))?.unicodeScalars.count, 64)
        // A cut that ends on a space drops it.
        XCTAssertEqual(cleanDesktopName(String(repeating: "a", count: 63) + "  b"), String(repeating: "a", count: 63))
    }

    func testALinkPairingStoresNothingUntilTheTypedDigitsMatch() {
        let credential = Credential(phoneId: "p", token: "fake-" + "t", desktops: [])
        // Approval first: held, then released by the right digits.
        var gate = LinkPairingGate(code: "123456")
        XCTAssertNil(gate.approved(credential))
        XCTAssertNil(gate.release())
        XCTAssertEqual(gate.type("123"), .incomplete)
        XCTAssertEqual(gate.type("123456"), .matched)
        XCTAssertEqual(gate.release(), credential)
        XCTAssertNil(gate.release())
        // Digits first: the approval passes straight through.
        var early = LinkPairingGate(code: "123456")
        XCTAssertEqual(early.type("123456"), .matched)
        XCTAssertEqual(early.approved(credential), credential)
        // Wrong digits: the held approval is dropped and nothing is ever released.
        var wrong = LinkPairingGate(code: "123456")
        XCTAssertNil(wrong.approved(credential))
        XCTAssertEqual(wrong.type("123450"), .mismatch)
        XCTAssertNil(wrong.release())
    }
}

