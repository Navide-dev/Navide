import XCTest
@testable import Navide

/// Expected values were produced by the TypeScript client (apps/mobile, the removed Expo app, see git history), the same
/// vectors as the Android SigningTest, so all three agree byte for byte. The key
/// comes from an obviously fake fixed seed (0xa0..0xbf), never a real key.
final class SigningTests: XCTestCase {
    private let phone = PhoneKeys(secretKey: (0..<32).map { UInt8(0xa0 + $0) })
    private func text(_ b: [UInt8]) -> String { String(decoding: b, as: UTF8.self) }

    func testSha256hexOfEmptyAndUnicode() {
        XCTAssertEqual(sha256hex(""), "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855")
        XCTAssertEqual(sha256hex("修 bug ✓"), "ccea74df1ecd991cfc6efb09b9b11a2f3d726a6547e627c37d17dba75694d485")
    }

    func testDispatchMessageListsEveryFieldInOrder() {
        let m = text(dispatchMessage(DispatchFields(msgKey: "k", phoneId: "p", deviceId: "d", workspace: "w", paneName: "n", mode: .queue, sentAt: 1_700_000_000_000, text: "")))
        XCTAssertEqual(m, "navide/mobile-dispatch/v1\nk\np\nd\nw\nn\nqueue\n1700000000000\n\(sha256hex(""))")
    }

    func testDispatchSignatureMatchesTypeScript() {
        let m = dispatchMessage(DispatchFields(msgKey: "k1", phoneId: "p1", deviceId: "d1", workspace: "w", paneName: "Docs 中", mode: .interrupt, sentAt: 1_700_000_000_123, text: "修 bug ✓"))
        XCTAssertEqual(phone.sign(m), "32wzH2fL55dm8pOEhwQIn3V6EMAkxIWsOnWIgleGv0Y0NxQiET6Xw3o3E90g5AOd8wjUS6CLtoJx2av8ZMQaDQ")
    }

    func testAnswerMessageTextOptionsAndKeys() {
        func msg(_ a: AnswerChoice) -> String { text(answerMessage(AnswerFields(promptId: "q", phoneId: "p", deviceId: "d", sentAt: 5, answer: a, digest: "g"))) }
        XCTAssertEqual(msg(.text("yes")), "navide/mobile-answer/v2\nq\np\nd\ntext\n\n5\n\(sha256hex("yes"))\ng")
        XCTAssertEqual(msg(.options(["1", "3"], text: nil)), "navide/mobile-answer/v2\nq\np\nd\noptions\n1,3\n5\n\(sha256hex(""))\ng")
        XCTAssertEqual(msg(.options(["2"], text: "also docs")), "navide/mobile-answer/v2\nq\np\nd\noptions\n2\n5\n\(sha256hex("also docs"))\ng")
        XCTAssertEqual(msg(.options([], text: "only text")), "navide/mobile-answer/v2\nq\np\nd\noptions\n\n5\n\(sha256hex("only text"))\ng")
        XCTAssertEqual(msg(.option("2")), "navide/mobile-answer/v2\nq\np\nd\noption\n2\n5\n\(sha256hex(""))\ng")
        XCTAssertEqual(msg(.keys(["Down", "Enter"])), "navide/mobile-answer/v2\nq\np\nd\nkeys\n\n5\n\(sha256hex("Down Enter"))\ng")
    }

    func testPromptDigestCoversTitleBodyOptionsAndFlags() {
        let opts = [PromptOption(id: "1", label: "A")]
        XCTAssertEqual(promptDigest(title: "t", body: "b", options: opts, multiSelect: true, allowText: false, allowKeys: true), sha256hex("t\nb\n1\tA\n101"))
        XCTAssertNotEqual(
            promptDigest(title: "t", body: "b", options: opts, multiSelect: true, allowText: false, allowKeys: true),
            promptDigest(title: "t", body: "b", options: [PromptOption(id: "1", label: "B")], multiSelect: true, allowText: false, allowKeys: true)
        )
        // Same value as the TypeScript sha256hex of the protocol string.
        XCTAssertEqual(
            promptDigest(title: "t", body: "b", options: [PromptOption(id: "1", label: "A"), PromptOption(id: "2", label: "B 中")], multiSelect: true, allowText: false, allowKeys: true),
            "9575ba60baab555ed2e0af1f39394d03b1777bd342686c2f6dc2f6cc8c6e12ef"
        )
    }

