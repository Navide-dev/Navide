import CryptoKit
import Foundation

/// A share link sealed to this phone: the link holds the key that opens the
/// share, so it never crosses the relay in the clear (protocol.md "Creating a
/// share link").
struct SealedLink: Equatable {
    let epk: String
    let nonce: String
    let ct: String

    init?(json: Any?) {
        guard let o = json as? JSONObject, let epk = str(o["epk"]), let nonce = str(o["nonce"]), let ct = str(o["ct"]) else { return nil }
        self.epk = epk
        self.nonce = nonce
        self.ct = ct
    }

    init(epk: String, nonce: String, ct: String) {
        self.epk = epk
        self.nonce = nonce
        self.ct = ct
    }
}

/// The HKDF info and AES-GCM additional data for one request.
func shareUrlInfo(reqId: String, phoneId: String, deviceId: String) -> [UInt8] {
    utf8("navide/mobile-share-url/v1\n" + reqId + "\n" + phoneId + "\n" + deviceId)
}

/// The one-time key pair the phone makes for one create request. Kept in
/// memory only, until the result arrives or the card expires.
struct ShareReplyKey {
    private let agreement = Curve25519.KeyAgreement.PrivateKey()

    /// What goes in argsJson as replyKey.
    var publicKey: String { toBase64Url(Array(agreement.publicKey.rawRepresentation)) }

    /// The link, or nil when the sealed box was not made for this key and request.
    func open(_ sealed: SealedLink, reqId: String, phoneId: String, deviceId: String) -> String? {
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

/// What the computer does, for the demo computer and tests: seal `url` to `replyKey`.
func sealShareLink(_ url: String, replyKey: String, reqId: String, phoneId: String, deviceId: String) -> SealedLink? {
    guard let reply = fromBase64Url(replyKey), let peer = try? Curve25519.KeyAgreement.PublicKey(rawRepresentation: reply) else { return nil }
    let eph = Curve25519.KeyAgreement.PrivateKey()
    let epk = Array(eph.publicKey.rawRepresentation)
    guard let shared = try? eph.sharedSecretFromKeyAgreement(with: peer) else { return nil }
    let info = shareUrlInfo(reqId: reqId, phoneId: phoneId, deviceId: deviceId)
    let key = shared.hkdfDerivedSymmetricKey(using: SHA256.self, salt: epk + reply, sharedInfo: info, outputByteCount: 32)
    guard let box = try? AES.GCM.seal(Data(url.utf8), using: key, authenticating: info) else { return nil }
    return SealedLink(epk: toBase64Url(epk), nonce: toBase64Url(Array(box.nonce)), ct: toBase64Url(Array(box.ciphertext + box.tag)))
}
