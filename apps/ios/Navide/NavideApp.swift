import SwiftUI

@main
struct NavideApp: App {
    @State private var model: AppModel
    @Environment(\.scenePhase) private var scenePhase
    @AppStorage(Appearance.storageKey) private var appearance: Appearance = .system

    init() {
        let store = SecureStore()
        if LaunchOptions.freshStart { store.clearCredential() }
        let transport = createTransport()
        if LaunchOptions.demoStep > 0, let mock = transport as? MockTransport { mock.stepSeconds = LaunchOptions.demoStep }
        if LaunchOptions.demoPaired, transport is MockTransport {
            store.saveCredential(Credential(
                phoneId: "mock-phone",
                token: "mock",
                desktops: [PairedDesktop(deviceId: mockOffer.desktopId, deviceName: "Studio Mac", signingKey: mockOffer.desktopKey)]
            ))
        }
        _model = State(initialValue: AppModel(transport: transport, store: store))
    }

    var body: some Scene {
        WindowGroup {
            RootView()
                .environment(model)
                .preferredColorScheme(appearance.colorScheme)
                .onChange(of: scenePhase) { _, phase in
                    if phase == .active { model.resume() }
                }
        }
    }
}
