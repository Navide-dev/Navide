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
        let id: String? = { switch parse { case .widget(let w): return w.id; case .needsUpdate(let id, _): return id; case .invalid: return nil } }()
        return AgentWidgetView(parse: parse, size: size, data: data, anotherComputer: AgentWidgetStore().needsAnotherComputer(),
                               unknownComputer: id.map { AgentWidgetStore().unknownComputerWidgets()[$0] != nil } ?? false)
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

#if DEBUG
/// Debug only (`-NavideSeedAgentWidgets <dir>`): the store holds exactly the
/// definitions in that folder, as if `by` had published them a few minutes apart.
func seedAgentWidgets(_ directory: URL, by: String?) {
    let store = AgentWidgetStore()
    for w in HeldAgentWidget.all(store) { store.remove(w.id) }
    let names = ((try? FileManager.default.contentsOfDirectory(atPath: directory.path)) ?? []).filter { $0.hasSuffix(".json") }.sorted()
    let now = Int64(Date().timeIntervalSince1970 * 1000)
    for (i, name) in names.enumerated() {
        guard let bytes = try? Data(contentsOf: directory.appendingPathComponent(name)) else { continue }
        store.save(bytes, meta: AgentWidgetMeta(by: by, agent: "release · codex", updatedAt: now - Int64([3, 12, 40, 58, 120][i % 5]) * 60_000))
    }
    WidgetCenter.shared.reloadTimelines(ofKind: AgentWidgetStore.widgetKind)
}
#endif
