import Foundation

enum ConnectionState: Equatable {
    case connecting, online, reconnecting, offline
}

enum DispatchState: String, CaseIterable, Equatable, Codable {
    case pending, delivered, queued, failed, rejected, offline
    /// Set on the phone only: after a restart the computer had no record of it, or was offline.
    case unsure
}

/// One message's state as the computer recorded it (mobile.dispatch.statuses).
struct DispatchStatus: Equatable {
    let msgKey: String
    let state: DispatchState
    var reason: String?
}

/// At most this many msgKeys per mobile.dispatch.status.
let maxStatusKeys = 50

/// The read-only question asked after a restart about messages still shown as sending.
func dispatchStatusFrame(reqId: String, deviceId: String, msgKeys: [String]) -> String {
    encodeFrame(["type": "mobile.dispatch.status", "reqId": reqId, "deviceId": deviceId, "msgKeys": msgKeys])
}

enum TransportEvent: Equatable {
    case state(ConnectionState)
    case roster([DesktopRoster])
    /// A desktop removed this phone: the credentials it approved are void. `deviceId` names
    /// that computer when the relay says so; without it, this connection's own credential.
    case revoked(deviceId: String?)
    /// The relay holds this phone's unpair notice for that computer.
    case unpairAccepted(reqId: String, deviceId: String)
    case dispatch(msgKey: String, state: DispatchState, reason: String?)
    case promptOpened(Prompt)
    case promptCleared(deviceId: String, promptId: String)
    case answer(promptId: String, state: AnswerState, reason: String?)
    case reply(PaneReply)
    /// A prompt or reply sealed to this phone (mobile-e2e/v1), as received: opened by the app,
    /// which holds the computer's pinned keys.
    case sealed(E2EKind, String)
    /// A settings view as received: verified with the paired key before use.
    case settingsView(SignedView)
    /// A verified catalog; `reqId` is the read it answers.
    case settingsCatalog(SettingsCatalog, reqId: String)
    /// Pushed changes, or the answer to a re-read (`reread`).
    case settingsChanged(deviceId: String, rev: Int64, items: [SettingUpdate], reread: Bool, reqId: String)
    case settingsResult(SettingsResult)
    case confirmOpened(ConfirmCard)
    case confirmCleared(deviceId: String, confirmId: String, outcome: String)
    /// The computer's record of messages asked about after a restart.
    case dispatchStatuses(reqId: String, items: [DispatchStatus])
    /// A frame for the agent widget sync, as received (`mobile.ready` included).
    case widget(String)
}

/// Frames the agent widget sync reads; errors go to it too, and it ignores reqIds it never sent.
func isWidgetFrame(_ f: JSONObject) -> Bool {
    switch str(f["type"]) {
    case "mobile.ready", "mobile.widgets", "mobile.widgets.changed", "mobile.widgetKey", "mobile.widget.remove.accepted",
         "mobile.widgets.quota", "mobile.widgets.quotaFull", "error":
        return true
    default:
        return false
    }
}

struct AnswerRequest {
    let deviceId: String
    let promptId: String
    let answer: AnswerChoice
    /// promptDigest() of the prompt being answered.
    let digest: String
    /// The prompt's workspace and pane as received (in the E2E AAD).
    var workspace = ""
    var paneName = ""
    /// The computer's pinned encKey: set, the answer is sealed to it and never sent in the clear.
    var encKey: String? = nil
}

struct DispatchRequest {
    let msgKey: String
    let deviceId: String
    let workspace: String
    let paneName: String
    let text: String
    let mode: DispatchMode
    /// The computer's pinned encKey: set, the text is sealed to it and never sent in the clear.
    var encKey: String? = nil
}

enum PairErrorCode: String, Error {
    case rateLimited = "rate-limited"
    case invalidCode = "invalid-code"
    case expired
    /// The request was not answered on the computer in time.
    case timedOut = "timed-out"
    /// The computer the code came from is not online right now.
    case desktopOffline = "desktop-offline"
    case rejected
    /// The code check failed on the computer; the offer is used up, so a new code is needed.
    case badProof = "bad-proof"
    case badApproval = "bad-approval"
    /// The computer's Navide is too old for this app; the approval is not stored.
    case desktopTooOld = "desktop-too-old"
    case network
    /// The phone key could not be read (for example the phone is locked).
    case keyUnavailable = "key-unavailable"
    /// The account already has as many phones as the relay allows; the code is not used up.
    case phoneLimit = "phone-limit"
}

