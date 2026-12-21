import XCTest
@testable import Navide

/// The demo computer words its settings catalog in the phone's language, as a real one does
/// (demoSettingsLabels.json over the English demoSettings.json).
final class DemoSettingsLabelsTests: XCTestCase {
    private func demo() throws -> JSONObject {
        let url = try XCTUnwrap(Bundle.main.url(forResource: "demoSettings", withExtension: "json"))
        return try XCTUnwrap(try JSONSerialization.jsonObject(with: Data(contentsOf: url)) as? JSONObject)
    }

    private func worded(_ f: JSONObject, _ lang: String) -> JSONObject {
        let words = demoSettingsLabels[lang] ?? [:]
        return wordDemoCatalog(f) { key, en in words[key] ?? en }
    }

    /// The frame with every worded string replaced by its key: what wording must leave alone.
    private func skeleton(_ f: JSONObject) -> NSDictionary { wordDemoCatalog(f) { key, _ in key } as NSDictionary }

    private func sectionLabels(_ f: JSONObject) -> [String] { (f["sections"] as? [JSONObject] ?? []).compactMap { str($0["label"]) } }

    func testChineseAndJapaneseWordTheSectionsAndLeaveTheRestAlone() throws {
        let en = try demo()
        for lang in ["zh-TW", "ja-JP"] {
            let f = worded(en, lang)
            XCTAssertEqual(skeleton(f), skeleton(en), lang)
            let changed = zip(sectionLabels(en), sectionLabels(f)).filter { $0 != $1 }
            // Every section but "Navide Cloud" and "App Lock", names the desktop keeps too.
            XCTAssertEqual(changed.count, sectionLabels(en).count - 2, lang)
        }
        let zh = sectionLabels(worded(en, "zh-TW"))
        XCTAssertTrue(zh.contains("一般") && zh.contains("更新") && zh.contains("Navide 外掛"), "\(zh)")
        XCTAssertTrue(sectionLabels(worded(en, "ja-JP")).contains("Navide プラグイン"))
    }

    func testEnglishAndUnknownLanguagesKeepTheFileAsIs() throws {
        let en = try demo()
        XCTAssertEqual(worded(en, "") as NSDictionary, en as NSDictionary)
        XCTAssertEqual(worded(en, "xx-YY") as NSDictionary, en as NSDictionary)
    }

    func testEveryOverlayKeyNamesAStringOfTheDemoCatalog() throws {
        var keys = Set<String>()
        _ = wordDemoCatalog(try demo()) { key, en in keys.insert(key); return en }
        XCTAssertEqual(demoSettingsLabels.count, 10)
        for (lang, words) in demoSettingsLabels {
            XCTAssertEqual(Set(words.keys).subtracting(keys), [], lang)
        }
    }

    func testTheAppLanguageMapsAsTheComputerMapsTheHelloLocale() {
        XCTAssertEqual(demoSettingsLanguage("zh-Hant-TW"), "zh-TW")
        XCTAssertEqual(demoSettingsLanguage("zh-TW"), "zh-TW")
        XCTAssertEqual(demoSettingsLanguage("zh-HK"), "zh-TW")
        XCTAssertEqual(demoSettingsLanguage("zh-Hans-CN"), "zh-CN")
        XCTAssertEqual(demoSettingsLanguage("zh"), "zh-CN")
        XCTAssertEqual(demoSettingsLanguage("ja-JP"), "ja-JP")
        XCTAssertEqual(demoSettingsLanguage("ja"), "ja-JP")
        XCTAssertEqual(demoSettingsLanguage("pt-PT"), "pt-BR")
        XCTAssertEqual(demoSettingsLanguage("en-US"), "")
        XCTAssertEqual(demoSettingsLanguage("xx"), "")
        XCTAssertEqual(demoSettingsLanguage(nil), "")
    }
}
