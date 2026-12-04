<script setup lang="ts">
// The disclosure card (plan B D1/D5, contract 3.4, 3.8, 3.9). One component for
// every surface: the Marketplace detail page and the install/update consent
// dialog. Presentation only: every sentence comes from the contract's pure
// functions and an i18n template, never from text the publisher wrote.
//
// Order (D6): the one-line summary, risk level, then what the scan found that
// the package does not declare (red, the only red on the card), the scan
// sentences, what the package declares (collapsed), what was declared but
// not seen (grey), the fixed scan-coverage and honest-limits text, the fixed
// view-network line, and last the Registry's facts.
//
// View network (R2 MED-3 on 0.2.26): a view is an ordinary web page with network
// access the Host does not filter, while the signed `network` field covers only
// commands and the native backend. `hasViews` (from the manifest's
// `contributes.views`, outside the signed card) says whether the package has
// views: true states it, false (backend or agent tools only) says nothing, and
// unknown (Registry data carries no manifest) states it conditionally.
//
// Provenance (review I1 on #354): listing and detail data is raw Registry
// output that nothing has verified yet; only a prepareInstall result has had
// its disclosure envelope and scanDigest checked. `verified` says which one
// this is, and the card never calls unverified data signed. The `registry`
// facts are unsigned everywhere: they are stated as the Registry's records
// and never feed a "verified" sentence (review F2 on #360).
//
// Sites (scanner 1.2.0): where the scan saw each finding, as file:line:col
// and a short excerpt of the package's own code. The excerpt is the one
// piece of package text on the card: it is shown as code, every invisible
// character spelled out, and only in a collapsed list. Older reports have no
// sites and the list is not shown.
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import type { ManifestDisclosure, RegistryDisclosureFacts } from '../../../shared/pluginDisclosure'
import {
  declaredVsScanned,
  scanSentences,
  type ScanReport,
  type ScanSentence,
  type ScanSite,
} from '../../../shared/pluginDisclosureScan'
import { disclosureClauses, disclosureList } from '../lib/disclosureText'
import { revealInvisibleText } from '../../../shared/pluginAgentTools'
import PluginDisclosureSummary from './PluginDisclosureSummary.vue'
import PluginSourceBadge from './PluginSourceBadge.vue'
import type { PluginSource } from '../../../shared/pluginSource'

const props = withDefaults(defineProps<{
  disclosure: ManifestDisclosure | null | undefined
  scan?: ScanReport | null
  registry?: RegistryDisclosureFacts | null
  /** True only for a prepareInstall result (signature and digests checked). */
  verified?: boolean
  /** Card K3: a package picked from a file. Its disclosure is the Host's
   *  reading of the package's own manifest; no Registry stands behind it. */
  localSource?: boolean
  /** K2: adds the fixed "Source and review" row; absent renders as before. */
  source?: PluginSource
  publisher?: string
  expiresAt?: string | null
  /** R2 MED-6 on #436: whether the package declares views; undefined when the
   *  surface cannot tell (Registry listing data). Not part of the signed card. */
  hasViews?: boolean
  /** Lists the summary one clause per line; for a page with several cards. */
  summaryAsList?: boolean
}>(), {
  // Absent must stay unknown, not Vue's boolean-prop false.
  hasViews: undefined,
})
const { t, te, locale } = useI18n()

const scan = computed(() => (props.disclosure ? props.scan ?? null : null))
const comparison = computed(() =>
  props.disclosure && scan.value ? declaredVsScanned(props.disclosure, scan.value) : null
)
const sentences = computed<ScanSentence[]>(() => (scan.value ? scanSentences(scan.value) : []))
const bodySentences = computed(() => sentences.value.filter((s) => s.key !== 'coverage'))
const coverageSentence = computed(() => sentences.value.find((s) => s.key === 'coverage') ?? null)

function list(values: unknown): string {
  return disclosureList(locale.value, values)
}

/** `coverage` is both a sentence and the prefix of `coverage.incomplete`, so
 * the plain one reads `scan.coverage.base` (nested i18n keys cannot be both).
 * A file's card (localSource) reads `coverage.local`: Navide scanned it on this
 * computer, not the Registry at publish. Marketplace cards are as before. */
function scanKey(key: string): string {
  if (key === 'coverage') return props.localSource ? 'pluginDisclosure.scan.coverage.local' : 'pluginDisclosure.scan.coverage.base'
  return `pluginDisclosure.scan.${key}`
}

/** Third-party text with every invisible character spelled out, so a scanned
 *  string or a Registry fact cannot reorder or hide the card (L3 on #360). */
