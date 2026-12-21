import SwiftUI

@main
struct NavideApp: App {
    @State private var model: AppModel
    @State private var cloud: CloudAccount
    @Environment(\.scenePhase) private var scenePhase
    @AppStorage(Appearance.storageKey) private var appearance: Appearance = .system
    @AppStorage(AppLanguage.storageKey) private var language: AppLanguage = .system
    @AppStorage(TextSize.storageKey) private var textSize: TextSize = .system

    init() {
        let store = SecureStore()
        // Before anything reads the Keychain: an app installed again starts unpaired.
        store.clearIfNewInstall(.standard)
        let transport = createTransport()
        #if DEBUG
        if LaunchOptions.freshStart { store.clearCredential() }
        AgentWidgetStore.debugNeedsAnotherComputer = LaunchOptions.needsAnotherComputer
        if let widgets = LaunchOptions.unknownComputerWidgets { AgentWidgetStore().saveUnknownComputerWidgets(widgets) }
        if LaunchOptions.demoStep > 0, let mock = transport as? MockTransport { mock.stepSeconds = LaunchOptions.demoStep }
        if let p = LaunchOptions.demoDesktopProtocol, let mock = transport as? MockTransport { mock.desktopProtocol = Int(p) }
        if let only = LaunchOptions.demoPermissionCards, let mock = transport as? MockTransport { mock.permissionCards = only }
        if let e2e = LaunchOptions.demoE2E, let mock = transport as? MockTransport { mock.e2eDemo = e2e }
        if LaunchOptions.demoNoResult, let mock = transport as? MockTransport { mock.withholdResults = true }
        if LaunchOptions.demoPaired, transport is MockTransport {
            var demo = [Credential(
                phoneId: "mock-phone",
                token: "mock",
                desktops: [PairedDesktop(deviceId: mockOffer.desktopId, deviceName: "Studio Mac", signingKey: mockOffer.desktopKey)]
            )]
            if LaunchOptions.demoE2E == "stripped" || LaunchOptions.demoE2E == "keyChanged" {
                let key = demoEncKey(mockOffer.desktopId)
                demo[0] = Credential(phoneId: "mock-phone", token: "mock",
                                     desktops: [PairedDesktop(deviceId: mockOffer.desktopId, deviceName: "Studio Mac", signingKey: mockOffer.desktopKey,
                                                              e2ePinned: true, desktopEncKey: key.encKey, desktopEncKeyAt: key.encKeyAt)])
            }
            if let name = LaunchOptions.demoSecondComputer {
                demo.append(Credential(phoneId: "mock-phone-2", token: "mock",
                                       desktops: [PairedDesktop(deviceId: "mock-desk-2", deviceName: name, signingKey: mockOffer.desktopKey)]))
            }
            store.savePairings(demo)
        }
        if LaunchOptions.corruptPairings { store.debugCorruptPairings() }
        #endif
        let model = AppModel(transport: transport, store: store)
        #if DEBUG
        if LaunchOptions.widgetNoKey { model.widgetStatus = .noKeyFromAccount }
        if LaunchOptions.resultTimeout > 0 { model.resultTimeoutSeconds = LaunchOptions.resultTimeout }
        if let name = LaunchOptions.demoRevokedOne { model.debugRevoked(name) }
        if let room = LaunchOptions.widgetRoom?.split(separator: " ").map(String.init), room.count >= 4 {
            let n = room.prefix(4).compactMap { Int64($0) }
            if n.count == 4 {
                model.widgetQuota = AgentWidgetQuota(limits: ["widgets": n[1], "storageBytes": n[3]],
                                                     used: ["widgets": n[0], "storageBytes": n[2]], full: Set(room.dropFirst(4)))
            }
        }
        #endif
        _model = State(initialValue: model)
        let server = transport as? ServerTransport
        // The token mobile.hello carries: the sign-in, or one still to be logged out.
        server?.accountToken = { store.loadCloudCredential()?.token ?? store.loadCloudPendingLogout() }
        var cloudTransport: CloudTransport = SessionCloudTransport(server)
        #if DEBUG
        if LaunchOptions.cloud == "fake" { cloudTransport = FakeCloudTransport() }
        if let email = LaunchOptions.cloudSignedIn {
            store.saveCloudCredential(CloudCredential(token: "fake-" + newNonce(), email: email, displayName: String(email.prefix { $0 != "@" })))
        } else if LaunchOptions.cloud == "fake" {
            store.clearCloudCredential()
        }
        #endif
        let account = CloudAccount(transport: cloudTransport, store: store)
        account.forget = { forgetAgentWidgets(store) }
        // A sign-out made offline is finished now if it can be, and on the next session.
        Task { @MainActor in await account.finishLogout() }
        _ = transport.subscribe { event in
            if case .state(.online) = event { Task { @MainActor in await account.finishLogout() } }
        }
        account.signInChanged = { [weak model] in model?.cloudSignInChanged() }
        model.cloudSignedIn = { [weak account] in account?.signedIn ?? false }
        _cloud = State(initialValue: account)
        shareLanguageWithWidgets()
    }

    var body: some Scene {
        WindowGroup {
            RootView()
                .environment(model)
                .environment(cloud)
                .preferredColorScheme(appearance.colorScheme)
                .transformEnvironment(\.dynamicTypeSize) { if let size = textSize.dynamicTypeSize { $0 = size } }
                // Text is looked up when drawn, so a new language redraws everything.
                .id(language)
                .environment(\.locale, language.lproj.map { Locale(identifier: $0) } ?? .current)
                .onChange(of: scenePhase) { _, phase in
                    if phase == .active {
                        // Launched while locked, the first-launch clear could not run; it runs
                        // as soon as the app is in use (reads while locked found nothing to keep).
                        SecureStore().clearIfNewInstall(.standard)
                        model.resume()
                    }
                }
        }
    }
}
