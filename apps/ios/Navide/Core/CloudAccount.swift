import Foundation
import Observation

// Signing in to Navide Cloud on this phone (protocol.md "Agent widgets →
// Frames"): the account a phone belongs to comes from its own sign-in. Every
// account call is a `mobile.account.*` frame on the phone's own relay session;
// the phone never says `auth.hello`, which would make it one of the account's
// computers. A reconnect carries the token as `mobile.hello`'s `accountToken`.

/// Why a call to Navide Cloud did not go through.
enum CloudError: Error, Equatable {
    /// auth_rejected: a wrong email or password, or a token that no longer works.
    case rejected
    /// rate_limited.
    case tooManyTries
    /// DEVICE_LIMIT: the account already has as many devices as it may.
    case deviceLimit
    /// signed_out: the session carries no account.
    case signedOut
    /// Could not reach the server, or it answered something unexpected.
    case unreachable
}

/// Sends one frame on the phone's relay session and returns the frame answering its reqId.
protocol CloudTransport: Sendable {
    func request(_ frame: JSONObject) async throws -> JSONObject
}

/// What this phone keeps about its Navide Cloud sign-in, in the Keychain.
struct CloudCredential: Codable, Equatable, CustomStringConvertible {
    let token: String
    let email: String
    let displayName: String

    var description: String { "CloudCredential(\(email))" }
}

@MainActor @Observable
final class CloudAccount {
    private(set) var credential: CloudCredential?
    private(set) var busy = false
    var signedIn: Bool { credential != nil }

    private let transport: CloudTransport
    private let store: SecureStore
    /// Called after signing out or deleting the account: the account's data leaves this phone.
    var forget: () -> Void = {}

    init(transport: CloudTransport, store: SecureStore = SecureStore()) {
        self.transport = transport
        self.store = store
        credential = store.loadCloudCredential()
    }

    private func call(_ type: String, _ payload: JSONObject = [:], expect: String) async throws -> JSONObject {
        var frame = payload
        frame["type"] = type
        frame["reqId"] = newNonce()
        let answer = try await transport.request(frame)
        if str(answer["type"]) == "error" { throw cloudError(str(answer["code"])) }
        guard str(answer["type"]) == expect else { throw CloudError.unreachable }
        return answer
    }

    /// Signs in; nothing is kept unless the server took this phone as one of the account's devices.
    func signIn(email: String, password: String) async throws {
        busy = true
        defer { busy = false }
        // A token still to be logged out goes first: logging out later would end this sign-in.
        await finishLogout()
        guard store.loadCloudPendingLogout() == nil else { throw CloudError.unreachable }
        let login = try await call("mobile.account.login", ["email": email, "password": password], expect: "mobile.account")
        guard let token = str(login["token"]), !token.isEmpty else { throw CloudError.unreachable }
        let status: JSONObject
        do {
            status = try await call("mobile.account.status", expect: "mobile.account")
        } catch {
            // The server already issued a token this phone will not keep: log it out.
            store.saveCloudPendingLogout(token)
            await finishLogout()
            throw error
        }
        let c = CloudCredential(token: token, email: str(status["email"]) ?? str(login["email"]) ?? email,
                                displayName: str(status["displayName"]) ?? str(login["displayName"]) ?? "")
        store.saveCloudCredential(c)
        credential = c
    }

    /// Signs out here at once. The token stays, marked to log out, until the server says
    /// it is logged out: offline, that happens on the next connection.
    func signOut() async {
        guard let c = credential else { return }
        busy = true
        defer { busy = false }
        store.saveCloudPendingLogout(c.token)
        clear()
        await finishLogout()
    }

    /// Logs out a token kept for it; called again whenever the session is ready.
    func finishLogout() async {
        guard store.loadCloudPendingLogout() != nil else { return }
        do {
            _ = try await call("mobile.account.logout", expect: "mobile.account.loggedOut")
        } catch CloudError.signedOut {
            // The session no longer carries the account: nothing is left to log out.
        } catch {
            return
        }
        store.clearCloudPendingLogout()
    }

    /// Deletes the account for good. A wrong password throws `.rejected` and changes nothing.
    func deleteAccount(password: String) async throws {
        guard credential != nil else { return }
        busy = true
        defer { busy = false }
        _ = try await call("mobile.account.delete", ["password": password], expect: "mobile.account.deleted")
        clear()
    }

    private func clear() {
        store.clearCloudCredential()
        credential = nil
        forget()
    }
}

/// The account frames on the phone's relay session.
final class SessionCloudTransport: CloudTransport, @unchecked Sendable {
    private weak var server: ServerTransport?

    init(_ server: ServerTransport?) { self.server = server }

    func request(_ frame: JSONObject) async throws -> JSONObject {
        guard let server else { throw CloudError.unreachable }
        return try await server.request(frame)
    }
}

func cloudError(_ code: String?) -> CloudError {
    // The relay says auth_rejected; older servers said AUTH_REJECTED.
    switch code?.uppercased() {
    case "AUTH_REJECTED": return .rejected
    case "SIGNED_OUT": return .signedOut
    case "RATE_LIMITED": return .tooManyTries
    case "DEVICE_LIMIT": return .deviceLimit
    default: return .unreachable
    }
}

extension CloudError {
    /// What the user is told.
    var message: String {
        switch self {
        case .rejected: return L("cloud_error_rejected")
        case .tooManyTries: return L("cloud_error_tooManyTries")
        case .deviceLimit: return L("cloud_error_deviceLimit")
        case .signedOut, .unreachable: return L("cloud_error_unreachable")
        }
    }
}

#if DEBUG
/// Debug only (`-NavideCloud fake`): a stand-in Navide Cloud on the phone, so
/// the screens can be tried without a server. The password "wrong" is refused.
struct FakeCloudTransport: CloudTransport {
    func request(_ frame: JSONObject) async throws -> JSONObject {
        try await Task.sleep(for: .milliseconds(300))
        let reqId = frame["reqId"] ?? ""
        let refused: JSONObject = ["type": "error", "code": "auth_rejected", "reqId": reqId]
        switch str(frame["type"]) {
        case "mobile.account.login":
            guard str(frame["password"]) != "wrong" else { return refused }
            let email = str(frame["email"]) ?? ""
            return ["type": "mobile.account", "reqId": reqId, "token": "fake-" + newNonce(), "email": email,
                    "displayName": String(email.prefix { $0 != "@" })]
        case "mobile.account.status": return ["type": "mobile.account", "reqId": reqId]
        case "mobile.account.logout": return ["type": "mobile.account.loggedOut", "reqId": reqId]
        case "mobile.account.delete":
            guard str(frame["password"]) != "wrong" else { return refused }
            return ["type": "mobile.account.deleted", "reqId": reqId]
        default: return ["type": "error", "code": "bad_request", "reqId": reqId]
        }
    }
}
#endif
