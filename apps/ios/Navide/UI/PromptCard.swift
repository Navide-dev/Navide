import SwiftUI

/// The order of the raw-key buttons on the pad.
private let keyPad = ["Up", "Down", "Left", "Right", "Enter", "Space", "Tab", "Escape", "Backspace"]

func keyLabel(_ key: String) -> String { namedKeys.contains(key) ? L("prompt_key_\(key)") : key }

private let answerReasons: [String: String] = [
    "stale": "pane_reason_stale",
    "replay": "pane_reason_replay",
    "bad_signature": "pane_reason_bad_signature",
    "rate_limited": "pane_reason_rate_limited",
    e2eUnavailableReason: "pane_reason_e2e_unavailable",
]

/// What became of an answer, with the reason when the phone knows how to say it.
func answerText(_ status: AnswerStatus) -> String {
    let base: String
    switch status.state {
    case .pending: base = L("prompt_state_pending")
    case .delivered: base = L("prompt_state_delivered")
    case .gone: base = L("prompt_state_gone")
    case .rejected: base = L("prompt_state_rejected")
    case .offline: base = L("prompt_state_offline")
    case .failed: base = L("prompt_state_failed")
    case .uncertain: base = L("prompt_state_uncertain")
    }
    guard let reason = status.reason.flatMap({ answerReasons[$0] }) else { return base }
    return L("pane_stateWithReason", base, L(reason))
}

/// A pane waiting on the user: its question and the pane's own choices.
/// Choosing one here is the same as on the computer — permanent options included.
struct PromptCard: View {
    let prompt: Prompt
    let answer: AnswerStatus?
    let onAnswer: (AnswerChoice) -> Void
    /// The computer's Navide is too old to take an answer: everything shows, nothing can be chosen.
    var locked = false

    @State private var text = ""
    @State private var picked: Set<String> = []
    @State private var keys: [String] = []
    @State private var typed = ""
    /// The card's "More options" rows are showing.
    @State private var moreShown = false
    /// The whole command is showing; nil until the user folds or opens it (the card's default).
    @State private var commandOpen: Bool?

