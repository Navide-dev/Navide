import Security
import XCTest
@testable import Navide

/// The private key and credential stay on this device: Keychain items that are
/// ThisDeviceOnly (never in a backup, never moved to another phone).
final class SecureStoreTests: XCTestCase {
    private let store = SecureStore(service: "dev.navide.mobile.tests.\(UUID().uuidString)")

    override func tearDown() {
        store.clearAll()
        super.tearDown()
    }

    func testKeyIsCreatedOnceAndKeptOnThisDeviceOnly() throws {
        let first = try store.loadOrCreateKeys()
        XCTAssertEqual(try store.loadOrCreateKeys().publicKey, first.publicKey)
        XCTAssertEqual(store.accessibility(ofSecret: true), kSecAttrAccessibleWhenUnlockedThisDeviceOnly as String)
    }

    func testCredentialRoundTripsAndClearsWithoutLosingTheKey() throws {
        let key = try store.loadOrCreateKeys().publicKey
        // Fake values built at run time.
        let c = Credential(phoneId: "phone-" + "1", token: "fake-" + "token", desktops: [PairedDesktop(deviceId: "d", deviceName: "Desk", signingKey: "k")])
        store.saveCredential(c)
        XCTAssertEqual(store.loadCredential(), c)
        XCTAssertEqual(store.accessibility(ofSecret: false), kSecAttrAccessibleWhenUnlockedThisDeviceOnly as String)
        store.clearCredential()
        XCTAssertNil(store.loadCredential())
        XCTAssertEqual(try store.loadOrCreateKeys().publicKey, key)
    }

    func testEveryPairingIsKeptInTheOneItemTheFirstAtTheTop() throws {
        let fake = FakeKeychain()
        let s = SecureStore(service: "s", keychain: fake)
        let a = Credential(phoneId: "phone-" + "a", token: "fake-" + "a", desktops: [PairedDesktop(deviceId: "d1", deviceName: "A", signingKey: "k1")])
        var b = Credential(phoneId: "phone-" + "b", token: "fake-" + "b", desktops: [PairedDesktop(deviceId: "d2", deviceName: "B", signingKey: "k2")])
        b.sameAccount = false
        s.savePairings([a, b])
        XCTAssertEqual(s.loadPairings(), .found([a, b]))
        XCTAssertEqual(fake.items.count, 1)
        let top = try XCTUnwrap(JSONSerialization.jsonObject(with: XCTUnwrap(fake.items["navide.phone.credential"])) as? [String: Any])
        XCTAssertEqual(top["phoneId"] as? String, "phone-a")
        XCTAssertEqual((top["pairings"] as? [[String: Any]])?.map { $0["phoneId"] as? String }, ["phone-b"])
        // One left: stored as before, without `pairings`; none left removes the item.
        s.savePairings([b])
        XCTAssertNil(try XCTUnwrap(JSONSerialization.jsonObject(with: XCTUnwrap(fake.items["navide.phone.credential"])) as? [String: Any])["pairings"])
        XCTAssertEqual(s.loadPairings(), .found([b]))
        s.savePairings([])
        XCTAssertEqual(s.loadPairings(), .none)
    }

    func testAnItemFromBeforeMorePairingsReadsAsOne() throws {
        let fake = FakeKeychain()
        let s = SecureStore(service: "s", keychain: fake)
        let old = Credential(phoneId: "phone-" + "a", token: "fake-" + "a", desktops: [PairedDesktop(deviceId: "d1", deviceName: "A", signingKey: "k1")])
        fake.items["navide.phone.credential"] = try JSONEncoder().encode(old)
        XCTAssertEqual(s.loadPairings(), .found([old]))
    }

    func testALockedKeychainIsNotReadAsUnpaired() {
        let fake = FakeKeychain()
        let s = SecureStore(service: "s", keychain: fake)
        fake.items["navide.phone.credential"] = Data("{}".utf8)
        fake.readStatus = errSecInteractionNotAllowed
        XCTAssertEqual(s.loadPairings(), .failed)
        XCTAssertEqual(fake.adds + fake.updates + fake.deletes, 0)
    }

    func testDescriptionsNeverPrintSecrets() {
        let c = Credential(phoneId: "p", token: "fake-" + "token", desktops: [])
        XCTAssertFalse(String(describing: c).contains("token"))
        let k = PhoneKeys(secretKey: (0..<32).map { UInt8($0) })
        XCTAssertEqual(String(describing: k), "PhoneKeys(\(k.publicKey))")
    }

