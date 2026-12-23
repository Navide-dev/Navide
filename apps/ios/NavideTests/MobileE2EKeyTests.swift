import Security
import XCTest
@testable import Navide

/// The phone's E2E key: its own X25519 key, only in the app's Keychain (never the App Group),
/// AfterFirstUnlockThisDeviceOnly, and registered on every hello signed with the phone key.
final class MobileE2EKeyTests: XCTestCase {
    private let store = SecureStore(service: "dev.navide.mobile.tests.\(UUID().uuidString)")

    override func tearDown() {
        store.clearAll()
        super.tearDown()
    }

    func testTheKeyIsMadeOnceKeptOnThisDeviceAndNotInTheAppGroup() throws {
        let first = try store.loadOrCreateE2EKey(now: { 1_766_300_000_000 })
        let again = try store.loadOrCreateE2EKey(now: { 1 })
        XCTAssertEqual(again.encKey, first.encKey)
        XCTAssertEqual(again.createdAt, 1_766_300_000_000)
        let attrs = try XCTUnwrap(store.e2eKeyAttributes())
        XCTAssertEqual(attrs[kSecAttrAccessible as String] as? String, kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly as String)
        XCTAssertNotEqual(attrs[kSecAttrAccessGroup as String] as? String, WidgetSnapshot.appGroup)
        XCTAssertFalse((attrs[kSecAttrAccessGroup as String] as? String ?? "").hasPrefix("group."))
        XCTAssertNotEqual((attrs[kSecAttrSynchronizable as String] as? NSNumber)?.boolValue, true)
    }

