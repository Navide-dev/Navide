import Foundation

/// Debug-only launch arguments, so the simulator can be put on a given screen
/// for screenshots without driving its UI:
/// `-NavideDemoPaired YES` pairs with the demo computer at launch, `-NavideDemoSecondComputer <name>` with a
/// second one of that name too, `-NavideDemoRevokedOne <name>` shows that computer as having removed the phone,
/// `-NavidePairAnother YES` opens Settings → Pair another computer,
/// `-NavideTab notifications|settings` picks the tab,
/// `-NavideOpenPane <name>` opens that pane once it appears,
/// `-NavideDemoStep <seconds>` speeds up the demo script,
/// `-NavidePairDemo YES` starts pairing with the demo computer on the pairing screen,
/// `-NavideFreshStart YES` forgets the stored credential first,
/// `-NavideWidgetPreview YES` shows the widget faces for the current panes instead of the tabs,
/// `-NavideSeedAgentWidgets <dir>` replaces the agent widgets with the definitions in that folder (from the first computer),
/// `-NavideAgentWidgetsList YES` opens Settings → Agent widgets, `-NavideAgentWidgetRemove YES` asks to remove on the widget's page,
/// `-NavideOpenLink <url>` opens that navide:// link at launch, as a tapped widget would,
/// `-NavideAgentWidgetFixtures <dir>` draws every agent widget definition in that folder at each size, and keeps the drawable ones for the home screen,
/// `-NavideDemoSend <text>` sends that text to the pane opened with `-NavideOpenPane` (any computer),
/// `-NavideAnswer <n>` picks option n of the first prompt that opens in that pane.
/// `-NavideSettingsSection <id>` opens that section of the computer's settings,
/// `-NavideSettingsList <id>` opens that list setting inside it,
/// `-NavideDemoSet <id>=<number>` changes that setting once the settings are loaded (demo computer only).
/// `-NavideDemoShare <choice>` asks the demo computer for a share link to that choice once the settings are loaded,
/// `-NavideDemoPermissionCards YES` adds the demo computer's plain-words permission prompts and change cards
/// (or a comma list of pane names and card ids to add only those), `-NavideMoreOptions YES` opens their "More options",
/// `-NavideDemoApprove YES` approves the cards as they open (any computer), `-NavideDemoReject YES` rejects them,
/// `-NavideLinkConnect YES` chooses Connect on that link's confirm screen (demo computer only),
/// `-NavidePairLink <url>` opens that navide://pair link at launch, as the Camera app would.
/// `-NavideDemoE2E plain|unreadable|stripped|keyChanged` plays the demo computer without E2E, with prompts that
/// cannot be opened here, or pinned at launch with its key missing from the roster or no longer matching the pin.
/// `-NavideDemoNoResult YES` gives answers and messages no result from the demo computer; `-NavideResultTimeout <seconds>`
/// sets how long they wait for one.
/// `-NavideCorruptPairings YES` stores pairings that read but do not decode, before the app reads them.
/// `-NavideSettingsPairedDelay <seconds>` waits that long (default 1) before `-NavideSettingsPaired` scrolls.
/// For end-to-end runs against a real relay (any transport):
/// `-NavidePairOffer <url>` pairs with that navide://pair link as a scan would (digits shown, nothing typed),
/// `-NavideBadProof YES` signs the code proof with a wrong code, so the computer refuses it,
/// `-NavideSet <id>=<true|false|number>` changes that setting once the settings are loaded,
/// `-NavideUnpair YES` unpairs from the phone once the settings tab appears.
/// Compiled into debug builds only: a release build contains none of this, nor any code that reads it.
#if DEBUG
enum LaunchOptions {
    private static let defaults = UserDefaults.standard
    static let demoPaired = defaults.bool(forKey: "NavideDemoPaired")
    static let demoSecondComputer = defaults.string(forKey: "NavideDemoSecondComputer")
    static let demoRevokedOne = defaults.string(forKey: "NavideDemoRevokedOne")
    static let pairAnother = defaults.bool(forKey: "NavidePairAnother")
    /// `-NavideSettingsPaired YES` scrolls Settings to the paired computers; `-NavideUnpairOneAsk <name>` then asks to unpair that one,
    /// `-NavideUnpairAllAsk YES` to unpair from all computers.
    static let settingsPaired = defaults.bool(forKey: "NavideSettingsPaired")
    static let settingsPairedDelay = defaults.object(forKey: "NavideSettingsPairedDelay") != nil ? defaults.double(forKey: "NavideSettingsPairedDelay") : 1
    static let unpairOneAsk = defaults.string(forKey: "NavideUnpairOneAsk")
    static let unpairAllAsk = defaults.bool(forKey: "NavideUnpairAllAsk")
    /// `-NavideHideDemoRevoke YES` leaves the demo-only "simulate removal" row out, for screenshots.
    static let hideDemoRevoke = defaults.bool(forKey: "NavideHideDemoRevoke")
    static let freshStart = defaults.bool(forKey: "NavideFreshStart")
    static let pairDemo = defaults.bool(forKey: "NavidePairDemo")
    static let demoStep = defaults.double(forKey: "NavideDemoStep")
    /// `-NavideDemoDesktopProtocol none` (or a number) sets the demo computer's `mobileProtocol`.
    static let demoDesktopProtocol = defaults.string(forKey: "NavideDemoDesktopProtocol")
    static let demoE2E = defaults.string(forKey: "NavideDemoE2E")
    static let corruptPairings = defaults.bool(forKey: "NavideCorruptPairings")
    static let demoNoResult = defaults.bool(forKey: "NavideDemoNoResult")
    static let resultTimeout = defaults.double(forKey: "NavideResultTimeout")
    static let widgetPreview = defaults.bool(forKey: "NavideWidgetPreview")
    static let seedAgentWidgets = defaults.string(forKey: "NavideSeedAgentWidgets").map { URL(fileURLWithPath: $0, isDirectory: true) }
    static let agentWidgetsList = defaults.bool(forKey: "NavideAgentWidgetsList")
    /// `-NavideScrolledToBottom YES` opens the agent widgets list (or the opened pane) scrolled to its end.
    static let scrolledToBottom = defaults.bool(forKey: "NavideScrolledToBottom")
    static var agentWidgetRemove = defaults.bool(forKey: "NavideAgentWidgetRemove")
    static let openLink = defaults.string(forKey: "NavideOpenLink").flatMap(URL.init(string:))
    static let agentWidgetFixtures = defaults.string(forKey: "NavideAgentWidgetFixtures").map { URL(fileURLWithPath: $0, isDirectory: true) }
    static let settingsSection = defaults.string(forKey: "NavideSettingsSection")
    /// `-NavideCloud fake` signs in to a stand-in Navide Cloud on the phone; `-NavideCloudSignedIn <email>`
    /// starts signed in to it; `-NavideCloudScreen signin|account|signout|delete` opens that screen.
    static let cloud = defaults.string(forKey: "NavideCloud")
    static let cloudSignedIn = defaults.string(forKey: "NavideCloudSignedIn")
    static let cloudScreen = defaults.string(forKey: "NavideCloudScreen")
    /// `-NavideNeedsAnotherComputer YES` shows the widgets as waiting for another computer to be paired.
    static let needsAnotherComputer = defaults.bool(forKey: "NavideNeedsAnotherComputer")
    /// `-NavideUnknownComputerWidgets "<widget id>=<deviceId>,…"` shows those widgets as signed by a computer not paired.
    static let unknownComputerWidgets = defaults.string(forKey: "NavideUnknownComputerWidgets").map { list in
        Dictionary(list.split(separator: ",").compactMap { pair -> (String, String)? in
            let parts = pair.split(separator: "=", maxSplits: 1).map(String.init)
            return parts.count == 2 ? (parts[0], parts[1]) : nil
        }, uniquingKeysWith: { a, _ in a })
    }
    /// `-NavideWidgetNoKey YES` shows the widgets as having nothing from this account yet.
    static let widgetNoKey = defaults.bool(forKey: "NavideWidgetNoKey")
    /// `-NavideWidgetRoom "<widgets used> <widgets limit> <storage used> <storage limit> [<full>…]"`.
    static let widgetRoom = defaults.string(forKey: "NavideWidgetRoom")
    static var widgetStatusOverride: Bool { widgetNoKey || widgetRoom != nil }
    /// `-NavideCloudSignInFill "<email> <password>"` fills the sign-in sheet and signs in.
    static let cloudSignInFill = defaults.string(forKey: "NavideCloudSignInFill")
    static let settingsList = defaults.string(forKey: "NavideSettingsList")
    static let demoSet = defaults.string(forKey: "NavideDemoSet")
    static let demoShare = defaults.string(forKey: "NavideDemoShare")
    static let demoPermissionCards: Set<String>? = defaults.string(forKey: "NavideDemoPermissionCards").map { v in
        v == "YES" ? [] : Set(v.split(separator: ",").map(String.init))
    }
    static let moreOptions = defaults.bool(forKey: "NavideMoreOptions")
    /// `-NavideCommandFolded YES` opens the permission cards with the CLI's other lines folded.
    static let commandFolded = defaults.bool(forKey: "NavideCommandFolded")
    static let demoApprove = defaults.bool(forKey: "NavideDemoApprove")
    static let demoReject = defaults.bool(forKey: "NavideDemoReject")
    static let linkConnect = defaults.bool(forKey: "NavideLinkConnect")
    static let pairLink = defaults.string(forKey: "NavidePairLink").flatMap(URL.init(string:))
    static let pairOffer = defaults.string(forKey: "NavidePairOffer").flatMap(parseOffer)
    static let badProof = defaults.bool(forKey: "NavideBadProof")
    static let set = defaults.string(forKey: "NavideSet")
    static var unpair = defaults.bool(forKey: "NavideUnpair")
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
    static var answer: Int? = defaults.object(forKey: "NavideAnswer") as? Int ?? Int(defaults.string(forKey: "NavideAnswer") ?? "")
}
#endif
