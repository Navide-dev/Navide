import Foundation
import Observation
import UIKit
import WidgetKit

private let maxEvents = 100
private let maxSent = 100

/// Text the phone sent to a pane, with what became of it.
struct SentMessage: Equatable, Codable {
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
    @ObservationIgnored private let conversationStore: ConversationStore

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
    /// Each computer's settings, by deviceId, once asked for.
    /// The phone key could not be read to sign the unpair notices (the phone is locked).
    private(set) var unpairFailed = false
    private let makeTransport: () -> Transport
    /// One connection per old credential still to send its unpair notices, by phoneId.
    private var unpairSenders: [String: (transport: Transport, unsubscribe: () -> Void)] = [:]
    /// How long after the relay answers "unavailable" a notice is sent again.
    var unpairRetrySeconds: Double = 30
    private(set) var settings: [String: SettingsCatalog] = [:]
    /// Computers whose settings failed verification with nothing verified to show.
    private(set) var unconfirmedSettings: Set<String> = []
    /// This phone's own settings reads: an answer to one is taken even with an older rev.
    private var settingsReads: Set<String> = []
    /// The highest rev taken from each computer: a change at or below it is old or replayed.
    private var takenRevs: [String: Int64] = [:]
    /// share.create requests waiting for their link: the one-time key, by the action's reqId.
    private var shareKeys: [String: (key: ShareReplyKey, deviceId: String)] = [:]
    /// A share request that needed a card: the card's id to the action's reqId.
    private var shareCards: [String: String] = [:]
    /// Links made from this phone, opened, by the create action's setting key. Memory only.
    private(set) var shareLinks: [String: String] = [:]
    /// The last result for a setting, an action or a card, by settingKey / confirmId.
    private(set) var settingResults: [String: SettingsResult] = [:]
    /// Changes waiting for the user's decision.
    private(set) var confirms: [ConfirmCard] = []

    @ObservationIgnored private var previous: [DesktopRoster]?
    /// Which setting, action or card each request in flight is about.
    @ObservationIgnored private var requestKeys: [String: String] = [:]
    /// Messages that were still sending when the app last closed, until the computer says what became of them.
    @ObservationIgnored private var restoredSending = Set<String>()
    /// Which messages each status question asked about.
    @ObservationIgnored private var statusQueries: [String: [String]] = [:]
    @ObservationIgnored private var unsubscribe: (() -> Void)?
    /// The agent widget sync over this connection, while paired.
    @ObservationIgnored private(set) var widgetLink: AgentWidgetLink?
    /// What the Agent widgets page shows above the list, kept in step with the widget sync.
    var widgetStatus: AgentWidgetSyncStatus = .signedOut
    var widgetQuota: AgentWidgetQuota?
    @ObservationIgnored private var widgetTimer: Timer?
    /// Whether the phone is signed in to Navide Cloud; set by the app.
    @ObservationIgnored var cloudSignedIn: () -> Bool = { false }

    init(transport: Transport = createTransport(), store: SecureStore = SecureStore(), widgets: WidgetSync = WidgetSync(),
         conversation: ConversationStore = ConversationStore(), makeTransport: @escaping () -> Transport = createTransport) {
        self.transport = transport
        self.makeTransport = makeTransport
        self.store = store
        self.widgets = widgets
        self.conversationStore = conversation
        unsubscribe = transport.subscribe { [weak self] event in
            MainActor.assumeIsolated { self?.handle(event) }
        }
        if let c = store.loadCredential() {
            credential = c
            let saved = conversation.load()
            sent = saved.sent
            replies = saved.replies
            restoredSending = Set(saved.sent.filter { $0.state == .pending }.map(\.msgKey))
            phase = .paired
            startWidgetLink(c)
            transport.connect(c)
        } else {
            phase = .unpaired
            widgets.update(.unpaired)
        }
        for pending in store.loadPendingUnpairs() { sendUnpair(pending) }
    }

