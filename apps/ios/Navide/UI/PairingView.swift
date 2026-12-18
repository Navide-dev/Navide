import AVFoundation
import SwiftUI
import UIKit

private enum Step: Equatable {
    case start, scan, contacting
    case waiting(String)
    case error(String)
    /// A navide://pair link waits for the user to choose Connect.
    case confirm(PairOffer)
    /// A pairing started from a link: the user types the digits their computer shows.
    case enterCode(String)
    /// Paired with another computer (named) while the others stay.
    case done(String)
}

private func errorKey(_ code: PairErrorCode) -> String {
    switch code {
    case .rateLimited: return "pairing_error_rate_limited"
    case .invalidCode: return "pairing_error_invalid_code"
    case .expired: return "pairing_error_expired"
    case .timedOut: return "pairing_error_timed_out"
    case .desktopOffline: return "pairing_error_desktop_offline"
    case .rejected: return "pairing_error_rejected"
    case .badProof: return "pairing_error_bad_proof"
    case .badApproval: return "pairing_error_bad_approval"
    case .desktopTooOld: return "pairing_error_desktop_too_old"
    case .network: return "pairing_error_network"
    case .keyUnavailable: return "pairing_error_key_unavailable"
    case .phoneLimit: return "pairing_error_phone_limit"
    }
}

/// "123 456", the way both screens show the six digits.
func groupedCode(_ code: String) -> String { "\(code.prefix(3)) \(code.dropFirst(3))" }

struct PairingView: View {
    @Environment(AppModel.self) private var model
    @Environment(CloudAccount.self) private var cloud
    @Environment(\.dismiss) private var dismiss
    let notice: String?
    /// Opened from a paired phone ("Pair another computer"): the computers already paired stay.
    var another = false
    /// Navide Cloud's account pages, pushed from the account row (signing in needs no computer).
    @State private var cloudPath: [SettingsRoute] = []
    @State private var signingIn = false

    @State private var step: Step = .start
    @State private var session: PairSession?
    @State private var task: Task<Void, Never>?
    @State private var scanned = false
    /// Set for a pairing from a link opened outside the app: the user must type the digits.
    @State private var typed = ""
    @State private var gate: LinkPairingGate?
    @FocusState private var typing: Bool
    @State private var camera = AVCaptureDevice.authorizationStatus(for: .video)

    var body: some View {
        if another {
            pairing
                .navigationTitle(L("pairing_anotherTitle"))
                .navigationBarTitleDisplayMode(.inline)
        } else {
            unpaired
        }
    }

    private var unpaired: some View {
        NavigationStack(path: $cloudPath) {
            pairing
                .toolbar(.hidden, for: .navigationBar)
                .navigationDestination(for: SettingsRoute.self) { route in
                    if route == .cloudDelete { CloudDeleteView() } else { CloudAccountView() }
                }
        }
        .sheet(isPresented: $signingIn) { CloudSignInView() }
        .onChange(of: cloud.signedIn) { _, signedIn in if !signedIn { cloudPath = [] } }
    }

    private var pairing: some View {
        Group {
            if step == .scan && camera == .authorized && hasCamera {
                scanner
            } else {
                ScrollView {
                    VStack(spacing: 18) { content }
                        .padding(28)
                        .frame(maxWidth: .infinity, minHeight: 520)
                }
                .scrollBounceBehavior(.basedOnSize)
            }
        }
        .tint(NavideColor.accent)
        .onDisappear { session?.cancel() }
        .onAppear {
            #if DEBUG
            if LaunchOptions.pairDemo, model.demo != nil, step == .start { begin(mockOffer) }
            if let offer = LaunchOptions.pairOffer, step == .start { begin(offer) }
            switch LaunchOptions.cloudScreen {
            case "signin": signingIn = true
            case "account", "signout": cloudPath = [.cloud]
            case "delete": cloudPath = [.cloud, .cloudDelete]
            default: break
            }
            #endif
            takeLink()
        }
        .onChange(of: model.linkedOffer) { _, _ in takeLink() }
    }