    func testAnswerSignatureMatchesTypeScript() {
        let digest = "9575ba60baab555ed2e0af1f39394d03b1777bd342686c2f6dc2f6cc8c6e12ef"
        let m = answerMessage(AnswerFields(promptId: "q1", phoneId: "p1", deviceId: "d1", sentAt: 5, answer: .keys(["Down", "Enter"]), digest: digest))
        XCTAssertEqual(phone.sign(m), "9tJdLSqIVOwlR4uVmw9RE6MSWMiMflxuLJrY1fuNbMnSPUDTFhgqrj3bDCjy6Sm3-eQzIl0sCGaB3xaEvX9QDQ")
    }

    func testSigningIsDeterministic() {
        let m = utf8("same message")
        XCTAssertEqual(phone.sign(m), phone.sign(m))
        XCTAssertTrue(verifySignature(publicKey: phone.publicKey, message: m, signature: phone.sign(m)))
    }

    func testAnswerFrameCarriesOnlyTheFieldsOfItsChoice() {
        let keys = parseFrame(answerFrame(AnswerRequest(deviceId: "d", promptId: "q", answer: .keys(["Up", "x"]), digest: "g"), sentAt: 5, sig: "s"))!
        XCTAssertEqual(keys["choice"] as? String, "keys")
        XCTAssertEqual(keys["keys"] as? [String], ["Up", "x"])
        XCTAssertNil(keys["optionIds"])
        XCTAssertNil(keys["digest"])
        XCTAssertEqual(millis(keys["sentAt"]), 5)
        let one = parseFrame(answerFrame(AnswerRequest(deviceId: "d", promptId: "q", answer: .option("2"), digest: "g"), sentAt: 5, sig: "s"))!
        XCTAssertEqual(one["optionIds"] as? [String], ["2"])
        XCTAssertNil(one["text"])
        let multi = parseFrame(answerFrame(AnswerRequest(deviceId: "d", promptId: "q", answer: .options(["1", "3"], text: "more"), digest: "g"), sentAt: 5, sig: "s"))!
        XCTAssertEqual(multi["optionIds"] as? [String], ["1", "3"])
        XCTAssertEqual(multi["text"] as? String, "more")
        XCTAssertNil(parseFrame(answerFrame(AnswerRequest(deviceId: "d", promptId: "q", answer: .options(["1"], text: nil), digest: "g"), sentAt: 5, sig: "s"))!["text"])
    }

    func testDispatchFrameCarriesEveryField() {
        let f = parseFrame(dispatchFrame(DispatchRequest(msgKey: "k", deviceId: "d", workspace: "w", paneName: "n/1", text: "t", mode: .interrupt), sentAt: 7, sig: "s"))!
        XCTAssertEqual(f["type"] as? String, "mobile.dispatch")
        XCTAssertEqual(f["paneName"] as? String, "n/1")
        XCTAssertEqual(f["mode"] as? String, "interrupt")
        XCTAssertEqual(millis(f["sentAt"]), 7)
    }

    func testKeyTokens() {
        XCTAssertTrue(isValidKey("Enter"))
        XCTAssertTrue(isValidKey("y"))
        XCTAssertTrue(isValidKey("中"))
        XCTAssertFalse(isValidKey("ab"))
        XCTAssertFalse(isValidKey("\n"))
        XCTAssertFalse(isValidKey(""))
    }

    func testTextLimitCountsBytes() {
        XCTAssertFalse(textTooLong(String(repeating: "a", count: 64 * 1024)))
        XCTAssertTrue(textTooLong(String(repeating: "中", count: 22 * 1024)))
    }

    func testHelloCarriesThePhoneLanguage() {
        let f = parseFrame(helloFrame(phoneId: "p", token: "fake-" + "token", locale: helloLocale(["zh-Hant-TW", "en-US"])))!
        XCTAssertEqual(f["type"] as? String, "mobile.hello")
        XCTAssertEqual(f["locale"] as? String, "zh-Hant-TW")
        XCTAssertNil(parseFrame(helloFrame(phoneId: "p", token: "t", locale: helloLocale([])))!["locale"])
        XCTAssertEqual(helloLocale([String(repeating: "x", count: 50)])?.count, 35)
    }

