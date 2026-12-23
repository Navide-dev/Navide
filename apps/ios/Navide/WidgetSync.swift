import Foundation
import WidgetKit

/// What the widgets show for a roster: every pane, the ones waiting on you first.
func widgetSnapshot(roster: [DesktopRoster], paired: Bool, now: Int64 = nowMillis()) -> WidgetSnapshot {
    guard paired else { return .unpaired }
    let panes = roster.flatMap { d in
        d.panes.map { p -> WidgetSnapshot.Pane in
            let state: WidgetSnapshot.State
            switch paneState(p) {
            case .busy: state = .busy
            case .attention: state = .attention
            case .idle: state = .idle
            case .offline: state = .offline
            }
            let kind: WidgetSnapshot.Kind? = state == .attention ? (p.awaitingKind == .question ? .question : .permission) : nil
            return WidgetSnapshot.Pane(key: paneKey(d.deviceId, p), name: p.name, workspace: p.workspace, state: state, awaitingKind: kind)
        }
    }
    return WidgetSnapshot(
        paired: true,
        deviceName: roster.map(\.deviceName).joined(separator: ", "),
        panes: panes.filter { $0.state == .attention } + panes.filter { $0.state != .attention },
        updatedAt: now
    )
}

/// Writes the snapshot for the widgets and asks WidgetKit to redraw, only when something changed.
final class WidgetSync {
    private var last: WidgetSnapshot?
    private let save: (WidgetSnapshot) -> Void
    private let reload: () -> Void

    init(
        save: @escaping (WidgetSnapshot) -> Void = { $0.save() },
        reload: @escaping () -> Void = { WidgetCenter.shared.reloadTimelines(ofKind: WidgetSnapshot.widgetKind) }
    ) {
        self.save = save
        self.reload = reload
    }

    func update(_ snapshot: WidgetSnapshot) {
        guard !snapshot.sameContent(as: last) else { return }
        last = snapshot
        save(snapshot)
        reload()
    }
}
