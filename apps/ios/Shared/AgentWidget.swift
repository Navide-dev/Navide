import Foundation

/// An agent widget: a home-screen widget an agent on the computer described as
/// data (protocol.md, "Agent widgets"). The phone draws it with its own views
/// and never runs, loads or opens anything a definition names. What it does not
/// recognise it leaves out; a definition over any limit is not drawn at all.

/// A JSON value as received, without loss.
indirect enum WJSON: Equatable {
    case null, bool(Bool), number(Double), string(String), array([WJSON]), object([String: WJSON])

    init(_ any: Any) {
        switch any {
        case let n as NSNumber where CFGetTypeID(n) == CFBooleanGetTypeID(): self = .bool(n.boolValue)
        case let n as NSNumber: self = .number(n.doubleValue)
        case let s as String: self = .string(s)
        case let a as [Any]: self = .array(a.map(WJSON.init))
        case let o as [String: Any]: self = .object(o.mapValues(WJSON.init))
        default: self = .null
        }
    }

    var string: String? { if case .string(let s) = self { return s }; return nil }
    var number: Double? { if case .number(let n) = self { return n }; return nil }
    var int: Int? { number.flatMap { $0 == $0.rounded() && abs($0) < 1e15 ? Int($0) : nil } }
    var array: [WJSON]? { if case .array(let a) = self { return a }; return nil }
    var object: [String: WJSON]? { if case .object(let o) = self { return o }; return nil }
    subscript(_ key: String) -> WJSON? { object?[key] }
}

/// The sizes a definition may lay out.
enum AgentWidgetSize: String, CaseIterable {
    case small, medium, lockRect
}

/// Where a bound value comes from: `$` (the data in force) or `@` (a list row),
/// then `.name` and `[n]` steps.
struct WPath: Equatable {
    enum Root { case data, row }
    enum Step: Equatable { case key(String), index(Int) }
    let root: Root
    let steps: [Step]

    /// Parses `^[$@](\.[A-Za-z_][A-Za-z0-9_]{0,39}|\[[0-9]{1,2}\]){0,6}$`, or nil.
    init?(_ text: String) {
        var chars = Substring(text)
        guard let first = chars.popFirst(), first == "$" || first == "@" else { return nil }
        root = first == "$" ? .data : .row
        var steps: [Step] = []
        while let c = chars.popFirst() {
            if c == "." {
                let name = chars.prefix { $0.isASCII && ($0.isLetter || $0.isNumber || $0 == "_") }
                guard let head = name.first, head.isLetter || head == "_", name.count <= 40 else { return nil }
                steps.append(.key(String(name)))
                chars = chars.dropFirst(name.count)
            } else if c == "[" {
                let digits = chars.prefix { $0.isASCII && $0.isNumber }
                guard (1...2).contains(digits.count), chars.dropFirst(digits.count).first == "]", let n = Int(digits) else { return nil }
                steps.append(.index(n))
                chars = chars.dropFirst(digits.count + 1)
            } else {
                return nil
            }
        }
        guard steps.count <= 6 else { return nil }
        self.steps = steps
    }

    func resolve(data: WJSON, row: WJSON?) -> WJSON? {
        var v: WJSON? = root == .data ? data : row
        for step in steps {
            switch step {
            case .key(let k): v = v?[k]
            case .index(let i): v = v?.array.flatMap { i < $0.count ? $0[i] : nil }
            }
        }
        return v
    }
}

/// A literal or a bound value.
enum WValue<T: Equatable>: Equatable {
    case literal(T)
    case bound(WPath)
}

enum WColor: String { case `default`, secondary, accent, success, warning, danger }
enum WTextStyle: String { case title, headline, body, caption, footnote }
enum WAlign: String { case start, center, end }
enum WSpacing: String { case none, s, m, l }
enum WNumberFormat: String { case plain, percent, compact, duration }

