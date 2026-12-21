import Foundation

/*
 * The plain-words permission card ("scheme B") the computer may send with a
 * prompt or a confirm card. Every wire name is read in this file only. The
 * fields are kept as sent (nil when absent) because the digests below tell
 * absent from empty.
 */

/// How loud a warning is: a red box, an orange box, or grey text with no box.
enum WarningTone: String, Equatable {
    case danger, warn, info
}

struct CardWarning: Equatable {
    let tone: WarningTone
    let text: String
}

/// The warning to show for a sent tone and text, or nil when there is nothing to show.
func shownWarning(tone: String?, text: String?) -> CardWarning? {
    guard let t = tone.flatMap(WarningTone.init(rawValue:)), let text, !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return nil }
    return CardWarning(tone: t, text: text)
}

/// The computer's wording for a permission prompt, as sent. In the prompt's digest (`cardDigestText`).
struct PermissionCard: Equatable {
    var title: String?
    var reason: String?
    var destination: String?
    var warningTone: String?
    var warningText: String?
    var notes: [String] = []
    var allowLabel: String?
    var rejectLabel: String?
    /// Allowing destroys or overwrites something.
    var destructive = false
    /// The command or dialog text the card summarises; the card shows only when the prompt body contains it.
    var subject: String?

    var warning: CardWarning? { shownWarning(tone: warningTone, text: warningText) }

    /// The allow button is red only for a danger warning on a destructive action; otherwise blue.
    var redAllow: Bool { destructive && warning?.tone == .danger }

    /// With a danger warning the whole command shows from the start; the user may still fold it.
    var commandStartsExpanded: Bool { warning?.tone == .danger }
}

/// Only a JSON true counts.
private func jsonTrue(_ v: Any?) -> Bool { (v as? NSNumber).map { isBool($0) && $0.boolValue } ?? false }

/// The `card` of a prompt frame, or nil when the computer sent none (older computers).
func parsePermissionCard(_ frame: JSONObject) -> PermissionCard? {
    guard let o = frame["card"] as? JSONObject else { return nil }
    let warning = o["warning"] as? JSONObject
    return PermissionCard(
        title: str(o["title"]),
        reason: str(o["reason"]),
        destination: str(o["destination"]),
        warningTone: str(warning?["tone"]),
        warningText: str(warning?["text"]),
        notes: ((o["notes"] as? [Any]) ?? []).compactMap { str($0) },
        allowLabel: str(o["allowLabel"]),
        rejectLabel: str(o["rejectLabel"]),
        destructive: jsonTrue(o["destructive"]),
        subject: str(o["subject"])
    )
}

/// The `moreOptions` of a prompt frame (by the prompt's own option ids), or nil when absent.
func parseMoreOptions(_ frame: JSONObject) -> [PromptOption]? {
    guard let list = frame["moreOptions"] as? [Any] else { return nil }
    return list.compactMap { raw in
        guard let o = raw as? JSONObject, let id = str(o["id"]), let label = str(o["label"]) else { return nil }
        return PromptOption(id: id, label: label)
    }
}

/// U+2500–U+257F, the box-drawing characters CLIs frame their dialogs with.
private func isBoxDrawing(_ c: Character) -> Bool {
    c.unicodeScalars.allSatisfy { (0x2500...0x257F).contains($0.value) }
}

/// Text as the subject check compares it: each line stripped of box-drawing
/// characters and whitespace at both ends, then every whitespace run
/// (newlines included) collapsed to one space.
func normalizeForSubject(_ text: String) -> String {
    let lines = text.split(omittingEmptySubsequences: false, whereSeparator: \.isNewline).map { line -> Substring in
        let strip: (Character) -> Bool = { $0.isWhitespace || isBoxDrawing($0) }
        guard let start = line.firstIndex(where: { !strip($0) }), let end = line.lastIndex(where: { !strip($0) }) else { return "" }
        return line[start...end]
    }
    var out = ""
    var gap = false
    for ch in lines.joined(separator: "\n") {
        if ch.isWhitespace {
            gap = true
            continue
        }
        if gap && !out.isEmpty { out.append(" ") }
        gap = false
        out.append(ch)
    }
    return out
}

