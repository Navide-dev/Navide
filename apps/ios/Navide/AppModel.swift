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

/// App-wide state: the pairings, the live roster and in-app notifications.
/// One connection per pairing (each computer gives the phone its own credential). `transport`
/// is the one that carries the Navide Cloud sign-in and the agent widget sync; it connects
/// with the pairing chosen for that (`widgetPhoneId`), the others each with a connection of their own.
@MainActor
@Observable
final class AppModel {
    let transport: Transport
    var demo: MockTransport? { transport as? MockTransport }
    let statusLabels = StatusLabels()
    @ObservationIgnored private let store: SecureStore
    @ObservationIgnored private let widgets: WidgetSync
    @ObservationIgnored private let widgetStore: AgentWidgetStore
    @ObservationIgnored private let conversationStore: ConversationStore
    @ObservationIgnored private let replySeen: ReplySeenStore

    private(set) var phase: Phase = .loading
    /// Pinned computers whose roster offered an E2E key that does not match the pin: their row says so
    /// until they are paired again (or offer the pinned key again). The pin itself is kept.
    private(set) var e2eKeyChanged = Set<String>()
    /// This phone's pairing data could be read but not used, so it was set aside and made again: the
    /// user is asked to pair again (until they do).
    private(set) var pairingRebuilt = false
    /// Every pairing, in the order made.
    private(set) var pairings: [Credential] = []
    /// The first pairing.
    var credential: Credential? { pairings.first }
    /// Every paired computer, in the order paired.
    var desktops: [PairedDesktop] { pairings.flatMap(\.desktops) }
    /// The pairing whose connection is `transport`: the one that carries the sign-in and the widget sync.
    private(set) var widgetPhoneId: String?
    /// Each pairing's connection state, by phoneId.
    private(set) var linkStates: [String: ConnectionState] = [:]
    /// Online when any connection is; otherwise the first pairing's state.
    var connection: ConnectionState {
        if pairings.contains(where: { linkStates[$0.phoneId] == .online }) { return .online }
        return pairings.first.flatMap { linkStates[$0.phoneId] } ?? .offline
    }
    /// Whether the connection to this computer is up.
    func isOnline(_ deviceId: String) -> Bool {
        pairing(of: deviceId).map { linkStates[$0.phoneId] == .online } ?? false
    }
    private(set) var roster: [DesktopRoster] = []
    private(set) var events: [PaneEvent] = []
    private(set) var latest: PaneEvent?
    private(set) var revoked = false
    /// Computers that removed this phone while others stay paired, one notice each; memory only.
    private(set) var revokedComputers: [String] = []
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

