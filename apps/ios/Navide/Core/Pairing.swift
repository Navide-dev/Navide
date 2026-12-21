import Foundation

/// What the desktop's "Mobile App" page puts in its QR code. It carries no
/// account credential: a one-time code that expires within minutes, the
/// desktop's id, its public signing key and a nonce. The key arrives out of
/// band (the camera), so the relay cannot substitute it.
struct PairOffer: Equatable, CustomStringConvertible {
    let desktopId: String
    let desktopKey: String
    let desktopNonce: String
    let code: String
    /// The computer's name, for showing only (cleaned); not part of any check.
    var desktopName: String? = nil
    /// `e2e=1`: the computer supports mobile-e2e/v1. The QR comes through the camera, so the relay
    /// cannot strip it; the pairing then needs proof v2, digits v2 and approval v3.
    var e2e = false

    var description: String { "PairOffer(desktopId=\(desktopId))" }

    /// What the phone shows for the computer: its name, or its id when it has none.
    var displayName: String { desktopName ?? desktopId }
}

/// The query parameter carrying the computer's name.
let offerNameParam = "name"
/// The most code points (Unicode scalars) of a computer's name the phone shows.
let maxDesktopNameLength = 64

/// A name fit to show, in the protocol's order (both apps cut the same):
/// every whitespace character becomes a space, other control and format
/// characters (Cc, Cf: bidi overrides and marks included) are dropped, space
/// runs become one, the ends are trimmed, it is cut to 64 code points and the
/// end trimmed again. Nil when nothing is left.
func cleanDesktopName(_ raw: String?) -> String? {
    guard let raw else { return nil }
    var kept = String.UnicodeScalarView()
    for s in raw.unicodeScalars {
        if s.properties.isWhitespace {
            kept.append(" ")
        } else if s.properties.generalCategory != .control && s.properties.generalCategory != .format {
            kept.append(s)
        }
    }
    let words = String(kept).split(separator: " ", omittingEmptySubsequences: true).joined(separator: " ")
    var cut = String.UnicodeScalarView()
    cut.append(contentsOf: words.unicodeScalars.prefix(maxDesktopNameLength))
    var name = String(cut)
    while name.last == " " { name.removeLast() }
    return name.isEmpty ? nil : name
}

private let offerPrefix = "navide://pair?"

/// Form decoding like URLSearchParams: `+` is a space, then percent escapes. Nil on a broken escape.
private func formDecode(_ s: String) -> String? {
    s.replacingOccurrences(of: "+", with: " ").removingPercentEncoding
}

/// Query string parsing with URLSearchParams semantics: first value wins.
private func query(_ text: String) -> [String: String]? {
    var out: [String: String] = [:]
    for part in text.split(separator: "&", omittingEmptySubsequences: true) {
        let s = String(part)
        let k: String, v: String
        if let eq = s.firstIndex(of: "=") {
            k = String(s[..<eq])
            v = String(s[s.index(after: eq)...])
        } else {
            k = s
            v = ""
        }
        guard let name = formDecode(k), let value = formDecode(v) else { return nil }
        if out[name] == nil { out[name] = value }
    }
    return out
}

func parseOffer(_ text: String) -> PairOffer? {
    guard text.hasPrefix(offerPrefix), let q = query(String(text.dropFirst(offerPrefix.count))) else { return nil }
    guard q["v"] == "1" else { return nil }
    let desktopId = q["d"] ?? "", desktopKey = q["k"] ?? "", desktopNonce = q["n"] ?? "", code = q["c"] ?? ""
    if desktopId.isEmpty || code.isEmpty || desktopNonce.isEmpty { return nil }
    guard let key = fromBase64Url(desktopKey), key.count == 32 else { return nil }
    return PairOffer(desktopId: desktopId, desktopKey: desktopKey, desktopNonce: desktopNonce, code: code, desktopName: cleanDesktopName(q[offerNameParam]),
                     e2e: q["e2e"] == "1")
}

private let sasDomain = "navide/mobile-pair/v1"
private let proofDomain = "navide/mobile-proof/v1"

/// What the phone sends instead of the pairing code itself.
func codeHash(_ code: String) -> String { hex(sha256(utf8(code))) }

