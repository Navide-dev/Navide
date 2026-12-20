import CryptoKit
import Foundation

// Agent widgets end-to-end encrypted (protocol.md "Agent widgets → Envelope"
// and "Frames"): opening what the relay carries, and keeping this phone's
// copy in step with the account's store by cursor.

/// The account's widget content key K and the id key derived from it.
struct WidgetContentKey {
    let key: SymmetricKey
    private let idKey: SymmetricKey

    init?(_ raw: [UInt8]) {
        guard raw.count == 32 else { return nil }
        key = SymmetricKey(data: raw)
        idKey = HKDF<SHA256>.deriveKey(inputKeyMaterial: key, salt: Data(), info: Data("navide/widget-id/v1".utf8), outputByteCount: 32)
    }

    /// `hid(name)`: what the relay sees instead of a widget id or key-value key.
    func hid(_ name: String) -> String {
        toBase64Url(Array(HMAC<SHA256>.authenticationCode(for: Data(name.utf8), using: idKey)))
    }
}

/// K as this phone holds it, with its epoch and what checks the next one;
/// kept in the Keychain, never in the state file.
struct HeldWidgetKey: Codable, Equatable, CustomStringConvertible {
    let k: [UInt8]
    let ke: Int64
    /// The account signing public key, taken only from a grant by a computer this phone pinned.
    let accountSignPub: String
    /// Pairing keys a rotation certified for this `ke` (`grantBy`), by deviceId.
    let certified: [String: String]

    var description: String { "HeldWidgetKey(ke: \(ke))" }
}

/// AES-256-GCM with `ct` the ciphertext followed by the 16-byte tag, as WebCrypto writes it.
func widgetOpen(_ key: SymmetricKey, nonce: String, ct: String, aad: String) -> Data? {
    guard let n = fromBase64Url(nonce), n.count == 12, let c = fromBase64Url(ct), c.count >= 16,
          let gcmNonce = try? AES.GCM.Nonce(data: n),
          let box = try? AES.GCM.SealedBox(nonce: gcmNonce, ciphertext: c.dropLast(16), tag: c.suffix(16)) else { return nil }
    return try? AES.GCM.open(box, using: key, authenticating: Data(aad.utf8))
}

/// X25519 to the given private key, HKDF-SHA256 (salt empty) with `info`, then AES-GCM with `info` as additional data.
func widgetUnseal(_ priv: Curve25519.KeyAgreement.PrivateKey, epk: String, nonce: String, ct: String, info: String) -> Data? {
    guard let e = fromBase64Url(epk), let peer = try? Curve25519.KeyAgreement.PublicKey(rawRepresentation: e),
          let shared = try? priv.sharedSecretFromKeyAgreement(with: peer) else { return nil }
    let key = shared.hkdfDerivedSymmetricKey(using: SHA256.self, salt: Data(), sharedInfo: Data(info.utf8), outputByteCount: 32)
    return widgetOpen(key, nonce: nonce, ct: ct, aad: info)
}

/// `{wid, ke, kind, rev, nonce, ct}` as published. One without `nonce` and `ct`
/// could have been made by the relay and is never applied.
struct WidgetEnvelope: Codable, Equatable {
    let wid: String
    let ke: Int64
    let kind: String
    let rev: Int64
    let nonce: String?
    let ct: String?

    init?(json: Any?) {
        guard let o = json as? JSONObject, let wid = str(o["wid"]), let ke = millis(o["ke"]), let kind = str(o["kind"]),
              ["def", "data", "removed"].contains(kind), let rev = millis(o["rev"]) else { return nil }
        self.wid = wid
        self.ke = ke
        self.kind = kind
        self.rev = rev
        nonce = str(o["nonce"])
        ct = str(o["ct"])
    }

    init(wid: String, ke: Int64, kind: String, rev: Int64, nonce: String?, ct: String?) {
        self.wid = wid
        self.ke = ke
        self.kind = kind
        self.rev = rev
        self.nonce = nonce
        self.ct = ct
    }
}

/// A key-value value sealed to the account's data public key: `{kid, ke, rev, epk, nonce, ct}`.
struct WidgetSealedValue: Codable, Equatable {
    let kid: String
    let ke: Int64
    let rev: Int64
    let epk: String
    let nonce: String
    let ct: String

    init?(json: Any?) {
        guard let o = json as? JSONObject, let kid = str(o["kid"]), let ke = millis(o["ke"]), let rev = millis(o["rev"]),
              let epk = str(o["epk"]), let nonce = str(o["nonce"]), let ct = str(o["ct"]) else { return nil }
        self.init(kid: kid, ke: ke, rev: rev, epk: epk, nonce: nonce, ct: ct)
    }

    init(kid: String, ke: Int64, rev: Int64, epk: String, nonce: String, ct: String) {
        self.kid = kid
        self.ke = ke
        self.rev = rev
        self.epk = epk
        self.nonce = nonce
        self.ct = ct
    }
}

/// The data private key under K: `{ke, pub, nonce, ct}`.
struct WidgetDataKeyBlob: Codable, Equatable {
    let ke: Int64
    let pub: String
    let nonce: String
    let ct: String

    init?(json: Any?) {
        guard let o = json as? JSONObject, let ke = millis(o["ke"]), let pub = str(o["pub"]), let nonce = str(o["nonce"]), let ct = str(o["ct"]) else { return nil }
        self.init(ke: ke, pub: pub, nonce: nonce, ct: ct)
    }

    init(ke: Int64, pub: String, nonce: String, ct: String) {
        self.ke = ke
        self.pub = pub
        self.nonce = nonce
        self.ct = ct
    }

    func open(_ k: WidgetContentKey) -> Curve25519.KeyAgreement.PrivateKey? {
        guard let raw = widgetOpen(k.key, nonce: nonce, ct: ct, aad: "navide/widget-datakey/v1\n\(ke)\n\(pub)"),
              let priv = try? Curve25519.KeyAgreement.PrivateKey(rawRepresentation: raw),
              toBase64Url(Array(priv.publicKey.rawRepresentation)) == pub else { return nil }
        return priv
    }
}

/// An envelope opened and checked: decrypted under K, `wid` matching `id`, signed by `by`.
struct OpenedWidgetEnvelope: Equatable {
    let id: String
    let kind: String
    let body: String
    let by: String
    let agent: String
}

enum WidgetEnvelopeCheck: Equatable {
    case opened(OpenedWidgetEnvelope)
    /// Signed by a computer this phone has not paired with (nor a rotation certified).
    case unknownComputer(by: String, id: String)
    case rejected
}

