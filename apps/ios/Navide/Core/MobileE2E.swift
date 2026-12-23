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

// MARK: - Strict formats (spec 1.5)

private let b64uAlphabet = Set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")

/// Canonical unpadded base64url only: no "=", no other alphabet, no extra bits (decoding and
/// encoding again gives the same text), and exactly `count` bytes when given.
func strictBase64Url(_ text: String, count: Int? = nil) -> [UInt8]? {
    guard text.allSatisfy({ b64uAlphabet.contains($0) }), text.count % 4 != 1, let bytes = fromBase64Url(text),
          toBase64Url(bytes) == text else { return nil }
    if let count, bytes.count != count { return nil }
    return bytes
}

/// libsodium's small-order blocklist for X25519 points (the top bit ignored, as libsodium does).
private let smallOrderPoints: [[UInt8]] = [
    [UInt8](repeating: 0, count: 32),
    [1] + [UInt8](repeating: 0, count: 31),
    [0xe0, 0xeb, 0x7a, 0x7c, 0x3b, 0x41, 0xb8, 0xae, 0x16, 0x56, 0xe3, 0xfa, 0xf1, 0x9f, 0xc4, 0x6a,
     0xda, 0x09, 0x8d, 0xeb, 0x9c, 0x32, 0xb1, 0xfd, 0x86, 0x62, 0x05, 0x16, 0x5f, 0x49, 0xb8, 0x00],
    [0x5f, 0x9c, 0x95, 0xbc, 0xa3, 0x50, 0x8c, 0x24, 0xb1, 0xd0, 0xb1, 0x55, 0x9c, 0x83, 0xef, 0x5b,
     0x04, 0x44, 0x5c, 0xc4, 0x58, 0x1c, 0x8e, 0x86, 0xd8, 0x22, 0x4e, 0xdd, 0xd0, 0x9f, 0x11, 0x57],
    [0xec] + [UInt8](repeating: 0xff, count: 30) + [0x7f],
    [0xed] + [UInt8](repeating: 0xff, count: 30) + [0x7f],
    [0xee] + [UInt8](repeating: 0xff, count: 30) + [0x7f],
]

func isSmallOrderX25519(_ p: [UInt8]) -> Bool {
    guard p.count == 32 else { return true }
    return smallOrderPoints.contains { b in
        var diff: UInt8 = 0
        for i in 0..<31 { diff |= p[i] ^ b[i] }
        diff |= (p[31] & 0x7f) ^ b[31]
        return diff == 0
    }
}

/// A public encKey fit to seal to: canonical 43 characters, 32 bytes, not a small-order point.
func validEncKey(_ text: String) -> [UInt8]? {
    guard text.count == 43, let raw = strictBase64Url(text, count: 32), !isSmallOrderX25519(raw) else { return nil }
    return raw
}

/// The group order L of Ed25519, little-endian.
private let ed25519L: [UInt8] = [0xed, 0xd3, 0xf5, 0x5c, 0x1a, 0x63, 0x12, 0x58, 0xd6, 0x9c, 0xf7, 0xa2, 0xde, 0xf9, 0xde, 0x14,
                                 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0x10]

/// S < L (the second half of the signature, little-endian).
private func canonicalS(_ sig: [UInt8]) -> Bool {
    for i in stride(from: 31, through: 0, by: -1) {
        let s = sig[32 + i]
        if s != ed25519L[i] { return s < ed25519L[i] }
    }
    return false
}

/// Strict Ed25519 verification: canonical base64url key (43) and signature (86), S < L, then verify.
func strictVerify(publicKey: String, message: [UInt8], signature: String) -> Bool {
    guard publicKey.count == 43, signature.count == 86, let key = strictBase64Url(publicKey, count: 32),
          let sig = strictBase64Url(signature, count: 64), canonicalS(sig) else { return false }
    return Ed25519.verify(publicKey: key, message: message, signature: sig)
}

// MARK: - Key registration and pinning (spec 1.2, 1.4)

