import CryptoKit
import XCTest
@testable import Navide

/// The hand-ported RFC 8032 signer checked against CryptoKit: same public key
/// for the same seed, and every signature it makes verifies with CryptoKit.
final class Ed25519Tests: XCTestCase {
    func testPublicKeyMatchesCryptoKit() throws {
        for _ in 0..<32 {
            let seed = randomBytes(32)
            let ours = Ed25519.publicKey(seed: seed)
            let theirs = try Curve25519.Signing.PrivateKey(rawRepresentation: seed).publicKey.rawRepresentation
            XCTAssertEqual(ours, [UInt8](theirs))
        }
    }

    func testCryptoKitVerifiesOurSignatures() throws {
        for n in 0..<64 {
            let seed = randomBytes(32)
            let message = randomBytes(n * 7)
            let signature = Ed25519.sign(seed: seed, message: message)
            let key = try Curve25519.Signing.PrivateKey(rawRepresentation: seed).publicKey
            XCTAssertTrue(key.isValidSignature(signature, for: message), "message length \(message.count)")
            // A changed message or signature does not verify.
            XCTAssertFalse(key.isValidSignature(signature, for: message + [1]))
            var bad = signature
            bad[0] ^= 1
            XCTAssertFalse(key.isValidSignature(bad, for: message))
        }
    }

    func testCryptoKitVerifiesTheProtocolSignatures() throws {
        // Fake fixed seed, as in the TypeScript vectors.
        let seed: [UInt8] = (0..<32).map { UInt8(0xa0 + $0) }
        let key = try Curve25519.Signing.PrivateKey(rawRepresentation: seed).publicKey
        let phone = PhoneKeys(secretKey: seed)
        let dispatch = dispatchMessage(DispatchFields(msgKey: "k1", phoneId: "p1", deviceId: "d1", workspace: "w", paneName: "Docs 中", mode: .interrupt, sentAt: 1_700_000_000_123, text: "修 bug ✓"))
        let answer = answerMessage(AnswerFields(promptId: "q1", phoneId: "p1", deviceId: "d1", sentAt: 5, answer: .options(["1"], text: "more"), digest: "g"))
        for m in [dispatch, answer] {
            XCTAssertTrue(key.isValidSignature(fromBase64Url(phone.sign(m))!, for: m))
        }
    }

    func testWipeZeroesBuffers() {
        var bytes: [UInt8] = [1, 2, 3, 4]
        wipe(&bytes)
        XCTAssertEqual(bytes, [0, 0, 0, 0])
        var values: [Int64] = [5, -6]
        wipe(&values)
        XCTAssertEqual(values, [0, 0])
    }
}