func widgetSignedMessage(by: String, wid: String, ke: Int64, kind: String, rev: Int64, body: String, agent: String) -> [UInt8] {
    utf8(["navide/widget-sig/v1", by, wid, String(ke), kind, String(rev), sha256hex(body), agent].joined(separator: "\n"))
}

/// The `ke` of a `dataKeyNotice` `{ke, pub, sig}` signed by the account signing key; nil otherwise.
/// The only evidence a phone takes that a newer key epoch exists: the relay can write any `ke` elsewhere.
func verifiedNoticeKe(_ notice: Any?, accountSignPub: String) -> Int64? {
    guard let o = notice as? JSONObject, let ke = millis(o["ke"]), let pub = str(o["pub"]), let sig = str(o["sig"]),
          verifySignature(publicKey: accountSignPub, message: utf8(["navide/widget-datakey-notice/v1", String(ke), pub].joined(separator: "\n")),
                          signature: sig) else { return nil }
    return ke
}

/// Opens `e` under K of epoch `ke`; an envelope of another epoch is rejected. A computer's
/// signature checks out against the key pinned at pairing or one `certified` for this epoch.
func openWidgetEnvelope(_ e: WidgetEnvelope, key: WidgetContentKey, ke: Int64, desktops: [PairedDesktop],
                        certified: [String: String] = [:]) -> WidgetEnvelopeCheck {
    guard e.ke == ke, let nonce = e.nonce, let ct = e.ct,
          let plain = widgetOpen(key.key, nonce: nonce, ct: ct, aad: widgetEnvelopeAAD(wid: e.wid, ke: e.ke, kind: e.kind, rev: e.rev)),
          let o = (try? JSONSerialization.jsonObject(with: plain)) as? JSONObject,
          let id = str(o["id"]), isAgentWidgetId(id), let body = str(o["body"]), let by = str(o["by"]), let sig = str(o["sig"]),
          key.hid("widget:" + id) == e.wid else { return .rejected }
    let agent = str(o["agent"]) ?? ""
    guard agent.count <= 80 else { return .rejected }
    // A removal made on a phone: this phone holds no other phone's key, and
    // only the account's own devices hold K, which the envelope opened under.
    if by.hasPrefix("phone:") {
        return e.kind == "removed" ? .opened(OpenedWidgetEnvelope(id: id, kind: e.kind, body: body, by: by, agent: agent)) : .rejected
    }
    guard let signer = desktops.first(where: { $0.deviceId == by })?.signingKey ?? certified[by] else { return .unknownComputer(by: by, id: id) }
    guard verifySignature(publicKey: signer, message: widgetSignedMessage(by: by, wid: e.wid, ke: e.ke, kind: e.kind, rev: e.rev, body: body, agent: agent),
                          signature: sig) else { return .rejected }
    return .opened(OpenedWidgetEnvelope(id: id, kind: e.kind, body: body, by: by, agent: agent))
}

func widgetKeyRequestMessage(reqId: String, phoneId: String, deviceId: String, xpub: String, sentAt: Int64) -> [UInt8] {
    utf8(["navide/mobile-widget-key/v1", reqId, phoneId, deviceId, xpub, String(sentAt)].joined(separator: "\n"))
}

func widgetEnvelopeAAD(wid: String, ke: Int64, kind: String, rev: Int64) -> String { "navide/widget/v1\n\(wid)\n\(ke)\n\(kind)\n\(rev)" }

/// A phoneId, reqId or deviceId as a K grant may carry it: 1–64 of `A–Z a–z 0–9 _ -`.
func isWireId(_ s: String) -> Bool {
    (1...64).contains(s.utf8.count) && s.utf8.allSatisfy { isBase64UrlByte($0) }
}

/// A 32-byte key in strict base64url: exactly 43 characters, no padding, canonical trailing bits.
func isKey32(_ s: String) -> Bool {
    s.utf8.count == 43 && s.utf8.allSatisfy { isBase64UrlByte($0) } && fromBase64Url(s).map(toBase64Url) == s
}

private func isBase64UrlByte(_ c: UInt8) -> Bool {
    (c >= 0x41 && c <= 0x5A) || (c >= 0x61 && c <= 0x7A) || (c >= 0x30 && c <= 0x39) || c == 0x2D || c == 0x5F
}

func widgetKeyGrantMessage(deviceId: String, phoneId: String, reqId: String, xpub: String, epk: String, ke: Int64,
                           nonce: String, ct: String, accountSignPub: String, removed: [String]) -> [UInt8] {
    widgetKeyGrantMessage(deviceId: deviceId, phoneId: phoneId, reqId: reqId, xpub: xpub, epk: epk, ke: ke,
                          digest: hex(sha256((fromBase64Url(nonce) ?? []) + (fromBase64Url(ct) ?? []))), accountSignPub: accountSignPub,
                          removed: removed)
}

/// The grant message with its sealed-key digest (lowercase hex of sha256(nonce ‖ ct)) already taken.
func widgetKeyGrantMessage(deviceId: String, phoneId: String, reqId: String, xpub: String, epk: String, ke: Int64,
                           digest: String, accountSignPub: String, removed: [String]) -> [UInt8] {
    // `removed` sorted by deviceId and joined with commas (wire ids hold none); "" when empty.
    utf8(["navide/mobile-widget-key-grant/v2", deviceId, phoneId, reqId, xpub, epk, String(ke), digest, accountSignPub,
          byteSorted(removed).joined(separator: ",")].joined(separator: "\n"))
}

/// Sorted by the bytes of each string (ASCII order: `A`…`Z` before `a`…`z`).
func byteSorted(_ ids: [String]) -> [String] {
    ids.sorted { Array($0.utf8).lexicographicallyPrecedes(Array($1.utf8)) }
}

/// A `removed` entry: a wire deviceId, `[A-Za-z0-9._:-]`, 8 to 128 characters.
func isRemovedEntry(_ s: String) -> Bool {
    (8...128).contains(s.utf8.count) && s.utf8.allSatisfy { c in
        (c >= 0x41 && c <= 0x5A) || (c >= 0x61 && c <= 0x7A) || (c >= 0x30 && c <= 0x39) || c == 0x2E || c == 0x5F || c == 0x3A || c == 0x2D
    }
}

func widgetKeyInfo(phoneId: String, reqId: String, ke: Int64) -> String { "navide/widget-key/v1\n\(phoneId)\n\(reqId)\n\(ke)" }