/// The icon set (protocol.md, "Icons"), by name, as SF Symbols.
let agentWidgetIcons: [String: String] = [
    "check": "checkmark.circle", "cross": "xmark.circle", "warning": "exclamationmark.triangle", "info": "info.circle",
    "clock": "clock", "calendar": "calendar", "bolt": "bolt", "flame": "flame", "star": "star", "heart": "heart",
    "bell": "bell", "chart": "chart.bar", "list": "list.bullet", "terminal": "terminal", "cloud": "cloud",
    "download": "arrow.down.circle", "upload": "arrow.up.circle", "play": "play.circle", "pause": "pause.circle",
    "stop": "stop.circle", "person": "person", "folder": "folder", "cpu": "cpu", "battery": "battery.75percent",
]

indirect enum WNode: Equatable {
    enum Axis { case v, h, z }
    case stack(Axis, [WNode], WSpacing, WAlign)
    case spacer
    case divider
    case text(WValue<String>, WTextStyle, WColor, lines: Int, WAlign)
    case number(WValue<Double>, WNumberFormat, decimals: Int, unit: String?, WTextStyle, WColor)
    case icon(symbol: String, size: WSpacing, WColor)
    case badge(WValue<String>, WColor)
    case progress(WValue<Double>, circular: Bool, WColor)
    case gauge(WValue<Double>, min: Double, max: Double, label: String?, WColor)
    case chart(bars: Bool, WValue<[Double]>, min: Double?, max: Double?, WColor)
    case list(WPath, item: WNode, max: Int)
}

struct AgentWidgetDefinition: Equatable {
    let id: String
    let title: String
    let layouts: [AgentWidgetSize: WNode]
    let data: WJSON
    let dataRef: String?
    let timeline: [(at: Int64, data: WJSON)]
    /// Where a tap on the whole widget leads (always a navide:// route).
    let route: URL

    static func == (a: Self, b: Self) -> Bool {
        a.id == b.id && a.title == b.title && a.layouts == b.layouts && a.data == b.data && a.dataRef == b.dataRef
            && a.timeline.map(\.at) == b.timeline.map(\.at) && a.timeline.map(\.data) == b.timeline.map(\.data) && a.route == b.route
    }

    /// The data the layouts bind to at `now`: the last timeline entry that has
    /// begun, else the key-value value, else `data`.
    func dataInForce(now: Int64, kvValue: WJSON?) -> WJSON {
        if let entry = timeline.last(where: { $0.at <= now }) { return entry.data }
        return kvValue ?? data
    }
}

/// What a definition turned into on the phone.
enum AgentWidgetParse: Equatable {
    case widget(AgentWidgetDefinition)
    /// A newer format than this app draws.
    case needsUpdate(id: String, title: String)
    /// Over a limit, or not a definition at all: drawn as nothing.
    case invalid(String)
}

enum AgentWidgetLimits {
    static let definitionBytes = 32 * 1024
    static let dataBytes = 16 * 1024
    static let timelineBytes = 32 * 1024
    static let timelineEntries = 24
    static let nodesPerLayout = 50
    /// The account's widget limit, and so the most widgets kept as waiting for a computer to be paired.
    static let unknownComputerWidgets = 50
    static let depth = 6
    static let string = 200
    static let title = 40
    static let short = 8
    static let children = 12
    static let listRows = 10
    static let chartValues = 30
    static let widgetsPerAccount = 50
}

/// A widget id as the format allows it; nothing else is ever used as a file name.
/// How long (ms) widgets keep their last content after a newer key epoch shows up with no grant for it.
let agentWidgetResyncAfter: Int64 = 24 * 60 * 60 * 1000

func isAgentWidgetId(_ id: String) -> Bool { id.range(of: "^[a-z0-9][a-z0-9-]{0,39}$", options: .regularExpression) != nil }

func parseAgentWidget(_ bytes: Data) -> AgentWidgetParse {
    guard bytes.count <= AgentWidgetLimits.definitionBytes else { return .invalid("too_large") }
    guard let any = try? JSONSerialization.jsonObject(with: bytes), case .object(let o) = WJSON(any) else { return .invalid("not_json") }
    return AgentWidgetParser().definition(o)
}

private struct AgentWidgetParser {
    private struct Over: Error { let code: String }

