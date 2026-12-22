<script setup lang="ts">
// The account and security page of the signed-in account window: the recovery
// code while one is waiting to be saved, which account and which machine this
// is, this machine's fingerprint, and the record of what other machines did.
//
// Copying the fingerprint is the parent's act (it owns the clipboard timer);
// this page only shows the result.
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { relativeTime } from '../../../lib/relativeTime'
import RecoveryCodeCard from './RecoveryCodeCard.vue'
import { grouped } from './format'
import type { LinkStatus, RecoveryCode, RecoveryElsewhere, TrustNotice } from './types'

const props = withDefaults(defineProps<{
  signedIn: boolean
  tokenOnly: boolean
  status: LinkStatus | null
  verified: boolean
  verifyPending: boolean
  copiedFingerprint: boolean
  logNotices: TrustNotice[]
  logByDevice: { key: string; label: string; count: number }[]
  /** A new recovery code waiting to be saved; null when there is none. */
  recovery: RecoveryCode | null
  /** A new code waiting on another computer instead; null when there is none. */
  recoveryElsewhere?: RecoveryElsewhere | null
  /** This computer tried to replace the code and another one had just done
   *  it: the new code is that one's, and nothing here needs redoing. */
  recoveryRaced?: boolean
  /** The account has widget keys, so a code can be entered or replaced. */
  recoveryAvailable?: boolean
  /** A new code is being made here. */
  replaceBusy?: boolean
  /** Why making a new code failed, as an i18n key; '' when it did not. */
  replaceError?: string
}>(), { recoveryElsewhere: null, recoveryRaced: false, recoveryAvailable: false, replaceBusy: false, replaceError: '' })

const emit = defineEmits<{
  (e: 'copy-fingerprint'): void
  (e: 'confirm-recovery', last4: string): void
  (e: 'dismiss-raced'): void
  (e: 'enter-recovery'): void
  (e: 'replace-recovery'): void
}>()

const { t } = useI18n()

const copyFingerprint = (): void => emit('copy-fingerprint')

/** Making a new code asks once first: the saved one stops working. */
const confirmingReplace = ref(false)
function replace(): void {
  confirmingReplace.value = false
  emit('replace-recovery')
}

/** "Online · made 10 minutes ago" for the computer holding the waiting code. */
const elsewhereWhen = computed(() => {
  const other = props.recoveryElsewhere
  if (!other) return ''
  const at = Date.parse(other.at)
  const { unit, count } = relativeTime(Number.isFinite(at) ? at : Date.now(), Date.now())
  const ago = t(`time.ago-${unit}`, { count }, count)
  return t(other.online ? 'account.recovery.elsewhere-online' : 'account.recovery.elsewhere-offline', { ago })
})
</script>

