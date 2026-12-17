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

/// `{wid, kind, rev, nonce, ct}` as published. One without `nonce` and `ct`
/// could have been made by the relay and is never applied.
struct WidgetEnvelope: Codable, Equatable {
    let wid: String
    let kind: String
    let rev: Int64
    let nonce: String?
    let ct: String?

    init?(json: Any?) {
        guard let o = json as? JSONObject, let wid = str(o["wid"]), let kind = str(o["kind"]),
              ["def", "data", "removed"].contains(kind), let rev = millis(o["rev"]) else { return nil }
        self.wid = wid
        self.kind = kind
        self.rev = rev
        nonce = str(o["nonce"])
        ct = str(o["ct"])
    }

    init(wid: String, kind: String, rev: Int64, nonce: String?, ct: String?) {
        self.wid = wid
        self.kind = kind
        self.rev = rev
        self.nonce = nonce
        self.ct = ct
    }
}

/// A key-value value sealed to the account's data public key: `{kid, rev, epk, nonce, ct}`.
struct WidgetSealedValue: Codable, Equatable {
    let kid: String
    let rev: Int64
    let epk: String
    let nonce: String
    let ct: String

    init?(json: Any?) {
        guard let o = json as? JSONObject, let kid = str(o["kid"]), let rev = millis(o["rev"]),
              let epk = str(o["epk"]), let nonce = str(o["nonce"]), let ct = str(o["ct"]) else { return nil }
        self.init(kid: kid, rev: rev, epk: epk, nonce: nonce, ct: ct)
    }

    init(kid: String, rev: Int64, epk: String, nonce: String, ct: String) {
        self.kid = kid
        self.rev = rev
        self.epk = epk
        self.nonce = nonce
        self.ct = ct
    }
}

/// The data private key under K: `{pub, nonce, ct}`.
struct WidgetDataKeyBlob: Codable, Equatable {
    let pub: String
    let nonce: String
    let ct: String

    init?(json: Any?) {
        guard let o = json as? JSONObject, let pub = str(o["pub"]), let nonce = str(o["nonce"]), let ct = str(o["ct"]) else { return nil }
        self.init(pub: pub, nonce: nonce, ct: ct)
    }

    init(pub: String, nonce: String, ct: String) {
        self.pub = pub
        self.nonce = nonce
        self.ct = ct
    }

    func open(_ k: WidgetContentKey) -> Curve25519.KeyAgreement.PrivateKey? {
        guard let raw = widgetOpen(k.key, nonce: nonce, ct: ct, aad: "navide/widget-datakey/v1\n" + pub),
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
    /// Signed by a computer this phone has not paired with.
    case unknownComputer(String)
    case rejected
}

func widgetSignedMessage(by: String, wid: String, kind: String, rev: Int64, body: String, agent: String) -> [UInt8] {
    utf8(["navide/widget-sig/v1", by, wid, kind, String(rev), sha256hex(body), agent].joined(separator: "\n"))
}

func openWidgetEnvelope(_ e: WidgetEnvelope, key: WidgetContentKey, desktops: [PairedDesktop]) -> WidgetEnvelopeCheck {
    guard let nonce = e.nonce, let ct = e.ct,
          let plain = widgetOpen(key.key, nonce: nonce, ct: ct, aad: "navide/widget/v1\n\(e.wid)\n\(e.kind)\n\(e.rev)"),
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
    guard let desktop = desktops.first(where: { $0.deviceId == by }) else { return .unknownComputer(by) }
    guard verifySignature(publicKey: desktop.signingKey, message: widgetSignedMessage(by: by, wid: e.wid, kind: e.kind, rev: e.rev, body: body, agent: agent),
                          signature: sig) else { return .rejected }
    return .opened(OpenedWidgetEnvelope(id: id, kind: e.kind, body: body, by: by, agent: agent))
}

func widgetKeyRequestMessage(reqId: String, phoneId: String, deviceId: String, xpub: String, sentAt: Int64) -> [UInt8] {
    utf8(["navide/mobile-widget-key/v1", reqId, phoneId, deviceId, xpub, String(sentAt)].joined(separator: "\n"))
}

func widgetKeyGrantMessage(deviceId: String, phoneId: String, reqId: String, xpub: String, epk: String, nonce: String, ct: String) -> [UInt8] {
    utf8(["navide/mobile-widget-key-grant/v1", deviceId, phoneId, reqId, xpub, epk,
          hex(sha256((fromBase64Url(nonce) ?? []) + (fromBase64Url(ct) ?? [])))].joined(separator: "\n"))
}

func widgetKeyInfo(phoneId: String, reqId: String) -> String { "navide/widget-key/v1\n\(phoneId)\n\(reqId)" }

func widgetKVInfo(kid: String, rev: Int64) -> String { "navide/widget-kv/v1\n\(kid)\n\(rev)" }

/// The phone's own `removed` envelope, sealed under K and signed with its pairing key.
func sealWidgetRemoval(id: String, rev: Int64, key: WidgetContentKey, phoneId: String, sign: ([UInt8]) -> String) -> JSONObject? {
    let wid = key.hid("widget:" + id), by = "phone:" + phoneId, body = "{}"
    let sig = sign(widgetSignedMessage(by: by, wid: wid, kind: "removed", rev: rev, body: body, agent: ""))
    guard let payload = try? JSONSerialization.data(withJSONObject: ["id": id, "body": body, "by": by, "agent": "", "sig": sig]),
          let box = try? AES.GCM.seal(payload, using: key.key, authenticating: Data("navide/widget/v1\n\(wid)\nremoved\n\(rev)".utf8)) else { return nil }
    return ["wid": wid, "kind": "removed", "rev": rev, "nonce": toBase64Url(Array(box.nonce)), "ct": toBase64Url(Array(box.ciphertext + box.tag))]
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
}

/// Keeps this phone's agent widgets in step with the account's store. Fed the
/// relay's frames; answers with the frames to send. K is kept in the Keychain
/// by the caller (`loadKey` / `saveKey`), never in the state file.
final class AgentWidgetSync {
    let store: AgentWidgetStore
    private let stateURL: URL?
    private(set) var state: WidgetSyncState
    private var key: WidgetContentKey?
    private let phoneId: String
    private let desktops: () -> [PairedDesktop]
    private let sign: ([UInt8]) -> String
    private let saveKey: ([UInt8]) -> Void
    private let now: () -> Int64
    /// The one open key request; its private half lives only here, in memory.
    private var keyRequest: (reqId: String, deviceId: String, priv: Curve25519.KeyAgreement.PrivateKey)?
    /// Widgets signed by a computer this phone has not paired with, by computer.
    private(set) var unknownComputers: Set<String> = []
    /// Called after anything the widgets show changed.
    var changed: () -> Void = {}