    func definition(_ o: [String: WJSON]) -> AgentWidgetParse {
        guard let id = o["id"]?.string, isAgentWidgetId(id) else { return .invalid("bad_id") }
        guard let title = o["title"]?.string, (1...AgentWidgetLimits.title).contains(title.count), plain(title) else { return .invalid("bad_title") }
        guard let v = o["v"]?.int, v >= 1 else { return .invalid("bad_version") }
        if v > 1 { return .needsUpdate(id: id, title: title) }
        do {
            var layouts: [AgentWidgetSize: WNode] = [:]
            for (key, value) in o["layouts"]?.object ?? [:] {
                guard let size = AgentWidgetSize(rawValue: key) else { continue }
                var count = 0
                try check(value, depth: 1, count: &count)
                if let node = node(value) { layouts[size] = node }
            }
            guard !layouts.isEmpty else { return .invalid("no_layout") }
            let data = o["data"]?.object.map(WJSON.object) ?? .object([:])
            guard size(data) <= AgentWidgetLimits.dataBytes else { return .invalid("too_large") }
            var timeline: [(at: Int64, data: WJSON)] = []
            if let entries = o["timeline"]?.array {
                guard entries.count <= AgentWidgetLimits.timelineEntries, size(.array(entries)) <= AgentWidgetLimits.timelineBytes else { return .invalid("too_large") }
                for e in entries {
                    guard let at = e["at"]?.int.map(Int64.init), let d = e["data"]?.object, timeline.last.map({ $0.at < at }) ?? true else { return .invalid("bad_timeline") }
                    guard size(.object(d)) <= AgentWidgetLimits.dataBytes else { return .invalid("too_large") }
                    timeline.append((at, .object(d)))
                }
            }
            let dataRef = o["dataRef"]?.string.flatMap { $0.range(of: "^kv:[a-z0-9][a-z0-9._/-]{0,63}$", options: .regularExpression) != nil ? $0 : nil }
            let route = o["tap"]?["route"]?.string.flatMap(agentWidgetRoute) ?? URL(string: "navide://widget/\(id)")!
            return .widget(AgentWidgetDefinition(id: id, title: title, layouts: layouts, data: data, dataRef: dataRef, timeline: timeline, route: route))
        } catch let over as Over {
            return .invalid(over.code)
        } catch {
            return .invalid("bad_request")
        }
    }

    /// The limits that keep a whole widget from being drawn: size of the tree and of its strings and arrays.
    private func check(_ v: WJSON, depth: Int, count: inout Int) throws {
        guard case .object(let o) = v else { return }
        count += 1
        guard count <= AgentWidgetLimits.nodesPerLayout else { throw Over(code: "too_many_nodes") }
        guard depth <= AgentWidgetLimits.depth else { throw Over(code: "too_deep") }
        for (key, value) in o {
            switch (key, value) {
            case (_, .string(let s)):
                let limit = key == "unit" || key == "label" ? AgentWidgetLimits.short : AgentWidgetLimits.string
                guard s.count <= limit, plain(s) else { throw Over(code: "too_large") }
            case ("children", .array(let a)):
                guard a.count <= AgentWidgetLimits.children else { throw Over(code: "too_many_nodes") }
                for c in a { try check(c, depth: depth + 1, count: &count) }
            case ("item", _):
                try check(value, depth: depth + 1, count: &count)
            case ("values", .array(let a)):
                guard a.count <= AgentWidgetLimits.chartValues else { throw Over(code: "too_large") }
            case ("max", .number(let n)) where o["type"]?.string == "list":
                guard n <= Double(AgentWidgetLimits.listRows) else { throw Over(code: "too_large") }
            default:
                break
            }
        }
    }

