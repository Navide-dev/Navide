import CryptoKit
import Foundation
import Security

/// The Keychain calls SecureStore makes, so tests can stand in a Keychain that fails.
protocol KeychainBackend {
    func copyMatching(_ query: [String: Any], _ result: inout AnyObject?) -> OSStatus
    func add(_ attributes: [String: Any]) -> OSStatus
    func update(_ query: [String: Any], _ attributes: [String: Any]) -> OSStatus
    func delete(_ query: [String: Any]) -> OSStatus
}

struct SystemKeychain: KeychainBackend {
    func copyMatching(_ query: [String: Any], _ result: inout AnyObject?) -> OSStatus { SecItemCopyMatching(query as CFDictionary, &result) }
    func add(_ attributes: [String: Any]) -> OSStatus { SecItemAdd(attributes as CFDictionary, nil) }
    func update(_ query: [String: Any], _ attributes: [String: Any]) -> OSStatus { SecItemUpdate(query as CFDictionary, attributes as CFDictionary) }
    func delete(_ query: [String: Any]) -> OSStatus { SecItemDelete(query as CFDictionary) }
}

/// What the Keychain holds of this phone's pairings.
enum PairingsRead: Equatable {
    case found([Credential])
    case none
    /// Could not be read now (for example the phone is locked).
    case failed
}

/// The stored shape of the pairings (protocol: one item, `pairings` for all but the first).
private struct StoredPairings: Codable {
    let phoneId: String
    let token: String
    let desktops: [PairedDesktop]
    var sameAccount: Bool?
    var pairings: [Credential]?
}

/// The phone key could not be read or stored right now (for example the phone
/// is locked). Nothing was changed; the user can try again.
struct KeyUnavailable: Error, Equatable {
    let status: OSStatus
}

/// Everything this phone keeps — its private key and the credential a desktop
/// issued — lives in the Keychain as `WhenUnlockedThisDeviceOnly` items: they
/// never leave this device, are not in backups and do not move to a new phone.
struct SecureStore {
    var service = "dev.navide.mobile.secure"
    var keychain: KeychainBackend = SystemKeychain()

    private static let secretKey = "navide.phone.secret"
    private static let credentialKey = "navide.phone.credential"
    private static let unpairKey = "navide.phone.unpair"
    private static let widgetKeyName = "navide.phone.widgetKey"
    private static let exchangeKeyName = "navide.phone.widgetExchange"
    private static let cloudKey = "navide.phone.cloud"
    private static let cloudLogoutKey = "navide.phone.cloudLogout"
    private static let e2eKeyName = "navide.phone.e2eKey"
    /// Set when pairing data that could be read but not used was set aside and made again.
    private static let rebuiltKey = "navide.phone.rebuilt"
    /// Unix seconds, for the name of an item set aside.
    var nowSeconds: () -> Int64 = { Int64(Date().timeIntervalSince1970) }

    private enum Read {
        case found([UInt8])
        case notFound
        case failed(OSStatus)
    }

    /// The phone key, made on first use. A new key is made only when there is
    /// none (errSecItemNotFound); any other failure, or a damaged item, throws
    /// and leaves the stored key alone, so a locked phone never loses its pairing.
    func loadOrCreateKeys() throws -> PhoneKeys {
        switch read(Self.secretKey) {
        case .found(var secret):
            defer { wipe(&secret) }
            guard secret.count == 32 else { throw KeyUnavailable(status: errSecDecode) }
            return PhoneKeys(secretKey: secret)
        case .failed(let status):
            throw KeyUnavailable(status: status)
        case .notFound:
            var secret = randomBytes(32)
            defer { wipe(&secret) }
            let status = keychain.add(newItem(Self.secretKey, secret))
            if status == errSecDuplicateItem {
                // Another call made the key first; use that one, never overwrite it.
                guard case .found(var existing) = read(Self.secretKey) else { throw KeyUnavailable(status: status) }
                defer { wipe(&existing) }
                guard existing.count == 32 else { throw KeyUnavailable(status: errSecDecode) }
                return PhoneKeys(secretKey: existing)
            }
            guard status == errSecSuccess else { throw KeyUnavailable(status: status) }
            return PhoneKeys(secretKey: secret)
        }
    }