/// The bytes a computer signs (its pairing key) to publish its encKey.
func desktopEncKeyMessage(deviceId: String, encKey: String, encKeyAt: Int64) -> [UInt8] {
    utf8(["navide/mobile-e2e/v1/enc-key/desktop", deviceId, encKey, String(encKeyAt)].joined(separator: "\n"))
}

/// A computer's published encKey as a roster entry or an approval carries it.
struct DesktopEncKey: Equatable {
    let encKey: String
    let encKeyAt: Int64
    var sig: String = ""
}

/// The largest integer every end reads exactly (2^53 - 1).
let maxSafeInteger: Int64 = 9_007_199_254_740_991

/// What to do with an encKey offered for a key already held (spec 1.4 "encKeyAt").
enum EncKeyUpdate: Equatable { case unchanged, accept, reject }

func encKeyUpdate(held: (encKey: String, at: Int64)?, offered encKey: String, at: Int64) -> EncKeyUpdate {
    guard at > 0, at <= maxSafeInteger, validEncKey(encKey) != nil else { return .reject }
    guard let held else { return .accept }
    if held.encKey == encKey { return held.at == at ? .unchanged : .reject }
    return at > held.at ? .accept : .reject
}

/// A computer's encKey from the roster, checked with the key pinned at pairing (`signingKey`).
/// `.accept` means store it and pin the computer; `.reject` keeps what is held.
func checkDesktopEncKey(_ offered: DesktopEncKey, deviceId: String, signingKey: String, held: (encKey: String, at: Int64)?) -> EncKeyUpdate {
    guard strictVerify(publicKey: signingKey, message: desktopEncKeyMessage(deviceId: deviceId, encKey: offered.encKey, encKeyAt: offered.encKeyAt),
                       signature: offered.sig) else { return .reject }
    return encKeyUpdate(held: held, offered: offered.encKey, at: offered.encKeyAt)
}

/// `e2e: {v:1, encKey, encKeyAt, sig}` of a roster entry; nil when absent or not v1.
func parseDesktopEncKey(_ raw: Any?) -> DesktopEncKey? {
    guard let o = raw as? JSONObject, millis(o["v"]) == 1, let encKey = str(o["encKey"]), let at = millis(o["encKeyAt"]),
          let sig = str(o["sig"]) else { return nil }
    return DesktopEncKey(encKey: encKey, encKeyAt: at, sig: sig)
}

// MARK: - Boxes (spec 2)

enum E2EDirection: String { case d2p, p2d }

enum E2EKind: String {
    case prompt, reply, dispatch, answer

    /// prompt and reply go computer to phone, dispatch and answer phone to computer.
    var direction: E2EDirection { self == .prompt || self == .reply ? .d2p : .p2d }
}

/// What the AAD binds (spec 2.3), each value taken from where the receiver keeps it.
struct E2EContext: Equatable {
    var kind: E2EKind
    var deviceId: String
    var phoneId: String
    /// promptId (prompt, answer), replyId (reply) or msgKey (dispatch).
    var messageId: String
    var workspace: String
    var paneName: String
    /// at (prompt, reply) or sentAt (dispatch, answer), epoch milliseconds.
    var at: Int64
    /// The receiver's kid.
    var kid: String
    /// The prompt kind (prompt), mode (dispatch), inReplyTo (reply) or "" (answer).
    var extra: String
}

func e2eInfo(_ direction: E2EDirection, _ kind: E2EKind) -> [UInt8] {
    utf8("navide/mobile-e2e/v1/key/" + direction.rawValue + "\n" + kind.rawValue)
}

/// The raw AAD values hold no newline (they would shift the lines), and the time is a positive safe integer.
func e2eContextWellFormed(_ c: E2EContext) -> Bool {
    ![c.deviceId, c.phoneId, c.messageId, c.extra].contains { $0.unicodeScalars.contains("\n") } && c.at > 0 && c.at <= maxSafeInteger
}

/// The ten AAD lines joined by "\n", no newline at the end.
func e2eAAD(_ c: E2EContext, direction: E2EDirection? = nil) -> String {
    [
        "navide/mobile-e2e/v1/aad/" + (direction ?? c.kind.direction).rawValue,
        c.kind.rawValue,
        c.deviceId,
        c.phoneId,
        c.messageId,
        sha256hex(c.workspace),
        sha256hex(c.paneName),
        String(c.at),
        c.kid,
        c.extra,
    ].joined(separator: "\n")
}