function reveal(value: unknown): unknown {
  if (typeof value === 'string') return revealInvisibleText(value)
  return Array.isArray(value) ? value.map(reveal) : value
}

function scanText(sentence: ScanSentence): string {
  const p = Object.fromEntries(Object.entries(sentence.params).map(([name, value]) => [name, reveal(value)]))
  const params: Record<string, unknown> = { ...p }
  for (const field of ['commands', 'paths', 'hosts', 'libraries', 'signals']) {
    if (field in p) params[field] = list(p[field])
  }
  if ('reasons' in p) {
    params.reasons = list((p.reasons as string[]).map((r) => t(`pluginDisclosure.incompleteReason.${r}`)))
  }
  if (sentence.key === 'native.unscannable') {
    params.reason = t(`pluginDisclosure.unscannableReason.${String(p.reason)}`, { detail: String(p.detail ?? '') })
  }
  if (sentence.key === 'coverage') params.scannedAt = date(String(p.scannedAt))
  const key = scanKey(sentence.key)
  return te(key) ? t(key, params) : sentence.key
}

interface SiteRow {
  kind: 'command' | 'host' | 'capability'
  key: string
  where: string
  excerpt: string | null
}

const siteRows = computed<SiteRow[]>(() => {
  const report = scan.value
  if (!report) return []
  const found: Array<[SiteRow['kind'], string, ScanSite[] | undefined]> = [
    ...report.shell.calls.map((c): [SiteRow['kind'], string, ScanSite[] | undefined] =>
      ['command', c.subcommand === null ? c.executable : `${c.executable} ${c.subcommand}`, c.sites]),
    ...report.network.hosts.map((h): [SiteRow['kind'], string, ScanSite[] | undefined] => ['host', h.host, h.sites]),
    ...report.capabilities.map((c): [SiteRow['kind'], string, ScanSite[] | undefined] => ['capability', c.address, c.sites]),
  ]
  return found.flatMap(([kind, key, sites]) => (sites ?? []).map((site) => ({
    kind,
    key: revealInvisibleText(key),
    where: revealInvisibleText(`${site.file}:${site.line}:${site.col}`),
    excerpt: site.excerpt === null ? null : revealInvisibleText(site.excerpt),
  })))
})

const clauses = computed(() => (props.disclosure ? disclosureClauses(t, locale.value, props.disclosure) : []))

/** G8: a native backend that declares `web` drives the package's browser
 *  views itself, with the user's site sign-ins. Card text only: the signed
 *  summary is unchanged, so earlier signatures still match. */
const backendDrivesWeb = computed(() =>
  Boolean(props.disclosure?.nativeBackend && props.disclosure.permissions.system.includes('web'))
)
/** G8 M1: with `fs` too, the backend can upload files of the workspace it is
 *  opened in to websites. */
const backendUploadsFiles = computed(() =>
  backendDrivesWeb.value && Boolean(props.disclosure?.permissions.system.includes('fs'))
)
/** G8: a third-party package asked to run its backend outside the sandbox.
 *  Navide grants that only to official `navide.*` packages; this one stays
 *  sandboxed, and the card says so prominently. */
const sandboxRequestRefused = computed(() =>
  props.disclosure?.backendSandbox === 'none' && !props.disclosure.plugin.id.startsWith('navide.')
)

/** F1 on #360: "verified" names only what prepareInstall checked; without a
 *  scan report there is no scan signature to speak of. */
const provenance = computed(() =>
  props.localSource
    ? 'pluginDisclosure.provenance.local'
    : !props.verified
    ? 'pluginDisclosure.provenance.unverified'
    : scan.value
      ? 'pluginDisclosure.provenance.verified'
      : 'pluginDisclosure.provenance.verifiedNoScan'
)

function itemText(prefix: 'undeclared' | 'notSeen', item: { kind: string; key: string }): string {
  const key = `pluginDisclosure.${prefix}.${item.kind}`
  const shown = revealInvisibleText(item.key)
  return te(key) ? t(key, { key: shown }) : `${item.kind}: ${shown}`
}

function date(value: string | null | undefined): string {
  if (!value) return ''
  const parsed = new Date(value)
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleDateString(locale.value)
}

