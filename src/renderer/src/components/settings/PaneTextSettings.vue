<script setup lang="ts">
// Settings ▸ Appearance ▸ Pane text: conversation text (the rich view) and
// code & terminal text, side by side. Every value applies live in every
// window; a colour left unset follows the theme.
import { computed, onMounted, ref, type Ref } from 'vue'
import { useTheme } from '@navide/plugin-ui/foundation'
import { readXtermTheme } from '@navide/plugin-ui'
import { isMacPlatform } from '@navide/plugin-ui/shared'
import {
  chatFontSize,
  chatFontStack,
  codeFontStack,
  installTerminalFontSizeSync,
  paneText,
  setChatFontSize,
  setPaneText,
  setTerminalFontSize,
  terminalFontSize,
} from '@navide/terminal'
import { CHAT_FONT_CANDIDATES, CODE_FONT_CANDIDATES, installedFonts } from '../../lib/installedFonts'
import SettingsSection from './SettingsSection.vue'
import SettingsCard from './SettingsCard.vue'

installTerminalFontSizeSync()

type TextKey = keyof typeof paneText
type FontKey = 'chatFontFamily' | 'codeFontFamily'

// Quotes make it a value no font name can take (cleanFontName refuses them).
const OTHER_FONT = '"other"'
const CODE_SAMPLE = 'formatPrice(total) // NT$12,800'

const { theme, customOverrides } = useTheme()

const chatFonts = ref<string[]>([])
const codeFonts = ref<string[]>([])
onMounted(() => {
  chatFonts.value = installedFonts(CHAT_FONT_CANDIDATES)
  codeFonts.value = installedFonts(CODE_FONT_CANDIDATES)
})

