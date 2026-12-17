import XCTest

/// The app's text follows the desktop app's translations
/// (src/renderer/src/i18n/locales): French punctuation and quotes take a
/// no-break space, German says Sie, Japanese says コンピューター, Korean ends in 해요체
/// and keeps agent and pane in English.
final class LocalizationToneTests: XCTestCase {
    private func values(_ lang: String) throws -> [(String, String)] {
        let app = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        var strings: [String: Any] = [:]
        for file in ["Navide/Resources/Localizable.xcstrings", "Shared/Widget.xcstrings"] {
            let root = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(contentsOf: app.appendingPathComponent(file))) as? [String: Any])
            strings.merge(try XCTUnwrap(root["strings"] as? [String: Any])) { a, _ in a }
        }
        return strings.compactMap { key, entry in
            guard let e = entry as? [String: Any], let l = (e["localizations"] as? [String: Any])?[lang] as? [String: Any],
                  let v = (l["stringUnit"] as? [String: Any])?["value"] as? String else { return nil }
            return (key, v)
        }
    }

    private func check(_ lang: String, _ pattern: String, _ why: String) throws {
        let re = try NSRegularExpression(pattern: pattern)
        for (key, v) in try values(lang) where re.firstMatch(in: v, range: NSRange(v.startIndex..., in: v)) != nil {
            XCTFail("\(lang) \(key): \(why): \(v)")
        }
    }

    func testFrenchUsesANoBreakSpace() throws {
        try check("fr", " [?!:;»]|« ", "a no-break space (U+00A0) before ? ! : ; » and after «")
    }

    func testGermanSaysSie() throws {
        // Whole words only: "deinstallieren" is not "dein".
        try check("de", #"(?<!\p{L})([Dd]u|[Dd]ich|[Dd]ir|[Dd]ein(e|er|es|em|en)?)(?!\p{L})"#
                  + #"|(?<!\p{L})(Versuche|Verwende|Melde|Tippe|Wähle|Öffne|Gib|Prüfe|Hake) (es|dich|dasselbe|mindestens|\p{L}+e(?!\p{L}))"#,
                  "Sie, not du")
        try check("de", #"(?<!\p{L})Telefon(e|s)?(?!\p{L})"#, "Smartphone, as on the desktop")
    }

    func testJapaneseSaysComputer() throws {
        try check("ja", "パソコン", "コンピューター, as on the desktop")
    }

    func testKoreanEndsInHaeyo() throws {
        // Every sentence, not only the last.
        try check("ko", #"(니다|니까)(?=[.?!]|\s|$)"#, "해요체, as on the desktop")
    }

    func testKoreanKeepsAgentAndPaneInEnglish() throws {
        try check("ko", "에이전트|패널|패인", "agent and pane stay in English, as on the desktop")
    }
}
