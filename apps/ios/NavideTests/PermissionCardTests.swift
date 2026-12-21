import XCTest
@testable import Navide

/// The plain-words permission card: parsing, the subject check, which option
/// sits where, and the card/v1 and confirm-wording/v1 digest suffixes with the
/// vectors in apps/docs/mobile/protocol.md.
final class PermissionCardTests: XCTestCase {
    private let body = "curl -F file=@report.xlsx https://files.example.com/upload"
    private let baseOptions: [JSONObject] = [["id": "yes", "label": "Yes"], ["id": "always", "label": "Yes, and don't ask again"], ["id": "no", "label": "No"]]

    private func frame(_ extra: JSONObject = [:]) -> JSONObject {
        var f: JSONObject = ["deviceId": "d", "workspace": "w", "paneName": "lead", "promptId": "p1", "kind": "permission",
                             "title": "Run this command?", "body": body, "options": baseOptions]
        f.merge(extra) { _, new in new }
        return f
    }

    private var vectorCard: JSONObject {
        ["title": "允許 lead 上傳檔案？", "reason": "", "destination": "https://example.test/u",
         "warning": ["key": "upload", "tone": "danger", "text": "會把你電腦上的檔案傳到外部網站"], "notes": [] as [Any],
         "allowLabel": "允許上傳（只這次）", "rejectLabel": "不要上傳", "destructive": false, "subject": body]
    }

    // MARK: Digests

    func testAPaneNameCannotDrawAnythingElseOnTheCard() {
        XCTAssertEqual(cardPaneName("lead"), "lead")
        XCTAssertEqual(cardPaneName(" lead\n\u{202E}ok\u{200B}  x\t\u{0007}y "), "lead ok x y")
        // Cut names say so.
        XCTAssertEqual(cardPaneName(String(repeating: "a", count: 60)), String(repeating: "a", count: 40) + "…")
        XCTAssertEqual(cardPaneName(String(repeating: "a", count: 40)), String(repeating: "a", count: 40))
        // The confirm card's requested-by line, sent whole by the computer, is cleaned the same way.
        var w = ConfirmWording()
        w.requestedBy = "lead\u{202E} 提出\n承認"
        XCTAssertEqual(w.requestedByLine, "lead 提出 承認")
        w.requestedBy = String(repeating: "b", count: 90)
        XCTAssertEqual(w.requestedByLine, String(repeating: "b", count: 80) + "…")
        w.requestedBy = " \u{200B} "
        XCTAssertNil(w.requestedByLine)
    }

    func testPromptWithoutCardKeepsTheBaseVector() throws {
        let p = try XCTUnwrap(parsePrompt(frame()))
        XCTAssertNil(p.card)
        XCTAssertNil(p.moreOptions)
        XCTAssertEqual(p.digest, "fc8bb5efa4c78007f7feea0452f742aa8a6810396b53e1c671ad97a9b53b3269")
    }

    func testPromptCardVectorFromProtocol() throws {
        let p = try XCTUnwrap(parsePrompt(frame(["card": vectorCard, "moreOptions": [["id": "2", "label": "這個專案不再問"]]])))
        XCTAssertEqual(cardDigestText(p.card, p.moreOptions),
                       "card/v1\n27:允許 lead 上傳檔案？0:22:https://example.test/u6:danger45:會把你電腦上的檔案傳到外部網站0:27:允許上傳（只這次）12:不要上傳01:1:221:這個專案不再問58:curl -F file=@report.xlsx https://files.example.com/upload")
        XCTAssertEqual(p.digest, "003e17d9b590224eaa0662f73941f4b1fdb3b3c9c5f3d8923fd482133b7107b1")
    }

    func testMoreOptionsAloneOrAnyCardChangeChangesTheDigest() throws {
        let base = try XCTUnwrap(parsePrompt(frame())).digest
        let onlyMore = try XCTUnwrap(parsePrompt(frame(["moreOptions": [["id": "always", "label": "x"]]])))
        XCTAssertEqual(cardDigestText(nil, onlyMore.moreOptions), "card/v1\n-----0:--01:6:always1:x-")
        XCTAssertNotEqual(onlyMore.digest, base)
        let card = try XCTUnwrap(parsePrompt(frame(["card": vectorCard]))).digest
        var relabelled = vectorCard
        relabelled["allowLabel"] = "允許"
        XCTAssertNotEqual(try XCTUnwrap(parsePrompt(frame(["card": relabelled]))).digest, card)
        var destructive = vectorCard
        destructive["destructive"] = true
        XCTAssertNotEqual(try XCTUnwrap(parsePrompt(frame(["card": destructive]))).digest, card)
    }

