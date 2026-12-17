import XCTest
@testable import Navide

@MainActor
final class CloudAccountTests: XCTestCase {
    private let store = SecureStore(service: "dev.navide.mobile.tests.\(UUID().uuidString)")

    override func tearDown() {
        store.clearAll()
        super.tearDown()
    }

    /// Answers each request type from a table and records what was asked.
    private final class FakeCloud: CloudTransport, @unchecked Sendable {
        var answers: [String: Result<JSONObject, CloudError>] = [:]
        var calls: [(type: String, payload: JSONObject, credential: String?, hello: JSONObject)] = []

        func call(_ type: String, _ payload: JSONObject, credential: String?, hello: JSONObject) async throws -> JSONObject {
            calls.append((type, payload, credential, hello))
            return try (answers[type] ?? .success([:])).get()
        }
    }

    private let token = ["tok", "en", "-1"].joined()

    func testSignInKeepsTheTokenInTheKeychainAndChecksIt() async throws {
        let cloud = FakeCloud()
        cloud.answers["auth.login"] = .success(["token": token, "email": "a@example.com", "displayName": "A"])
        cloud.answers["account.status"] = .success(["email": "a@example.com", "displayName": "Ann"])
        let account = CloudAccount(transport: cloud, store: store)
        try await account.signIn(email: "a@example.com", password: "pw")

        XCTAssertEqual(cloud.calls.map(\.type), ["auth.login", "account.status"])
        XCTAssertNil(cloud.calls[0].credential)
        XCTAssertEqual(cloud.calls[1].credential, token)
        let deviceId = try XCTUnwrap(cloud.calls[1].hello["deviceId"] as? String)
        XCTAssertNotNil(deviceId.range(of: "^[A-Za-z0-9._:-]{8,128}$", options: .regularExpression))
        XCTAssertEqual(store.loadOrCreateCloudDeviceId(), deviceId, "the device id is kept across sign-ins")
        XCTAssertEqual(account.credential, CloudCredential(token: token, email: "a@example.com", displayName: "Ann"))
        XCTAssertEqual(store.loadCloudCredential(), account.credential)
        XCTAssertEqual(CloudAccount(transport: cloud, store: store).credential, account.credential, "still signed in after a restart")
        XCTAssertFalse(String(describing: account.credential!).contains(token), "the token never goes in a log")
    }

    func testAFailedSignInKeepsNothing() async {
        for (failing, error) in [("auth.login", CloudError.rejected), ("auth.login", .tooManyTries), ("account.status", .deviceLimit)] {
            let cloud = FakeCloud()
            cloud.answers["auth.login"] = .success(["token": token])
            cloud.answers[failing] = .failure(error)
            let account = CloudAccount(transport: cloud, store: store)
            do {
                try await account.signIn(email: "a@example.com", password: "pw")
                XCTFail("signed in")
            } catch let e {
                XCTAssertEqual(e as? CloudError, error)
            }
            XCTAssertNil(account.credential)
            XCTAssertNil(store.loadCloudCredential())
            if failing == "account.status" {
                XCTAssertEqual(cloud.calls.last?.type, "auth.logout", "a token the phone will not keep is revoked")
                XCTAssertEqual(cloud.calls.last?.credential, token)
            }
        }
    }

    func testSignOutForgetsEvenWhenTheServerCannotBeReached() async throws {
        let cloud = FakeCloud()
        cloud.answers["auth.login"] = .success(["token": token])
        cloud.answers["auth.logout"] = .failure(.unreachable)
        let account = CloudAccount(transport: cloud, store: store)
        var forgot = 0
        account.forget = { forgot += 1 }
        try await account.signIn(email: "a@example.com", password: "pw")
        await account.signOut()
        XCTAssertEqual(cloud.calls.last?.type, "auth.logout")
        XCTAssertEqual(cloud.calls.last?.credential, token)
        XCTAssertNil(account.credential)
        XCTAssertNil(store.loadCloudCredential())
        XCTAssertEqual(forgot, 1)
    }

    func testDeleteWithAWrongPasswordChangesNothing() async throws {
        let cloud = FakeCloud()
        cloud.answers["auth.login"] = .success(["token": token])
        let account = CloudAccount(transport: cloud, store: store)
        var forgot = 0
        account.forget = { forgot += 1 }
        try await account.signIn(email: "a@example.com", password: "pw")

        cloud.answers["account.delete"] = .failure(.rejected)
        do { try await account.deleteAccount(password: "nope"); XCTFail("deleted") } catch { XCTAssertEqual(error as? CloudError, .rejected) }
        XCTAssertNotNil(account.credential)
        XCTAssertEqual(forgot, 0)

        cloud.answers["account.delete"] = .success(["deleted": true])
        try await account.deleteAccount(password: "pw")
        XCTAssertEqual(cloud.calls.last?.payload["password"] as? String, "pw")
        XCTAssertNil(account.credential)
        XCTAssertNil(store.loadCloudCredential())
        XCTAssertEqual(forgot, 1)
    }

    func testServerErrorCodes() {
        XCTAssertEqual(cloudError("AUTH_REJECTED"), .rejected)
        XCTAssertEqual(cloudError("RATE_LIMITED"), .tooManyTries)
        XCTAssertEqual(cloudError("DEVICE_LIMIT"), .deviceLimit)
        XCTAssertEqual(cloudError("DEVICE_CONFLICT"), .unreachable)
        XCTAssertEqual(cloudError(nil), .unreachable)
    }
}
