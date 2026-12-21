import CryptoKit
import Foundation

// End-to-end encryption of prompts, replies, dispatches and answers between a
// paired computer and this phone (Navide 0.2.59 spec 0-2-59_56ea32, "mobile-e2e/v1").

/// This phone's E2E key: an X25519 key of its own (never the widget exchange key), one for every
/// pairing, with the time it was made (`encKeyAt`, which never changes for the same key).
struct PhoneE2EKey {
    let agreement: Curve25519.KeyAgreement.PrivateKey
    let createdAt: Int64

    init(createdAt: Int64) {
        agreement = Curve25519.KeyAgreement.PrivateKey()
        self.createdAt = createdAt
    }

    /// A given key, for tests and the shared vectors.
    init(raw: [UInt8], createdAt: Int64) throws {
        agreement = try .init(rawRepresentation: raw)
        self.createdAt = createdAt
    }

    /// The Keychain item: the 32-byte private key, then `createdAt` as 8 bytes big-endian.
    init?(stored: [UInt8]) {
        guard stored.count == 40, let key = try? Curve25519.KeyAgreement.PrivateKey(rawRepresentation: stored.prefix(32)) else { return nil }
        agreement = key
        createdAt = stored.suffix(8).reduce(Int64(0)) { ($0 << 8) | Int64($1) }
    }

    var stored: [UInt8] {
        Array(agreement.rawRepresentation) + (0..<8).reversed().map { UInt8(truncatingIfNeeded: createdAt >> (8 * $0)) }
    }

    var publicKeyBytes: [UInt8] { Array(agreement.publicKey.rawRepresentation) }
    /// `encKey` on the wire.
    var encKey: String { toBase64Url(publicKeyBytes) }
    var kid: String { e2eKid(publicKeyBytes) }
}

/// SHA-256 of the raw 32-byte key, first 8 bytes, base64url (11 characters).
func e2eKid(_ encKey: [UInt8]) -> String { toBase64Url(Array(sha256(encKey).prefix(8))) }

/// The bytes the phone signs, with this pairing's phone key, to register its E2E key (spec 1.1).
func phoneEncKeyMessage(deviceId: String, phoneId: String, encKey: String, encKeyAt: Int64) -> [UInt8] {
    utf8(["navide/mobile-e2e/v1/enc-key/phone", deviceId, phoneId, encKey, String(encKeyAt)].joined(separator: "\n"))
}

/// The fields every `mobile.hello` adds: the capability and the E2E key signed for this pairing.
func e2eHelloFields(key: PhoneE2EKey, deviceId: String, phoneId: String, sign: ([UInt8]) -> String) -> JSONObject {
    let message = phoneEncKeyMessage(deviceId: deviceId, phoneId: phoneId, encKey: key.encKey, encKeyAt: key.createdAt)
    return ["e2e": 1, "encKey": key.encKey, "encKeyAt": key.createdAt, "encKeySig": sign(message)]
}
