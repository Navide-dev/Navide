import Foundation
import Security

/// Everything this phone keeps — its private key and the credential a desktop
/// issued — lives in the Keychain as `WhenUnlockedThisDeviceOnly` items: they
/// never leave this device, are not in backups and do not move to a new phone.
struct SecureStore {
    var service = "dev.navide.mobile.secure"

    private static let secretKey = "navide.phone.secret"
    private static let credentialKey = "navide.phone.credential"

    func loadOrCreateKeys() -> PhoneKeys {
        if var secret = read(Self.secretKey) {
            defer { wipe(&secret) }
            if secret.count == 32 { return PhoneKeys(secretKey: secret) }
        }
        var secret = randomBytes(32)
        defer { wipe(&secret) }
        write(Self.secretKey, secret)
        return PhoneKeys(secretKey: secret)
    }

    func loadCredential() -> Credential? {
        guard let raw = read(Self.credentialKey) else { return nil }
        return try? JSONDecoder().decode(Credential.self, from: Data(raw))
    }

    func saveCredential(_ credential: Credential) {
        guard let data = try? JSONEncoder().encode(credential) else { return }
        write(Self.credentialKey, [UInt8](data))
    }

    /// Used on unpair and when a desktop removes this phone. The phone key stays.
    func clearCredential() { delete(Self.credentialKey) }

    /// Removes everything this store holds (tests only).
    func clearAll() {
        delete(Self.secretKey)
        delete(Self.credentialKey)
    }

    private func base(_ account: String) -> [String: Any] {
        [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
    }

    private func write(_ account: String, _ value: [UInt8]) {
        delete(account)
        var q = base(account)
        q[kSecValueData as String] = Data(value)
        q[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        q[kSecAttrSynchronizable as String] = kCFBooleanFalse
        SecItemAdd(q as CFDictionary, nil)
    }

    /// Nil when missing or no longer readable.
    private func read(_ account: String) -> [UInt8]? {
        var q = base(account)
        q[kSecReturnData as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var out: AnyObject?
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, var data = out as? Data else { return nil }
        defer { data.resetBytes(in: 0..<data.count) }
        return [UInt8](data)
    }

    private func delete(_ account: String) {
        SecItemDelete(base(account) as CFDictionary)
    }

    /// The accessibility class the item was stored with (tests only).
    func accessibility(ofSecret: Bool) -> String? {
        var q = base(ofSecret ? Self.secretKey : Self.credentialKey)
        q[kSecReturnAttributes as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var out: AnyObject?
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let attrs = out as? [String: Any] else { return nil }
        return attrs[kSecAttrAccessible as String] as? String
    }
}