/// What the sender signs: the domain, the AAD, epk, nonce and the hash of the raw ct bytes.
func e2eSignedMessage(_ direction: E2EDirection, aad: String, epk: String, nonce: String, ct: String) -> [UInt8] {
    utf8(["navide/mobile-e2e/v1/sig/" + direction.rawValue, aad, epk, nonce, hex(sha256(fromBase64Url(ct) ?? []))].joined(separator: "\n"))
}

/// The `e2e` object of a frame. `sig` only on computer-to-phone boxes.
struct E2EBox: Equatable {
    var v: Int64 = 1
    var kid: String
    var epk: String
    var nonce: String
    var ct: String
    var sig: String?

    init(kid: String, epk: String, nonce: String, ct: String, sig: String? = nil) {
        self.kid = kid
        self.epk = epk
        self.nonce = nonce
        self.ct = ct
        self.sig = sig
    }

    init?(json: Any?) {
        guard let o = json as? JSONObject, let v = millis(o["v"]), let kid = str(o["kid"]), let epk = str(o["epk"]),
              let nonce = str(o["nonce"]), let ct = str(o["ct"]) else { return nil }
        self.v = v
        self.kid = kid
        self.epk = epk
        self.nonce = nonce
        self.ct = ct
        sig = str(o["sig"])
    }

    var json: JSONObject {
        var o: JSONObject = ["v": v, "kid": kid, "epk": epk, "nonce": nonce, "ct": ct]
        if let sig { o["sig"] = sig }
        return o
    }
}

/// The reasons of spec 2.7 (and the sender's own too_large).
enum E2EFailure: String, Error {
    case badSignature = "bad_signature"
    case staleKey = "e2e_stale_key"
    case openFailed = "e2e_open_failed"
    case tooLarge = "too_large"
    case plaintextDowngrade = "plaintext_downgrade"
    case replay
    case stale
}

/// The inner limits the sender checks before sealing (spec 5.1).
func e2eInnerLimit(_ kind: E2EKind) -> Int {
    switch kind {
    case .prompt: return 24_576
    case .reply, .dispatch: return 65_792
    case .answer: return 9_216
    }
}

/// Every value made on the way, for the shared vectors.
struct E2ESealed {
    var box: E2EBox
    var aad: String
    var info: [UInt8]
    var salt: [UInt8]
    var shared: [UInt8]
    var key: [UInt8]
    /// What the sender signs (`e2eSignedMessage`).
    var signedMessage: [UInt8]
}

/// Seals `inner` to `recipientEncKey` for `context` (whose `kid` is the recipient's). `ephemeral` and
/// `nonce` are only given by the vectors; otherwise both are fresh. The signature is left to the caller.
func e2eSeal(_ inner: [UInt8], to recipientEncKey: String, context: E2EContext, direction: E2EDirection? = nil, info: [UInt8]? = nil,
             ephemeral: [UInt8]? = nil, nonce: [UInt8]? = nil) throws -> E2ESealed {
    guard e2eContextWellFormed(context) else { throw E2EFailure.badSignature }
    guard inner.count <= e2eInnerLimit(context.kind) else { throw E2EFailure.tooLarge }
    guard let recipient = validEncKey(recipientEncKey), let peer = try? Curve25519.KeyAgreement.PublicKey(rawRepresentation: recipient),
          let eph = try? (ephemeral.map { try Curve25519.KeyAgreement.PrivateKey(rawRepresentation: $0) } ?? Curve25519.KeyAgreement.PrivateKey()),
          let secret = try? eph.sharedSecretFromKeyAgreement(with: peer) else { throw E2EFailure.openFailed }
    let shared = secret.withUnsafeBytes { Array($0) }
    guard shared.contains(where: { $0 != 0 }) else { throw E2EFailure.openFailed }
    let dir = direction ?? context.kind.direction
    let epk = Array(eph.publicKey.rawRepresentation)
    let info = info ?? e2eInfo(dir, context.kind)
    let salt = epk + recipient
    let key = secret.hkdfDerivedSymmetricKey(using: SHA256.self, salt: salt, sharedInfo: info, outputByteCount: 32)
    let aad = e2eAAD(context, direction: dir)
    guard let gcmNonce = try? AES.GCM.Nonce(data: nonce ?? randomBytes(12)),
          let sealed = try? AES.GCM.seal(Data(inner), using: key, nonce: gcmNonce, authenticating: Data(utf8(aad))) else { throw E2EFailure.openFailed }
    let e = toBase64Url(epk), n = toBase64Url(Array(gcmNonce)), ct = toBase64Url(Array(sealed.ciphertext + sealed.tag))
    return E2ESealed(box: E2EBox(kid: context.kid, epk: e, nonce: n, ct: ct), aad: aad, info: info, salt: salt, shared: shared,
                     key: key.withUnsafeBytes { Array($0) }, signedMessage: e2eSignedMessage(dir, aad: aad, epk: e, nonce: n, ct: ct))
}