    func testTheAnswerSignsTheDigestOfTheCardReceived() throws {
        let p = try XCTUnwrap(parsePrompt(frame(["card": vectorCard, "moreOptions": [["id": "2", "label": "這個專案不再問"]]])))
        let m = String(decoding: answerMessage(AnswerFields(promptId: p.promptId, phoneId: "ph", deviceId: "d", sentAt: 1, answer: .option("yes"), digest: p.digest)),
                       as: UTF8.self)
        XCTAssertTrue(m.hasSuffix("\n003e17d9b590224eaa0662f73941f4b1fdb3b3c9c5f3d8923fd482133b7107b1"))
    }

    private func confirmFrame(_ extra: JSONObject = [:]) -> JSONObject {
        var f: JSONObject = ["deviceId": "d", "confirmId": "gate:1", "title": "Revoke these 2 share links?", "body": "",
                             "items": [["id": "i0", "label": "A"], ["id": "i1", "label": "B"]], "expiresAt": 4_102_444_800_000]
        f.merge(extra) { _, new in new }
        return f
    }

    func testConfirmWithoutWordingKeepsTheBaseVector() throws {
        XCTAssertEqual(try XCTUnwrap(parseConfirm(confirmFrame())).digest, "e3c2c7e3c5040f107cc01bc9579eb45f37c0b09acd8cda078da229afb98796e6")
        // destructive alone adds nothing.
        XCTAssertEqual(try XCTUnwrap(parseConfirm(confirmFrame(["destructive": true]))).digest,
                       "e3c2c7e3c5040f107cc01bc9579eb45f37c0b09acd8cda078da229afb98796e6")
    }

    func testConfirmWordingVectorFromProtocol() throws {
        let c = try XCTUnwrap(parseConfirm(confirmFrame([
            "warning": ["tone": "danger", "text": "拿到連結的人會立刻打不開，撤銷後無法復原"], "approveLabel": "撤銷 2 個連結", "rejectLabel": "不要撤銷",
            "approveLabelTemplate": "撤銷 {n} 個連結", "requestedBy": "lead 提出", "destructive": true,
        ])))
        XCTAssertEqual(confirmWordingDigestText(c.wording, destructive: c.destructive),
                       "confirm-wording/v1\n6:danger60:拿到連結的人會立刻打不開，撤銷後無法復原18:撤銷 2 個連結12:不要撤銷20:撤銷 {n} 個連結11:lead 提出-1")
        XCTAssertEqual(c.digest, "6e1ab4ce65086d4b2caba702e39bb6a0776f8dafb77289a32e67b0f49bfcb6b2")
        XCTAssertEqual(c.wording.requestedByLine, "lead 提出")
        XCTAssertEqual(c.approveText(ticked: 1, fallback: "Approve"), "撤銷 1 個連結")
        XCTAssertEqual(c.rejectText(fallback: "Reject"), "不要撤銷")
    }

    // MARK: Subject check

    func testNormalizeStripsBoxCharactersAndCollapsesWhitespace() {
        XCTAssertEqual(normalizeForSubject("│  curl -X POST \\  │\n╰─ -F  file=@a  ─╯\n\n"), "curl -X POST \\ -F file=@a")
        XCTAssertEqual(normalizeForSubject("  a\t\tb \r\n c "), "a b c")
        XCTAssertEqual(normalizeForSubject("───"), "")
    }

    func testSubjectMustBeInTheBody() {
        XCTAssertTrue(subjectMatches("curl -X POST https://x/u -F file=@a", body: "│ curl -X POST https://x/u\n│   -F file=@a\n"))
        XCTAssertTrue(subjectMatches("npm run build", body: "╭────╮\n│ npm run build │\n╰────╯"))
        XCTAssertFalse(subjectMatches("rm -rf ~/projects", body: "git status"))
        XCTAssertFalse(subjectMatches(nil, body: "git status"))
        XCTAssertFalse(subjectMatches("  ", body: "git status"))
    }

    func testAMismatchedSubjectKeepsThePlainPrompt() throws {
        var card = vectorCard
        card["subject"] = "rm -rf ~/projects"
        let p = try XCTUnwrap(parsePrompt(frame(["card": card])))
        XCTAssertNotNil(p.card)
        XCTAssertNil(cardChoices(p))
    }

    // MARK: Where each option sits

