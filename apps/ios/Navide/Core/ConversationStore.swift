import Foundation

/// What the phone and its panes said to each other, kept on this phone so a
/// pane's conversation is still there after the app restarts: the last 100
/// sent messages and the last 100 replies. Excluded from backups; removed on unpair.
struct ConversationStore {
    struct Saved: Codable, Equatable {
        var sent: [SentMessage]
        var replies: [PaneReply]
    }

    var url: URL = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        .appendingPathComponent("conversation.json")

    func load() -> Saved {
        guard let data = try? Data(contentsOf: url), let saved = try? JSONDecoder().decode(Saved.self, from: data) else {
            return Saved(sent: [], replies: [])
        }
        return saved
    }

    func save(_ saved: Saved) {
        guard let data = try? JSONEncoder().encode(saved) else { return }
        try? FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        try? data.write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
        var u = url
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try? u.setResourceValues(values)
    }

    func clear() { try? FileManager.default.removeItem(at: url) }
}