    /// One node, or nil to leave it out.
    private func node(_ v: WJSON) -> WNode? {
        guard let o = v.object, let type = o["type"]?.string else { return nil }
        let color = o["color"]?.string.flatMap(WColor.init) ?? .default
        let style = o["style"]?.string.flatMap(WTextStyle.init) ?? .body
        switch type {
        case "vstack", "hstack", "zstack":
            let children = (o["children"]?.array ?? []).compactMap(node)
            guard !children.isEmpty else { return nil }
            let axis: WNode.Axis = type == "vstack" ? .v : type == "hstack" ? .h : .z
            return .stack(axis, children, o["spacing"]?.string.flatMap(WSpacing.init) ?? .s, o["align"]?.string.flatMap(WAlign.init) ?? .center)
        case "spacer": return .spacer
        case "divider": return .divider
        case "text":
            guard let value = text(o) else { return nil }
            let lines = min(max(o["lines"]?.int ?? 1, 1), 3)
            return .text(value, style, color, lines: lines, o["align"]?.string.flatMap(WAlign.init) ?? .start)
        case "number":
            guard let value = number(o) else { return nil }
            let decimals = min(max(o["decimals"]?.int ?? 0, 0), 2)
            return .number(value, o["format"]?.string.flatMap(WNumberFormat.init) ?? .plain, decimals: decimals, unit: o["unit"]?.string, style, color)
        case "icon":
            guard let symbol = o["name"]?.string.flatMap({ agentWidgetIcons[$0] }) else { return nil }
            return .icon(symbol: symbol, size: o["size"]?.string.flatMap(WSpacing.init) ?? .m, color)
        case "badge":
            return text(o).map { .badge($0, color) }
        case "progress":
            return number(o).map { .progress($0, circular: o["variant"]?.string == "circular", color) }
        case "gauge":
            guard let value = number(o) else { return nil }
            let lo = o["min"]?.number ?? 0, hi = o["max"]?.number ?? 1
            guard lo < hi else { return nil }
            return .gauge(value, min: lo, max: hi, label: o["label"]?.string, color)
        case "chart":
            guard let kind = o["kind"]?.string, kind == "line" || kind == "bar" else { return nil }
            let values: WValue<[Double]>
            if let path = bindOnly(o) {
                values = .bound(path)
            } else if let a = o["values"]?.array, a.count >= 2, o["bind"] == nil {
                let numbers = a.compactMap(\.number)
                guard numbers.count == a.count else { return nil }
                values = .literal(numbers)
            } else {
                return nil
            }
            return .chart(bars: kind == "bar", values, min: o["min"]?.number, max: o["max"]?.number, color)
        case "list":
            guard let path = o["bind"]?.string.flatMap(WPath.init), let item = o["item"].flatMap(node) else { return nil }
            return .list(path, item: item, max: min(max(o["max"]?.int ?? AgentWidgetLimits.listRows, 1), AgentWidgetLimits.listRows))
        default:
            return nil
        }
    }

    /// `text` or `bind`, exactly one.
    private func text(_ o: [String: WJSON]) -> WValue<String>? {
        switch (o["text"], o["bind"]) {
        case (.string(let s)?, nil): return .literal(s)
        case (nil, .string(let b)?): return WPath(b).map(WValue.bound)
        default: return nil
        }
    }

    /// `value` or `bind`, exactly one.
    private func number(_ o: [String: WJSON]) -> WValue<Double>? {
        switch (o["value"], o["bind"]) {
        case (.number(let n)?, nil): return .literal(n)
        case (nil, .string(let b)?): return WPath(b).map(WValue.bound)
        default: return nil
        }
    }

    private func bindOnly(_ o: [String: WJSON]) -> WPath? {
        guard o["values"] == nil else { return nil }
        return o["bind"]?.string.flatMap(WPath.init)
    }

    private func plain(_ s: String) -> Bool {
        !s.unicodeScalars.contains { ($0.value < 0x20 && $0 != "\n") || $0.value == 0x7F }
    }

    private func size(_ v: WJSON) -> Int {
        (try? JSONSerialization.data(withJSONObject: any(v)).count) ?? Int.max
    }

    private func any(_ v: WJSON) -> Any {
        switch v {
        case .null: return NSNull()
        case .bool(let b): return b
        case .number(let n): return n
        case .string(let s): return s
        case .array(let a): return a.map(any)
        case .object(let o): return o.mapValues(any)
        }
    }
}

