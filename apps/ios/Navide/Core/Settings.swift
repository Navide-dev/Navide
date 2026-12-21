import Foundation

// The computer's settings as the phone sees them (protocol.md, "Settings (v2)").

/// A setting's value as it travels: JSON null, a bool, an integer, a string, or a list of strings (a row order).
enum SettingValue: Equatable {
    case null
    case bool(Bool)
    case int(Int64)
    case string(String)
    case strings([String])

    init?(json raw: Any?) {
        switch raw {
        case nil, is NSNull: self = .null
        case let n as NSNumber where CFGetTypeID(n) == CFBooleanGetTypeID(): self = .bool(n.boolValue)
        case let n as NSNumber:
            guard let i = millis(n) else { return nil }
            self = .int(i)
        case let s as String: self = .string(s)
        case let a as [Any]:
            let list = a.compactMap { $0 as? String }
            guard list.count == a.count else { return nil }
            self = .strings(list)
        default: return nil
        }
    }

    var jsonObject: Any {
        switch self {
        case .null: return NSNull()
        case .bool(let b): return b
        case .int(let i): return i
        case .string(let s): return s
        case .strings(let l): return l
        }
    }

    /// The value as JSON text, the `valueJson` a set frame carries and signs.
    var jsonText: String {
        let data = try? JSONSerialization.data(withJSONObject: [jsonObject], options: [.fragmentsAllowed, .withoutEscapingSlashes])
        let text = data.flatMap { String(data: $0, encoding: .utf8) } ?? "[null]"
        return String(text.dropFirst().dropLast())
    }

    var boolValue: Bool? { if case .bool(let b) = self { return b } else { return nil } }
    var intValue: Int64? { if case .int(let i) = self { return i } else { return nil } }
    var stringValue: String? { if case .string(let s) = self { return s } else { return nil } }
}

enum SettingType: String {
    case bool, `enum`, int, limit, text, color, state, action, list
}

enum SettingTier: String {
    case a, b, c
}

struct SettingOption: Equatable {
    let value: String
    let label: String
    /// Colors only.
    var hex: String?
}

/// An action on one row of a list.
struct RowAction: Equatable {
    let actionId: String
    let label: String
    var confirmText: String?
    /// The computer marks an action that cannot be undone: shown in red.
    var destructive = false
}

struct SettingRow: Equatable {
    let rowId: String
    let label: String
    var detail: String?
    var values: [String: SettingValue]
    var actions: [RowAction]
}

/// Something an action can be run on, e.g. a file to share: title, kind and time only.
struct SettingChoice: Equatable {
    let value: String
    let label: String
    var kind: String?
    var modifiedAt: Int64?
}

struct SettingItem: Equatable {
    let id: String
    let label: String
    var help: String?
    let type: SettingType
    var value: SettingValue
    var writable: Bool
    let tier: SettingTier
    var options: [SettingOption] = []
    var min: Int64?
    var max: Int64?
    var unit: String?
    var nullable = false
    var words: [SettingOption] = []
    var maxLength: Int?
    var confirmText: String?
    var actionId: String?
    /// An action the computer marks as one that cannot be undone: shown in red.
    var destructive = false
    var rows: [SettingRow] = []
    var reorder = false
    var fields: [SettingItem] = []
    var choices: [SettingChoice] = []
}

struct SettingGroup: Equatable {
    let id: String
    let label: String
    var items: [SettingItem]
}

struct SettingSection: Equatable {
    let id: String
    let label: String
    var groups: [SettingGroup]
}

struct SettingsCatalog: Equatable {
    let deviceId: String
    var rev: Int64
    var sections: [SettingSection]
}

/// A changed value pushed by the computer or re-read with mobile.settings.get.
/// The id a set frame uses for one field of a list row (with the row's rowId).
func rowFieldId(_ listId: String, _ fieldId: String) -> String { "\(listId).\(fieldId)" }

struct SettingUpdate: Equatable {
    let id: String
    let value: SettingValue
    let writable: Bool
    var rows: [SettingRow]?
}

private func parseOptions(_ raw: Any?) -> [SettingOption] {
    let list = raw as? [Any] ?? []
    return list.compactMap { o -> SettingOption? in
        guard let r = o as? JSONObject, let value = str(r["value"]), let label = str(r["label"]) else { return nil }
        return SettingOption(value: value, label: label, hex: str(r["hex"]))
    }
}