<template>
  <div class="acct-page">
    <h1 class="page-title">{{ t('account.nav.security') }}</h1>
    <p v-if="recoveryRaced && recoveryElsewhere" class="rc-raced" role="status" data-recovery-raced>
      <span class="rc-raced-dot" aria-hidden="true">●</span>
      <b>{{ t('account.recovery.raced-title') }}</b>
      <span class="rc-raced-body">{{ t('account.recovery.raced-body', { device: recoveryElsewhere.name }) }}</span>
      <button type="button" class="btn ghost small" data-act="dismiss-raced" @click="emit('dismiss-raced')">
        {{ t('account.recovery.raced-ok') }}
      </button>
    </p>
    <!-- First, and until it is confirmed: a code that is lost before it is
         saved cannot be shown again. -->
    <RecoveryCodeCard v-if="recovery" :code="recovery.code" @confirm="(last4) => emit('confirm-recovery', last4)" />
    <!-- The code is waiting on another computer: it can only be saved there,
         so this says which one and when, and nothing here can act on it. -->
    <section
      v-else-if="recoveryElsewhere"
      class="rc-else"
      :class="{ lit: recoveryRaced }"
      data-recovery-elsewhere
    >
      <h2 class="rc-else-title">{{ t('account.recovery.elsewhere-title') }}</h2>
      <p class="rc-else-body">{{ t('account.recovery.elsewhere-body') }}</p>
      <div class="rc-else-row">
        <span class="rc-else-ic" aria-hidden="true">▭</span>
        <div>
          <div class="rc-else-name">{{ recoveryElsewhere.name }}</div>
          <div class="rc-else-when">{{ elsewhereWhen }}</div>
        </div>
      </div>
    </section>
    <!-- Here whenever the account has widget keys, not only when something is wrong:
         someone who has just reinstalled comes looking for it before
         anything has failed. -->
    <section v-if="signedIn && recoveryAvailable" class="card rc-tools" data-recovery-entry>
      <div class="rc-tool">
        <div class="rc-grow">
          <div class="rc-t">{{ t('account.recovery.entry-title') }}</div>
          <div class="rc-d">{{ t('account.recovery.entry-body') }}</div>
        </div>
        <button type="button" class="btn ghost small" data-act="enter-recovery" @click="emit('enter-recovery')">
          {{ t('account.recovery.entry-button') }}
        </button>
      </div>
      <!-- Hidden while a new code waits to be saved here: that one comes first. -->
      <div v-if="!recovery" class="rc-tool" data-recovery-replace>
        <div class="rc-grow">
          <div class="rc-t">{{ t('account.recovery.replace-title') }}</div>
          <div class="rc-d">
            {{ confirmingReplace ? t('account.recovery.replace-confirm') : t('account.recovery.replace-body') }}
          </div>
          <p v-if="replaceError" class="rc-err" role="alert" data-replace-error>{{ t(replaceError) }}</p>
        </div>
        <template v-if="confirmingReplace">
          <button type="button" class="btn ghost small" data-act="replace-cancel" @click="confirmingReplace = false">
            {{ t('account.recovery.replace-cancel') }}
          </button>
          <button type="button" class="btn primary small" data-act="replace-go" @click="replace">
            {{ t('account.recovery.replace-go') }}
          </button>
        </template>
        <button
          v-else
          type="button"
          class="btn ghost small"
          data-act="replace-recovery"
          :disabled="replaceBusy"
          @click="confirmingReplace = true"
        >
          {{ t('account.recovery.replace-button') }}
        </button>
      </div>
    </section>
    <div class="card">
      <template v-if="signedIn">
        <!-- No link-state row: the overview's network card and the sidebar
             both say it, on every page. -->
        <div class="kv">
          <span>{{ t('settings.p2p.account.email') }}</span>
          <span>
            {{ status?.accountEmail }}
            <span v-if="verified" class="tick" :title="t('settings.p2p.account.verified')">✓</span>
            <!-- The notice below says the same thing, and it is below the
                 device id and the identity block — far enough down that
                 somebody reading the address itself would not see it. This
                 is the state of *this line*, so it belongs on it. -->
            <span v-else-if="signedIn" class="unverified">
              {{ t('settings.p2p.account.not-verified') }}
            </span>
            <!-- The pill can outlive the notice below it (a resend hides
                 that block), and a warning with no next step is a warning
                 nobody can act on. -->
            <span v-if="!verified && signedIn && !verifyPending" class="unverified-next">
              {{ t('settings.p2p.account.not-verified-next') }}
            </span>
          </span>
        </div>
        <div v-if="status?.displayName" class="kv">
          <span>{{ t('settings.p2p.account.display-name') }}</span><span>{{ status.displayName }}</span>
        </div>
      </template>
      <div v-else class="kv">
        <span>{{ t('settings.p2p.token') }}</span><span>{{ t('account.token-stored') }}</span>
      </div>
      <!-- A token reaches the relay but names no account, so the directory
           has nothing to list and there is nobody to pair with. Worth
           saying, because the window otherwise looks broken rather than
           half configured. -->
      <p v-if="tokenOnly" class="hint">{{ t('settings.p2p.token-only-note') }}</p>
      <div v-if="status?.deviceId" class="kv">
        <span>{{ t('settings.p2p.device-id') }}</span><span class="mono">{{ status.deviceId }}</span>
      </div>
      <!-- **The only reason this line exists is so that the confirmation box
           on another machine has something to check against.** Pairing asks
           a person to type this machine's first four characters over there;
           until this was here, that box asked for a value the app never
           showed anywhere, so the step could only be guessed at or asked
           for — and a value asked for over the wire is exactly what the
           comparison is meant to catch. It is not decoration. -->
      <div v-if="status?.selfFingerprint" class="kv">
        <span>{{ t('settings.p2p.fingerprint') }}</span>
        <span class="fp-row">
          <code class="mono fp-value">{{ grouped(status.selfFingerprint) }}</code>
          <button
            class="fp-copy"
            :title="t('settings.p2p.fingerprint-copy')"
            @click="copyFingerprint"
          >
            {{ copiedFingerprint ? t('settings.p2p.fingerprint-copied')
                                 : t('settings.p2p.fingerprint-copy') }}
          </button>
        </span>
      </div>

      <!-- The receipts: pairings, first sightings and commands other machines
           ran here. Worth keeping, not worth a card each, so they are one
           folded line per device. The refusals in force are on the overview. -->
      <div v-if="signedIn && logNotices.length" class="ident">
        <p class="ident-label">{{ t('settings.p2p.trust.notices-title') }}</p>
        <!-- Collapsed, and no JavaScript: <details> is the one control the
             platform already has for "keep this, do not show it to me".
             One line per delivery is the right record and the wrong list. -->
        <details v-if="logNotices.length" class="cmd-log">
          <summary>
            {{ t('settings.p2p.pair.commands-summary', { count: logNotices.length }) }}
          </summary>
          <p v-for="row in logByDevice" :key="row.key" class="cmd-line">
            {{ t('settings.p2p.pair.log-line', { device: row.label, count: row.count }) }}
          </p>
        </details>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* Amber like the recovery code card: something to do, on another computer. */
