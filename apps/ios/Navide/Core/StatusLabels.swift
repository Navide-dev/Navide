import Foundation

/// The desktop's own words for pane statuses, copied from the desktop catalogs
/// into paneStatus.json (same file as apps/mobile/src/i18n/generated in the removed Expo app, see git history).
struct StatusLabels {
    private let table: [String: [String: String]]
    private static let fallback = "en-US"

    init(bundle: Bundle = .main) {
        if let url = bundle.url(forResource: "paneStatus", withExtension: "json"),
           let data = try? Data(contentsOf: url),
           let root = try? JSONDecoder().decode([String: [String: String]].self, from: data) {
            table = root
        } else {
            table = [:]
        }
    }

    init(table: [String: [String: String]]) { self.table = table }

    func pickLocale(_ locale: Locale) -> String {
        let language = locale.language.languageCode?.identifier ?? ""
        let region = locale.region?.identifier ?? ""
        let script = locale.language.script?.identifier ?? ""
        let tag = region.isEmpty ? language : "\(language)-\(region)"
        if table[tag] != nil { return tag }
        // zh-Hant-TW / zh-Hant → zh-TW; zh-Hans → zh-CN
        if language == "zh" { return script == "Hans" || (script.isEmpty && region == "CN") ? "zh-CN" : "zh-TW" }
        return table.keys.sorted().first { $0.hasPrefix("\(language)-") } ?? Self.fallback
    }

    func label(_ status: String, locale: Locale = .current) -> String {
        table[pickLocale(locale)]?[status] ?? table[Self.fallback]?[status] ?? status
    }
}
