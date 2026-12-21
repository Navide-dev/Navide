import XCTest
@testable import Navide

/// Pairing with a computer that supports E2E (QR e2e=1): proof v2, digits v2 and approval v3 bind
/// this phone's E2E key, and the computer's key comes signed and is pinned at once.
final class PairingE2ETests: XCTestCase {
    private let deskSeed = sha256(utf8("pairing-e2e-tests desk " + String(1)))
    private var deskKey: String { toBase64Url(Ed25519.publicKey(seed: deskSeed)) }
    private let phoneKey = toBase64Url(Ed25519.publicKey(seed: sha256(utf8("pairing-e2e-tests phone " + String(1)))))
    private lazy var phoneEnc = try! PhoneE2EKey(raw: sha256(utf8("pairing-e2e-tests phone enc")), createdAt: 1_766_300_000_000)
    private lazy var deskEnc = try! PhoneE2EKey(raw: sha256(utf8("pairing-e2e-tests desk enc")), createdAt: 1_766_200_000_000)
    private var offer: PairOffer { PairOffer(desktopId: "desk-1", desktopKey: deskKey, desktopNonce: "desk-nonce", code: "ABCD-1234", e2e: true) }

    func testTheQRSaysWhetherTheComputerSupportsE2E() throws {
        let k = deskKey
        XCTAssertEqual(parseOffer("navide://pair?v=1&d=d&k=\(k)&n=n&c=c&e2e=1")?.e2e, true)
        XCTAssertEqual(parseOffer("navide://pair?v=1&d=d&k=\(k)&n=n&c=c")?.e2e, false)
        XCTAssertEqual(parseOffer("navide://pair?v=1&d=d&k=\(k)&n=n&c=c&e2e=0")?.e2e, false)
    }

    func testProofV2AndDigitsV2BindTheE2EKey() throws {
        let other = try PhoneE2EKey(raw: sha256(utf8("other")), createdAt: 1)
        let v2 = codeProofV2(code: "ABCD-1234", phoneKey: phoneKey, phoneNonce: "pn", encKey: phoneEnc.encKey)
        XCTAssertNotEqual(v2, codeProof(code: "ABCD-1234", phoneKey: phoneKey, phoneNonce: "pn"))
        XCTAssertNotEqual(v2, codeProofV2(code: "ABCD-1234", phoneKey: phoneKey, phoneNonce: "pn", encKey: other.encKey))
        let expected = toBase64Url(hmacSha256(key: utf8("ABCD-1234"), message: utf8("navide/mobile-proof/v2") + fromBase64Url(phoneKey)! + utf8("pn")
                                              + phoneEnc.publicKeyBytes + utf8("e2e=1")))
        XCTAssertEqual(v2, expected)

        let digits = pairingCodeV2(desktopKey: deskKey, phoneKey: phoneKey, encKey: phoneEnc.encKey, desktopNonce: "dn", phoneNonce: "pn")
        XCTAssertEqual(digits.count, 6)
        XCTAssertNotEqual(digits, pairingCodeV2(desktopKey: deskKey, phoneKey: phoneKey, encKey: other.encKey, desktopNonce: "dn", phoneNonce: "pn"))
        let d = sha256(utf8("navide/mobile-pair/v2") + fromBase64Url(deskKey)! + fromBase64Url(phoneKey)! + phoneEnc.publicKeyBytes + utf8("dn") + utf8("pn"))
        let n = (UInt32(d[0]) << 24) | (UInt32(d[1]) << 16) | (UInt32(d[2]) << 8) | UInt32(d[3])
        XCTAssertEqual(Int(digits), Int(n % 1_000_000))
        // v1 is unchanged for pairings without E2E.
        XCTAssertEqual(pairingCode(desktopKey: deskKey, phoneKey: phoneKey, desktopNonce: "dn", phoneNonce: "pn").count, 6)
    }

