import XCTest
@testable import Navide

@MainActor
final class CloudAccountTests: XCTestCase {
    private let store = SecureStore(service: "dev.navide.mobile.tests.\(UUID().uuidString)")

    override func tearDown() {
        store.clearAll()
        super.tearDown()
    }

    /// The relay session: answers each frame type from a table and records every frame sent.
    private final class FakeSession: CloudTransport, @unchecked Sendable {
        var answers: [String: JSONObject] = [:]
        var sent: [JSONObject] = []
        var types: [String] { sent.compactMap { str($0["type"]) } }

        func request(_ frame: JSONObject) async throws -> JSONObject {
            sent.append(frame)
            let type = str(frame["type"]) ?? ""
            guard var answer = answers[type] else { throw CloudError.unreachable }
            answer["reqId"] = frame["reqId"]
            return answer
        }

        static func error(_ code: String) -> JSONObject { ["type": "error", "code": code] }
    }

    private let token = ["tok", "en", "-1"].joined()

    private func session() -> FakeSession {
        let s = FakeSession()
        s.answers["mobile.account.login"] = ["type": "mobile.account", "token": token, "email": "a@example.test", "displayName": "A"]
        s.answers["mobile.account.status"] = ["type": "mobile.account", "email": "a@example.test", "displayName": "Ann"]
        s.answers["mobile.account.logout"] = ["type": "mobile.account.loggedOut"]
        s.answers["mobile.account.delete"] = ["type": "mobile.account.deleted"]
        return s
    }

    func testSignInKeepsTheTokenInTheKeychainAndChecksIt() async throws {
        let s = session()
        let account = CloudAccount(transport: s, store: store)
        try await account.signIn(email: "a@example.test", password: "pw")

        XCTAssertEqual(s.types, ["mobile.account.login", "mobile.account.status"])
        XCTAssertEqual(str(s.sent[0]["email"]), "a@example.test")
        XCTAssertNil(s.sent[1]["credential"], "the session carries the account, not the frame")
        XCTAssertEqual(account.credential, CloudCredential(token: token, email: "a@example.test", displayName: "Ann"))
        XCTAssertEqual(store.loadCloudCredential(), account.credential)
        XCTAssertEqual(CloudAccount(transport: s, store: store).credential, account.credential, "still signed in after a restart")
        XCTAssertFalse(String(describing: account.credential!).contains(token), "the token never goes in a log")
    }

    func testAFailedSignInKeepsNothing() async {
        for (failing, code, error) in [("mobile.account.login", "auth_rejected", CloudError.rejected),
                                       ("mobile.account.login", "rate_limited", .tooManyTries),
                                       ("mobile.account.status", "signed_out", .signedOut)] {
            let s = session()
            s.answers[failing] = FakeSession.error(code)
            let account = CloudAccount(transport: s, store: store)
            do {
                try await account.signIn(email: "a@example.test", password: "pw")
                XCTFail("signed in")
            } catch let e {
                XCTAssertEqual(e as? CloudError, error)
            }
            XCTAssertNil(account.credential)
            XCTAssertNil(store.loadCloudCredential())
            if failing == "mobile.account.status" {
                XCTAssertEqual(s.types.last, "mobile.account.logout", "a token the phone will not keep is logged out")
                XCTAssertNil(store.loadCloudPendingLogout())
            }
        }
    }

    func testSignOutEndsWithTheServerSayingLoggedOut() async throws {
        let s = session()
        let account = CloudAccount(transport: s, store: store)
        var forgot = 0
        account.forget = { forgot += 1 }
        try await account.signIn(email: "a@example.test", password: "pw")
        await account.signOut()
        XCTAssertEqual(s.types.last, "mobile.account.logout")
        XCTAssertNil(account.credential)
        XCTAssertNil(store.loadCloudCredential())
        XCTAssertNil(store.loadCloudPendingLogout())
        XCTAssertEqual(forgot, 1)
    }

