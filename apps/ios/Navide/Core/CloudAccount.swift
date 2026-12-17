import Foundation
import Observation
import UIKit

// Signing in to Navide Cloud on this phone (protocol.md "Agent widgets →
// Frames"): the account a phone belongs to comes from its own sign-in. The
// server's account RPC: `{type, id, payload}` → `{type: "<type>.result", id,
// ok, payload | error: {code, message, details}}` over wss://…/ws.

/// Why a call to Navide Cloud did not go through.
enum CloudError: Error, Equatable {
    /// AUTH_REJECTED: a wrong email or password, or a token that no longer works.
    case rejected
    /// RATE_LIMITED.
    case tooManyTries
    /// DEVICE_LIMIT: the account already has as many devices as it may.
    case deviceLimit
    /// Could not reach the server, or it answered something unexpected.
    case unreachable
}

/// One request on a fresh connection. With `credential`, the connection signs
/// in with `auth.hello` first.
protocol CloudTransport: Sendable {
    func call(_ type: String, _ payload: JSONObject, credential: String?, hello: JSONObject) async throws -> JSONObject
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

    init(transport: CloudTransport = WebSocketCloudTransport(), store: SecureStore = SecureStore()) {
        self.transport = transport
        self.store = store
        credential = store.loadCloudCredential()
    }

    private var hello: JSONObject {
        ["deviceId": store.loadOrCreateCloudDeviceId(), "client": "navide-ios",
         "clientVersion": (Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String) ?? "0",
         "deviceName": String(UIDevice.current.name.prefix(80))]
    }

    /// Signs in; nothing is kept unless the server took this phone as one of the account's devices.
    func signIn(email: String, password: String) async throws {
        busy = true
        defer { busy = false }
        let login = try await transport.call("auth.login", ["email": email, "password": password], credential: nil, hello: hello)
        guard let token = str(login["token"]), !token.isEmpty else { throw CloudError.unreachable }
        let status: JSONObject
        do {
            status = try await transport.call("account.status", [:], credential: token, hello: hello)
        } catch {
            // The server already issued a token this phone will not keep: revoke it.
            _ = try? await transport.call("auth.logout", [:], credential: token, hello: hello)
            throw error
        }
        let c = CloudCredential(token: token, email: str(status["email"]) ?? str(login["email"]) ?? email,
                                displayName: str(status["displayName"]) ?? str(login["displayName"]) ?? "")
        store.saveCloudCredential(c)
        credential = c
    }

    /// Signs out here whatever the server says: the token is revoked when it can be reached.
    func signOut() async {
        guard let c = credential else { return }
        busy = true
        defer { busy = false }
        _ = try? await transport.call("auth.logout", [:], credential: c.token, hello: hello)
        clear()
    }

    /// Deletes the account for good. A wrong password throws `.rejected` and changes nothing.
    func deleteAccount(password: String) async throws {
        guard let c = credential else { return }
        busy = true
        defer { busy = false }
        _ = try await transport.call("account.delete", ["password": password], credential: c.token, hello: hello)
        clear()
    }

    private func clear() {
        store.clearCloudCredential()
        credential = nil
        forget()
    }
}

/// The server's account RPC over a WebSocket opened for one request.
struct WebSocketCloudTransport: CloudTransport {
    var url = URL(string: "wss://server.navide.dev/ws")!

    func call(_ type: String, _ payload: JSONObject, credential: String?, hello: JSONObject) async throws -> JSONObject {
        let task = URLSession.shared.webSocketTask(with: url)
        task.resume()
        defer { task.cancel(with: .normalClosure, reason: nil) }
        if let credential {
            var p = hello
            p["credential"] = credential
            _ = try await request(task, "auth.hello", p)
        }
        return try await request(task, type, payload)
    }

    private func request(_ task: URLSessionWebSocketTask, _ type: String, _ payload: JSONObject) async throws -> JSONObject {
        let id = newNonce()
        do {
            try await task.send(.string(encodeFrame(["type": type, "id": id, "payload": payload])))
            while true {
                guard case .string(let text) = try await task.receive(), let f = parseFrame(text), str(f["id"]) == id else { continue }
                if flag(f["ok"]) { return (f["payload"] as? JSONObject) ?? [:] }
                throw cloudError((f["error"] as? JSONObject).flatMap { str($0["code"]) })
            }
        } catch let e as CloudError {
            throw e
        } catch {
            throw CloudError.unreachable
        }
    }
}

func cloudError(_ code: String?) -> CloudError {
    switch code {
    case "AUTH_REJECTED": return .rejected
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
        case .unreachable: return L("cloud_error_unreachable")
        }
    }
}

#if DEBUG
/// Debug only (`-NavideCloud fake`): a stand-in Navide Cloud on the phone, so
/// the screens can be tried without a server. The password "wrong" is refused.
struct FakeCloudTransport: CloudTransport {
    func call(_ type: String, _ payload: JSONObject, credential: String?, hello: JSONObject) async throws -> JSONObject {
        try await Task.sleep(for: .milliseconds(300))
        switch type {
        case "auth.login":
            guard str(payload["password"]) != "wrong" else { throw CloudError.rejected }
            let email = str(payload["email"]) ?? ""
            return ["token": "fake-" + newNonce(), "email": email, "displayName": String(email.prefix { $0 != "@" })]
        case "account.status": return [:]
        case "account.delete":
            guard str(payload["password"]) != "wrong" else { throw CloudError.rejected }
            return ["deleted": true]
        default: return [:]
        }
    }
}
#endif
