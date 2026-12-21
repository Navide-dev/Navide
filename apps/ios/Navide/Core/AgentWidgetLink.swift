import Foundation

/// Carries `AgentWidgetSync` over the relay session. Widget frames go only while the
/// phone is signed in to Navide Cloud and connected: the relay refuses them otherwise.
final class AgentWidgetLink {
    let sync: AgentWidgetSync
    private let signedIn: () -> Bool
    private let send: (JSONObject) -> Void
    private var connected = false
    /// What the relay said in `mobile.ready`: whether this session carries the account.
    private var relaySignedIn = true
    /// Ends the wait for the pinned computers on time rather than at the next minute's tick.
    private var leftOutWake: DispatchWorkItem?

    init(sync: AgentWidgetSync, signedIn: @escaping () -> Bool, send: @escaping (JSONObject) -> Void) {
        self.sync = sync
        self.signedIn = signedIn
        self.send = send
    }

    var status: AgentWidgetSyncStatus { signedIn() && relaySignedIn ? sync.status : .signedOut }

    private var open: Bool { connected && signedIn() && relaySignedIn && !sync.signedOut }

    /// After `mobile.ready`.
    func ready() {
        connected = true
        resume()
    }

    func disconnected() {
        connected = false
        leftOutWake?.cancel()
        leftOutWake = nil
        sync.disconnected()
    }

    /// After signing in to or out of Navide Cloud on the phone.
    func signInChanged() { resume() }

    func receive(_ frame: JSONObject) {
        if str(frame["type"]) == "mobile.ready" {
            relaySignedIn = frame["signedIn"] as? Bool == true
            return ready()
        }
        guard connected else { return }
        sync.handle(frame).forEach(send)
        armLeftOutWake()
    }

    /// About once a minute while connected.
    func tick() {
        guard open else { return }
        sync.tick().forEach(send)
        armLeftOutWake()
    }

    /// A computer of the account was newly paired: catch up from scratch.
    func resync() {
        let frames = sync.resetSync()
        if open { frames.forEach(send) }
    }

    func remove(_ id: String) {
        let frame = sync.remove(id)
        if open, let frame { send(frame) }
    }

    private func resume() {
        guard connected, signedIn(), relaySignedIn else { return }
        sync.start().forEach(send)
        armLeftOutWake()
    }

    private func armLeftOutWake() {
        leftOutWake?.cancel()
        leftOutWake = nil
        guard let ms = sync.leftOutRemaining else { return }
        let item = DispatchWorkItem { [weak self] in self?.tick() }
        leftOutWake = item
        DispatchQueue.main.asyncAfter(deadline: .now() + .milliseconds(Int(ms)), execute: item)
    }
}