/// A pane name as shown in "{pane} 提出": no control, format (bidi included) or line-break
/// characters, runs of white space as one space, at most 40 characters then "…", so a name cannot
/// draw anything else on the card.
func cardPaneName(_ name: String) -> String {
    clipped(cleanCardLine(name), 40)
}

/// At most `max` characters; a longer text keeps its first `max` and ends with "…", so it is
/// clear something was cut.
func clipped(_ text: String, _ max: Int) -> String {
    text.count > max ? String(text.prefix(max)) + "…" : text
}

/// One line of text from the computer as a card shows it: no control, format (bidi included) or
/// line-break characters, runs of white space as one space.
func cleanCardLine(_ name: String) -> String {
    var out = String.UnicodeScalarView()
    var gap = false
    // Scalar by scalar: a line break and a format character can sit in one Character.
    for u in name.unicodeScalars {
        if u.properties.isWhitespace {
            gap = true
            continue
        }
        if [.control, .format, .lineSeparator, .paragraphSeparator].contains(u.properties.generalCategory) { continue }
        if gap && !out.isEmpty { out.append(" ") }
        gap = false
        out.append(u)
    }
    return String(out)
}

/// The card belongs to this body: its subject, normalized, is part of the normalized body. A missing or blank subject never matches.
func subjectMatches(_ subject: String?, body: String) -> Bool {
    guard let subject else { return false }
    let s = normalizeForSubject(subject)
    return !s.isEmpty && normalizeForSubject(body).contains(s)
}

/// The card's command block and the CLI's other lines, both from the body itself: the subject
/// only says where the command is, so what shows is what runs, line by line. The subject is
/// found in the normalized body (as `subjectMatches` does), at every place it appears, and
/// every body line that overlaps one shows in full, so no part of a line the command touches can fold. Only lines outside it
/// fold under "Show full command". nil when the subject is not in the body.
struct CommandSplit: Equatable {
    let shown: String
    let others: [String]
}

func commandSplit(_ body: String, subject: String) -> CommandSplit? {
    let s = normalizeForSubject(subject)
    guard !s.isEmpty else { return nil }
    let lines = body.split(omittingEmptySubsequences: false, whereSeparator: \.isNewline).map(String.init)
    // The normalized body is the non-empty normalized lines joined by single spaces; keep
    // where each line sits in it (UTF-16 offsets).
    var joined = ""
    var spans: [(line: Int, start: Int, end: Int)] = []
    for (i, line) in lines.enumerated() {
        let n = normalizeForSubject(line)
        if n.isEmpty { continue }
        if !joined.isEmpty { joined += " " }
        let start = joined.utf16.count
        joined += n
        spans.append((i, start, joined.utf16.count))
    }
    // Every place the subject appears counts (overlapping ones too): better a line too many.
    var inCommand = Set<Int>()
    var from = joined.startIndex
    while from < joined.endIndex, let r = joined.range(of: s, range: from..<joined.endIndex) {
        let lo = joined.utf16.distance(from: joined.startIndex, to: r.lowerBound)
        let hi = joined.utf16.distance(from: joined.startIndex, to: r.upperBound)
        inCommand.formUnion(spans.filter { $0.start < hi && $0.end > lo }.map(\.line))
        from = joined.index(after: r.lowerBound)
    }
    guard !inCommand.isEmpty else { return nil }
    let strip: (Character) -> Bool = { $0.isWhitespace || isBoxDrawing($0) }
    var command: [String] = [], others: [String] = []
    for span in spans {
        let line = lines[span.line]
        if inCommand.contains(span.line) {
            // Box characters and the space at either end go; the line's own spacing stays.
            let t = line.drop(while: strip)
            command.append(String(t[..<(t.lastIndex(where: { !strip($0) }).map { t.index(after: $0) } ?? t.endIndex)]))
        } else {
            others.append(line)
        }
    }
    return command.isEmpty ? nil : CommandSplit(shown: command.joined(separator: "\n"), others: others)
}

