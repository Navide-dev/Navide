import SwiftUI
import UniformTypeIdentifiers

// The computer's settings on the phone: one page per section, rows by type.

/// A value with its unit, worded for the phone.
func settingText(_ value: SettingValue, _ item: SettingItem) -> String {
    switch value {
    case .null: return item.type == .int || item.type == .limit ? L("settings_noLimit") : L("settings_none")
    case .bool(let b): return b ? L("settings_on") : L("settings_off")
    case .int(let i):
        let n = String(i)
        guard let unit = item.unit else { return n }
        let key = "settings_unit_\(unit)"
        let format = L(key)
        return format == key ? "\(n) \(unit)" : L(key, n)
    case .string(let s): return (item.options + item.words).first { $0.value == s }?.label ?? s
    case .strings(let l): return l.joined(separator: ", ")
    }
}

private let refusedReasons: Set<String> = ["read_only", "unknown", "invalid_value", "blocked", "no_window", "stale", "rate_limited", "bad_signature"]

/// The line under a row after a change or an action, or nil when there is nothing to say.
func settingResultText(_ r: SettingsResult) -> String? {
    switch r.state {
    case "pending": return L("settings_state_pending")
    case "needs_confirm": return L("settings_state_needsConfirm")
    case "applied", "unchanged", "approved": return nil
    case "done", "started": return r.message ?? L("settings_state_done")
    case "offline": return L("settings_state_offline")
    case "rejected": return L("settings_state_rejected")
    case "expired": return L("settings_state_expired")
    case "gone": return L("settings_state_gone")
    default:
        if r.reason == keyUnavailableReason { return L("pane_reason_key_unavailable") }
        if let reason = r.reason, refusedReasons.contains(reason) { return L("settings_reason_\(reason)") }
        if r.reason == "changed" { return L("settings_reason_changed") }
        return L("settings_state_failed")
    }
}

/// Whether that line reports something that did not happen: shown in red.
func settingResultFailed(_ r: SettingsResult) -> Bool {
    !["pending", "needs_confirm", "applied", "unchanged", "approved", "done", "started"].contains(r.state)
}

/// The line under a row, red when it did not go through.
struct SettingResultLine: View {
    let result: SettingsResult
    var body: some View {
        if let text = settingResultText(result) {
            Text(text).font(.footnote).foregroundStyle(settingResultFailed(result) ? NavideColor.danger : .secondary)
        }
    }
}

/// A change waiting for the user's decision: the same card the private chat would get.
struct ConfirmCardView: View {
    @Environment(AppModel.self) private var model
    let card: ConfirmCard
    /// Items the user unticked on a selectable card; every item starts ticked.
    @State private var unticked: Set<String> = []

