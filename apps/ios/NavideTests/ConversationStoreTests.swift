import XCTest
@testable import Navide

final class ConversationStoreTests: XCTestCase {
    /// Sent messages and pane replies stay out of backups, each save included (an atomic write replaces the file).
    func testTheConversationIsExcludedFromBackupAfterEachSave() throws {
        let store = ConversationStore(url: FileManager.default.temporaryDirectory.appendingPathComponent("conversation-\(UUID().uuidString).json"))
        defer { store.clear() }
        for _ in 0..<2 {
            store.save(ConversationStore.Saved(sent: [], replies: []))
            XCTAssertEqual(try store.url.resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup, true)
        }
    }
}