.rc-else {
  margin: 12px 0; padding: 14px 16px;
  border: 1px solid color-mix(in srgb, var(--attention-fg) 55%, transparent);
  border-radius: var(--radius-md);
  background: color-mix(in srgb, var(--attention-fg) 9%, var(--bg-base));
}
/* After a lost race: the card the bar above points at. */
.rc-else.lit { border-width: 2px; border-color: var(--attention-fg); background: var(--bg-base); }
.rc-raced {
  display: flex; align-items: center; gap: 8px; margin: 12px 0; padding: 10px 12px 10px 14px;
  border: 1px solid color-mix(in srgb, var(--attention-fg) 55%, transparent);
  border-radius: var(--radius-md);
  background: color-mix(in srgb, var(--attention-fg) 9%, var(--bg-base));
  font-size: 12.5px; color: var(--text-primary);
}
.rc-raced-dot { color: var(--attention-fg); font-size: 10px; }
.rc-raced b { color: var(--text-bright); white-space: nowrap; }
.rc-raced-body { flex: 1; min-width: 0; }
.rc-else-title { margin: 0; font-size: 13px; font-weight: 600; color: var(--text-bright); }
.rc-else-body { margin: 4px 0 10px; font-size: 12px; line-height: 1.5; color: var(--text-primary); }
.rc-else-row {
  display: flex; align-items: center; gap: 12px; padding: 10px 12px;
  border: 1px solid var(--border-default); border-radius: var(--radius-sm); background: var(--bg-base);
}
.rc-else-ic {
  width: 28px; height: 28px; flex: none; display: grid; place-items: center;
  border: 1px solid var(--border-default); border-radius: var(--radius-sm); color: var(--accent-fg);
}
.card.rc-tools { padding: 0; }
.rc-tool { display: flex; align-items: center; gap: 10px; padding: 12px 14px; border-top: 1px solid var(--border-muted); }
.rc-tool:first-child { border-top: none; }
.rc-grow { flex: 1; min-width: 0; }
.rc-t { font-size: 13px; font-weight: 600; color: var(--text-bright); }
.rc-d { margin-top: 2px; font-size: 12px; line-height: 1.5; color: var(--text-secondary); }
.rc-err { margin: 4px 0 0; font-size: 12px; color: var(--danger-fg); }
.rc-else-name { font-size: 13px; font-weight: 600; color: var(--text-bright); }
.rc-else-when { margin-top: 2px; font-size: 11.5px; color: var(--text-secondary); }
</style>
