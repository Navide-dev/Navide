// Fixtures for the group chat store and components (0.2.52).
import type { GroupChatView, GroupMessage } from '../../lib/groupChat'

export function chatView(over: Partial<GroupChatView> = {}): GroupChatView {
  return {
    id: 'g1', name: 'team', workspace: '/ws', commander_kind: 'pane', commander_ref: 'p1', budget_per_hour: 50_000,
    max_rounds: 3, offline_policy: 'free', summary_writer: '', summary: '', summary_seq: 0, created_at: 1, updated_at: 1,
    commander_pane: 'p1', commander_online: true, used_last_hour: 0, quiet: false, segment: null,
    members: [
      { chat_id: 'g1', pane_id: 'p1', position: 0, mode: 'all', pass_streak: 0, seen_seq: 0, joined_at: 1, name: 'alpha', online: true, agent_key: 'claude', busy: false, used_tokens: 0 },
      { chat_id: 'g1', pane_id: 'p2', position: 1, mode: 'mention', pass_streak: 0, seen_seq: 0, joined_at: 1, name: 'beta', online: true, agent_key: 'codex', busy: true, used_tokens: 120 },
    ],
    ...over,
  }
}

export function message(seq: number, over: Partial<GroupMessage> = {}): GroupMessage {
  return { chat_id: 'g1', seq, kind: 'message', sender: 'p1', sender_name: 'alpha', text: `m${seq}`, tokens: 2, segment_id: '', created_at: 1_700_000_000, ...over }
}