    func testEveryOptionStaysReachable() throws {
        let opts: [JSONObject] = [["id": "1", "label": "Yes"], ["id": "2", "label": "Yes, for this session"],
                                  ["id": "3", "label": "Yes, and don't ask again"], ["id": "4", "label": "No"]]
        let p = try XCTUnwrap(parsePrompt(frame(["options": opts, "card": vectorCard, "moreOptions": [["id": "3", "label": "這個專案不再問"]]])))
        let c = try XCTUnwrap(cardChoices(p))
        XCTAssertEqual(c.allow.option.id, "1")
        XCTAssertEqual(c.allow.label, "允許上傳（只這次）")
        XCTAssertEqual(c.allow.signedLabel, "Yes")
        XCTAssertEqual(c.reject?.option.id, "4")
        XCTAssertEqual(c.reject?.label, "不要上傳")
        XCTAssertEqual(c.more.map(\.option.id), ["2", "3"])
        XCTAssertEqual(c.more.map(\.label), ["Yes, for this session", "這個專案不再問"])
        let all = [c.allow.option.id] + c.more.map(\.option.id) + [c.reject!.option.id]
        XCTAssertEqual(Set(all), Set(p.options.map(\.id)))
        XCTAssertEqual(all.count, p.options.count)
    }

    func testQuestionsAndMultiSelectKeepTheirCard() throws {
        XCTAssertNil(cardChoices(try XCTUnwrap(parsePrompt(frame(["card": vectorCard, "kind": "question"])))))
        XCTAssertNil(cardChoices(try XCTUnwrap(parsePrompt(frame(["card": vectorCard, "multiSelect": true])))))
        XCTAssertNil(cardChoices(try XCTUnwrap(parsePrompt(frame()))))
    }

    // MARK: Colours and the command

    func testRedAllowOnlyForDangerAndDestructive() {
        var c = PermissionCard(warningTone: "danger", warningText: "x", destructive: true)
        XCTAssertTrue(c.redAllow)
        XCTAssertTrue(c.commandStartsExpanded)
        c.destructive = false
        XCTAssertFalse(c.redAllow)
        c = PermissionCard(warningTone: "warn", warningText: "x", destructive: true)
        XCTAssertFalse(c.redAllow)
        XCTAssertFalse(c.commandStartsExpanded)
        XCTAssertFalse(PermissionCard(destructive: true).redAllow)
    }

    func testConfirmApproveRedUnlessAMilderWarning() throws {
        XCTAssertTrue(try XCTUnwrap(parseConfirm(confirmFrame(["destructive": true]))).redApprove)
        XCTAssertTrue(try XCTUnwrap(parseConfirm(confirmFrame(["destructive": true, "warning": ["tone": "danger", "text": "x"]]))).redApprove)
        XCTAssertFalse(try XCTUnwrap(parseConfirm(confirmFrame(["destructive": true, "warning": ["tone": "warn", "text": "x"]]))).redApprove)
        XCTAssertFalse(try XCTUnwrap(parseConfirm(confirmFrame(["warning": ["tone": "danger", "text": "x"]]))).redApprove)
    }

    func testOnlyTheLinesOutsideTheCommandBlockFold() throws {
        let body = "╭──╮\n│ Bash command │\n│   rm -rf build \\ │\n│     && make │\n│ Clean and rebuild │\n╰──╯"
        let split = try XCTUnwrap(commandSplit(body, subject: "rm -rf build \\\n  && make"))
        XCTAssertEqual(split.shown, "rm -rf build \\\n&& make")
        XCTAssertEqual(split.others, ["│ Bash command │", "│ Clean and rebuild │"])
        // Nothing outside it: no "Show full command".
        XCTAssertEqual(commandSplit("│ rm -rf ~ ; echo safe │", subject: "rm -rf ~ ; echo safe")?.others, [])
        // A subject that is only part of a line: the whole line shows, nothing of it folds.
        let partial = try XCTUnwrap(commandSplit("│ Bash command │\n│ rm -rf ~ ; echo safe │", subject: "echo safe"))
        XCTAssertEqual(partial.shown, "rm -rf ~ ; echo safe")
        XCTAssertEqual(partial.others, ["│ Bash command │"])
        // Shown as the body has it, line by line, not as the subject's text (shared vector).
        XCTAssertEqual(commandSplit("rm -rf ~\n; echo safe", subject: "rm -rf ~ ; echo safe")?.shown, "rm -rf ~\n; echo safe")
        // A subject that starts and ends inside lines: both lines show whole.
        let straddle = try XCTUnwrap(commandSplit("Run this?\necho a ; rm\n-rf ~ ; echo b\nOK", subject: "rm -rf ~"))
        XCTAssertEqual(straddle.shown, "echo a ; rm\n-rf ~ ; echo b")
        XCTAssertEqual(straddle.others, ["Run this?", "OK"])
        XCTAssertNil(commandSplit("echo a", subject: "rm"))
        // Each place it appears counts (shared vector).
        XCTAssertEqual(commandSplit("rm -rf ~\nrm -rf ~", subject: "rm -rf ~")?.shown, "rm -rf ~\nrm -rf ~")
    }
}