    func handle(_ event: TransportEvent) {
        switch event {
        case .state(let state):
            connection = state
            if state != .online {
                widgetLink?.disconnected()
                // A fresh connection starts a fresh baseline, so a reconnect never
                // replays changes that happened while the phone was away.
                previous = nil
                // Open prompts and cards are sent again once the connection is ready.
                prompts = []
                confirms = []
            } else {
                // A reconnect reads the settings again (changes may have been missed).
                for deviceId in settings.keys { loadSettings(deviceId) }
                askAboutRestoredSending()
            }
        case .roster(let desktops):
            let fresh = diffRosters(previous, desktops)
            previous = desktops
            roster = desktops
            widgets.update(widgetSnapshot(roster: desktops, paired: credential != nil))
            if !fresh.isEmpty {
                events = Array((fresh.reversed() + events).prefix(maxEvents))
                // The banner, sound and vibration only for the kinds the user keeps on.
                if let shown = fresh.first(where: { $0.kind.notifyKind.enabled }) {
                    latest = shown
                    Feedback.play()
                }
            }
        case .dispatch(let msgKey, let state, let reason):
            sent = sent.map { m in
                guard m.msgKey == msgKey else { return m }
                var m = m
                m.state = state
                m.reason = reason
                return m
            }
            saveConversation()
        case .promptOpened(let prompt):
            prompts = prompts.filter { $0.promptId != prompt.promptId } + [prompt]
        case .promptCleared(let deviceId, let promptId):
            prompts = prompts.filter { !($0.promptId == promptId && $0.deviceId == deviceId) }
        case .answer(let promptId, let state, let reason):
            answers[promptId] = AnswerStatus(state: state, reason: reason)
        case .reply(let reply):
            let isNew = !replies.contains { $0.replyId == reply.replyId }
            replies = addReply(replies, reply)
            saveConversation()
            if isNew && ReplyReader.enabled { ReplyReader.shared.speak(reply.text) }
        case .settingsView(let view):
            // Only the key pinned at pairing, never one sent later.
            let key = credential?.desktops.first { $0.deviceId == view.deviceId }?.signingKey
            guard let key, let phoneId = credential?.phoneId, let opened = view.open(key: key, phoneId: phoneId) else {
                if settings[view.deviceId] == nil { unconfirmedSettings.insert(view.deviceId) }
                return
            }
            unconfirmedSettings.remove(view.deviceId)
            handle(opened)
        case .settingsCatalog(let catalog, let reqId):
            // The catalog is never pushed unasked: only an answer to this phone's own read
            // (a fresh reqId) is taken, so an old signed catalog cannot be replayed.
            guard settingsReads.remove(reqId) != nil else { return }
            settings[catalog.deviceId] = catalog
            takenRevs[catalog.deviceId] = max(takenRevs[catalog.deviceId] ?? .min, catalog.rev)
        case .settingsChanged(let deviceId, let rev, let items, let reread, let reqId):
            guard let current = settings[deviceId] else { return }
            if reread {
                // Values answer a read of this phone's own; anything else may be a replay.
                guard settingsReads.remove(reqId) != nil else { return }
            } else {
                // A change at or below a rev already taken is old or replayed.
                guard rev > (takenRevs[deviceId] ?? .min) else { return }
            }
            takenRevs[deviceId] = max(takenRevs[deviceId] ?? .min, rev)
            settings[deviceId] = current.applying(items, rev: rev)
        case .widget(let text):
            if let f = parseFrame(text) {
                widgetLink?.receive(f)
                widgetStateChanged()
            }
        case .dispatchStatuses(let reqId, let items):
            statusQueries[reqId] = nil
            for item in items {
                restoredSending.remove(item.msgKey)
                handle(.dispatch(msgKey: item.msgKey, state: item.state, reason: item.reason))
            }
        case .settingsResult(let result) where statusQueries[result.reqId] != nil:
            // An error to a status question: an offline computer leaves them unsure.
            let keys = statusQueries.removeValue(forKey: result.reqId) ?? []
            guard result.reason == "desktop_offline" else { return }
            for key in keys where restoredSending.remove(key) != nil {
                handle(.dispatch(msgKey: key, state: .unsure, reason: nil))
            }
        case .settingsResult(let result):
            guard let key = requestKeys[result.reqId] else { return }
            if !["pending"].contains(result.state) { requestKeys[result.reqId] = nil }
            settingResults[key] = result
            takeShareResult(result, key: key)
        case .confirmOpened(let card):
            // Sent again on every reconnect under the same id: the card is replaced where it is.
            if let i = confirms.firstIndex(where: { $0.confirmId == card.confirmId }) { confirms[i] = card } else { confirms.append(card) }
        case .confirmCleared(_, let confirmId, let outcome):
            dropConfirm(confirmId, outcome: outcome)
        case .revoked:
            revoked = true
            unpair()
        case .unpairAccepted:
            break // Only on the unpair sender's own connection.
        }
    }

