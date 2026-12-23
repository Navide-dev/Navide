import Foundation

enum PaneEventKind: String, Equatable {
    case done, approval, question
}

struct PaneEvent: Equatable, Identifiable {
    let id: String
    /// The pane it is about, to open it from the notification.
    let paneKey: String
    let kind: PaneEventKind
    let deviceName: String
    let paneName: String
    let workspace: String
    let at: Int64
}

/// Turns two consecutive roster snapshots into in-app notifications:
/// a pane that went from busy to idle finished its turn, and a pane that
/// started waiting on the user needs an approval or an answer. The first
/// snapshot after connecting produces nothing, so reconnecting never replays
/// old events.
func diffRosters(_ prev: [DesktopRoster]?, _ next: [DesktopRoster], now: Int64 = nowMillis()) -> [PaneEvent] {
    guard let prev else { return [] }
    var before: [String: PaneState] = [:]
    for d in prev { for p in d.panes { before[paneKey(d.deviceId, p)] = paneState(p) } }

    var events: [PaneEvent] = []
    for d in next {
        for p in d.panes {
            let key = paneKey(d.deviceId, p)
            guard let was = before[key] else { continue }
            let state = paneState(p)
            let kind: PaneEventKind
            if state == .attention && was != .attention {
                kind = p.awaitingKind == .question ? .question : .approval
            } else if was == .busy && state == .idle {
                kind = .done
            } else {
                continue
            }
            events.append(PaneEvent(
                id: "\(key)\u{0}\(now)\u{0}\(kind.rawValue)",
                paneKey: key,
                kind: kind,
                deviceName: d.deviceName,
                paneName: p.name,
                workspace: p.workspace,
                at: now
            ))
        }
    }
    return events
}
