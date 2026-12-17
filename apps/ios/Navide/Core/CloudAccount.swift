import Foundation
import Observation

// Signing in to Navide Cloud on this phone (protocol.md "Agent widgets →
// Frames"): the account a phone belongs to comes from its own sign-in. Every
// account call is a `mobile.account.*` frame on the phone's own relay session;
// the phone never says `auth.hello`, which would make it one of the account's
// computers. A reconnect carries the token as `mobile.hello`'s `accountToken`.
// A phone with no paired session (one not paired yet, like an app reviewer's)
// signs in with `auth.login` and makes the other calls on a connection of their
// own whose `mobile.hello` carries only the `accountToken`.

/// Where a forgotten Navide Cloud password is reset, on the domain of the sign-in page.
let passwordResetURL = URL(string: "https://developers.navide.dev/account/reset")!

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
/// `accountToken`: the account the call is for, when no paired session carries it.
protocol CloudTransport: Sendable {
    func request(_ frame: JSONObject, accountToken: String?) async throws -> JSONObject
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
    /// Called after signing in or out: the relay session has to carry the new sign-in.
    var signInChanged: () -> Void = {}

    init(transport: CloudTransport, store: SecureStore = SecureStore()) {
        self.transport = transport
        self.store = store
        credential = store.loadCloudCredential()
    }

    private func call(_ type: String, _ payload: JSONObject = [:], token: String?, expect: String) async throws -> JSONObject {
        var frame = payload
        frame["type"] = type
        frame["reqId"] = newNonce()
        let answer = try await transport.request(frame, accountToken: token)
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
        let login = try await call("mobile.account.login", ["email": email, "password": password], token: nil, expect: "mobile.account")
        guard let token = str(login["token"]), !token.isEmpty else { throw CloudError.unreachable }
        let status: JSONObject
        do {
            status = try await call("mobile.account.status", token: token, expect: "mobile.account")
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
        signInChanged()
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
        guard let token = store.loadCloudPendingLogout() else { return }
        do {
            _ = try await call("mobile.account.logout", token: token, expect: "mobile.account.loggedOut")
        } catch CloudError.signedOut {
            // The session no longer carries the account: nothing is left to log out.
        } catch {
            return
        }
        store.clearCloudPendingLogout()
    }

    /// Deletes the account for good. A wrong password throws `.rejected` and changes nothing.
    func deleteAccount(password: String) async throws {
        guard let c = credential else { return }
        busy = true
        defer { busy = false }
        _ = try await call("mobile.account.delete", ["password": password], token: c.token, expect: "mobile.account.deleted")
        clear()
    }

    private func clear() {
        store.clearCloudCredential()
        credential = nil
        forget()
        signInChanged()
    }
}

/// The account frames on the phone's paired session when one is open, else on a connection of their own.
final class SessionCloudTransport: CloudTransport, @unchecked Sendable {
    private weak var server: ServerTransport?

    init(_ server: ServerTransport?) { self.server = server }

    func request(_ frame: JSONObject, accountToken: String?) async throws -> JSONObject {
        guard let server else { throw CloudError.unreachable }
        do {
            return try await server.request(frame)
        } catch is ServerTransport.NoSession {
            return try await AccountSocket(url: server.url).request(frame, accountToken: accountToken)
        }
    }
}

/// One account call on a connection of its own, for a phone with no paired session.
struct AccountSocket {
    let url: URL
    var timeout: Duration = .seconds(15)

    func request(_ frame: JSONObject, accountToken: String?) async throws -> JSONObject {
        let task = URLSession.shared.webSocketTask(with: url)
        task.resume()
        defer { task.cancel(with: .normalClosure, reason: nil) }
        let reqId = frame["reqId"] ?? ""
        let signedOut: JSONObject = ["type": "error", "code": "signed_out", "reqId": reqId]
        do {
            return try await withTimeout {
                if str(frame["type"]) == "mobile.account.login" {
                    // The account RPC's sign-in needs no hello.
                    let id = newNonce()
                    try await task.send(.string(encodeFrame(["type": "auth.login", "id": id,
                                                             "payload": ["email": frame["email"] ?? "", "password": frame["password"] ?? ""]])))
                    let r = try await next(task) { str($0["id"]) == id }
                    guard flag(r["ok"]) else {
                        return ["type": "error", "code": ((r["error"] as? JSONObject).flatMap { str($0["code"]) } ?? "").lowercased(), "reqId": reqId]
                    }
                    var answer = (r["payload"] as? JSONObject) ?? [:]
                    answer["type"] = "mobile.account"
                    answer["reqId"] = reqId
                    return answer
                }
                guard let accountToken else { return signedOut }
                try await task.send(.string(encodeFrame(["type": "mobile.hello", "accountToken": accountToken])))
                let ready = try await next(task) { str($0["type"]) == "mobile.ready" }
                guard ready["signedIn"] as? Bool == true else { return signedOut }
                try await task.send(.string(encodeFrame(frame)))
                return try await next(task) { str($0["reqId"]) == str(reqId) }
            }
        } catch {
            // A token the server no longer takes closes the connection with 4401.
            if task.closeCode.rawValue == 4401 { return signedOut }
            throw CloudError.unreachable
        }
    }

    private func next(_ task: URLSessionWebSocketTask, _ match: (JSONObject) -> Bool) async throws -> JSONObject {
        while true {
            if case .string(let text) = try await task.receive(), let f = parseFrame(text), match(f) { return f }
        }
    }

    private func withTimeout(_ work: @escaping @Sendable () async throws -> JSONObject) async throws -> JSONObject {
        try await withThrowingTaskGroup(of: JSONObject.self) { group in
            group.addTask { try await work() }
            group.addTask { [timeout] in try await Task.sleep(for: timeout); throw CloudError.unreachable }
            defer { group.cancelAll() }
            return try await group.next()!
        }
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
    func request(_ frame: JSONObject, accountToken: String?) async throws -> JSONObject {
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
