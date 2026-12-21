import Foundation

/// The answer a single option button sends.
func optionAnswer(_ prompt: Prompt, _ optionId: String) -> AnswerChoice? {
    prompt.options.contains { $0.id == optionId } ? .option(optionId) : nil
}

private func isBlank(_ s: String) -> Bool { s.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }

/// A multi-select answer: the ticked ids in the order the prompt lists them,
/// plus the free-text row when the prompt has one. Nil when both are empty.
func multiAnswer(_ prompt: Prompt, picked: Set<String>, text: String) -> AnswerChoice? {
    guard prompt.multiSelect else { return nil }
    let ids = Array(prompt.options.map(\.id).filter { picked.contains($0) }.prefix(maxOptions))
    let extra: String? = prompt.allowText && !isBlank(text) ? text : nil
    if ids.isEmpty && extra == nil { return nil }
    return .options(ids, text: extra)
}

/// A free-text reply on a prompt that allows text and is not multi-select.
func textAnswer(_ prompt: Prompt, _ text: String) -> AnswerChoice? {
    prompt.allowText && !prompt.multiSelect && !isBlank(text) ? .text(text) : nil
}

func keysAnswer(_ prompt: Prompt, _ keys: [String]) -> AnswerChoice? {
    prompt.allowKeys && !keys.isEmpty ? .keys(Array(keys.prefix(maxKeys))) : nil
}

/// Appends one named key, up to `maxKeys`.
func addKey(_ keys: [String], _ key: String) -> [String] {
    keys.count < maxKeys && isValidKey(key) ? keys + [key] : keys
}

/// Appends each typed character as its own key (control characters dropped), up to `maxKeys`.
func addTyped(_ keys: [String], _ typed: String) -> [String] {
    let chars = typed.unicodeScalars.map { String($0) }.filter(isValidKey)
    return Array((keys + chars).prefix(maxKeys))
}
