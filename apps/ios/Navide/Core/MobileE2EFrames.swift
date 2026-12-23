import Foundation

// The phone's side of the mobile-e2e/v1 frames: it opens prompts and replies (d2p) and seals and
// signs dispatches and answers (p2d). The AAD is rebuilt from the values this phone keeps or parses,
// never from the frame's text.

/// What this phone keeps of one paired computer for E2E.
extension PairedDesktop {
    /// Pinned: this computer's encKey was verified once; from then on nothing goes or is taken in the clear.
    var isE2EPinned: Bool { e2ePinned == true && desktopEncKey != nil }

    /// The computer's encKey and time as held, for `encKeyUpdate`.
    var heldEncKey: (encKey: String, at: Int64)? {
        guard let desktopEncKey, let desktopEncKeyAt else { return nil }
        return (desktopEncKey, desktopEncKeyAt)
    }

    /// The computer as it is after a roster entry offered `offered`; nil when nothing changes (absent,
    /// bad, or older: a pinned computer keeps the key it has, spec 1.4).
    func taking(_ offered: DesktopEncKey?) -> PairedDesktop? {
        guard let offered else { return nil }
        switch checkDesktopEncKey(offered, deviceId: deviceId, signingKey: signingKey, held: heldEncKey) {
        case .reject:
            return nil
        case .unchanged:
            guard !isE2EPinned else { return nil }
            fallthrough
        case .accept:
            var d = self
            d.desktopEncKey = offered.encKey
            d.desktopEncKeyAt = offered.encKeyAt
            d.e2ePinned = true
            return d
        }
    }
}

/// The fields a plain prompt or reply carries in the clear. A sealed frame that also carries any of
/// them is a downgrade (spec 7.3 case 30), whatever else is wrong with it.
let plainPromptFields = ["title", "body", "options", "allowText", "multiSelect", "allowKeys", "card", "moreOptions"]
let plainReplyFields = ["text"]

/// A sealed `mobile.prompt` opened: the routing fields from the frame, the rest from the box.
/// `desktop` is the pairing's computer (its id and the signing key pinned at pairing).
func openPromptFrame(_ f: JSONObject, phoneId: String, desktop: PairedDesktop, keys: [PhoneE2EKey], now: Int64 = nowMillis()) -> Result<Prompt, E2EFailure> {
    if plainPromptFields.contains(where: { f[$0] != nil }) { return .failure(.plaintextDowngrade) }
    guard let box = E2EBox(json: f["e2e"]), str(f["deviceId"]) == desktop.deviceId, let promptId = str(f["promptId"]), !promptId.isEmpty,
          let paneName = str(f["paneName"]), !paneName.isEmpty, let at = millis(f["at"]) else { return .failure(.badSignature) }
    let workspace = str(f["workspace"]) ?? "", kind = str(f["kind"]) ?? ""
    let context = E2EContext(kind: .prompt, deviceId: desktop.deviceId, phoneId: phoneId, messageId: promptId, workspace: workspace,
                             paneName: paneName, at: at, kid: box.kid, extra: kind)
    switch e2eOpen(box, context: context, keys: keys, signerKey: desktop.signingKey, signature: box.sig) {
    case .failure(let e):
        return .failure(e)
    case .success(var inner):
        guard at <= now + e2eMaxFutureMs else { return .failure(.badSignature) }
        // The routing fields are the frame's (they are in the AAD); nothing else of the frame is read.
        inner["deviceId"] = desktop.deviceId
        inner["workspace"] = workspace
        inner["paneName"] = paneName
        inner["promptId"] = promptId
        inner["kind"] = kind
        guard let prompt = parsePrompt(inner) else { return .failure(.openFailed) }
        return .success(prompt)
    }
}

/// A sealed `mobile.reply` opened; the inner is `{text}`.
func openReplyFrame(_ f: JSONObject, phoneId: String, desktop: PairedDesktop, keys: [PhoneE2EKey], now: Int64 = nowMillis()) -> Result<PaneReply, E2EFailure> {
    if plainReplyFields.contains(where: { f[$0] != nil }) { return .failure(.plaintextDowngrade) }
    guard let box = E2EBox(json: f["e2e"]), str(f["deviceId"]) == desktop.deviceId, let replyId = str(f["replyId"]), !replyId.isEmpty,
          let paneName = str(f["paneName"]), !paneName.isEmpty, let at = millis(f["at"]) else { return .failure(.badSignature) }
    let workspace = str(f["workspace"]) ?? "", inReplyTo = str(f["inReplyTo"]) ?? ""
    let context = E2EContext(kind: .reply, deviceId: desktop.deviceId, phoneId: phoneId, messageId: replyId, workspace: workspace,
                             paneName: paneName, at: at, kid: box.kid, extra: inReplyTo)
    switch e2eOpen(box, context: context, keys: keys, signerKey: desktop.signingKey, signature: box.sig) {
    case .failure(let e):
        return .failure(e)
    case .success(let inner):
        guard at <= now + e2eMaxFutureMs else { return .failure(.badSignature) }
        guard let text = str(inner["text"]) else { return .failure(.openFailed) }
        return .success(PaneReply(replyId: replyId, deviceId: desktop.deviceId, workspace: workspace, paneName: paneName,
                                  inReplyTo: inReplyTo, text: text, at: at))
    }
}