    private var scanner: some View {
        ZStack(alignment: .bottom) {
            QRScanner { data in
                guard !scanned, step == .scan else { return }
                guard let offer = parseOffer(data) else {
                    step = .error(L("pairing_notNavideCode"))
                    return
                }
                scanned = true
                begin(offer)
            }
            .ignoresSafeArea()
            Button(L("pairing_cancel")) { step = .start }
                .buttonStyle(.bordered)
                .controlSize(.large)
                .background(.regularMaterial, in: Capsule())
                .padding(.bottom, 40)
        }
    }

    @ViewBuilder private var content: some View {
        switch step {
        case .start where another:
            para(L("pairing_intro"))
            para(L("pairing_keepsOthers"))
            primary(L("pairing_scan")) {
                scanned = false
                step = .scan
            }
            quiet(L("pairing_cancel")) { dismiss() }
        case .done(let name):
            Image(systemName: "checkmark.circle.fill").font(.system(size: 56)).foregroundStyle(NavideColor.accent)
            title(L("pairing_done", name))
            para(L("pairing_doneKeepsOthers"))
            primary(L("pairing_finish")) { dismiss() }
        case .start:
            title(L("pairing_title"))
            if let notice { para(notice, danger: true) }
            para(L("pairing_intro"))
            primary(L("pairing_scan")) {
                scanned = false
                step = .scan
            }
            if let c = cloud.credential {
                NavigationLink(value: SettingsRoute.cloud) {
                    HStack {
                        Text(verbatim: "Navide Cloud").foregroundStyle(Color.primary)
                        Spacer()
                        Text(verbatim: c.email).foregroundStyle(Color.secondary).lineLimit(1)
                        Image(systemName: "chevron.right").font(.footnote.weight(.semibold)).foregroundStyle(Color(.tertiaryLabel))
                    }
                }
                .buttonStyle(.bordered)
                .tint(.gray)
                .controlSize(.large)
            } else {
                Button { signingIn = true } label: { Text(L("cloud_signIn_title")).frame(maxWidth: .infinity) }
                    .buttonStyle(.bordered)
                    .controlSize(.large)
            }
            if model.demo != nil { quiet(L("pairing_demo")) { begin(mockOffer) } }
        case .scan:
            if hasCamera {
                para(L("pairing_cameraNeeded"))
                primary(L("pairing_allowCamera"), action: askCamera)
            } else {
                // No camera here (the simulator): read the pairing link from the clipboard instead.
                para(L("pairing_noCamera"))
                primary(L("pairing_paste"), action: paste)
            }
            quiet(L("pairing_cancel")) { step = .start }
        case .contacting:
            ProgressView()
            para(L("pairing_connecting"))
        case .waiting(let code):
            title(L("pairing_waitingTitle"))
            Text(groupedCode(code))
                .font(.system(size: 44, weight: .bold).monospacedDigit())
                .kerning(6)
                .accessibilityLabel(code.map(String.init).joined(separator: " "))
            para(L("pairing_waitingBody"))
            ProgressView()
            quiet(L("pairing_cancel"), action: cancel)
        case .enterCode:
            title(L("pairing_enterCode"))
            TextField(L("pairing_codePlaceholder"), text: $typed)
                .keyboardType(.numberPad)
                .textContentType(.oneTimeCode)
                .font(.system(size: 36, weight: .bold).monospacedDigit())
                .multilineTextAlignment(.center)
                .frame(maxWidth: 220)
                .textFieldStyle(.roundedBorder)
                .disabled(gate?.matched == true)
                .focused($typing)
                .onAppear { typing = true }
                .onChange(of: typed) { _, value in checkTyped(value) }
            para(L("pairing_enterCodeBody"))
            if gate?.matched == true { ProgressView() }
            quiet(L("pairing_cancel"), action: cancel)
        case .error(let message):
            para(message, danger: true)
            primary(L("pairing_tryAgain")) { step = .start }
        case .confirm(let offer):
            title(L("pairing_title"))
            Text(offer.displayName)
                .font(.title3.weight(.semibold))
                .multilineTextAlignment(.center)
                .lineLimit(3)
            primary(L("pairing_linkConnect")) {
                scanned = true
                begin(offer, fromLink: true)
            }
            quiet(L("pairing_cancel")) { step = .start }
        }
    }

