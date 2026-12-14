import SwiftUI

/// One pane: its header. (Conversation, composer and prompt cards arrive in stage 2.)
struct PaneView: View {
    @Environment(AppModel.self) private var model
    let paneKey: String

    private var open: (DesktopRoster, PaneSummary)? {
        for d in model.roster {
            if let p = d.panes.first(where: { Navide.paneKey(d.deviceId, $0) == paneKey }) { return (d, p) }
        }
        return nil
    }

    var body: some View {
        let found = open
        List {
            if let (desk, pane) = found {
                Text([desk.deviceName, pane.workspace, pane.agentKey, model.statusLabels.label(pane.status, locale: appLocale)]
                    .filter { !$0.isEmpty }.joined(separator: " · "))
                    .font(.footnote)
                    .foregroundStyle(.secondary)
            } else {
                Text(L("pane_closed")).foregroundStyle(.secondary)
            }
        }
        .safeAreaInset(edge: .top, spacing: 0) { ConnectionBanner(state: model.connection) }
        .navigationTitle(found?.1.name ?? "")
        .navigationBarTitleDisplayMode(.inline)
    }
}
