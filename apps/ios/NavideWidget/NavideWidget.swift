import SwiftUI
import WidgetKit


struct SnapshotProvider: TimelineProvider {
    func placeholder(in context: Context) -> SnapshotEntry { SnapshotEntry(date: .now, snapshot: .sample) }

    func getSnapshot(in context: Context, completion: @escaping (SnapshotEntry) -> Void) {
        let s = WidgetSnapshot.load()
        completion(SnapshotEntry(date: .now, snapshot: context.isPreview && !s.paired ? .sample : s))
    }

    /// The app reloads the timeline when the panes change; nothing to schedule here.
    func getTimeline(in context: Context, completion: @escaping (Timeline<SnapshotEntry>) -> Void) {
        completion(Timeline(entries: [SnapshotEntry(date: .now, snapshot: WidgetSnapshot.load())], policy: .never))
    }
}

struct PanesWidget: Widget {
    var body: some WidgetConfiguration {
        StaticConfiguration(kind: WidgetSnapshot.widgetKind, provider: SnapshotProvider()) { entry in
            FamilyReader(entry: entry)
        }
        .configurationDisplayName(WL("widget_name"))
        .description(WL("widget_description"))
        .supportedFamilies([.systemSmall, .systemMedium, .accessoryCircular, .accessoryRectangular, .accessoryInline])
    }
}

/// Reads the family WidgetKit chose and hands it to the shared view.
private struct FamilyReader: View {
    @Environment(\.widgetFamily) private var family
    let entry: SnapshotEntry
    var body: some View { PanesWidgetView(entry: entry, family: family) }
}

@main
struct NavideWidgetBundle: WidgetBundle {
    var body: some Widget {
        PanesWidget()
        AgentWidget()
    }
}