    /// Each connection's last roster and its baseline for notifications, by phoneId.
    @ObservationIgnored private var rosters: [String: [DesktopRoster]] = [:]
    @ObservationIgnored private var previous: [String: [DesktopRoster]] = [:]
    /// The connections of the pairings other than `widgetPhoneId`'s, by phoneId.
    @ObservationIgnored private var links: [String: (transport: Transport, unsubscribe: () -> Void)] = [:]
    /// Which setting, action or card each request in flight is about.
    @ObservationIgnored private var requestKeys: [String: String] = [:]
    /// Messages that were still sending when the app last closed, until the computer says what became of them.
    @ObservationIgnored private var restoredSending = Set<String>()
    /// Which messages each status question asked about.
    @ObservationIgnored private var statusQueries: [String: [String]] = [:]
    /// Messages and answers already sent again after an e2e_stale_key (at most once each: the relay can forge it).
    @ObservationIgnored private var staleResent = Set<String>()
    /// The encKey each message this session was sealed to, by msgKey.
    @ObservationIgnored private var dispatchEncKeys: [String: String] = [:]
    /// How long a sent message or answer waits for its result before it shows as uncertain (the
    /// computer restarted, or dropped what it no longer knows). A result that comes later still counts.
    @ObservationIgnored var resultTimeoutSeconds: Double = 60
    /// The latest send of each answer (by promptId) and message (by msgKey), so only its own timeout can end it.
    @ObservationIgnored private var answerAttempts: [String: UUID] = [:]
    @ObservationIgnored private var dispatchAttempts: [String: UUID] = [:]
    /// The answers sent this session, by promptId, to send one again after an e2e_stale_key.
    @ObservationIgnored private var answerRequests: [String: AnswerRequest] = [:]
    /// Whether each computer's latest roster carried its E2E key, by deviceId (absent: no roster yet).
    @ObservationIgnored private var rosterHasE2E: [String: Bool] = [:]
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
         conversation: ConversationStore = ConversationStore(), makeTransport: @escaping () -> Transport = createTransport,
         widgetStore: AgentWidgetStore = AgentWidgetStore(), replySeen: ReplySeenStore = ReplySeenStore()) {
        self.replySeen = replySeen
        self.transport = transport
        self.widgetStore = widgetStore
        self.makeTransport = makeTransport
        self.store = store
        self.widgets = widgets
        self.conversationStore = conversation
        unsubscribe = transport.subscribe { [weak self] event in
            MainActor.assumeIsolated {
                guard let self else { return }
                self.handle(event, from: self.widgetPhoneId)
            }
        }
        loadPairings()
        for pending in store.loadPendingUnpairs() { sendUnpair(pending) }
    }

    /// Reads the pairings; a Keychain that cannot be read now (locked) leaves the app loading,
    /// and it is read again when the app comes back to the foreground.
    private func loadPairings() {
        defer { notePairingRebuilt() }
        switch store.loadPairings() {
        case .found(let all):
            pairings = all
            let saved = conversationStore.load()
            sent = saved.sent
            replies = saved.replies
            restoredSending = Set(saved.sent.filter { $0.state == .pending }.map(\.msgKey))
            phase = .paired
            arrangeLinks()
        case .none:
            phase = .unpaired
            widgets.update(.unpaired)
        case .failed:
            phase = .loading
        }
    }

    /// Picks up a rebuild of the pairing data (it can happen wherever the E2E key is read).
    private func notePairingRebuilt() { pairingRebuilt = store.pairingRebuilt() }

    /// The pairing that holds this computer.
    private func pairing(of deviceId: String) -> Credential? {
        pairings.first { $0.desktops.contains { $0.deviceId == deviceId } }
    }

    /// The connection to this computer; the main one for a computer not paired (it answers offline).
    private func link(for deviceId: String) -> Transport {
        guard let c = pairing(of: deviceId), c.phoneId != widgetPhoneId, let l = links[c.phoneId] else { return transport }
        return l.transport
    }

    private func deviceIds(of phoneId: String) -> Set<String> {
        Set(pairings.first { $0.phoneId == phoneId }?.desktops.map(\.deviceId) ?? [])
    }

    /// Every connection's roster, in pairing order, each computer once.
    private func mergedRoster() -> [DesktopRoster] {
        var seen = Set<String>()
        return pairings.flatMap { rosters[$0.phoneId] ?? [] }.filter { seen.insert($0.deviceId).inserted }
    }

    /// `from`: the pairing whose connection sent it; nil means the main connection's.
    func handle(_ event: TransportEvent, from phoneId: String? = nil) {
        let from = phoneId ?? widgetPhoneId
        switch event {
        case .state(let state):
            guard let from else { return }
            linkStates[from] = state
            let mine = deviceIds(of: from)
            if state != .online {
                if from == widgetPhoneId { widgetLink?.disconnected() }
                // A fresh connection starts a fresh baseline, so a reconnect never
                // replays changes that happened while the phone was away.
                previous[from] = nil
                // Open prompts and cards are sent again once the connection is ready.
                prompts.removeAll { mine.contains($0.deviceId) }
                confirms.removeAll { mine.contains($0.deviceId) }
            } else {
                // A reconnect reads the settings again (changes may have been missed).
                for deviceId in settings.keys where mine.contains(deviceId) { loadSettings(deviceId) }
                // The main connection also asks for computers no longer paired (they answer offline).
                askAboutRestoredSending(mine, unpaired: from == widgetPhoneId)
            }
            // The widget sync's connection lost and another of the account up: it takes over.
            if widgetCandidate()?.phoneId != widgetPhoneId { arrangeLinks() }
        case .roster(let desktops):
            guard let from else { return }
            let fresh = diffRosters(previous[from], desktops)
            previous[from] = desktops
            rosters[from] = desktops
            takeEncKeys(desktops, from: from)
            notePairingRebuilt()
            roster = mergedRoster()
            widgets.update(widgetSnapshot(roster: roster, paired: !pairings.isEmpty))
            if !fresh.isEmpty {
                events = Array((fresh.reversed() + events).prefix(maxEvents))
                // The banner, sound and vibration only for the kinds the user keeps on.
                if let shown = fresh.first(where: { $0.kind.notifyKind.enabled }) {
                    latest = shown
                    Feedback.play()
                }
            }
        case .dispatch(let msgKey, let state, let reason):
            if state == .rejected, reason == e2eStaleKeyReason, resendAfterStaleKey(msgKey: msgKey) { return }
            // A result: its timeout ends.
            if state != .pending { dispatchAttempts[msgKey] = nil }
            if state != .pending, state != .queued {
                dispatchEncKeys[msgKey] = nil
                staleResent.remove("m:" + msgKey)
            }
            sent = sent.map { m in
                guard m.msgKey == msgKey else { return m }
                var m = m
                m.state = state
                m.reason = reason
                return m
            }
            saveConversation()
        case .promptOpened(let prompt):
            // A pinned computer's prompt in the clear is refused (plaintext_downgrade).
            if prompt.plain, !plainFrameAllowed(from: pairedDesktop(prompt.deviceId)) { return }
            prompts = prompts.filter { $0.promptId != prompt.promptId } + [prompt]
        case .promptCleared(let deviceId, let promptId):
            prompts = prompts.filter { !($0.promptId == promptId && $0.deviceId == deviceId) }
        case .answer(let promptId, let state, let reason):
            if state == .rejected, reason == e2eStaleKeyReason, resendAfterStaleKey(promptId: promptId) { return }
            answers[promptId] = AnswerStatus(state: state, reason: reason)
            // A final result, not waiting for a new key: the answer's content is not kept.
            if state != .pending {
                answerAttempts[promptId] = nil
                answerRequests[promptId] = nil
                staleResent.remove("a:" + promptId)
            }
        case .reply(let reply):
            if reply.plain == true, !plainFrameAllowed(from: pairedDesktop(reply.deviceId)) { return }
            // The reply itself takes the place of a notice that it could not be opened.
            if reply.unreadable != true { replies.removeAll { $0.replyId == reply.replyId && $0.unreadable == true } }
            let isNew = !replies.contains { $0.replyId == reply.replyId }
            replies = addReply(replies, reply)
            saveConversation()
            if isNew && reply.unreadable != true && ReplyReader.enabled { ReplyReader.shared.speak(reply.text) }
        case .sealed(let kind, let text):
            guard let f = parseFrame(text), let from else { return }
            openSealed(kind, f, from: from)
        case .settingsView(let view):
            // Only the key pinned at pairing, never one sent later.
            let c = pairing(of: view.deviceId)
            let key = c?.desktops.first { $0.deviceId == view.deviceId }?.signingKey
            guard let key, let phoneId = c?.phoneId, let opened = view.open(key: key, phoneId: phoneId) else {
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
            guard let f = parseFrame(text), let from else { return }
            noteSameAccount(f, from: from)
            // Only the connection that carries the widget sync feeds it, and never one of another account.
            guard from == widgetPhoneId, pairings.first(where: { $0.phoneId == from })?.sameAccount != false else { return }
            widgetLink?.receive(f)
            widgetStateChanged()
        case .dispatchStatuses(let reqId, let items):
            statusQueries[reqId] = nil
            for item in items {
                restoredSending.remove(item.msgKey)
                handle(.dispatch(msgKey: item.msgKey, state: item.state, reason: item.reason))
                // Still waiting on the computer: timed again, never left sending.
                if item.state == .pending { startDispatchTimeout(item.msgKey) }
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
            // This connection's own credential (one per computer); a deviceId, if sent, is ignored.
            removePairings(Set(from.map { [$0] } ?? []), revoked: true)
        case .unpairAccepted:
            break // Only on the unpair sender's own connection.
        }
    }

    /// Asks each of these computers, once per connection, about the messages still waiting for a result:
    /// sending since before the restart, sent and not answered yet, or unsure after their timeout.
    private func askAboutRestoredSending(_ devices: Set<String>, unpaired: Bool) {
        let waiting = sent.filter {
            ($0.state == .pending && (restoredSending.contains($0.msgKey) || dispatchAttempts[$0.msgKey] != nil))
                || ($0.state == .unsure && restoredSending.contains($0.msgKey))
        }
        let byDevice = Dictionary(grouping: waiting) { paneDevice($0.paneKey) }
        for (deviceId, messages) in byDevice where devices.contains(deviceId) || (unpaired && pairing(of: deviceId) == nil) {
            let keys = messages.map(\.msgKey)
            for start in stride(from: 0, to: keys.count, by: maxStatusKeys) {
                let chunk = Array(keys[start..<min(start + maxStatusKeys, keys.count)])
                let reqId = newNonce()
                statusQueries[reqId] = chunk
                link(for: deviceId).dispatchStatus(reqId: reqId, deviceId: deviceId, msgKeys: chunk)
            }
        }
    }

    private func saveConversation() { conversationStore.save(.init(sent: sent, replies: replies)) }

    // MARK: - Pairing links

    /// A widget link waiting for the tabs to open it.
    var openLink: URL?

    /// A pairing offer opened as a navide://pair link, waiting for the pairing screen.
    private(set) var linkedOffer: PairOffer?

    /// The same offer a scan would give; ignored when it is not an offer. Once paired it
    /// opens "Pair another computer", where the digits are still compared.
    func offerLink(_ url: URL) {
        guard let offer = parseOffer(url.absoluteString) else { return }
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
        link(for: deviceId).settings(.list(reqId: reqId, deviceId: deviceId), keys: nil)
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
        link(for: request.deviceId).settings(request, keys: keys)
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
        if ["done", "approved"].contains(result.state), let sealed = result.sealed, let c = pairing(of: pending.deviceId),
           let phoneId = Optional(c.phoneId), let signingKey = c.desktops.first(where: { $0.deviceId == pending.deviceId })?.signingKey,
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
        // Decided on the computer only: nothing is sent from the phone.
        guard !card.noticeOnly else { return }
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

    /// A new pairing joins the others. Paired again with a computer it already has, the new
    /// pairing takes the old one's place and the old one is unpaired (that computer is told).
    func paired(_ c: Credential) {
        revoked = false
        let computers = Set(c.desktops.map(\.deviceId))
        let replaced = pairings.filter { $0.desktops.contains { computers.contains($0.deviceId) } }
        // Another computer joins pairings that stay.
        let joining = pairings.count > replaced.count
        if let i = pairings.firstIndex(where: { p in replaced.contains { $0.phoneId == p.phoneId } }) {
            pairings[i] = c
            pairings.removeAll { p in p.phoneId != c.phoneId && replaced.contains { $0.phoneId == p.phoneId } }
        } else {
            pairings.append(c)
        }
        store.savePairings(pairings)
        e2eKeyChanged.subtract(computers)
        store.clearPairingRebuilt()
        pairingRebuilt = false
        for old in replaced {
            forgetLink(old.phoneId)
            tellUnpaired(old)
        }
        phase = .paired
        arrangeLinks()
        widgetLink?.sync.paired(Array(computers))
        // A computer that joins the others while signed in: what it signed is taken from scratch.
        if joining, cloudSignedIn() { widgetLink?.resync() }
    }

    /// The user unpairs this phone: every paired computer is told (signed by this phone's key),
    /// and the phone's data is cleared at once, online or not. Until the relay holds each notice
    /// the phone keeps only the old credentials and the signed frames, and sends them when it can.
    func unpairFromPhone() {
        guard !pairings.isEmpty else { return unpair() }
        // The notices are signed when sent; checked here so a locked phone clears nothing yet.
        guard (try? phoneKeys()) != nil else {
            unpairFailed = true
            return
        }
        unpairFailed = false
        let all = pairings
        unpair()
        for c in all { tellUnpaired(c) }
    }

    /// Keeps the notices for every computer of this old credential and sends them.
    private func tellUnpaired(_ c: Credential) {
        let pending = PendingUnpair(credential: c)
        store.savePendingUnpairs(store.loadPendingUnpairs().filter { $0.credential.phoneId != c.phoneId } + [pending])
        sendUnpair(pending)
    }

    // MARK: - Connections

    /// The pairing to carry the sign-in and the widget sync: one whose computer is on the
    /// signed-in account or not yet known to be (protocol.md "Which connection carries it"). It
    /// stays where it is while its connection is up or on its way; lost, the first such one
    /// online takes over, else the first connecting, else it stays. It is not taken back later.
    /// (Lost is `reconnecting`: the main connection says `offline` only when this model closes it.)
    private func widgetCandidate() -> Credential? {
        let ours = pairings.filter { $0.sameAccount != false }
        if let current = ours.first(where: { $0.phoneId == widgetPhoneId }) {
            guard linkStates[current.phoneId] == .reconnecting else { return current }
            return ours.first { linkStates[$0.phoneId] == .online } ?? ours.first { linkStates[$0.phoneId] == .connecting } ?? current
        }
        if let c = ours.first { return c }
        // None is: stay where it is rather than connect again for nothing.
        return pairings.first { $0.phoneId == widgetPhoneId } ?? pairings.first
    }

    /// One connection per pairing: the main one for `widgetCandidate()`, one of its own for each other.
    private func arrangeLinks() {
        let want = widgetCandidate()
        if want?.phoneId != widgetPhoneId {
            if let old = widgetPhoneId { previous[old] = nil; linkStates[old] = nil }
            stopWidgetLink()
            if widgetPhoneId != nil { transport.disconnect() }
            widgetPhoneId = want?.phoneId
            if let want {
                closeLink(want.phoneId)
                previous[want.phoneId] = nil
                startWidgetLink(want)
                transport.connect(want)
            }
        }
        for c in pairings where c.phoneId != widgetPhoneId && links[c.phoneId] == nil { openLink(c) }
        let ids = Set(pairings.map(\.phoneId))
        for id in Array(links.keys) where !ids.contains(id) || id == widgetPhoneId { closeLink(id) }
    }

    private func openLink(_ c: Credential) {
        let id = c.phoneId, t = makeTransport()
        let unsubscribe = t.subscribe { [weak self, weak t] event in
            MainActor.assumeIsolated {
                guard let self, let t, self.links[id]?.transport === t else { return }
                self.handle(event, from: id)
            }
        }
        links[id] = (t, unsubscribe)
        t.connect(c)
    }

    private func closeLink(_ phoneId: String) {
        guard let l = links.removeValue(forKey: phoneId) else { return }
        l.unsubscribe()
        l.transport.disconnect()
        linkStates[phoneId] = nil
    }

    /// A pairing that is gone: its connection, roster and baseline.
    private func forgetLink(_ phoneId: String) {
        closeLink(phoneId)
        linkStates[phoneId] = nil
        rosters[phoneId] = nil
        previous[phoneId] = nil
    }

    /// `mobile.ready` says, while signed in, whether this pairing's computer is on the signed-in
    /// account. Kept per pairing; the widget sync moves to one that is, and a phone none of whose
    /// computers is needs to pair another one.
    private func noteSameAccount(_ f: JSONObject, from phoneId: String) {
        guard str(f["type"]) == "mobile.ready", f["signedIn"] as? Bool == true, let same = f["sameAccount"] as? Bool,
              let i = pairings.firstIndex(where: { $0.phoneId == phoneId }) else { return }
        let changed = pairings[i].sameAccount != same
        if changed {
            pairings[i].sameAccount = same
            store.savePairings(pairings)
        }
        if pairings.allSatisfy({ $0.sameAccount == false }), let sync = widgetLink?.sync, !sync.store.needsAnotherComputer() {
            sync.enterNeedsAnotherComputer()
        }
        let before = widgetPhoneId
        arrangeLinks()
        // None is and the sync stays here: say hello again without the account token.
        if changed, !same, phoneId == before, widgetPhoneId == before {
            widgetLink?.disconnected()
            transport.disconnect()
            transport.connect(pairings[i])
        }
    }

    /// The user unpairs one computer: only its pairing goes, and that computer is told. The last
    /// one is the same as unpairing the phone.
    func unpairComputer(_ phoneId: String) {
        guard let c = pairings.first(where: { $0.phoneId == phoneId }) else { return }
        guard pairings.count > 1 else { return unpairFromPhone() }
        guard (try? phoneKeys()) != nil else {
            unpairFailed = true
            return
        }
        unpairFailed = false
        removePairings([phoneId], revoked: false)
        tellUnpaired(c)
    }

    /// Computers removed this phone (`revoked`), or the user unpaired them: only their pairings go.
    /// The last one removed, the app is unpaired as before, and the widgets say it needs to pair
    /// another computer.
    private func removePairings(_ ids: Set<String>, revoked byComputer: Bool) {
        guard !ids.isEmpty else { return }
        let left = pairings.filter { !ids.contains($0.phoneId) }
        guard !left.isEmpty else {
            revoked = true
            widgetLink?.sync.enterNeedsAnotherComputer()
            return unpair()
        }
        let removed = pairings.filter { ids.contains($0.phoneId) }.flatMap(\.desktops)
        let gone = Set(removed.map(\.deviceId))
        if byComputer { revokedComputers += removed.map(\.deviceName) }
        pairings = left
        store.savePairings(left)
        for id in ids { forgetLink(id) }
        arrangeLinks()
        roster = mergedRoster()
        widgets.update(widgetSnapshot(roster: roster, paired: true))
        events.removeAll { gone.contains(paneDevice($0.paneKey)) }
        if let l = latest, gone.contains(paneDevice(l.paneKey)) { latest = nil }
        sent.removeAll { gone.contains(paneDevice($0.paneKey)) }
        replies.removeAll { gone.contains($0.deviceId) }
        saveConversation()
        prompts.removeAll { gone.contains($0.deviceId) }
        confirms.removeAll { gone.contains($0.deviceId) }
        for d in gone {
            settings[d] = nil
            unconfirmedSettings.remove(d)
            takenRevs[d] = nil
        }
    }

    /// Opens a connection of its own with the old credential (a new pairing may use the main one)
    /// and sends the notices each time it is ready, until the relay has accepted them all.
    /// The short connection that only sends unpair notices: its hello registers no E2E key.
    func makeUnpairSender() -> Transport {
        let sender = makeTransport()
        (sender as? ServerTransport)?.e2eHello = { _ in nil }
        return sender
    }

    private func sendUnpair(_ pending: PendingUnpair) {
        let phoneId = pending.credential.phoneId
        stopUnpairSender(phoneId)
        var left = pending
        var online = false
        let sender = makeUnpairSender()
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
                case .revoked(nil):
                    // 4401 to this credential's hello: the relay has voided it, nothing left to send with it.
                    left.notices = []
                    self.keepPendingUnpair(left)
                    self.stopUnpairSender(phoneId)
                case .revoked:
                    // The computer removed the phone: that does not show the notices arrived, so they are
                    // kept and sent at the next start (a refused hello then ends them).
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

    /// Signed in to or out of Navide Cloud: connect again so `mobile.hello` carries it. Which
    /// computers are on the account is asked again, from the first pairing on.
    func cloudSignInChanged() {
        widgetStateChanged()
        guard !pairings.isEmpty else { return }
        for i in pairings.indices { pairings[i].sameAccount = nil }
        store.savePairings(pairings)
        let before = widgetPhoneId
        arrangeLinks()
        guard widgetPhoneId == before, let c = pairings.first(where: { $0.phoneId == before }) else { return }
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
        let keys = try? phoneKeys(), store = store, phoneId = c.phoneId
        // The computers pinned at pairing under the signed-in account (or not yet known not to be);
        // K is asked of this connection's own computer first.
        let sync = AgentWidgetSync(store: widgetStore, phoneId: phoneId, desktops: { [weak self] in
                                       guard let self else { return [] }
                                       return self.pairings.filter { $0.phoneId == phoneId }.flatMap(\.desktops)
                                           + self.pairings.filter { $0.phoneId != phoneId && $0.sameAccount != false }.flatMap(\.desktops)
                                   },
                                   // A new account signing key only from this connection's computers or ones known to be on the account.
                                   accountKeyDesktops: { [weak self] in
                                       guard let self else { return [] }
                                       return self.pairings.filter { $0.phoneId == phoneId || $0.sameAccount == true }.flatMap(\.desktops)
                                   },
                                   sign: { keys?.sign($0) ?? "" }, exchangeKey: store.loadOrCreateWidgetExchangeKey(),
                                   loadKey: { store.loadWidgetKey() }, saveKey: { store.saveWidgetKey($0) },
                                   clearKey: { store.clearWidgetKey() })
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

    private func stopWidgetLink() {
        widgetTimer?.invalidate()
        widgetTimer = nil
        widgetLink = nil
    }

    func unpair() {
        stopWidgetLink()
        transport.disconnect()
        for id in Array(links.keys) { closeLink(id) }
        store.clearCredential()
        // A phone that pairs again comes back with a new widget key-exchange key.
        store.clearWidgetExchangeKey()
        widgetPhoneId = nil
        revokedComputers = []
        e2eKeyChanged = []
        store.clearPairingRebuilt()
        pairingRebuilt = false
        linkStates = [:]
        rosters = [:]
        previous = [:]
        pairings = []
        roster = []
        events = []
        latest = nil
        sent = []
        prompts = []
        answers = [:]
        answerAttempts = [:]
        dispatchAttempts = [:]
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

    #if DEBUG
    /// Debug only: show that computer as having removed this phone.
    func debugRevoked(_ name: String) { revokedComputers.append(name) }
    #endif

    func resume() {
        // Locked at launch: the pairings are read now.
        if phase == .loading { loadPairings() }
        transport.resume()
        for l in links.values { l.transport.resume() }
    }

    func dismissLatest() { latest = nil }

    // MARK: - End-to-end encryption

    /// The paired computer with this id, as stored (its pinned keys included).
    private func pairedDesktop(_ deviceId: String) -> PairedDesktop? {
        pairing(of: deviceId)?.desktops.first { $0.deviceId == deviceId }
    }

    /// The computer's pinned encKey; nil while it is not pinned (then it is talked to in the clear).
    private func pinnedEncKey(_ deviceId: String) -> String? {
        pairedDesktop(deviceId).flatMap { $0.isE2EPinned ? $0.desktopEncKey : nil }
    }

    /// A pinned computer whose roster no longer carries its E2E key (a relay that cannot carry sealed
    /// frames): nothing is sent to it, sealed or in the clear, until the key is back. The pin stays.
    func e2eBlocked(_ deviceId: String) -> Bool {
        (pairedDesktop(deviceId)?.isE2EPinned ?? false) && rosterHasE2E[deviceId] == false
    }

    /// Computers reached in the clear: online, new enough, and with no verified E2E key.
    var e2eOld: Set<String> {
        Set(roster.filter { !$0.needsUpdate && !$0.offline && !(pairedDesktop($0.deviceId)?.isE2EPinned ?? false) }.map(\.deviceId))
    }

    /// Takes each computer's encKey from this connection's roster when signed with the key pinned at
    /// pairing and newer than the one held (spec 1.4); a missing or bad one leaves what is held.
    private func takeEncKeys(_ desktops: [DesktopRoster], from phoneId: String) {
        guard let i = pairings.firstIndex(where: { $0.phoneId == phoneId }) else { return }
        let c = pairings[i]
        for d in c.desktops {
            guard let entry = desktops.first(where: { $0.deviceId == d.deviceId }) else { continue }
            rosterHasE2E[d.deviceId] = entry.e2e != nil
            if d.isE2EPinned, let offered = entry.e2e {
                if checkDesktopEncKey(offered, deviceId: d.deviceId, signingKey: d.signingKey, held: d.heldEncKey) == .reject {
                    e2eKeyChanged.insert(d.deviceId)
                } else {
                    e2eKeyChanged.remove(d.deviceId)
                }
            }
        }
        var changed = false
        let updated = c.desktops.map { d -> PairedDesktop in
            guard let entry = desktops.first(where: { $0.deviceId == d.deviceId }), let next = d.taking(entry.e2e) else { return d }
            changed = true
            return next
        }
        guard changed else { return }
        pairings[i] = Credential(phoneId: c.phoneId, token: c.token, desktops: updated, sameAccount: c.sameAccount)
        store.savePairings(pairings)
    }

    /// Opens a sealed prompt or reply from this connection's own computer. One signed by it that still
    /// cannot be opened here is listed as a notice to look on the computer (no way to answer it), unless
    /// something with its id is shown already; anything not verified is dropped.
    private func openSealed(_ kind: E2EKind, _ f: JSONObject, from phoneId: String) {
        guard let deviceId = str(f["deviceId"]), let c = pairing(of: deviceId), c.phoneId == phoneId,
              let desktop = c.desktops.first(where: { $0.deviceId == deviceId }) else { return }
        // This phone's E2E key unreadable now (not missing): nothing is opened or shown; read again next time.
        guard let ownKey = try? store.loadOrCreateE2EKey() else { return }
        let keys = [ownKey]
        switch kind {
        case .prompt:
            switch openPromptFrame(f, phoneId: c.phoneId, desktop: desktop, keys: keys) {
            case .success(let prompt):
                handle(.promptOpened(prompt), from: phoneId)
            case .failure(.openFailed):
                guard let promptId = str(f["promptId"]), !promptId.isEmpty, let paneName = str(f["paneName"]), !paneName.isEmpty,
                      !prompts.contains(where: { $0.promptId == promptId && $0.deviceId == deviceId }) else { return }
                handle(.promptOpened(Prompt(deviceId: deviceId, workspace: str(f["workspace"]) ?? "", paneName: paneName, promptId: promptId,
                                            kind: str(f["kind"]) == "question" ? .question : .permission, title: "", body: "", options: [],
                                            allowText: false, multiSelect: false, allowKeys: false, unreadable: true)), from: phoneId)
            case .failure:
                // Not verified as the computer's (forged, downgraded, or for another key): nothing is shown.
                return
            }
        case .reply:
            switch openReplyFrame(f, phoneId: c.phoneId, desktop: desktop, keys: keys) {
            case .success(let reply):
                // Over 24 hours old, or taken already (the relay sent it again): dropped.
                guard replySeen.take(replyId: reply.replyId, at: reply.at) == nil else { return }
                handle(.reply(reply), from: phoneId)
            case .failure(.openFailed):
                guard let replyId = str(f["replyId"]), !replyId.isEmpty, let paneName = str(f["paneName"]), !paneName.isEmpty,
                      !replies.contains(where: { $0.replyId == replyId }) else { return }
                handle(.reply(PaneReply(replyId: replyId, deviceId: deviceId, workspace: str(f["workspace"]) ?? "", paneName: paneName,
                                        inReplyTo: str(f["inReplyTo"]) ?? "", text: "", at: millis(f["at"]) ?? nowMillis(), unreadable: true)), from: phoneId)
            case .failure:
                return
            }
        case .dispatch, .answer:
            return
        }
    }

    /// After e2e_stale_key the message goes once more under the same msgKey, but only when a newer key
    /// from its computer is pinned already (spec 2.6). Otherwise the rejection shows and it is never sent
    /// again on its own (the user may have sent it again by then). True when sent again now.
    private func resendAfterStaleKey(msgKey: String) -> Bool {
        guard !staleResent.contains("m:" + msgKey), let m = sent.first(where: { $0.msgKey == msgKey }), let sealedTo = dispatchEncKeys[msgKey] else { return false }
        let deviceId = paneDevice(m.paneKey)
        let parts = m.paneKey.split(separator: "\u{0}", omittingEmptySubsequences: false).map(String.init)
        guard parts.count == 3, !e2eBlocked(deviceId), let encKey = pinnedEncKey(deviceId), encKey != sealedTo, let keys = try? phoneKeys() else { return false }
        staleResent.insert("m:" + msgKey)
        dispatchEncKeys[msgKey] = encKey
        link(for: deviceId).dispatch(DispatchRequest(msgKey: msgKey, deviceId: deviceId, workspace: parts[1], paneName: parts[2],
                                                     text: m.text, mode: m.mode, encKey: encKey), keys: keys)
        startDispatchTimeout(msgKey)
        return true
    }

    /// The same for an answer: once more under the same promptId.
    private func resendAfterStaleKey(promptId: String) -> Bool {
        guard !staleResent.contains("a:" + promptId), var r = answerRequests[promptId], let sealedTo = r.encKey, !e2eBlocked(r.deviceId),
              let encKey = pinnedEncKey(r.deviceId), encKey != sealedTo, let keys = try? phoneKeys() else { return false }
        staleResent.insert("a:" + promptId)
        r.encKey = encKey
        answerRequests[promptId] = r
        link(for: r.deviceId).answer(r, keys: keys)
        startAnswerTimeout(promptId)
        return true
    }

    func send(deviceId: String, pane: PaneSummary, text: String, mode: DispatchMode) {
        let msgKey = newNonce()
        sent = Array(([SentMessage(msgKey: msgKey, paneKey: paneKey(deviceId, pane), text: text, mode: mode, state: .pending, at: nowMillis())] + sent).prefix(maxSent))
        saveConversation()
        if tooOld.contains(deviceId) {
            handle(.dispatch(msgKey: msgKey, state: .failed, reason: desktopTooOldReason))
            return
        }
        if e2eBlocked(deviceId) {
            handle(.dispatch(msgKey: msgKey, state: .failed, reason: e2eUnavailableReason))
            return
        }
        // The pairings or this phone's keys cannot be read now (not missing): nothing is sent, sealed or not.
        guard phase != .loading, let keys = try? phoneKeys(), (try? store.loadOrCreateE2EKey()) != nil else {
            handle(.dispatch(msgKey: msgKey, state: .failed, reason: keyUnavailableReason))
            return
        }
        let encKey = pinnedEncKey(deviceId)
        dispatchEncKeys[msgKey] = encKey
        link(for: deviceId).dispatch(
            DispatchRequest(msgKey: msgKey, deviceId: deviceId, workspace: pane.workspace, paneName: pane.name, text: text, mode: mode,
                            encKey: encKey),
            keys: keys
        )
        startDispatchTimeout(msgKey)
    }

    func answer(_ prompt: Prompt, _ choice: AnswerChoice) {
        if tooOld.contains(prompt.deviceId) {
            answers[prompt.promptId] = AnswerStatus(state: .failed, reason: desktopTooOldReason)
            return
        }
        if e2eBlocked(prompt.deviceId) {
            answers[prompt.promptId] = AnswerStatus(state: .failed, reason: e2eUnavailableReason)
            return
        }
        guard phase != .loading, let keys = try? phoneKeys(), (try? store.loadOrCreateE2EKey()) != nil else {
            answers[prompt.promptId] = AnswerStatus(state: .failed, reason: keyUnavailableReason)
            return
        }
        guard !prompt.unreadable else { return }
        let request = AnswerRequest(deviceId: prompt.deviceId, promptId: prompt.promptId, answer: choice, digest: prompt.digest,
                                    workspace: prompt.workspace, paneName: prompt.paneName, encKey: pinnedEncKey(prompt.deviceId))
        answerRequests[prompt.promptId] = request
        link(for: prompt.deviceId).answer(request, keys: keys)
        startAnswerTimeout(prompt.promptId)
    }

    /// No result for this send within `resultTimeoutSeconds`: the answer shows as uncertain and the
    /// card can be answered again (the computer takes one answer per prompt, so it is not run twice).
    private func startAnswerTimeout(_ promptId: String) {
        let attempt = UUID()
        answerAttempts[promptId] = attempt
        let seconds = resultTimeoutSeconds
        Task { @MainActor [weak self] in
            try? await Task.sleep(for: .seconds(seconds))
            guard let self, self.answerAttempts[promptId] == attempt else { return }
            self.answerAttempts[promptId] = nil
            self.answerRequests[promptId] = nil
            self.staleResent.remove("a:" + promptId)
            self.answers[promptId] = AnswerStatus(state: .uncertain, reason: nil)
        }
    }

    /// The same for a message: it shows as unsure, and the computer is asked about it on the next connection.
    private func startDispatchTimeout(_ msgKey: String) {
        let attempt = UUID()
        dispatchAttempts[msgKey] = attempt
        let seconds = resultTimeoutSeconds
        Task { @MainActor [weak self] in
            try? await Task.sleep(for: .seconds(seconds))
            guard let self, self.dispatchAttempts[msgKey] == attempt,
                  self.sent.first(where: { $0.msgKey == msgKey })?.state == .pending else { return }
            self.restoredSending.insert(msgKey)
            self.handle(.dispatch(msgKey: msgKey, state: .unsure, reason: nil))
        }
    }
}

/// The computer a pane key belongs to.
func paneDevice(_ paneKey: String) -> String {
    String(paneKey.split(separator: "\u{0}", omittingEmptySubsequences: false).first ?? "")
}

/// Where a setting's (or an action's) last result is kept.
func settingKey(_ deviceId: String, _ id: String, _ rowId: String = "") -> String { "\(deviceId)\u{0}\(id)\u{0}\(rowId)" }