/// The routes a widget may lead to (protocol.md, "Tap"), or nil.
func agentWidgetRoute(_ text: String) -> URL? {
    guard text.range(of: "^navide://(panes|notifications|pane/(?:[A-Za-z0-9._~-]|%[0-9A-Fa-f]{2}){1,1024}|widget/[a-z0-9][a-z0-9-]{0,39})$",
                     options: .regularExpression) != nil, let url = URL(string: text) else { return nil }
    if text.hasPrefix("navide://pane/"), WidgetLink.paneKey(from: url) == nil { return nil }
    return url
}

/// What the phone knows about a widget beyond its definition.
struct AgentWidgetMeta: Codable, Equatable {
    /// The computer that published it (`deviceId`).
    var by: String?
    /// The pane and CLI that made it, as the computer reported them.
    var agent: String?
    /// When it last changed, in ms.
    var updatedAt: Int64 = Int64(Date().timeIntervalSince1970 * 1000)
}

/// The agent widgets this phone holds, in the shared app-group container, one
/// file per widget as received, plus the key-value values they read. Written
/// by the app, read by the widget extension.
struct AgentWidgetStore {
    static let widgetKind = "AgentWidget"
    let directory: URL?

    init(directory: URL? = FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: WidgetSnapshot.appGroup)?
        .appendingPathComponent("agent-widgets", isDirectory: true)) {
        self.directory = directory
    }

    /// Each widget's files live in a folder of their own, apart from the store's
    /// other files: any id that fits the pattern is valid, `kv-values` too.
    private var widgetsDirectory: URL? { directory?.appendingPathComponent("widgets", isDirectory: true) }
    private func file(_ id: String) -> URL? { isAgentWidgetId(id) ? widgetsDirectory?.appendingPathComponent("\(id).json") : nil }
    private func metaFile(_ id: String) -> URL? { isAgentWidgetId(id) ? widgetsDirectory?.appendingPathComponent("\(id).meta") : nil }
    private func dataFile(_ id: String) -> URL? { isAgentWidgetId(id) ? widgetsDirectory?.appendingPathComponent("\(id).data") : nil }
    private var kvFile: URL? { directory?.appendingPathComponent("kv-values.json") }
    private var resyncFile: URL? { directory?.appendingPathComponent("resync-since") }
    private var anotherComputerFile: URL? { directory?.appendingPathComponent("needs-another-computer") }
    private var unknownComputersFile: URL? { directory?.appendingPathComponent("unknown-computers.json") }

    /// Every widget held, in title order, with how each parsed.
    func all() -> [AgentWidgetParse] {
        guard let directory = widgetsDirectory, let names = try? FileManager.default.contentsOfDirectory(atPath: directory.path) else { return [] }
        return names.filter { $0.hasSuffix(".json") }.sorted()
            .compactMap { name in (try? Data(contentsOf: directory.appendingPathComponent(name))).map { withData($0, String(name.dropLast(5))) } }
            .map(parseAgentWidget)
    }

    func load(_ id: String) -> AgentWidgetParse? {
        guard let url = file(id), let bytes = try? Data(contentsOf: url) else { return nil }
        return parseAgentWidget(withData(bytes, id))
    }

    /// The definition with `data` replaced by the latest data update, if one arrived after it.
    private func withData(_ bytes: Data, _ id: String) -> Data {
        guard let url = dataFile(id), let data = try? Data(contentsOf: url),
              let value = try? JSONSerialization.jsonObject(with: data),
              var o = (try? JSONSerialization.jsonObject(with: bytes)) as? [String: Any] else { return bytes }
        o["data"] = value
        return (try? JSONSerialization.data(withJSONObject: o)) ?? bytes
    }

    /// Keeps a widget's latest data update (the JSON text of its `data` object);
    /// a newer definition replaces it.
    func saveData(_ id: String, _ data: Data) {
        guard let directory = widgetsDirectory, let url = dataFile(id) else { return }
        try? FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        try? data.write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }

    /// Since when (ms) the phone has known of a newer key epoch it holds no grant for; nil when none.
    func resyncSince() -> Int64? {
        resyncFile.flatMap { try? String(contentsOf: $0, encoding: .utf8) }.flatMap { Int64($0) }
    }

    func saveResyncSince(_ since: Int64?) {
        guard let directory, let url = resyncFile else { return }
        guard let since else { try? FileManager.default.removeItem(at: url); return }
        try? FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        try? Data(String(since).utf8).write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }

    #if DEBUG
    /// Debug only (`-NavideNeedsAnotherComputer YES`): this launch of the app waits for another computer,
    /// held in memory and never written to the app group, so the next launch starts as before.
    static var debugNeedsAnotherComputer = false
    #endif

    /// Every computer this phone paired with left the account: the widgets wait for another one to be paired.
    func needsAnotherComputer() -> Bool {
        #if DEBUG
        if Self.debugNeedsAnotherComputer { return true }
        #endif
        return anotherComputerFile.map { FileManager.default.fileExists(atPath: $0.path) } ?? false
    }

    func saveNeedsAnotherComputer(_ needs: Bool) {
        guard let directory, let url = anotherComputerFile else { return }
        guard needs else { try? FileManager.default.removeItem(at: url); return }
        try? FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        try? Data().write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }

    /// Widgets signed by a computer this phone has not paired with: the deviceId that signed each, by widget id.
    func unknownComputerWidgets() -> [String: String] {
        guard let url = unknownComputersFile, let data = try? Data(contentsOf: url) else { return [:] }
        return (try? JSONDecoder().decode([String: String].self, from: data)) ?? [:]
    }

    func saveUnknownComputerWidgets(_ widgets: [String: String]) {
        guard let directory, let url = unknownComputersFile else { return }
        guard !widgets.isEmpty, let data = try? JSONEncoder().encode(widgets) else { try? FileManager.default.removeItem(at: url); return }
        try? FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        try? data.write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }

    /// The computers that signed widgets this phone has not paired with, once each, in order.
    func unknownComputers() -> [String] { Array(Set(unknownComputerWidgets().values)).sorted() }

    /// When the widgets start saying they need to sync again; nil when they need not.
    func resyncFrom() -> Date? {
        resyncSince().map { Date(timeIntervalSince1970: Double($0 + agentWidgetResyncAfter) / 1000) }
    }

    /// Replaces every key-value value the widgets read, by key (without `kv:`).
    func saveKVValues(_ values: [String: Any]) {
        guard let directory, let url = kvFile, let data = try? JSONSerialization.data(withJSONObject: values) else { return }
        try? FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        try? data.write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }

    /// Keeps a definition that parses as a widget or a newer version; returns false otherwise or when full.
    @discardableResult
    func save(_ bytes: Data, meta: AgentWidgetMeta = AgentWidgetMeta()) -> Bool {
        let id: String
        switch parseAgentWidget(bytes) {
        case .widget(let w): id = w.id
        case .needsUpdate(let i, _): id = i
        case .invalid: return false
        }
        guard let directory = widgetsDirectory, let url = file(id) else { return false }
        let exists = FileManager.default.fileExists(atPath: url.path)
        if !exists && all().count >= AgentWidgetLimits.widgetsPerAccount { return false }
        try? FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        guard (try? bytes.write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])) != nil else { return false }
        if let d = dataFile(id) { try? FileManager.default.removeItem(at: d) }
        saveMeta(id, meta)
        return true
    }

    func saveMeta(_ id: String, _ meta: AgentWidgetMeta) {
        guard let m = metaFile(id), let data = try? JSONEncoder().encode(meta) else { return }
        try? data.write(to: m, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }

    /// Who made a widget and when it last changed, as far as this phone knows.
    func meta(_ id: String) -> AgentWidgetMeta? {
        guard let url = metaFile(id), let data = try? Data(contentsOf: url) else { return nil }
        return try? JSONDecoder().decode(AgentWidgetMeta.self, from: data)
    }

    func remove(_ id: String) {
        for url in [file(id), metaFile(id), dataFile(id)].compactMap({ $0 }) { try? FileManager.default.removeItem(at: url) }
    }

    func kvValue(_ ref: String?) -> WJSON? {
        guard let ref, let url = kvFile, let bytes = try? Data(contentsOf: url),
              let any = try? JSONSerialization.jsonObject(with: bytes) else { return nil }
        return WJSON(any)[String(ref.dropFirst("kv:".count))]
    }
}