    private var disabled: Bool { locked || answer?.state == .pending || answer?.state == .delivered }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 6) {
                Text(kindLabel(prompt.kind)).font(.footnote.bold()).foregroundStyle(NavideColor.attention)
                if prompt.plain { UnencryptedTag() }
            }
            if prompt.unreadable {
                Text(L("e2e_unreadable")).font(.subheadline).foregroundStyle(.secondary)
            } else if let card = prompt.card, let choices = cardChoices(prompt) {
                permissionBody(card, choices)
            } else {
                plainBody
            }

            if let answer {
                let ok = answer.state == .pending || answer.state == .delivered
                Text(answerText(answer)).font(.footnote).foregroundStyle(ok ? Color.secondary : NavideColor.danger)
            }
        }
        .padding(.vertical, 6)
        .buttonStyle(.borderless)
        #if DEBUG
        .onAppear {
            if LaunchOptions.moreOptions { moreShown = true }
            if LaunchOptions.commandFolded { commandOpen = false }
        }
        #endif
    }

    /// Today's card: the CLI's own title, text and every choice as a row.
    @ViewBuilder private var plainBody: some View {
        if !prompt.title.isEmpty {
            Text(prompt.title).font(.headline)
        }
        if !prompt.body.isEmpty {
            ScrollView {
                Text(prompt.body)
                    .font(.system(.subheadline, design: .monospaced))
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(10)
            }
            .frame(maxHeight: 180)
            .fixedSize(horizontal: false, vertical: true)
            .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 8))
        }

        if prompt.multiSelect { multi } else { single }
        if prompt.allowKeys { keysPad }
    }

    /// The computer's plain-words card: who asks, the question, the whole command
    /// block, why, where it goes, the warning, then allow and
    /// reject. Every other choice, the text reply and the keys sit behind
    /// "More options" and answer exactly as on today's card.
    @ViewBuilder private func permissionBody(_ card: PermissionCard, _ choices: CardChoices) -> some View {
        Text(L("requested_by", cardPaneName(prompt.paneName))).font(.footnote.weight(.semibold)).foregroundStyle(NavideColor.accent)
        let title = card.title.flatMap { $0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? nil : $0 } ?? prompt.title
        if !title.isEmpty { Text(title).font(.headline) }
        // What will run is never hidden: the whole command block shows; only the CLI's other
        // lines open in place.
        if let split = card.subject.flatMap({ commandSplit(prompt.body, subject: $0) }) {
            Text(split.shown)
                .font(.system(.subheadline, design: .monospaced))
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(10)
                .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 8))
            let others = split.others
            if !others.isEmpty {
                let open = commandOpen ?? card.commandStartsExpanded
                if open {
                    Text(others.joined(separator: "\n"))
                        .font(.system(.footnote, design: .monospaced))
                        .foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                Button { commandOpen = !open } label: {
                    Text(L(open ? "hide_full_command" : "show_full_command")).font(.subheadline.weight(.semibold))
                }
                .foregroundStyle(NavideColor.accent)
            }
        }
        if let reason = card.reason, !reason.isEmpty { Text(reason).font(.subheadline) }
        if let destination = card.destination, !destination.isEmpty {
            Text(destination)
                .font(.system(.subheadline, design: .monospaced))
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(10)
                .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 8))
        }
        if let warning = card.warning { WarningBox(warning: warning) }
        ForEach(Array(card.notes.enumerated()), id: \.offset) { _, n in
            if !n.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { Text(n).font(.footnote).foregroundStyle(.secondary) }
        }
        CardButton(label: choices.allow.label, sub: choices.allow.signedLabel, primary: true, tint: card.redAllow ? NavideColor.danger : nil) {
            if let a = optionAnswer(prompt, choices.allow.option.id) { onAnswer(a) }
        }
        .disabled(disabled)
        if let reject = choices.reject {
            CardButton(label: reject.label, sub: reject.signedLabel, primary: false) {
                if let a = optionAnswer(prompt, reject.option.id) { onAnswer(a) }
            }
            .disabled(disabled)
        }
        if !choices.more.isEmpty || prompt.allowText || prompt.allowKeys {
            Button { moreShown.toggle() } label: {
                HStack(spacing: 4) {
                    Text(L("prompt_moreOptions"))
                    Image(systemName: moreShown ? "chevron.up" : "chevron.down").font(.caption)
                }
                .font(.subheadline.weight(.semibold))
                .frame(maxWidth: .infinity)
            }
            .foregroundStyle(NavideColor.accent)
            if moreShown {
                Divider()
                ForEach(Array(choices.more.enumerated()), id: \.offset) { _, o in
                    Button {
                        if let a = optionAnswer(prompt, o.option.id) { onAnswer(a) }
                    } label: {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(o.label).multilineTextAlignment(.leading)
                            if let sub = o.signedLabel { Text(sub).font(.caption).foregroundStyle(.secondary) }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.large)
                    .disabled(disabled)
                }
                if prompt.allowText { textReply }
                if prompt.allowKeys { keysPad }
            }
        }
    }

    @ViewBuilder private var multi: some View {
        Text(L("prompt_pickAny")).font(.footnote).foregroundStyle(.secondary)
        ForEach(Array(prompt.options.enumerated()), id: \.offset) { _, o in
            let on = picked.contains(o.id)
            Button {
                if on { picked.remove(o.id) } else { picked.insert(o.id) }
            } label: {
                HStack(spacing: 12) {
                    Image(systemName: on ? "checkmark.square.fill" : "square")
                        .font(.title3)
                        .foregroundStyle(on ? NavideColor.accent : Color.secondary)
                    Text(o.label).foregroundStyle(.primary).frame(maxWidth: .infinity, alignment: .leading)
                }
                .padding(.vertical, 6)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .disabled(disabled)
            .accessibilityAddTraits(on ? .isSelected : [])
        }
        if prompt.allowText {
            TextField(L("prompt_textPlaceholder"), text: $text)
                .textFieldStyle(.roundedBorder)
                .disabled(disabled)
        }
        let choice = multiAnswer(prompt, picked: picked, text: text)
        Button {
            if let choice { onAnswer(choice) }
        } label: {
            Text(L("prompt_sendChoices", String(picked.count))).frame(maxWidth: .infinity)
        }
        .buttonStyle(.borderedProminent)
        .disabled(disabled || choice == nil)
    }

    @ViewBuilder private var single: some View {
        ForEach(Array(prompt.options.enumerated()), id: \.offset) { _, o in
            Button {
                if let a = optionAnswer(prompt, o.id) { onAnswer(a) }
            } label: {
                Text(o.label).multilineTextAlignment(.leading).frame(maxWidth: .infinity, alignment: .leading)
            }
            .buttonStyle(.bordered)
            .controlSize(.large)
            .disabled(disabled)
        }
        if prompt.allowText { textReply }
    }

    @ViewBuilder private var textReply: some View {
        HStack(spacing: 8) {
            TextField(L("prompt_textPlaceholder"), text: $text)
                .textFieldStyle(.roundedBorder)
                .disabled(disabled)
            let reply = textAnswer(prompt, text)
            Button(L("prompt_reply")) { if let reply { onAnswer(reply) } }
                .buttonStyle(.borderedProminent)
                .disabled(disabled || reply == nil)
        }
    }

    @ViewBuilder private var keysPad: some View {
        Divider()
        Text(L("prompt_keysHint")).font(.footnote).foregroundStyle(.secondary)
        LazyVGrid(columns: [GridItem(.adaptive(minimum: 64), spacing: 8)], spacing: 8) {
            ForEach(keyPad, id: \.self) { k in
                Button { keys = addKey(keys, k) } label: {
                    Text(keyLabel(k)).frame(maxWidth: .infinity)
                }
                .buttonStyle(.bordered)
                .disabled(disabled)
                .accessibilityLabel(keyLabel(k))
            }
        }
        HStack(spacing: 8) {
            TextField(L("prompt_typeKeys"), text: $typed)
                .textFieldStyle(.roundedBorder)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .disabled(disabled)
            Button(L("prompt_addKeys")) {
                keys = addTyped(keys, typed)
                typed = ""
            }
            .buttonStyle(.bordered)
            .disabled(disabled || typed.isEmpty)
        }
        let line = keys.isEmpty ? L("prompt_noKeys") : keys.map(keyLabel).joined(separator: " ")
        Text(line)
            .font(.system(.subheadline, design: .monospaced))
            .foregroundStyle(keys.isEmpty ? Color.secondary : Color.primary)
            .padding(.vertical, 6)
            .accessibilityLabel("\(L("prompt_keysToSend")): \(line)")
        HStack(spacing: 8) {
            Button { keys = [] } label: { Text(L("prompt_clearKeys")).frame(maxWidth: .infinity) }
                .buttonStyle(.bordered)
                .disabled(disabled || keys.isEmpty)
            let send = keysAnswer(prompt, keys)
            Button { if let send { onAnswer(send) } } label: { Text(L("prompt_sendKeys")).frame(maxWidth: .infinity) }
                .buttonStyle(.borderedProminent)
                .disabled(disabled || send == nil)
        }
    }
}

