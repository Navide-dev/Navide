import SwiftUI
import UIKit

enum Tab: String, Hashable { case panes, notifications, settings }

private let bannerSeconds: UInt64 = 5

struct RootView: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        Group {
            switch model.phase {
            case .loading:
                ProgressView()
            case .unpaired:
                PairingView(notice: model.revoked ? L("settings_revoked")
                            : model.pairingRebuilt ? L("pairing_rebuilt") + "\n" + L("pairing_rebuiltPairAgain") : nil)
            case .paired:
                #if DEBUG
                if LaunchOptions.widgetPreview {
                    WidgetPreview()
                } else if let dir = LaunchOptions.agentWidgetFixtures {
                    AgentWidgetPreview(directory: dir)
                } else {
                    PairedView()
                }
                #else
                PairedView()
                #endif
            }
        }
        // navide://pair (a QR code scanned with the Camera app) pairs like a scan in the app;
        // navide://pane links come from the widgets.
        #if DEBUG
        .onAppear { if let link = LaunchOptions.pairLink { model.offerLink(link) } }
        #endif
        .onOpenURL { url in
            if url.host == "pair" {
                model.offerLink(url)
            } else {
                model.openLink = url
            }
        }
    }
}

private struct PairedView: View {
    @Environment(AppModel.self) private var model
    @Environment(CloudAccount.self) private var cloud
    // Scene storage, so a language change (which redraws everything) stays on the same tab.
    @SceneStorage("navide.tab") private var tab: Tab = .panes
    /// The pane open in the panes tab, by paneKey.
    @State private var path: [String] = []
    /// Where the settings tab has gone (agent widgets).
    @State private var settingsPath: [SettingsRoute] = []
    /// The tab bar steps aside while the keyboard is up, so the composer stays right above it.
    @State private var keyboardUp = false

    var body: some View {
        TabView(selection: $tab) {
            NavigationStack(path: $path) {
                PanesView { path = [$0] }
                    .withBanner(model.latest, open: open)
                    .tabBar(hidden: keyboardUp)
                    .navigationDestination(for: String.self) { key in
                        PaneView(paneKey: key).withBanner(model.latest, open: open).tabBar(hidden: keyboardUp)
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

            NavigationStack(path: $settingsPath) {
                SettingsView().withBanner(model.latest, open: open).tabBar(hidden: keyboardUp)
                    .navigationDestination(for: SettingsRoute.self) { route in
                        switch route {
                        case .agentWidgets: AgentWidgetsView { settingsPath = pairingAnother(from: settingsPath) }
                        case .agentWidget(let id): AgentWidgetPage(id: id)
                        case .cloud: CloudAccountView()
                        case .cloudDelete: CloudDeleteView()
                        case .pairAnother: PairingView(notice: nil, another: true)
                        }
                    }
                    // Signed out or deleted: the account's pages close.
                    .onChange(of: cloud.signedIn) { _, signedIn in
                        if !signedIn { settingsPath.removeAll { $0 == .cloud || $0 == .cloudDelete } }
                    }
            }
            .tabItem { Label(L("tabs_settings"), systemImage: "gearshape") }
            .badge(model.waitingConfirms())
            .tag(Tab.settings)
        }
        // Cards past their time go on every tab, so the Settings count stays true.
        .task(id: model.confirms.isEmpty) {
            while !model.confirms.isEmpty, !Task.isCancelled {
                try? await Task.sleep(for: .seconds(1))
                model.expireConfirms()
            }
        }
        .tint(NavideColor.accent)
        .onReceive(NotificationCenter.default.publisher(for: UIResponder.keyboardWillShowNotification)) { _ in keyboardUp = true }
        .onReceive(NotificationCenter.default.publisher(for: UIResponder.keyboardWillHideNotification)) { _ in keyboardUp = false }
        .task(id: model.latest?.id) {
            guard model.latest != nil else { return }
            try? await Task.sleep(nanoseconds: bannerSeconds * 1_000_000_000)
            if !Task.isCancelled { model.dismissLatest() }
        }
        #if DEBUG
        .onAppear {
            if let t = LaunchOptions.tab { tab = t }
            if let dir = LaunchOptions.seedAgentWidgets { seedAgentWidgets(dir, by: model.desktops.first?.deviceId) }
            if LaunchOptions.agentWidgetsList { tab = .settings; settingsPath = [.agentWidgets] }
            if LaunchOptions.pairAnother { tab = .settings; settingsPath = [.pairAnother] }
            switch LaunchOptions.cloudScreen {
            case "account", "signout": tab = .settings; settingsPath = [.cloud]
            case "delete": tab = .settings; settingsPath = [.cloud, .cloudDelete]
            default: break
            }
            if let link = LaunchOptions.openLink { model.openLink = link }
        }
        #endif
        .onAppear { if model.linkedOffer != nil { tab = .settings; settingsPath = [.pairAnother] } }
        // A pairing link opened while paired: pair another computer (the digits are still compared).
        .onChange(of: model.linkedOffer) { _, offer in
            guard offer != nil, settingsPath.last != .pairAnother else { return }
            tab = .settings
            settingsPath = [.pairAnother]
        }
        .onChange(of: model.openLink) { _, url in
            // A widget was tapped: open its pane, its own page, the notifications, or the overview.
            guard let url else { return }
            model.openLink = nil
            if url == WidgetLink.pairAnother {
                tab = .settings
                settingsPath = [.pairAnother]
            } else if url.host == "widget", let id = url.pathComponents.dropFirst().first {
                tab = .settings
                settingsPath = [.agentWidgets, .agentWidget(id)]
            } else if url.host == "notifications" {
                tab = .notifications
            } else {
                tab = .panes
                path = WidgetLink.paneKey(from: url).map { [$0] } ?? []
            }
        }
        #if DEBUG
        .onChange(of: model.roster) { _, roster in
            // Debug launch option (screenshots): open the named pane once it appears.
            guard path.isEmpty, let name = LaunchOptions.openPane,
                  let d = roster.first(where: { $0.panes.contains { $0.name == name } }),
                  let p = d.panes.first(where: { $0.name == name }) else { return }
            LaunchOptions.openPane = nil
            path = [paneKey(d.deviceId, p)]
        }
        #endif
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
    func tabBar(hidden: Bool) -> some View {
        toolbar(hidden ? .hidden : .visible, for: .tabBar)
    }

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