    func testPairingsThatReadButDoNotDecodeAreSetAsideAndTheStoreStartsEmpty() throws {
        var store = self.store
        store.nowSeconds = { 1_766_300_000 }
        store.debugCorruptPairings()
        XCTAssertFalse(store.pairingRebuilt())
        XCTAssertEqual(store.loadPairings(), PairingsRead.none)
        let aside = "navide.phone.credential.unreadable-1766300000"
        XCTAssertEqual(store.debugRead(aside), Array("not pairings".utf8), "the original bytes are kept")
        XCTAssertEqual(store.debugAccessible(aside), kSecAttrAccessibleWhenUnlockedThisDeviceOnly as String)
        XCTAssertNil(store.debugRead("navide.phone.credential"))
        XCTAssertTrue(store.pairingRebuilt())
        // The item set aside is never read back as pairings.
        XCTAssertEqual(store.loadPairings(), PairingsRead.none)
        let c = Credential(phoneId: "p", token: "fake-" + "t", desktops: [])
        store.savePairings([c])
        XCTAssertEqual(store.loadPairings(), .found([c]))
        XCTAssertEqual(store.debugRead(aside), Array("not pairings".utf8))
        store.clearPairingRebuilt()
        XCTAssertFalse(store.pairingRebuilt())
        _ = SecItemDelete([kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: store.service,
                           kSecAttrAccount as String: aside] as CFDictionary)
    }

    func testAnE2EKeyItemThatIsNotAKeyIsSetAsideAndANewKeyMade() throws {
        var store = self.store
        store.nowSeconds = { 1_766_300_001 }
        store.debugCorruptE2EKey()
        let key = try store.loadOrCreateE2EKey()
        let aside = "navide.phone.e2eKey.unreadable-1766300001"
        XCTAssertEqual(store.debugRead(aside), Array("short".utf8), "the original bytes are kept")
        XCTAssertEqual(store.debugAccessible(aside), kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly as String)
        XCTAssertTrue(store.pairingRebuilt())
        // The new key is the key from now on; the item set aside is never read as one.
        XCTAssertEqual(try store.loadOrCreateE2EKey().encKey, key.encKey)
        XCTAssertEqual(store.debugAccessible("navide.phone.e2eKey"), kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly as String)
        _ = SecItemDelete([kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: store.service,
                           kSecAttrAccount as String: aside] as CFDictionary)
    }

    func testAReadErrorSetsNothingAsideAndRebuildsNothing() throws {
        let keychain = FakeKeychain()
        keychain.items["navide.phone.credential"] = Data("not pairings".utf8)
        keychain.items["navide.phone.e2eKey"] = Data("short".utf8)
        keychain.readStatus = errSecInteractionNotAllowed
        let locked = SecureStore(service: "s", keychain: keychain)
        XCTAssertEqual(locked.loadPairings(), .failed)
        XCTAssertThrowsError(try locked.loadOrCreateE2EKey())
        XCTAssertFalse(locked.pairingRebuilt())
        XCTAssertEqual(keychain.adds, 0)
        XCTAssertEqual(keychain.deletes, 0)
        XCTAssertEqual(keychain.updates, 0)
        XCTAssertEqual(Set(keychain.items.keys), ["navide.phone.credential", "navide.phone.e2eKey"])
    }

    func testWhenTheRebuiltNoticeCannotBeStoredTheOriginalStays() {
        let keychain = FakeKeychain()
        keychain.items["navide.phone.credential"] = Data("not pairings".utf8)
        keychain.failAdds = ["navide.phone.rebuilt"]
        let store = SecureStore(service: "s", keychain: keychain)
        XCTAssertEqual(store.loadPairings(), .failed)
        XCTAssertFalse(store.pairingRebuilt())
        // Nothing changed: the original is where it was and no copy is left behind.
        XCTAssertEqual(Set(keychain.items.keys), ["navide.phone.credential"])
        XCTAssertEqual(keychain.items["navide.phone.credential"], Data("not pairings".utf8))
    }

    func testTwoCallersReadingTheSameDamagedE2EKeyEndWithOneKey() throws {
        let keychain = RacingKeychain()
        keychain.items["navide.phone.e2eKey"] = Data("short".utf8)
        let store = SecureStore(service: "s", keychain: keychain)
        let lock = NSLock()
        var keys: [String] = []
        DispatchQueue.concurrentPerform(iterations: 2) { _ in
            let k = try? store.loadOrCreateE2EKey()
            lock.lock()
            if let k { keys.append(k.encKey) }
            lock.unlock()
        }
        XCTAssertEqual(keys.count, 2)
        XCTAssertEqual(Set(keys).count, 1, "both callers get the same key")
        XCTAssertEqual(try store.loadOrCreateE2EKey().encKey, keys.first, "and it is the key kept")
        XCTAssertEqual(keychain.items.keys.filter { $0.contains(".unreadable-") }.count, 1, "set aside once")
    }

