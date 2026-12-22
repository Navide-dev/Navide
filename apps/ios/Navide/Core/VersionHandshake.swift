import Foundation

// Whether a computer's Navide is new enough for this app (protocol.md "Version handshake").
// Compatibility is one integer; version strings are only shown.

/// The `mobileProtocol` this app was built for, sent in `mobile.hello`.
let phoneMobileProtocol = 1
/// The lowest `mobileProtocol` a computer must have for this app.
let minMobileProtocol = 1
/// The desktop Navide version that first shipped `minMobileProtocol`, named in the update notice.
let minDesktopVersion = "0.2.60"
/// This app's version, sent in `mobile.hello`.
let phoneAppVersion = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String

/// A computer is too old when it sends no `mobileProtocol` or one below the minimum; a higher one is fine.
func desktopTooOld(_ mobileProtocol: Int?) -> Bool {
    guard let mobileProtocol else { return true }
    return mobileProtocol < minMobileProtocol
}

/// A whole-number `mobileProtocol`, or nil when absent or not one.
func mobileProtocolValue(_ raw: Any?) -> Int? {
    guard let n = raw as? NSNumber, CFGetTypeID(n) != CFBooleanGetTypeID() else { return nil }
    let d = n.doubleValue
    guard d.rounded() == d, abs(d) < 1e9 else { return nil }
    return Int(d)
}

/// The reason a request held for a too-old computer fails with.
let desktopTooOldReason = "desktop_too_old"

/// The computer that sent this `mobile.pair.approved` is too old to pair with.
func approvalFromTooOldDesktop(_ frame: JSONObject) -> Bool { desktopTooOld(mobileProtocolValue(frame["mobileProtocol"])) }
