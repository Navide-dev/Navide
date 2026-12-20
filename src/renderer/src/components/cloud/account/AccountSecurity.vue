<script setup lang="ts">
// The account and security page of the signed-in account window: the recovery
// code while one is waiting to be saved, which account and which machine this
// is, this machine's fingerprint, and the record of what other machines did.
//
// Copying the fingerprint is the parent's act (it owns the clipboard timer);
// this page only shows the result.
import { useI18n } from 'vue-i18n'
import RecoveryCodeCard from './RecoveryCodeCard.vue'
import { grouped } from './format'
import type { LinkStatus, RecoveryCode, TrustNotice } from './types'

defineProps<{
  signedIn: boolean
  tokenOnly: boolean
  status: LinkStatus | null
  state: string
  dotClass: string
  verified: boolean
  verifyPending: boolean
  copiedFingerprint: boolean
  logNotices: TrustNotice[]
  logByDevice: { key: string; label: string; count: number }[]
  /** A new recovery code waiting to be saved; null when there is none. */
  recovery: RecoveryCode | null
}>()

const emit = defineEmits<{
  (e: 'copy-fingerprint'): void
  (e: 'confirm-recovery', last4: string): void
}>()

const { t } = useI18n()

const copyFingerprint = (): void => emit('copy-fingerprint')
</script>

<template>
  <div class="acct-page">
    <h1 class="page-title">{{ t('account.nav.security') }}</h1>
    <!-- First, and until it is confirmed: a code that is lost before it is
         saved cannot be shown again. -->
    <RecoveryCodeCard v-if="recovery" :code="recovery.code" @confirm="(last4) => emit('confirm-recovery', last4)" />
    <div class="card">
      <template v-if="signedIn">
        <!-- First row, because "can this machine reach the others" is the
             first thing anybody opens this window to find out. The address
             answers "which account", which is the second question. -->
        <div class="kv">
          <span>{{ t('settings.p2p.status-label') }}</span>
          <span>
            <span class="dot" :class="dotClass"></span>{{ t('settings.p2p.state-' + state) }}
          </span>
        </div>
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
