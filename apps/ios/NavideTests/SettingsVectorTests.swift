import XCTest
@testable import Navide

/// The settings signatures against the TypeScript reference's vectors, byte for byte.
/// The vectors and the demo catalog are the Android app's files, read in place so
/// the two apps always test against the same copy.
final class SettingsVectorTests: XCTestCase {
    private static let repo = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
    private static let vectors = repo.appendingPathComponent("android/app/src/test/resources/settings-signing-vectors.json")
    private static let androidCatalog = repo.appendingPathComponent("android/app/src/main/assets/demo-settings-catalog.json")

    private func bytes(_ hex: String) -> [UInt8] {
        stride(from: 0, to: hex.count, by: 2).map { i in
            let s = hex.index(hex.startIndex, offsetBy: i)
            return UInt8(hex[s..<hex.index(s, offsetBy: 2)], radix: 16)!
        }
    }

    func testEverySignatureMatchesTheTypeScriptVectors() throws {
        let file = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(contentsOf: Self.vectors)) as? JSONObject)
        let seed = bytes(try XCTUnwrap(str(file["seedHex"])))
        XCTAssertEqual(toBase64Url(Ed25519.publicKey(seed: seed)), str(file["publicKey"]))
        let cases = try XCTUnwrap(file["cases"] as? [JSONObject])
        XCTAssertEqual(cases.count, 18)
        for c in cases {
            let name = str(c["name"]) ?? "?"
            let i = try XCTUnwrap(c["inputs"] as? JSONObject, name)
            if str(c["kind"]) == "unpair" {
                let message = unpairMessage(reqId: str(i["reqId"])!, phoneId: str(i["phoneId"])!, deviceId: str(i["deviceId"])!,
                                            pairingId: try XCTUnwrap(str(i["pairingId"]), name), sentAt: try XCTUnwrap(millis(i["sentAt"]), name))
                XCTAssertEqual(String(decoding: message, as: UTF8.self), str(c["message"]), name)
                XCTAssertEqual(toBase64Url(Ed25519.sign(seed: seed, message: message)), str(c["signature"]), name)
                continue
            }
            if str(c["kind"]) == "shareSeal" {
                // The phone's reply key is the bytes first, first+1, … (32 of them).
                let first = try XCTUnwrap((i["replyPrivateFirstByte"] as? NSNumber)?.intValue, name)
                let key = try ShareReplyKey(raw: (0..<32).map { UInt8(first + $0) })
                XCTAssertEqual(key.publicKey, str(i["replyPublic"]), name)
                let sealed = try XCTUnwrap(SealedLink(json: c["sealed"]), name)
                let (reqId, phoneId, deviceId) = (str(i["reqId"])!, str(i["phoneId"])!, str(i["deviceId"])!)
                XCTAssertEqual(String(decoding: shareUrlInfo(reqId: reqId, phoneId: phoneId, deviceId: deviceId), as: UTF8.self), str(c["info"]), name)
                XCTAssertEqual(key.decrypt(sealed, reqId: reqId, phoneId: phoneId, deviceId: deviceId), str(c["url"]), name)
                let signed = shareSealedMessage(deviceId: deviceId, phoneId: phoneId, reqId: reqId, replyKey: key.publicKey,
                                                epk: sealed.epk, nonce: sealed.nonce, ct: sealed.ct)
                XCTAssertEqual(String(decoding: signed, as: UTF8.self), str(c["sealedMessage"]), name)
                let computerKey = str(c["publicKey"]) ?? str(file["publicKey"])!
                XCTAssertEqual(key.open(sealed, reqId: reqId, phoneId: phoneId, deviceId: deviceId, signingKey: computerKey), str(c["url"]), name)
                continue
            }
            if str(c["kind"]) == "view" {
                // Signed by the computer: the phone only checks, with the key from the case.
                let view = SignedView(verb: str(i["verb"])!, deviceId: str(i["deviceId"])!, reqId: str(i["reqId"])!,
                                      body: str(i["body"])!, sig: str(c["signature"])!)
                XCTAssertEqual(sha256hex(view.body), str(c["bodySha256"]), name)
                let phoneId = try XCTUnwrap(str(i["phoneId"]), name)
                XCTAssertEqual(String(decoding: settingsViewMessage(verb: view.verb, deviceId: view.deviceId, phoneId: phoneId, reqId: view.reqId, body: view.body),
                                      as: UTF8.self), str(c["message"]), name)
                let key = str(c["publicKey"]) ?? str(file["publicKey"])!
                XCTAssertEqual(view.open(key: key, phoneId: phoneId) != nil, (c["valid"] as? Bool) ?? true, name)
                continue
            }
            let sentAt = try XCTUnwrap(millis(i["sentAt"]), name)
            let message: [UInt8]
            switch str(c["kind"]) {
            case "set":
                let valueJson = str(i["valueJson"]) ?? ""
                XCTAssertEqual(sha256hex(valueJson), str(c["valueJsonSha256"]), name)
                message = settingsSetMessage(reqId: str(i["reqId"])!, phoneId: str(i["phoneId"])!, deviceId: str(i["deviceId"])!,
                                             id: str(i["id"])!, rowId: str(i["rowId"])!, sentAt: sentAt, valueJson: valueJson)
                // What this app would send for the value is the same text (the \u-escaped case aside).
                if !name.contains("escape"), let parsed = try? JSONSerialization.jsonObject(with: Data(valueJson.utf8), options: .fragmentsAllowed),
                   let value = SettingValue(json: parsed) {
                    XCTAssertEqual(value.jsonText, valueJson, name)
                }
            case "action":
                let argsJson = str(i["argsJson"]) ?? ""
                XCTAssertEqual(sha256hex(argsJson), str(c["argsJsonSha256"]), name)
                message = settingsActionMessage(reqId: str(i["reqId"])!, phoneId: str(i["phoneId"])!, deviceId: str(i["deviceId"])!,
                                                actionId: str(i["actionId"])!, rowId: str(i["rowId"])!, sentAt: sentAt, argsJson: argsJson)
            case "confirm", "confirmPick":
                let items = ((i["items"] as? [JSONObject]) ?? []).map { SettingOption(value: str($0["id"])!, label: str($0["label"])!) }
                let card = ConfirmCard(deviceId: str(i["deviceId"])!, confirmId: str(i["confirmId"])!, title: str(i["title"])!,
                                       body: str(i["body"])!, items: items, expiresAt: try XCTUnwrap(millis(i["expiresAt"]), name))
                XCTAssertEqual(sha256hex(try XCTUnwrap(str(c["digestInput"]))), str(c["confirmDigest"]), name)
                XCTAssertEqual(card.digest, str(c["confirmDigest"]), name)
                message = confirmMessage(confirmId: card.confirmId, phoneId: str(i["phoneId"])!, deviceId: card.deviceId,
                                         decision: ConfirmDecision(rawValue: str(i["decision"])!)!, sentAt: sentAt, digest: card.digest,
                                         selected: i["selected"] as? [String])
            default:
                XCTFail("unknown kind in \(name)")
                continue
            }
            XCTAssertEqual(String(decoding: message, as: UTF8.self), str(c["message"]), name)
            XCTAssertEqual(toBase64Url(Ed25519.sign(seed: seed, message: message)), str(c["signature"]), name)
        }
    }

    func testTheDemoCatalogIsTheAndroidOne() throws {
        let ours = try XCTUnwrap(Bundle.main.url(forResource: "demoSettings", withExtension: "json"))
        XCTAssertEqual(try Data(contentsOf: ours), try Data(contentsOf: Self.androidCatalog))
    }
}
