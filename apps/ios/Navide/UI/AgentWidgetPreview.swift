import SwiftUI
import WidgetKit

#if DEBUG
/// Debug only (`-NavideAgentWidgetFixtures <dir>`): every agent widget
/// definition in a folder, drawn at each size it lays out, so the renderer can
/// be screenshotted without adding widgets to the home screen. The drawable
/// ones are also kept in the store, for adding them to the home screen by hand.
struct AgentWidgetPreview: View {
    let directory: URL
    @State private var items: [(name: String, parse: AgentWidgetParse)] = []

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                ForEach(items, id: \.name) { item in
                    VStack(alignment: .leading, spacing: 8) {
                        Text(verbatim: item.name).font(.caption.monospaced()).foregroundStyle(.secondary)
                        faces(item.parse)
                    }
                }
            }
            .padding(.top, 40)
            .padding(.horizontal, 16)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .background(Color(.systemGroupedBackground))
        .onAppear(perform: load)
    }

    @ViewBuilder private func faces(_ parse: AgentWidgetParse) -> some View {
        let now = Int64(Date().timeIntervalSince1970 * 1000)
        let data: WJSON = { if case .widget(let w) = parse { return w.dataInForce(now: now, kvValue: nil) }; return .object([:]) }()
        let sizes: [AgentWidgetSize] = { if case .widget(let w) = parse { return AgentWidgetSize.allCases.filter { w.layouts[$0] != nil } }; return [.small] }()
        HStack(alignment: .top, spacing: 14) {
            ForEach(sizes, id: \.self) { size in
                face(parse, size, data)
            }
        }
    }

    private func face(_ parse: AgentWidgetParse, _ size: AgentWidgetSize, _ data: WJSON) -> some View {
        let (w, h): (CGFloat, CGFloat) = size == .small ? (170, 170) : size == .medium ? (364, 170) : (172, 76)
        let lock = size == .lockRect
        return AgentWidgetView(parse: parse, size: size, data: data)
            .padding(lock ? 4 : 16)
            .frame(width: w, height: h)
            .background(lock ? AnyShapeStyle(Color.black.opacity(0.08)) : AnyShapeStyle(Color(.secondarySystemGroupedBackground)),
                        in: RoundedRectangle(cornerRadius: lock ? 12 : 22))
    }

    private func load() {
        let names = ((try? FileManager.default.contentsOfDirectory(atPath: directory.path)) ?? []).filter { $0.hasSuffix(".json") }.sorted()
        let store = AgentWidgetStore()
        items = names.compactMap { name in
            guard let bytes = try? Data(contentsOf: directory.appendingPathComponent(name)) else { return nil }
            store.save(bytes)
            return (name, parseAgentWidget(bytes))
        }
        WidgetCenter.shared.reloadTimelines(ofKind: AgentWidgetStore.widgetKind)
    }
}
#endif