/// What the account signing key signs to certify a rotating computer's pairing key and widget key-exchange key for epoch `ke`.
func widgetGrantByMessage(ke: Int64, deviceId: String, signingKey: String, xpub: String) -> [UInt8] {
    utf8(["navide/widget-grant-by/v2", String(ke), deviceId, signingKey, xpub].joined(separator: "\n"))
}

func widgetKVInfo(kid: String, rev: Int64) -> String { "navide/widget-kv/v1\n\(kid)\n\(rev)" }

/// The phone's own `removed` envelope, sealed under K and signed with its pairing key.
func sealWidgetRemoval(id: String, rev: Int64, key: WidgetContentKey, ke: Int64, phoneId: String, sign: ([UInt8]) -> String) -> JSONObject? {
    let wid = key.hid("widget:" + id), by = "phone:" + phoneId, body = "{}"
    let sig = sign(widgetSignedMessage(by: by, wid: wid, ke: ke, kind: "removed", rev: rev, body: body, agent: ""))
    guard let payload = try? JSONSerialization.data(withJSONObject: ["id": id, "body": body, "by": by, "agent": "", "sig": sig]),
          let box = try? AES.GCM.seal(payload, using: key.key, authenticating: Data(widgetEnvelopeAAD(wid: wid, ke: ke, kind: "removed", rev: rev).utf8)) else { return nil }
    return ["wid": wid, "ke": ke, "kind": "removed", "rev": rev, "nonce": toBase64Url(Array(box.nonce)), "ct": toBase64Url(Array(box.ciphertext + box.tag))]
}

/// How far ahead of this phone's clock a `rev` may be.
let widgetRevAhead: Int64 = 24 * 60 * 60 * 1000

/// What the sync keeps between launches. Nothing in it is secret: hashed ids,
/// revisions, the cursor, values still sealed, and signed removal frames.
struct WidgetSyncState: Codable, Equatable {
    var cursor: Int64 = 0
    /// Highest revision applied, by `<wid>/<kind>`.
    var revs: [String: Int64] = [:]
    /// Widget id by `wid`, for the ones this phone has opened.
    var ids: [String: String] = [:]
    var values: [String: WidgetSealedValue] = [:]
    var dataKey: WidgetDataKeyBlob?
    /// Removals not yet held by the relay, as the frames to send.
    var pendingRemoves: [String: String] = [:]
    /// The widget id of each pending removal, to seal it again after a rotation.
    var removeIds: [String: String]?
    /// A newer key epoch shown by a signed `dataKeyNotice`, with no grant for it yet, and since when.
    var newerKe: Int64?
    var newerKeSince: Int64?
    /// The next `mobile.widgets` replaces everything (after changing over to a new K).
    var resetNext: Bool?
    /// The computers on the keyring (`mobile.widgets`' `computers`) whose cert the account
    /// signing key signed for epoch `computersKe`: pairing key by deviceId.
    var computers: [String: String]?
    var computersKe: Int64?
    /// Computers a grant from a pinned computer named as removed: their keys no longer count.
    var removedComputers: [String]?
}

/// The pairing keys of the `computers` certs that the account signing key signed for epoch `ke`
/// (`navide/widget-grant-by/v2`, `xpub` required); any other entry is left out.
func verifiedComputerCerts(_ list: [Any], ke: Int64, accountSignPub: String) -> [String: String] {
    var out: [String: String] = [:]
    for case let c as JSONObject in list {
        guard let deviceId = str(c["deviceId"]), let signingKey = str(c["signingKey"]), let xpub = str(c["xpub"]), let sig = str(c["sig"]),
              isWireId(deviceId), isKey32(signingKey), isKey32(xpub),
              verifySignature(publicKey: accountSignPub,
                              message: widgetGrantByMessage(ke: ke, deviceId: deviceId, signingKey: signingKey, xpub: xpub), signature: sig)
        else { continue }
        out[deviceId] = signingKey
    }
    return out
}

/// How long a phone shows its widgets' last content after seeing a newer key epoch it holds no grant for.
let widgetStaleKeyLimit = agentWidgetResyncAfter

/// Where a phone's agent widgets stand, for what the app shows.
enum AgentWidgetSyncStatus: Equatable {
    /// Not signed in to Navide Cloud, or the relay says the account let this phone go.
    case signedOut
    /// Signed in, still waiting for K from a paired computer.
    case waitingForKey
    /// A paired computer holds no widget key for the account this phone is signed in to.
    case noKeyFromAccount
    /// A newer key epoch is known and its K has not come yet; the widgets keep their last content.
    case changingOver
    /// The same, for a day or more: the widgets say they need to sync again.
    case needsResync
    /// Every computer this phone paired with left the account: it has to pair with another one.
    case needsAnotherComputer
    case current
}

/// The account's widget store limits and use (`mobile.widgets.quota`), by name
/// (`widgets`, `storageBytes`, `writesPerMinute`), and which limits a write hit (`mobile.widgets.quotaFull`).
private func int64s(_ v: Any?) -> [String: Int64] {
    ((v as? JSONObject) ?? [:]).compactMapValues { millis($0) }
}

struct AgentWidgetQuota: Equatable {
    var limits: [String: Int64] = [:]
    var used: [String: Int64] = [:]
    var full: Set<String> = []

    /// Limits and use have arrived (`mobile.widgets.quota`), not only a refused write.
    var known: Bool { limits["widgets"] != nil && limits["storageBytes"] != nil }
    func fraction(_ name: String) -> Double {
        guard let limit = limits[name], limit > 0 else { return 0 }
        return min(1, Double(used[name] ?? 0) / Double(limit))
    }
    var widgetsFull: Bool { full.contains("widgets") || (known && fraction("widgets") >= 1) }
    var storageFull: Bool { full.contains("storage") || full.contains("storageBytes") || (known && fraction("storageBytes") >= 1) }
    /// Content used as a whole percent, rounded down: any content shows at least 1, and 100 only at the limit.
    var storagePercent: Int {
        let used = used["storageBytes"] ?? 0, limit = limits["storageBytes"] ?? 0
        if used <= 0 { return 0 }
        if used >= limit { return 100 }
        return min(99, max(1, Int(used * 100 / limit)))
    }

    /// The room left for a limit a write hit; nil for `writes`, which frees itself within a minute.
    func room(_ which: String) -> Int64? {
        switch which {
        case "widgets": return limits["widgets"].map { $0 - (used["widgets"] ?? 0) }
        case "storage", "storageBytes": return limits["storageBytes"].map { $0 - (used["storageBytes"] ?? 0) }
        default: return nil
        }
    }
}

