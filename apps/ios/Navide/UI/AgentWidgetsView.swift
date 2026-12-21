import SwiftUI
import WidgetKit

/// Where the Settings tab can go beyond its own list.
enum SettingsRoute: Hashable {
    case agentWidgets
    case agentWidget(String)
    case cloud
    case cloudDelete
    /// Pairing a further computer while paired.
    case pairAnother
}

/// The Settings path once a button opens pairing another computer.
func pairingAnother(from path: [SettingsRoute]) -> [SettingsRoute] {
    path.last == .pairAnother ? path : path + [.pairAnother]
}

/// A widget this phone holds, for the list and the widget's page.
struct HeldAgentWidget: Identifiable {
    let id: String
    let title: String
    let parse: AgentWidgetParse
    let meta: AgentWidgetMeta?

    static func all(_ store: AgentWidgetStore = AgentWidgetStore()) -> [HeldAgentWidget] {
        store.all().compactMap { parse in
            switch parse {
            case .widget(let w): return HeldAgentWidget(id: w.id, title: w.title, parse: parse, meta: store.meta(w.id))
            case .needsUpdate(let id, let title): return HeldAgentWidget(id: id, title: title, parse: parse, meta: store.meta(id))
            case .invalid: return nil
            }
        }
        .sorted { $0.title.localizedStandardCompare($1.title) == .orderedAscending }
    }

    var data: WJSON {
        guard case .widget(let w) = parse else { return .object([:]) }
        return w.dataInForce(now: Int64(Date().timeIntervalSince1970 * 1000), kvValue: AgentWidgetStore().kvValue(w.dataRef))
    }

    var sizes: [AgentWidgetSize] {
        guard case .widget(let w) = parse else { return [.small] }
        return AgentWidgetSize.allCases.filter { w.layouts[$0] != nil }
    }
}

/// Removes a widget from this phone and from the home screen.
/// After signing out of Navide Cloud or deleting the account: the account's
/// widgets and their key leave this phone and its home screen.
func forgetAgentWidgets(_ store: SecureStore) {
    let widgets = AgentWidgetStore()
    for w in HeldAgentWidget.all() { widgets.remove(w.id) }
    store.clearWidgetKey()
    WidgetCenter.shared.reloadTimelines(ofKind: AgentWidgetStore.widgetKind)
}

func removeAgentWidget(_ id: String) {
    AgentWidgetStore().remove(id)
    WidgetCenter.shared.reloadTimelines(ofKind: AgentWidgetStore.widgetKind)
}

private func agentWidgetSource(_ meta: AgentWidgetMeta?, _ desktops: [PairedDesktop]) -> String? {
    let computer = meta?.by.flatMap { by in desktops.first { $0.deviceId == by }?.deviceName }
    let parts = [computer, meta?.agent].compactMap { $0 }
    return parts.isEmpty ? nil : parts.joined(separator: " · ")
}

private func agentWidgetUpdated(_ meta: AgentWidgetMeta?) -> String? {
    guard let ms = meta?.updatedAt else { return nil }
    let f = RelativeDateTimeFormatter()
    f.locale = appLocale
    f.unitsStyle = .full
    return L("agentWidgets_updated", f.localizedString(for: Date(timeIntervalSince1970: Double(ms) / 1000), relativeTo: .now))
}

/// The room the page shows (the full warnings and the Space card); none while the phone
/// needs another computer, whose card shows alone until then.
func agentWidgetsRoom(_ quota: AgentWidgetQuota?, needsAnotherComputer: Bool) -> AgentWidgetQuota? {
    needsAnotherComputer ? nil : quota
}

/// The computers whose widgets wait for them to be paired, one card each; none while every
/// computer this phone paired with is gone (that card already says to pair another).
func agentWidgetsUnpairedComputers(_ store: AgentWidgetStore) -> [String] {
    store.needsAnotherComputer() ? [] : store.unknownComputers()
}

