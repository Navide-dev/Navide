import AppIntents
import SwiftUI
import WidgetKit

/// One agent widget the user can pick when editing the widget.
struct AgentWidgetEntity: AppEntity {
    let id: String
    let title: String

    static let typeDisplayRepresentation = TypeDisplayRepresentation(name: LocalizedStringResource("agent_pick", table: "Widget"))
    static let defaultQuery = AgentWidgetQuery()
    var displayRepresentation: DisplayRepresentation { DisplayRepresentation(title: "\(title)") }
}

struct AgentWidgetQuery: EntityQuery {
    private func held() -> [AgentWidgetEntity] {
        AgentWidgetStore().all().compactMap {
            switch $0 {
            case .widget(let w): return AgentWidgetEntity(id: w.id, title: w.title)
            case .needsUpdate(let id, let title): return AgentWidgetEntity(id: id, title: title)
            case .invalid: return nil
            }
        }
    }

    func entities(for identifiers: [String]) async throws -> [AgentWidgetEntity] {
        // A widget placed earlier and now signed by a computer not paired keeps its place (it is not
        // offered for picking, see suggestedEntities).
        let held = held(), heldIds = Set(held.map(\.id))
        let waiting = AgentWidgetStore().unknownComputerWidgets().keys.filter { !heldIds.contains($0) }.sorted()
            .map { AgentWidgetEntity(id: $0, title: WL("agent_unknownComputerTitle")) }
        return (held + waiting).filter { identifiers.contains($0.id) }
    }

    func suggestedEntities() async throws -> [AgentWidgetEntity] { held() }
}

struct SelectAgentWidget: WidgetConfigurationIntent {
    static let title = LocalizedStringResource("agent_pick", table: "Widget")
    @Parameter(title: LocalizedStringResource("agent_pick", table: "Widget"))
    var widget: AgentWidgetEntity?
}

struct AgentEntry: TimelineEntry {
    let date: Date
    let parse: AgentWidgetParse?
    let data: WJSON
    var resync = false
    var anotherComputer = false
    var unknownComputer = false
}

struct AgentProvider: AppIntentTimelineProvider {
    func placeholder(in context: Context) -> AgentEntry { AgentEntry(date: .now, parse: nil, data: .object([:])) }

    func snapshot(for configuration: SelectAgentWidget, in context: Context) async -> AgentEntry {
        entries(for: configuration).first ?? placeholder(in: context)
    }

    /// One entry now and one for each timeline entry still to come; the app
    /// reloads the timeline when a widget or its data changes.
    func timeline(for configuration: SelectAgentWidget, in context: Context) async -> Timeline<AgentEntry> {
        Timeline(entries: entries(for: configuration), policy: .never)
    }

    private func entries(for configuration: SelectAgentWidget) -> [AgentEntry] {
        let store = AgentWidgetStore()
        // Every computer this phone paired with left the account: its widgets were dropped, so each one
        // says what to do instead of sitting empty.
        if store.needsAnotherComputer() { return [AgentEntry(date: .now, parse: nil, data: .object([:]), anotherComputer: true)] }
        // Signed by a computer this phone has not paired with (so not held here): it asks to be
        // paired instead, until the resync notice (which comes first) is due.
        if let id = configuration.widget?.id, store.unknownComputerWidgets()[id] != nil {
            let pair = AgentEntry(date: .now, parse: nil, data: .object([:]), unknownComputer: true)
            guard let from = store.resyncFrom() else { return [pair] }
            let resync = AgentEntry(date: max(from, .now), parse: nil, data: .object([:]), resync: true)
            return from <= .now ? [resync] : [pair, resync]
        }
        guard let id = configuration.widget?.id, let parse = store.load(id) else {
            return [AgentEntry(date: .now, parse: nil, data: .object([:]))]
        }
        guard case .widget(let w) = parse else { return [AgentEntry(date: .now, parse: parse, data: .object([:]))] }
        let now = Int64(Date().timeIntervalSince1970 * 1000)
        let kv = store.kvValue(w.dataRef)
        let first = AgentEntry(date: .now, parse: parse, data: w.dataInForce(now: now, kvValue: kv))
        let later = w.timeline.filter { $0.at > now }.map {
            AgentEntry(date: Date(timeIntervalSince1970: Double($0.at) / 1000), parse: parse, data: $0.data)
        }
        // From a day after a newer key epoch showed up with no key for it, every entry says so.
        guard let from = store.resyncFrom() else { return [first] + later }
        let resync = AgentEntry(date: max(from, .now), parse: parse, data: .object([:]), resync: true)
        return from <= .now ? [resync] : ([first] + later).filter { $0.date < from } + [resync]
    }
}

struct AgentWidget: Widget {
    var body: some WidgetConfiguration {
        AppIntentConfiguration(kind: AgentWidgetStore.widgetKind, intent: SelectAgentWidget.self, provider: AgentProvider()) { entry in
            AgentFamilyReader(entry: entry)
        }
        .configurationDisplayName(WL("agent_widget_name"))
        .description(WL("agent_widget_description"))
        .supportedFamilies([.systemSmall, .systemMedium, .accessoryRectangular])
    }
}

private struct AgentFamilyReader: View {
    @Environment(\.widgetFamily) private var family
    let entry: AgentEntry

    var body: some View {
        AgentWidgetView(parse: entry.parse, size: agentWidgetSize(family), data: entry.data, resync: entry.resync,
                        anotherComputer: entry.anotherComputer, unknownComputer: entry.unknownComputer)
            .widgetURL(route)
            .containerBackground(.fill.tertiary, for: .widget)
    }

    private var route: URL? {
        if entry.unknownComputer { return WidgetLink.pairAnother }
        if case .widget(let w) = entry.parse { return w.route }
        return nil
    }
}