/// Keeps this phone's agent widgets in step with the account's store. Fed the
/// relay's frames; answers with the frames to send. K is kept in the Keychain
/// by the caller (`loadKey` / `saveKey`), never in the state file.
final class AgentWidgetSync {
    let store: AgentWidgetStore
    private let stateURL: URL?
    private(set) var state: WidgetSyncState
    private var held: HeldWidgetKey?
    private var key: WidgetContentKey? { held.flatMap { WidgetContentKey($0.k) } }
    private let phoneId: String
    /// The computers whose signatures count: the pinned ones of the account.
    let desktops: () -> [PairedDesktop]
    /// The pinned computers that may hand over a new account signing key: those of this
    /// connection's own pairing and those known (not assumed) to be on the signed-in account.
    private let accountKeyDesktops: () -> [PairedDesktop]
    /// Set by a `more` page: the next page continues the same answer.
    private var continuing = false
    private let sign: ([UInt8]) -> String
    /// The widget key-exchange key: the same every time, so a rotation can seal the next K to it.
    private let exchange: Curve25519.KeyAgreement.PrivateKey
    private let saveKey: (HeldWidgetKey) -> Void
    private let clearKey: () -> Void
    private let now: () -> Int64
    /// The one open key request to a computer, and the one open grant fetch from the relay.
    private var keyRequests: [String: String] = [:]
    /// Asking the pinned computers after a new account key it could not take: for which epoch,
    /// the connected time counted so far, and since when it counts (nil while disconnected).
    private var leftOut: (ke: Int64, waited: Int64, since: Int64?)?
    private var fetch: (reqId: String, ke: Int64)?
    /// Removals refused with `rotating`, by reqId, and when.
    private var refusedRotating: [String: Int64] = [:]
    /// The computers that signed widgets this phone has not paired with (kept in the store).
    var unknownComputers: Set<String> { Set(store.unknownComputers()) }
    /// The store's limits as the relay last said; nil before it has.
    private(set) var quota: AgentWidgetQuota?
    /// Each limit still full, with the room left when the relay said so (nil: no quota known then).
    /// The relay says so at most once a day, so a warning clears only once there is more room than then.
    private var fullRoom: [String: Int64?] = [:]
    /// The cursor the last mobile.widgets.sync asked from.
    private var askedFrom: Int64?
    /// What the pages of a catch-up from scratch hold so far (wids, kids); nil when none is under way.
    private var resetting: (wids: Set<String>, kids: Set<String>)?
    /// The relay refused a widget frame with `signed_out`; cleared by the next `start()`.
    private(set) var signedOut = false
    /// A paired computer answered the key request `not_found`: none made yet, or it is on
    /// another account. Cleared once K is taken.
    private(set) var noKeyFromAccount = false
    /// Called after anything the widgets show changed.
    var changed: () -> Void = {}

    init(store: AgentWidgetStore = AgentWidgetStore(), phoneId: String, desktops: @escaping () -> [PairedDesktop],
         accountKeyDesktops: (() -> [PairedDesktop])? = nil, sign: @escaping ([UInt8]) -> String, exchangeKey: Curve25519.KeyAgreement.PrivateKey,
         loadKey: () -> HeldWidgetKey?, saveKey: @escaping (HeldWidgetKey) -> Void, clearKey: @escaping () -> Void,
         now: @escaping () -> Int64 = { Int64(Date().timeIntervalSince1970 * 1000) }) {
        self.store = store
        stateURL = store.directory?.appendingPathComponent("sync.state")
        state = stateURL.flatMap { try? Data(contentsOf: $0) }.flatMap { try? JSONDecoder().decode(WidgetSyncState.self, from: $0) } ?? WidgetSyncState()
        held = loadKey()
        self.phoneId = phoneId
        self.desktops = desktops
        self.accountKeyDesktops = accountKeyDesktops ?? desktops
        self.sign = sign
        exchange = exchangeKey
        self.saveKey = saveKey
        self.clearKey = clearKey
        self.now = now
    }

    /// The epoch of the K this phone holds; nil before it has one.
    var ke: Int64? { held?.ke }

    /// The pinned computers, less those a grant named as removed.
    private var pinned: [PairedDesktop] {
        let removed = Set(state.removedComputers ?? [])
        return desktops().filter { !removed.contains($0.deviceId) }
    }

    /// The computers it may ask for K (and take an account signing key from): pinned under this
    /// connection's pairing or one known to be on the account, less the removed ones.
    private var askable: [PairedDesktop] {
        let removed = Set(state.removedComputers ?? [])
        return accountKeyDesktops().filter { !removed.contains($0.deviceId) }
    }

    /// How long until the wait for the pinned computers ends, while it counts; nil otherwise.
    var leftOutRemaining: Int64? {
        guard let l = leftOut, let since = l.since else { return nil }
        return max(0, 60_000 - l.waited - (now() - since))
    }

    /// Pairing keys certified for the held epoch: by the rotation that granted K, and by the
    /// keyring's `computers` list.
    private var certifiedKeys: [String: String] {
        guard let h = held else { return [:] }
        let listed = state.computersKe == h.ke ? state.computers ?? [:] : [:]
        let removed = Set(state.removedComputers ?? [])
        return listed.merging(h.certified) { $1 }.filter { !removed.contains($0.key) }
    }

    /// A newer key epoch has been seen and no grant for it came within a day: the
    /// widgets' content may be out of date, and the phone says it needs to sync again.
    var needsResync: Bool { state.newerKeSince.map { now() - $0 >= widgetStaleKeyLimit } ?? false }

    var status: AgentWidgetSyncStatus {
        if signedOut { return .signedOut }
        if store.needsAnotherComputer() { return .needsAnotherComputer }
        if key == nil { return noKeyFromAccount ? .noKeyFromAccount : .waitingForKey }
        if needsResync { return .needsResync }
        return state.newerKe == nil ? .current : .changingOver
    }

    /// No computer this phone paired with can give it K any more (protocol.md "needs to pair
    /// another computer"): K, every widget and value go, and the widgets say so. The next K is
    /// followed by a catch-up from scratch, which ends this state.
    func enterNeedsAnotherComputer() {
        held = nil
        clearKey()
        keyRequests = [:]
        leftOut = nil
        fetch = nil
        resetting = nil
        refusedRotating = [:]
        state.values = [:]
        state.dataKey = nil
        state.cursor = 0
        state.resetNext = true
        state.pendingRemoves = [:]
        state.removeIds = nil
        state.newerKe = nil
        state.newerKeSince = nil
        state.computers = nil
        state.computersKe = nil
        for w in HeldAgentWidget.all(store) { store.remove(w.id) }
        store.saveKVValues([:])
        store.saveNeedsAnotherComputer(true)
        store.saveUnknownComputerWidgets([:])
        save()
        changed()
    }

