import SwiftUI

@main
struct NavideApp: App {
    @State private var model: AppModel
    @Environment(\.scenePhase) private var scenePhase
    @AppStorage(Appearance.storageKey) private var appearance: Appearance = .system
    @AppStorage(AppLanguage.storageKey) private var language: AppLanguage = .system
    @AppStorage(TextSize.storageKey) private var textSize: TextSize = .system

    init() {
        let store = SecureStore()
        let transport = createTransport()
        #if DEBUG
        if LaunchOptions.freshStart { store.clearCredential() }
        if LaunchOptions.demoStep > 0, let mock = transport as? MockTransport { mock.stepSeconds = LaunchOptions.demoStep }
        if LaunchOptions.demoPaired, transport is MockTransport {
            store.saveCredential(Credential(
                phoneId: "mock-phone",
                token: "mock",
                desktops: [PairedDesktop(deviceId: mockOffer.desktopId, deviceName: "Studio Mac", signingKey: mockOffer.desktopKey)]
            ))
        }
        #endif
        _model = State(initialValue: AppModel(transport: transport, store: store))
        shareLanguageWithWidgets()
    }

    var body: some Scene {
        WindowGroup {
            RootView()
                .environment(model)
                .preferredColorScheme(appearance.colorScheme)
                .transformEnvironment(\.dynamicTypeSize) { if let size = textSize.dynamicTypeSize { $0 = size } }
                // Text is looked up when drawn, so a new language redraws everything.
                .id(language)
                .environment(\.locale, language.lproj.map { Locale(identifier: $0) } ?? .current)
                .onChange(of: scenePhase) { _, phase in
                    if phase == .active { model.resume() }
                }
        }
    }
}
