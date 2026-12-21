import CryptoKit
import Foundation

/// A share link sealed to this phone: the link holds the key that opens the
/// share, so it never crosses the relay in the clear (protocol.md "Creating a
/// share link").
struct SealedLink: Equatable {
    let epk: String
    let nonce: String
    let ct: String
    /// The computer's signature over the box (its pairing key): the relay cannot swap in its own.
    var sig = ""

    init?(json: Any?) {
        guard let o = json as? JSONObject, let epk = str(o["epk"]), let nonce = str(o["nonce"]), let ct = str(o["ct"]) else { return nil }
        self.epk = epk
        self.nonce = nonce
        self.ct = ct
        sig = str(o["sig"]) ?? ""
    }

    init(epk: String, nonce: String, ct: String, sig: String = "") {
        self.epk = epk
        self.nonce = nonce
        self.ct = ct
        self.sig = sig
    }
}

/// What the computer signs for a sealed link; `ct` is hashed as raw bytes.
func shareSealedMessage(deviceId: String, phoneId: String, reqId: String, replyKey: String, epk: String, nonce: String, ct: String) -> [UInt8] {
    utf8(["navide/mobile-share-sealed/v1", deviceId, phoneId, reqId, replyKey, epk, nonce,
          hex(sha256(fromBase64Url(ct) ?? []))].joined(separator: "\n"))
}

/// Only a link of the computer's share service is shown: https, host share.navide.dev, path /s/….
func isShareLink(_ text: String) -> Bool {
    guard let u = URLComponents(string: text) else { return false }
    return u.scheme == "https" && u.host == "share.navide.dev" && u.port == nil && u.user == nil && u.password == nil && u.path.hasPrefix("/s/")
}

/// The HKDF info and AES-GCM additional data for one request.
func shareUrlInfo(reqId: String, phoneId: String, deviceId: String) -> [UInt8] {
    utf8("navide/mobile-share-url/v1\n" + reqId + "\n" + phoneId + "\n" + deviceId)
}

/// The one-time key pair the phone makes for one create request. Kept in
/// memory only, until the result arrives or the card expires.
struct ShareReplyKey {
    private let agreement: Curve25519.KeyAgreement.PrivateKey

    init() { agreement = Curve25519.KeyAgreement.PrivateKey() }
    /// A given key, for the shared test vectors.
    init(raw: [UInt8]) throws { agreement = try .init(rawRepresentation: raw) }

    /// What goes in argsJson as replyKey.
    var publicKey: String { toBase64Url(Array(agreement.publicKey.rawRepresentation)) }

    /// The link, or nil unless the paired computer (`signingKey`, pinned at pairing) signed the box
    /// for this request, it opens with this key, and it is a share link.
    func open(_ sealed: SealedLink, reqId: String, phoneId: String, deviceId: String, signingKey: String) -> String? {
        let signed = shareSealedMessage(deviceId: deviceId, phoneId: phoneId, reqId: reqId, replyKey: publicKey,
                                        epk: sealed.epk, nonce: sealed.nonce, ct: sealed.ct)
        guard verifySignature(publicKey: signingKey, message: signed, signature: sealed.sig),
              let url = decrypt(sealed, reqId: reqId, phoneId: phoneId, deviceId: deviceId), isShareLink(url) else { return nil }
        return url
    }

    /// The box opened, without the signature or link checks (those are in open).
    func decrypt(_ sealed: SealedLink, reqId: String, phoneId: String, deviceId: String) -> String? {
        guard let epk = fromBase64Url(sealed.epk), let nonce = fromBase64Url(sealed.nonce), let ct = fromBase64Url(sealed.ct),
              ct.count >= 16, let replyKey = fromBase64Url(publicKey),
              let peer = try? Curve25519.KeyAgreement.PublicKey(rawRepresentation: epk),
              let shared = try? agreement.sharedSecretFromKeyAgreement(with: peer),
              let gcmNonce = try? AES.GCM.Nonce(data: nonce) else { return nil }
        let info = shareUrlInfo(reqId: reqId, phoneId: phoneId, deviceId: deviceId)
        let key = shared.hkdfDerivedSymmetricKey(using: SHA256.self, salt: epk + replyKey, sharedInfo: info, outputByteCount: 32)
        // ct is the ciphertext followed by the 16-byte tag, as WebCrypto writes it.
        guard let box = try? AES.GCM.SealedBox(nonce: gcmNonce, ciphertext: ct.dropLast(16), tag: ct.suffix(16)),
              let plain = try? AES.GCM.open(box, using: key, authenticating: info) else { return nil }
        return String(data: plain, encoding: .utf8)
    }
}

/// What the computer does, for the demo computer and tests: seal `url` to `replyKey` and sign it.
func sealShareLink(_ url: String, replyKey: String, reqId: String, phoneId: String, deviceId: String, signingSeed: [UInt8]) -> SealedLink? {
    guard let reply = fromBase64Url(replyKey), let peer = try? Curve25519.KeyAgreement.PublicKey(rawRepresentation: reply) else { return nil }
    let eph = Curve25519.KeyAgreement.PrivateKey()
    let epk = Array(eph.publicKey.rawRepresentation)
    guard let shared = try? eph.sharedSecretFromKeyAgreement(with: peer) else { return nil }
    let info = shareUrlInfo(reqId: reqId, phoneId: phoneId, deviceId: deviceId)
    let key = shared.hkdfDerivedSymmetricKey(using: SHA256.self, salt: epk + reply, sharedInfo: info, outputByteCount: 32)
    guard let box = try? AES.GCM.seal(Data(url.utf8), using: key, authenticating: info) else { return nil }
    let e = toBase64Url(epk), n = toBase64Url(Array(box.nonce)), c = toBase64Url(Array(box.ciphertext + box.tag))
    let sig = Ed25519.sign(seed: signingSeed, message: shareSealedMessage(deviceId: deviceId, phoneId: phoneId, reqId: reqId, replyKey: replyKey, epk: e, nonce: n, ct: c))
    return SealedLink(epk: e, nonce: n, ct: c, sig: toBase64Url(sig))
}