    func testASignOutMadeOfflineLogsOutOnTheNextSession() async throws {
        let s = session()
        let account = CloudAccount(transport: s, store: store)
        var forgot = 0
        account.forget = { forgot += 1 }
        try await account.signIn(email: "a@example.test", password: "pw")

        // Offline: the phone is signed out at once, and the token waits in the Keychain to be logged out.
        s.answers["mobile.account.logout"] = nil
        await account.signOut()
        XCTAssertNil(account.credential)
        XCTAssertNil(store.loadCloudCredential())
        XCTAssertEqual(forgot, 1, "widgets and K leave at once")
        XCTAssertEqual(store.loadCloudPendingLogout(), token)

        // Still offline on the next try: kept.
        await account.finishLogout()
        XCTAssertEqual(store.loadCloudPendingLogout(), token)

        // Signing in again waits for it: logging it out later would end the new sign-in.
        do { try await account.signIn(email: "a@example.test", password: "pw"); XCTFail("signed in") } catch {
            XCTAssertEqual(error as? CloudError, .unreachable)
        }
        XCTAssertEqual(s.types.filter { $0 == "mobile.account.login" }.count, 1, "no login while a token waits")

        // Back online: loggedOut, and only then is the token gone.
        s.answers["mobile.account.logout"] = ["type": "mobile.account.loggedOut"]
        await account.finishLogout()
        XCTAssertNil(store.loadCloudPendingLogout())

        // signed_out also ends it: the session no longer carries the account.
        store.saveCloudPendingLogout(token)
        s.answers["mobile.account.logout"] = FakeSession.error("signed_out")
        await account.finishLogout()
        XCTAssertNil(store.loadCloudPendingLogout())
        XCTAssertEqual(forgot, 1)
    }

    func testDeleteWithAWrongPasswordChangesNothing() async throws {
        let s = session()
        let account = CloudAccount(transport: s, store: store)
        var forgot = 0
        account.forget = { forgot += 1 }
        try await account.signIn(email: "a@example.test", password: "pw")

        s.answers["mobile.account.delete"] = FakeSession.error("auth_rejected")
        do { try await account.deleteAccount(password: "nope"); XCTFail("deleted") } catch { XCTAssertEqual(error as? CloudError, .rejected) }
        XCTAssertNotNil(account.credential)
        XCTAssertEqual(forgot, 0)

        s.answers["mobile.account.delete"] = ["type": "mobile.account.deleted"]
        try await account.deleteAccount(password: "pw")
        XCTAssertEqual(str(s.sent.last?["password"]), "pw")
        XCTAssertEqual(s.types.last, "mobile.account.delete")
        XCTAssertNil(account.credential)
        XCTAssertNil(store.loadCloudCredential())
        XCTAssertNil(store.loadCloudPendingLogout())
        XCTAssertEqual(forgot, 1)
    }

    /// auth.hello would make the phone one of the account's computers.
    func testThePhoneNeverSaysAuthHello() async throws {
        let s = session()
        let account = CloudAccount(transport: s, store: store)
        try await account.signIn(email: "a@example.test", password: "pw")
        await account.signOut()
        try await account.signIn(email: "a@example.test", password: "pw")
        try await account.deleteAccount(password: "pw")
        XCTAssertTrue(s.types.allSatisfy { $0.hasPrefix("mobile.") }, "\(s.types)")

        // Nor anywhere else in the app's code.
        let app = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        var found: [String] = []
        for dir in ["Navide", "Shared", "NavideWidget"] {
            let root = app.appendingPathComponent(dir)
            for case let url as URL in FileManager.default.enumerator(at: root, includingPropertiesForKeys: nil)! where url.pathExtension == "swift" {
                if try String(contentsOf: url, encoding: .utf8).contains("\"auth.") { found.append(url.lastPathComponent) }
            }
        }
        XCTAssertEqual(found, [])
    }

    func testHelloCarriesTheAccountToken() throws {
        XCTAssertEqual(str(parseFrame(helloFrame(phoneId: "p", token: "t", locale: nil, accountToken: token))?["accountToken"]), token)
        XCTAssertNil(parseFrame(helloFrame(phoneId: "p", token: "t", locale: nil))?["accountToken"])
    }

    func testServerErrorCodes() {
        XCTAssertEqual(cloudError("AUTH_REJECTED"), .rejected)
        XCTAssertEqual(cloudError("RATE_LIMITED"), .tooManyTries)
        XCTAssertEqual(cloudError("DEVICE_LIMIT"), .deviceLimit)
        XCTAssertEqual(cloudError("auth_rejected"), .rejected)
        XCTAssertEqual(cloudError("rate_limited"), .tooManyTries)
        XCTAssertEqual(cloudError("signed_out"), .signedOut)
        XCTAssertEqual(cloudError("bad_request"), .unreachable)
        XCTAssertEqual(cloudError("DEVICE_CONFLICT"), .unreachable)
        XCTAssertEqual(cloudError(nil), .unreachable)
    }
}