function toHex(value: string): string {
  const s = value.trim()
  if (/^#[0-9a-fA-F]{6}$/.test(s)) return s.toLowerCase()
  if (/^#[0-9a-fA-F]{3}$/.test(s)) return ('#' + s.slice(1).split('').map((c) => c + c).join('')).toLowerCase()
  return '#000000'
}

function cssToken(name: string): string {
  if (typeof document === 'undefined') return ''
  return getComputedStyle(document.documentElement).getPropertyValue(name)
}

/** The theme's own colours, shown while a colour is unset. */
const themeColors = computed(() => {
  void theme.value
  void customOverrides.value
  const xterm = readXtermTheme()
  return {
    chatColor: toHex(cssToken('--text-primary')),
    chatBackground: toHex(cssToken('--bg-base')),
    codeColor: toHex(xterm.foreground ?? ''),
    codeBackground: toHex(xterm.background ?? ''),
  } as Record<TextKey, string>
})

function shownColor(key: TextKey): string {
  return paneText[key].value || themeColors.value[key]
}

// Picking with the colour wheel fires on every move; write once it settles.
const colorTimers = new Map<TextKey, ReturnType<typeof setTimeout>>()
function onPickColor(key: TextKey, value: string): void {
  clearTimeout(colorTimers.get(key))
  colorTimers.set(key, setTimeout(() => setPaneText(key, value), 150))
}

const typing = ref<Record<FontKey, boolean>>({ chatFontFamily: false, codeFontFamily: false })
const drafts = ref<Record<FontKey, string>>({ chatFontFamily: '', codeFontFamily: '' })

function fontOptions(key: FontKey): string[] {
  const list = key === 'chatFontFamily' ? chatFonts.value : codeFonts.value
  const current = paneText[key].value
  return current && !list.includes(current) ? [...list, current] : list
}

function onPickFont(key: FontKey, value: string): void {
  if (value === OTHER_FONT) {
    drafts.value[key] = paneText[key].value
    typing.value[key] = true
    return
  }
  typing.value[key] = false
  setPaneText(key, value)
}

function commitTyped(key: FontKey): void {
  if (!typing.value[key]) return
  typing.value[key] = false
  setPaneText(key, drafts.value[key])
}

interface Group {
  id: 'chat' | 'code'
  title: string
  hint: string
  size: Ref<number>
  setSize: (n: number) => void
  font: FontKey
  color: TextKey
  colorHint?: string
  background: TextKey
  preview: string
  previewFont: string
  previewSize: number
}

const groups = computed<Group[]>(() => [
  {
    id: 'chat',
    title: 'settings.appearance.pane-text-chat',
    hint: 'settings.appearance.pane-text-chat-hint',
    size: chatFontSize,
    setSize: setChatFontSize,
    font: 'chatFontFamily',
    color: 'chatColor',
    background: 'chatBackground',
    preview: 'settings.appearance.pane-text-chat-sample',
    previewFont: chatFontStack(paneText.chatFontFamily.value) || 'var(--font-ui)',
    previewSize: chatFontSize.value,
  },
  {
    id: 'code',
    title: 'settings.appearance.pane-text-code',
    hint: 'settings.appearance.pane-text-code-hint',
    size: terminalFontSize,
    setSize: setTerminalFontSize,
    font: 'codeFontFamily',
    color: 'codeColor',
    colorHint: 'settings.appearance.pane-text-code-color-hint',
    background: 'codeBackground',
    preview: '',
    previewFont: codeFontStack(paneText.codeFontFamily.value),
    previewSize: terminalFontSize.value,
  },
])
</script>

<template>
  <SettingsSection :label="$t('settings.section.pane-text')">
    <div class="pt" data-settings-section="appearance-pane-text">
      <p class="pt-hint">{{ $t('settings.appearance.pane-text-hint', isMacPlatform() ? { keys: '⌘= / ⌘-', reset: '⌘0' } : { keys: 'Ctrl+= / Ctrl+-', reset: 'Ctrl+0' }) }}</p>
      <div class="pt-groups">
        <div v-for="g in groups" :key="g.id" class="pt-group" :data-testid="`pane-text-${g.id}`">
          <h3 class="pt-group-title">{{ $t(g.title) }}</h3>
          <p class="pt-group-hint">{{ $t(g.hint) }}</p>
          <SettingsCard>
            <div class="pt-row pt-row-inline">
              <span class="pt-row-title">{{ $t('settings.appearance.pane-text-size') }}</span>
              <div class="pt-stepper">
                <button
                  type="button"
                  class="pt-step"
                  :data-testid="`pane-text-${g.id}-smaller`"
                  :disabled="g.size.value <= 1"
                  :aria-label="$t('settings.appearance.pane-text-smaller')"
                  @click="g.setSize(g.size.value - 1)"
                >−</button>
                <span class="pt-size" :data-testid="`pane-text-${g.id}-size`">{{ g.size.value }} px</span>
                <button
                  type="button"
                  class="pt-step"
                  :data-testid="`pane-text-${g.id}-larger`"
                  :aria-label="$t('settings.appearance.pane-text-larger')"
                  @click="g.setSize(g.size.value + 1)"
                >+</button>
              </div>
            </div>
            <div class="pt-row">
              <span class="pt-row-title">{{ $t('settings.appearance.pane-text-font') }}</span>
              <div class="pt-font">
                <select
                  class="pt-select"
                  :data-testid="`pane-text-${g.id}-font`"
                  :value="typing[g.font] ? OTHER_FONT : paneText[g.font].value"
                  :aria-label="$t('settings.appearance.pane-text-font')"
                  @change="onPickFont(g.font, ($event.target as HTMLSelectElement).value)"
                >
                  <option value="">{{ $t('settings.appearance.pane-text-font-default') }}</option>
                  <option v-for="f in fontOptions(g.font)" :key="f" :value="f">{{ f }}</option>
                  <option :value="OTHER_FONT">{{ $t('settings.appearance.pane-text-font-other') }}</option>
                </select>
                <input
                  v-if="typing[g.font]"
                  v-model="drafts[g.font]"
                  class="pt-font-input"
                  :data-testid="`pane-text-${g.id}-font-input`"
                  :placeholder="$t('settings.appearance.pane-text-font-placeholder')"
                  :aria-label="$t('settings.appearance.pane-text-font-placeholder')"
                  spellcheck="false"
                  @keydown.enter.prevent="commitTyped(g.font)"
                  @blur="commitTyped(g.font)"
                />
              </div>
            </div>
            <div v-for="key in [g.color, g.background]" :key="key" class="pt-row">
              <span class="pt-row-title">{{ $t(key === g.color ? 'settings.appearance.pane-text-color' : 'settings.appearance.pane-text-background') }}</span>
              <span v-if="key === g.color && g.colorHint" class="pt-row-desc">{{ $t(g.colorHint) }}</span>
              <div class="pt-color">
                <input
                  type="color"
                  class="pt-swatch"
                  :data-testid="`pane-text-${key}`"
                  :value="shownColor(key)"
                  :aria-label="$t(key === g.color ? 'settings.appearance.pane-text-color' : 'settings.appearance.pane-text-background')"
                  @input="onPickColor(key, ($event.target as HTMLInputElement).value)"
                />
                <span class="pt-hex">{{ shownColor(key) }}</span>
                <button
                  v-if="paneText[key].value"
                  type="button"
                  class="pt-follow"
                  :data-testid="`pane-text-${key}-follow`"
                  @click="setPaneText(key, '')"
                >{{ $t('settings.appearance.pane-text-follow-theme') }}</button>
              </div>
              <div
                v-if="key === g.background"
                class="pt-preview"
                :class="{ 'pt-preview-code': g.id === 'code' }"
                :data-testid="`pane-text-${g.id}-preview`"
                :style="{
                  fontFamily: g.previewFont,
                  fontSize: `${g.previewSize}px`,
                  color: shownColor(g.color),
                  background: shownColor(g.background),
                }"
              >{{ g.preview ? $t(g.preview) : CODE_SAMPLE }}</div>
            </div>
          </SettingsCard>
        </div>
      </div>
    </div>
  </SettingsSection>
</template>

<style scoped>
.pt-hint { margin: 0 0 14px; font-size: var(--font-xs); color: var(--text-secondary); text-wrap: pretty; }
/* Two groups side by side; one above the other when the page is narrow. */
.pt-groups {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
  gap: 16px;
  align-items: start;
}
.pt-group-title { margin: 0; font-size: var(--font-row-title); font-weight: 600; color: var(--text-bright); }
.pt-group-hint { margin: 2px 0 8px; font-size: var(--font-row-desc); color: var(--text-secondary); }
.pt-row {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 6px;
  padding: var(--space-row-y) var(--space-row-x);
}
.pt-row-inline { flex-direction: row; align-items: center; justify-content: space-between; }
.pt-row-title { font-size: var(--font-row-title); font-weight: 600; color: var(--text-bright); }
.pt-row-desc { margin-top: -4px; font-size: var(--font-row-desc); color: var(--text-secondary); }
.pt-stepper { display: flex; align-items: center; gap: 8px; }
.pt-step {
  width: 24px;
  height: 24px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-sm);
  background: var(--bg-elevated);
  color: var(--text-primary);
  cursor: pointer;
  line-height: 1;
}
.pt-step:hover:not(:disabled) { border-color: var(--accent-focus); }
.pt-step:disabled { opacity: 0.5; cursor: default; }
.pt-size { min-width: 44px; text-align: center; font-size: var(--font-xs); color: var(--text-primary); font-variant-numeric: tabular-nums; }
.pt-font { display: flex; flex-wrap: wrap; gap: 8px; max-width: 100%; }
.pt-select { min-width: 168px; max-width: 100%; }
.pt-font-input { min-width: 168px; max-width: 100%; }
.pt-color { display: flex; align-items: center; gap: 8px; }
.pt-swatch {
  width: 28px;
  height: 22px;
  padding: 0;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-sm);
  background: transparent;
  cursor: pointer;
  flex-shrink: 0;
}
.pt-hex { font-family: var(--font-mono); font-size: var(--font-xs); color: var(--text-secondary); }
.pt-follow {
  padding: 0;
  border: none;
  background: none;
  color: var(--accent-fg);
  font-size: var(--font-xs);
  cursor: pointer;
}
.pt-follow:hover { text-decoration: underline; }
.pt-preview {
  align-self: stretch;
  margin-top: 6px;
  padding: 10px 12px;
  border: 1px solid var(--border-muted);
  border-radius: var(--radius-md);
  line-height: 1.6;
  overflow-wrap: anywhere;
}
.pt-preview-code { white-space: pre-wrap; line-height: 1.45; }
</style>
