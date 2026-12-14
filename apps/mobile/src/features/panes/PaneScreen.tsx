import { useEffect, useState } from 'react'
import { FlatList, KeyboardAvoidingView, Platform, Pressable, StyleSheet, Text, TextInput, View } from 'react-native'
import type { ConnectionState } from '../../connection/transport.ts'
import { statusLabel, t } from '../../i18n/index.ts'
import { paneState, type PaneSummary } from '../../types/pane.ts'
import { useTheme, type Theme } from '../../ui/theme.ts'
import type { SentMessage } from '../../useNavide.ts'
import { textTooLong, type DispatchMode } from '../dispatch/signing.ts'
import { PromptCard } from '../prompts/PromptCard.tsx'
import type { AnswerState, Prompt } from '../prompts/prompt.ts'
import { ConnectionBanner } from './PanesScreen.tsx'

const REASONS = new Set(['not_found', 'ambiguous', 'stale', 'replay', 'bad_signature', 'rate_limited', 'busy'])

function stateText(m: SentMessage): string {
  const base = t(`pane.state.${m.state}`)
  return m.reason && REASONS.has(m.reason)
    ? t('pane.stateWithReason', { state: base, reason: t(`pane.reason.${m.reason}`) })
    : base
}

export function PaneScreen({
  pane,
  deviceName,
  connection,
  sent,
  prompts,
  answers,
  onSend,
  onAnswer,
  onBack,
}: {
  /** Null once the pane is gone from the roster. */
  pane: PaneSummary | null
  deviceName: string
  connection: ConnectionState
  sent: SentMessage[]
  prompts: Prompt[]
  answers: Record<string, { state: AnswerState; reason?: string }>
  onSend: (text: string, mode: DispatchMode) => void
  onAnswer: (prompt: Prompt, choice: { optionId?: string; text?: string }) => void
  onBack: () => void
}) {
  const theme = useTheme()
  const s = styles(theme)
  const [text, setText] = useState('')
  const [mode, setMode] = useState<DispatchMode>('queue')
  /** Prompts seen on this screen, so an answered one can still say what became of it. */
  const [seen, setSeen] = useState<Prompt[]>([])
  useEffect(() => {
    setSeen((list) => [...list.filter((p) => !prompts.some((q) => q.promptId === p.promptId)), ...prompts])
  }, [prompts])
  const closed = seen.filter((p) => !prompts.some((q) => q.promptId === p.promptId) && answers[p.promptId])
  const state = pane ? paneState(pane) : 'offline'
  const busy = state === 'busy'
  const tooLong = textTooLong(text)
  const canSend = !!pane && connection === 'online' && state !== 'offline' && text.trim().length > 0 && !tooLong

  const submit = () => {
    if (!canSend) return
    onSend(text, busy ? mode : 'queue')
    setText('')
  }

  return (
    <KeyboardAvoidingView style={{ flex: 1 }} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
      <ConnectionBanner state={connection} />
      <View style={s.header}>
        <Pressable accessibilityRole="button" onPress={onBack} hitSlop={12}>
          <Text style={s.back}>‹ {t('tabs.panes')}</Text>
        </Pressable>
        {pane ? (
          <>
            <Text style={s.title} numberOfLines={1}>
              {pane.name}
            </Text>
            <Text style={s.meta} numberOfLines={1}>
              {[deviceName, pane.workspace, pane.agentKey, statusLabel(pane.status)].filter(Boolean).join(' · ')}
            </Text>
          </>
        ) : (
          <Text style={s.meta}>{t('pane.closed')}</Text>
        )}
      </View>

      <FlatList
        data={sent}
        keyExtractor={(m) => m.msgKey}
        style={{ flex: 1 }}
        contentContainerStyle={{ padding: 16, gap: 8 }}
        ListHeaderComponent={
          <View style={{ gap: 8 }}>
            {prompts.map((p) => (
              <PromptCard
                key={p.promptId}
                prompt={p}
                answer={answers[p.promptId]}
                onAnswer={(choice) => onAnswer(p, choice)}
              />
            ))}
            {closed.map((p) => (
              <View key={p.promptId} style={s.answered}>
                <Text style={s.answeredTitle} numberOfLines={1}>
                  {p.title || t(p.kind === 'question' ? 'panes.hasQuestion' : 'panes.needsApproval')}
                </Text>
                <Text style={s.hint}>{t(`prompt.state.${answers[p.promptId].state}`)}</Text>
              </View>
            ))}
            {sent.length > 0 && <Text style={s.section}>{t('pane.sentTitle')}</Text>}
          </View>
        }
        ListEmptyComponent={prompts.length || closed.length ? undefined : <Text style={s.empty}>{t('pane.emptySent')}</Text>}
        renderItem={({ item }) => (
          <View style={s.bubble}>
            <Text style={s.bubbleText}>{item.text}</Text>
            <Text
              style={[
                s.bubbleState,
                (item.state === 'failed' || item.state === 'rejected' || item.state === 'offline') && {
                  color: theme.danger,
                },
              ]}
            >
              {stateText(item)}
            </Text>
          </View>
        )}
      />

      <View style={s.composer}>
        {pane && state === 'offline' && <Text style={s.hint}>{t('pane.offline')}</Text>}
        {busy && (
          <View style={s.modes} accessibilityRole="radiogroup">
            <Text style={s.hint}>{t('pane.busyHint')}</Text>
            <View style={{ flexDirection: 'row', gap: 8 }}>
              {(['queue', 'interrupt'] as const).map((m) => (
                <Pressable
                  key={m}
                  accessibilityRole="radio"
                  accessibilityState={{ selected: mode === m }}
                  onPress={() => setMode(m)}
                  style={[s.mode, mode === m && { borderColor: theme.accent, backgroundColor: theme.bg }]}
                >
                  <Text style={[s.modeText, mode === m && { color: theme.accent }]}>{t(`pane.mode.${m}`)}</Text>
                </Pressable>
              ))}
            </View>
          </View>
        )}
        {tooLong && <Text style={[s.hint, { color: theme.danger }]}>{t('pane.tooLong')}</Text>}
        <View style={{ flexDirection: 'row', gap: 8, alignItems: 'flex-end' }}>
          <TextInput
            value={text}
            onChangeText={setText}
            placeholder={t('pane.placeholder')}
            placeholderTextColor={theme.muted}
            multiline
            style={s.input}
            accessibilityLabel={t('pane.placeholder')}
          />
          <Pressable
            accessibilityRole="button"
            accessibilityState={{ disabled: !canSend }}
            onPress={submit}
            style={[s.send, !canSend && { opacity: 0.4 }]}
          >
            <Text style={s.sendText}>{t('pane.send')}</Text>
          </Pressable>
        </View>
      </View>
    </KeyboardAvoidingView>
  )
}