/// mobile.pair.rejected: "bad_proof" when the code check failed; "declined", or no reason, otherwise.
func pairRejectedCode(_ reason: String?) -> PairErrorCode { reason == "bad_proof" ? .badProof : .rejected }

/// The phone-side reason when nothing was sent because the key could not be read.
let keyUnavailableReason = "key_unavailable"

private let pairErrors: [String: PairErrorCode] = [
    "rate_limited": .rateLimited,
    "invalid_code": .invalidCode,
    "expired": .expired,
    "desktop_offline": .desktopOffline,
    "phone_limit": .phoneLimit,
]

/// An error frame as a pairing failure. `expired` after the request was
/// accepted means nobody answered it on the computer, not a stale code.
func pairErrorCode(_ code: String?, accepted: Bool) -> PairErrorCode {
    let mapped = code.flatMap { pairErrors[$0] } ?? .network
    return mapped == .expired && accepted ? .timedOut : mapped
}

/// Exponential backoff with full jitter: 1s, 2s, 4s ... capped at 30s (milliseconds).
func reconnectDelay(attempt: Int, random: () -> Double = { Double.random(in: 0..<1) }) -> Int64 {
    let ceiling = min(30_000.0, 1_000.0 * Double(1 << min(attempt, 5)))
    return Int64((500 + random() * (ceiling - 500)).rounded())
}

/// Only an encrypted connection is accepted. A development build may also use
/// ws:// so it can reach a server running on the developer's own machine.
func isAllowedServerUrl(_ url: String, dev: Bool) -> Bool { url.hasPrefix("wss://") || (dev && url.hasPrefix("ws://")) }

func parseRoster(_ raw: Any?) -> [DesktopRoster] {
    guard let list = raw as? [Any] else { return [] }
    return list.compactMap { d in
        guard let r = d as? JSONObject, let deviceId = str(r["deviceId"]), let panes = r["panes"] as? [Any] else { return nil }
        return DesktopRoster(deviceId: deviceId, deviceName: str(r["deviceName"]) ?? deviceId, panes: panes.compactMap(pickPaneSummary),
                             navideVersion: str(r["navideVersion"]), mobileProtocol: mobileProtocolValue(r["mobileProtocol"]),
                             e2e: parseDesktopEncKey(r["e2e"]))
    }
}

private let answerStates: [String: AnswerState] = [
    "delivered": .delivered,
    "gone": .gone,
    "rejected": .rejected,
    // The server says desktop_offline; the app calls that state offline.
    "desktop_offline": .offline,
    "offline": .offline,
]

/// What a session frame means to the app, or nil for frames it ignores.
func sessionEvent(_ f: JSONObject, now: Int64 = nowMillis()) -> TransportEvent? {
    let type = str(f["type"])
    switch type {
    case "mobile.ready":
        return .state(.online)
    case "mobile.roster":
        return .roster(parseRoster(f["desktops"]))
    case "mobile.revoked":
        return .revoked(deviceId: str(f["deviceId"]))
    case "mobile.unpair.accepted":
        guard let reqId = str(f["reqId"]), let deviceId = str(f["deviceId"]) else { return nil }
        return .unpairAccepted(reqId: reqId, deviceId: deviceId)
    case "mobile.dispatch.result":
        guard let msgKey = str(f["msgKey"]),
              let state = DispatchState(rawValue: str(f["state"]) ?? ""), state != .offline, state != .unsure else { return nil }
        return .dispatch(msgKey: msgKey, state: state, reason: str(f["reason"]))
    case "mobile.prompt":
        if f["e2e"] != nil { return .sealed(.prompt, encodeFrame(f)) }
        return parsePrompt(f).map { p in
            var p = p
            p.plain = true
            return .promptOpened(p)
        }
    case "mobile.prompt.cleared":
        guard let deviceId = str(f["deviceId"]), let promptId = str(f["promptId"]) else { return nil }
        return .promptCleared(deviceId: deviceId, promptId: promptId)
    case "mobile.prompt.answer.result":
        guard let promptId = str(f["promptId"]), let state = answerStates[str(f["state"]) ?? ""] else { return nil }
        return .answer(promptId: promptId, state: state, reason: str(f["reason"]))
    case "mobile.dispatch.statuses":
        guard let reqId = str(f["reqId"]) else { return nil }
        let items: [DispatchStatus] = ((f["items"] as? [Any]) ?? []).compactMap { o in
            guard let r = o as? JSONObject, let msgKey = str(r["msgKey"]), let word = str(r["state"]) else { return nil }
            if word == "unknown" { return DispatchStatus(msgKey: msgKey, state: .unsure) }
            guard let state = DispatchState(rawValue: word), [.delivered, .queued, .failed, .rejected].contains(state) else { return nil }
            return DispatchStatus(msgKey: msgKey, state: state, reason: str(r["reason"]))
        }
        return .dispatchStatuses(reqId: reqId, items: items)
    case "mobile.reply":
        if f["e2e"] != nil { return .sealed(.reply, encodeFrame(f)) }
        let replyId = str(f["replyId"]) ?? "", deviceId = str(f["deviceId"]) ?? "", paneName = str(f["paneName"]) ?? ""
        guard let text = str(f["text"]), !replyId.isEmpty, !deviceId.isEmpty, !paneName.isEmpty else { return nil }
        return .reply(PaneReply(
            replyId: replyId,
            deviceId: deviceId,
            workspace: str(f["workspace"]) ?? "",
            paneName: paneName,
            inReplyTo: str(f["inReplyTo"]) ?? "",
            text: text,
            at: millis(f["at"]) ?? now,
            plain: true
        ))
    case "error":
        if let promptId = str(f["promptId"]) {
            return .answer(promptId: promptId, state: .failed, reason: primitiveText(f["code"]))
        }
        if let msgKey = str(f["msgKey"]) {
            let code = str(f["code"]) ?? "bad_request"
            return .dispatch(msgKey: msgKey, state: code == "desktop_offline" ? .offline : .failed, reason: code)
        }
        return settingsEvent(f)
    default:
        return settingsEvent(f)
    }
}

