import CryptoKit
import Foundation
import Security

/// Unpadded base64url, the encoding of every key, nonce and signature on the wire.
func toBase64Url(_ bytes: [UInt8]) -> String {
    Data(bytes).base64EncodedString()
        .replacingOccurrences(of: "+", with: "-")
        .replacingOccurrences(of: "/", with: "_")
        .replacingOccurrences(of: "=", with: "")
}

/// Accepts base64url or standard base64, padded or not (like the TypeScript client).
func fromBase64Url(_ text: String) -> [UInt8]? {
    var b64 = text.replacingOccurrences(of: "-", with: "+").replacingOccurrences(of: "_", with: "/")
    while b64.hasSuffix("=") { b64.removeLast() }
    b64 += String(repeating: "=", count: (4 - b64.count % 4) % 4)
    guard let data = Data(base64Encoded: b64) else { return nil }
    return [UInt8](data)
}

func utf8(_ text: String) -> [UInt8] { Array(text.utf8) }

func hex(_ bytes: [UInt8]) -> String { bytes.map { String(format: "%02x", $0) }.joined() }

func sha256(_ bytes: [UInt8]) -> [UInt8] { Array(SHA256.hash(data: bytes)) }

func sha512(_ bytes: [UInt8]) -> [UInt8] { Array(SHA512.hash(data: bytes)) }

/// Lowercase hex SHA-256 of the UTF-8 bytes of `text`.
func sha256hex(_ text: String) -> String { hex(sha256(utf8(text))) }

func hmacSha256(key: [UInt8], message: [UInt8]) -> [UInt8] {
    Array(HMAC<SHA256>.authenticationCode(for: message, using: SymmetricKey(data: key)))
}

func randomBytes(_ count: Int) -> [UInt8] {
    var out = [UInt8](repeating: 0, count: count)
    let status = SecRandomCopyBytes(kSecRandomDefault, count, &out)
    precondition(status == errSecSuccess, "no secure random source")
    return out
}

/// 16 random bytes, base64url: pairing nonces, message keys, prompt ids in the demo.
func newNonce() -> String { toBase64Url(randomBytes(16)) }

/// Milliseconds since the epoch, the time unit of every wire field.
func nowMillis() -> Int64 { Int64((Date().timeIntervalSince1970 * 1000).rounded(.down)) }
