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
/// `-NavidePairLink <url>` opens that navide://pair link at launch, as the Camera app would.
/// Release builds ignore all of them.
enum LaunchOptions {
    #if DEBUG
    private static let defaults = UserDefaults.standard
    static let demoPaired = defaults.bool(forKey: "NavideDemoPaired")
    static let freshStart = defaults.bool(forKey: "NavideFreshStart")
    static let pairDemo = defaults.bool(forKey: "NavidePairDemo")
    static let demoStep = defaults.double(forKey: "NavideDemoStep")
    static let widgetPreview = defaults.bool(forKey: "NavideWidgetPreview")
    static let settingsSection = defaults.string(forKey: "NavideSettingsSection")
    static let settingsList = defaults.string(forKey: "NavideSettingsList")
    static let demoSet = defaults.string(forKey: "NavideDemoSet")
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
    #else
    static let demoPaired = false
    static let freshStart = false
    static let pairDemo = false
    static let demoStep = 0.0
    static let widgetPreview = false
    static let settingsSection: String? = nil
    static let settingsList: String? = nil
    static let demoSet: String? = nil
    static let pairLink: URL? = nil
    static let tab: Tab? = nil
    static var openPane: String?
    static var demoSend: String?
    #endif
}