    var body: some View {
        let result = model.settingResults[card.confirmId]
        let sending = result?.state == "pending"
        let picked = card.items.map(\.value).filter { !unticked.contains($0) }
        if card.noticeOnly {
            NoticeCardView(card: card, result: result)
        } else {
            VStack(alignment: .leading, spacing: 8) {
                if let by = card.wording.requestedByLine {
                    Text(by).font(.footnote.weight(.semibold)).foregroundStyle(NavideColor.accent)
                }
                Text(card.title).font(.headline)
                if !card.body.isEmpty { Text(card.body).font(.subheadline).foregroundStyle(.secondary) }
                if let destination = card.wording.destinationLine {
                    Text(destination)
                        .font(.system(.subheadline, design: .monospaced))
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(10)
                        .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 8))
                }
                ForEach(Array(card.items.enumerated()), id: \.offset) { _, item in
                    if card.selectable {
                        let on = !unticked.contains(item.value)
                        Button {
                            if on { unticked.insert(item.value) } else { unticked.remove(item.value) }
                        } label: {
                            HStack(alignment: .firstTextBaseline, spacing: 8) {
                                Image(systemName: on ? "checkmark.circle.fill" : "circle")
                                    .foregroundStyle(on ? Color.accentColor : .secondary)
                                Text(item.label).font(.subheadline).foregroundStyle(on ? .primary : .secondary).strikethrough(!on)
                            }
                        }
                        .buttonStyle(.plain)
                        .accessibilityAddTraits(on ? .isSelected : [])
                    } else {
                        Text(item.label).font(.subheadline)
                    }
                }
                if let warning = card.wording.warning { WarningBox(warning: warning) }
                let approve = card.approveText(ticked: picked.count,
                                               fallback: unticked.isEmpty ? L("settings_confirm_approve") : L("settings_confirm_approveSome", String(picked.count)))
                if card.wording.present {
                    CardButton(label: approve, primary: true, tint: card.redApprove ? NavideColor.danger : nil) {
                        model.answerConfirm(card, .approve, selected: unticked.isEmpty ? nil : picked)
                    }
                    .disabled(sending || !card.canApprove(unticked: unticked))
                    CardButton(label: card.rejectText(fallback: L("settings_confirm_reject")), primary: false) { model.answerConfirm(card, .reject) }
                        .disabled(sending)
                } else {
                    // A card from a computer that sends none of the new fields looks as before.
                    HStack {
                        Button(L("settings_confirm_reject")) { model.answerConfirm(card, .reject) }
                            .buttonStyle(.bordered)
                        Button(approve) {
                            model.answerConfirm(card, .approve, selected: unticked.isEmpty ? nil : picked)
                        }
                        .buttonStyle(.borderedProminent)
                        .tint(card.destructive ? .red : nil)
                        .disabled(!card.canApprove(unticked: unticked))
                    }
                    .disabled(sending)
                }
                if card.selectable && !unticked.isEmpty {
                    Text(L(picked.isEmpty ? "settings_confirm_pickOne" : "settings_confirm_untickedSkipped")).font(.footnote).foregroundStyle(.secondary)
                }
                if let r = result { SettingResultLine(result: r) }
            }
            .padding(.vertical, 4)
        }
    }
}

/// A card only the computer can answer: listed with the others, greyed with a
/// dashed edge, no buttons and nothing to open.
struct NoticeCardView: View {
    let card: ConfirmCard
    let result: SettingsResult?

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(L("confirm_windowOnlyTitle"))
                .font(.caption.weight(.semibold))
                .foregroundStyle(.secondary)
                .padding(.horizontal, 8)
                .padding(.vertical, 3)
                .background(Color(.systemGray5), in: RoundedRectangle(cornerRadius: 6))
            if let by = card.wording.requestedByLine {
                Text(by).font(.footnote.weight(.semibold)).foregroundStyle(.secondary)
            }
            Text(card.title).font(.headline)
            if !card.body.isEmpty { Text(card.body).font(.subheadline).foregroundStyle(.secondary) }
            ForEach(Array(card.items.enumerated()), id: \.offset) { _, item in
                Text("• \(item.label)").font(.subheadline)
            }
            Text(L("confirm_windowOnlyBody")).font(.footnote).foregroundStyle(.secondary)
            if let r = result { SettingResultLine(result: r) }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(12)
        .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(Color.secondary.opacity(0.6), style: StrokeStyle(lineWidth: 1, dash: [6, 4])))
        .padding(.vertical, 4)
        .accessibilityElement(children: .combine)
    }
}

/// One section of a computer's settings.
struct SettingsSectionView: View {
    @Environment(AppModel.self) private var model
    let deviceId: String
    let sectionId: String
    #if DEBUG
    /// Debug only: a list to open at once.
    var openList: String?
    @State private var listShown = false
    #endif

