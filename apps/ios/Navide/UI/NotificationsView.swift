import SwiftUI

func eventTitle(_ e: PaneEvent) -> String {
    switch e.kind {
    case .done: return L("notifications_done", e.paneName)
    case .approval: return L("notifications_approval", e.paneName)
    case .question: return L("notifications_question", e.paneName)
    }
}

func eventWhere(_ e: PaneEvent) -> String { L("notifications_where", e.workspace, e.deviceName) }

private func eventColor(_ e: PaneEvent) -> Color { e.kind == .done ? NavideColor.idle : NavideColor.attention }

private struct EventRow: View {
    let event: PaneEvent
    let meta: String

    var body: some View {
        HStack(spacing: 12) {
            RoundedRectangle(cornerRadius: 2).fill(eventColor(event)).frame(width: 4)
            VStack(alignment: .leading, spacing: 2) {
                Text(eventTitle(event)).font(.subheadline.weight(.semibold)).foregroundStyle(.primary)
                Text(meta).font(.footnote).foregroundStyle(.secondary)
            }
            Spacer(minLength: 0)
        }
        .fixedSize(horizontal: false, vertical: true)
    }
}

struct NotificationsView: View {
    @Environment(AppModel.self) private var model
    let onOpen: (String) -> Void

    var body: some View {
        List {
            Section {
                if model.events.isEmpty {
                    Text(L("notifications_empty"))
                        .foregroundStyle(.secondary)
                        .frame(maxWidth: .infinity)
                        .multilineTextAlignment(.center)
                        .listRowBackground(Color.clear)
                        .padding(.top, 32)
                }
                ForEach(model.events) { e in
                    Button { onOpen(e.paneKey) } label: {
                        EventRow(event: e, meta: "\(eventWhere(e)) · \(timeText(e.at))")
                    }
                    .foregroundStyle(.primary)
                }
            } header: {
                Text(L("notifications_openWhileRunning")).textCase(nil)
            }
        }
        .navigationTitle(L("tabs_notifications"))
    }

    private func timeText(_ at: Int64) -> String {
        let f = DateFormatter()
        f.locale = appLocale
        f.dateStyle = .none
        f.timeStyle = .medium
        return f.string(from: Date(timeIntervalSince1970: Double(at) / 1000))
    }
}

/// A short banner at the top while the app is open.
struct EventBanner: View {
    let event: PaneEvent
    let onTap: () -> Void

    var body: some View {
        Button(action: onTap) {
            EventRow(event: event, meta: eventWhere(event))
                .padding(14)
                .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 14))
                .shadow(color: .black.opacity(0.15), radius: 8, y: 2)
        }
        .buttonStyle(.plain)
    }
}
