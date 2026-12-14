import SwiftUI
import WidgetKit

struct SnapshotEntry: TimelineEntry {
    let date: Date
    let snapshot: WidgetSnapshot
}

/// The localization folder for the language picked in the app, or nil to follow the phone.
func widgetLproj() -> String? {
    switch UserDefaults(suiteName: WidgetSnapshot.appGroup)?.string(forKey: WidgetSnapshot.languageKey) {
    case "en-US": return "en"
    case "zh-TW": return "zh-Hant"
    default: return nil
    }
}

private func widgetBundle() -> Bundle {
    guard let lproj = widgetLproj(), let path = Bundle.main.path(forResource: lproj, ofType: "lproj"), let b = Bundle(path: path) else { return .main }
    return b
}

/// Widget text, from Widget.xcstrings (compiled into the app and the widget), in the app's language.
func WL(_ key: String, _ args: String...) -> String {
    let format = NSLocalizedString(key, tableName: "Widget", bundle: widgetBundle(), comment: "")
    return args.isEmpty ? format : String(format: format, arguments: args.map { $0 as CVarArg })
}

func widgetColor(_ s: WidgetSnapshot.State) -> Color {
    switch s {
    case .busy: return Color(red: 0x2F / 255, green: 0x6F / 255, blue: 0xED / 255)
    case .attention: return Color(red: 0xD9 / 255, green: 0x77 / 255, blue: 0x06 / 255)
    case .idle: return Color(red: 0x4B / 255, green: 0x9E / 255, blue: 0x5F / 255)
    case .offline: return .secondary
    }
}

func widgetKindText(_ k: WidgetSnapshot.Kind?) -> String { WL(k == .question ? "panes_hasQuestion" : "panes_needsApproval") }

extension WidgetSnapshot {
    /// Fictional panes for the widget gallery.
    static var sample: WidgetSnapshot {
        WidgetSnapshot(paired: true, deviceName: "Studio Mac", panes: [
            Pane(key: "1", name: "Refactor", workspace: "demo-site", state: .attention, awaitingKind: .permission),
            Pane(key: "2", name: "Release notes", workspace: "demo-site", state: .attention, awaitingKind: .question),
            Pane(key: "3", name: "Docs writer", workspace: "sample-app", state: .busy, awaitingKind: nil),
            Pane(key: "4", name: "API tests", workspace: "sample-app", state: .idle, awaitingKind: nil),
        ], updatedAt: Int64(Date().timeIntervalSince1970 * 1000))
    }

    var updatedText: String {
        let f = DateFormatter()
        f.dateStyle = .none
        f.timeStyle = .short
        if let lproj = widgetLproj() { f.locale = Locale(identifier: lproj) }
        return WL("widget_updated", f.string(from: Date(timeIntervalSince1970: Double(updatedAt) / 1000)))
    }
}

/// The widget's face for one family. The family is a parameter (not read from the
/// environment) so the app can render the same views for a preview.
struct PanesWidgetView: View {
    let entry: SnapshotEntry
    let family: WidgetFamily

    var body: some View {
        let s = entry.snapshot
        Group {
            if !s.paired {
                unpaired
            } else {
                switch family {
                case .accessoryCircular: circular(s)
                case .accessoryRectangular: rectangular(s)
                case .accessoryInline: Text("\(WL("panes_state_attention")) \(s.waiting.count)")
                case .systemMedium: medium(s)
                default: small(s)
                }
            }
        }
        .widgetURL(s.waiting.count == 1 ? WidgetLink.url(paneKey: s.waiting[0].key) : WidgetLink.home)
        .containerBackground(.fill.tertiary, for: .widget)
    }

    @ViewBuilder private var unpaired: some View {
        switch family {
        case .accessoryCircular: Image(systemName: "iphone.and.arrow.forward")
        case .accessoryInline: Text(WL("widget_unpaired"))
        default:
            Text(WL("widget_unpaired")).font(.footnote).foregroundStyle(.secondary).multilineTextAlignment(.center)
        }
    }

    private func counts(_ s: WidgetSnapshot) -> some View {
        HStack(spacing: 8) {
            Label("\(s.count(.busy))", systemImage: "circle.fill").foregroundStyle(widgetColor(.busy))
            Label("\(s.count(.idle))", systemImage: "circle.fill").foregroundStyle(widgetColor(.idle))
        }
        .font(.caption2)
        .labelStyle(CompactLabel())
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("\(WL("panes_state_busy")) \(s.count(.busy)), \(WL("panes_state_idle")) \(s.count(.idle))")
    }

    private func small(_ s: WidgetSnapshot) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(WL("panes_state_attention")).font(.caption.weight(.semibold)).foregroundStyle(widgetColor(.attention))
            Text("\(s.waiting.count)").font(.system(size: 44, weight: .bold).monospacedDigit())
            Spacer(minLength: 0)
            counts(s)
            Text(s.updatedText).font(.caption2).foregroundStyle(.secondary)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func medium(_ s: WidgetSnapshot) -> some View {
        HStack(alignment: .top, spacing: 16) {
            small(s).frame(width: 110)
            VStack(alignment: .leading, spacing: 6) {
                if s.waiting.isEmpty {
                    Text(WL("widget_allClear")).font(.footnote).foregroundStyle(.secondary)
                }
                ForEach(s.waiting.prefix(3), id: \.key) { p in
                    Link(destination: WidgetLink.url(paneKey: p.key) ?? WidgetLink.home) {
                        VStack(alignment: .leading, spacing: 1) {
                            Text(p.name).font(.subheadline.weight(.semibold)).lineLimit(1)
                            Text(widgetKindText(p.awaitingKind)).font(.caption).foregroundStyle(widgetColor(.attention)).lineLimit(1)
                        }
                    }
                }
                Spacer(minLength: 0)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    private func rectangular(_ s: WidgetSnapshot) -> some View {
        VStack(alignment: .leading, spacing: 1) {
            Text("\(WL("panes_state_attention")) \(s.waiting.count)").font(.headline)
            if let first = s.waiting.first {
                Text("\(first.name) · \(widgetKindText(first.awaitingKind))").font(.caption).lineLimit(1)
            } else {
                Text(WL("widget_allClear")).font(.caption).lineLimit(1)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func circular(_ s: WidgetSnapshot) -> some View {
        ZStack {
            AccessoryWidgetBackground()
            VStack(spacing: 0) {
                Text("\(s.waiting.count)").font(.title2.bold().monospacedDigit())
                Image(systemName: "hand.raised.fill").font(.caption2)
            }
        }
        .accessibilityLabel("\(WL("panes_state_attention")) \(s.waiting.count)")
    }
}

private struct CompactLabel: LabelStyle {
    func makeBody(configuration: Configuration) -> some View {
        HStack(spacing: 3) {
            configuration.icon.font(.system(size: 6))
            configuration.title.foregroundStyle(.primary)
        }
    }
}