    /// A Keychain safe across threads that holds the first read of a damaged item until a second
    /// caller reads it too (or 0.5 s pass), so two callers that are not kept apart both see it.
    private final class RacingKeychain: KeychainBackend, @unchecked Sendable {
        private let lock = NSLock()
        private var stored: [String: Data] = [:]
        private var waiting = 0
        private let arrived = DispatchSemaphore(value: 0)
        var items: [String: Data] {
            get { lock.lock(); defer { lock.unlock() }; return stored }
            set { lock.lock(); stored = newValue; lock.unlock() }
        }

        private func account(_ q: [String: Any]) -> String { q[kSecAttrAccount as String] as! String }

        func copyMatching(_ query: [String: Any], _ result: inout AnyObject?) -> OSStatus {
            lock.lock()
            let data = stored[account(query)]
            let damaged = data == Data("short".utf8)
            if damaged { waiting += 1 }
            let n = waiting
            lock.unlock()
            if damaged, n == 1 { _ = arrived.wait(timeout: .now() + 0.5) }
            if damaged, n == 2 { arrived.signal() }
            guard let data else { return errSecItemNotFound }
            result = data as NSData
            return errSecSuccess
        }
        func add(_ attributes: [String: Any]) -> OSStatus {
            lock.lock(); defer { lock.unlock() }
            let a = account(attributes)
            guard stored[a] == nil else { return errSecDuplicateItem }
            stored[a] = attributes[kSecValueData as String] as? Data
            return errSecSuccess
        }
        func update(_ query: [String: Any], _ attributes: [String: Any]) -> OSStatus {
            lock.lock(); defer { lock.unlock() }
            stored[account(query)] = attributes[kSecValueData as String] as? Data
            return errSecSuccess
        }
        func delete(_ query: [String: Any]) -> OSStatus {
            lock.lock(); defer { lock.unlock() }
            stored[account(query)] = nil
            return errSecSuccess
        }
    }

    /// A Keychain that records calls and can be told to fail.
    private final class FakeKeychain: KeychainBackend {
        var items: [String: Data] = [:]
        var readStatus: OSStatus?
        var addStatus: OSStatus?
        /// Accounts whose add fails.
        var failAdds: Set<String> = []
        /// Runs once just before the first add, to let "another call" store its key first.
        var beforeAdd: (() -> Void)?
        var deletes = 0, adds = 0, updates = 0

        private func account(_ q: [String: Any]) -> String { q[kSecAttrAccount as String] as! String }

        func copyMatching(_ query: [String: Any], _ result: inout AnyObject?) -> OSStatus {
            if let readStatus { return readStatus }
            guard let data = items[account(query)] else { return errSecItemNotFound }
            result = data as NSData
            return errSecSuccess
        }
        func add(_ attributes: [String: Any]) -> OSStatus {
            adds += 1
            beforeAdd?()
            beforeAdd = nil
            if let addStatus { return addStatus }
            let a = account(attributes)
            if failAdds.contains(a) { return errSecInteractionNotAllowed }
            guard items[a] == nil else { return errSecDuplicateItem }
            items[a] = attributes[kSecValueData as String] as? Data
            return errSecSuccess
        }
        func update(_ query: [String: Any], _ attributes: [String: Any]) -> OSStatus {
            updates += 1
            items[account(query)] = attributes[kSecValueData as String] as? Data
            return errSecSuccess
        }
        func delete(_ query: [String: Any]) -> OSStatus {
            deletes += 1
            items[account(query)] = nil
            return errSecSuccess
        }
    }

    private func freshDefaults() -> UserDefaults {
        let name = "dev.navide.mobile.tests.\(UUID().uuidString)"
        let d = UserDefaults(suiteName: name)!
        d.removePersistentDomain(forName: name)
        return d
    }

    func testANewInstallStartsUnpairedAndOnlyOnce() throws {
        let defaults = freshDefaults()
        _ = try store.loadOrCreateKeys()
        store.saveCredential(Credential(phoneId: "phone-" + "1", token: "fake-" + "token", desktops: []))
        XCTAssertTrue(store.clearIfNewInstall(defaults))
        XCTAssertNil(store.loadCredential())
        // Paired again in this install: the next launch keeps it.
        let c = Credential(phoneId: "phone-" + "2", token: "fake-" + "token", desktops: [])
        store.saveCredential(c)
        XCTAssertFalse(store.clearIfNewInstall(defaults))
        XCTAssertEqual(store.loadCredential(), c)
    }

