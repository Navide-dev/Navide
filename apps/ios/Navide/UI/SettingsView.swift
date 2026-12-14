import SwiftUI

struct SettingsView: View {
    @Environment(AppModel.self) private var model
    @AppStorage(Appearance.storageKey) private var appearance: Appearance = .system

    var body: some View {
        List {
            if model.demo != nil {
                Section { } footer: { Text(L("settings_demoMode")) }
            }
            Section {
                ForEach(model.credential?.desktops ?? [], id: \.deviceId) { d in
                    Text(d.deviceName).font(.body.weight(.semibold))
                }
            } header: {
                Text(L("settings_pairedWith"))
            } footer: {
                Text(L("settings_unpairHint"))
            }
            Section {
                Picker(L("settings_appearance"), selection: $appearance) {
                    ForEach(Appearance.allCases, id: \.self) { Text($0.label).tag($0) }
                }
            }
            Section {
                Button(L("settings_unpair"), role: .destructive) { model.unpair() }
                if let demo = model.demo {
                    Button(L("settings_demoRevoke")) { demo.simulateRevoke() }
                }
            } footer: {
                Text(L("settings_version", (Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String) ?? ""))
            }
        }
        .navigationTitle(L("tabs_settings"))
    }
}
