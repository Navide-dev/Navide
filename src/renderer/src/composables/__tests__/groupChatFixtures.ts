// Fixtures for the group chat store and components (0.2.52).
import type { GroupChatView, GroupMessage, GroupSegment } from '../../lib/groupChat'

export function chatView(over: Partial<GroupChatView> = {}): GroupChatView {
  return {
    id: 'g1', name: 'team', workspace: '/ws', commander_kind: 'pane', commander_ref: 'p1', budget_per_hour: 50_000,
    max_rounds: 3, offline_policy: 'free', summary_writer: '', summary: '', summary_seq: 0, created_at: 1, updated_at: 1,
    owner_plugin: '', commander_pane: 'p1', commander_plugin: '', commander_online: true, used_last_hour: 0, budget_effective: 50_000, quiet: false, segment: null,
    members: [
      { chat_id: 'g1', pane_id: 'p1', position: 0, mode: 'all', pass_streak: 0, seen_seq: 0, joined_at: 1, name: 'alpha', online: true, agent_key: 'claude', busy: false, used_tokens: 0, has_brief: false },
      { chat_id: 'g1', pane_id: 'p2', position: 1, mode: 'mention', pass_streak: 0, seen_seq: 0, joined_at: 1, name: 'beta', online: true, agent_key: 'codex', busy: true, used_tokens: 120, has_brief: false },
    ],
    ...over,
  }
}

export function message(seq: number, over: Partial<GroupMessage> = {}): GroupMessage {
  return { chat_id: 'g1', seq, kind: 'message', sender: 'p1', sender_name: 'alpha', text: `m${seq}`, tokens: 2, segment_id: '', to_pane: '', created_at: 1_700_000_000, ...over }
}

export function segment(over: Partial<GroupSegment> = {}): GroupSegment {
  return {
    id: 's1', chat_id: 'g1', topic: '誰接 U2', order: ['p1', 'p2'], word_limit: 150, max_rounds: 3,
    budget_tokens: 10_000, used_tokens: 2_500, round: 1, turn: 1, state: 'active', reason: '有人問誰接',
    conclusion: '', started_at: 1, ended_at: 0, ...over,
  }
}
