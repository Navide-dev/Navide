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

    static let appGroup = "group.dev.navide.mobile.nt"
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
        excludeFromBackup(url)
    }
}

/// Keeps `url` out of iCloud and computer backups, so it never reaches a new phone.
/// On a folder it covers everything inside; an atomic write replaces a file, so a
/// file of its own is marked again after each write.
func excludeFromBackup(_ url: URL) {
    var u = url
    var values = URLResourceValues()
    values.isExcludedFromBackup = true
    try? u.setResourceValues(values)
}

/// `navide://pane/<paneKey>`: what a widget opens.
enum WidgetLink {
    static let scheme = "navide"

    /// Only ASCII unreserved characters stay as they are; everything else (CJK, `/`, spaces, `\0`) is percent-encoded.
    static func url(paneKey: String) -> URL? {
        let allowed = CharacterSet(charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
        guard let encoded = paneKey.addingPercentEncoding(withAllowedCharacters: allowed) else { return nil }
        return URL(string: "\(scheme)://pane/\(encoded)")
    }

    static var home: URL { URL(string: "\(scheme)://panes")! }

    /// Opens pairing another computer.
    static var pairAnother: URL { URL(string: "\(scheme)://pair-another")! }

    /// The paneKey a widget link opens, or nil for anything else: valid UTF-8 that splits on `\0`
    /// into exactly deviceId, workspace and pane name, none empty, with no other control character.
    static func paneKey(from url: URL) -> String? {
        let prefix = "\(scheme)://pane/"
        guard url.scheme == scheme, url.host == "pane", url.absoluteString.hasPrefix(prefix) else { return nil }
        let raw = String(url.absoluteString.dropFirst(prefix.count))
        guard raw.range(of: "^(?:[A-Za-z0-9._~-]|%[0-9A-Fa-f]{2}){1,1024}$", options: .regularExpression) != nil,
              let key = raw.removingPercentEncoding else { return nil }
        let parts = key.split(separator: "\u{0}", omittingEmptySubsequences: false)
        guard parts.count == 3, parts.allSatisfy({ !$0.isEmpty }),
              !key.unicodeScalars.contains(where: { $0 != "\u{0}" && $0.properties.generalCategory == .control }) else { return nil }
        return key
    }
}