/// A primitive's text (strings, numbers, booleans), empty otherwise.
private func primitiveText(_ v: Any?) -> String {
    if let s = v as? String { return s }
    if let n = v as? NSNumber { return CFGetTypeID(n) == CFBooleanGetTypeID() ? (n.boolValue ? "true" : "false") : n.stringValue }
    return ""
}

/// The phone's preferred language as a BCP 47 tag (at most 35 characters), sent in
/// `mobile.hello` so the desktop writes the text it generates for prompts in it.
func helloLocale(_ preferred: [String] = Locale.preferredLanguages) -> String? {
    guard let tag = preferred.first, !tag.isEmpty else { return nil }
    return String(tag.prefix(35))
}

/// Every mobile.reply is acknowledged, repeats included (the server resends unacknowledged
/// replies after each mobile.ready; the app keeps one copy per replyId).
func replyAckFrame(for f: JSONObject) -> String? {
    guard str(f["type"]) == "mobile.reply", let replyId = str(f["replyId"]), !replyId.isEmpty else { return nil }
    return encodeFrame(["type": "mobile.reply.ack", "replyId": replyId])
}

/// `accountToken`: the phone's own Navide Cloud sign-in (or a token still to be logged out).
/// `e2e`: the E2E capability and key for this pairing (`e2eHelloFields`), on every hello.
func helloFrame(phoneId: String, token: String, locale: String?, accountToken: String? = nil, e2e: JSONObject? = nil) -> String {
    var f: JSONObject = ["type": "mobile.hello", "phoneId": phoneId, "token": token, "mobileProtocol": phoneMobileProtocol]
    for (k, v) in e2e ?? [:] { f[k] = v }
    if let phoneAppVersion { f["appVersion"] = phoneAppVersion }
    if let locale { f["locale"] = locale }
    if let accountToken { f["accountToken"] = accountToken }
    return encodeFrame(f)
}

func dispatchFrame(_ r: DispatchRequest, sentAt: Int64, sig: String) -> String {
    encodeFrame([
        "type": "mobile.dispatch",
        "msgKey": r.msgKey,
        "deviceId": r.deviceId,
        "workspace": r.workspace,
        "paneName": r.paneName,
        "text": r.text,
        "mode": r.mode.rawValue,
        "sentAt": sentAt,
        "sig": sig,
    ])
}

func answerFrame(_ r: AnswerRequest, sentAt: Int64, sig: String) -> String {
    var f: JSONObject = [
        "type": "mobile.prompt.answer",
        "deviceId": r.deviceId,
        "promptId": r.promptId,
        "choice": r.answer.wire,
        "sentAt": sentAt,
        "sig": sig,
    ]
    switch r.answer {
    case .option:
        f["optionIds"] = r.answer.chosenIds
    case .options(let ids, let text):
        f["optionIds"] = ids
        if let text, !text.isEmpty { f["text"] = text }
    case .text(let text):
        f["text"] = text
    case .keys(let keys):
        f["keys"] = keys
    }
    return encodeFrame(f)
}