const styles = (theme: Theme) =>
  StyleSheet.create({
    header: { paddingHorizontal: 16, paddingTop: 12, paddingBottom: 12, borderBottomWidth: 1, borderColor: theme.border, gap: 4 },
    back: { color: theme.accent, fontSize: 16, marginBottom: 4 },
    title: { fontSize: 20, fontWeight: '700', color: theme.text },
    meta: { fontSize: 13, color: theme.muted },
    section: { fontSize: 13, fontWeight: '600', color: theme.muted, textTransform: 'uppercase' },
    empty: { textAlign: 'center', color: theme.muted, marginTop: 32, fontSize: 15 },
    bubble: { alignSelf: 'flex-end', maxWidth: '85%', padding: 12, borderRadius: 12, backgroundColor: theme.card, borderWidth: 1, borderColor: theme.border },
    bubbleText: { fontSize: 15, color: theme.text },
    bubbleState: { fontSize: 12, color: theme.muted, marginTop: 6 },
    answered: { padding: 12, gap: 4, borderRadius: 12, backgroundColor: theme.card, borderWidth: 1, borderColor: theme.border },
    answeredTitle: { fontSize: 15, fontWeight: '600', color: theme.text },
    composer: { padding: 12, gap: 8, borderTopWidth: 1, borderColor: theme.border, backgroundColor: theme.card },
    modes: { gap: 6 },
    mode: { flex: 1, paddingVertical: 8, borderRadius: 8, borderWidth: 1, borderColor: theme.border, alignItems: 'center' },
    modeText: { fontSize: 14, color: theme.text, fontWeight: '600' },
    hint: { fontSize: 13, color: theme.muted },
    input: {
      flex: 1,
      minHeight: 44,
      maxHeight: 140,
      paddingHorizontal: 12,
      paddingVertical: 10,
      borderRadius: 10,
      borderWidth: 1,
      borderColor: theme.border,
      backgroundColor: theme.bg,
      color: theme.text,
      fontSize: 15,
    },
    send: { height: 44, paddingHorizontal: 16, borderRadius: 10, backgroundColor: theme.accent, justifyContent: 'center' },
    sendText: { color: '#ffffff', fontWeight: '700', fontSize: 15 },
  })
