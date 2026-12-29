<script setup lang="ts">
// A pane's agent browser in the right panel: what it shows now (once a
// second while the turn runs and the window is in front), or the turn's
// screenshots to page through once it is done. Stop, take over and give
// back act on that pane and its browser view. Taken over, the real page
// sits in the frame and takes clicks, typing and scrolling itself; it steps
// aside whenever anything of the app's would land on top of it (a dialog,
// a menu, settings), the picture standing in until it can come back.
// Opened at half the window, and given back the width it took when it
// closes, unless it was dragged.
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { vTruncate } from '@navide/plugin-ui/foundation'
import { getContext } from '@navide/plugin-ui/shared'
import { useLayoutStore } from '../layout/useLayoutStore'

const props = defineProps<{
  paneId: string
  items: { src: string; caption: string }[]
  index: number
  live: boolean
  stop?: () => void
}>()
const emit = defineEmits<{ close: [] }>()

const LIVE_MS = 1000
const at = ref(props.index)
watch(() => props.index, (i) => { at.value = i })
const item = computed(() => props.items[Math.min(Math.max(at.value, 0), props.items.length - 1)])
function step(by: number): void {
  const next = at.value + by
  if (next >= 0 && next < props.items.length) at.value = next
}

type View = {
  url: string; title: string; control: 'agent' | 'user'; state: string
  returning?: { cause: 'idle' | 'request'; seconds: number; note?: string }
}
const view = ref<View | null>(null)
const liveSrc = ref('')
const taken = computed(() => view.value?.control === 'user')
/** The page is about to go back to the agent by itself. */
const returning = computed(() => (taken.value ? view.value?.returning : undefined))
const AGENT_ASKS = /^Agent asks to continue(: )?/
const askedNote = computed(() => (returning.value?.note ?? '').replace(AGENT_ASKS, ''))
const host = computed(() => {
  try {
    return view.value?.url ? new URL(view.value.url).host : ''
  } catch {
    return ''
  }
})
const picture = computed(() => (props.live && liveSrc.value) || item.value?.src || '')

let windowShown = true
let timer = 0
let disposed = false
async function refresh(): Promise<void> {
  const api = window.agentTeam
  if (!api?.paneBrowserView) return
  view.value = await api.paneBrowserView(props.paneId).catch(() => null)
  if (!props.live || taken.value || !windowShown || !api.paneBrowserShot) return
  const dataUrl = (await api.paneBrowserShot(props.paneId).catch(() => null))?.dataUrl
  if (dataUrl) liveSrc.value = dataUrl
}
function tick(): void {
  clearTimeout(timer)
  void refresh().finally(() => {
    if (!disposed && (props.live || taken.value) && windowShown) timer = window.setTimeout(tick, LIVE_MS)
  })
}
watch([() => props.live, taken], () => tick())
const offWindow = window.agentTeam?.onWindowVisibility?.((visible: boolean) => { windowShown = visible; tick(); place() })

async function control(take: boolean): Promise<void> {
  await window.agentTeam?.paneBrowserControl?.(props.paneId, take)
  await refresh()
}

async function hold(): Promise<void> {
  await window.agentTeam?.paneBrowserHold?.(props.paneId)
  await refresh()
}

/** Closing the panel hands back a page the person had. */
function close(): void {
  if (taken.value) void window.agentTeam?.paneBrowserClosed?.(props.paneId)
  emit('close')
}