/// A `mobile.dispatch` sealed to the computer's encKey and signed with the phone key (spec 2.4, 2.5).
func sealedDispatchFrame(_ r: DispatchRequest, phoneId: String, sentAt: Int64, desktopEncKey: String, sign: ([UInt8]) -> String,
                         ephemeral: [UInt8]? = nil, nonce: [UInt8]? = nil) throws -> String {
    guard !textTooLong(r.text) else { throw E2EFailure.tooLarge }
    guard let raw = validEncKey(desktopEncKey) else { throw E2EFailure.openFailed }
    let context = E2EContext(kind: .dispatch, deviceId: r.deviceId, phoneId: phoneId, messageId: r.msgKey, workspace: r.workspace,
                             paneName: r.paneName, at: sentAt, kid: e2eKid(raw), extra: r.mode.rawValue)
    let sealed = try e2eSeal(utf8(encodeFrame(["text": r.text])), to: desktopEncKey, context: context, ephemeral: ephemeral, nonce: nonce)
    return encodeFrame([
        "type": "mobile.dispatch",
        "msgKey": r.msgKey,
        "deviceId": r.deviceId,
        "workspace": r.workspace,
        "paneName": r.paneName,
        "mode": r.mode.rawValue,
        "sentAt": sentAt,
        "sig": sign(sealed.signedMessage),
        "e2e": sealed.box.json,
    ])
}

/// The answer's inner: what the v2 answer frame carried in the clear, and the prompt digest.
func answerInner(_ r: AnswerRequest) -> JSONObject {
    var o: JSONObject = ["choice": r.answer.wire, "promptDigest": r.digest]
    switch r.answer {
    case .option:
        o["optionIds"] = r.answer.chosenIds
    case .options(let ids, let text):
        o["optionIds"] = ids
        if let text, !text.isEmpty { o["text"] = text }
    case .text(let text):
        o["text"] = text
    case .keys(let keys):
        o["keys"] = keys
    }
    return o
}

/// A `mobile.prompt.answer` sealed and signed; the AAD names the prompt's workspace and pane as received.
func sealedAnswerFrame(_ r: AnswerRequest, phoneId: String, sentAt: Int64, desktopEncKey: String, sign: ([UInt8]) -> String,
                       ephemeral: [UInt8]? = nil, nonce: [UInt8]? = nil) throws -> String {
    guard let raw = validEncKey(desktopEncKey) else { throw E2EFailure.openFailed }
    let context = E2EContext(kind: .answer, deviceId: r.deviceId, phoneId: phoneId, messageId: r.promptId, workspace: r.workspace,
                             paneName: r.paneName, at: sentAt, kid: e2eKid(raw), extra: "")
    let sealed = try e2eSeal(utf8(encodeFrame(answerInner(r))), to: desktopEncKey, context: context, ephemeral: ephemeral, nonce: nonce)
    return encodeFrame([
        "type": "mobile.prompt.answer",
        "deviceId": r.deviceId,
        "promptId": r.promptId,
        "sentAt": sentAt,
        "sig": sign(sealed.signedMessage),
        "e2e": sealed.box.json,
    ])
}

/// What became of a frame from a computer, before it is shown (spec 1.4): a pinned computer's
/// plain prompt or reply is refused; an unpinned one's is shown marked as not encrypted.
func plainFrameAllowed(from desktop: PairedDesktop?) -> Bool { !(desktop?.isE2EPinned ?? false) }

/// A reason after which the same message is sent once more, under the same msgKey or promptId
/// (spec 2.6): the relay can forge it, so never more than once, and the computer runs it once.
let e2eStaleKeyReason = E2EFailure.staleKey.rawValue

/// The phone-side reason when a pinned computer cannot be reached sealed right now (nothing was sent).
let e2eUnavailableReason = "e2e_unavailable"

/// How long a sealed reply's id is remembered, and the oldest `at` taken (spec 2.6).
let e2eReplyWindowMs: Int64 = 24 * 60 * 60 * 1000
/// How far ahead of this phone's clock a sealed prompt's or reply's `at` may be; later is refused as
/// bad_signature, after the signature is checked (spec 1.6).
let e2eMaxFutureMs: Int64 = 10 * 60 * 1000

/// The replyIds of sealed replies taken in the last 24 hours, on disk, so a reply the relay sends
/// again (after a restart too) is taken once. Kept by time, not by count. Excluded from backups.
struct ReplySeenStore {
    var url: URL = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        .appendingPathComponent("e2e-reply-seen.json")

    /// nil: take it (and it is remembered); otherwise why not: bad_signature (`at` over 10 minutes
    /// ahead), stale (`at` over 24 hours old) or replay.
    func take(replyId: String, at: Int64, now: Int64 = nowMillis()) -> E2EFailure? {
        guard at <= now + e2eMaxFutureMs else { return .badSignature }
        guard at >= now - e2eReplyWindowMs else { return .stale }
        var seen = load().filter { $0.value >= now - e2eReplyWindowMs }
        if seen[replyId] != nil { return .replay }
        // Kept until 24 hours after the later of now and `at`: a reply dated in the future stays
        // remembered for as long as it would still pass the age check above.
        seen[replyId] = max(now, at)
        save(seen)
        return nil
    }

    func load() -> [String: Int64] {
        guard let data = try? Data(contentsOf: url) else { return [:] }
        return (try? JSONDecoder().decode([String: Int64].self, from: data)) ?? [:]
    }

    private func save(_ seen: [String: Int64]) {
        guard let data = try? JSONEncoder().encode(seen) else { return }
        try? FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        try? data.write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
        var u = url
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try? u.setResourceValues(values)
    }

    func clear() { try? FileManager.default.removeItem(at: url) }
}