    func testEveryReplyIsAcknowledgedByItsId() throws {
        let ack = try XCTUnwrap(replyAckFrame(for: ["type": "mobile.reply", "replyId": "r1", "deviceId": "d", "paneName": "p", "text": "hi"]))
        let f = try XCTUnwrap(parseFrame(ack))
        XCTAssertEqual(str(f["type"]), "mobile.reply.ack")
        XCTAssertEqual(str(f["replyId"]), "r1")
        XCTAssertEqual(f.count, 2)
        XCTAssertNil(replyAckFrame(for: ["type": "mobile.reply", "text": "no id"]))
        XCTAssertNil(replyAckFrame(for: ["type": "mobile.prompt", "replyId": "r1"]))
    }

    func testARepeatedReplyIsKeptOnce() {
        let r = PaneReply(replyId: "r1", deviceId: "d", workspace: "w", paneName: "p", inReplyTo: "", text: "hi", at: 1)
        XCTAssertEqual(addReply(addReply([], r), r), [r])
    }

    func testDispatchStatusFrames() throws {
        let f = try XCTUnwrap(parseFrame(dispatchStatusFrame(reqId: "q", deviceId: "d", msgKeys: ["a", "b"])))
        XCTAssertEqual(str(f["type"]), "mobile.dispatch.status")
        XCTAssertEqual(f["msgKeys"] as? [String], ["a", "b"])
        XCTAssertNil(f["sig"])
        let reply: JSONObject = ["type": "mobile.dispatch.statuses", "reqId": "q", "deviceId": "d", "items": [
            ["msgKey": "a", "state": "queued"], ["msgKey": "b", "state": "unknown"], ["msgKey": "c", "state": "failed", "reason": "busy"],
            ["msgKey": "d", "state": "unsure"], ["msgKey": "e", "state": "pending"],
        ]]
        XCTAssertEqual(sessionEvent(reply), .dispatchStatuses(reqId: "q", items: [
            DispatchStatus(msgKey: "a", state: .queued), DispatchStatus(msgKey: "b", state: .unsure), DispatchStatus(msgKey: "c", state: .failed, reason: "busy"),
        ]))
        // The phone-only state never comes from the computer.
        XCTAssertNil(sessionEvent(["type": "mobile.dispatch.result", "msgKey": "a", "state": "unsure"]))
    }

    func testUnpairNoticeIsSignedByThePhoneKey() throws {
        let seed = sha256(utf8("unpair-tests-" + String(5)))
        let keys = PhoneKeys(secretKey: seed)
        let c = Credential(phoneId: "p1", token: "fake-" + "t", desktops: [PairedDesktop(deviceId: "d1", deviceName: "A", signingKey: "k", pairingId: "pair-1")])
        let notice = try XCTUnwrap(PendingUnpair(credential: c).notices.first)
        let f = try XCTUnwrap(parseFrame(unpairFrame(notice, phoneId: "p1", keys: keys, sentAt: 1_700_000_000_000)))
        XCTAssertEqual(str(f["type"]), "mobile.unpair")
        XCTAssertEqual(str(f["deviceId"]), "d1")
        XCTAssertEqual(str(f["reqId"]), notice.reqId)
        XCTAssertEqual(millis(f["sentAt"]), 1_700_000_000_000)
        XCTAssertEqual(str(f["pairingId"]), "pair-1")
        let message = unpairMessage(reqId: notice.reqId, phoneId: "p1", deviceId: "d1", pairingId: "pair-1", sentAt: 1_700_000_000_000)
        XCTAssertEqual(String(decoding: message, as: UTF8.self), "navide/mobile-unpair/v2\n\(notice.reqId)\np1\nd1\npair-1\n1700000000000")
        // Paired before the computer named the pairing: sent with "", which that computer refuses.
        let unnamed = Credential(phoneId: "p1", token: "fake-" + "t", desktops: [PairedDesktop(deviceId: "d1", deviceName: "A", signingKey: "k")])
        XCTAssertEqual(PendingUnpair(credential: unnamed).notices.first?.pairingId, "")
        XCTAssertTrue(verifySignature(publicKey: keys.publicKey, message: message, signature: try XCTUnwrap(str(f["sig"]))))
        XCTAssertEqual(sessionEvent(["type": "mobile.unpair.accepted", "reqId": notice.reqId, "deviceId": "d1"]), .unpairAccepted(reqId: notice.reqId, deviceId: "d1"))
    }
}