/// Whether the page title fits on one line at the large title size across `width`; when it does not
/// (Japanese on a phone), the page shows it inline instead of cut off.
func agentWidgetsTitleFitsLarge(_ title: String, width: CGFloat) -> Bool {
    let font = UIFont.systemFont(ofSize: UIFont.preferredFont(forTextStyle: .largeTitle).pointSize, weight: .bold)
    // The large title sits between the navigation bar's margins (16 to 20 points each side).
    return (title as NSString).size(withAttributes: [.font: font]).width <= width - 40
}

/// The last row of the agent widgets list (the Space card).
private let agentWidgetsEnd = "agentWidgets.end"

#if DEBUG
/// Debug only (`-NavideScrolledToBottom YES`): the list opens scrolled to its end, for screenshots.
private struct DebugScrollToEnd: ViewModifier {
    func body(content: Content) -> some View {
        ScrollViewReader { proxy in
            content.task {
                guard LaunchOptions.scrolledToBottom else { return }
                try? await Task.sleep(for: .seconds(1))
                proxy.scrollTo(agentWidgetsEnd, anchor: .bottom)
            }
        }
    }
}
#endif

/// Settings → Agent widgets: every widget agents made, by title, removable.
struct AgentWidgetsView: View {
    @Environment(AppModel.self) private var model
    @Environment(CloudAccount.self) private var cloud
    @State private var held: [HeldAgentWidget] = HeldAgentWidget.all()
    @State private var signingIn = false
    /// The page width, once laid out.
    @State private var width: CGFloat?
    /// Opens pairing another computer.
    private let pairAnother: () -> Void

    init(pairAnother: @escaping () -> Void = {}) {
        self.pairAnother = pairAnother
    }

