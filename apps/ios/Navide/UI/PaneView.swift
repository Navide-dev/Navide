import SwiftUI

private let dispatchReasons: [String: String] = [
    "not_found": "pane_reason_not_found",
    "ambiguous": "pane_reason_ambiguous",
    "stale": "pane_reason_stale",
    "replay": "pane_reason_replay",
    "bad_signature": "pane_reason_bad_signature",
    "rate_limited": "pane_reason_rate_limited",
    "busy": "pane_reason_busy",
    keyUnavailableReason: "pane_reason_key_unavailable",
    e2eUnavailableReason: "pane_reason_e2e_unavailable",
]

func sentStateText(_ m: SentMessage) -> String {
    let base: String
    switch m.state {
    case .pending: base = L("pane_state_pending")
    case .delivered: base = L("pane_state_delivered")
    case .queued: base = L("pane_state_queued")
    case .failed: base = L("pane_state_failed")
    case .rejected: base = L("pane_state_rejected")
    case .offline: base = L("pane_state_offline")
    case .unsure: base = L("pane_state_unsure")
    }
    guard let reason = m.reason.flatMap({ dispatchReasons[$0] }) else { return base }
    return L("pane_stateWithReason", base, L(reason))
}

/// One pane: its open prompts, the conversation with it, and a box to send it work.
struct PaneView: View {
    @Environment(AppModel.self) private var model
    let paneKey: String

    @State private var text = ""
    @State private var mode: DispatchMode = .queue
    /// Prompts seen on this screen, so an answered one can still say what became of it.
    @State private var seen: [Prompt] = []
    @FocusState private var composing: Bool

    private var open: (DesktopRoster, PaneSummary)? {
        for d in model.roster {
            if let p = d.panes.first(where: { Navide.paneKey(d.deviceId, $0) == paneKey }) { return (d, p) }
        }
        return nil
    }

