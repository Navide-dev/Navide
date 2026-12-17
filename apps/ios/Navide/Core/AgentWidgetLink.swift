import Foundation

/// Carries `AgentWidgetSync` over the relay session. Widget frames go only while the
/// phone is signed in to Navide Cloud and connected: the relay refuses them otherwise.
final class AgentWidgetLink {
    let sync: AgentWidgetSync
    private let signedIn: () -> Bool
    private let send: (JSONObject) -> Void
    private var connected = false

    init(sync: AgentWidgetSync, signedIn: @escaping () -> Bool, send: @escaping (JSONObject) -> Void) {
        self.sync = sync
        self.signedIn = signedIn
        self.send = send
    }

    var status: AgentWidgetSyncStatus { signedIn() ? sync.status : .signedOut }

    private var open: Bool { connected && signedIn() && !sync.signedOut }

    /// After `mobile.ready`.
    func ready() {
        connected = true
        resume()
    }

    func disconnected() { connected = false }

    /// After signing in to or out of Navide Cloud on the phone.
    func signInChanged() { resume() }

    func receive(_ frame: JSONObject) {
        guard connected else { return }
        sync.handle(frame).forEach(send)
    }

    /// About once a minute while connected.
    func tick() {
        guard open else { return }
        sync.tick().forEach(send)
    }

    func remove(_ id: String) {
        let frame = sync.remove(id)
        if open, let frame { send(frame) }
    }

    private func resume() {
        guard connected, signedIn() else { return }
        sync.start().forEach(send)
    }
}