    /// Asks each computer about the messages still shown as sending since before the restart.
    private func askAboutRestoredSending() {
        let waiting = sent.filter { restoredSending.contains($0.msgKey) && $0.state == .pending }
        let byDevice = Dictionary(grouping: waiting) { String($0.paneKey.split(separator: "\u{0}", omittingEmptySubsequences: false).first ?? "") }
        for (deviceId, messages) in byDevice {
            let keys = messages.map(\.msgKey)
            for start in stride(from: 0, to: keys.count, by: maxStatusKeys) {
                let chunk = Array(keys[start..<min(start + maxStatusKeys, keys.count)])
                let reqId = newNonce()
                statusQueries[reqId] = chunk
                transport.dispatchStatus(reqId: reqId, deviceId: deviceId, msgKeys: chunk)
            }
        }
    }

    private func saveConversation() { conversationStore.save(.init(sent: sent, replies: replies)) }

    // MARK: - Pairing links

    /// A widget link waiting for the tabs to open it.
    var openLink: URL?

    /// A pairing offer opened as a navide://pair link, waiting for the pairing screen.
    private(set) var linkedOffer: PairOffer?

    /// The same offer a scan would give; ignored once paired or when it is not an offer.
    func offerLink(_ url: URL) {
        guard phase != .paired, let offer = parseOffer(url.absoluteString) else { return }
        linkedOffer = offer
    }

    func takeLinkedOffer() -> PairOffer? {
        defer { linkedOffer = nil }
        return linkedOffer
    }

    // MARK: - Settings

    /// Computers in the roster whose Navide is too old for this app; none before the first roster.
    var tooOld: Set<String> { Set(roster.filter(\.needsUpdate).map(\.deviceId)) }

    func loadSettings(_ deviceId: String) {
        let reqId = newNonce()
        settingsReads.insert(reqId)
        transport.settings(.list(reqId: reqId, deviceId: deviceId), keys: nil)
    }

    private func sendSigned(_ request: SettingsRequest, key: String) {
        requestKeys[request.reqId] = key
        settingResults[key] = SettingsResult(reqId: request.reqId, state: "pending")
        // A computer whose Navide is too old has no code for these: fail at once rather than wait.
        if tooOld.contains(request.deviceId) {
            return handle(.settingsResult(SettingsResult(reqId: request.reqId, state: "failed", reason: desktopTooOldReason)))
        }
        guard let keys = try? phoneKeys() else {
            return handle(.settingsResult(SettingsResult(reqId: request.reqId, state: "failed", reason: keyUnavailableReason)))
        }
        transport.settings(request, keys: keys)
    }

    func setSetting(_ deviceId: String, id: String, rowId: String = "", value: SettingValue) {
        sendSigned(.set(reqId: newNonce(), deviceId: deviceId, id: id, rowId: rowId, value: value), key: settingKey(deviceId, id, rowId))
    }

    func runAction(_ deviceId: String, actionId: String, rowId: String = "") {
        sendSigned(.action(reqId: newNonce(), deviceId: deviceId, actionId: actionId, rowId: rowId), key: settingKey(deviceId, actionId, rowId))
    }

    /// Asks the computer for a share link to `target`; it comes back sealed to a key made for this request.
    func createShareLink(_ deviceId: String, target: String) {
        let reqId = newNonce(), key = ShareReplyKey()
        shareKeys[reqId] = (key, deviceId)
        shareLinks[settingKey(deviceId, shareCreateAction)] = nil
        sendSigned(.action(reqId: reqId, deviceId: deviceId, actionId: shareCreateAction, rowId: "",
                           argsJson: shareArgsJson(target: target, replyKey: key.publicKey)),
                   key: settingKey(deviceId, shareCreateAction))
    }

    /// A result for a share request: open the link, or let the key go once nothing more can come.
    private func takeShareResult(_ result: SettingsResult, key: String) {
        // A card answer names the card; the link is sealed for the action's reqId.
        let reqId = shareKeys[result.reqId] != nil ? result.reqId : shareCards[key]
        guard let reqId, let pending = shareKeys[reqId] else { return }
        if result.state == "needs_confirm", let confirmId = result.confirmId {
            shareCards[confirmId] = reqId
            return
        }
        if result.state == "pending" { return }
        // The create row shows how its request ended, card or not.
        settingResults[settingKey(pending.deviceId, shareCreateAction)] = result
        shareKeys[reqId] = nil
        shareCards = shareCards.filter { $0.value != reqId }
        // A link only comes with a made link: done at once, or approved on a card.
        if ["done", "approved"].contains(result.state), let sealed = result.sealed, let phoneId = credential?.phoneId,
           let signingKey = credential?.desktops.first(where: { $0.deviceId == pending.deviceId })?.signingKey,
           let url = pending.key.open(sealed, reqId: reqId, phoneId: phoneId, deviceId: pending.deviceId, signingKey: signingKey) {
            shareLinks[settingKey(pending.deviceId, shareCreateAction)] = url
        }
    }