// The real page in the frame while taken over, nowhere otherwise.
const frame = ref<HTMLElement | null>(null)
const embedded = ref(false)
const context = getContext()
let placed = ''
/** Something of the app's lies over the frame: a point of it is topped by an element outside it. */
function covered(el: HTMLElement, r: DOMRect): boolean {
  for (const fx of [0.05, 0.5, 0.95]) {
    for (const fy of [0.05, 0.5, 0.95]) {
      const top = document.elementFromPoint(r.left + r.width * fx, r.top + r.height * fy)
      if (top && !el.contains(top)) return true
    }
  }
  return false
}
function place(): void {
  const el = frame.value
  const r = el?.getBoundingClientRect()
  const show = !!el && !!r && taken.value && !disposed && windowShown && r.width > 0 && r.height > 0
    && context.modalOpen !== true && !covered(el, r)
  const rect = show && r ? { x: r.left, y: r.top, width: r.width, height: r.height } : null
  const key = JSON.stringify(rect)
  if (key === placed) return
  placed = key
  embedded.value = !!rect
  void window.agentTeam?.paneBrowserEmbed?.(props.paneId, rect)
}
let frameQueued = 0
function placeSoon(): void {
  if (frameQueued) return
  frameQueued = requestAnimationFrame(() => { frameQueued = 0; place() })
}
watch([taken, () => context.modalOpen], placeSoon)
const resized = typeof ResizeObserver === 'function' ? new ResizeObserver(placeSoon) : null
const mutated = typeof MutationObserver === 'function' ? new MutationObserver(placeSoon) : null

// Half the window when it opens; the earlier width back when it closes,
// unless the person dragged it meanwhile.
const layout = useLayoutStore()
let before = 0
let set = 0
onMounted(() => {
  tick()
  if (frame.value) resized?.observe(frame.value)
  mutated?.observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ['class', 'style'] })
  window.addEventListener('resize', placeSoon)
  const now = layout.layout.value.slots.right.size
  const half = Math.round(window.innerWidth * 0.5)
  if (now < half) {
    before = now
    layout.setSlotSize('right', half)
    set = layout.layout.value.slots.right.size
  }
})
onBeforeUnmount(() => {
  disposed = true
  clearTimeout(timer)
  offWindow?.()
  resized?.disconnect()
  mutated?.disconnect()
  window.removeEventListener('resize', placeSoon)
  cancelAnimationFrame(frameQueued)
  if (placed !== '' && placed !== 'null') void window.agentTeam?.paneBrowserEmbed?.(props.paneId, null)
  if (before && layout.layout.value.slots.right.size === set) layout.setSlotSize('right', before)
})
</script>

<template>
  <div class="bp" data-testid="preview-browser">
    <header class="bp-head">
      <div class="bp-title">
        <b>{{ $t('preview.browser.title') }}</b>
        <span v-truncate>
          <i class="bp-dot" :class="{ idle: !live }" aria-hidden="true"></i>{{ taken ? $t('preview.browser.taken') : live ? $t('preview.browser.working') : $t('preview.browser.done') }}<template v-if="host"> · {{ host }}</template>
        </span>
      </div>
      <button v-if="live && stop" type="button" class="bp-btn bp-stop" data-testid="preview-browser-stop" @click="stop()">◉ {{ $t('preview.browser.stop') }}</button>
      <button
        v-if="view"
        type="button"
        class="bp-btn"
        :class="{ primary: live && !taken }"
        data-testid="preview-browser-control"
        @click="control(!taken)"
      >
        {{ taken ? $t('preview.browser.give-back') : $t('preview.browser.take-over') }}
      </button>
      <button type="button" class="bp-x" :aria-label="$t('preview.close')" :title="$t('preview.close')" @click="close()">✕</button>
    </header>
    <div v-if="view" class="bp-tabs"><span class="bp-tab" v-truncate>{{ view.title || host }}</span></div>
    <div v-if="view?.url" class="bp-url" v-truncate>{{ view.url }}</div>
    <div ref="frame" class="bp-frame" :class="{ embedded }">
      <img v-if="picture" :src="picture" alt="" class="bp-img" data-testid="preview-browser-picture" />
    </div>
    <footer class="bp-foot">
      <template v-if="returning">
        <span class="bp-cap" v-truncate data-testid="preview-browser-returning">{{
          returning.cause === 'idle' ? $t('preview.browser.returning-idle', { n: returning.seconds })
          : askedNote ? $t('preview.browser.returning-asked-note', { n: returning.seconds, note: askedNote })
            : $t('preview.browser.returning-asked', { n: returning.seconds })
        }}</span>
        <button type="button" class="bp-btn" data-testid="preview-browser-hold" @click="hold()">{{ $t('preview.browser.hold') }}</button>
      </template>
      <template v-else-if="taken">
        <span class="bp-cap" v-truncate>{{ $t('preview.browser.taken-hint') }}</span>
      </template>
      <template v-else-if="live">
        <span class="bp-cap" v-truncate>{{ $t('preview.browser.live') }}</span>
      </template>
      <template v-else-if="item">
        <template v-if="items.length > 1">
          <button type="button" class="bp-nav" data-testid="preview-image-prev" :disabled="at <= 0" :aria-label="$t('preview.image-prev')" @click="step(-1)">‹</button>
          <span class="bp-count">{{ at + 1 }} / {{ items.length }}</span>
          <button type="button" class="bp-nav" data-testid="preview-image-next" :disabled="at >= items.length - 1" :aria-label="$t('preview.image-next')" @click="step(1)">›</button>
        </template>
        <span class="bp-cap" v-truncate :title="item.caption">{{ item.caption }}</span>
      </template>
    </footer>
  </div>
