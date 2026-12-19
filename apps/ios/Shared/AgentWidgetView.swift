import SwiftUI
import WidgetKit

/// Draws an agent widget's layout for one size. Progress and charts are
/// shapes, so they look the same in the app, on the home screen and on the
/// lock screen; the gauge is the system's.
struct AgentWidgetView: View {
    let parse: AgentWidgetParse?
    let size: AgentWidgetSize?
    let data: WJSON
    /// A newer key epoch has waited a day for its key: the content may be out of date.
    var resync = false
    /// Every computer this phone paired with left the account: pair with another one.
    var anotherComputer = false
    /// Signed by a computer this phone has not paired with: pair with it.
    var unknownComputer = false

    var body: some View {
        if anotherComputer {
            stateNotice(WL("agent_anotherComputer_title"), WL("agent_anotherComputer_body"), icon: "exclamationmark.triangle")
        } else if resync {
            stateNotice(WL("agent_resync_title"), WL("agent_resync_body"), icon: "arrow.triangle.2.circlepath")
        } else if unknownComputer {
            stateNotice(WL("agent_unknownComputerTitle"), WL("agent_unknownComputerBody"), icon: "exclamationmark.triangle")
        } else {
            face
        }
    }

    @ViewBuilder private func stateNotice(_ title: String, _ body: String, icon: String) -> some View {
        if size == .lockRect {
            Label(title, systemImage: icon)
                .font(.headline)
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .leading)
        } else {
            VStack(spacing: 6) {
                Image(systemName: icon).font(.title2).foregroundStyle(.secondary)
                Text(title).font(.headline)
                Text(body).font(.caption).foregroundStyle(.secondary).multilineTextAlignment(.center)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    @ViewBuilder private var face: some View {
        switch parse {
        case .widget(let w)?:
            if let size, let layout = w.layouts[size] {
                AgentNodeView(node: layout, data: data, row: nil)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                notice(WL("agent_noSize"))
            }
        case .needsUpdate?: notice(WL("agent_needsUpdate"))
        case .invalid?: notice(WL("agent_invalid"))
        case nil: notice(WL("agent_choose"))
        }
    }

    private func notice(_ text: String) -> some View {
        Text(text).font(.footnote).foregroundStyle(.secondary).multilineTextAlignment(.center)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

/// The size a widget family draws.
func agentWidgetSize(_ family: WidgetFamily) -> AgentWidgetSize? {
    switch family {
    case .systemSmall: return .small
    case .systemMedium: return .medium
    case .accessoryRectangular: return .lockRect
    default: return nil
    }
}

func agentWidgetColor(_ c: WColor) -> Color {
    switch c {
    case .default: return .primary
    case .secondary: return .secondary
    case .accent: return Color(red: 0x2F / 255, green: 0x6F / 255, blue: 0xED / 255)
    case .success: return Color(red: 0x4B / 255, green: 0x9E / 255, blue: 0x5F / 255)
    case .warning: return Color(red: 0xD9 / 255, green: 0x77 / 255, blue: 0x06 / 255)
    case .danger: return Color(red: 0xDC / 255, green: 0x26 / 255, blue: 0x26 / 255)
    }
}

private func wFont(_ s: WTextStyle) -> Font {
    switch s {
    case .title: return .title2.weight(.bold)
    case .headline: return .headline
    case .body: return .subheadline
    case .caption: return .caption
    case .footnote: return .caption2
    }
}

private func gap(_ s: WSpacing) -> CGFloat {
    switch s { case .none: return 0; case .s: return 4; case .m: return 8; case .l: return 14 }
}

private func agentWidgetLocale() -> Locale {
    widgetLproj().map(Locale.init(identifier:)) ?? .current
}

/// A number as the widget shows it, in the app's language.
func agentWidgetNumber(_ n: Double, _ format: WNumberFormat, decimals: Int, unit: String?) -> String {
    let locale = agentWidgetLocale()
    let text: String
    switch format {
    case .plain: text = n.formatted(.number.precision(.fractionLength(decimals)).locale(locale))
    case .percent: text = n.formatted(.percent.precision(.fractionLength(decimals)).locale(locale))
    case .compact: text = n.formatted(.number.notation(.compactName).precision(.fractionLength(0...max(decimals, 1))).locale(locale))
    case .duration:
        text = Duration.seconds(max(n, 0)).formatted(.units(allowed: [.hours, .minutes, .seconds], width: .abbreviated, maximumUnitCount: 2).locale(locale))
    }
    guard let unit, !unit.isEmpty else { return text }
    return "\(text) \(unit)"
}

private struct AgentNodeView: View {
    let node: WNode
    let data: WJSON
    let row: WJSON?

    private func string(_ v: WValue<String>) -> String? {
        switch v {
        case .literal(let s): return s
        case .bound(let p):
            switch p.resolve(data: data, row: row) {
            case .string(let s)?: return String(s.prefix(AgentWidgetLimits.string))
            case .number(let n)?: return agentWidgetNumber(n, .plain, decimals: n == n.rounded() ? 0 : 2, unit: nil)
            default: return nil
            }
        }
    }

    private func number(_ v: WValue<Double>) -> Double? {
        switch v {
        case .literal(let n): return n
        case .bound(let p): return p.resolve(data: data, row: row)?.number
        }
    }

    private func numbers(_ v: WValue<[Double]>) -> [Double]? {
        switch v {
        case .literal(let a): return a
        case .bound(let p):
            guard let a = p.resolve(data: data, row: row)?.array, (2...AgentWidgetLimits.chartValues).contains(a.count) else { return nil }
            let n = a.compactMap(\.number)
            return n.count == a.count ? n : nil
        }
    }

    var body: some View {
        switch node {
        case .stack(let axis, let children, let spacing, let align):
            stack(axis, children, gap(spacing), align)
        case .spacer:
            Spacer(minLength: 0)
        case .divider:
            Divider()
        case .text(let v, let style, let color, let lines, let align):
            if let s = string(v) {
                Text(verbatim: s).font(wFont(style)).foregroundStyle(agentWidgetColor(color)).lineLimit(lines)
                    .multilineTextAlignment(align == .center ? .center : align == .end ? .trailing : .leading)
            }
        case .number(let v, let format, let decimals, let unit, let style, let color):
            if let n = number(v) {
                Text(verbatim: agentWidgetNumber(n, format, decimals: decimals, unit: unit))
                    .font(wFont(style).monospacedDigit()).foregroundStyle(agentWidgetColor(color)).lineLimit(1).minimumScaleFactor(0.6)
            }
        case .icon(let symbol, let size, let color):
            Image(systemName: symbol)
                .font(size == .s ? .caption : size == .l ? .title : .body)
                .foregroundStyle(agentWidgetColor(color))
                .accessibilityHidden(true)
        case .badge(let v, let color):
            if let s = string(v) {
                Text(verbatim: s).font(.caption2.weight(.semibold)).lineLimit(1)
                    .padding(.horizontal, 6).padding(.vertical, 2)
                    .foregroundStyle(.white)
                    .background(agentWidgetColor(color == .default ? .accent : color), in: Capsule())
            }
        case .progress(let v, let circular, let color):
            if let n = number(v) {
                AgentProgress(value: min(max(n, 0), 1), circular: circular, color: agentWidgetColor(color == .default ? .accent : color))
            }
        case .gauge(let v, let lo, let hi, let label, let color):
            if let n = number(v) {
                Gauge(value: min(max(n, lo), hi), in: lo...hi) {
                    if let label { Text(verbatim: label) }
                } currentValueLabel: {
                    Text(verbatim: agentWidgetNumber(n, .plain, decimals: n == n.rounded() ? 0 : 1, unit: nil))
                }
                .gaugeStyle(.accessoryCircular)
                .tint(agentWidgetColor(color == .default ? .accent : color))
            }
        case .chart(let bars, let v, let lo, let hi, let color):
            if let values = numbers(v) {
                AgentChart(values: values, bars: bars, lo: lo, hi: hi, color: agentWidgetColor(color == .default ? .accent : color))
            }
        case .list(let path, let item, let max):
            if let rows = path.resolve(data: data, row: row)?.array {
                VStack(alignment: .leading, spacing: 4) {
                    ForEach(Array(rows.prefix(max).enumerated()), id: \.offset) { _, r in
                        AgentNodeView(node: item, data: data, row: r)
                    }
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                .clipped()
            }
        }
    }

    @ViewBuilder
    private func stack(_ axis: WNode.Axis, _ children: [WNode], _ spacing: CGFloat, _ align: WAlign) -> some View {
        switch axis {
        case .v:
            VStack(alignment: align == .start ? .leading : align == .end ? .trailing : .center, spacing: spacing) { each(children) }
                .frame(maxWidth: .infinity, alignment: align == .start ? .leading : align == .end ? .trailing : .center)
        case .h:
            HStack(alignment: align == .start ? .top : align == .end ? .bottom : .center, spacing: spacing) { each(children) }
        case .z:
            ZStack(alignment: align == .start ? .topLeading : align == .end ? .bottomTrailing : .center) { each(children) }
        }
    }

    private func each(_ children: [WNode]) -> some View {
        ForEach(Array(children.enumerated()), id: \.offset) { _, c in AgentNodeView(node: c, data: data, row: row) }
    }
}

private struct AgentProgress: View {
    let value: Double
    let circular: Bool
    let color: Color

    var body: some View {
        if circular {
            ZStack {
                Circle().stroke(color.opacity(0.2), lineWidth: 6)
                Circle().trim(from: 0, to: value).stroke(color, style: StrokeStyle(lineWidth: 6, lineCap: .round)).rotationEffect(.degrees(-90))
            }
            .aspectRatio(1, contentMode: .fit)
            .frame(maxWidth: 56, maxHeight: 56)
            .accessibilityValue(Text(verbatim: agentWidgetNumber(value, .percent, decimals: 0, unit: nil)))
        } else {
            GeometryReader { g in
                ZStack(alignment: .leading) {
                    Capsule().fill(color.opacity(0.2))
                    Capsule().fill(color).frame(width: g.size.width * value)
                }
            }
            .frame(height: 6)
            .accessibilityValue(Text(verbatim: agentWidgetNumber(value, .percent, decimals: 0, unit: nil)))
        }
    }
}

/// A line or bar chart with no axes or labels.
private struct AgentChart: View {
    let values: [Double]
    let bars: Bool
    let lo: Double?
    let hi: Double?
    let color: Color

    var body: some View {
        // Bars stand on zero unless a value goes below it.
        let low = lo ?? Swift.min(values.min() ?? 0, bars ? 0 : .infinity)
        let high = Swift.max(hi ?? values.max() ?? 1, low)
        let span = high - low
        let y = { (v: Double) -> Double in span == 0 ? 0.5 : (min(max(v, low), high) - low) / span }
        GeometryReader { g in
            if bars {
                HStack(alignment: .bottom, spacing: Swift.max(1, g.size.width / Double(values.count) * 0.25)) {
                    ForEach(Array(values.enumerated()), id: \.offset) { _, v in
                        RoundedRectangle(cornerRadius: 2).fill(color).frame(height: Swift.max(2, g.size.height * y(v)))
                    }
                }
                .frame(maxHeight: .infinity, alignment: .bottom)
            } else {
                Path { p in
                    for (i, v) in values.enumerated() {
                        let pt = CGPoint(x: g.size.width * Double(i) / Double(values.count - 1), y: g.size.height * (1 - y(v)))
                        if i == 0 { p.move(to: pt) } else { p.addLine(to: pt) }
                    }
                }
                .stroke(color, style: StrokeStyle(lineWidth: 2, lineCap: .round, lineJoin: .round))
            }
        }
        .frame(minHeight: 24)
        .accessibilityHidden(true)
    }
}