    /// Paired again with these computers (the user scanned their code): they leave this phone's `removed`.
    func paired(_ deviceIds: [String]) {
        dropFromRemoved(deviceIds)
        save()
    }

    private func dropFromRemoved(_ deviceIds: [String]) {
        guard let known = state.removedComputers, known.contains(where: deviceIds.contains) else { return }
        state.removedComputers = known.filter { !deviceIds.contains($0) }
    }

    /// A computer of the account was newly paired: what it signed was refused before, so the
    /// phone catches up from scratch, kept across reconnects until answered. Nothing without K
    /// (taking K starts from the beginning anyway).
    func resetSync() -> [JSONObject] {
        forgetPairedComputers()
        guard key != nil else { return [] }
        state.resetNext = true
        save()
        resetting = nil
        return [syncFrame()]
    }

    /// After `mobile.ready`: ask a paired computer for K, or catch up, and send removals again.
    func start() -> [JSONObject] {
        forgetPairedComputers()
        // A request or fetch the last connection never answered blocks nothing on this one.
        keyRequests = [:]
        fetch = nil
        signedOut = false
        continuing = false
        // Still asking the pinned computers after a key it could not take: ask again, the wait
        // going on counting; it keeps K meanwhile, so it catches up as usual too.
        var asks: [JSONObject] = []
        if var l = leftOut {
            l.since = now()
            leftOut = l
            asks = requestFrames()
            if asks.isEmpty {
                enterNeedsAnotherComputer()
                return keyRequestFrame().map { [$0] } ?? []
            }
        }
        // A catch-up from scratch cut off by the connection starts again (resetNext is still set).
        resetting = nil
        let removes = state.pendingRemoves.keys.sorted().compactMap { state.pendingRemoves[$0].flatMap(parseFrame) }
        guard key != nil else { return keyRequestFrame().map { [$0] } ?? [] }
        return removes + [syncFrame()] + asks + (fetchFrame().map { [$0] } ?? [])
    }

    /// The connection went: the wait for the pinned computers stops counting until the next one.
    func disconnected() {
        guard var l = leftOut, let since = l.since else { return }
        l.waited += now() - since
        l.since = nil
        leftOut = l
    }

    /// Called about once a minute while connected: removals refused with `rotating` go again
    /// after 60 seconds, under the K held then (a rotation may also end without a commit).
    func tick() -> [JSONObject] {
        // No pinned computer gave a grant it could take within 60 seconds of time connected.
        if let l = leftOut, let since = l.since, l.waited + now() - since >= 60_000 {
            enterNeedsAnotherComputer()
            return keyRequestFrame().map { [$0] } ?? []
        }
        let due = refusedRotating.filter { now() - $0.value >= 60_000 }.keys.sorted()
        for reqId in due { refusedRotating.removeValue(forKey: reqId) }
        return due.compactMap { state.pendingRemoves[$0].flatMap(parseFrame) }
    }

    func handle(_ f: JSONObject) -> [JSONObject] {
        switch str(f["type"]) {
        case "mobile.widgetKey": return takeKey(f)
        case "error":
            let reqId = str(f["reqId"]), code = str(f["code"])
            // No widget store for this session: nothing more goes until the next start().
            if code == "signed_out" {
                signedOut = true
                keyRequests = [:]
                fetch = nil
                return []
            }
            if let reqId, keyRequests[reqId] != nil {
                if leftOut != nil {
                    // Only "none" or a refusal is that computer's answer; anything else (offline,
                    // rate limited) waits out the 60 seconds.
                    guard ["not_found", "refused", "forbidden"].contains(code ?? "") else { return [] }
                    keyRequests.removeValue(forKey: reqId)
                    // Every pinned computer asked answered without a grant it could take.
                    if keyRequests.isEmpty {
                        enterNeedsAnotherComputer()
                        return keyRequestFrame().map { [$0] } ?? []
                    }
                    return []
                }
                keyRequests.removeValue(forKey: reqId)
                if code == "not_found", !noKeyFromAccount {
                    noKeyFromAccount = true
                    changed()
                }
            }
            // The relay holds no grant for this phone: ask a paired computer.
            if let r = fetch, reqId == r.reqId {
                fetch = nil
                return code == "not_found" ? keyRequestFrame().map { [$0] } ?? [] : []
            }
            if code == "rotating", let reqId, state.pendingRemoves[reqId] != nil { refusedRotating[reqId] = now() }
            // Written for an older epoch than the account's: fetch the new K once the notice
            // checks out. A refused removal stays pending and is sealed again after the change-over.
            if code == "stale_key", noteNewer(f["dataKeyNotice"]) {
                save()
                return fetchFrame().map { [$0] } ?? []
            }
            return []
        case "mobile.widgets":
            guard key != nil, let cursor = millis(f["cursor"]) else { return [] }
            // The current list replaces the last one before this page's envelopes are checked;
            // a computer the relay leaves out (or whose cert does not check out) no longer counts.
            // The first page of an answer carries the current list; one without it means none.
            if let h = held, f["computers"] != nil || !continuing {
                state.computers = verifiedComputerCerts((f["computers"] as? [Any]) ?? [], ke: h.ke, accountSignPub: h.accountSignPub)
                state.computersKe = h.ke
                // A cert under the held account key names a computer that joined again (only a holder
                // of the current R can sign one).
                dropFromRemoved(Array((state.computers ?? [:]).keys))
                forgetPairedComputers()
            }
            continuing = flag(f["more"])
            apply(f)
            if resetting == nil, flag(f["reset"]) || state.resetNext == true { resetting = ([], []) }
            if let r = resetting, let ke = held?.ke {
                let envelopes = ((f["envelopes"] as? [Any]) ?? []).compactMap { WidgetEnvelope(json: $0) }
                let values = ((f["values"] as? [Any]) ?? []).compactMap { WidgetSealedValue(json: $0) }
                resetting = (r.wids.union(envelopes.filter { $0.kind != "removed" && $0.ke == ke }.map(\.wid)),
                             r.kids.union(values.filter { $0.ke == ke }.map(\.kid)))
            }
            state.cursor = cursor
            let newer = noteNewer(f["dataKeyNotice"])
            // More pages: ask for the next from the cursor this one ended at, unless the page
            // went nowhere (asking again would fetch the same page for ever).
            if flag(f["more"]) {
                guard cursor > (askedFrom ?? -1) else {
                    save()
                    return newer ? fetchFrame().map { [$0] } ?? [] : []
                }
                save()
                return [syncFrame()] + (newer ? fetchFrame().map { [$0] } ?? [] : [])
            }
            if let r = resetting {
                // Caught up from scratch with K in hand: the widgets no longer wait for another computer.
                // Cleared before dropAllBut, whose changed() redraws them.
                if key != nil { store.saveNeedsAnotherComputer(false) }
                dropAllBut(wids: r.wids, kids: r.kids)
                resetting = nil
                state.resetNext = nil
            }
            save()
            return newer ? fetchFrame().map { [$0] } ?? [] : []
        case "mobile.widgets.quota":
            var q = AgentWidgetQuota(limits: int64s(f["limits"]), used: int64s(f["used"]))
            for (which, before) in fullRoom {
                let room = q.room(which)
                if room == nil || (before != nil && room! > before!) {
                    fullRoom[which] = nil
                } else if before == nil {
                    fullRoom[which] = .some(room)
                }
            }
            q.full = Set(fullRoom.keys)
            quota = q
            changed()
            return []
        case "mobile.widgets.quotaFull":
            guard let which = str(f["which"]) else { return [] }
            // Widgets are full at no room; storage keeps the room left then, to clear once more is free.
            fullRoom[which] = .some(which == "widgets" ? 0 : quota?.room(which))
            var q = quota ?? AgentWidgetQuota()
            q.full = Set(fullRoom.keys)
            quota = q
            changed()
            return []
        case "mobile.widgets.changed":
            guard key != nil, let cursor = millis(f["cursor"]), cursor > state.cursor else { return [] }
            if cursor > state.cursor + 1 { return [syncFrame()] }
            apply(f)
            state.cursor = cursor
            save()
            return []
        case "mobile.widget.remove.accepted":
            if let reqId = str(f["reqId"]), state.pendingRemoves.removeValue(forKey: reqId) != nil {
                state.removeIds?.removeValue(forKey: reqId)
                refusedRotating.removeValue(forKey: reqId)
                save()
            }
            return []
        default: return []
        }
    }

