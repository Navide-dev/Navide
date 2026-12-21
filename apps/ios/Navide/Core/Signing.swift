import Foundation

enum DispatchMode: String, CaseIterable, Codable {
    case queue
    case interrupt
}

struct DispatchFields {
    let msgKey: String
    let phoneId: String
    let deviceId: String
    let workspace: String
    let paneName: String
    let mode: DispatchMode
    let sentAt: Int64
    let text: String
}

/// The exact bytes the phone signs for a dispatch; the desktop rebuilds them.
func dispatchMessage(_ f: DispatchFields) -> [UInt8] {
    utf8([
        "navide/mobile-dispatch/v1",
        f.msgKey,
        f.phoneId,
        f.deviceId,
        f.workspace,
        f.paneName,
        f.mode.rawValue,
        String(f.sentAt),
        sha256hex(f.text),
    ].joined(separator: "\n"))
}

/// How a prompt is answered: one choice, several (multi-select), free text, or raw keys.
enum AnswerChoice: Equatable {
    case option(String)
    /// Multi-select: 0–10 checked ids plus the free-text row (when the prompt allows text); at least one non-empty.
    case options([String], text: String?)
    case text(String)
    case keys([String])

    var wire: String {
        switch self {
        case .option: return "option"
        case .options: return "options"
        case .text: return "text"
        case .keys: return "keys"
        }
    }

    /// The option ids this answer carries (empty for text and keys).
    var chosenIds: [String] {
        switch self {
        case .option(let id): return [id]
        case .options(let ids, _): return ids
        default: return []
        }
    }

    /// The text whose hash is signed: the reply text (also for options), or the keys joined by spaces.
    var payloadText: String {
        switch self {
        case .text(let t): return t
        case .options(_, let t): return t ?? ""
        case .keys(let k): return k.joined(separator: " ")
        case .option: return ""
        }
    }
}

/// Named keys the phone may send; anything else must be one printable character.
let namedKeys = ["Up", "Down", "Left", "Right", "Enter", "Tab", "Space", "Escape", "Backspace"]
let maxKeys = 32
let maxOptions = 10

func isValidKey(_ token: String) -> Bool {
    if namedKeys.contains(token) { return true }
    let scalars = Array(token.unicodeScalars)
    // One code point that is not an ISO control character (U+0000–U+001F, U+007F–U+009F).
    guard scalars.count == 1 else { return false }
    let v = scalars[0].value
    return !(v <= 0x1f || (0x7f...0x9f).contains(v))
}

struct PromptOption: Equatable, Hashable {
    let id: String
    let label: String
}

/// Binds an answer to the prompt the phone displayed: the desktop rebuilds it
/// from what it published and refuses an answer to anything else. `card` is
/// the encoded card and moreOptions (`cardDigestText`), appended after a "\n"
/// only when the prompt carries either; without them the input is unchanged.
func promptDigest(title: String, body: String, options: [PromptOption], multiSelect: Bool, allowText: Bool, allowKeys: Bool,
                  card: String? = nil) -> String {
    let flags = [multiSelect, allowText, allowKeys].map { $0 ? "1" : "0" }.joined()
    let opts = options.map { "\($0.id)\t\($0.label)" }.joined(separator: "\n")
    return sha256hex("\(title)\n\(body)\n\(opts)\n\(flags)" + (card.map { "\n" + $0 } ?? ""))
}

struct AnswerFields {
    let promptId: String
    let phoneId: String
    let deviceId: String
    let sentAt: Int64
    let answer: AnswerChoice
    /// promptDigest() of the prompt as the phone showed it.
    let digest: String
}

/// The exact bytes the phone signs when it answers a prompt (v2).
func answerMessage(_ f: AnswerFields) -> [UInt8] {
    utf8([
        "navide/mobile-answer/v2",
        f.promptId,
        f.phoneId,
        f.deviceId,
        f.answer.wire,
        f.answer.chosenIds.joined(separator: ","),
        String(f.sentAt),
        sha256hex(f.answer.payloadText),
        f.digest,
    ].joined(separator: "\n"))
}

/// Dispatch text limit, matching the server.
let maxTextBytes = 64 * 1024

func textTooLong(_ text: String) -> Bool { text.utf8.count > maxTextBytes }
