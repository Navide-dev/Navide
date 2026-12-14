import Foundation

/// What the phone signs to tell a computer it unpaired (protocol.md "Unpairing on the phone").
func unpairMessage(reqId: String, phoneId: String, deviceId: String, sentAt: Int64) -> [UInt8] {
    utf8(["navide/mobile-unpair/v1", reqId, phoneId, deviceId, String(sentAt)].joined(separator: "\n"))
}

/// One signed notice for one computer, ready to send as is.
struct UnpairNotice: Codable, Equatable {
    let reqId: String
    let deviceId: String
    let frame: String
}

/// What the phone keeps after unpairing until every computer's notice is sent:
/// the old credential (to open a session) and the signed frames. Nothing else.
struct PendingUnpair: Codable, Equatable {
    let credential: Credential
    var notices: [UnpairNotice]
}

/// A notice for each paired computer, signed now.
func unpairNotices(_ credential: Credential, keys: PhoneKeys, sentAt: Int64 = nowMillis()) -> [UnpairNotice] {
    credential.desktops.map { d in
        let reqId = newNonce()
        let sig = keys.sign(unpairMessage(reqId: reqId, phoneId: credential.phoneId, deviceId: d.deviceId, sentAt: sentAt))
        let frame = encodeFrame(["type": "mobile.unpair", "reqId": reqId, "deviceId": d.deviceId, "sentAt": sentAt, "sig": sig])
        return UnpairNotice(reqId: reqId, deviceId: d.deviceId, frame: frame)
    }
}