    init(store: AgentWidgetStore = AgentWidgetStore(), phoneId: String, desktops: @escaping () -> [PairedDesktop],
         sign: @escaping ([UInt8]) -> String, loadKey: () -> [UInt8]?, saveKey: @escaping ([UInt8]) -> Void,
         now: @escaping () -> Int64 = { Int64(Date().timeIntervalSince1970 * 1000) }) {
        self.store = store
        stateURL = store.directory?.appendingPathComponent("sync.state")
        state = stateURL.flatMap { try? Data(contentsOf: $0) }.flatMap { try? JSONDecoder().decode(WidgetSyncState.self, from: $0) } ?? WidgetSyncState()
        key = loadKey().flatMap(WidgetContentKey.init)
        self.phoneId = phoneId
        self.desktops = desktops
        self.sign = sign
        self.saveKey = saveKey
        self.now = now
    }

    /// After `mobile.ready`: ask a paired computer for K, or catch up, and send removals again.
    func start() -> [JSONObject] {
        let removes = state.pendingRemoves.keys.sorted().compactMap { state.pendingRemoves[$0].flatMap(parseFrame) }
        guard key != nil else { return keyRequestFrame().map { [$0] } ?? [] }
        return removes + [syncFrame()]
    }

    func handle(_ f: JSONObject) -> [JSONObject] {
        switch str(f["type"]) {
        case "mobile.widgetKey": return takeKey(f)
        case "error":
            if let r = keyRequest, str(f["reqId"]) == r.reqId { keyRequest = nil }
            return []
        case "mobile.widgets":
            guard key != nil, let cursor = millis(f["cursor"]) else { return [] }
            apply(f)
            if flag(f["reset"]) { dropAllBut(f) }
            state.cursor = cursor
            save()
            return []
        case "mobile.widgets.changed":
            guard key != nil, let cursor = millis(f["cursor"]), cursor > state.cursor else { return [] }
            if cursor > state.cursor + 1 { return [syncFrame()] }
            apply(f)
            state.cursor = cursor
            save()
            return []
        case "mobile.widget.remove.accepted":
            if let reqId = str(f["reqId"]), state.pendingRemoves.removeValue(forKey: reqId) != nil { save() }
            return []
        default: return []
        }
    }

    /// Removes a widget from this phone, and returns the frame that tells the
    /// account (nil before this phone has K: it holds no synced widgets then).
    func remove(_ id: String) -> JSONObject? {
        store.remove(id)
        changed()
        guard let key else { return nil }
        let wid = key.hid("widget:" + id)
        let held = ["def", "data", "removed"].compactMap { state.revs["\(wid)/\($0)"] }.max() ?? -1
        let rev = max(now(), held + 1)
        guard let envelope = sealWidgetRemoval(id: id, rev: rev, key: key, phoneId: phoneId, sign: sign) else { return nil }
        state.revs["\(wid)/removed"] = rev
        let reqId = newNonce()
        let frame: JSONObject = ["type": "mobile.widget.remove", "reqId": reqId, "envelope": envelope]
        state.pendingRemoves[reqId] = encodeFrame(frame)
        save()
        return frame
    }