private func parseRows(_ raw: Any?) -> [SettingRow] {
    ((raw as? [Any]) ?? []).compactMap { o in
        guard let r = o as? JSONObject, let rowId = str(r["rowId"]), !rowId.isEmpty, let label = str(r["label"]) else { return nil }
        var values: [String: SettingValue] = [:]
        for (k, v) in (r["values"] as? JSONObject) ?? [:] {
            if let sv = SettingValue(json: v) { values[k] = sv }
        }
        let actions: [RowAction] = ((r["actions"] as? [Any]) ?? []).compactMap { a in
            guard let o = a as? JSONObject, let id = str(o["actionId"]), !id.isEmpty, let label = str(o["label"]) else { return nil }
            return RowAction(actionId: id, label: label, confirmText: str(o["confirmText"]), destructive: flag(o["destructive"]))
        }
        return SettingRow(rowId: rowId, label: label, detail: str(r["detail"]), values: values, actions: actions)
    }
}

/// One item, or nil when it is malformed or of a type this app does not know.
func parseSettingItem(_ raw: Any?) -> SettingItem? {
    guard let r = raw as? JSONObject, let id = str(r["id"]), !id.isEmpty, let label = str(r["label"]),
          let type = SettingType(rawValue: str(r["type"]) ?? "") else { return nil }
    let tier = SettingTier(rawValue: str(r["tier"]) ?? "") ?? .c
    // Anything not plainly writable is read-only; a state never is.
    let writable = flag(r["writable"]) && tier != .c && type != .state
    var item = SettingItem(id: id, label: label, help: str(r["help"]), type: type, value: SettingValue(json: r["value"]) ?? .null, writable: writable, tier: tier)
    item.options = parseOptions(r["options"])
    item.min = millis(r["min"])
    item.max = millis(r["max"])
    item.unit = str(r["unit"])
    item.nullable = flag(r["nullable"])
    item.words = parseOptions(r["words"])
    item.maxLength = millis(r["maxLength"]).map { Int($0) }
    item.confirmText = str(r["confirmText"])
    item.actionId = str(r["actionId"])
    item.destructive = flag(r["destructive"])
    item.rows = parseRows(r["rows"])
    item.reorder = flag(r["reorder"])
    item.fields = ((r["fields"] as? [Any]) ?? []).compactMap(parseSettingItem)
    item.choices = ((r["choices"] as? [Any]) ?? []).compactMap { o in
        guard let c = o as? JSONObject, let value = str(c["value"]), let label = str(c["label"]) else { return nil }
        return SettingChoice(value: value, label: label, kind: str(c["kind"]), modifiedAt: millis(c["modifiedAt"]))
    }
    if type == .action && (item.actionId ?? "").isEmpty { return nil }
    return item
}

func parseCatalog(_ f: JSONObject) -> SettingsCatalog? {
    guard let deviceId = str(f["deviceId"]), let rev = millis(f["rev"]), let sections = f["sections"] as? [Any] else { return nil }
    return SettingsCatalog(deviceId: deviceId, rev: rev, sections: sections.compactMap { s in
        guard let r = s as? JSONObject, let id = str(r["id"]), let label = str(r["label"]) else { return nil }
        let groups: [SettingGroup] = ((r["groups"] as? [Any]) ?? []).compactMap { g in
            guard let gr = g as? JSONObject, let gid = str(gr["id"]) else { return nil }
            return SettingGroup(id: gid, label: str(gr["label"]) ?? "", items: ((gr["items"] as? [Any]) ?? []).compactMap(parseSettingItem))
        }.filter { !$0.items.isEmpty }
        return groups.isEmpty ? nil : SettingSection(id: id, label: label, groups: groups)
    })
}

func parseSettingUpdates(_ raw: Any?) -> [SettingUpdate] {
    ((raw as? [Any]) ?? []).compactMap { o in
        guard let r = o as? JSONObject, let id = str(r["id"]), let value = SettingValue(json: r["value"]) else { return nil }
        return SettingUpdate(id: id, value: value, writable: flag(r["writable"]), rows: r["rows"] == nil ? nil : parseRows(r["rows"]))
    }
}

