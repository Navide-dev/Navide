import Foundation

/// Heartbeat interval. It has to stay well under the idle timeout of the load
/// balancer in front of the server, or a quiet connection is cut silently.
private let heartbeatMs: Int64 = 20_000
/// No frame at all for this long means the socket is dead even if open.
private let staleMs: Int64 = 50_000
/// Close code the server uses after this phone was removed on a desktop.
private let closeRevoked = 4401

/// The real connection: one WebSocket to the Navide server. All state lives on
/// one serial queue; callbacks from a socket that is no longer current are ignored.
final class ServerTransport: Transport {
    let url: URL
    private let session = URLSession(configuration: .default)
    private let queue = DispatchQueue(label: "dev.navide.transport")
    private let emitter = Emitter()

    private var socket: URLSessionWebSocketTask?
    private var socketOpen = false
    private var credential: Credential?
    private var attempt = 0
    private var retry: DispatchWorkItem?
    private var heartbeat: DispatchSourceTimer?
    private var lastFrameAt: Int64 = 0

    init(url: URL) {
        self.url = url
        // A new language is sent with a fresh hello; the desktop then republishes open prompts in it.
        let reopen: (Notification) -> Void = { [weak self] _ in
            guard let self else { return }
            self.queue.async {
                guard self.credential != nil else { return }
                self.attempt = 0
                self.open()
            }
        }
        localeObserver = NotificationCenter.default.addObserver(forName: NSLocale.currentLocaleDidChangeNotification, object: nil, queue: nil, using: reopen)
        languageObserver = NotificationCenter.default.addObserver(forName: .navideLanguageChanged, object: nil, queue: nil, using: reopen)
    }

    deinit {
        if let localeObserver { NotificationCenter.default.removeObserver(localeObserver) }
        if let languageObserver { NotificationCenter.default.removeObserver(languageObserver) }
    }

    private var localeObserver: NSObjectProtocol?
    private var languageObserver: NSObjectProtocol?

    func subscribe(_ listener: @escaping (TransportEvent) -> Void) -> () -> Void { emitter.subscribe(listener) }

    func pair(offer: PairOffer, keys: PhoneKeys, deviceName: String) async throws -> PairSession {
        let phoneNonce = newNonce()
        let phoneKey = keys.publicKey
        // An e2e=1 offer: this phone's E2E key goes in the proof, the digits and the approval.
        var e2eKey: PhoneE2EKey?
        if offer.e2e {
            guard let key = e2eKeyForPairing() else { throw PairErrorCode.keyUnavailable }
            e2eKey = key
        }
        let pending = Deferred<Void>()
        let approved = Deferred<Credential>()
        let accepted = Locked(false)
        let ws = session.webSocketTask(with: url)
        func fail(_ code: PairErrorCode) {
            pending.complete(.failure(code))
            approved.complete(.failure(code))
        }
        func receive() {
            ws.receive { result in
                guard case .success(let message) = result else { return fail(.network) }
                guard case .string(let text) = message, let f = parseFrame(text) else { return receive() }
                switch str(f["type"]) {
                case "mobile.pair.pending":
                    accepted.set(true)
                    pending.complete(.success(()))
                case "error":
                    fail(pairErrorCode(str(f["code"]), accepted: accepted.get()))
                    ws.cancel(with: .normalClosure, reason: nil)
                    return
                case "mobile.pair.rejected":
                    fail(pairRejectedCode(str(f["reason"])))
                    ws.cancel(with: .normalClosure, reason: nil)
                    return
                case "mobile.pair.approved":
                    if let c = acceptApproval(offer: offer, phoneKey: phoneKey, phoneNonce: phoneNonce, frame: f, now: nowMillis(), e2eKey: e2eKey) {
                        // Too old: nothing is stored and the token is dropped; the user scans again after updating.
                        if approvalFromTooOldDesktop(f) { fail(.desktopTooOld) } else { approved.complete(.success(c)) }
                    } else {
                        fail(.badApproval)
                    }
                    ws.cancel(with: .normalClosure, reason: nil)
                    return
                default:
                    break
                }
                receive()
            }
        }
        ws.resume()
        var proofCode = offer.code
        #if DEBUG
        if LaunchOptions.badProof { proofCode = String(offer.code.reversed()) == offer.code ? "000000" : String(offer.code.reversed()) }
        #endif
        var redeemFields: JSONObject = [
            "type": "mobile.pair.redeem",
            "codeHash": codeHash(offer.code),
            "proof": codeProof(code: proofCode, phoneKey: keys.publicKey, phoneNonce: phoneNonce),
            "desktopId": offer.desktopId,
            "phoneKey": keys.publicKey,
            "phoneNonce": phoneNonce,
            "deviceName": deviceName,
        ]
        if let e2eKey {
            // No encKeySig here: there is no phoneId yet. Proof v2 and approval v3 cover the key; the
            // first hello after pairing registers it signed.
            redeemFields["e2e"] = 1
            redeemFields["encKey"] = e2eKey.encKey
            redeemFields["encKeyAt"] = e2eKey.createdAt
            redeemFields["proof"] = codeProofV2(code: proofCode, phoneKey: keys.publicKey, phoneNonce: phoneNonce, encKey: e2eKey.encKey)
        }
        let redeem = encodeFrame(redeemFields)
        ws.send(.string(redeem)) { if $0 != nil { fail(.network) } }
        receive()
        do {
            try await withTaskCancellationHandler {
                try await pending.value()
            } onCancel: {
                ws.cancel(with: .normalClosure, reason: nil)
                fail(.network)
            }
        } catch {
            ws.cancel(with: .normalClosure, reason: nil)
            throw error
        }
        return PairSession(
            code: e2eKey.map { pairingCodeV2(desktopKey: offer.desktopKey, phoneKey: keys.publicKey, encKey: $0.encKey, desktopNonce: offer.desktopNonce, phoneNonce: phoneNonce) }
                ?? pairingCode(desktopKey: offer.desktopKey, phoneKey: keys.publicKey, desktopNonce: offer.desktopNonce, phoneNonce: phoneNonce),
            wait: { try await approved.value() },
            cancel: {
                ws.cancel(with: .normalClosure, reason: nil)
                fail(.network)
            }
        )
    }