    /// Removes a widget from this phone, and returns the frame that tells the
    /// account (nil before this phone has K: it holds no synced widgets then).
    func remove(_ id: String) -> JSONObject? {
        store.remove(id)
        changed()
        let frame = removalFrame(id)
        save()
        return frame
    }

    /// A `removed` envelope for `id` under the K held now, kept pending until the relay holds it.
    private func removalFrame(_ id: String) -> JSONObject? {
        guard let key, let ke = held?.ke else { return nil }
        let wid = key.hid("widget:" + id)
        let rev = max(now(), (["def", "data", "removed"].compactMap { state.revs["\(wid)/\($0)"] }.max() ?? -1) + 1)
        guard let envelope = sealWidgetRemoval(id: id, rev: rev, key: key, ke: ke, phoneId: phoneId, sign: sign) else { return nil }
        state.revs["\(wid)/removed"] = rev
        let reqId = newNonce()
        let frame: JSONObject = ["type": "mobile.widget.remove", "reqId": reqId, "envelope": envelope]
        state.pendingRemoves[reqId] = encodeFrame(frame)
        state.removeIds = (state.removeIds ?? [:]).merging([reqId: id]) { $1 }
        return frame
    }

    /// Catches up from the cursor; from scratch, asking for a reset, right after a change-over.
    private func syncFrame() -> JSONObject {
        var f: JSONObject = ["type": "mobile.widgets.sync", "reqId": newNonce(), "cursor": state.cursor]
        if state.resetNext == true, resetting == nil {
            f["reset"] = true
            askedFrom = 0
        } else {
            askedFrom = state.cursor
        }
        return f
    }

    /// Asks the relay for the grant a rotation left for this phone, for the newer epoch recorded.
    private func fetchFrame() -> JSONObject? {
        guard let ke = state.newerKe, fetch == nil, keyRequests.isEmpty else { return nil }
        let reqId = newNonce()
        fetch = (reqId, ke)
        return ["type": "mobile.widgetKey.fetch", "reqId": reqId, "ke": ke]
    }

    /// Asks a paired computer for the current K; at most one request is open.
    private func keyRequestFrame() -> JSONObject? {
        guard keyRequests.isEmpty, let desktop = askable.first else { return nil }
        return requestFrame(desktop)
    }

    /// Asks each computer it may ask, not asked yet.
    private func requestFrames() -> [JSONObject] {
        let asked = Set(keyRequests.values)
        return askable.filter { !asked.contains($0.deviceId) }.map(requestFrame)
    }

    private func requestFrame(_ desktop: PairedDesktop) -> JSONObject {
        let xpub = toBase64Url(Array(exchange.publicKey.rawRepresentation))
        let reqId = newNonce(), sentAt = now()
        keyRequests[reqId] = desktop.deviceId
        return ["type": "mobile.widgetKey.request", "reqId": reqId, "deviceId": desktop.deviceId, "xpub": xpub, "sentAt": sentAt,
                "sig": sign(widgetKeyRequestMessage(reqId: reqId, phoneId: phoneId, deviceId: desktop.deviceId, xpub: xpub, sentAt: sentAt))]
    }

    /// Records a newer key epoch from a `dataKeyNotice` the account signing key signed; true the first time.
    private func noteNewer(_ notice: Any?) -> Bool {
        guard let h = held, let ke = verifiedNoticeKe(notice, accountSignPub: h.accountSignPub),
              ke > h.ke, ke > (state.newerKe ?? 0) else { return false }
        state.newerKe = ke
        if state.newerKeSince == nil { state.newerKeSince = now() }
        return true
    }