extension SettingsCatalog {
    /// The catalog with pushed values applied. Read-only items stay read-only.
    func applying(_ updates: [SettingUpdate], rev: Int64) -> SettingsCatalog {
        var c = self
        c.rev = rev
        let byId = Dictionary(updates.map { ($0.id, $0) }, uniquingKeysWith: { _, last in last })
        for s in c.sections.indices {
            for g in c.sections[s].groups.indices {
                for i in c.sections[s].groups[g].items.indices {
                    let item = c.sections[s].groups[g].items[i]
                    guard let u = byId[item.id] else { continue }
                    c.sections[s].groups[g].items[i].value = u.value
                    c.sections[s].groups[g].items[i].writable = u.writable && item.tier != .c && item.type != .state
                    if let rows = u.rows { c.sections[s].groups[g].items[i].rows = rows }
                }
            }
        }
        return c
    }

    func item(_ id: String) -> SettingItem? {
        for s in sections { for g in s.groups { if let i = g.items.first(where: { $0.id == id }) { return i } } }
        return nil
    }
}

/// A change waiting for the user's decision, as their private chat would get it.
struct ConfirmCard: Equatable {
    let deviceId: String
    let confirmId: String
    let title: String
    let body: String
    let items: [SettingOption]
    let expiresAt: Int64
    /// A change card with more than one item: the user may untick some before approving.
    var selectable = false
    /// Approving runs something that cannot be undone: Approve is red. Signed only along with `wording`.
    var destructive = false
    /// Decided on the computer only: shown, never answered from the phone. Not signed.
    var noticeOnly = false
    /// The computer's wording: warning, button text, who asked, destination. In `digest` when it has any.
    var wording = ConfirmWording()

    /// Whether `selected` may go with an approval of this card: at least one,
    /// no repeats, each one of the card's items.
    func allows(_ selected: [String]) -> Bool {
        selectable && !selected.isEmpty && Set(selected).count == selected.count && Set(selected).isSubset(of: items.map(\.value))
    }

    /// Whether Approve is on: a card with nothing to pick (revoke-all and other
    /// one-shot confirms) always can; a selectable card needs one item ticked.
    func canApprove(unticked: Set<String>) -> Bool {
        !selectable || items.contains { !unticked.contains($0.value) }
    }

    /// What goes in `selected` for an approval of these items: in card order,
    /// or nil when they are all of them (a plain approval).
    func selection(_ selected: [String]) -> [String]? {
        let ordered = items.map(\.value).filter(selected.contains)
        return ordered.count == items.count ? nil : ordered
    }

    /// What an answer signs; the computer rebuilds it from the card it sent.
    var digest: String {
        sha256hex(title + "\n" + body + "\n" + items.map { $0.value + "\t" + $0.label }.joined(separator: "\n") + "\n" + String(expiresAt)
                  + (confirmWordingDigestText(wording, destructive: destructive).map { "\n" + $0 } ?? ""))
    }
}

func parseConfirm(_ f: JSONObject) -> ConfirmCard? {
    guard let deviceId = str(f["deviceId"]), !deviceId.isEmpty, let confirmId = str(f["confirmId"]), !confirmId.isEmpty,
          let title = str(f["title"]), let expiresAt = millis(f["expiresAt"]) else { return nil }
    let items: [SettingOption] = ((f["items"] as? [Any]) ?? []).compactMap { o in
        guard let r = o as? JSONObject, let id = str(r["id"]), let label = str(r["label"]) else { return nil }
        return SettingOption(value: id, label: label)
    }
    // Only a JSON true counts.
    let noticeOnly = (f["noticeOnly"] as? NSNumber).map { isBool($0) && $0.boolValue } ?? false
    return ConfirmCard(deviceId: deviceId, confirmId: confirmId, title: title, body: str(f["body"]) ?? "", items: items, expiresAt: expiresAt,
                       selectable: !noticeOnly && flag(f["selectable"]) && items.count > 1,
                       // Only a JSON true counts.
                       destructive: (f["destructive"] as? NSNumber).map { isBool($0) && $0.boolValue } ?? false,
                       noticeOnly: noticeOnly,
                       wording: parseConfirmWording(f))
}

// MARK: - Signed messages

