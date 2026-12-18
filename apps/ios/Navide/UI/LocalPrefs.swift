import AVFoundation
import AudioToolbox
import SwiftUI
import UIKit
import WidgetKit

// The phone's own settings ("this phone"): kept in UserDefaults, never sent anywhere
// (only the language reaches the computer, as the hello's locale).

/// The language the app shows its text in. "system" follows the phone.
enum AppLanguage: String, CaseIterable {
    case system
    case english = "en-US"
    case traditionalChinese = "zh-TW"

    static let storageKey = "navide.language"
    static var current: AppLanguage { AppLanguage(rawValue: UserDefaults.standard.string(forKey: storageKey) ?? "") ?? .system }

    /// Each language is named in itself, as language pickers do.
    var label: String {
        switch self {
        case .system: return L("settings_local_language_follow_phone")
        case .english: return L("settings_local_language_en")
        case .traditionalChinese: return L("settings_local_language_zh_tw")
        }
    }

    /// The localization folder for a picked language.
    var lproj: String? {
        switch self {
        case .system: return nil
        case .english: return "en"
        case .traditionalChinese: return "zh-Hant"
        }
    }
}

extension Notification.Name {
    /// The app language changed: the hello is sent again with the new locale.
    static let navideLanguageChanged = Notification.Name("navide.languageChanged")
}

/// The locale for mobile.hello: the picked language's tag, or the phone's own language.
func appHelloLocale(_ language: AppLanguage = .current, preferred: [String] = Locale.preferredLanguages) -> String? {
    language == .system ? helloLocale(preferred) : language.rawValue
}

/// Hands the picked language to the widgets (they cannot read the app's own
/// defaults) and redraws them in it.
func shareLanguageWithWidgets(reload: (String) -> Void = { WidgetCenter.shared.reloadTimelines(ofKind: $0) }) {
    let shared = UserDefaults(suiteName: WidgetSnapshot.appGroup)
    let language = AppLanguage.current
    if language == .system { shared?.removeObject(forKey: WidgetSnapshot.languageKey) } else { shared?.set(language.rawValue, forKey: WidgetSnapshot.languageKey) }
    // Both kinds show WL text and never refresh on their own.
    reload(WidgetSnapshot.widgetKind)
    reload(AgentWidgetStore.widgetKind)
}

/// The bundle the app's text comes from.
var textBundle: Bundle {
    guard let lproj = AppLanguage.current.lproj, let path = Bundle.main.path(forResource: lproj, ofType: "lproj"),
          let bundle = Bundle(path: path) else { return .main }
    return bundle
}

/// "Errors" joins once the phone receives error events; no switch without a source.
enum NotifyKind: String, CaseIterable {
    case approval, question, done

    var storageKey: String { "navide.notify.\(rawValue)" }
    var label: String {
        switch self {
        case .approval: return L("settings_local_notify_approvals")
        case .question: return L("settings_local_notify_questions")
        case .done: return L("settings_local_notify_finished")
        }
    }

    /// On unless turned off.
    var enabled: Bool { UserDefaults.standard.object(forKey: storageKey) as? Bool ?? true }
}

extension PaneEventKind {
    var notifyKind: NotifyKind {
        switch self {
        case .approval: return .approval
        case .question: return .question
        case .done: return .done
        }
    }
}

enum TextSize: String, CaseIterable {
    case system, small, standard, large, extraLarge

    static let storageKey = "navide.textSize"

    var label: String {
        switch self {
        case .system: return L("settings_local_text_size_system")
        case .small: return L("settings_local_text_size_small")
        case .standard: return L("settings_local_text_size_standard")
        case .large: return L("settings_local_text_size_large")
        case .extraLarge: return L("settings_local_text_size_extra_large")
        }
    }

    /// Nil follows the phone's text size.
    var dynamicTypeSize: DynamicTypeSize? {
        switch self {
        case .system: return nil
        case .small: return .small
        case .standard: return .large
        case .large: return .xLarge
        case .extraLarge: return .xxxLarge
        }
    }
}

enum Feedback {
    static let soundKey = "navide.sound"
    static let vibrationKey = "navide.vibration"

    private static func on(_ key: String) -> Bool { UserDefaults.standard.object(forKey: key) as? Bool ?? true }

    /// A new notification while the app is open: the chosen sound and vibration.
    static func play() {
        if on(soundKey) { AudioServicesPlaySystemSound(1007) }
        if on(vibrationKey) { UINotificationFeedbackGenerator().notificationOccurred(.warning) }
    }
}

/// Reads the panes' replies aloud with the system voices.
@MainActor
final class ReplyReader {
    static let shared = ReplyReader()
    static let enabledKey = "navide.readAloud"
    static let voiceKey = "navide.readAloud.voice"
    static let rateKey = "navide.readAloud.rate"

    private let synth = AVSpeechSynthesizer()

    static var enabled: Bool { UserDefaults.standard.bool(forKey: enabledKey) }

    /// The voices for the app's language, best quality first.
    static func voices() -> [AVSpeechSynthesisVoice] {
        let lang = (AppLanguage.current == .system ? Locale.preferredLanguages.first : AppLanguage.current.rawValue) ?? "en"
        let prefix = String(lang.prefix(2))
        return AVSpeechSynthesisVoice.speechVoices()
            .filter { $0.language.hasPrefix(prefix) }
            .sorted { ($0.quality.rawValue, $0.name) > ($1.quality.rawValue, $1.name) }
    }

    func speak(_ text: String) {
        let u = AVSpeechUtterance(string: text)
        let d = UserDefaults.standard
        if let id = d.string(forKey: Self.voiceKey), let v = AVSpeechSynthesisVoice(identifier: id) { u.voice = v } else { u.voice = Self.voices().first }
        let rate = d.object(forKey: Self.rateKey) as? Double ?? 0.5
        u.rate = AVSpeechUtteranceMinimumSpeechRate + Float(rate) * (AVSpeechUtteranceMaximumSpeechRate - AVSpeechUtteranceMinimumSpeechRate) * 0.6
        synth.stopSpeaking(at: .immediate)
        synth.speak(u)
    }
}