    func testThePrivateKeyIsInNoFileOnlyInTheKeychain() throws {
        // Stored the way the app stores it (same Keychain group; a service of this test's own).
        let key = try store.loadOrCreateE2EKey()
        let attrs = try XCTUnwrap(store.e2eKeyAttributes())
        XCTAssertEqual(attrs[kSecAttrAccessible as String] as? String, kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly as String)
        XCTAssertFalse((attrs[kSecAttrAccessGroup as String] as? String ?? "").contains(WidgetSnapshot.appGroup))

        let priv = Array(key.stored.prefix(32))
        let b64 = Data(priv).base64EncodedString()
        let needles: [[UInt8]] = [priv, utf8(b64), utf8(toBase64Url(priv)), utf8(String(b64.dropLast())), utf8(hex(priv)), utf8(hex(priv).uppercased())]
        // Whatever the widget's defaults write lands in the App Group container; touch it so it exists.
        UserDefaults(suiteName: WidgetSnapshot.appGroup)?.synchronize()
        var roots = [FileManager.SearchPathDirectory.documentDirectory, .applicationSupportDirectory, .cachesDirectory, .libraryDirectory]
            .compactMap { FileManager.default.urls(for: $0, in: .userDomainMask).first }
        roots.append(FileManager.default.temporaryDirectory)
        let group = FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: WidgetSnapshot.appGroup)
        if let group { roots.append(group) }
        var scanned = 0
        for root in roots {
            guard let walk = FileManager.default.enumerator(at: root, includingPropertiesForKeys: [.isRegularFileKey]) else { continue }
            for case let url as URL in walk {
                guard (try? url.resourceValues(forKeys: [.isRegularFileKey]).isRegularFile) == true,
                      let data = try? Data(contentsOf: url) else { continue }
                scanned += 1
                for needle in needles {
                    XCTAssertNil(data.range(of: Data(needle)), "the E2E private key is in \(url.lastPathComponent)")
                }
            }
        }
        XCTAssertGreaterThan(scanned, 0, "nothing was scanned")
    }

    func testTheKeyIsNotTheWidgetExchangeKey() throws {
        let e2e = try store.loadOrCreateE2EKey()
        let exchange = store.loadOrCreateWidgetExchangeKey()
        XCTAssertNotEqual(e2e.encKey, toBase64Url(Array(exchange.publicKey.rawRepresentation)))
        store.clearWidgetExchangeKey()
        XCTAssertEqual(try store.loadOrCreateE2EKey().encKey, e2e.encKey)
    }

    func testTheStoredFormRoundTrips() throws {
        let key = try PhoneE2EKey(raw: Array(repeating: 7, count: 32), createdAt: 1_766_300_000_123)
        let back = try XCTUnwrap(PhoneE2EKey(stored: key.stored))
        XCTAssertEqual(back.encKey, key.encKey)
        XCTAssertEqual(back.createdAt, 1_766_300_000_123)
        XCTAssertEqual(key.kid.count, 11)
        XCTAssertNil(PhoneE2EKey(stored: Array(key.stored.dropLast())))
    }

    func testALockedKeychainThrowsAndMakesNoNewKey() {
        let locked = SecureStore(service: "s", keychain: FailingKeychain(status: errSecInteractionNotAllowed))
        XCTAssertThrowsError(try locked.loadOrCreateE2EKey())
        let c = Credential(phoneId: "phone-" + "1", token: "fake-" + "t", desktops: [PairedDesktop(deviceId: "d", deviceName: "D", signingKey: "k")])
        XCTAssertNil(phoneE2EHello(c, store: locked))
    }

    func testOnlyACredentialOfExactlyOneComputerRegisters() throws {
        let one = PairedDesktop(deviceId: "d1", deviceName: "D", signingKey: "k")
        let two = PairedDesktop(deviceId: "d2", deviceName: "E", signingKey: "k")
        XCTAssertNil(phoneE2EHello(Credential(phoneId: "phone-" + "1", token: "fake-" + "t", desktops: []), store: store))
        XCTAssertNil(phoneE2EHello(Credential(phoneId: "phone-" + "1", token: "fake-" + "t", desktops: [one, two]), store: store))
        XCTAssertNotNil(phoneE2EHello(Credential(phoneId: "phone-" + "1", token: "fake-" + "t", desktops: [one]), store: store))
    }

    @MainActor
    func testTheUnpairConnectionRegistersNoKey() throws {
        let c = Credential(phoneId: "phone-" + "1", token: "fake-" + "t", desktops: [PairedDesktop(deviceId: "d1", deviceName: "D", signingKey: "k")])
        let model = AppModel(transport: MockTransport(), store: store, widgets: WidgetSync(save: { _ in }, reload: {}),
                             conversation: ConversationStore(url: FileManager.default.temporaryDirectory.appendingPathComponent("c-\(UUID().uuidString).json")),
                             makeTransport: { ServerTransport(url: URL(string: "wss://relay.invalid/ws")!) })
        let sender = try XCTUnwrap(model.makeUnpairSender() as? ServerTransport)
        XCTAssertNil(sender.e2eHello(c))
        // A pairing's own connection does register.
        let link = ServerTransport(url: URL(string: "wss://relay.invalid/ws")!)
        link.e2eHello = { phoneE2EHello($0, store: self.store) }
        XCTAssertNotNil(link.e2eHello(c))
    }

    func testTheAccountConnectionsHelloCarriesNoKey() throws {
        // CloudAccount's own connection sends only the accountToken (no phoneId, so nothing to sign for).
        let src = try String(contentsOf: URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("Navide/Core/CloudAccount.swift"), encoding: .utf8)
        XCTAssertTrue(src.contains(#"encodeFrame(["type": "mobile.hello", "accountToken": accountToken])"#))
        XCTAssertFalse(src.contains("e2eHello"))
    }

    func testEveryHelloRegistersTheKeySignedForThisPairing() throws {
        let c = Credential(phoneId: "phone-" + "1", token: "fake-" + "t", desktops: [PairedDesktop(deviceId: "desk-1", deviceName: "D", signingKey: "k")])
        let fields = try XCTUnwrap(phoneE2EHello(c, store: store))
        let key = try store.loadOrCreateE2EKey()
        let phoneKey = try store.loadOrCreateKeys().publicKey
        XCTAssertEqual(fields["e2e"] as? Int, 1)
        XCTAssertEqual(fields["encKey"] as? String, key.encKey)
        XCTAssertEqual((fields["encKey"] as? String)?.count, 43)
        XCTAssertEqual(fields["encKeyAt"] as? Int64, key.createdAt)
        let sig = try XCTUnwrap(fields["encKeySig"] as? String)
        XCTAssertTrue(verifySignature(publicKey: phoneKey, message: phoneEncKeyMessage(deviceId: "desk-1", phoneId: "phone-1", encKey: key.encKey, encKeyAt: key.createdAt), signature: sig))
        // Bound to the phoneId: the registration of another pairing does not verify.
        XCTAssertFalse(verifySignature(publicKey: phoneKey, message: phoneEncKeyMessage(deviceId: "desk-1", phoneId: "phone-2", encKey: key.encKey, encKeyAt: key.createdAt), signature: sig))
        let hello = try XCTUnwrap(parseFrame(helloFrame(phoneId: c.phoneId, token: c.token, locale: nil, e2e: fields)))
        XCTAssertEqual(hello["encKey"] as? String, key.encKey)
        XCTAssertEqual(hello["e2e"] as? Int, 1)
        XCTAssertEqual(
            String(decoding: utf8(["navide/mobile-e2e/v1/enc-key/phone", "desk-1", "phone-1", key.encKey, String(key.createdAt)].joined(separator: "\n")), as: UTF8.self),
            String(decoding: phoneEncKeyMessage(deviceId: "desk-1", phoneId: "phone-1", encKey: key.encKey, encKeyAt: key.createdAt), as: UTF8.self))
    }

    private struct FailingKeychain: KeychainBackend {
        let status: OSStatus
        func copyMatching(_ query: [String: Any], _ result: inout AnyObject?) -> OSStatus { status }
        func add(_ attributes: [String: Any]) -> OSStatus { status }
        func update(_ query: [String: Any], _ attributes: [String: Any]) -> OSStatus { status }
        func delete(_ query: [String: Any]) -> OSStatus { status }
    }
}