    var body: some View {
        let desktops = model.desktops
        List {
            if !cloud.signedIn {
                Section {
                    Text(L("agentWidgets_signedOut")).foregroundStyle(.secondary)
                    Button(L("cloud_signIn_title")) { signingIn = true }
                }
            } else {
            if AgentWidgetStore().needsAnotherComputer() {
                Section {
                    VStack(spacing: 10) {
                        Image(systemName: "exclamationmark.triangle.fill").font(.largeTitle).foregroundStyle(NavideColor.attention)
                        Text(L("agentWidgets_anotherComputer_title")).font(.headline).multilineTextAlignment(.center)
                        Text(L("agentWidgets_anotherComputer_body")).font(.subheadline).foregroundStyle(.secondary)
                            .multilineTextAlignment(.center)
                        // A button, not a NavigationLink: a link in a list is drawn as a row and drops this style.
                        Button { pairAnother() } label: { Text(L("agentWidgets_anotherComputer_pair")).frame(maxWidth: .infinity) }
                            .buttonStyle(.borderedProminent)
                            .controlSize(.large)
                            .tint(NavideColor.accent)
                            .padding(.top, 4)
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 8)
                }
            } else if held.isEmpty, model.widgetStatus == .noKeyFromAccount {
                Section {
                    Label {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(L("agentWidgets_noKey_title")).font(.headline)
                            Text(cloud.credential.map { L("agentWidgets_noKey_body", $0.email) } ?? L("agentWidgets_noKey_bodyNoEmail"))
                                .font(.subheadline).foregroundStyle(.secondary)
                        }
                    } icon: {
                        Image(systemName: "info.circle.fill").foregroundStyle(NavideColor.accent)
                    }
                }
            }
            if !AgentWidgetStore().needsAnotherComputer(), AgentWidgetStore().resyncFrom().map({ $0 <= .now }) ?? false {
                Section {
                    Label {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(L("agentWidgets_resync_title")).font(.headline)
                            Text(L("agentWidgets_resync_body")).font(.subheadline).foregroundStyle(.secondary)
                        }
                    } icon: {
                        Image(systemName: "arrow.triangle.2.circlepath").foregroundStyle(.orange)
                    }
                }
            }
            if let q = agentWidgetsRoom(model.widgetQuota, needsAnotherComputer: AgentWidgetStore().needsAnotherComputer()) {
                if q.widgetsFull { fullCard(L("agentWidgets_widgetsFull_title"), L("agentWidgets_widgetsFull_body")) }
                if q.storageFull { fullCard(L("agentWidgets_storageFull_title"), L("agentWidgets_storageFull_body")) }
            }
            Section {
                // The card above already says why there are none.
                if held.isEmpty, !AgentWidgetStore().needsAnotherComputer(), model.widgetStatus != .noKeyFromAccount,
                   agentWidgetsUnpairedComputers(AgentWidgetStore()).isEmpty {
                    Text(L("agentWidgets_empty")).foregroundStyle(.secondary)
                }
                ForEach(held) { w in
                    NavigationLink(value: SettingsRoute.agentWidget(w.id)) {
                        HStack(spacing: 12) {
                            AgentWidgetThumbnail(widget: w)
                            VStack(alignment: .leading, spacing: 2) {
                                Text(verbatim: w.title)
                                if let source = agentWidgetSource(w.meta, desktops) {
                                    Text(verbatim: source).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                                }
                                if let updated = agentWidgetUpdated(w.meta) {
                                    Text(updated).font(.caption).foregroundStyle(.secondary)
                                }
                            }
                        }
                    }
                    .swipeActions {
                        Button(L("agentWidgets_removeConfirm"), role: .destructive) {
                            removeAgentWidget(w.id)
                            held = HeldAgentWidget.all()
                        }
                    }
                }
            } footer: {
                if agentWidgetsRoom(model.widgetQuota, needsAnotherComputer: AgentWidgetStore().needsAnotherComputer())?.known != true {
                    Text(L("agentWidgets_footer"))
                }
            }
            // One card for all the computers whose widgets wait for them to be paired: their names
            // come from envelopes nothing has checked, so only the count is shown.
            let unpaired = agentWidgetsUnpairedComputers(AgentWidgetStore()).count
            if unpaired > 0 {
                Section {
                    VStack(spacing: 10) {
                        Image(systemName: "exclamationmark.triangle.fill").font(.largeTitle).foregroundStyle(NavideColor.attention)
                        Text(L("agentWidgets_unknownComputers", String(unpaired))).font(.headline).multilineTextAlignment(.center)
                        Button { pairAnother() } label: { Text(L("agentWidgets_anotherComputer_pair")).frame(maxWidth: .infinity) }
                            .buttonStyle(.borderedProminent)
                            .controlSize(.large)
                            .tint(NavideColor.accent)
                            .padding(.top, 4)
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.vertical, 8)
                }
            }
            if let q = agentWidgetsRoom(model.widgetQuota, needsAnotherComputer: AgentWidgetStore().needsAnotherComputer()), q.known {
                Section {
                    VStack(alignment: .leading, spacing: 12) {
                        Text(L("agentWidgets_room_title")).font(.headline)
                        roomBar(L("agentWidgets_room_widgets", String(q.used["widgets"] ?? 0), String(q.limits["widgets"] ?? 0)),
                                q.fraction("widgets"), full: q.widgetsFull)
                        roomBar(L("agentWidgets_room_storage", String(q.storagePercent)),
                                Double(q.storagePercent) / 100, full: q.storageFull)
                    }
                    .padding(.vertical, 6)
                    .id(agentWidgetsEnd)
                } footer: {
                    Text(L("agentWidgets_footer"))
                }
            }
            }
        }
        #if DEBUG
        .modifier(DebugScrollToEnd())
        #endif
        .navigationTitle(L("settings_local_agent_widgets"))
        .navigationBarTitleDisplayMode(width.map { agentWidgetsTitleFitsLarge(L("settings_local_agent_widgets"), width: $0) } ?? true
                                       ? .automatic : .inline)
        .onGeometryChange(for: CGFloat.self) { $0.size.width } action: { width = $0 }
        .onAppear { held = HeldAgentWidget.all() }
        .onChange(of: cloud.signedIn) { _, _ in held = HeldAgentWidget.all() }
        .sheet(isPresented: $signingIn) { CloudSignInView() }
    }

    private func fullCard(_ title: String, _ body: String) -> some View {
        Section {
            Label {
                VStack(alignment: .leading, spacing: 4) {
                    Text(title).font(.headline)
                    Text(body).font(.subheadline).foregroundStyle(.secondary)
                }
            } icon: {
                Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(NavideColor.attention)
            }
        }
    }

    private func roomBar(_ label: String, _ fraction: Double, full: Bool) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(label).font(.subheadline).foregroundStyle(full ? NavideColor.attention : .secondary)
            ProgressView(value: fraction).tint(full ? NavideColor.attention : NavideColor.accent)
        }
    }
}

