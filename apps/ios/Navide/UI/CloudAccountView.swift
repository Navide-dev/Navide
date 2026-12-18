import SwiftUI

/// Signing in to Navide Cloud, shown as a sheet.
struct CloudSignInView: View {
    @Environment(CloudAccount.self) private var cloud
    @Environment(\.dismiss) private var dismiss
    @State private var email = ""
    @State private var password = ""
    @State private var error: CloudError?

    var body: some View {
        NavigationStack {
            List {
                Section {
                    TextField(L("cloud_email"), text: $email)
                        .textContentType(.username).keyboardType(.emailAddress)
                        .textInputAutocapitalization(.never).autocorrectionDisabled()
                    SecureField(L("cloud_password"), text: $password).textContentType(.password)
                } footer: {
                    if let error {
                        Text(error.message).foregroundStyle(.red)
                    } else {
                        Text(L("cloud_signIn_footer"))
                    }
                }
                Section {
                    Button(action: signIn) {
                        if cloud.busy { ProgressView().frame(maxWidth: .infinity) } else { Text(L("cloud_signIn")).frame(maxWidth: .infinity) }
                    }
                    .disabled(cloud.busy || email.isEmpty || password.isEmpty)
                } footer: {
                    // Opens in the browser, never inside the app.
                    Link(L("cloud_forgotPassword"), destination: passwordResetURL)
                        .font(.subheadline)
                        .tint(NavideColor.accent)
                        .frame(maxWidth: .infinity, minHeight: 44)
                }
            }
            .navigationTitle(L("cloud_signIn_title"))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button(L("pairing_cancel")) { dismiss() } } }
        }
        #if DEBUG
        .onAppear {
            if let fill = LaunchOptions.cloudSignInFill?.split(separator: " ", maxSplits: 1), fill.count == 2 {
                email = String(fill[0])
                password = String(fill[1])
                signIn()
            }
        }
        #endif
    }

    private func signIn() {
        Task {
            do {
                try await cloud.signIn(email: email.trimmingCharacters(in: .whitespaces), password: password)
                dismiss()
            } catch {
                self.error = (error as? CloudError) ?? .unreachable
            }
        }
    }
}

/// Settings → Navide Cloud, when signed in.
struct CloudAccountView: View {
    @Environment(CloudAccount.self) private var cloud
    @State private var askSignOut = false

    var body: some View {
        List {
            Section {
                LabeledContent(L("cloud_account")) { Text(verbatim: cloud.credential?.email ?? "") }
                LabeledContent(L("cloud_name")) { Text(verbatim: cloud.credential?.displayName ?? "") }
            }
            Section {
                Button(L("cloud_signOut"), role: .destructive) { askSignOut = true }
                    .disabled(cloud.busy)
            } footer: {
                Text(L("cloud_signOut_footer"))
            }
            Section {
                NavigationLink(value: SettingsRoute.cloudDelete) { Text(L("cloud_delete")).foregroundStyle(.red) }
            }
        }
        .navigationTitle(Text(verbatim: "Navide Cloud"))
        .navigationBarTitleDisplayMode(.inline)
        .confirmationDialog(L("cloud_signOut_confirmTitle"), isPresented: $askSignOut, titleVisibility: .visible) {
            Button(L("cloud_signOut"), role: .destructive) { Task { await cloud.signOut() } }
        } message: {
            Text(L("cloud_signOut_confirmMessage"))
        }
        #if DEBUG
        .onAppear { if LaunchOptions.cloudScreen == "signout" { askSignOut = true } }
        #endif
    }
}

/// Settings → Navide Cloud → Delete account.
struct CloudDeleteView: View {
    @Environment(CloudAccount.self) private var cloud
    @State private var password = ""
    @State private var error: CloudError?

    var body: some View {
        List {
            Section {
                SecureField(L("cloud_password"), text: $password).textContentType(.password)
            } header: {
                Text(L("cloud_delete_header"))
            } footer: {
                VStack(alignment: .leading, spacing: 6) {
                    if let error { Text(error == .rejected ? L("cloud_error_wrongPassword") : error.message).foregroundStyle(.red) }
                    Text(L("cloud_delete_footer"))
                }
            }
            Section {
                Button(role: .destructive) {
                    Task {
                        do { try await cloud.deleteAccount(password: password) } catch { self.error = (error as? CloudError) ?? .unreachable }
                    }
                } label: {
                    if cloud.busy { ProgressView().frame(maxWidth: .infinity) } else { Text(L("cloud_delete_button")).frame(maxWidth: .infinity) }
                }
                .disabled(cloud.busy || password.isEmpty)
            }
        }
        .navigationTitle(L("cloud_delete"))
        .navigationBarTitleDisplayMode(.inline)
    }
}