    private func title(_ text: String) -> some View {
        Text(text).font(.title2.bold()).multilineTextAlignment(.center)
    }

    private func para(_ text: String, danger: Bool = false) -> some View {
        Text(text)
            .font(.body)
            .foregroundStyle(danger ? NavideColor.danger : .secondary)
            .multilineTextAlignment(.center)
    }

    private func primary(_ label: String, action: @escaping () -> Void) -> some View {
        Button(action: action) { Text(label).frame(maxWidth: .infinity) }
            .buttonStyle(.borderedProminent)
            .controlSize(.large)
    }

    private func quiet(_ label: String, action: @escaping () -> Void) -> some View {
        Button(action: action) { Text(label).frame(maxWidth: .infinity) }
            .buttonStyle(.borderless)
            .controlSize(.large)
    }

    private func askCamera() {
        if camera == .denied || camera == .restricted {
            if let url = URL(string: UIApplication.openSettingsURLString) { UIApplication.shared.open(url) }
            return
        }
        AVCaptureDevice.requestAccess(for: .video) { granted in
            DispatchQueue.main.async { camera = granted ? .authorized : .denied }
        }
    }

    private func paste() {
        guard let offer = UIPasteboard.general.string.flatMap({ parseOffer($0.trimmingCharacters(in: .whitespacesAndNewlines)) }) else {
            step = .error(L("pairing_notNavideCode"))
            return
        }
        begin(offer)
    }

    private func begin(_ offer: PairOffer, fromLink: Bool = false) {
        typed = ""
        gate = nil
        task = Task { @MainActor in
            step = .contacting
            do {
                let s = try await model.startPairing(offer)
                session = s
                if fromLink { gate = LinkPairingGate(code: s.code) }
                step = fromLink ? .enterCode(s.code) : .waiting(s.code)
                let credential = try await s.approved()
                session = nil
                // Ended meanwhile (wrong digits, Cancel, left): nothing is stored.
                guard !Task.isCancelled else { return }
                if !fromLink {
                    paired(credential)
                } else if let ready = gate?.approved(credential) {
                    // From a link: stored only once the typed digits matched; a missing gate (the
                    // pairing ended) or unmatched digits never store it.
                    paired(ready)
                }
            } catch is CancellationError {
                session = nil
                gate = nil
            } catch {
                session = nil
                gate = nil
                if Task.isCancelled { return }
                let code = (error as? PairErrorCode) ?? .network
                step = .error(code == .desktopTooOld ? L(errorKey(code), minDesktopVersion) : L(errorKey(code)))
            }
        }
    }

    /// A navide://pair link never pairs on its own: it asks first, and only from the start or an
    /// error, so it cannot take over a scan or a pairing under way (it is dropped then).
    private func takeLink() {
        guard let offer = model.takeLinkedOffer() else { return }
        switch step {
        case .start, .error: step = .confirm(offer)
        default: break
        }
        #if DEBUG
        if LaunchOptions.linkConnect, model.demo != nil, case .confirm(let o) = step { scanned = true; begin(o, fromLink: true) }
        #endif
    }

    private func paired(_ credential: Credential) {
        model.paired(credential)
        if another { step = .done(credential.desktops.first?.deviceName ?? "") }
    }

    private func cancel() {
        session?.cancel()
        task?.cancel()
        gate = nil
        step = .start
    }

    /// Six digits typed: the same as this phone's goes on; anything else ends this pairing.
    private func checkTyped(_ value: String) {
        let digits = value.filter(\.isNumber)
        if digits != value { typed = digits; return }
        switch gate?.type(digits) {
        case .matched:
            if let credential = gate?.release() { paired(credential) }
        case .mismatch:
            session?.cancel()
            task?.cancel()
            gate = nil
            step = .error(L("pairing_codeMismatch"))
        default:
            break
        }
    }
}
