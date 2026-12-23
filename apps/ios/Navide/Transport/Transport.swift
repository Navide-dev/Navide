import Foundation

/// A pairing in progress: the six digits to compare, and the wait for "Trust".
final class PairSession {
    /// The six digits to compare with the desktop's screen.
    let code: String
    private let wait: () async throws -> Credential
    let cancel: () -> Void

    init(code: String, wait: @escaping () async throws -> Credential, cancel: @escaping () -> Void) {
        self.code = code
        self.wait = wait
        self.cancel = cancel
    }

    /// Completes once the user presses "Trust" on the desktop.
    func approved() async throws -> Credential { try await wait() }
}

protocol Transport: AnyObject {
    func pair(offer: PairOffer, keys: PhoneKeys, deviceName: String) async throws -> PairSession
    func connect(_ credential: Credential)
    func disconnect()
    /// Events are delivered on the main queue.
    func subscribe(_ listener: @escaping (TransportEvent) -> Void) -> () -> Void
    /// The app came back to the foreground: reconnect now, without backoff.
    func resume()
    /// Send text to a pane, signed with this phone's key. Results arrive as `.dispatch`.
    func dispatch(_ request: DispatchRequest, keys: PhoneKeys)
    /// Answer a prompt, signed with this phone's key. Results arrive as `.answer`.
    func answer(_ request: AnswerRequest, keys: PhoneKeys)
    /// Read or change a computer's settings, or answer a confirmation card.
    /// `keys` is needed for every request but a list. Results arrive as `.settingsResult`.
    func settings(_ request: SettingsRequest, keys: PhoneKeys?)
    /// Ask a computer what became of messages sent before a restart. Unsigned (read-only).
    func dispatchStatus(reqId: String, deviceId: String, msgKeys: [String])
    /// Send frames already signed (unpair notices) on the open session; dropped when offline.
    func sendSigned(_ frames: [String])
}

/// Fans events out to listeners on the main queue.
final class Emitter {
    private var listeners: [UUID: (TransportEvent) -> Void] = [:]
    private let lock = NSLock()

    func subscribe(_ listener: @escaping (TransportEvent) -> Void) -> () -> Void {
        let id = UUID()
        lock.lock(); listeners[id] = listener; lock.unlock()
        return { [weak self] in
            guard let self else { return }
            self.lock.lock(); self.listeners[id] = nil; self.lock.unlock()
        }
    }

    func emit(_ event: TransportEvent) {
        lock.lock(); let all = Array(listeners.values); lock.unlock()
        DispatchQueue.main.async { for l in all { l(event) } }
    }
}

/// A one-shot result that can be awaited once and completed from any thread.
final class Deferred<T>: @unchecked Sendable {
    private var result: Result<T, Error>?
    private var waiters: [CheckedContinuation<T, Error>] = []
    private let lock = NSLock()

    func complete(_ r: Result<T, Error>) {
        lock.lock()
        guard result == nil else { lock.unlock(); return }
        result = r
        let w = waiters
        waiters = []
        lock.unlock()
        for c in w { c.resume(with: r) }
    }

    func value() async throws -> T {
        try await withCheckedThrowingContinuation { c in
            lock.lock()
            if let r = result {
                lock.unlock()
                c.resume(with: r)
            } else {
                waiters.append(c)
                lock.unlock()
            }
        }
    }
}

/// The demo computer is the default. The real server is used only when the
/// build sets a server address (NAVIDE_SERVER_URL=wss://…).
func createTransport() -> Transport {
    let url = (Bundle.main.object(forInfoDictionaryKey: "NavideServerURL") as? String) ?? ""
    #if DEBUG
    let dev = true
    #else
    let dev = false
    #endif
    if !url.isEmpty, isAllowedServerUrl(url, dev: dev), let u = URL(string: url) { return ServerTransport(url: u) }
    return MockTransport()
}