/// A widget's face, scaled down to a list row.
private struct AgentWidgetThumbnail: View {
    let widget: HeldAgentWidget

    var body: some View {
        let size = widget.sizes.contains(.small) ? AgentWidgetSize.small : widget.sizes.first ?? .small
        let wide = size == .medium
        AgentWidgetView(parse: widget.parse, size: size, data: widget.data)
            .padding(16)
            .frame(width: wide ? 364 : 170, height: 170)
            .background(Color(.systemGroupedBackground), in: RoundedRectangle(cornerRadius: 22))
            .scaleEffect(wide ? 0.18 : 0.38)
            .frame(width: 64, height: 64)
            .accessibilityHidden(true)
    }
}

/// A widget's own page: its faces, where it came from, and Remove.
struct AgentWidgetPage: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    let id: String
    @State private var asking = false

    var body: some View {
        let desktops = model.desktops
        if let w = HeldAgentWidget.all().first(where: { $0.id == id }) {
            List {
                Section {
                    ScrollView(.horizontal, showsIndicators: false) {
                        HStack(alignment: .top, spacing: 14) {
                            ForEach(w.sizes, id: \.self) { s in
                                VStack(spacing: 6) {
                                    AgentWidgetView(parse: w.parse, size: s, data: w.data)
                                        .padding(s == .lockRect ? 4 : 16)
                                        .frame(width: s == .small ? 150 : s == .medium ? 320 : 160, height: s == .lockRect ? 70 : 150)
                                        .background(s == .lockRect ? AnyShapeStyle(Color.black.opacity(0.08)) : AnyShapeStyle(Color(.secondarySystemGroupedBackground)),
                                                    in: RoundedRectangle(cornerRadius: s == .lockRect ? 12 : 20))
                                    Text(L(s == .small ? "agentWidgets_size_small" : s == .medium ? "agentWidgets_size_medium" : "agentWidgets_size_lock"))
                                        .font(.caption).foregroundStyle(.secondary)
                                }
                            }
                        }
                        .padding(.vertical, 8)
                    }
                    .listRowBackground(Color.clear)
                }
                let computer = w.meta?.by.flatMap { by in desktops.first { $0.deviceId == by }?.deviceName }
                if computer != nil || w.meta?.agent != nil || w.meta != nil {
                    Section {
                        if let computer { LabeledContent(L("agentWidgets_from"), value: computer) }
                        if let agent = w.meta?.agent { LabeledContent(L("agentWidgets_agent"), value: agent) }
                        if let ms = w.meta?.updatedAt {
                            LabeledContent(L("agentWidgets_updatedAt"), value: updatedAt(ms))
                        }
                    }
                }
                Section {
                    Button(L("agentWidgets_remove"), role: .destructive) { asking = true }
                } footer: {
                    Text(L("agentWidgets_removeNote"))
                }
            }
            .navigationTitle(w.title)
            .navigationBarTitleDisplayMode(.inline)
            .confirmationDialog(L("agentWidgets_removeTitle", w.title), isPresented: $asking, titleVisibility: .visible) {
                Button(L("agentWidgets_removeConfirm"), role: .destructive) {
                    removeAgentWidget(w.id)
                    dismiss()
                }
            } message: {
                Text(L("agentWidgets_removeMessage"))
            }
            #if DEBUG
            .onAppear { if LaunchOptions.agentWidgetRemove { LaunchOptions.agentWidgetRemove = false; asking = true } }
            #endif
        } else {
            Text(L("agentWidgets_gone")).foregroundStyle(.secondary)
        }
    }

    private func updatedAt(_ ms: Int64) -> String {
        let f = DateFormatter()
        f.locale = appLocale
        f.dateStyle = .short
        f.timeStyle = .short
        f.doesRelativeDateFormatting = true
        return f.string(from: Date(timeIntervalSince1970: Double(ms) / 1000))
    }
}