    var body: some View {
        let found = open
        let desk = found?.0
        let pane = found?.1
        let prompts = model.prompts.filter { p in
            guard let desk, let pane else { return false }
            return p.deviceId == desk.deviceId && p.workspace == pane.workspace && p.paneName == pane.name
        }
        let replies = desk.flatMap { d in pane.map { repliesFor(model.replies, deviceId: d.deviceId, workspace: $0.workspace, paneName: $0.name) } } ?? []
        let sent = model.sent.filter { $0.paneKey == paneKey }
        let closed = seen.filter { p in !prompts.contains { $0.promptId == p.promptId } && model.answers[p.promptId] != nil }
        let items = conversation(sent, replies, key: { $0.msgKey }, at: { $0.at })

        debugScroll(List {
            Section {
                if let desk, let pane {
                    Text([desk.deviceName, pane.workspace, pane.agentKey, model.statusLabels.label(pane.status, locale: appLocale)]
                        .filter { !$0.isEmpty }.joined(separator: " · "))
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                } else {
                    Text(L("pane_closed")).font(.footnote).foregroundStyle(.secondary)
                }
            }
            ForEach(prompts, id: \.promptId) { p in
                Section {
                    PromptCard(prompt: p, answer: model.answers[p.promptId], onAnswer: { model.answer(p, $0) },
                               locked: desk.map { model.tooOld.contains($0.deviceId) } ?? false)
                }
                #if DEBUG
                .id(p.promptId)
                #endif
            }
            ForEach(closed, id: \.promptId) { p in
                Section {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(p.title.isEmpty ? kindLabel(p.kind) : p.title).font(.subheadline.weight(.semibold)).lineLimit(1)
                        Text(answerText(model.answers[p.promptId]!)).font(.footnote).foregroundStyle(.secondary)
                    }
                }
            }
            if !items.isEmpty {
                Section(L("pane_sentTitle")) {
                    ForEach(items, id: \.key) { item in
                        switch item {
                        case .reply(let r): ReplyBubble(name: pane?.name ?? r.paneName, text: r.text, plain: r.plain == true, unreadable: r.unreadable == true)
                        case .sent(_, _, let m): SentBubble(message: m)
                        }
                    }
                    .listRowSeparator(.hidden)
                }
            } else if prompts.isEmpty && closed.isEmpty {
                Text(L("pane_emptySent"))
                    .foregroundStyle(.secondary)
                    .multilineTextAlignment(.center)
                    .frame(maxWidth: .infinity)
                    .listRowBackground(Color.clear)
                    .padding(.top, 24)
            }
        })
        .scrollDismissesKeyboard(.interactively)
        .safeAreaInset(edge: .top, spacing: 0) { ConnectionBanner(state: model.connection) }
        .safeAreaInset(edge: .bottom, spacing: 0) { composer(pane, tooOld: desk.map { model.tooOld.contains($0.deviceId) } ?? false) }
        .navigationTitle(pane?.name ?? "")
        .navigationBarTitleDisplayMode(.inline)
        .onAppear {
            remember(prompts)
            #if DEBUG
            if let text = LaunchOptions.demoSend, let desk, let pane {
                LaunchOptions.demoSend = nil
                model.send(deviceId: desk.deviceId, pane: pane, text: text, mode: .queue)
            }
            if let n = LaunchOptions.answer, let p = prompts.first, p.options.indices.contains(n - 1) {
                LaunchOptions.answer = nil
                model.answer(p, .option(p.options[n - 1].id))
            }
            #endif
        }
        .onChange(of: prompts.map(\.promptId)) { _, _ in
            remember(prompts)
            #if DEBUG
            if let n = LaunchOptions.answer, let p = prompts.first, p.options.indices.contains(n - 1) {
                LaunchOptions.answer = nil
                model.answer(p, .option(p.options[n - 1].id))
            }
            #endif
        }
    }

    /// Debug only (`-NavideScrolledToBottom YES`): scrolls to the end of the pane's last prompt. A release build returns the list as is.
    @ViewBuilder private func debugScroll<V: View>(_ list: V) -> some View {
        #if DEBUG
        ScrollViewReader { proxy in
            list.task {
                guard LaunchOptions.scrolledToBottom else { return }
                try? await Task.sleep(for: .seconds(2))
                if let name = open?.1.name, let last = model.prompts.last(where: { $0.paneName == name }) {
                    proxy.scrollTo(last.promptId, anchor: .bottom)
                }
            }
        }
        #else
        list
        #endif
    }

    private func remember(_ prompts: [Prompt]) {
        seen = seen.filter { p in !prompts.contains { $0.promptId == p.promptId } } + prompts
    }

    /// `tooOld`: the computer's Navide is too old; nothing can be sent until it is updated.
    @ViewBuilder private func composer(_ pane: PaneSummary?, tooOld: Bool) -> some View {
        let state = pane.map(paneState) ?? .offline
        let busy = state == .busy && !tooOld
        let tooLong = textTooLong(text)
        let canSend = pane != nil && !tooOld && (open.map { model.isOnline($0.0.deviceId) } ?? false) && state != .offline
            && !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && !tooLong
        VStack(alignment: .leading, spacing: 8) {
            if tooOld, let desk = open?.0 {
                Text(L("pane_desktopTooOld", desk.deviceName)).font(.footnote).foregroundStyle(.secondary)
            } else if pane != nil && state == .offline {
                Text(L("pane_offline")).font(.footnote).foregroundStyle(.secondary)
            }
            if busy {
                Text(L("pane_busyHint")).font(.footnote).foregroundStyle(.secondary)
                Picker(L("pane_busyHint"), selection: $mode) {
                    Text(L("pane_mode_queue")).tag(DispatchMode.queue)
                    Text(L("pane_mode_interrupt")).tag(DispatchMode.interrupt)
                }
                .pickerStyle(.segmented)
                .labelsHidden()
            }
            if tooLong {
                Text(L("pane_tooLong")).font(.footnote).foregroundStyle(NavideColor.danger)
            }
            HStack(alignment: .bottom, spacing: 8) {
                TextField(L("pane_placeholder"), text: $text, axis: .vertical)
                    .lineLimit(1...6)
                    .textFieldStyle(.roundedBorder)
                    .focused($composing)
                    .disabled(tooOld)
                Button(L("pane_send")) {
                    guard canSend, let desk = open?.0, let pane else { return }
                    model.send(deviceId: desk.deviceId, pane: pane, text: text, mode: busy ? mode : .queue)
                    text = ""
                }
                .buttonStyle(.borderedProminent)
                .disabled(!canSend)
            }
        }
        .padding(12)
        .background(.bar)
    }
}

private struct SentBubble: View {
    let message: SentMessage

    var body: some View {
        let bad = message.state == .failed || message.state == .rejected || message.state == .offline
        HStack {
            Spacer(minLength: 48)
            VStack(alignment: .leading, spacing: 6) {
                Text(message.text)
                Text(sentStateText(message)).font(.caption).foregroundStyle(bad ? NavideColor.danger : .secondary)
            }
            .padding(12)
            .background(NavideColor.accent.opacity(0.12), in: RoundedRectangle(cornerRadius: 12))
        }
    }
}

/// The small "Not encrypted" label on a prompt or reply that came in the clear.
struct UnencryptedTag: View {
    var body: some View {
        Label(L("e2e_unencrypted"), systemImage: "lock.open")
            .font(.caption2.weight(.semibold))
            .foregroundStyle(.secondary)
            .padding(.horizontal, 6)
            .padding(.vertical, 2)
            .background(Color(.tertiarySystemFill), in: Capsule())
    }
}

private struct ReplyBubble: View {
    let name: String
    let text: String
    var plain = false
    var unreadable = false

    var body: some View {
        HStack {
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 6) {
                    Text(name).font(.caption.bold()).foregroundStyle(.secondary)
                    if plain { UnencryptedTag() }
                }
                if unreadable {
                    Text(L("e2e_unreadable")).foregroundStyle(.secondary)
                } else {
                    Text(text)
                }
            }
            .padding(12)
            .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 12))
            Spacer(minLength: 48)
        }
    }
}