/// Proves this phone read the QR code, for this phone's key and nonce, without
/// sending the code: the desktop recomputes it from the code it made.
func codeProof(code: String, phoneKey: String, phoneNonce: String) -> String {
    toBase64Url(hmacSha256(key: utf8(code), message: utf8(proofDomain) + (fromBase64Url(phoneKey) ?? []) + utf8(phoneNonce)))
}

/// Proof v2 (an `e2e=1` offer): also binds this phone's E2E key and the capability, so a relay that
/// strips them or swaps the key makes the computer's own proof differ (bad_proof).
func codeProofV2(code: String, phoneKey: String, phoneNonce: String, encKey: String) -> String {
    toBase64Url(hmacSha256(key: utf8(code), message: utf8("navide/mobile-proof/v2") + (fromBase64Url(phoneKey) ?? []) + utf8(phoneNonce)
                           + (fromBase64Url(encKey) ?? []) + utf8("e2e=1")))
}

/// The six digits v2, when both ends support E2E: the phone's E2E key is in them too.
func pairingCodeV2(desktopKey: String, phoneKey: String, encKey: String, desktopNonce: String, phoneNonce: String) -> String {
    sixDigits(sha256(utf8("navide/mobile-pair/v2") + (fromBase64Url(desktopKey) ?? []) + (fromBase64Url(phoneKey) ?? [])
                     + (fromBase64Url(encKey) ?? []) + utf8(desktopNonce) + utf8(phoneNonce)))
}

private func sixDigits(_ d: [UInt8]) -> String {
    let n = (UInt32(d[0]) << 24) | (UInt32(d[1]) << 16) | (UInt32(d[2]) << 8) | UInt32(d[3])
    let s = String(n % 1_000_000)
    return String(repeating: "0", count: 6 - s.count) + s
}

/// v3 (an `e2e=1` offer) binds both E2E keys as well: the phone's (it checks it is its own) and the computer's.
func approvalMessageV3(desktopId: String, phoneKey: String, phoneNonce: String, phoneId: String, expiresAt: Int64,
                       phoneEncKey: String, phoneEncKeyAt: Int64, desktopEncKey: String, desktopEncKeyAt: Int64) -> [UInt8] {
    utf8(["navide/mobile-approval/v3", desktopId, phoneKey, phoneNonce, phoneId, String(expiresAt), phoneEncKey, String(phoneEncKeyAt),
          desktopEncKey, String(desktopEncKeyAt)].joined(separator: "\n"))
}

/// The six digits both screens show. They are derived from both public keys
/// and both nonces, so a relay that swapped the phone's key on the way to the
/// desktop makes the two screens disagree.
func pairingCode(desktopKey: String, phoneKey: String, desktopNonce: String, phoneNonce: String) -> String {
    sixDigits(sha256(
        utf8(sasDomain) + (fromBase64Url(desktopKey) ?? []) + (fromBase64Url(phoneKey) ?? []) + utf8(desktopNonce) + utf8(phoneNonce)
    ))
}

/// The exact bytes the desktop signs when the user presses "Trust" (v1).
func approvalMessage(desktopId: String, phoneKey: String, phoneNonce: String) -> [UInt8] {
    utf8("navide/mobile-approval/v1\n\(desktopId)\n\(phoneKey)\n\(phoneNonce)")
}

/// v2 also binds the issued phone id and an expiry.
func approvalMessageV2(desktopId: String, phoneId: String, phoneKey: String, phoneNonce: String, expiresAt: Int64) -> [UInt8] {
    utf8("navide/mobile-approval/v2\n\(desktopId)\n\(phoneId)\n\(phoneKey)\n\(phoneNonce)\n\(expiresAt)")
}

struct PairedDesktop: Codable, Equatable {
    let deviceId: String
    let deviceName: String
    let signingKey: String
    /// This pairing, as the computer named it; an unpair notice only counts for it.
    /// Nil for a phone paired before the computer sent one.
    var pairingId: String? = nil
    /// E2E (spec 1.4): set once this computer's encKey was verified; nil (never pinned) in older items.
    var e2ePinned: Bool? = nil
    /// The computer's verified encKey and its time.
    var desktopEncKey: String? = nil
    var desktopEncKeyAt: Int64? = nil
}