    func connect(_ credential: Credential) {
        queue.async {
            self.credential = credential
            self.attempt = 0
            self.open()
        }
    }

    func disconnect() {
        queue.async {
            self.credential = nil
            self.teardown()
            self.emitter.emit(.state(.offline))
        }
    }

    /// Called when the app returns to the foreground: skip the backoff wait.
    func resume() {
        queue.async {
            if self.credential != nil && !(self.socket != nil && self.socketOpen) {
                self.attempt = 0
                self.open()
            }
        }
    }

    func dispatch(_ request: DispatchRequest, keys: PhoneKeys) {
        queue.async {
            guard let ws = self.socket, self.socketOpen, let c = self.credential else {
                return self.emitter.emit(.dispatch(msgKey: request.msgKey, state: .offline, reason: nil))
            }
            let sentAt = nowMillis()
            let frame: String
            if let encKey = request.encKey {
                // A pinned computer: sealed, or not sent at all (never in the clear).
                do {
                    frame = try sealedDispatchFrame(request, phoneId: c.phoneId, sentAt: sentAt, desktopEncKey: encKey) { keys.sign($0) }
                } catch {
                    return self.emitter.emit(.dispatch(msgKey: request.msgKey, state: .failed, reason: (error as? E2EFailure)?.rawValue))
                }
            } else {
                let sig = keys.sign(dispatchMessage(DispatchFields(
                    msgKey: request.msgKey, phoneId: c.phoneId, deviceId: request.deviceId, workspace: request.workspace,
                    paneName: request.paneName, mode: request.mode, sentAt: sentAt, text: request.text
                )))
                frame = dispatchFrame(request, sentAt: sentAt, sig: sig)
            }
            ws.send(.string(frame)) { _ in }
            self.emitter.emit(.dispatch(msgKey: request.msgKey, state: .pending, reason: nil))
        }
    }