    var body: some View {
        let section = model.settings[deviceId]?.sections.first { $0.id == sectionId }
        let cards = model.confirms.filter { $0.deviceId == deviceId }
        List {
            if !cards.isEmpty {
                Section(L("settings_confirm_section")) {
                    ForEach(cards, id: \.confirmId) { ConfirmCardView(card: $0) }
                }
            }
            ForEach(Array((section?.groups ?? []).enumerated()), id: \.offset) { _, group in
                Section {
                    ForEach(Array(group.items.enumerated()), id: \.offset) { _, item in
                        SettingRowView(deviceId: deviceId, item: item)
                        // A link made from this phone: its own row, apart from the one that opens the choices.
                        if let link = model.shareLinks[settingKey(deviceId, item.actionId ?? item.id)] {
                            CopyLinkButton(link: link)
                        }
                    }
                } header: {
                    if !group.label.isEmpty { Text(group.label) }
                }
            }
        }
        .navigationTitle(section?.label ?? "")
        .navigationBarTitleDisplayMode(.inline)
        #if DEBUG
        .navigationDestination(isPresented: $listShown) {
            if let openList, let item = model.settings[deviceId]?.item(openList), !item.choices.isEmpty {
                ShareChoicesView(deviceId: deviceId, item: item)
            } else if let openList {
                SettingListView(deviceId: deviceId, listId: openList)
            }
        }
        .onAppear { if openList != nil { listShown = true } }
        #endif
    }
}

/// One setting, drawn by its type; greyed when the phone cannot change it.
struct SettingRowView: View {
    @Environment(AppModel.self) private var model
    let deviceId: String
    let item: SettingItem
    @State private var confirming = false

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            control
            if let help = item.help { Text(help).font(.footnote).foregroundStyle(.secondary) }
            if let r = model.settingResults[settingKey(deviceId, item.actionId ?? item.id)] { SettingResultLine(result: r) }
        }
        .disabled(!item.writable && item.type != .state && item.type != .list)
    }

    private func set(_ value: SettingValue) { model.setSetting(deviceId, id: item.id, value: value) }

    @ViewBuilder private var control: some View {
        switch item.type {
        case .bool:
            Toggle(item.label, isOn: Binding(get: { item.value.boolValue ?? false }, set: { set(.bool($0)) }))
        case .enum:
            Picker(item.label, selection: Binding(get: { item.value.stringValue ?? "" }, set: { set(.string($0)) })) {
                ForEach(Array(item.options.enumerated()), id: \.offset) { _, o in Text(o.label).tag(o.value) }
            }
        case .color:
            Picker(item.label, selection: Binding(get: { item.value.stringValue ?? "" }, set: { set(.string($0)) })) {
                ForEach(Array(item.options.enumerated()), id: \.offset) { _, o in
                    Label { Text(o.label) } icon: { Image(systemName: "circle.fill").foregroundStyle(Color(hex: o.hex) ?? .gray) }.tag(o.value)
                }
            }
        case .int, .limit, .text:
            NavigationLink {
                ValueEditor(item: item) { set($0) }
            } label: {
                LabeledContent(item.label, value: settingText(item.value, item))
            }
        case .state:
            LabeledContent(item.label, value: settingText(item.value, item))
        case .action where !item.choices.isEmpty:
            NavigationLink(item.label) {
                ShareChoicesView(deviceId: deviceId, item: item)
            }
        case .action:
            Button(item.label, role: item.destructive ? .destructive : nil) {
                if item.confirmText != nil { confirming = true } else { model.runAction(deviceId, actionId: item.actionId ?? "") }
            }
            .confirmationDialog(item.confirmText ?? "", isPresented: $confirming, titleVisibility: .visible) {
                Button(item.label) { model.runAction(deviceId, actionId: item.actionId ?? "") }
            }
        case .list:
            NavigationLink {
                SettingListView(deviceId: deviceId, listId: item.id)
            } label: {
                LabeledContent(item.label, value: String(item.rows.count))
            }
        }
    }
}

/// Number, limit or text: edited on its own page and sent with Save.
struct ValueEditor: View {
    @Environment(\.dismiss) private var dismiss
    let item: SettingItem
    var title: String?
    let onSave: (SettingValue) -> Void

    @State private var text = ""
    @State private var word: String?