/** Facts in the Registry's own words: stated, never styled as warnings. */
const facts = computed(() => {
  const r = props.registry
  if (!r) return []
  const out: string[] = []
  out.push(
    r.publisher.verifiedDomain
      ? t('pluginDisclosure.registry.domainVerified', { domain: revealInvisibleText(r.publisher.verifiedDomain), date: date(r.publisher.domainVerifiedAt) })
      : t('pluginDisclosure.registry.domainNotVerified')
  )
  // A record of the Registry's, whatever prepareInstall verified (F2 on #360).
  out.push(
    r.signature.signed
      ? t('pluginDisclosure.registry.signedClaim', { keyId: revealInvisibleText(r.signature.keyId ?? '') })
      : t('pluginDisclosure.registry.unsigned')
  )
  const review = r.review.status
  out.push(
    review === 'approved'
      ? t('pluginDisclosure.registry.reviewApproved', { date: date(r.review.reviewedAt) })
      : t(`pluginDisclosure.registry.review.${review}`)
  )
  if (r.review.nativeCodeInspected === true) out.push(t('pluginDisclosure.registry.nativeInspected'))
  else if (r.review.nativeCodeInspected === false) out.push(t('pluginDisclosure.registry.nativeNotInspected'))
  out.push(
    r.scan.secretScan === 'findings'
      ? t('pluginDisclosure.registry.secretFindings', { count: r.scan.secretFindings })
      : t(`pluginDisclosure.registry.secret.${r.scan.secretScan}`)
  )
  if (r.scan.similarityWarning) out.push(t('pluginDisclosure.registry.similar'))
  return out
})
</script>

<template>
  <section class="nv-disclosure" :aria-label="$t('pluginDisclosure.title')">
    <PluginSourceBadge v-if="source" row :source="source" :publisher="publisher" :expires-at="expiresAt" />
    <p v-if="!disclosure" class="nv-disclosure-none">{{ $t('pluginDisclosure.noDisclosure') }}</p>
    <template v-else>
      <p class="nv-disclosure-provenance" :class="verified ? 'nv-disclosure-provenance--verified' : 'nv-disclosure-provenance--unverified'">
        {{ $t(provenance) }}
      </p>
      <PluginDisclosureSummary :disclosure="disclosure" :scan="scan" :as-list="summaryAsList" />

      <div v-if="sandboxRequestRefused" class="nv-disclosure-warning nv-disclosure-sandbox-request" role="alert">
        <h5>{{ $t('pluginDisclosure.sandboxRequest.heading') }}</h5>
        <p>{{ $t('pluginDisclosure.sandboxRequest.body') }}</p>
      </div>
      <p v-if="backendDrivesWeb" class="nv-disclosure-warning nv-disclosure-backend-web">
        {{ $t('pluginDisclosure.backendWeb') }}
      </p>
      <p v-if="backendUploadsFiles" class="nv-disclosure-warning nv-disclosure-backend-upload">
        {{ $t('pluginDisclosure.backendWebUpload') }}
      </p>

      <div v-if="comparison?.undeclared.length" class="nv-disclosure-undeclared" role="alert">
        <h5>{{ $t('pluginDisclosure.undeclaredHeading') }}</h5>
        <p class="nv-disclosure-undeclared-intro">{{ $t('pluginDisclosure.undeclaredIntro') }}</p>
        <ul>
          <li v-for="item in comparison.undeclared" :key="`${item.kind}:${item.key}`">{{ itemText('undeclared', item) }}</li>
        </ul>
      </div>

      <h5 class="nv-disclosure-heading">{{ $t(localSource ? 'pluginDisclosure.scanHeadingLocal' : 'pluginDisclosure.scanHeading') }}</h5>
      <ul v-if="scan" class="nv-disclosure-sentences">
        <li
          v-for="sentence in bodySentences"
          :key="sentence.key + JSON.stringify(sentence.params)"
          :class="{ 'nv-disclosure-notfound': sentence.key.startsWith('notFound.'), 'nv-disclosure-incomplete': sentence.key === 'coverage.incomplete' }"
        >
          {{ scanText(sentence) }}
        </li>
      </ul>
      <p v-else class="nv-disclosure-noscan">{{ $t(localSource ? 'pluginDisclosure.scan.noScanLocal' : 'pluginDisclosure.scan.noScan') }}</p>

      <details v-if="siteRows.length" class="nv-disclosure-sites">
        <summary>{{ $t('pluginDisclosure.sites.heading', { count: siteRows.length }) }}</summary>
        <ul>
          <li v-for="(row, index) in siteRows" :key="index">
            {{ $t(`pluginDisclosure.sites.kind.${row.kind}`, { key: row.key }) }}
            <code class="nv-disclosure-site-where">{{ row.where }}</code>
            <code v-if="row.excerpt !== null" class="nv-disclosure-site-excerpt">{{ row.excerpt }}</code>
            <span v-else class="nv-disclosure-site-hidden">{{ $t('pluginDisclosure.sites.hidden') }}</span>
          </li>
        </ul>
      </details>

      <details class="nv-disclosure-declared">
        <summary>{{ $t('pluginDisclosure.declaredHeading') }}</summary>
        <ul>
          <li v-for="(clause, index) in clauses" :key="index">{{ clause }}</li>
        </ul>
        <template v-if="comparison?.declaredNotSeen.length">
          <h6>{{ $t('pluginDisclosure.notSeenHeading') }}</h6>
          <ul class="nv-disclosure-notseen">
            <li v-for="item in comparison.declaredNotSeen" :key="`${item.kind}:${item.key}`">{{ itemText('notSeen', item) }}</li>
          </ul>
        </template>
      </details>

      <details v-if="disclosure.agentInstructions" open class="nv-disclosure-agent-instructions">
        <summary>{{ $t('pluginDisclosure.agentInstructions.heading') }}</summary>
        <p class="nv-disclosure-agent-instructions-intro">{{ $t('pluginDisclosure.agentInstructions.intro') }}</p>
        <pre class="nv-disclosure-agent-instructions-text">{{ revealInvisibleText(disclosure.agentInstructions) }}</pre>
      </details>

      <p class="nv-disclosure-limits">
        <template v-if="coverageSentence">
          {{ scanText(coverageSentence) }}
          {{ localSource ? $t('pluginDisclosure.scannedLocally') : verified ? $t('pluginDisclosure.signedByRegistry') : $t('pluginDisclosure.scannedByRegistry') }}
        </template>
        <template v-else>{{ $t(localSource ? 'pluginDisclosure.limitsWithoutScanLocal' : 'pluginDisclosure.limitsWithoutScan') }}</template>
      </p>
      <p v-if="hasViews !== false" class="nv-disclosure-view-network">
        {{ hasViews ? $t('pluginDisclosure.viewNetwork') : $t('pluginDisclosure.viewNetworkIfViews') }}
      </p>

      <template v-if="facts.length">
        <h5 class="nv-disclosure-heading">{{ $t('pluginDisclosure.registryHeading') }}</h5>
        <ul class="nv-disclosure-facts">
          <li v-for="fact in facts" :key="fact">{{ fact }}</li>
        </ul>
      </template>
    </template>
  </section>