    func testALockedPhoneClearsNothingAndTriesAgainNextLaunch() {
        let fake = FakeKeychain()
        let locked = SecureStore(service: "s", keychain: fake)
        let defaults = freshDefaults()
        fake.items["navide.phone.credential"] = Data("{}".utf8)
        fake.readStatus = errSecInteractionNotAllowed
        XCTAssertFalse(locked.clearIfNewInstall(defaults))
        XCTAssertEqual(fake.deletes, 0)
        XCTAssertFalse(defaults.bool(forKey: SecureStore.installedFlag))
        // Unlocked on the next launch: cleared then.
        fake.readStatus = nil
        XCTAssertTrue(locked.clearIfNewInstall(defaults))
        XCTAssertTrue(fake.items.isEmpty)
    }

    func testALockedKeychainNeitherSignsNorTouchesTheStoredKey() {
        let fake = FakeKeychain()
        let seed = Data((0..<32).map { UInt8($0) })
        fake.items["navide.phone.secret"] = seed
        fake.readStatus = errSecInteractionNotAllowed
        let locked = SecureStore(service: "s", keychain: fake)
        XCTAssertThrowsError(try locked.loadOrCreateKeys()) { XCTAssertEqual($0 as? KeyUnavailable, KeyUnavailable(status: errSecInteractionNotAllowed)) }
        XCTAssertEqual(fake.items["navide.phone.secret"], seed)
        XCTAssertEqual(fake.deletes + fake.adds + fake.updates, 0)
    }

    func testADamagedKeyIsNotReplaced() {
        let fake = FakeKeychain()
        fake.items["navide.phone.secret"] = Data([1, 2, 3])
        XCTAssertThrowsError(try SecureStore(service: "s", keychain: fake).loadOrCreateKeys())
        XCTAssertEqual(fake.items["navide.phone.secret"], Data([1, 2, 3]))
        XCTAssertEqual(fake.deletes + fake.adds + fake.updates, 0)
    }

    func testANewKeyIsMadeOnlyWhenThereIsNoneAndAFailedAddThrows() throws {
        let fake = FakeKeychain()
        fake.addStatus = errSecInteractionNotAllowed
        XCTAssertThrowsError(try SecureStore(service: "s", keychain: fake).loadOrCreateKeys())
        fake.addStatus = nil
        let store = SecureStore(service: "s", keychain: fake)
        let key = try store.loadOrCreateKeys().publicKey
        XCTAssertEqual(try store.loadOrCreateKeys().publicKey, key)
        XCTAssertEqual(fake.deletes, 0)
    }

    func testWritingAnExistingItemUpdatesItInPlace() {
        let fake = FakeKeychain()
        let store = SecureStore(service: "s", keychain: fake)
        let c = Credential(phoneId: "p", token: "fake-" + "t", desktops: [])
        store.saveCredential(c)
        store.saveCredential(c)
        XCTAssertEqual(fake.updates, 1)
        XCTAssertEqual(fake.deletes, 0)
        XCTAssertEqual(store.loadCredential(), c)
    }

    func testWhenAnotherCallMakesTheKeyFirstThatKeyIsUsedAndKept() throws {
        let fake = FakeKeychain()
        let first = Data((0..<32).map { UInt8($0) })
        fake.beforeAdd = { fake.items["navide.phone.secret"] = first }
        let keys = try SecureStore(service: "s", keychain: fake).loadOrCreateKeys()
        XCTAssertEqual(keys.publicKey, PhoneKeys(secretKey: [UInt8](first)).publicKey)
        XCTAssertEqual(fake.items["navide.phone.secret"], first)
        XCTAssertEqual(fake.updates + fake.deletes, 0)
    }

    func testTwoFirstUsesAtOnceEndWithOneKey() throws {
        let store = self.store
        let lock = NSLock()
        var keys: [String] = []
        DispatchQueue.concurrentPerform(iterations: 8) { _ in
            let k = try? store.loadOrCreateKeys().publicKey
            lock.lock()
            if let k { keys.append(k) }
            lock.unlock()
        }
        XCTAssertEqual(keys.count, 8)
        XCTAssertEqual(Set(keys).count, 1)
        XCTAssertEqual(try store.loadOrCreateKeys().publicKey, keys.first)
    }
}

