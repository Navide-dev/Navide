<script setup lang="ts">
// The left column of the signed-in account window: who is signed in, whether
// the link is up, the four pages, and the way out.
//
// When the window is too narrow for two columns it becomes a bar across the
// top instead — identity and status on one line, the pages on the next — and
// sign-out moves to the foot of the page (AccountModal draws that copy). The
// switch is a container query on the window itself, not on the screen.
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { vTruncate } from '@navide/plugin-ui/foundation'
import type { LegalRoute } from '../../../../../shared/legalLinks'
import NavideCloudMark from '../../NavideCloudMark.vue'
import { ACCOUNT_SECTIONS, type AccountSection, type LinkStatus } from './types'

const props = defineProps<{
  signedIn: boolean
  tokenOnly: boolean
  status: LinkStatus | null
  verified: boolean
  loaded: boolean
  state: string
  dotClass: string
  busy: boolean
  /** Waiting on somebody, shown as a badge. */
  overviewCount: number
  /** Machines on the account; null until the list has arrived. */
  computersCount: number | null
  /** Phones on the account; null until that list is known here. */
  phonesCount: number | null
  /** Something on the account page wants attention. */
  securityAttention: boolean
}>()

const section = defineModel<AccountSection>('section', { required: true })

const emit = defineEmits<{
  (e: 'sign-out'): void
  (e: 'open-legal', route: LegalRoute): void
}>()

const { t } = useI18n()

const signOut = (): void => emit('sign-out')
const openLegal = (route: LegalRoute): void => emit('open-legal', route)

/** What the account is called: the name it chose, else its address. A pasted
 *  token names no account, so it says that instead. */
const name = computed(() => {
  if (props.tokenOnly) return t('account.token-linked')
  return props.status?.displayName || props.status?.accountEmail || ''
})
const initial = computed(() =>
  props.tokenOnly ? '' : (props.status?.displayName || props.status?.accountEmail || '').trim().charAt(0).toUpperCase(),
)

const labels: Record<AccountSection, string> = {
  overview: 'account.nav.overview',
  computers: 'account.nav.computers',
  phones: 'account.nav.phones',
  security: 'account.nav.security',
}

/** The muted number beside a page, where it has one. */
function countFor(key: AccountSection): number | null {
  if (key === 'computers') return props.computersCount
  if (key === 'phones') return props.phonesCount
  return null
}
</script>

<template>
  <aside class="side">
    <div class="side-top">
      <div class="side-who">
        <div class="side-av" aria-hidden="true">
          <template v-if="initial">{{ initial }}</template>
          <NavideCloudMark v-else />
        </div>
        <div class="side-id">
          <div class="side-name" v-truncate>{{ name }}</div>
          <div v-if="signedIn" class="side-mail">
            <span class="side-addr" v-truncate>{{ status?.accountEmail }}</span>
            <span v-if="verified" class="tick" :title="t('settings.p2p.account.verified')">✓</span>
            <span v-else class="unverified">{{ t('settings.p2p.account.not-verified') }}</span>
          </div>
        </div>
      </div>
      <p class="side-state" :class="'st-' + (loaded ? dotClass : 'idle')" data-link-state>
        <span class="dot" :class="loaded ? dotClass : 'idle'"></span>
        {{ loaded ? t('settings.p2p.state-' + state) : t('settings.p2p.loading') }}
      </p>
    </div>

    <nav class="side-nav" :aria-label="t('account.title')">
      <button
        v-for="key in ACCOUNT_SECTIONS"
        :key="key"
        type="button"
        class="side-item"
        :class="{ on: section === key }"
        :aria-current="section === key ? 'page' : undefined"
        :data-nav="key"
        @click="section = key"
      >
        <span class="side-label" v-truncate>{{ t(labels[key]) }}</span>
        <span v-if="key === 'overview' && overviewCount" class="side-badge" data-nav-badge>{{ overviewCount }}</span>
        <span v-else-if="countFor(key) !== null" class="side-n" data-nav-count>{{ countFor(key) }}</span>
        <span
          v-else-if="key === 'security' && securityAttention"
          class="side-attn"
          role="img"
          :aria-label="t('account.nav.attention')"
          :title="t('account.nav.attention')"
          data-nav-attention
        >●</span>
      </button>
    </nav>

    <div class="side-foot">
      <button class="btn ghost side-out" :disabled="busy" @click="signOut">
        {{ t(tokenOnly ? 'settings.p2p.account.remove-token'
                       : 'settings.p2p.account.sign-out') }}
      </button>
      <span class="legal-row side-legal">
        <button class="legal-link" @click="openLegal('privacy')">{{ t('settings.p2p.legal-privacy') }}</button>
        <span aria-hidden="true">·</span>
        <button class="legal-link" @click="openLegal('boundaries')">{{ t('settings.p2p.legal-boundaries') }}</button>
      </span>
    </div>
  </aside>
