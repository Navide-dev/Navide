import Foundation

enum AwaitingKind: String, Equatable {
    case permission
    case question
}

/// The pane summary a paired phone receives. These five fields are the whole
/// contract: the app must not depend on anything else a roster frame carries.
struct PaneSummary: Equatable {
    /// The pane's name as shown in the desktop sidebar.
    var name: String
    /// Which CLI runs in the pane (e.g. "claude", "codex").
    var agentKey: String
    /// The desktop's own status word for the pane.
    var status: String
    /// Set while the pane is waiting on the user.
    var awaitingKind: AwaitingKind?
    /// The workspace folder name (never the full path).
    var workspace: String
}

struct DesktopRoster: Equatable {
    let deviceId: String
    let deviceName: String
    let panes: [PaneSummary]
    /// The computer's Navide version, shown only (protocol.md "Version handshake").
    var navideVersion: String? = nil
    var mobileProtocol: Int? = nil
    /// The computer's published E2E key (`e2e`), as received: checked against the pinned signing key before use.
    var e2e: DesktopEncKey? = nil

    /// Every pane arrives as `disconnected` while the computer is offline.
    var offline: Bool { !panes.isEmpty && panes.allSatisfy { $0.status == "disconnected" } }

    /// Navide on this computer is older than this app needs. An offline computer with no
    /// `mobileProtocol` is only offline: the relay may not have seen it since it learned the field.
    var needsUpdate: Bool { mobileProtocol == nil && offline ? false : desktopTooOld(mobileProtocol) }
}

/// How the app groups the desktop's many status words.
enum PaneState: Equatable {
    case busy, attention, idle, offline
}

private let busyStatuses: Set<String> = ["running", "starting"]
private let offlineStatuses: Set<String> = ["disconnected", "exited", "stopped", "error"]

func paneState(_ pane: PaneSummary) -> PaneState {
    if pane.awaitingKind != nil || pane.status == "awaiting" { return .attention }
    if busyStatuses.contains(pane.status) { return .busy }
    if offlineStatuses.contains(pane.status) { return .offline }
    return .idle
}

/// Identity of a pane within one desktop. Panes carry no id on the wire.
func paneKey(_ deviceId: String, _ pane: PaneSummary) -> String { "\(deviceId)\u{0}\(pane.workspace)\u{0}\(pane.name)" }

/// Keeps exactly the five contract fields, dropping anything else.
func pickPaneSummary(_ raw: Any?) -> PaneSummary? {
    guard let r = raw as? JSONObject, let name = str(r["name"]), let status = str(r["status"]) else { return nil }
    return PaneSummary(
        name: name,
        agentKey: str(r["agentKey"]) ?? "",
        status: status,
        awaitingKind: str(r["awaitingKind"]).flatMap(AwaitingKind.init(rawValue:)),
        workspace: str(r["workspace"]) ?? ""
    )
}

/// A pane waiting on the user, as the phone receives it.
struct Prompt: Equatable {
    let deviceId: String
    let workspace: String
    let paneName: String
    let promptId: String
    let kind: AwaitingKind
    let title: String
    let body: String
    let options: [PromptOption]
    let allowText: Bool
    /// Options are checkboxes: pick several, then send.
    let multiSelect: Bool
    /// The phone may send raw keys when no option fits.
    let allowKeys: Bool
    /// The computer's plain-words card; nil from older computers. In `digest` when present.
    var card: PermissionCard? = nil
    /// The choices kept behind "More options", by ids in `options`; nil when not sent. In `digest` when present.
    var moreOptions: [PromptOption]? = nil
    /// Came in the clear (not sealed to this phone): marked as not encrypted.
    var plain = false
    /// Sealed, but it could not be opened on this phone: only a notice is shown, and it cannot be answered.
    var unreadable = false

    /// What an answer to this prompt signs, so the desktop can refuse an answer to anything else.
    var digest: String {
        promptDigest(title: title, body: body, options: options, multiSelect: multiSelect, allowText: allowText, allowKeys: allowKeys,
                     card: cardDigestText(card, moreOptions))
    }
}