    var body: some View {
        Form {
            if item.type == .limit {
                Section {
                    ForEach(Array(item.words.enumerated()), id: \.offset) { _, w in
                        Button { word = w.value } label: {
                            HStack {
                                Text(w.label)
                                Spacer()
                                if word == w.value { Image(systemName: "checkmark") }
                            }
                        }
                        .foregroundStyle(.primary)
                        .accessibilityAddTraits(word == w.value ? .isSelected : [])
                    }
                    Button { word = nil } label: {
                        HStack {
                            Text(L("settings_custom"))
                            Spacer()
                            if word == nil { Image(systemName: "checkmark") }
                        }
                    }
                    .foregroundStyle(.primary)
                    .accessibilityAddTraits(word == nil ? .isSelected : [])
                }
            }
            if item.type != .limit || word == nil {
                Section {
                    TextField(item.label, text: $text)
                        .keyboardType(item.type == .text ? .default : .numberPad)
                } footer: {
                    if let hint { Text(hint) }
                }
            }
            if item.nullable {
                Section { Button(item.type == .text ? L("settings_clear") : L("settings_noLimit")) { save(.null) } }
            }
        }
        .navigationTitle(title ?? item.label)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .confirmationAction) {
                Button(L("settings_save")) { if let v = value { save(v) } }.disabled(value == nil)
            }
        }
        .onAppear {
            switch item.value {
            case .int(let i): text = String(i)
            case .string(let s) where item.type == .limit: word = s
            case .string(let s): text = s
            default: break
            }
            if item.type == .limit, word == nil, item.value.intValue == nil { word = item.words.first?.value }
        }
    }

    private var hint: String? {
        if item.type == .text { return item.maxLength.map { L("settings_maxLength", String($0)) } }
        guard let lo = item.min, let hi = item.max else { return nil }
        return L("settings_range", settingText(.int(lo), item), settingText(.int(hi), item))
    }

    /// The value to send, or nil while what is typed is not allowed.
    private var value: SettingValue? {
        if item.type == .limit, let word { return .string(word) }
        if item.type == .text {
            if let max = item.maxLength, text.count > max { return nil }
            return .string(text)
        }
        guard let n = Int64(text.trimmingCharacters(in: .whitespaces)) else { return nil }
        if let lo = item.min, n < lo { return nil }
        if let hi = item.max, n > hi { return nil }
        return .int(n)
    }

    private func save(_ v: SettingValue) {
        onSave(v)
        dismiss()
    }
}

/// A list setting (accounts, bots…): its rows, reordered in Edit when allowed.
struct SettingListView: View {
    @Environment(AppModel.self) private var model
    let deviceId: String
    let listId: String

    var body: some View {
        let item = model.settings[deviceId]?.item(listId)
        List {
            if let item {
                Section {
                    ForEach(item.rows, id: \.rowId) { row in
                        NavigationLink {
                            SettingRowEditor(deviceId: deviceId, listId: listId, rowId: row.rowId)
                        } label: {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(row.label)
                                if let d = row.detail { Text(d).font(.footnote).foregroundStyle(.secondary) }
                            }
                        }
                    }
                    .onMove(perform: item.reorder && item.writable ? { from, to in
                        var ids = item.rows.map(\.rowId)
                        ids.move(fromOffsets: from, toOffset: to)
                        model.setSetting(deviceId, id: listId, value: .strings(ids))
                    } : nil)
                } footer: {
                    if let r = model.settingResults[settingKey(deviceId, listId)] { SettingResultLine(result: r) }
                }
            }
        }
        .navigationTitle(item?.label ?? "")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            if item?.reorder == true && item?.writable == true { EditButton() }
        }
    }
}

/// One row of a list: its fields and its actions.
struct SettingRowEditor: View {
    @Environment(AppModel.self) private var model
    let deviceId: String
    let listId: String
    let rowId: String
    @State private var confirming: RowAction?