func settingsSetMessage(reqId: String, phoneId: String, deviceId: String, id: String, rowId: String, sentAt: Int64, valueJson: String) -> [UInt8] {
    utf8(["navide/mobile-settings-set/v1", reqId, phoneId, deviceId, id, rowId, String(sentAt), sha256hex(valueJson)].joined(separator: "\n"))
}

func settingsActionMessage(reqId: String, phoneId: String, deviceId: String, actionId: String, rowId: String, sentAt: Int64, argsJson: String) -> [UInt8] {
    utf8(["navide/mobile-settings-action/v1", reqId, phoneId, deviceId, actionId, rowId, String(sentAt), sha256hex(argsJson)].joined(separator: "\n"))
}

enum ConfirmDecision: String {
    case approve, reject
}

/// v1 without `selected` (every item); v2 with the item ids chosen, in the order sent.
func confirmMessage(confirmId: String, phoneId: String, deviceId: String, decision: ConfirmDecision, sentAt: Int64, digest: String,
                    selected: [String]? = nil) -> [UInt8] {
    guard let selected else {
        return utf8(["navide/mobile-confirm/v1", confirmId, phoneId, deviceId, decision.rawValue, String(sentAt), digest].joined(separator: "\n"))
    }
    return utf8(["navide/mobile-confirm/v2", confirmId, phoneId, deviceId, decision.rawValue, String(sentAt), digest,
                 selected.joined(separator: ",")].joined(separator: "\n"))
}

// MARK: - Requests, results and frames

/// What the phone asks of a computer's settings.
enum SettingsRequest: Equatable {
    case list(reqId: String, deviceId: String)
    case set(reqId: String, deviceId: String, id: String, rowId: String, value: SettingValue)
    case action(reqId: String, deviceId: String, actionId: String, rowId: String, argsJson: String = "{}")
    /// `selected` only with an approval the card `allows`; nil approves every item.
    case confirm(reqId: String, card: ConfirmCard, decision: ConfirmDecision, selected: [String]? = nil)

    var reqId: String {
        switch self {
        case .list(let r, _), .set(let r, _, _, _, _), .action(let r, _, _, _, _), .confirm(let r, _, _, _): return r
        }
    }

    var deviceId: String {
        switch self {
        case .list(_, let d), .set(_, let d, _, _, _), .action(_, let d, _, _, _): return d
        case .confirm(_, let card, _, _): return card.deviceId
        }
    }

    var signed: Bool { if case .list = self { return false } else { return true } }

    /// The frame for this request; `phoneId` and `sign` are needed for every request but a list.
    func frame(phoneId: String, sentAt: Int64, sign: ([UInt8]) -> String) -> String {
        switch self {
        case .list(let reqId, let deviceId):
            return encodeFrame(["type": "mobile.settings.list", "reqId": reqId, "deviceId": deviceId])
        case .set(let reqId, let deviceId, let id, let rowId, let value):
            let valueJson = value.jsonText
            let sig = sign(settingsSetMessage(reqId: reqId, phoneId: phoneId, deviceId: deviceId, id: id, rowId: rowId, sentAt: sentAt, valueJson: valueJson))
            return encodeFrame(["type": "mobile.settings.set", "reqId": reqId, "deviceId": deviceId, "id": id, "rowId": rowId,
                                "valueJson": valueJson, "sentAt": sentAt, "sig": sig])
        case .action(let reqId, let deviceId, let actionId, let rowId, let argsJson):
            let sig = sign(settingsActionMessage(reqId: reqId, phoneId: phoneId, deviceId: deviceId, actionId: actionId, rowId: rowId, sentAt: sentAt, argsJson: argsJson))
            return encodeFrame(["type": "mobile.settings.action", "reqId": reqId, "deviceId": deviceId, "actionId": actionId, "rowId": rowId,
                                "argsJson": argsJson, "sentAt": sentAt, "sig": sig])
        case .confirm(let reqId, let card, let decision, let selected):
            let sig = sign(confirmMessage(confirmId: card.confirmId, phoneId: phoneId, deviceId: card.deviceId, decision: decision, sentAt: sentAt,
                                          digest: card.digest, selected: selected))
            var f: JSONObject = ["type": "mobile.confirm.answer", "reqId": reqId, "deviceId": card.deviceId, "confirmId": card.confirmId,
                                 "decision": decision.rawValue, "sentAt": sentAt, "sig": sig]
            if let selected { f["selected"] = selected }
            return encodeFrame(f)
        }
    }
}