    func answer(_ request: AnswerRequest, keys: PhoneKeys) {
        queue.async {
            guard let ws = self.socket, self.socketOpen, let c = self.credential else {
                return self.emitter.emit(.answer(promptId: request.promptId, state: .offline, reason: nil))
            }
            let sentAt = nowMillis()
            let frame: String
            if let encKey = request.encKey {
                do {
                    frame = try sealedAnswerFrame(request, phoneId: c.phoneId, sentAt: sentAt, desktopEncKey: encKey) { keys.sign($0) }
                } catch {
                    return self.emitter.emit(.answer(promptId: request.promptId, state: .failed, reason: (error as? E2EFailure)?.rawValue))
                }
            } else {
                let sig = keys.sign(answerMessage(AnswerFields(
                    promptId: request.promptId, phoneId: c.phoneId, deviceId: request.deviceId, sentAt: sentAt,
                    answer: request.answer, digest: request.digest
                )))
                frame = answerFrame(request, sentAt: sentAt, sig: sig)
            }
            ws.send(.string(frame)) { _ in }
            self.emitter.emit(.answer(promptId: request.promptId, state: .pending, reason: nil))
        }
    }

    func dispatchStatus(reqId: String, deviceId: String, msgKeys: [String]) {
        queue.async {
            guard let ws = self.socket, self.socketOpen else { return }
            ws.send(.string(dispatchStatusFrame(reqId: reqId, deviceId: deviceId, msgKeys: msgKeys))) { _ in }
        }
    }

    func sendSigned(_ frames: [String]) {
        queue.async {
            guard let ws = self.socket, self.socketOpen else { return }
            for f in frames { ws.send(.string(f)) { _ in } }
        }
    }

    func settings(_ request: SettingsRequest, keys: PhoneKeys?) {
        queue.async {
            guard let ws = self.socket, self.socketOpen, let c = self.credential, keys != nil || !request.signed else {
                return self.emitter.emit(.settingsResult(SettingsResult(reqId: request.reqId, state: "offline")))
            }
            let frame = request.frame(phoneId: c.phoneId, sentAt: nowMillis()) { keys?.sign($0) ?? "" }
            ws.send(.string(frame)) { _ in }
        }
    }

    /// The Navide Cloud token for every `mobile.hello`.
    var accountToken: () -> String? = { nil }
    /// This phone's E2E key for an `e2e=1` pairing; nil when it cannot be read now.
    var e2eKeyForPairing: () -> PhoneE2EKey? = { try? SecureStore().loadOrCreateE2EKey() }
    /// The E2E fields for this pairing's `mobile.hello`; nil (none sent) when a key cannot be read now.
    var e2eHello: (Credential) -> JSONObject? = { phoneE2EHello($0, store: SecureStore()) }
    /// Requests waiting for the frame with their reqId (on `queue`).
    private var waiting: [String: CheckedContinuation<JSONObject, Error>] = [:]

    /// No session is open (not paired, or between connections).
    struct NoSession: Error {}

    /// Sends a frame on the open session and waits up to 15 seconds for the frame with its reqId.
    func request(_ frame: JSONObject) async throws -> JSONObject {
        guard let reqId = str(frame["reqId"]) else { throw CloudError.unreachable }
        return try await withCheckedThrowingContinuation { (done: CheckedContinuation<JSONObject, Error>) in
            queue.async {
                guard let ws = self.socket, self.socketOpen else { return done.resume(throwing: NoSession()) }
                self.waiting[reqId] = done
                ws.send(.string(encodeFrame(frame))) { _ in }
                self.queue.asyncAfter(deadline: .now() + 15) {
                    self.waiting.removeValue(forKey: reqId)?.resume(throwing: CloudError.unreachable)
                }
            }
        }
    }

    // MARK: - Session socket (all on `queue`)

    private func open() {
        guard let c = credential else { return }
        teardown()
        emitter.emit(.state(attempt == 0 ? .connecting : .reconnecting))
        let ws = session.webSocketTask(with: url)
        socket = ws
        socketOpen = false
        ws.resume()
        // Not on a credential of another account: that connection carries no widget sync.
        let hello = helloFrame(phoneId: c.phoneId, token: c.token, locale: appHelloLocale(),
                               accountToken: c.sameAccount == false ? nil : accountToken(), e2e: e2eHello(c))
        ws.send(.string(hello)) { [weak self] error in
            guard let self else { return }
            self.queue.async {
                guard self.socket === ws else { return }
                if error != nil { return self.closed(ws) }
                self.socketOpen = true
                self.lastFrameAt = nowMillis()
                self.startHeartbeat(ws)
            }
        }
        receive(ws)
    }

