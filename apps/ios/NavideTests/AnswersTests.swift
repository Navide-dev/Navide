import XCTest
@testable import Navide

final class AnswersTests: XCTestCase {
    private func prompt(multiSelect: Bool = false, allowText: Bool = false, allowKeys: Bool = false) -> Prompt {
        Prompt(
            deviceId: "d", workspace: "w", paneName: "n", promptId: "q", kind: .question, title: "t", body: "",
            options: [PromptOption(id: "1", label: "A"), PromptOption(id: "2", label: "B"), PromptOption(id: "3", label: "C")],
            allowText: allowText, multiSelect: multiSelect, allowKeys: allowKeys
        )
    }

    func testSingleOptionOnlyForOfferedIds() {
        XCTAssertEqual(optionAnswer(prompt(), "2"), .option("2"))
        XCTAssertNil(optionAnswer(prompt(), "9"))
    }

    func testMultiSelectSendsTickedIdsInPromptOrderPlusText() {
        let p = prompt(multiSelect: true, allowText: true)
        XCTAssertEqual(multiAnswer(p, picked: ["3", "1"], text: ""), .options(["1", "3"], text: nil))
        XCTAssertEqual(multiAnswer(p, picked: ["2"], text: "also docs"), .options(["2"], text: "also docs"))
        XCTAssertEqual(multiAnswer(p, picked: [], text: "only text"), .options([], text: "only text"))
        XCTAssertNil(multiAnswer(p, picked: [], text: "   "))
        // Ids the prompt never offered are dropped.
        XCTAssertNil(multiAnswer(p, picked: ["x"], text: ""))
        // Without a text row the text is ignored.
        XCTAssertEqual(multiAnswer(prompt(multiSelect: true), picked: ["1"], text: "ignored"), .options(["1"], text: nil))
        XCTAssertNil(multiAnswer(prompt(), picked: ["1"], text: ""))
    }

    func testFreeTextOnlyOnSingleChoicePromptsThatAllowIt() {
        XCTAssertEqual(textAnswer(prompt(allowText: true), "use sqlite"), .text("use sqlite"))
        XCTAssertNil(textAnswer(prompt(allowText: true), " "))
        XCTAssertNil(textAnswer(prompt(), "x"))
        XCTAssertNil(textAnswer(prompt(multiSelect: true, allowText: true), "x"))
    }

    func testKeysPadAddsNamedKeysAndTypedCharactersUpTo32() {
        var keys = addKey([], "Down")
        keys = addKey(keys, "Enter")
        keys = addKey(keys, "NotAKey")
        XCTAssertEqual(keys, ["Down", "Enter"])
        XCTAssertEqual(addTyped(keys, "y\n中"), ["Down", "Enter", "y", "中"])
        XCTAssertEqual(addTyped([], String(repeating: "a", count: 40)).count, 32)
        XCTAssertEqual((1...40).reduce([String]()) { acc, _ in addKey(acc, "Up") }.count, 32)
        XCTAssertEqual(keysAnswer(prompt(allowKeys: true), keys), .keys(["Down", "Enter"]))
        XCTAssertNil(keysAnswer(prompt(allowKeys: true), []))
        XCTAssertNil(keysAnswer(prompt(), keys))
    }

    func testAPermanentOptionIsAnOrdinaryChoice() {
        // "Yes, and don't ask again" is one of the CLI's own options: the phone sends it like any other.
        let p = Prompt(
            deviceId: "d", workspace: "w", paneName: "n", promptId: "q", kind: .permission, title: "Run this command?", body: "npm run build",
            options: [PromptOption(id: "yes", label: "Yes"), PromptOption(id: "always", label: "Yes, and don't ask again"), PromptOption(id: "no", label: "No")],
            allowText: false, multiSelect: false, allowKeys: false
        )
        XCTAssertEqual(optionAnswer(p, "always"), .option("always"))
    }

    private func reply(_ id: String, _ at: Int64, pane: String = "n") -> PaneReply {
        PaneReply(replyId: id, deviceId: "d", workspace: "w", paneName: pane, inReplyTo: "", text: "hi \(id)", at: at)
    }

    func testRepliesAreDedupedNewestFirstAndCapped() {
        var list = addReply([], reply("a", 1))
        list = addReply(list, reply("b", 2))
        list = addReply(list, reply("a", 3))
        XCTAssertEqual(list.map(\.replyId), ["b", "a"])
        let capped = (1...105).reduce([PaneReply]()) { acc, i in addReply(acc, reply("r\(i)", Int64(i))) }
        XCTAssertEqual(capped.count, 100)
        XCTAssertEqual(capped.first?.replyId, "r105")
    }

    func testConversationMergesSentAndRepliesNewestFirst() {
        struct Sent { let key: String; let at: Int64 }
        let items = conversation([Sent(key: "s1", at: 10), Sent(key: "s2", at: 30)], [reply("r1", 20)], key: { $0.key }, at: { $0.at })
        XCTAssertEqual(items.map(\.key), ["s2", "reply:r1", "s1"])
        if case .reply = items[1] {} else { XCTFail("expected a reply") }
        if case .sent = items[0] {} else { XCTFail("expected a sent item") }
        XCTAssertEqual(repliesFor([reply("a", 1), reply("b", 2, pane: "other")], deviceId: "d", workspace: "w", paneName: "n").map(\.replyId), ["a"])
    }
}
