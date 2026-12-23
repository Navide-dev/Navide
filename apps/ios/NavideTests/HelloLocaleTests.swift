import Network
import XCTest
@testable import Navide

/// `mobile.hello` carries the app language as `locale`, and picking another language sends a
/// new hello with it (protocol.md, phone-local preferences).
final class HelloLocaleTests: XCTestCase {
    private var listener: NWListener?
    private var connections: [NWConnection] = []
    private var hellos: [JSONObject] = []
    private let lock = NSLock()
    private var saved: String?

    override func setUp() {
        saved = UserDefaults.standard.string(forKey: AppLanguage.storageKey)
    }

    override func tearDown() {
        UserDefaults.standard.set(saved, forKey: AppLanguage.storageKey)
        listener?.cancel()
        connections.forEach { $0.cancel() }
    }

    func testPickingAnotherLanguageSendsANewHelloWithIt() throws {
        UserDefaults.standard.set(AppLanguage.traditionalChinese.rawValue, forKey: AppLanguage.storageKey)
        let port = try startRelay()
        let transport = ServerTransport(url: URL(string: "ws://127.0.0.1:\(port)/ws")!)
        defer { transport.disconnect() }
        transport.connect(Credential(phoneId: "p", token: "t", desktops: []))
        try waitForHellos(1)
        XCTAssertEqual(hello(0)["locale"] as? String, appHelloLocale(.traditionalChinese))

        UserDefaults.standard.set(AppLanguage.english.rawValue, forKey: AppLanguage.storageKey)
        NotificationCenter.default.post(name: .navideLanguageChanged, object: nil)
        try waitForHellos(2)
        XCTAssertEqual(hello(1)["locale"] as? String, appHelloLocale(.english))
        XCTAssertNotEqual(hello(0)["locale"] as? String, hello(1)["locale"] as? String)
    }

    func testACredentialOfAnotherAccountSaysHelloWithoutTheAccountToken() throws {
        let port = try startRelay()
        let transport = ServerTransport(url: URL(string: "ws://127.0.0.1:\(port)/ws")!)
        defer { transport.disconnect() }
        let token = "fake-" + "account"
        transport.accountToken = { token }
        var other = Credential(phoneId: "p", token: "fake-" + "t", desktops: [])
        other.sameAccount = false
        transport.connect(other)
        try waitForHellos(1)
        XCTAssertNil(hello(0)["accountToken"])
        other.sameAccount = nil
        transport.connect(other)
        try waitForHellos(2)
        XCTAssertEqual(hello(1)["accountToken"] as? String, token)
    }

    private func hello(_ i: Int) -> JSONObject { lock.withLock { hellos[i] } }

    private func waitForHellos(_ n: Int) throws {
        let deadline = Date().addingTimeInterval(10)
        while lock.withLock({ hellos.count }) < n, Date() < deadline {
            RunLoop.current.run(until: Date().addingTimeInterval(0.05))
        }
        if lock.withLock({ hellos.count }) < n {
            XCTFail("hello \(n) never came")
            throw CancellationError()
        }
    }

    /// A stand-in relay on a free local port that records every `mobile.hello` it is sent.
    private func startRelay() throws -> UInt16 {
        let params = NWParameters.tcp
        params.defaultProtocolStack.applicationProtocols.insert(NWProtocolWebSocket.Options(), at: 0)
        let listener = try NWListener(using: params, on: .any)
        self.listener = listener
        let ready = expectation(description: "listening")
        listener.stateUpdateHandler = { if case .ready = $0 { ready.fulfill() } }
        listener.newConnectionHandler = { [weak self] c in
            self?.connections.append(c)
            c.start(queue: .global())
            self?.receive(c)
        }
        listener.start(queue: .global())
        wait(for: [ready], timeout: 5)
        return try XCTUnwrap(listener.port?.rawValue)
    }

    private func receive(_ c: NWConnection) {
        c.receiveMessage { [weak self] data, _, _, error in
            guard let self, error == nil else { return }
            if let data, let text = String(data: data, encoding: .utf8), let f = parseFrame(text), f["type"] as? String == "mobile.hello" {
                self.lock.withLock { self.hellos.append(f) }
            }
            self.receive(c)
        }
    }
}