    /// Cards still waiting for an answer at `now`: the count on the Settings tab.
    func waitingConfirms(now: Int64 = nowMillis()) -> Int { confirms.filter { $0.expiresAt > now }.count }

    /// Cards past their time are gone, the row they came from saying so.
    func expireConfirms(now: Int64 = nowMillis()) {
        for card in confirms where card.expiresAt <= now { dropConfirm(card.confirmId, outcome: "expired") }
    }

    private func dropConfirm(_ confirmId: String, outcome: String) {
        confirms.removeAll { $0.confirmId == confirmId }
        settingResults[confirmId] = nil
        // Rejected or expired: the row that asked says nothing changed.
        if outcome == "rejected" || outcome == "expired",
           let (key, r) = settingResults.first(where: { $0.value.confirmId == confirmId && $0.value.state == "needs_confirm" }) {
            settingResults[key] = SettingsResult(reqId: r.reqId, state: outcome)
        }
        // A share card that ends without approval: its key is no longer needed.
        if outcome != "approved", let reqId = shareCards.removeValue(forKey: confirmId) { shareKeys[reqId] = nil }
    }

    /// `selected`: the items to carry out when approving only some of a selectable
    /// card; every item when nil or when it names them all.
    func answerConfirm(_ card: ConfirmCard, _ decision: ConfirmDecision, selected: [String]? = nil) {
        var chosen: [String]?
        if let selected {
            guard decision == .approve, card.allows(selected) else { return }
            chosen = card.selection(selected)
        }
        sendSigned(.confirm(reqId: newNonce(), card: card, decision: decision, selected: chosen), key: card.confirmId)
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
        startWidgetLink(c)
        transport.connect(c)
    }

    /// The user unpairs this phone: every paired computer is told (signed by this phone's key),
    /// and the phone's data is cleared at once, online or not. Until the relay holds each notice
    /// the phone keeps only the old credential and the signed frames, and sends them when it can.
    func unpairFromPhone() {
        guard let c = credential else { return unpair() }
        // The notices are signed when sent; checked here so a locked phone clears nothing yet.
        guard (try? phoneKeys()) != nil else {
            unpairFailed = true
            return
        }
        unpairFailed = false
        let pending = PendingUnpair(credential: c)
        store.savePendingUnpairs(store.loadPendingUnpairs().filter { $0.credential.phoneId != c.phoneId } + [pending])
        unpair()
        sendUnpair(pending)
    }

    /// Opens a connection of its own with the old credential (a new pairing may use the main one)
    /// and sends the notices each time it is ready, until the relay has accepted them all.
    private func sendUnpair(_ pending: PendingUnpair) {
        let phoneId = pending.credential.phoneId
        stopUnpairSender(phoneId)
        var left = pending
        var online = false
        let sender = makeTransport()
        // Signed now, with the time it is sent.
        func send(_ notices: [UnpairNotice]) {
            guard !notices.isEmpty, let keys = try? phoneKeys() else { return }
            sender.sendSigned(notices.map { unpairFrame($0, phoneId: phoneId, keys: keys) })
        }
        let unsubscribe = sender.subscribe { [weak self] event in
            MainActor.assumeIsolated {
                guard let self, self.unpairSenders[phoneId]?.transport === sender else { return }
                switch event {
                case .state(.online):
                    online = true
                    send(left.notices)
                case .state:
                    online = false
                case .settingsResult(let r) where r.reason == "unavailable" && left.notices.contains(where: { $0.reqId == r.reqId }):
                    // The relay could not store it; the session stays: send that one again shortly.
                    Task { @MainActor [weak self] in
                        try? await Task.sleep(for: .seconds(self?.unpairRetrySeconds ?? 30))
                        guard let self, self.unpairSenders[phoneId]?.transport === sender, online else { return }
                        send(left.notices.filter { $0.reqId == r.reqId })
                    }
                case .unpairAccepted(let reqId, let deviceId):
                    // Held by the relay: only this notice, matched on both.
                    left.notices.removeAll { $0.reqId == reqId && $0.deviceId == deviceId }
                    self.keepPendingUnpair(left)
                    if left.notices.isEmpty { self.stopUnpairSender(phoneId) }
                case .revoked:
                    // 4401 to this credential's hello: the relay has voided it, nothing left to send with it.
                    left.notices = []
                    self.keepPendingUnpair(left)
                    self.stopUnpairSender(phoneId)
                default:
                    break
                }
            }
        }
        unpairSenders[phoneId] = (sender, unsubscribe)
        sender.connect(pending.credential)
    }