/// What a desktop issued when it trusted this phone.
struct Credential: Codable, Equatable, CustomStringConvertible {
    let phoneId: String
    let token: String
    let desktops: [PairedDesktop]
    /// Whether the computer's account is the one this phone is signed in to, as `mobile.ready`
    /// last said; nil until it has said (protocol.md "Which connection carries it").
    var sameAccount: Bool? = nil

    var description: String { "Credential(phoneId=\(phoneId), desktops=\(desktops.count))" }
}

/// Checks a `mobile.pair.approved` frame against the key from the QR code
/// before anything is stored. v1 signs desktopId, phoneKey and phoneNonce; v2
/// also binds the issued phoneId and an expiry that must not have passed.
/// Returns nil when the approval must be refused. An `e2e=1` offer takes only v3, signed over this
/// phone's E2E key (`e2eKey`) and the computer's, which is pinned at once.
func acceptApproval(offer: PairOffer, phoneKey: String, phoneNonce: String, frame f: JSONObject, now: Int64, e2eKey: PhoneE2EKey? = nil) -> Credential? {
    guard let signature = str(f["signature"]), let token = str(f["token"]), let phoneId = str(f["phoneId"]) else { return nil }
    let message: [UInt8]
    var pinned: DesktopEncKey?
    switch millis(f["signatureVersion"]) {
    case nil, 1:
        guard !offer.e2e else { return nil }
        message = approvalMessage(desktopId: offer.desktopId, phoneKey: phoneKey, phoneNonce: phoneNonce)
    case 2:
        guard !offer.e2e, let expiresAt = millis(f["expiresAt"]), expiresAt > now else { return nil }
        message = approvalMessageV2(desktopId: offer.desktopId, phoneId: phoneId, phoneKey: phoneKey, phoneNonce: phoneNonce, expiresAt: expiresAt)
    case 3:
        guard offer.e2e, let e2eKey, let expiresAt = millis(f["expiresAt"]), expiresAt > now,
              let desktopEncKey = str(f["desktopEncKey"]), let desktopEncKeyAt = millis(f["desktopEncKeyAt"]),
              encKeyUpdate(held: nil, offered: desktopEncKey, at: desktopEncKeyAt) == .accept else { return nil }
        message = approvalMessageV3(desktopId: offer.desktopId, phoneKey: phoneKey, phoneNonce: phoneNonce, phoneId: phoneId, expiresAt: expiresAt,
                                    phoneEncKey: e2eKey.encKey, phoneEncKeyAt: e2eKey.createdAt, desktopEncKey: desktopEncKey, desktopEncKeyAt: desktopEncKeyAt)
        pinned = DesktopEncKey(encKey: desktopEncKey, encKeyAt: desktopEncKeyAt)
    default:
        return nil
    }
    let verified = pinned == nil ? verifySignature(publicKey: offer.desktopKey, message: message, signature: signature)
        : strictVerify(publicKey: offer.desktopKey, message: message, signature: signature)
    guard verified else { return nil }
    return Credential(
        phoneId: phoneId,
        token: token,
        desktops: [PairedDesktop(deviceId: offer.desktopId, deviceName: offer.desktopName ?? cleanDesktopName(str(f["deviceName"])) ?? offer.desktopId, signingKey: offer.desktopKey,
                               pairingId: str(f["pairingId"]), e2ePinned: pinned == nil ? nil : true,
                               desktopEncKey: pinned?.encKey, desktopEncKeyAt: pinned?.encKeyAt)]
    )
}

/// A pairing started from a link opened outside the app: nothing is stored
/// until the user has typed the digits their computer shows and they match
/// this phone's. An approval that comes first waits here, in memory.
struct LinkPairingGate {
    enum Typed: Equatable { case incomplete, matched, mismatch }

    let code: String
    private(set) var matched = false
    private var held: Credential?

    init(code: String) { self.code = code }

    /// The digits typed so far.
    mutating func type(_ digits: String) -> Typed {
        guard digits.count >= code.count else { return .incomplete }
        guard digits == code else { held = nil; return .mismatch }
        matched = true
        return .matched
    }

    /// The approval; returned to store only once the digits matched.
    mutating func approved(_ credential: Credential) -> Credential? {
        if matched { return credential }
        held = credential
        return nil
    }

    /// The approval held for the digits, once they matched.
    mutating func release() -> Credential? {
        guard matched else { return nil }
        defer { held = nil }
        return held
    }
}
