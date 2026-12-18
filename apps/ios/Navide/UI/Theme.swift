import SwiftUI
import UIKit

/// The localized string for a catalog key (same keys as the Android strings), with `%1$@`-style arguments.
func L(_ key: String, _ args: String...) -> String {
    let format = NSLocalizedString(key, bundle: textBundle, comment: "")
    return args.isEmpty ? format : String(format: format, arguments: args.map { $0 as CVarArg })
}

/// The locale the app's text is shown in, for the desktop's status words.
var appLocale: Locale { Locale(identifier: AppLanguage.current.lproj ?? Bundle.main.preferredLocalizations.first ?? "en") }

private func dynamic(_ light: UInt32, _ dark: UInt32) -> Color {
    func ui(_ hex: UInt32) -> UIColor {
        UIColor(red: CGFloat((hex >> 16) & 0xff) / 255, green: CGFloat((hex >> 8) & 0xff) / 255, blue: CGFloat(hex & 0xff) / 255, alpha: 1)
    }
    return Color(UIColor { $0.userInterfaceStyle == .dark ? ui(dark) : ui(light) })
}

/// Same colors as the Android app (apps/mobile/src/ui/theme.ts in the removed Expo app, see git history), light and dark.
enum NavideColor {
    static let accent = dynamic(0x2F6FED, 0x6B9BFF)
    static let danger = dynamic(0xC8382F, 0xFF6B5E)
    static let busy = dynamic(0x2F6FED, 0x6B9BFF)
    static let attention = dynamic(0xD97706, 0xFBBF24)
    static let idle = dynamic(0x4B9E5F, 0x6FCF87)
    static let offline = dynamic(0x9A9AA0, 0x7A7A82)

    static func state(_ s: PaneState) -> Color {
        switch s {
        case .busy: return busy
        case .attention: return attention
        case .idle: return idle
        case .offline: return offline
        }
    }
}

func stateLabel(_ s: PaneState) -> String {
    switch s {
    case .busy: return L("panes_state_busy")
    case .attention: return L("panes_state_attention")
    case .idle: return L("panes_state_idle")
    case .offline: return L("panes_state_offline")
    }
}

func kindLabel(_ kind: AwaitingKind) -> String { L(kind == .question ? "panes_hasQuestion" : "panes_needsApproval") }

/// "Needs your approval" / "Has a question for you" while waiting, else the desktop's status word.
func paneDetail(_ pane: PaneSummary, _ labels: StatusLabels) -> String {
    paneState(pane) == .attention ? kindLabel(pane.awaitingKind ?? .permission) : labels.label(pane.status, locale: appLocale)
}

/// The "connecting / reconnecting / offline" strip; nothing while online.
struct ConnectionBanner: View {
    let state: ConnectionState

    var body: some View {
        if state != .online {
            Text(L(state == .connecting ? "connection_connecting" : state == .reconnecting ? "connection_reconnecting" : "connection_offline"))
                .font(.subheadline)
                .foregroundStyle(.secondary)
                .frame(maxWidth: .infinity)
                .padding(.vertical, 8)
                .background(.bar)
        }
    }
}

/// The user's choice in Settings → Appearance, kept across launches.
enum Appearance: String, CaseIterable {
    case system, light, dark

    static let storageKey = "navide.appearance"

    var label: String { L("settings_local_appearance_\(rawValue)") }

    /// Nil follows the system setting.
    var colorScheme: ColorScheme? {
        switch self {
        case .system: return nil
        case .light: return .light
        case .dark: return .dark
        }
    }
}
