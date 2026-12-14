import SwiftUI

enum Tab: Hashable { case panes, notifications, settings }

private let bannerSeconds: UInt64 = 5

struct RootView: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        switch model.phase {
        case .loading:
            ProgressView()
        case .unpaired:
            PairingView(notice: model.revoked ? L("settings_revoked") : nil)
        case .paired:
            PairedView()
        }
    }
}

private struct PairedView: View {
    @Environment(AppModel.self) private var model
    @State private var tab: Tab = LaunchOptions.tab ?? .panes
    /// The pane open in the panes tab, by paneKey.
    @State private var path: [String] = []

    var body: some View {
        TabView(selection: $tab) {
            NavigationStack(path: $path) {
                PanesView { path = [$0] }
                    .withBanner(model.latest, open: open)
                    .navigationDestination(for: String.self) { key in
                        PaneView(paneKey: key).withBanner(model.latest, open: open)
                    }
            }
            .tabItem { Label(L("tabs_panes"), systemImage: "list.bullet") }
            .tag(Tab.panes)

            NavigationStack {
                NotificationsView { key in
                    path = [key]
                    tab = .panes
                }
            }
            .tabItem { Label(L("tabs_notifications"), systemImage: "bell") }
            .badge(model.events.count)
            .tag(Tab.notifications)

            NavigationStack {
                SettingsView().withBanner(model.latest, open: open)
            }
            .tabItem { Label(L("tabs_settings"), systemImage: "gearshape") }
            .tag(Tab.settings)
        }
        .tint(NavideColor.accent)
        .task(id: model.latest?.id) {
            guard model.latest != nil else { return }
            try? await Task.sleep(nanoseconds: bannerSeconds * 1_000_000_000)
            if !Task.isCancelled { model.dismissLatest() }
        }
        .onChange(of: model.roster) { _, roster in
            // Debug launch option (screenshots): open the named pane once it appears.
            guard path.isEmpty, let name = LaunchOptions.openPane,
                  let d = roster.first(where: { $0.panes.contains { $0.name == name } }),
                  let p = d.panes.first(where: { $0.name == name }) else { return }
            LaunchOptions.openPane = nil
            path = [paneKey(d.deviceId, p)]
        }
    }

    private func open(_ event: PaneEvent) {
        model.dismissLatest()
        if event.kind == .done {
            tab = .notifications
        } else {
            path = [event.paneKey]
            tab = .panes
        }
    }
}

private extension View {
    /// The in-app banner for the newest event, shown below the navigation bar so it never covers Back.
    func withBanner(_ event: PaneEvent?, open: @escaping (PaneEvent) -> Void) -> some View {
        safeAreaInset(edge: .top, spacing: 0) {
            if let event {
                EventBanner(event: event) { open(event) }
                    .padding(.horizontal, 12)
                    .padding(.vertical, 8)
                    .transition(.move(edge: .top).combined(with: .opacity))
            }
        }
        .animation(.default, value: event?.id)
    }
}
