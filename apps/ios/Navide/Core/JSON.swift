import Foundation

typealias JSONObject = [String: Any]

private func isBool(_ n: NSNumber) -> Bool { CFGetTypeID(n) == CFBooleanGetTypeID() }

func parseFrame(_ text: String) -> JSONObject? {
    guard let data = text.data(using: .utf8),
          let value = try? JSONSerialization.jsonObject(with: data, options: [.fragmentsAllowed]) else { return nil }
    return value as? JSONObject
}

/// A JSON string value, or nil for anything else (numbers, null, objects).
func str(_ v: Any?) -> String? { v as? String }

/// An integer number of milliseconds, or nil (strings, booleans and fractions are not).
func millis(_ v: Any?) -> Int64? {
    guard let n = v as? NSNumber, !isBool(n) else { return nil }
    if !CFNumberIsFloatType(n), !(n is NSDecimalNumber) { return n.int64Value }
    // Fractions, infinities and values outside Int64 are not milliseconds (and must not trap).
    return Int64(exactly: n.doubleValue)
}

/// A JSON `true` (or the string "true", as a strict boolean parse of the value reads it).
func flag(_ v: Any?) -> Bool {
    if let n = v as? NSNumber, isBool(n) { return n.boolValue }
    return (v as? String) == "true"
}

/// Serializes one frame. Key order is not significant on the wire.
func encodeFrame(_ object: JSONObject) -> String {
    let data = (try? JSONSerialization.data(withJSONObject: object, options: [.withoutEscapingSlashes])) ?? Data()
    return String(decoding: data, as: UTF8.self)
}
