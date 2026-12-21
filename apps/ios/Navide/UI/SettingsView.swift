import SwiftUI

/// Settings: this phone first, then each paired computer's settings by section.
struct SettingsView: View {
    @Environment(AppModel.self) private var model
    @Environment(CloudAccount.self) private var cloud
    @State private var signingIn = false
    #if DEBUG
    private static let hidesDemoRevoke = LaunchOptions.hideDemoRevoke
    #else
    private static let hidesDemoRevoke = false
    #endif
    /// The pairing whose "Unpair" was pressed, waiting for the user to confirm.
    @State private var unpairing: Credential?
    /// "Unpair from all computers" was pressed, waiting for the user to confirm.
    @State private var unpairingAll = false
    @AppStorage(Appearance.storageKey) private var appearance: Appearance = .system
    @AppStorage(AppLanguage.storageKey) private var language: AppLanguage = .system
    @AppStorage(TextSize.storageKey) private var textSize: TextSize = .system
    @AppStorage(Feedback.soundKey) private var sound = true
    @AppStorage(Feedback.vibrationKey) private var vibration = true
    #if DEBUG
    /// Debug only: the section opened by a launch argument.
    @State private var debugSection: String?
    #endif

    var body: some View {
        let desktops = model.desktops
        ScrollViewReader { proxy in
        List {
            if model.demo != nil {
                Section { } footer: { Text(L("settings_demoMode")) }
            }
            if !model.confirms.isEmpty {
                Section(L("settings_confirm_section")) {
                    ForEach(model.confirms, id: \.confirmId) { ConfirmCardView(card: $0) }
                }
            }
            Section(L("settings_local_title")) {
                if let c = cloud.credential {
                    NavigationLink(value: SettingsRoute.cloud) {
                        LabeledContent { Text(verbatim: c.email) } label: { Text(verbatim: "Navide Cloud") }
                    }
                } else {
                    Button { signingIn = true } label: {
                        HStack {
                            LabeledContent { Text(L("cloud_signedOut")) } label: { Text(verbatim: "Navide Cloud") }
                            Image(systemName: "chevron.right").font(.footnote.weight(.semibold)).foregroundStyle(.tertiary)
                        }
                    }
                    .tint(.primary)
                }
                Picker(L("settings_local_appearance"), selection: $appearance) {
                    ForEach(Appearance.allCases, id: \.self) { Text($0.label).tag($0) }
                }
                Picker(L("settings_local_language"), selection: $language) {
                    ForEach(AppLanguage.allCases, id: \.self) { Text($0.label).tag($0) }
                }
                .onChange(of: language) { _, _ in
                    NotificationCenter.default.post(name: .navideLanguageChanged, object: nil)
                    shareLanguageWithWidgets()
                }
                NavigationLink(L("settings_local_notification_kinds")) { NotifyKindsView() }
                Toggle(L("settings_local_sound"), isOn: $sound)
                Toggle(L("settings_local_vibration"), isOn: $vibration)
                Picker(L("settings_local_text_size"), selection: $textSize) {
                    ForEach(TextSize.allCases, id: \.self) { Text($0.label).tag($0) }
                }
                NavigationLink(L("settings_local_read_replies_aloud")) { ReadAloudView() }
                NavigationLink(value: SettingsRoute.agentWidgets) {
                    LabeledContent(L("settings_local_agent_widgets"), value: cloud.signedIn ? "\(HeldAgentWidget.all().count)" : L("cloud_signedOut"))
                }
            }
            ForEach(desktops, id: \.deviceId) { d in
                Section(d.deviceName) {
                    if model.tooOld.contains(d.deviceId) {
                        Text(L("desktopTooOld_settings")).foregroundStyle(.secondary)
                    } else if let catalog = model.settings[d.deviceId] {
                        ForEach(Array(catalog.sections.enumerated()), id: \.offset) { _, s in
                            NavigationLink(s.label) { SettingsSectionView(deviceId: d.deviceId, sectionId: s.id) }
                        }
                    } else if model.unconfirmedSettings.contains(d.deviceId) {
                        Text(L("settings_unconfirmed")).foregroundStyle(.secondary)
                    } else {
                        Text(model.isOnline(d.deviceId) ? L("settings_loading") : L("settings_offline"))
                            .foregroundStyle(.secondary)
                    }
                }
            }
            Section {
                if model.pairingRebuilt {
                    Text(L("pairing_rebuilt") + "\n" + L("pairing_rebuiltPairAgain"))
                        .font(.subheadline)
                        .listRowBackground(NavideColor.accent.opacity(0.12))
                }
                ForEach(model.revokedComputers.indices, id: \.self) { i in
                    Text(L("settings_revokedOne", model.revokedComputers[i]))
                        .font(.subheadline)
                        .listRowBackground(NavideColor.accent.opacity(0.12))
                }
                ForEach(model.pairings, id: \.phoneId) { c in
                    ForEach(c.desktops, id: \.deviceId) { d in
                        HStack {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(d.deviceName).font(.body.weight(.semibold))
                                if model.e2eOld.contains(d.deviceId) {
                                    Text(L("e2e_desktopOld")).font(.footnote).foregroundStyle(.secondary)
                                }
                                if model.e2eKeyChanged.contains(d.deviceId) {
                                    Text(L("e2e_keyChanged")).font(.footnote).foregroundStyle(.secondary)
                                }
                            }
                            if model.pairings.count > 1 {
                                Spacer()
                                Button(L("settings_unpairOne")) { unpairing = c }
                                    .buttonStyle(.borderless)
                                    .foregroundStyle(NavideColor.danger)
                            }
                        }
                    }
                }
                NavigationLink(value: SettingsRoute.pairAnother) {
                    Label(L("settings_pairAnother"), systemImage: "plus")
                }
            } header: {
                Text(L("settings_pairedWith"))
            }
            .id("paired")
            Section {
                Button(L(model.pairings.count > 1 ? "settings_unpairAll" : "settings_unpair"), role: .destructive) {
                    // Unpairing asks first: the only computer as one of several, and all of them at once.
                    if model.pairings.count > 1 { unpairingAll = true }
                    else if let only = model.pairings.first { unpairing = only }
                    else { model.unpairFromPhone() }
                }
                if model.unpairFailed {
                    Text(L("pane_reason_key_unavailable")).font(.footnote).foregroundStyle(NavideColor.danger)
                }
                if let demo = model.demo, !Self.hidesDemoRevoke {
                    Button(L("settings_demoRevoke")) { demo.simulateRevoke() }
                }
            } footer: {
                Text(L("settings_version", (Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String) ?? ""))
            }
        }
        #if DEBUG
        .task {
            guard LaunchOptions.settingsPaired else { return }
            try? await Task.sleep(for: .seconds(LaunchOptions.settingsPairedDelay))
            proxy.scrollTo("paired", anchor: .top)
            if let name = LaunchOptions.unpairOneAsk { unpairing = model.pairings.first { $0.desktops.first?.deviceName == name } }
            if LaunchOptions.unpairAllAsk { unpairingAll = true }
        }
        #endif
        }
        .navigationTitle(L("tabs_settings"))
        .sheet(isPresented: $signingIn) { CloudSignInView() }
        .onAppear(perform: loadMissing)
        #if DEBUG
        .onAppear {
            if LaunchOptions.unpair { LaunchOptions.unpair = false; model.unpairFromPhone() }
            if LaunchOptions.cloudScreen == "signin" { signingIn = true }
        }
        #endif
        .alert(L("settings_unpairOne_confirmTitle", unpairing?.desktops.first?.deviceName ?? ""),
               isPresented: Binding(get: { unpairing != nil }, set: { if !$0 { unpairing = nil } }), presenting: unpairing) { c in
            Button(L("settings_unpairOne_confirm"), role: .destructive) {
                if model.pairings.count > 1 { model.unpairComputer(c.phoneId) } else { model.unpairFromPhone() }
            }
            Button(L("pairing_cancel"), role: .cancel) {}
        } message: { _ in
            Text(L(model.pairings.count > 1 ? "settings_unpairOne_confirmMessage" : "settings_unpairLast_confirmMessage"))
        }
        .alert(L("settings_unpairAll_confirmTitle"), isPresented: $unpairingAll) {
            Button(L("settings_unpairOne_confirm"), role: .destructive) { model.unpairFromPhone() }
            Button(L("pairing_cancel"), role: .cancel) {}
        } message: {
            Text(L("settings_unpairAll_confirmMessage"))
        }
        .onChange(of: model.linkStates) { _, _ in loadMissing() }
        #if DEBUG
        .onChange(of: model.settings.isEmpty) { _, empty in
            guard !empty, let d = model.desktops.first?.deviceId else { return }
            if let set = LaunchOptions.demoSet, model.demo != nil {
                let parts = set.split(separator: "=", maxSplits: 1).map(String.init)
                if parts.count == 2, let n = Int64(parts[1]) { model.setSetting(d, id: parts[0], value: .int(n)) }
            }
            if let set = LaunchOptions.set {
                let parts = set.split(separator: "=", maxSplits: 1).map(String.init)
                if parts.count == 2 {
                    if let b = Bool(parts[1]) { model.setSetting(d, id: parts[0], value: .bool(b)) }
                    else if let n = Int64(parts[1]) { model.setSetting(d, id: parts[0], value: .int(n)) }
                }
            }
            if let target = LaunchOptions.demoShare, model.demo != nil { model.createShareLink(d, target: target) }
            debugSection = LaunchOptions.settingsSection
        }
        .onChange(of: model.confirms.count) { _, _ in
            if LaunchOptions.demoApprove, let card = model.confirms.first { model.answerConfirm(card, .approve) }
            if LaunchOptions.demoReject, let card = model.confirms.first { model.answerConfirm(card, .reject) }
        }
        .navigationDestination(isPresented: Binding(get: { debugSection != nil }, set: { if !$0 { debugSection = nil } })) {
            if let d = model.desktops.first?.deviceId, let s = debugSection {
                SettingsSectionView(deviceId: d, sectionId: s, openList: LaunchOptions.settingsList)
            }
        }
        #endif
    }

    /// Asks each computer for its settings the first time they are needed.
    private func loadMissing() {
        for d in model.desktops where model.settings[d.deviceId] == nil && model.isOnline(d.deviceId) {
            model.loadSettings(d.deviceId)
        }
    }
}

