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

    func testKeyIsCreatedOnceAndKeptOnThisDeviceOnly() {
        let first = store.loadOrCreateKeys()
        XCTAssertEqual(store.loadOrCreateKeys().publicKey, first.publicKey)
        XCTAssertEqual(store.accessibility(ofSecret: true), kSecAttrAccessibleWhenUnlockedThisDeviceOnly as String)
    }

    func testCredentialRoundTripsAndClearsWithoutLosingTheKey() {
        let key = store.loadOrCreateKeys().publicKey
        // Fake values built at run time.
        let c = Credential(phoneId: "phone-" + "1", token: "fake-" + "token", desktops: [PairedDesktop(deviceId: "d", deviceName: "Desk", signingKey: "k")])
        store.saveCredential(c)
        XCTAssertEqual(store.loadCredential(), c)
        XCTAssertEqual(store.accessibility(ofSecret: false), kSecAttrAccessibleWhenUnlockedThisDeviceOnly as String)
        store.clearCredential()
        XCTAssertNil(store.loadCredential())
        XCTAssertEqual(store.loadOrCreateKeys().publicKey, key)
    }

    func testDescriptionsNeverPrintSecrets() {
        let c = Credential(phoneId: "p", token: "fake-" + "token", desktops: [])
        XCTAssertFalse(String(describing: c).contains("token"))
        let k = PhoneKeys(secretKey: (0..<32).map { UInt8($0) })
        XCTAssertEqual(String(describing: k), "PhoneKeys(\(k.publicKey))")
    }
}
