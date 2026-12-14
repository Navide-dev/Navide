import AVFoundation
import SwiftUI
import UIKit

private enum Step: Equatable {
    case start, scan, contacting
    case waiting(String)
    case error(String)
    /// A navide://pair link waits for the user to choose Connect.
    case confirm(PairOffer)
}

private func errorKey(_ code: PairErrorCode) -> String {
    switch code {
    case .rateLimited: return "pairing_error_rate_limited"
    case .invalidCode: return "pairing_error_invalid_code"
    case .expired: return "pairing_error_expired"
    case .timedOut: return "pairing_error_timed_out"
    case .desktopOffline: return "pairing_error_desktop_offline"
    case .rejected: return "pairing_error_rejected"
    case .badApproval: return "pairing_error_bad_approval"
    case .network: return "pairing_error_network"
    case .keyUnavailable: return "pairing_error_key_unavailable"
    }
}

/// "123 456", the way both screens show the six digits.
func groupedCode(_ code: String) -> String { "\(code.prefix(3)) \(code.dropFirst(3))" }

struct PairingView: View {
    @Environment(AppModel.self) private var model
    let notice: String?

    @State private var step: Step = .start
    @State private var session: PairSession?
    @State private var task: Task<Void, Never>?
    @State private var scanned = false
    @State private var camera = AVCaptureDevice.authorizationStatus(for: .video)

    var body: some View {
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
        case .start:
            title(L("pairing_title"))
            if let notice { para(notice, danger: true) }
            para(L("pairing_intro"))
            primary(L("pairing_scan")) {
                scanned = false
                step = .scan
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
                begin(offer)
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

    private func begin(_ offer: PairOffer) {
        task = Task { @MainActor in
            step = .contacting
            do {
                let s = try await model.startPairing(offer)
                session = s
                step = .waiting(s.code)
                let credential = try await s.approved()
                session = nil
                model.paired(credential)
            } catch is CancellationError {
                session = nil
            } catch {
                session = nil
                if Task.isCancelled { return }
                step = .error(L(errorKey((error as? PairErrorCode) ?? .network)))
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
    }

    private func cancel() {
        session?.cancel()
        task?.cancel()
        step = .start
    }
}