/// Which kinds of news make a banner, a sound and a vibration.
struct NotifyKindsView: View {
    var body: some View {
        List {
            ForEach(NotifyKind.allCases, id: \.self) { NotifyToggle(kind: $0) }
        }
        .navigationTitle(L("settings_local_notification_kinds"))
        .navigationBarTitleDisplayMode(.inline)
    }
}

private struct NotifyToggle: View {
    let kind: NotifyKind
    @AppStorage private var on: Bool

    init(kind: NotifyKind) {
        self.kind = kind
        _on = AppStorage(wrappedValue: true, kind.storageKey)
    }

    var body: some View { Toggle(kind.label, isOn: $on) }
}

/// Reading the panes' replies aloud: on/off, voice, speed, and a preview.
struct ReadAloudView: View {
    @AppStorage(ReplyReader.enabledKey) private var enabled = false
    @AppStorage(ReplyReader.voiceKey) private var voice = ""
    @AppStorage(ReplyReader.rateKey) private var rate = 0.5

    var body: some View {
        let voices = ReplyReader.voices()
        List {
            Toggle(L("settings_local_read_replies_aloud"), isOn: $enabled)
            if enabled {
                Picker(L("settings_local_read_replies_aloud_voice"), selection: $voice) {
                    Text(L("settings_local_language_follow_phone")).tag("")
                    ForEach(voices, id: \.identifier) { Text($0.name).tag($0.identifier) }
                }
                VStack(alignment: .leading) {
                    Text(L("settings_local_read_replies_aloud_rate"))
                    Slider(value: $rate, in: 0...1)
                }
                Button(L("settings_local_read_replies_aloud_preview")) { ReplyReader.shared.speak(L("settings_local_read_replies_aloud_sample")) }
            }
        }
        .navigationTitle(L("settings_local_read_replies_aloud"))
        .navigationBarTitleDisplayMode(.inline)
    }
}