/// The extra wording a confirm card may carry, as sent; every field is
/// optional. `{n}` in `approveLabelTemplate` is the number of items ticked on
/// the phone; without a template `approveLabel` is shown as sent.
struct ConfirmWording: Equatable {
    /// The card had a `warning` object, even an empty one.
    var warningSent = false
    var warningTone: String?
    var warningText: String?
    var approveLabel: String?
    var rejectLabel: String?
    var approveLabelTemplate: String?
    /// The localized "{pane} 提出" line, shown as sent.
    var requestedBy: String?
    /// Where a plugin action goes (URL, path or service).
    var destination: String?

    var warning: CardWarning? { shownWarning(tone: warningTone, text: warningText) }

    /// The "requested by" line to show, or nil to hide it (not sent or empty).
    /// Cleaned like a pane name (the computer cleans it too), at most 80 characters then "…".
    var requestedByLine: String? { requestedBy.map { clipped(cleanCardLine($0), 80) }.flatMap { $0.isEmpty ? nil : $0 } }

    /// The destination to show, or nil to hide it.
    var destinationLine: String? { destination.flatMap { $0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? nil : $0 } }

    /// Any field sent: only then is the wording in the card's digest.
    var present: Bool {
        warningSent || [warningTone, warningText, approveLabel, rejectLabel, approveLabelTemplate, requestedBy, destination].contains { $0 != nil }
    }
}

func parseConfirmWording(_ frame: JSONObject) -> ConfirmWording {
    let warning = frame["warning"] as? JSONObject
    return ConfirmWording(
        warningSent: warning != nil,
        warningTone: str(warning?["tone"]),
        warningText: str(warning?["text"]),
        approveLabel: str(frame["approveLabel"]),
        rejectLabel: str(frame["rejectLabel"]),
        approveLabelTemplate: str(frame["approveLabelTemplate"]),
        requestedBy: str(frame["requestedBy"]),
        destination: str(frame["destination"])
    )
}

/*
 * The digest encoding of apps/docs/mobile/protocol.md ("card/v1",
 * "confirm-wording/v1"): the computer builds exactly the same input.
 *
 * enc(s): a present string is its UTF-8 byte length in decimal, ":", then the
 * string ("5:hello", "0:"); an absent one is "-". A boolean is "1" or "0"
 * (absent is "0"). A list is its count in decimal, ":", then its items.
 * Fields are concatenated with no separator.
 *
 * Prompt, only when it has `card` or `moreOptions` (a missing card encodes its
 * strings as "-" and its notes as "0:"): the promptDigest input gains
 *   "\ncard/v1\n" + enc(title) enc(reason) enc(destination) enc(warning.tone)
 *   enc(warning.text) notes(count ":" enc(note)…) enc(allowLabel)
 *   enc(rejectLabel) destructive moreOptions(count ":" (enc(id) enc(label))…)
 *   enc(subject)
 *
 * Confirm card, only when any of warning, approveLabel, rejectLabel,
 * approveLabelTemplate, requestedBy or destination is present (destructive
 * alone does not count): the confirmDigest input gains
 *   "\nconfirm-wording/v1\n" + enc(warning.tone) enc(warning.text)
 *   enc(approveLabel) enc(rejectLabel) enc(approveLabelTemplate)
 *   enc(requestedBy) enc(destination) destructive
 *
 * Without those fields both digests are byte for byte what older computers compute.
 */

/// One field of the digest encoding (see above).
func enc(_ s: String?) -> String {
    guard let s else { return "-" }
    return "\(s.utf8.count):\(s)"
}

private func bit(_ b: Bool) -> String { b ? "1" : "0" }