    /// Every pairing, in the order made. `.failed` when the Keychain cannot be read now (the phone
    /// is locked): that is not "unpaired", and nothing may be written back over what it holds.
    func loadPairings() -> PairingsRead {
        switch read(Self.credentialKey) {
        case .notFound: return .none
        case .failed: return .failed
        case .found(let raw):
            guard let s = try? JSONDecoder().decode(StoredPairings.self, from: Data(raw)) else {
                // Read, but not pairings: kept aside, and the phone starts unpaired. Not movable now: as unreadable.
                return setAside(Self.credentialKey, raw, accessible: kSecAttrAccessibleWhenUnlockedThisDeviceOnly) ? .none : .failed
            }
            return .found([Credential(phoneId: s.phoneId, token: s.token, desktops: s.desktops, sameAccount: s.sameAccount)] + (s.pairings ?? []))
        }
    }

    /// One item for every pairing, so each write is whole: the first pairing's fields at the
    /// top (as when there was only one), the others in `pairings`. None left removes the item.
    func savePairings(_ all: [Credential]) {
        guard let first = all.first else { return clearCredential() }
        let s = StoredPairings(phoneId: first.phoneId, token: first.token, desktops: first.desktops, sameAccount: first.sameAccount,
                               pairings: all.count > 1 ? Array(all.dropFirst()) : nil)
        guard let data = try? JSONEncoder().encode(s) else { return }
        _ = write(Self.credentialKey, [UInt8](data))
    }

    /// The first pairing; nil when there is none or it cannot be read.
    func loadCredential() -> Credential? {
        guard case .found(let all) = loadPairings() else { return nil }
        return all.first
    }

    /// Stores `credential` as the only pairing.
    func saveCredential(_ credential: Credential) { savePairings([credential]) }

    /// Used on unpairing the last computer and when it removes this phone. The phone key stays.
    func clearCredential() { _ = keychain.delete(base(Self.credentialKey)) }

    /// Unpair notices not yet held by the relay, one entry per old credential (each computer
    /// gives the phone its own), with what is needed to send them.
    func loadPendingUnpairs() -> [PendingUnpair] {
        guard case .found(let raw) = read(Self.unpairKey) else { return [] }
        return (try? JSONDecoder().decode([PendingUnpair].self, from: Data(raw))) ?? []
    }

    func savePendingUnpairs(_ pending: [PendingUnpair]) {
        let left = pending.filter { !$0.notices.isEmpty }
        guard !left.isEmpty, let data = try? JSONEncoder().encode(left) else {
            _ = keychain.delete(base(Self.unpairKey))
            return
        }
        _ = write(Self.unpairKey, [UInt8](data))
    }

    /// The account's widget content key K with its epoch, given by a paired computer; nil until then.
    func loadWidgetKey() -> HeldWidgetKey? {
        guard case .found(let raw) = read(Self.widgetKeyName) else { return nil }
        return try? JSONDecoder().decode(HeldWidgetKey.self, from: Data(raw))
    }

    func saveWidgetKey(_ key: HeldWidgetKey) {
        guard let data = try? JSONEncoder().encode(key) else { return }
        _ = write(Self.widgetKeyName, [UInt8](data))
    }

    /// The widget key-exchange key (X25519): made once and the same every time, so a
    /// rotation can seal the next K to it ahead of time; a new one after unpairing.
    func loadOrCreateWidgetExchangeKey() -> Curve25519.KeyAgreement.PrivateKey {
        if case .found(let raw) = read(Self.exchangeKeyName), let key = try? Curve25519.KeyAgreement.PrivateKey(rawRepresentation: raw) { return key }
        let key = Curve25519.KeyAgreement.PrivateKey()
        _ = write(Self.exchangeKeyName, Array(key.rawRepresentation))
        return key
    }

    func clearWidgetExchangeKey() { _ = keychain.delete(base(Self.exchangeKeyName)) }

    func clearWidgetKey() { _ = keychain.delete(base(Self.widgetKeyName)) }

    /// This phone's Navide Cloud sign-in; nil when signed out.
    func loadCloudCredential() -> CloudCredential? {
        guard case .found(let raw) = read(Self.cloudKey) else { return nil }
        return try? JSONDecoder().decode(CloudCredential.self, from: Data(raw))
    }

    func saveCloudCredential(_ credential: CloudCredential) {
        guard let data = try? JSONEncoder().encode(credential) else { return }
        _ = write(Self.cloudKey, [UInt8](data))
    }

