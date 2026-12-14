import { useState } from 'react'
import { Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native'
import { t } from '../../i18n/index.ts'
import { useTheme, type Theme } from '../../ui/theme.ts'
import type { AnswerState, Prompt } from './prompt.ts'

/**
 * A pane waiting on the user: its question and the pane's own choices.
 * Pressing one is the same as choosing it on the computer.
 */
export function PromptCard({
  prompt,
  answer,
  onAnswer,
}: {
  prompt: Prompt
  answer: { state: AnswerState; reason?: string } | undefined
  onAnswer: (choice: { optionId?: string; text?: string }) => void
}) {
  const theme = useTheme()
  const s = styles(theme)
  const [text, setText] = useState('')
  const sending = answer?.state === 'pending'
  const done = answer?.state === 'delivered'
  const disabled = sending || done
  const color = theme.state.attention

  return (
    <View style={[s.card, { borderColor: color }]}>
      <Text style={[s.kind, { color }]}>
        {t(prompt.kind === 'question' ? 'panes.hasQuestion' : 'panes.needsApproval')}
      </Text>
      {!!prompt.title && <Text style={s.title}>{prompt.title}</Text>}
      {!!prompt.body && (
        <ScrollView style={s.bodyBox} nestedScrollEnabled>
          <Text style={s.body} selectable>
            {prompt.body}
          </Text>
        </ScrollView>
      )}
      {prompt.options.map((o) => (
        <Pressable
          key={o.id}
          accessibilityRole="button"
          accessibilityState={{ disabled }}
          disabled={disabled}
          onPress={() => onAnswer({ optionId: o.id })}
          style={({ pressed }) => [s.option, pressed && { backgroundColor: theme.bg }, disabled && { opacity: 0.5 }]}
        >
          <Text style={s.optionText}>{o.label}</Text>
        </Pressable>
      ))}
      {prompt.allowText && (
        <View style={{ flexDirection: 'row', gap: 8 }}>
          <TextInput
            value={text}
            onChangeText={setText}
            editable={!disabled}
            placeholder={t('prompt.textPlaceholder')}
            placeholderTextColor={theme.muted}
            style={s.input}
            accessibilityLabel={t('prompt.textPlaceholder')}
          />
          <Pressable
            accessibilityRole="button"
            disabled={disabled || !text.trim()}
            onPress={() => onAnswer({ text })}
            style={[s.reply, (disabled || !text.trim()) && { opacity: 0.4 }]}
          >
            <Text style={s.replyText}>{t('prompt.reply')}</Text>
          </Pressable>
        </View>
      )}
      {prompt.options.length === 0 && !prompt.allowText && <Text style={s.hint}>{t('prompt.onComputer')}</Text>}
      {answer && <Text style={[s.hint, answer.state !== 'pending' && answer.state !== 'delivered' && { color: theme.danger }]}>{t(`prompt.state.${answer.state}`)}</Text>}
    </View>
  )
}

const styles = (theme: Theme) =>
  StyleSheet.create({
    card: { padding: 14, gap: 10, borderRadius: 12, borderWidth: 2, backgroundColor: theme.card },
    kind: { fontSize: 13, fontWeight: '700' },
    title: { fontSize: 17, fontWeight: '700', color: theme.text },
    bodyBox: { maxHeight: 180, borderRadius: 8, backgroundColor: theme.bg, padding: 10 },
    body: { fontSize: 14, color: theme.text, fontFamily: 'monospace' },
    option: { paddingVertical: 12, paddingHorizontal: 14, borderRadius: 10, borderWidth: 1, borderColor: theme.border },
    optionText: { fontSize: 15, fontWeight: '600', color: theme.accent },
    input: {
      flex: 1,
      minHeight: 44,
      paddingHorizontal: 12,
      borderRadius: 10,
      borderWidth: 1,
      borderColor: theme.border,
      backgroundColor: theme.bg,
      color: theme.text,
      fontSize: 15,
    },
    reply: { height: 44, paddingHorizontal: 16, borderRadius: 10, backgroundColor: theme.accent, justifyContent: 'center' },
    replyText: { color: '#ffffff', fontWeight: '700', fontSize: 15 },
    hint: { fontSize: 13, color: theme.muted },
  })