</template>

<style scoped>
.bp { display: flex; flex-direction: column; height: 100%; min-height: 0; background: var(--bg-base); }
.bp-head { display: flex; align-items: center; gap: 8px; padding: 12px 12px 10px 16px; border-bottom: 1px solid var(--border-muted); }
.bp-title { flex: 1 1 auto; min-width: 0; display: flex; flex-direction: column; }
.bp-title b { font-size: var(--font-md, 15px); color: var(--text-bright); }
.bp-title span { font-size: var(--font-xs); color: var(--text-secondary); overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.bp-dot { display: inline-block; width: 7px; height: 7px; margin-right: 6px; border-radius: 50%; background: var(--success-fg); vertical-align: 1px; }
.bp-dot.idle { background: var(--text-muted); }
.bp-btn {
  flex: none;
  height: 30px;
  padding: 0 12px;
  border: 1px solid var(--border-default);
  border-radius: 15px;
  background: var(--bg-elevated);
  color: var(--text-primary);
  font-size: var(--font-xs);
  cursor: pointer;
}
.bp-btn.primary { border-color: transparent; background: var(--accent-emphasis); color: var(--text-on-emphasis); }
.bp-stop { border-color: transparent; background: transparent; color: var(--danger-fg); }
.bp-x { flex: none; width: 28px; height: 28px; border: 0; background: transparent; color: var(--text-secondary); font-size: 16px; cursor: pointer; }
.bp-tabs { display: flex; padding: 8px 12px 0; background: var(--bg-subtle); }
.bp-tab {
  max-width: 60%;
  padding: 7px 14px;
  border: 1px solid var(--border-muted);
  border-bottom: 0;
  border-radius: 8px 8px 0 0;
  background: var(--bg-base);
  color: var(--text-primary);
  font-size: var(--font-xs);
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}
.bp-url {
  margin: 7px 12px;
  padding: 4px 12px;
  border-radius: 12px;
  background: var(--bg-subtle);
  color: var(--text-primary);
  font-family: var(--font-mono);
  font-size: var(--font-xs);
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}
.bp-frame { flex: 1 1 auto; min-height: 0; overflow: auto; border-top: 1px solid var(--border-muted); background: var(--bg-subtle); }
.bp-img { display: block; width: 100%; height: auto; }
.bp-frame.embedded { overflow: hidden; }
.bp-foot { display: flex; align-items: center; gap: 8px; min-height: 36px; padding: 6px 14px; border-top: 1px solid var(--border-muted); color: var(--text-secondary); font-size: var(--font-xs); }
.bp-cap { flex: 1 1 auto; min-width: 0; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.bp-count { flex: none; font-variant-numeric: tabular-nums; }
.bp-nav {
  flex: none;
  padding: 0 8px;
  border: 1px solid var(--border-muted);
  border-radius: var(--radius-sm);
  background: var(--bg-elevated);
  color: var(--text-primary);
  line-height: 22px;
  cursor: pointer;
}
.bp-nav:disabled { opacity: 0.4; cursor: default; }
</style>
