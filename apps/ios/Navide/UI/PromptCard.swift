import SwiftUI

/// The order of the raw-key buttons on the pad.
private let keyPad = ["Up", "Down", "Left", "Right", "Enter", "Space", "Tab", "Escape", "Backspace"]

func keyLabel(_ key: String) -> String { namedKeys.contains(key) ? L("prompt_key_\(key)") : key }

private let answerReasons: [String: String] = [
    "stale": "pane_reason_stale",
    "replay": "pane_reason_replay",
    "bad_signature": "pane_reason_bad_signature",
    "rate_limited": "pane_reason_rate_limited",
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

    private var disabled: Bool { locked || answer?.state == .pending || answer?.state == .delivered }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(kindLabel(prompt.kind)).font(.footnote.bold()).foregroundStyle(NavideColor.attention)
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

            if let answer {
                let ok = answer.state == .pending || answer.state == .delivered
                Text(answerText(answer)).font(.footnote).foregroundStyle(ok ? Color.secondary : NavideColor.danger)
            }
        }
        .padding(.vertical, 6)
        .buttonStyle(.borderless)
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
        if prompt.allowText {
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
