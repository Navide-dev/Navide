import Foundation

/// What the phone signs to tell a computer it unpaired (protocol.md "Unpairing on the phone").
/// The computer takes it only for the pairing it names (pairingId), whatever the clocks say.
func unpairMessage(reqId: String, phoneId: String, deviceId: String, pairingId: String, sentAt: Int64) -> [UInt8] {
    utf8(["navide/mobile-unpair/v2", reqId, phoneId, deviceId, pairingId, String(sentAt)].joined(separator: "\n"))
}

/// One computer still to be told, signed when sent.
struct UnpairNotice: Codable, Equatable {
    let reqId: String
    let deviceId: String
    /// "" for a pairing made before the computer named it (that computer will not take it).
    let pairingId: String
}

/// What the phone keeps after unpairing until every computer has been told: the old
/// credential (to open a session and name the phone) and the notices. Nothing else.
struct PendingUnpair: Codable, Equatable {
    let credential: Credential
    var notices: [UnpairNotice]

    init(credential: Credential) {
        self.credential = credential
        notices = credential.desktops.map { UnpairNotice(reqId: newNonce(), deviceId: $0.deviceId, pairingId: $0.pairingId ?? "") }
    }
}

/// The notice as sent, signed now by the phone's pairing key.
func unpairFrame(_ notice: UnpairNotice, phoneId: String, keys: PhoneKeys, sentAt: Int64 = nowMillis()) -> String {
    let sig = keys.sign(unpairMessage(reqId: notice.reqId, phoneId: phoneId, deviceId: notice.deviceId, pairingId: notice.pairingId, sentAt: sentAt))
    return encodeFrame(["type": "mobile.unpair", "reqId": notice.reqId, "deviceId": notice.deviceId, "pairingId": notice.pairingId,
                        "sentAt": sentAt, "sig": sig])
}
