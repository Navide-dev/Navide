import SwiftUI

struct PaneItem: Identifiable, Equatable {
    let key: String
    let deviceId: String
    let pane: PaneSummary
    var id: String { key }
}

struct PaneSection: Identifiable, Equatable {
    let title: String
    let items: [PaneItem]
    var id: String { title }
}

/// Panes grouped by computer and workspace; the ones waiting on you first.
func paneSections(_ roster: [DesktopRoster]) -> [PaneSection] {
    roster.flatMap { d -> [PaneSection] in
        var order: [String] = []
        var groups: [String: [PaneSummary]] = [:]
        for p in d.panes {
            if groups[p.workspace] == nil { order.append(p.workspace) }
            groups[p.workspace, default: []].append(p)
        }
        return order.map { workspace in
            let panes = groups[workspace]!
            let sorted = panes.filter { paneState($0) == .attention } + panes.filter { paneState($0) != .attention }
            return PaneSection(
                title: roster.count > 1 ? "\(d.deviceName) · \(workspace)" : workspace,
                items: sorted.map { PaneItem(key: paneKey(d.deviceId, $0), deviceId: d.deviceId, pane: $0) }
            )
        }
    }
}

struct PanesView: View {
    @Environment(AppModel.self) private var model
    let onOpen: (String) -> Void

    var body: some View {
        let sections = paneSections(model.roster)
        let tooOld = model.roster.filter(\.needsUpdate)
        List {
            // One card per computer whose Navide is too old; its panes can still be opened.
            ForEach(tooOld, id: \.deviceId) { d in
                Section {
                    Label {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(L("desktopTooOld_title")).font(.headline)
                            Text(L("desktopTooOld_body", d.deviceName, minDesktopVersion)).font(.subheadline).foregroundStyle(.secondary)
                        }
                    } icon: {
                        Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(NavideColor.state(.attention))
                    }
                }
            }
            if sections.isEmpty && model.connection == .online {
                Text(L("panes_empty"))
                    .foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity)
                    .multilineTextAlignment(.center)
                    .listRowBackground(Color.clear)
                    .padding(.top, 32)
            }
            ForEach(sections) { section in
                Section(section.title) {
                    // By position: two panes can share a name in one workspace.
                    ForEach(Array(section.items.enumerated()), id: \.offset) { _, item in
                        Button { onOpen(item.key) } label: { PaneRow(pane: item.pane, labels: model.statusLabels) }
                            .foregroundStyle(.primary)
                    }
                }
            }
        }
        .safeAreaInset(edge: .top, spacing: 0) { ConnectionBanner(state: model.connection) }
        .navigationTitle(L("tabs_panes"))
    }
}

private struct PaneRow: View {
    let pane: PaneSummary
    let labels: StatusLabels

    var body: some View {
        let state = paneState(pane)
        let color = NavideColor.state(state)
        let detail = paneDetail(pane, labels)
        HStack(spacing: 12) {
            Circle().fill(color).frame(width: 10, height: 10)
            VStack(alignment: .leading, spacing: 2) {
                Text(pane.name).font(.body.weight(.semibold)).lineLimit(1)
                Text((pane.agentKey.isEmpty ? "" : "\(pane.agentKey) · ") + detail)
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
            }
            Spacer(minLength: 8)
            Text(stateLabel(state)).font(.footnote.weight(.semibold)).foregroundStyle(color)
        }
        .padding(.vertical, 2)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("\(pane.name), \(stateLabel(state)), \(detail)")
        .accessibilityAddTraits(.isButton)
    }
}