    func clearCloudCredential() { _ = keychain.delete(base(Self.cloudKey)) }

    /// A Navide Cloud token signed out on the phone but not yet logged out on the server.
    func loadCloudPendingLogout() -> String? {
        guard case .found(let raw) = read(Self.cloudLogoutKey) else { return nil }
        return String(bytes: raw, encoding: .utf8)
    }

    func saveCloudPendingLogout(_ token: String) { _ = write(Self.cloudLogoutKey, Array(token.utf8)) }

    func clearCloudPendingLogout() { _ = keychain.delete(base(Self.cloudLogoutKey)) }

    /// The phone's E2E key (X25519) for prompts, replies, dispatches and answers: made once, shared by
    /// every pairing, never the widget exchange key. Only in this app's own Keychain group (never the
    /// App Group, so the widget cannot read it), AfterFirstUnlockThisDeviceOnly: not synchronized, not
    /// in a backup. A new one only when there is none, or when the item read is not a key (it is set
    /// aside first); a Keychain that cannot be read now throws and changes nothing.
    func loadOrCreateE2EKey(now: () -> Int64 = nowMillis) throws -> PhoneE2EKey {
        // One caller at a time: two reading the same item that is not a key must not each set aside
        // (and delete) the key the other just made.
        Self.e2eKeyLock.lock()
        defer { Self.e2eKeyLock.unlock() }
        switch read(Self.e2eKeyName) {
        case .found(var raw):
            defer { wipe(&raw) }
            if let key = PhoneE2EKey(stored: raw) { return key }
            // Read, but not a key: kept aside, and a new key is made below.
            guard setAside(Self.e2eKeyName, raw, accessible: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly) else {
                throw KeyUnavailable(status: errSecDecode)
            }
            return try makeE2EKey(now: now)
        case .failed(let status):
            throw KeyUnavailable(status: status)
        case .notFound:
            return try makeE2EKey(now: now)
        }
    }

    private static let e2eKeyLock = NSLock()

    /// A new E2E key, added only where there is none.
    private func makeE2EKey(now: () -> Int64) throws -> PhoneE2EKey {
        let key = PhoneE2EKey(createdAt: now())
        var raw = key.stored
        defer { wipe(&raw) }
        let status = keychain.add(newItem(Self.e2eKeyName, raw, accessible: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly))
        if status == errSecDuplicateItem {
            // Made by another call first: that one is the key, never overwritten.
            guard case .found(var existing) = read(Self.e2eKeyName) else { throw KeyUnavailable(status: status) }
            defer { wipe(&existing) }
            guard let other = PhoneE2EKey(stored: existing) else { throw KeyUnavailable(status: errSecDecode) }
            return other
        }
        guard status == errSecSuccess else { throw KeyUnavailable(status: status) }
        return key
    }