    private func keepPendingUnpair(_ pending: PendingUnpair) {
        store.savePendingUnpairs(store.loadPendingUnpairs().map { $0.credential.phoneId == pending.credential.phoneId ? pending : $0 })
    }

    private func stopUnpairSender(_ phoneId: String) {
        guard let s = unpairSenders.removeValue(forKey: phoneId) else { return }
        s.unsubscribe()
        s.transport.disconnect()
    }

    /// Signed in to or out of Navide Cloud: connect again so `mobile.hello` carries it.
    func cloudSignInChanged() {
        widgetStateChanged()
        guard let c = credential else { return }
        transport.disconnect()
        transport.connect(c)
    }

    func widgetStateChanged() {
        #if DEBUG
        if LaunchOptions.widgetStatusOverride { return }
        #endif
        widgetStatus = widgetLink?.status ?? .signedOut
        widgetQuota = widgetLink?.sync.quota
    }

    private func startWidgetLink(_ c: Credential) {
        let keys = try? phoneKeys(), store = store
        let sync = AgentWidgetSync(phoneId: c.phoneId, desktops: { [weak self] in self?.credential?.desktops ?? [] },
                                   sign: { keys?.sign($0) ?? "" }, exchangeKey: store.loadOrCreateWidgetExchangeKey(),
                                   loadKey: { store.loadWidgetKey() }, saveKey: { store.saveWidgetKey($0) })
        sync.changed = { [weak self] in
            WidgetCenter.shared.reloadTimelines(ofKind: AgentWidgetStore.widgetKind)
            self?.widgetStateChanged()
        }
        widgetLink = AgentWidgetLink(sync: sync, signedIn: { [weak self] in self?.cloudSignedIn() ?? false }) { [weak self] f in
            self?.transport.sendSigned([encodeFrame(f)])
        }
        widgetTimer?.invalidate()
        widgetTimer = Timer.scheduledTimer(withTimeInterval: 60, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated { self?.widgetLink?.tick() }
        }
    }

    func unpair() {
        widgetTimer?.invalidate()
        widgetTimer = nil
        widgetLink = nil
        transport.disconnect()
        store.clearCredential()
        // A phone that pairs again comes back with a new widget key-exchange key.
        store.clearWidgetExchangeKey()
        previous = nil
        credential = nil
        roster = []
        events = []
        latest = nil
        sent = []
        prompts = []
        answers = [:]
        replies = []
        conversationStore.clear()
        settings = [:]
        unconfirmedSettings = []
        takenRevs = [:]
        shareKeys = [:]
        shareCards = [:]
        shareLinks = [:]
        settingResults = [:]
        confirms = []
        requestKeys = [:]
        phase = .unpaired
        widgets.update(.unpaired)
    }

    func resume() { transport.resume() }

    func dismissLatest() { latest = nil }

    func send(deviceId: String, pane: PaneSummary, text: String, mode: DispatchMode) {
        let msgKey = newNonce()
        sent = Array(([SentMessage(msgKey: msgKey, paneKey: paneKey(deviceId, pane), text: text, mode: mode, state: .pending, at: nowMillis())] + sent).prefix(maxSent))
        saveConversation()
        if tooOld.contains(deviceId) {
            handle(.dispatch(msgKey: msgKey, state: .failed, reason: desktopTooOldReason))
            return
        }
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
        if tooOld.contains(prompt.deviceId) {
            answers[prompt.promptId] = AnswerStatus(state: .failed, reason: desktopTooOldReason)
            return
        }
        guard let keys = try? phoneKeys() else {
            answers[prompt.promptId] = AnswerStatus(state: .failed, reason: keyUnavailableReason)
            return
        }
        transport.answer(AnswerRequest(deviceId: prompt.deviceId, promptId: prompt.promptId, answer: choice, digest: prompt.digest), keys: keys)
    }
}

/// Where a setting's (or an action's) last result is kept.
func settingKey(_ deviceId: String, _ id: String, _ rowId: String = "") -> String { "\(deviceId)\u{0}\(id)\u{0}\(rowId)" }