/// How a set, an action or a card answer ended. `state` is the computer's word
/// (`applied`, `unchanged`, `needs_confirm`, `refused`, `done`, `started`,
/// `approved`, `rejected`, `gone`), or `pending`, `offline`, `failed` on the phone.
struct SettingsResult: Equatable {
    let reqId: String
    let state: String
    var value: SettingValue?
    var confirmId: String?
    var reason: String?
    var message: String?
    /// A share link sealed to this phone (share.create).
    var sealed: SealedLink?
}

/// The create action's id and its arguments: the file chosen and this request's one-time reply key.
let shareCreateAction = "share.create"
func shareArgsJson(target: String, replyKey: String) -> String {
    encodeFrame(["target": target, "replyKey": replyKey])
}

/// A catalog, values or changed frame as it arrives: the computer's signed
/// content, not yet trusted. Nothing in `body` is shown before `open(key:phoneId:)`.
struct SignedView: Equatable {
    let verb: String
    let deviceId: String
    let reqId: String
    let body: String
    let sig: String

    /// The content, or nil when the signature is not the paired computer's
    /// (`key` is the one pinned at pairing) for this phone, or the body does not parse.
    func open(key: String, phoneId: String) -> TransportEvent? {
        guard verifySignature(publicKey: key, message: settingsViewMessage(verb: verb, deviceId: deviceId, phoneId: phoneId, reqId: reqId, body: body), signature: sig),
              var f = (try? JSONSerialization.jsonObject(with: Data(body.utf8))) as? JSONObject,
              let rev = millis(f["rev"]) else { return nil }
        if verb == "mobile.settings.catalog" {
            f["deviceId"] = deviceId
            return parseCatalog(f).map { .settingsCatalog($0, reqId: reqId) }
        }
        return .settingsChanged(deviceId: deviceId, rev: rev, items: parseSettingUpdates(f["items"]), reread: verb == "mobile.settings.values", reqId: reqId)
    }
}

/// What the computer signs for a view, for one phone: `body` hashed exactly as sent.
func settingsViewMessage(verb: String, deviceId: String, phoneId: String, reqId: String, body: String) -> [UInt8] {
    utf8(["navide/mobile-settings-view/v1", verb, deviceId, phoneId, reqId, sha256hex(body)].joined(separator: "\n"))
}

/// Settings frames as transport events, or nil for anything else.
func settingsEvent(_ f: JSONObject) -> TransportEvent? {
    switch str(f["type"]) {
    case "mobile.settings.catalog", "mobile.settings.values", "mobile.settings.changed":
        // An error found by the computer comes with an empty result: keep what is shown.
        guard f["error"] == nil, let verb = str(f["type"]), let deviceId = str(f["deviceId"]),
              let body = f["body"] as? String, let sig = str(f["sig"]) else { return nil }
        let reqId = verb == "mobile.settings.changed" ? "" : (str(f["reqId"]) ?? "")
        return .settingsView(SignedView(verb: verb, deviceId: deviceId, reqId: reqId, body: body, sig: sig))
    case "mobile.settings.set.result", "mobile.settings.action.result", "mobile.confirm.answer.result":
        guard let reqId = str(f["reqId"]), let state = str(f["state"]) else { return nil }
        return .settingsResult(SettingsResult(reqId: reqId, state: state, value: f["value"] == nil ? nil : SettingValue(json: f["value"]),
                                              confirmId: str(f["confirmId"]), reason: str(f["reason"]), message: str(f["message"]),
                                              sealed: SealedLink(json: f["sealed"])))
    case "mobile.confirm":
        return parseConfirm(f).map { .confirmOpened($0) }
    case "mobile.confirm.cleared":
        guard let deviceId = str(f["deviceId"]), let confirmId = str(f["confirmId"]) else { return nil }
        return .confirmCleared(deviceId: deviceId, confirmId: confirmId, outcome: str(f["outcome"]) ?? "")
    case "error":
        guard let reqId = str(f["reqId"]) else { return nil }
        let code = str(f["code"]) ?? "bad_request"
        return .settingsResult(SettingsResult(reqId: reqId, state: code == "desktop_offline" ? "offline" : "failed", reason: code))
    default:
        return nil
    }
}