    private func syncFrame() -> JSONObject { ["type": "mobile.widgets.sync", "reqId": newNonce(), "cursor": state.cursor] }

    private func keyRequestFrame() -> JSONObject? {
        guard let desktop = desktops().first else { return nil }
        let priv = Curve25519.KeyAgreement.PrivateKey()
        let xpub = toBase64Url(Array(priv.publicKey.rawRepresentation))
        let reqId = newNonce(), sentAt = now()
        keyRequest = (reqId, desktop.deviceId, priv)
        return ["type": "mobile.widgetKey.request", "reqId": reqId, "deviceId": desktop.deviceId, "xpub": xpub, "sentAt": sentAt,
                "sig": sign(widgetKeyRequestMessage(reqId: reqId, phoneId: phoneId, deviceId: desktop.deviceId, xpub: xpub, sentAt: sentAt))]
    }

    private func takeKey(_ f: JSONObject) -> [JSONObject] {
        guard let r = keyRequest, str(f["reqId"]) == r.reqId, str(f["deviceId"]) == r.deviceId,
              let desktop = desktops().first(where: { $0.deviceId == r.deviceId }),
              let epk = str(f["epk"]), let nonce = str(f["nonce"]), let ct = str(f["ct"]), let sig = str(f["sig"]) else { return [] }
        let xpub = toBase64Url(Array(r.priv.publicKey.rawRepresentation))
        guard verifySignature(publicKey: desktop.signingKey,
                              message: widgetKeyGrantMessage(deviceId: r.deviceId, phoneId: phoneId, reqId: r.reqId, xpub: xpub, epk: epk, nonce: nonce, ct: ct),
                              signature: sig),
              let raw = widgetUnseal(r.priv, epk: epk, nonce: nonce, ct: ct, info: widgetKeyInfo(phoneId: phoneId, reqId: r.reqId)),
              let k = WidgetContentKey(Array(raw)) else { return [] }
        keyRequest = nil
        key = k
        saveKey(Array(raw))
        return start()
    }

    private func apply(_ f: JSONObject) {
        guard let key else { return }
        if let blob = WidgetDataKeyBlob(json: f["dataKey"]) { state.dataKey = blob }
        let envelopes = ((f["envelopes"] as? [Any]) ?? []).compactMap(WidgetEnvelope.init(json:)).sorted { $0.rev < $1.rev }
        for e in envelopes { applyEnvelope(e, key) }
        for v in ((f["values"] as? [Any]) ?? []).compactMap(WidgetSealedValue.init(json:)) where v.rev > (state.values[v.kid]?.rev ?? -1) && v.rev <= now() + widgetRevAhead {
            state.values[v.kid] = v
        }
        writeValues(key)
        changed()
    }

    private func applyEnvelope(_ e: WidgetEnvelope, _ key: WidgetContentKey) {
        let rev = { (kind: String) in self.state.revs["\(e.wid)/\(kind)"] ?? -1 }
        let newest = e.kind == "removed" ? max(rev("def"), rev("data"), rev("removed")) : max(rev(e.kind), rev("removed"))
        guard e.rev > newest, e.rev <= now() + widgetRevAhead else { return }
        switch openWidgetEnvelope(e, key: key, desktops: desktops()) {
        case .rejected: return
        case .unknownComputer(let by): unknownComputers.insert(by); return
        case .opened(let w):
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

    /// Opens the values the held widgets read and writes them by key for the widgets.
    private func writeValues(_ key: WidgetContentKey) {
        guard let priv = state.dataKey?.open(key) else { return }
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
    private func dropAllBut(_ f: JSONObject) {
        guard let key else { return }
        let kept = Set(((f["envelopes"] as? [Any]) ?? []).compactMap { WidgetEnvelope(json: $0) }.filter { $0.kind != "removed" }.map(\.wid))
        for w in HeldAgentWidget.all(store) where !kept.contains(key.hid("widget:" + w.id)) { store.remove(w.id) }
        let values = Set(((f["values"] as? [Any]) ?? []).compactMap { WidgetSealedValue(json: $0)?.kid })
        state.values = state.values.filter { values.contains($0.key) }
        writeValues(key)
        changed()
    }

    private func save() {
        guard let stateURL, let data = try? JSONEncoder().encode(state) else { return }
        try? FileManager.default.createDirectory(at: stateURL.deletingLastPathComponent(), withIntermediateDirectories: true)
        try? data.write(to: stateURL, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }
}