</template>

<style scoped>
.side {
  width: 220px; flex: none; min-height: 0; overflow-y: auto;
  display: flex; flex-direction: column;
  padding: 20px 14px 14px;
  background: var(--bg-subtle); border-right: 1px solid var(--border-muted);
}
.side-who { display: flex; align-items: center; gap: 10px; padding: 0 6px; min-width: 0; }
.side-av {
  width: 34px; height: 34px; flex: none; display: grid; place-items: center; border-radius: 50%;
  background: var(--accent-subtle); color: var(--accent-fg); font-size: 14px; font-weight: 600;
}
.side-av :deep(.nv-cloud-mark) { width: 20px; height: 15px; }
.side-id { min-width: 0; flex: 1; }
.side-name { font-weight: 600; color: var(--text-bright); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.side-mail { display: flex; align-items: center; gap: 4px; min-width: 0; font-size: 11px; color: var(--text-secondary); }
.side-addr { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.side-mail .tick { margin-left: 0; flex: none; }
.side-mail .unverified { margin-left: 2px; flex: none; }
/* The link's state as a pill: the same words and lamp as everywhere else. */
.side-state {
  align-self: flex-start; display: inline-flex; align-items: center; gap: 5px;
  margin: 10px 6px 14px; padding: 1px 8px; border-radius: var(--radius-pill);
  font-size: 11px; background: var(--bg-muted); color: var(--text-secondary); white-space: nowrap;
}
.side-state .dot { margin-right: 0; }
.side-state.st-ok { background: color-mix(in srgb, var(--success-fg) 12%, transparent); color: var(--success-fg); }
.side-state.st-warn { background: color-mix(in srgb, var(--attention-fg) 14%, transparent); color: var(--attention-fg); }
.side-state.st-err { background: color-mix(in srgb, var(--danger-fg) 12%, transparent); color: var(--danger-fg); }
.side-top { display: flex; flex-direction: column; min-width: 0; }
.side-nav { display: flex; flex-direction: column; gap: 2px; }
.side-item {
  display: flex; align-items: center; gap: 8px; width: 100%; min-width: 0;
  padding: 7px 8px; border: 0; border-radius: var(--radius-sm); background: none;
  font: inherit; font-size: 13px; color: var(--text-primary); text-align: left; cursor: pointer;
}
.side-item:hover { background: var(--bg-muted); }
.side-item.on {
  background: var(--bg-base); color: var(--text-bright); font-weight: 600;
  box-shadow: 0 1px 2px var(--shadow-overlay);
}
.side-item:focus-visible { outline: 2px solid var(--accent-fg); outline-offset: -2px; }
.side-label { flex: 1 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.side-n { flex: none; font-size: 11px; font-weight: 400; color: var(--text-muted); }
.side-badge {
  flex: none; padding: 0 6px; border-radius: 999px; font-size: 11px; font-weight: 600;
  background: var(--accent-fg); color: var(--text-on-emphasis);
}
.side-attn { flex: none; font-size: 11px; color: var(--attention-fg); }
.side-foot { margin-top: auto; padding-top: 14px; }
.side-out { display: block; width: 100%; margin-bottom: 10px; }
.side-foot .side-legal { justify-content: center; margin-left: 0; font-size: 11px; }

/* Too narrow for two columns: a bar across the top. Name and status on the
   first line, the pages on the second; sign-out is drawn at the foot of the
   page instead. */
@container acct (max-width: 679px) {
  .side {
    width: auto; overflow: visible; padding: 12px 16px 0;
    border-right: 0; border-bottom: 1px solid var(--border-muted);
  }
  /* Room on the right for the window's close button, which sits over this bar. */
  .side-top { flex-direction: row; align-items: center; gap: 10px; padding-right: 44px; }
  .side-who { flex: 1; padding: 0; }
  .side-state { align-self: center; margin: 0; }
  .side-nav { flex-direction: row; gap: 4px; margin-top: 8px; overflow-x: auto; }
  .side-item { flex: 1 1 0; justify-content: center; width: auto; border-radius: var(--radius-sm) var(--radius-sm) 0 0; }
  .side-item.on { box-shadow: inset 0 -2px 0 var(--accent-emphasis); }
  .side-label { flex: 0 1 auto; }
  .side-foot { display: none; }
}
</style>