    /// A K grant: the answer to this phone's request, signed by the computer it asked, or one
    /// made ahead of time by a rotation (`rotate:<ke>`), its signer certified by the account
    /// signing key. Never an epoch at or below the one held.
    private func takeKey(_ f: JSONObject) -> [JSONObject] {
        guard let reqId = str(f["reqId"]), let deviceId = str(f["deviceId"]), let ke = millis(f["ke"]), ke > (held?.ke ?? 0),
              let epk = str(f["epk"]), let nonce = str(f["nonce"]), let ct = str(f["ct"]), let sig = str(f["sig"]),
              let accountSignPub = str(f["accountSignPub"]) else { return [] }
        // The fields the grant signs are joined by newlines: a value outside its charset could
        // shift them, so any such grant is refused before its signature is even checked.
        let xpub = toBase64Url(Array(exchange.publicKey.rawRepresentation))
        guard ke >= 1, isWireId(phoneId), isWireId(deviceId), isWireId(reqId) || reqId == "rotate:\(ke)",
              isKey32(xpub), isKey32(epk), isKey32(accountSignPub) else { return [] }
        // `removed` is required (`[]` when none): the keyring's cumulative list of removed
        // computers, at most 64 distinct wire deviceIds, never naming the grant's own computer.
        guard let list = f["removed"] as? [Any], list.count <= 64 else { return [] }
        let removed = list.compactMap { str($0) }
        guard removed.count == list.count, removed.allSatisfy(isRemovedEntry), Set(removed).count == removed.count,
              !removed.contains(deviceId), !(state.removedComputers ?? []).contains(deviceId) else { return [] }
        let message = widgetKeyGrantMessage(deviceId: deviceId, phoneId: phoneId, reqId: reqId, xpub: xpub, epk: epk, ke: ke,
                                            nonce: nonce, ct: ct, accountSignPub: accountSignPub, removed: removed)
        // The deviceIds are the relay's to fill in: only `sig` under the key pinned for this
        // deviceId counts (`grantBy.sig` is the account signing key's, so it says nothing about the sender).
        let pinnedKey = pinned.first(where: { $0.deviceId == deviceId })?.signingKey
        let pinnedSigned = pinnedKey.map { verifySignature(publicKey: $0, message: message, signature: sig) } ?? false
        let answersRequest = keyRequests[reqId] == deviceId
        // An epoch more than 64 ahead is taken only as the answer to this phone's own request,
        // signed by the pinned computer asked; otherwise the pinned computers are asked instead.
        if let h = held, ke > h.ke + 64, !(answersRequest && pinnedSigned) { return requestFrames() }
        let signer: String
        var certified: [String: String] = [:]
        var takesAccountKey = false
        if let h = held, accountSignPub != h.accountSignPub {
            // A new account signing key (a removal replaced R).
            guard let pinnedKey, pinnedSigned else {
                // Signed by a paired computer that may not hand it over: refused, nothing else changes.
                if desktops().contains(where: { verifySignature(publicKey: $0.signingKey, message: message, signature: sig) }) { return [] }
                // No pinned computer signed (a computer this phone never paired with committed, or it
                // was left out): ask each pinned computer first; only if none gives a grant it can
                // take within 60 seconds does it need another computer.
                // A newer epoch seen: after a day without its K the widgets say they need to sync again.
                if ke > (state.newerKe ?? 0) {
                    state.newerKe = ke
                    if state.newerKeSince == nil { state.newerKeSince = now() }
                    save()
                }
                // The wait starts with the first such grant since K last changed and is not started
                // over by any other, whatever its epoch.
                if leftOut != nil { return [] }
                let asks = requestFrames()
                if asks.isEmpty {
                    enterNeedsAnotherComputer()
                    return []
                }
                leftOut = (ke, 0, now())
                return asks
            }
            takesAccountKey = true
            // Pinned under this connection's own pairing, or one known (not assumed) to be on the account.
            guard accountKeyDesktops().contains(where: { $0.deviceId == deviceId && $0.signingKey == pinnedKey }),
                  answersRequest || reqId == "rotate:\(ke)" else { return [] }
            // A rotation's grantBy is signed by the new account signing key; it certifies the committer for `ke`.
            if let grantBy = f["grantBy"] as? JSONObject {
                guard let byId = str(grantBy["deviceId"]), byId == deviceId, let signingKey = str(grantBy["signingKey"]),
                      let byXpub = str(grantBy["xpub"]), let bySig = str(grantBy["sig"]), isKey32(signingKey), isKey32(byXpub),
                      verifySignature(publicKey: accountSignPub,
                                      message: widgetGrantByMessage(ke: ke, deviceId: byId, signingKey: signingKey, xpub: byXpub), signature: bySig)
                else { return [] }
                certified[byId] = signingKey
            } else if !answersRequest {
                return []
            }
            signer = pinnedKey
        } else if answersRequest {
            // Only a computer pinned at pairing, under this connection's pairing or one known to be
            // on the account, may hand over accountSignPub (with no K held, any it sends is taken).
            guard let pinnedKey, askable.contains(where: { $0.deviceId == deviceId && $0.signingKey == pinnedKey }) else { return [] }
            signer = pinnedKey
        } else if reqId == "rotate:\(ke)", let h = held, let by = f["grantBy"] as? JSONObject, str(by["deviceId"]) == deviceId,
                  let signingKey = str(by["signingKey"]), let byXpub = str(by["xpub"]), let bySig = str(by["sig"]),
                  isKey32(signingKey), isKey32(byXpub),
                  verifySignature(publicKey: h.accountSignPub,
                                  message: widgetGrantByMessage(ke: ke, deviceId: deviceId, signingKey: signingKey, xpub: byXpub), signature: bySig) {
            signer = signingKey
            certified[deviceId] = signingKey
        } else {
            return []
        }
        guard verifySignature(publicKey: signer, message: message, signature: sig),
              let raw = widgetUnseal(exchange, epk: epk, nonce: nonce, ct: ct, info: widgetKeyInfo(phoneId: phoneId, reqId: reqId, ke: ke)),
              WidgetContentKey(Array(raw)) != nil else { return [] }
        let changingOver = held != nil
        let pending = state.removeIds ?? [:]
        // That request is answered: its reqId is used up. Others still waiting stay, each bound to
        // the computer it was sent to.
        keyRequests.removeValue(forKey: reqId)
        leftOut = nil
        fetch = nil
        // The old K is gone from here on: nothing sealed under it is opened again.
        held = HeldWidgetKey(k: Array(raw), ke: ke, accountSignPub: accountSignPub, certified: certified)
        saveKey(held!)
        noKeyFromAccount = false
        state.newerKe = nil
        state.newerKeSince = nil
        // Only a grant that replaced the account signing key applies its `removed`: those computers'
        // pinned keys and certs no longer count, and grants and envelopes they sign are refused from
        // now on. Ids it does not know are kept too; at most 64, the oldest dropped first.
        if takesAccountKey, !removed.isEmpty {
            // A set: an id already in it keeps its place.
            let known = state.removedComputers ?? []
            state.removedComputers = Array((known + byteSorted(removed).filter { !known.contains($0) }).suffix(64))
        }
        // A cert for this epoch under the account key now held names a computer that joined again.
        dropFromRemoved(Array(certified.keys))
        if changingOver {
            // The keyring's list was for the old epoch; the next one comes with the catch-up.
            state.computers = nil
            state.computersKe = nil
            state.values = [:]
            state.dataKey = nil
            state.cursor = 0
            state.resetNext = true
            // Removals the relay does not hold yet are sealed again under the new K and wid.
            state.pendingRemoves = [:]
            state.removeIds = nil
            refusedRotating = [:]
            for id in pending.keys.sorted().compactMap({ pending[$0] }) { _ = removalFrame(id) }
        }
        save()
        return start()
    }