    private func approval(version: Int = 3, phoneEncKey: String? = nil, deskEncKey: String? = nil, expiresAt: Int64 = 2_000_000_000_000) -> JSONObject {
        let dKey = deskEncKey ?? deskEnc.encKey
        let message: [UInt8]
        switch version {
        case 2: message = approvalMessageV2(desktopId: "desk-1", phoneId: "phone-1", phoneKey: phoneKey, phoneNonce: "pn", expiresAt: expiresAt)
        default: message = approvalMessageV3(desktopId: "desk-1", phoneKey: phoneKey, phoneNonce: "pn", phoneId: "phone-1", expiresAt: expiresAt,
                                             phoneEncKey: phoneEncKey ?? phoneEnc.encKey, phoneEncKeyAt: phoneEnc.createdAt,
                                             desktopEncKey: dKey, desktopEncKeyAt: deskEnc.createdAt)
        }
        return ["type": "mobile.pair.approved", "signature": toBase64Url(Ed25519.sign(seed: deskSeed, message: message)), "token": "fake-" + "token",
                "phoneId": "phone-1", "signatureVersion": version, "expiresAt": expiresAt, "desktopEncKey": dKey, "desktopEncKeyAt": deskEnc.createdAt]
    }

    func testApprovalV3PinsTheComputerAtOnce() throws {
        let c = try XCTUnwrap(acceptApproval(offer: offer, phoneKey: phoneKey, phoneNonce: "pn", frame: approval(), now: 1_766_300_000_000, e2eKey: phoneEnc))
        let d = try XCTUnwrap(c.desktops.first)
        XCTAssertTrue(d.isE2EPinned)
        XCTAssertEqual(d.desktopEncKey, deskEnc.encKey)
        XCTAssertEqual(d.desktopEncKeyAt, deskEnc.createdAt)
        XCTAssertEqual(String(decoding: approvalMessageV3(desktopId: "a", phoneKey: "b", phoneNonce: "c", phoneId: "d", expiresAt: 5, phoneEncKey: "e",
                                                         phoneEncKeyAt: 6, desktopEncKey: "f", desktopEncKeyAt: 7), as: UTF8.self),
                       "navide/mobile-approval/v3\na\nb\nc\nd\n5\ne\n6\nf\n7")
    }

    func testAnE2EOfferRefusesAnythingButAGoodV3() throws {
        let other = try PhoneE2EKey(raw: sha256(utf8("other")), createdAt: 1)
        let now: Int64 = 1_766_300_000_000
        // v2 (or v1) after e2e=1: stop.
        XCTAssertNil(acceptApproval(offer: offer, phoneKey: phoneKey, phoneNonce: "pn", frame: approval(version: 2), now: now, e2eKey: phoneEnc))
        var v1 = approval(version: 2); v1["signatureVersion"] = nil
        XCTAssertNil(acceptApproval(offer: offer, phoneKey: phoneKey, phoneNonce: "pn", frame: v1, now: now, e2eKey: phoneEnc))
        // Signed over another phone E2E key, expired, a small-order computer key, or the key changed after signing.
        XCTAssertNil(acceptApproval(offer: offer, phoneKey: phoneKey, phoneNonce: "pn", frame: approval(phoneEncKey: other.encKey), now: now, e2eKey: phoneEnc))
        XCTAssertNil(acceptApproval(offer: offer, phoneKey: phoneKey, phoneNonce: "pn", frame: approval(expiresAt: now), now: now, e2eKey: phoneEnc))
        XCTAssertNil(acceptApproval(offer: offer, phoneKey: phoneKey, phoneNonce: "pn", frame: approval(deskEncKey: toBase64Url([UInt8](repeating: 0, count: 32))), now: now, e2eKey: phoneEnc))
        var swapped = approval(); swapped["desktopEncKey"] = other.encKey
        XCTAssertNil(acceptApproval(offer: offer, phoneKey: phoneKey, phoneNonce: "pn", frame: swapped, now: now, e2eKey: phoneEnc))
        XCTAssertNil(acceptApproval(offer: offer, phoneKey: phoneKey, phoneNonce: "pn", frame: approval(), now: now, e2eKey: nil))
        // v3 is not taken for an offer without e2e=1 (the phone sent no E2E key).
        var plainOffer = offer; plainOffer.e2e = false
        XCTAssertNil(acceptApproval(offer: plainOffer, phoneKey: phoneKey, phoneNonce: "pn", frame: approval(), now: now, e2eKey: phoneEnc))
        // And v2 still works there, unpinned.
        let c = try XCTUnwrap(acceptApproval(offer: plainOffer, phoneKey: phoneKey, phoneNonce: "pn", frame: approval(version: 2), now: now))
        XCTAssertFalse(try XCTUnwrap(c.desktops.first).isE2EPinned)
    }
}