enum AnswerState: Equatable {
    case pending, delivered, gone, rejected, offline, failed
    /// Set on the phone only: no result came in time. It can be answered again (the computer takes one).
    case uncertain
}

/// Keeps only well-formed prompt frames; anything else is dropped.
func parsePrompt(_ raw: JSONObject) -> Prompt? {
    guard let deviceId = str(raw["deviceId"]), !deviceId.isEmpty,
          let paneName = str(raw["paneName"]), !paneName.isEmpty,
          let promptId = str(raw["promptId"]), !promptId.isEmpty else { return nil }
    let options: [PromptOption] = ((raw["options"] as? [Any]) ?? []).compactMap { o in
        guard let r = o as? JSONObject, let id = str(r["id"]), let label = str(r["label"]) else { return nil }
        return PromptOption(id: id, label: label)
    }
    return Prompt(
        deviceId: deviceId,
        workspace: str(raw["workspace"]) ?? "",
        paneName: paneName,
        promptId: promptId,
        kind: str(raw["kind"]) == "question" ? .question : .permission,
        title: str(raw["title"]) ?? "",
        body: str(raw["body"]) ?? "",
        options: options,
        allowText: flag(raw["allowText"]),
        multiSelect: flag(raw["multiSelect"]),
        allowKeys: flag(raw["allowKeys"]),
        card: parsePermissionCard(raw),
        moreOptions: parseMoreOptions(raw)
    )
}

/// A pane's reply to something this phone sent it.
struct PaneReply: Equatable, Codable {
    let replyId: String
    let deviceId: String
    let workspace: String
    let paneName: String
    /// The dispatch msgKey it answers, or empty.
    let inReplyTo: String
    let text: String
    let at: Int64
    /// Came in the clear: marked as not encrypted. Nil (sealed or from the demo) in older items too.
    var plain: Bool? = nil
    /// Sealed, but it could not be opened on this phone: only a notice is shown.
    var unreadable: Bool? = nil
}

let maxReplies = 100

/// Keeps each replyId once, newest first, at most `max`.
func addReply(_ list: [PaneReply], _ reply: PaneReply, max: Int = maxReplies) -> [PaneReply] {
    if list.contains(where: { $0.replyId == reply.replyId }) { return list }
    return Array(([reply] + list).prefix(max))
}

/// One line of a pane's conversation: something this phone sent, or the pane's reply.
enum ConversationItem<T> {
    case sent(key: String, at: Int64, message: T)
    case reply(PaneReply)

    var key: String {
        switch self {
        case .sent(let key, _, _): return key
        case .reply(let r): return "reply:\(r.replyId)"
        }
    }

    var at: Int64 {
        switch self {
        case .sent(_, let at, _): return at
        case .reply(let r): return r.at
        }
    }
}

/// Newest first. A reply never sorts before the message it answers: its time is
/// the computer's clock and the message's this phone's, so a quick reply could
/// otherwise read as older than its question when the two clocks differ.
/// Ties keep sent items before replies, like a stable sort of the joined list.
func conversation<T>(_ sent: [T], _ replies: [PaneReply], key: (T) -> String, at: (T) -> Int64) -> [ConversationItem<T>] {
    let sentAt = Dictionary(sent.map { (key($0), at($0)) }, uniquingKeysWith: { first, _ in first })
    func order(_ item: ConversationItem<T>) -> Int64 {
        guard case .reply(let r) = item, let asked = sentAt[r.inReplyTo] else { return item.at }
        return max(item.at, asked &+ 1)
    }
    let all: [ConversationItem<T>] = sent.map { .sent(key: key($0), at: at($0), message: $0) } + replies.map { .reply($0) }
    return all.enumerated().map { ($0.offset, $0.element, order($0.element)) }.sorted { a, b in
        a.2 != b.2 ? a.2 > b.2 : a.0 < b.0
    }.map(\.1)
}

/// The replies that belong to one pane.
func repliesFor(_ replies: [PaneReply], deviceId: String, workspace: String, paneName: String) -> [PaneReply] {
    replies.filter { $0.deviceId == deviceId && $0.workspace == workspace && $0.paneName == paneName }
}
