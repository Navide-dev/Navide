import SwiftUI
import WidgetKit

#if DEBUG
/// Debug only (`-NavideWidgetPreview YES`): the widget faces for the live
/// demo panes, drawn at their real sizes, so they can be screenshotted
/// without adding widgets to the home screen.
struct WidgetPreview: View {
    @Environment(AppModel.self) private var model

    var body: some View {
        let entry = SnapshotEntry(date: .now, snapshot: widgetSnapshot(roster: model.roster, paired: true))
        let empty = SnapshotEntry(date: .now, snapshot: .unpaired)
        ScrollView {
            VStack(spacing: 20) {
                HStack(spacing: 20) {
                    face(entry, .systemSmall, 170, 170)
                    face(empty, .systemSmall, 170, 170)
                }
                face(entry, .systemMedium, 364, 170)
                HStack(spacing: 20) {
                    face(entry, .accessoryCircular, 76, 76)
                    face(entry, .accessoryRectangular, 172, 76)
                }
                face(entry, .accessoryInline, 300, 26)
            }
            .padding(.top, 40)
            .frame(maxWidth: .infinity)
        }
        .background(Color(.systemGroupedBackground))
    }

    private func face(_ entry: SnapshotEntry, _ family: WidgetFamily, _ w: CGFloat, _ h: CGFloat) -> some View {
        let accessory = family == .accessoryCircular || family == .accessoryRectangular || family == .accessoryInline
        return PanesWidgetView(entry: entry, family: family)
            .padding(accessory ? 4 : 16)
            .frame(width: w, height: h)
            .background(accessory ? AnyShapeStyle(Color.black.opacity(0.08)) : AnyShapeStyle(Color(.secondarySystemGroupedBackground)),
                        in: RoundedRectangle(cornerRadius: accessory ? (family == .accessoryCircular ? 38 : 12) : 22))
    }
}
#endif
