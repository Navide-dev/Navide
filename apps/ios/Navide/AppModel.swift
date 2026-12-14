import Foundation
import Observation
import UIKit

private let maxEvents = 100
private let maxSent = 50

/// Text the phone sent to a pane, with what became of it.
struct SentMessage: Equatable {
    let msgKey: String
    let paneKey: String
    let text: String
    let mode: DispatchMode
    var state: DispatchState
    var reason: String?
    let at: Int64
}

struct AnswerStatus: Equatable {
    let state: AnswerState
    var reason: String?
}

enum Phase { case loading, unpaired, paired }

/// App-wide state: the credential, the live roster and in-app notifications.
@MainActor
@Observable
final class AppModel {
    let transport: Transport
    var demo: MockTransport? { transport as? MockTransport }
    let statusLabels = StatusLabels()
    @ObservationIgnored private let store: SecureStore
    @ObservationIgnored private let widgets: WidgetSync

    private(set) var phase: Phase = .loading
    private(set) var credential: Credential?
    private(set) var connection: ConnectionState = .offline
    private(set) var roster: [DesktopRoster] = []
    private(set) var events: [PaneEvent] = []
    private(set) var latest: PaneEvent?
    private(set) var revoked = false
    private(set) var sent: [SentMessage] = []
    private(set) var prompts: [Prompt] = []
    /// What became of each answer this phone sent, by promptId.
    private(set) var answers: [String: AnswerStatus] = [:]
    private(set) var replies: [PaneReply] = []

    @ObservationIgnored private var previous: [DesktopRoster]?
    @ObservationIgnored private var unsubscribe: (() -> Void)?

    init(transport: Transport = createTransport(), store: SecureStore = SecureStore(), widgets: WidgetSync = WidgetSync()) {
        self.transport = transport
        self.store = store
        self.widgets = widgets
        unsubscribe = transport.subscribe { [weak self] event in
            MainActor.assumeIsolated { self?.handle(event) }
        }
        if let c = store.loadCredential() {
            credential = c
            phase = .paired
            transport.connect(c)
        } else {
            phase = .unpaired
            widgets.update(.unpaired)
        }
    }

    func handle(_ event: TransportEvent) {
        switch event {
        case .state(let state):
            connection = state
            if state != .online {
                // A fresh connection starts a fresh baseline, so a reconnect never
                // replays changes that happened while the phone was away.
                previous = nil
                // Open prompts are sent again once the connection is ready.
                prompts = []
            }
        case .roster(let desktops):
            let fresh = diffRosters(previous, desktops)
            previous = desktops
            roster = desktops
            widgets.update(widgetSnapshot(roster: desktops, paired: credential != nil))
            if !fresh.isEmpty {
                events = Array((fresh.reversed() + events).prefix(maxEvents))
                latest = fresh.first
            }
        case .dispatch(let msgKey, let state, let reason):
            sent = sent.map { m in
                guard m.msgKey == msgKey else { return m }
                var m = m
                m.state = state
                m.reason = reason
                return m
            }
        case .promptOpened(let prompt):
            prompts = prompts.filter { $0.promptId != prompt.promptId } + [prompt]
        case .promptCleared(let deviceId, let promptId):
            prompts = prompts.filter { !($0.promptId == promptId && $0.deviceId == deviceId) }
        case .answer(let promptId, let state, let reason):
            answers[promptId] = AnswerStatus(state: state, reason: reason)
        case .reply(let reply):
            replies = addReply(replies, reply)
        case .revoked:
            revoked = true
            unpair()
        }
    }

    /// Read from the Keychain for each use and not kept: the transport signs
    /// and drops it, and the seed is zeroed when the object is released.
    /// Throws KeyUnavailable when the Keychain cannot be read now (e.g. locked);
    /// nothing is signed then and the stored key is left as it is.
    private func phoneKeys() throws -> PhoneKeys { try store.loadOrCreateKeys() }

    func startPairing(_ offer: PairOffer) async throws -> PairSession {
        let keys: PhoneKeys
        do { keys = try phoneKeys() } catch { throw PairErrorCode.keyUnavailable }
        return try await transport.pair(offer: offer, keys: keys, deviceName: UIDevice.current.name)
    }

    func paired(_ c: Credential) {
        store.saveCredential(c)
        revoked = false
        credential = c
        phase = .paired
        transport.connect(c)
    }

    func unpair() {
        transport.disconnect()
        store.clearCredential()
        previous = nil
        credential = nil
        roster = []
        events = []
        latest = nil
        sent = []
        prompts = []
        answers = [:]
        replies = []
        phase = .unpaired
        widgets.update(.unpaired)
    }

    func resume() { transport.resume() }

    func dismissLatest() { latest = nil }

    func send(deviceId: String, pane: PaneSummary, text: String, mode: DispatchMode) {
        let msgKey = newNonce()
        sent = Array(([SentMessage(msgKey: msgKey, paneKey: paneKey(deviceId, pane), text: text, mode: mode, state: .pending, at: nowMillis())] + sent).prefix(maxSent))
        guard let keys = try? phoneKeys() else {
            handle(.dispatch(msgKey: msgKey, state: .failed, reason: keyUnavailableReason))
            return
        }
        transport.dispatch(
            DispatchRequest(msgKey: msgKey, deviceId: deviceId, workspace: pane.workspace, paneName: pane.name, text: text, mode: mode),
            keys: keys
        )
    }

    func answer(_ prompt: Prompt, _ choice: AnswerChoice) {
        guard let keys = try? phoneKeys() else {
            answers[prompt.promptId] = AnswerStatus(state: .failed, reason: keyUnavailableReason)
            return
        }
        transport.answer(AnswerRequest(deviceId: prompt.deviceId, promptId: prompt.promptId, answer: choice, digest: prompt.digest), keys: keys)
    }
}