    /// Applies what the relay sent. Anything of another epoch is dropped: its `ke` proves nothing.
    private func apply(_ f: JSONObject) {
        guard let key, let ke = held?.ke else { return }
        if let blob = WidgetDataKeyBlob(json: f["dataKey"]), blob.ke == ke { state.dataKey = blob }
        let envelopes = ((f["envelopes"] as? [Any]) ?? []).compactMap(WidgetEnvelope.init(json:)).sorted { $0.rev < $1.rev }
        for e in envelopes where e.ke == ke { applyEnvelope(e, key, ke) }
        for v in ((f["values"] as? [Any]) ?? []).compactMap(WidgetSealedValue.init(json:)) where v.ke == ke {
            guard v.rev > (state.values[v.kid]?.rev ?? -1), v.rev <= now() + widgetRevAhead else { continue }
            state.values[v.kid] = v
        }
        writeValues(key, ke)
        changed()
    }

    private func applyEnvelope(_ e: WidgetEnvelope, _ key: WidgetContentKey, _ ke: Int64) {
        let rev = { (kind: String) in self.state.revs["\(e.wid)/\(kind)"] ?? -1 }
        let newest = e.kind == "removed" ? max(rev("def"), rev("data"), rev("removed")) : max(rev(e.kind), rev("removed"))
        guard e.rev > newest, e.rev <= now() + widgetRevAhead else { return }
        switch openWidgetEnvelope(e, key: key, ke: ke, desktops: pinned, certified: certifiedKeys) {
        case .rejected: return
        case .unknownComputer(let by, let id):
            // Nothing checked this envelope: it never puts the prompt over a widget the phone has
            // verified, and adds at most as many as the account holds. A removal only ends one.
            var unknown = store.unknownComputerWidgets()
            if e.kind == "removed" {
                guard unknown.removeValue(forKey: id) != nil else { return }
            } else if unknown[id] != nil {
                unknown[id] = by
            } else {
                guard newest < 0, store.load(id) == nil, unknown.count < AgentWidgetLimits.unknownComputerWidgets else { return }
                unknown[id] = by
            }
            store.saveUnknownComputerWidgets(unknown)
            return
        case .opened(let w):
            // A signer this phone trusts settled this widget: it needs no pairing any more.
            var unknown = store.unknownComputerWidgets()
            if unknown.removeValue(forKey: w.id) != nil { store.saveUnknownComputerWidgets(unknown) }
            switch w.kind {
            case "def":
                guard store.save(Data(w.body.utf8), meta: AgentWidgetMeta(by: w.by, agent: w.agent.isEmpty ? nil : w.agent, updatedAt: e.rev)) else { return }
            case "data":
                guard store.load(w.id) != nil, let body = w.body.data(using: .utf8), body.count <= AgentWidgetLimits.dataBytes + 16,
                      let o = (try? JSONSerialization.jsonObject(with: body)) as? JSONObject, let data = o["data"] as? JSONObject,
                      let bytes = try? JSONSerialization.data(withJSONObject: data), bytes.count <= AgentWidgetLimits.dataBytes else { return }
                store.saveData(w.id, bytes)
                var meta = store.meta(w.id) ?? AgentWidgetMeta(by: w.by)
                meta.updatedAt = e.rev
                store.saveMeta(w.id, meta)
            default:
                store.remove(w.id)
            }
            state.ids[e.wid] = w.id
            state.revs["\(e.wid)/\(e.kind)"] = e.rev
        }
    }

    /// A computer paired (or certified) since: what it signed is fetched again by the catch-up from
    /// scratch, so its widgets no longer ask to be paired.
    private func forgetPairedComputers() {
        let trusted = Set(pinned.map(\.deviceId)).union(certifiedKeys.keys)
        let unknown = store.unknownComputerWidgets()
        let kept = unknown.filter { !trusted.contains($0.value) }
        guard kept.count != unknown.count else { return }
        store.saveUnknownComputerWidgets(kept)
        changed()
    }

    /// Opens the values the held widgets read and writes them by key for the widgets.
    private func writeValues(_ key: WidgetContentKey, _ ke: Int64) {
        guard let blob = state.dataKey, blob.ke == ke, let priv = blob.open(key) else { return }
        var out: [String: Any] = [:]
        for case .widget(let w) in store.all() {
            guard let ref = w.dataRef, let v = state.values[key.hid(ref)],
                  let plain = widgetUnseal(priv, epk: v.epk, nonce: v.nonce, ct: v.ct, info: widgetKVInfo(kid: v.kid, rev: v.rev)),
                  plain.count <= AgentWidgetLimits.dataBytes,
                  let value = try? JSONSerialization.jsonObject(with: plain, options: [.fragmentsAllowed]) else { continue }
            out[String(ref.dropFirst("kv:".count))] = value
        }
        store.saveKVValues(out)
    }

    /// After a reset: drop what the relay no longer has. Revisions are never
    /// forgotten, so a reset cannot bring back anything older than what was shown.
    /// After the last page of a catch-up from scratch: what it did not hold goes.
    private func dropAllBut(wids: Set<String>, kids: Set<String>) {
        guard let key, let ke = held?.ke else { return }
        for w in HeldAgentWidget.all(store) where !wids.contains(key.hid("widget:" + w.id)) { store.remove(w.id) }
        state.values = state.values.filter { kids.contains($0.key) }
        writeValues(key, ke)
        changed()
    }

    private func save() {
        // The widgets read this to say they need to sync again once the limit passes.
        if store.resyncSince() != state.newerKeSince {
            store.saveResyncSince(state.newerKeSince)
            changed()
        }
        guard let stateURL, let data = try? JSONEncoder().encode(state) else { return }
        try? FileManager.default.createDirectory(at: stateURL.deletingLastPathComponent(), withIntermediateDirectories: true)
        try? data.write(to: stateURL, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }
}