    private func receive(_ ws: URLSessionWebSocketTask) {
        ws.receive { [weak self] result in
            guard let self else { return }
            self.queue.async {
                guard self.socket === ws else { return }
                switch result {
                case .failure:
                    self.closed(ws)
                case .success(let message):
                    self.lastFrameAt = nowMillis()
                    if case .string(let text) = message, let f = parseFrame(text), let ack = replyAckFrame(for: f) {
                        ws.send(.string(ack)) { _ in }
                    }
                    if case .string(let text) = message, let f = parseFrame(text), let reqId = str(f["reqId"]),
                       let done = self.waiting.removeValue(forKey: reqId) {
                        done.resume(returning: f)
                        return self.receive(ws)
                    }
                    if case .string(let text) = message, let f = parseFrame(text), isWidgetFrame(f) {
                        self.emitter.emit(.widget(text))
                    }
                    if case .string(let text) = message, let f = parseFrame(text), let event = sessionEvent(f) {
                        switch event {
                        case .revoked:
                            // Always this connection's own credential: a deviceId, if sent, is ignored. The
                            // computer is named as this credential's own, telling a removal apart from a 4401.
                            return self.revoked(deviceId: self.credential?.desktops.first?.deviceId)
                        case .state:
                            self.attempt = 0
                            self.emitter.emit(event)
                        default:
                            self.emitter.emit(event)
                        }
                    }
                    self.receive(ws)
                }
            }
        }
    }

    private func closed(_ ws: URLSessionWebSocketTask) {
        if sessionVoided(code: ws.closeCode.rawValue) { revoked() } else { scheduleReconnect() }
    }

    private func startHeartbeat(_ ws: URLSessionWebSocketTask) {
        let timer = DispatchSource.makeTimerSource(queue: queue)
        timer.schedule(deadline: .now() + .milliseconds(Int(heartbeatMs)), repeating: .milliseconds(Int(heartbeatMs)))
        timer.setEventHandler { [weak self] in
            guard let self, self.socket === ws else { return }
            if nowMillis() - self.lastFrameAt > staleMs {
                self.scheduleReconnect()
            } else {
                ws.send(.string("{\"type\":\"ping\"}")) { _ in }
            }
        }
        heartbeat = timer
        timer.resume()
    }

    /// This credential ended: by a 4401 close or a hello refused (no computer named), or by its own
    /// computer removing the phone (named).
    private func revoked(deviceId: String? = nil) {
        credential = nil
        teardown()
        emitter.emit(.revoked(deviceId: deviceId))
    }

    private func scheduleReconnect() {
        teardown()
        guard credential != nil else { return }
        emitter.emit(.state(.reconnecting))
        let delay = reconnectDelay(attempt: attempt)
        attempt += 1
        let work = DispatchWorkItem { [weak self] in self?.open() }
        retry = work
        queue.asyncAfter(deadline: .now() + .milliseconds(Int(delay)), execute: work)
    }

    private func teardown() {
        retry?.cancel()
        heartbeat?.cancel()
        retry = nil
        heartbeat = nil
        let ws = socket
        socket = nil
        socketOpen = false
        for done in waiting.values { done.resume(throwing: CloudError.unreachable) }
        waiting = [:]
        ws?.cancel(with: .normalClosure, reason: nil)
    }
}

/// The E2E key signed with the phone key for the computer of this pairing. Nil when either key
/// cannot be read now (a locked phone): the hello goes without, and the computer keeps what it pinned.
/// Only a credential of exactly one computer registers (the signature names that computer).
func phoneE2EHello(_ c: Credential, store: SecureStore) -> JSONObject? {
    guard c.desktops.count == 1, let deviceId = c.desktops.first?.deviceId, let key = try? store.loadOrCreateE2EKey(),
          let keys = try? store.loadOrCreateKeys() else { return nil }
    return e2eHelloFields(key: key, deviceId: deviceId, phoneId: c.phoneId) { keys.sign($0) }
}

/// Whether a closed session means the credential is void: only 4401. Any other close, whatever its
/// code or reason (1000 "unpaired" included, which a lost network or a relay restart can look like),
/// is a lost connection: it reconnects, and unpair notices not yet accepted are sent again.
func sessionVoided(code: Int) -> Bool { code == closeRevoked }

/// A value guarded by a lock, for flags touched from socket callbacks.
final class Locked<T>: @unchecked Sendable {
    private var value: T
    private let lock = NSLock()
    init(_ value: T) { self.value = value }
    func get() -> T { lock.lock(); defer { lock.unlock() }; return value }
    func set(_ v: T) { lock.lock(); value = v; lock.unlock() }
}
