import Foundation

/// What the app last knew about the panes, for the widgets. It is written to
/// the shared app-group container whenever the roster changes. It holds names
/// and states only — no key, token or message text.
struct WidgetSnapshot: Codable, Equatable {
    enum State: String, Codable { case busy, attention, idle, offline }
    enum Kind: String, Codable { case permission, question }

    struct Pane: Codable, Equatable {
        /// The app's paneKey, to open this pane from the widget.
        let key: String
        let name: String
        let workspace: String
        let state: State
        let awaitingKind: Kind?
    }

    var paired: Bool
    var deviceName: String
    var panes: [Pane]
    /// Milliseconds since the epoch.
    var updatedAt: Int64

    static let appGroup = "group.dev.navide.mobile"
    static let widgetKind = "PanesWidget"
    /// The app language picked in the app (absent: the phone's language), in the app group's defaults.
    static let languageKey = "navide.language"
    private static let fileName = "widget-snapshot.json"

    var waiting: [Pane] { panes.filter { $0.state == .attention } }
    func count(_ state: State) -> Int { panes.filter { $0.state == state }.count }

    /// The same content, ignoring when it was written.
    func sameContent(as other: WidgetSnapshot?) -> Bool {
        guard let other else { return false }
        return paired == other.paired && deviceName == other.deviceName && panes == other.panes
    }

    static var unpaired: WidgetSnapshot { WidgetSnapshot(paired: false, deviceName: "", panes: [], updatedAt: 0) }

    private static var fileURL: URL? {
        FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: appGroup)?.appendingPathComponent(fileName)
    }

    static func load(from url: URL? = fileURL) -> WidgetSnapshot {
        guard let url, let data = try? Data(contentsOf: url),
              let s = try? JSONDecoder().decode(WidgetSnapshot.self, from: data) else { return .unpaired }
        return s
    }

    func save(to url: URL? = WidgetSnapshot.fileURL) {
        guard let url, let data = try? JSONEncoder().encode(self) else { return }
        try? data.write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }
}

/// `navide://pane/<paneKey>`: what a widget opens.
enum WidgetLink {
    static let scheme = "navide"

    static func url(paneKey: String) -> URL? {
        var allowed = CharacterSet.alphanumerics
        allowed.insert(charactersIn: "-._~")
        guard let encoded = paneKey.addingPercentEncoding(withAllowedCharacters: allowed) else { return nil }
        return URL(string: "\(scheme)://pane/\(encoded)")
    }

    static var home: URL { URL(string: "\(scheme)://panes")! }

    /// Opens pairing another computer.
    static var pairAnother: URL { URL(string: "\(scheme)://pair-another")! }

    /// The paneKey a widget link opens, or nil for anything else.
    static func paneKey(from url: URL) -> String? {
        guard url.scheme == scheme, url.host == "pane" else { return nil }
        let raw = url.absoluteString.dropFirst("\(scheme)://pane/".count)
        guard let key = String(raw).removingPercentEncoding, !key.isEmpty else { return nil }
        return key
    }
}