    /// The attributes the E2E key was stored with (tests only).
    func e2eKeyAttributes() -> [String: Any]? {
        var q = base(Self.e2eKeyName)
        q[kSecReturnAttributes as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var out: AnyObject?
        guard keychain.copyMatching(q, &out) == errSecSuccess else { return nil }
        return out as? [String: Any]
    }

    private static let allKeys = [secretKey, credentialKey, unpairKey, widgetKeyName, exchangeKeyName, cloudKey, cloudLogoutKey, e2eKeyName, rebuiltKey]

    /// Moves an item that was read but cannot be used to `<account>.unreadable-<unix seconds>`, with the
    /// same service and accessibility: it is kept, and never read as the real item again. Marks the
    /// pairing data rebuilt. False when it could not be moved; then the original stays as it was.
    private func setAside(_ account: String, _ raw: [UInt8], accessible: CFString) -> Bool {
        let ts = nowSeconds()
        for n in 0..<10 {
            let name = "\(account).unreadable-\(ts)" + (n == 0 ? "" : "-\(n)")
            let added = keychain.add(newItem(name, raw, accessible: accessible))
            if added == errSecDuplicateItem { continue }
            guard added == errSecSuccess else { return false }
            // The notice first: the original goes only once the user is sure to be told.
            guard write(Self.rebuiltKey, Array("1".utf8)) == errSecSuccess else {
                _ = keychain.delete(base(name))
                return false
            }
            let deleted = keychain.delete(base(account))
            guard deleted == errSecSuccess || deleted == errSecItemNotFound else { return false }
            return true
        }
        return false
    }

    /// Whether pairing data was rebuilt and the user has not paired again since.
    func pairingRebuilt() -> Bool {
        if case .found = read(Self.rebuiltKey) { return true }
        return false
    }

    func clearPairingRebuilt() { _ = keychain.delete(base(Self.rebuiltKey)) }

    #if DEBUG
    /// Debug builds (tests and screenshots): pairings that read but do not decode.
    func debugCorruptPairings() { _ = write(Self.credentialKey, Array("not pairings".utf8)) }

    /// Debug builds (tests): an E2E key item that is not a key.
    func debugCorruptE2EKey() {
        _ = keychain.delete(base(Self.e2eKeyName))
        _ = keychain.add(newItem(Self.e2eKeyName, Array("short".utf8), accessible: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly))
    }

    /// Debug builds (tests): the accessibility an item was stored with.
    func debugAccessible(_ name: String) -> String? {
        var q = base(name)
        q[kSecReturnAttributes as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var out: AnyObject?
        guard keychain.copyMatching(q, &out) == errSecSuccess else { return nil }
        return (out as? [String: Any])?[kSecAttrAccessible as String] as? String
    }

    /// Debug builds (tests): the bytes kept under `name`, if any.
    func debugRead(_ name: String) -> [UInt8]? {
        if case .found(let raw) = read(name) { return raw }
        return nil
    }
    #endif

    /// Removes everything this store holds (tests only).
    func clearAll() {
        for key in Self.allKeys { _ = keychain.delete(base(key)) }
    }

    static let installedFlag = "navide.installed"

    /// Keychain items outlive the app: after it is deleted and installed again they would
    /// bring back the old pairing and sign-in. On the first launch of an install (no flag in
    /// this install's defaults) everything here is removed, so the phone starts unpaired, as
    /// on Android. A locked phone (an item that cannot be read) clears nothing and sets no
    /// flag: it is tried again on the next launch. True when it cleared.
    @discardableResult
    func clearIfNewInstall(_ defaults: UserDefaults) -> Bool {
        guard !defaults.bool(forKey: Self.installedFlag) else { return false }
        for key in Self.allKeys {
            if case .failed = read(key) { return false }
        }
        for key in Self.allKeys {
            let status = keychain.delete(base(key))
            guard status == errSecSuccess || status == errSecItemNotFound else { return false }
        }
        defaults.set(true, forKey: Self.installedFlag)
        return true
    }

    private func base(_ account: String) -> [String: Any] {
        [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
    }

    private func newItem(_ account: String, _ value: [UInt8], accessible: CFString = kSecAttrAccessibleWhenUnlockedThisDeviceOnly) -> [String: Any] {
        var add = base(account)
        add[kSecValueData as String] = Data(value)
        add[kSecAttrAccessible as String] = accessible
        add[kSecAttrSynchronizable as String] = kCFBooleanFalse
        return add
    }

    /// Adds the item, or updates it when it already exists. Never deletes first.
    /// (Not for the phone key, which is only ever added.)
    private func write(_ account: String, _ value: [UInt8]) -> OSStatus {
        let status = keychain.add(newItem(account, value))
        guard status == errSecDuplicateItem else { return status }
        return keychain.update(base(account), [
            kSecValueData as String: Data(value),
            kSecAttrAccessible as String: kSecAttrAccessibleWhenUnlockedThisDeviceOnly,
        ])
    }

    // The Data the Keychain returns cannot be cleared here (the bridged CFData
    // is immutable); keeping it local keeps its lifetime as short as possible.
    private func read(_ account: String) -> Read {
        var q = base(account)
        q[kSecReturnData as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var out: AnyObject?
        let status = keychain.copyMatching(q, &out)
        switch status {
        case errSecSuccess:
            guard let data = out as? Data else { return .failed(errSecDecode) }
            return .found([UInt8](data))
        case errSecItemNotFound:
            return .notFound
        default:
            return .failed(status)
        }
    }

    /// The accessibility class the item was stored with (tests only).
    func accessibility(ofSecret: Bool) -> String? {
        var q = base(ofSecret ? Self.secretKey : Self.credentialKey)
        q[kSecReturnAttributes as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var out: AnyObject?
        guard keychain.copyMatching(q, &out) == errSecSuccess, let attrs = out as? [String: Any] else { return nil }
        return attrs[kSecAttrAccessible as String] as? String
    }
}
