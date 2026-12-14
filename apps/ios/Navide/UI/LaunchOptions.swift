import Foundation

/// Debug-only launch arguments, so the simulator can be put on a given screen
/// for screenshots without driving its UI:
/// `-NavideDemoPaired YES` pairs with the demo computer at launch,
/// `-NavideTab notifications|settings` picks the tab,
/// `-NavideOpenPane <name>` opens that pane once it appears,
/// `-NavideDemoStep <seconds>` speeds up the demo script,
/// `-NavidePairDemo YES` starts pairing with the demo computer on the pairing screen,
/// `-NavideFreshStart YES` forgets the stored credential first,
/// `-NavideWidgetPreview YES` shows the widget faces for the current panes instead of the tabs,
/// `-NavideDemoSend <text>` sends that text to the pane opened with `-NavideOpenPane` (demo computer only).
/// `-NavideSettingsSection <id>` opens that section of the computer's settings,
/// `-NavideSettingsList <id>` opens that list setting inside it,
/// `-NavideDemoSet <id>=<number>` changes that setting once the settings are loaded (demo computer only).
/// `-NavideDemoShare <choice>` asks the demo computer for a share link to that choice once the settings are loaded,
/// `-NavideDemoApprove YES` approves the demo computer's cards as they open,
/// `-NavideLinkConnect YES` chooses Connect on that link's confirm screen (demo computer only),
/// `-NavidePairLink <url>` opens that navide://pair link at launch, as the Camera app would.
/// Compiled into debug builds only: a release build contains none of this, nor any code that reads it.
#if DEBUG
enum LaunchOptions {
    private static let defaults = UserDefaults.standard
    static let demoPaired = defaults.bool(forKey: "NavideDemoPaired")
    static let freshStart = defaults.bool(forKey: "NavideFreshStart")
    static let pairDemo = defaults.bool(forKey: "NavidePairDemo")
    static let demoStep = defaults.double(forKey: "NavideDemoStep")
    static let widgetPreview = defaults.bool(forKey: "NavideWidgetPreview")
    static let settingsSection = defaults.string(forKey: "NavideSettingsSection")
    static let settingsList = defaults.string(forKey: "NavideSettingsList")
    static let demoSet = defaults.string(forKey: "NavideDemoSet")
    static let demoShare = defaults.string(forKey: "NavideDemoShare")
    static let demoApprove = defaults.bool(forKey: "NavideDemoApprove")
    static let linkConnect = defaults.bool(forKey: "NavideLinkConnect")
    static let pairLink = defaults.string(forKey: "NavidePairLink").flatMap(URL.init(string:))
    static let tab: Tab? = {
        switch defaults.string(forKey: "NavideTab") {
        case "notifications": return .notifications
        case "settings": return .settings
        case "panes": return .panes
        default: return nil
        }
    }()
    static var openPane: String? = defaults.string(forKey: "NavideOpenPane")
    static var demoSend: String? = defaults.string(forKey: "NavideDemoSend")
}
#endif