</template>

<style scoped>
.nv-disclosure {
  display: flex;
  flex-direction: column;
  gap: var(--space-2);
  font-size: var(--font-xs);
}
.nv-disclosure ul {
  margin: 0;
  padding-left: 1.2em;
}
.nv-disclosure h5,
.nv-disclosure h6 {
  margin: var(--space-2) 0 0;
}
.nv-disclosure-undeclared {
  border-left: 3px solid var(--danger-fg);
  background: var(--danger-subtle);
  color: var(--danger-fg);
  padding: var(--space-2);
  border-radius: var(--radius-sm);
}
.nv-disclosure-undeclared h5 {
  margin: 0;
}
.nv-disclosure-warning {
  margin: 0;
  border-left: 3px solid var(--warning-fg);
  color: var(--warning-fg);
  padding: var(--space-2);
  border-radius: var(--radius-sm);
  font-weight: 600;
}
.nv-disclosure-warning h5,
.nv-disclosure-warning p {
  margin: 0;
}
.nv-disclosure-warning h5 + p {
  margin-top: 2px;
  font-weight: 400;
}
.nv-disclosure-undeclared-intro {
  margin: 2px 0 4px;
}
.nv-disclosure-notfound,
.nv-disclosure-notseen,
.nv-disclosure-facts,
.nv-disclosure-limits,
.nv-disclosure-view-network,
.nv-disclosure-noscan,
.nv-disclosure-none {
  color: var(--text-secondary);
}
.nv-disclosure-provenance {
  margin: 0;
  font-size: var(--font-2xs);
  color: var(--text-secondary);
}
.nv-disclosure-provenance--verified {
  color: var(--success-fg);
}
.nv-disclosure-incomplete {
  font-weight: 600;
}
.nv-disclosure-sites li {
  margin-top: 2px;
}
.nv-disclosure-site-where,
.nv-disclosure-site-excerpt {
  display: block;
  overflow-wrap: anywhere;
  font-size: var(--font-2xs);
}
.nv-disclosure-site-where,
.nv-disclosure-site-hidden {
  color: var(--text-secondary);
}
.nv-disclosure-agent-instructions-intro {
  margin: 2px 0 4px;
  color: var(--text-secondary);
}
.nv-disclosure-agent-instructions-text {
  margin: 0;
  max-height: 12em;
  overflow: auto;
  padding: var(--space-2);
  border-radius: var(--radius-sm);
  background: var(--bg-subtle);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font-size: var(--font-2xs);
}
.nv-disclosure-limits {
  margin: var(--space-2) 0 0;
  font-size: var(--font-2xs);
}
</style>