/// The format checks of spec 1.5 on a box; anything off is bad_signature.
func e2eBoxWellFormed(_ box: E2EBox, needsSig: Bool) -> Bool {
    guard box.v == 1, box.kid.count == 11, strictBase64Url(box.kid, count: 8) != nil,
          box.epk.count == 43, strictBase64Url(box.epk, count: 32) != nil,
          box.nonce.count == 16, strictBase64Url(box.nonce, count: 12) != nil,
          let ct = strictBase64Url(box.ct), ct.count >= 18 else { return false }
    if needsSig { return box.sig.map { $0.count == 86 && strictBase64Url($0, count: 64) != nil } ?? false }
    return true
}

/// Opens a box sent to `key`, in the receiver's order: format, kid, strict signature (by `signerKey`
/// over the AAD rebuilt from `context`), then the box. `signature` is e2e.sig (d2p) or the frame's
/// top-level sig (p2d). The inner must be a JSON object. `context.kid` is set from the matched key.
func e2eOpen(_ box: E2EBox, context: E2EContext, keys: [PhoneE2EKey], signerKey: String, signature: String?) -> Result<JSONObject, E2EFailure> {
    let dir = context.kind.direction
    guard e2eBoxWellFormed(box, needsSig: false), let signature, signature.count == 86, strictBase64Url(signature, count: 64) != nil,
          e2eContextWellFormed(context) else { return .failure(.badSignature) }
    guard let key = keys.first(where: { $0.kid == box.kid }) else { return .failure(.staleKey) }
    var ctx = context
    ctx.kid = key.kid
    let aad = e2eAAD(ctx)
    guard strictVerify(publicKey: signerKey, message: e2eSignedMessage(dir, aad: aad, epk: box.epk, nonce: box.nonce, ct: box.ct), signature: signature) else {
        return .failure(.badSignature)
    }
    guard let epk = strictBase64Url(box.epk, count: 32), let nonce = strictBase64Url(box.nonce, count: 12), let ct = strictBase64Url(box.ct),
          !isSmallOrderX25519(epk), let peer = try? Curve25519.KeyAgreement.PublicKey(rawRepresentation: epk),
          let secret = try? key.agreement.sharedSecretFromKeyAgreement(with: peer),
          secret.withUnsafeBytes({ $0.contains { $0 != 0 } }) else { return .failure(.openFailed) }
    let symmetric = secret.hkdfDerivedSymmetricKey(using: SHA256.self, salt: epk + key.publicKeyBytes, sharedInfo: e2eInfo(dir, ctx.kind), outputByteCount: 32)
    guard let gcmNonce = try? AES.GCM.Nonce(data: nonce),
          let sealed = try? AES.GCM.SealedBox(nonce: gcmNonce, ciphertext: ct.dropLast(16), tag: ct.suffix(16)),
          let plain = try? AES.GCM.open(sealed, using: symmetric, authenticating: Data(utf8(aad))),
          let inner = (try? JSONSerialization.jsonObject(with: plain)) as? JSONObject else { return .failure(.openFailed) }
    return .success(inner)
}