/// A full-width card button: `tint` (blue by default) filled for the primary
/// one, grey for the other. `sub`: the answered option's own label, when the
/// button says something else.
struct CardButton: View {
    let label: String
    var sub: String? = nil
    let primary: Bool
    var tint: Color? = nil
    let action: () -> Void

    var body: some View {
        let content = VStack(spacing: 2) {
            Text(label).font(.body.weight(.semibold)).multilineTextAlignment(.center)
            if let sub { Text(sub).font(.caption).opacity(0.8) }
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 4)
        if primary {
            Button(action: action) { content }
                .buttonStyle(.borderedProminent)
                .controlSize(.large)
                .tint(tint ?? NavideColor.accent)
        } else {
            Button(action: action) { content }
                .buttonStyle(.bordered)
                .controlSize(.large)
                .tint(.secondary)
                .foregroundStyle(.primary)
        }
    }
}

/// A warning the computer worded: a red box (danger), an orange box (warn), or grey text with no box (info).
struct WarningBox: View {
    let warning: CardWarning

    var body: some View {
        if warning.tone == .info {
            Text(warning.text).font(.subheadline).foregroundStyle(.secondary)
        } else {
            let tint = warning.tone == .danger ? NavideColor.danger : NavideColor.attention
            VStack(alignment: .leading, spacing: 2) {
                Text(L("security_warning")).font(.footnote.bold())
                Text(warning.text).font(.subheadline.weight(.semibold))
            }
            .foregroundStyle(tint)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, 12)
            .padding(.vertical, 10)
            .background(tint.opacity(0.08), in: RoundedRectangle(cornerRadius: 8))
            .overlay(RoundedRectangle(cornerRadius: 8).stroke(tint.opacity(0.4), lineWidth: 1))
        }
    }
}