    var body: some View {
        let list = model.settings[deviceId]?.item(listId)
        let row = list?.rows.first { $0.rowId == rowId }
        List {
            if let list, let row {
                if !list.fields.isEmpty {
                    Section {
                        ForEach(Array(list.fields.enumerated()), id: \.offset) { _, field in
                            fieldRow(list: list, row: row, field: field)
                        }
                    }
                }
                if !row.actions.isEmpty {
                    Section {
                        ForEach(Array(row.actions.enumerated()), id: \.offset) { _, a in
                            VStack(alignment: .leading, spacing: 4) {
                                Button(a.label, role: a.destructive ? .destructive : nil) {
                                    if a.confirmText != nil { confirming = a } else { model.runAction(deviceId, actionId: a.actionId, rowId: rowId) }
                                }
                                if let r = model.settingResults[settingKey(deviceId, a.actionId, rowId)] { SettingResultLine(result: r) }
                            }
                        }
                    }
                    .disabled(!list.writable)
                }
            }
        }
        .navigationTitle(row?.label ?? "")
        .navigationBarTitleDisplayMode(.inline)
        .confirmationDialog(confirming?.confirmText ?? "", isPresented: Binding(get: { confirming != nil }, set: { if !$0 { confirming = nil } }), titleVisibility: .visible) {
            if let a = confirming {
                Button(a.label, role: .destructive) { model.runAction(deviceId, actionId: a.actionId, rowId: rowId) }
            }
        }
    }

    @ViewBuilder private func fieldRow(list: SettingItem, row: SettingRow, field: SettingItem) -> some View {
        let id = rowFieldId(listId, field.id)
        var current = field
        let _ = current.value = row.values[field.id] ?? field.value
        let _ = current.writable = field.writable && list.writable
        VStack(alignment: .leading, spacing: 4) {
            switch field.type {
            case .bool:
                Toggle(field.label, isOn: Binding(get: { current.value.boolValue ?? false },
                                                  set: { model.setSetting(deviceId, id: id, rowId: rowId, value: .bool($0)) }))
            case .enum, .color:
                Picker(field.label, selection: Binding(get: { current.value.stringValue ?? "" },
                                                       set: { model.setSetting(deviceId, id: id, rowId: rowId, value: .string($0)) })) {
                    ForEach(Array(field.options.enumerated()), id: \.offset) { _, o in Text(o.label).tag(o.value) }
                }
            case .int, .limit, .text:
                NavigationLink {
                    ValueEditor(item: current) { model.setSetting(deviceId, id: id, rowId: rowId, value: $0) }
                } label: {
                    LabeledContent(field.label, value: settingText(current.value, current))
                }
            default:
                LabeledContent(field.label, value: settingText(current.value, current))
            }
            if let r = model.settingResults[settingKey(deviceId, id, rowId)] { SettingResultLine(result: r) }
        }
        .disabled(!current.writable)
    }
}

extension Color {
    /// "#RRGGBB" or "RRGGBB".
    init?(hex: String?) {
        guard var h = hex else { return nil }
        if h.hasPrefix("#") { h.removeFirst() }
        guard h.count == 6, let v = UInt32(h, radix: 16) else { return nil }
        self.init(red: Double((v >> 16) & 0xff) / 255, green: Double((v >> 8) & 0xff) / 255, blue: Double(v & 0xff) / 255)
    }
}

/// What an action can be run on (the files a share link can be made for): pick one to run it.
struct ShareChoicesView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.dismiss) private var dismiss
    let deviceId: String
    let item: SettingItem

    var body: some View {
        List(Array(item.choices.enumerated()), id: \.offset) { _, choice in
            Button {
                model.createShareLink(deviceId, target: choice.value)
                dismiss()
            } label: {
                VStack(alignment: .leading, spacing: 2) {
                    Text(choice.label).foregroundStyle(.primary)
                    if let at = choice.modifiedAt {
                        Text(Date(timeIntervalSince1970: Double(at) / 1000), format: .dateTime.year().month().day().hour().minute())
                            .font(.footnote).foregroundStyle(.secondary)
                    }
                }
            }
        }
        .navigationTitle(item.label)
        .navigationBarTitleDisplayMode(.inline)
    }
}

/// A row shown once a share link made from this phone has been opened: tapping it copies the link.
struct CopyLinkButton: View {
    let link: String
    @State private var copied = false

    var body: some View {
        Button(copied ? L("settings_share_copied") : L("settings_share_copy")) {
            // Kept on this phone only (no Universal Clipboard to other devices).
            UIPasteboard.general.setItems([[UTType.plainText.identifier: link]], options: [.localOnly: true])
            copied = true
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .contentShape(Rectangle())
    }
}