/// What a prompt's card adds to its digest input after "\n", or nil when it has neither `card` nor `moreOptions`.
func cardDigestText(_ card: PermissionCard?, _ moreOptions: [PromptOption]?) -> String? {
    if card == nil && moreOptions == nil { return nil }
    let c = card ?? PermissionCard()
    let more = moreOptions ?? []
    return "card/v1\n" + enc(c.title) + enc(c.reason) + enc(c.destination) + enc(c.warningTone) + enc(c.warningText)
        + "\(c.notes.count):" + c.notes.map { enc($0) }.joined()
        + enc(c.allowLabel) + enc(c.rejectLabel) + bit(c.destructive)
        + "\(more.count):" + more.map { enc($0.id) + enc($0.label) }.joined()
        + enc(c.subject)
}

/// What a confirm card's wording adds to its digest input after "\n", or nil when it has none.
func confirmWordingDigestText(_ wording: ConfirmWording, destructive: Bool) -> String? {
    guard wording.present else { return nil }
    return "confirm-wording/v1\n" + enc(wording.warningTone) + enc(wording.warningText) + enc(wording.approveLabel)
        + enc(wording.rejectLabel) + enc(wording.approveLabelTemplate) + enc(wording.requestedBy) + enc(wording.destination) + bit(destructive)
}

/// A button or row on the card: the text shown, and the option it answers with.
struct CardOption: Equatable {
    let option: PromptOption
    let label: String
    /// The option's own label when the card shows other text, so the user sees which choice is sent.
    var signedLabel: String? { option.label == label ? nil : option.label }
}

/// How a prompt's options sit on the card: `allow` and `reject` as the two
/// buttons, every other option behind "More options" in the prompt's order.
/// Together they are exactly the prompt's options, so none is ever dropped.
struct CardChoices: Equatable {
    let allow: CardOption
    let reject: CardOption?
    let more: [CardOption]
}

private func nonBlank(_ s: String?) -> String? {
    guard let s, !s.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return nil }
    return s
}

/// Nil keeps today's card: no `card`, a subject the body does not contain, a
/// question, multi-select, or no options.
/// The buttons are the first and last options not named in `moreOptions`
/// (the CLI lists "yes" first and "no" last); the button text is the card's
/// when given. A `moreOptions` row shows its own label; an id the prompt does
/// not offer is ignored, since it could not be answered.
func cardChoices(_ prompt: Prompt) -> CardChoices? {
    // Shown only when the command lines can be found in the body; otherwise today's card.
    guard let card = prompt.card, subjectMatches(card.subject, body: prompt.body),
          card.subject.flatMap({ commandSplit(prompt.body, subject: $0) }) != nil,
          prompt.kind == .permission, !prompt.multiSelect, !prompt.options.isEmpty else { return nil }
    let moreLabels = Dictionary((prompt.moreOptions ?? []).map { ($0.id, $0.label) }, uniquingKeysWith: { a, _ in a })
    let main = prompt.options.filter { moreLabels[$0.id] == nil }
    guard let allow = main.first else { return nil }
    let reject = main.count > 1 ? main.last : nil
    let more = prompt.options.filter { $0.id != allow.id && $0.id != reject?.id }.map { CardOption(option: $0, label: moreLabels[$0.id] ?? $0.label) }
    return CardChoices(
        allow: CardOption(option: allow, label: nonBlank(card.allowLabel) ?? allow.label),
        reject: reject.map { CardOption(option: $0, label: nonBlank(card.rejectLabel) ?? $0.label) },
        more: more
    )
}

extension ConfirmCard {
    /// The Approve button text with `ticked` items ticked: the computer's template
    /// with `{n}` filled in, else its fixed text, else `fallback`.
    func approveText(ticked: Int, fallback: String) -> String {
        if let t = nonBlank(wording.approveLabelTemplate) { return t.replacingOccurrences(of: "{n}", with: String(ticked)) }
        return nonBlank(wording.approveLabel) ?? fallback
    }

    /// The Reject button text: the computer's when it sent one, else `fallback`.
    func rejectText(fallback: String) -> String { nonBlank(wording.rejectLabel) ?? fallback }

    /// Approve is red for a destructive card, unless the computer marks its warning as less than danger.
    var redApprove: Bool { destructive && (wording.warning.map { $0.tone == .danger } ?? true) }
}
