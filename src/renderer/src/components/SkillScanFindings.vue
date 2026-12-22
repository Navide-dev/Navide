<script setup lang="ts">
/**
 * What the static scan found in one skill, shown the same way for an installed
 * skill (Skills page) and one waiting to be installed (approval dialog). It
 * only informs: nothing here blocks, disables or deletes the skill.
 */
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import type { useBackend } from '../composables/useBackend'
import type { SkillScan, SkillScanFinding } from '../lib/skillScan'

const props = defineProps<{
  backend: Pick<ReturnType<typeof useBackend>, 'send'>
  scan: SkillScan
  /** Whose files to read: `{ real_path }` or `{ approval_id }`. */
  target: Record<string, string>
}>()
const { t } = useI18n()

interface FileView { text: string; binary: boolean; truncated: boolean }
const openPath = ref('')
const file = ref<FileView | null>(null)
const error = ref('')
let request = 0

/** One line for all of them, with the names on request: none can be opened. */
const compiled = computed(() => props.scan.findings.filter((f) => f.rule === 'compiled-files'))
const showCompiled = ref(false)
const high = computed(() => props.scan.findings.filter((f) => f.level === 'high'))
const notice = computed(() => props.scan.findings.filter((f) => f.level !== 'high' && f.rule !== 'compiled-files'))
const groups = computed(() => [
  { level: 'high', findings: high.value },
  { level: 'notice', findings: notice.value },
].filter((g) => g.findings.length || (g.level === 'notice' && compiled.value.length)))

function close(): void {
  request++
  openPath.value = ''
  file.value = null
  error.value = ''
  showCompiled.value = false
}
watch(() => [props.scan.digest, JSON.stringify(props.target)], close)

function key(f: SkillScanFinding): string {
  return `${f.rule}:${f.path}:${f.line}`
}

async function toggle(f: SkillScanFinding): Promise<void> {
  if (openPath.value === key(f)) {
    close()
    return
  }
  close()
  const mine = request
  openPath.value = key(f)
  try {
    const res = await props.backend.send<FileView>('skills.scan.file', { ...props.target, path: f.path })
    if (mine !== request) return
    if (res.ok && res.payload) file.value = res.payload
    else error.value = res.error?.message ?? t('skill-scan.failed')
  } catch (err) {
    if (mine === request) error.value = err instanceof Error ? err.message : String(err)
  }
}
</script>

<template>
  <div class="sf" data-testid="skill-scan-findings">
    <p v-if="!scan.findings.length" class="sf-note" data-testid="skill-scan-none">{{ t('skill-scan.none') }}</p>
    <template v-for="g in groups" :key="g.level">
      <div class="sf-level" :class="g.level">{{ t(`skill-scan.${g.level}`) }}</div>
      <ul class="sf-list">
        <li v-for="f in g.findings" :key="key(f)" :data-rule="f.rule">
          <strong>{{ t(`skill-scan.rule.${f.rule}`) }}</strong>
          <span class="sf-where">{{ f.line ? `${f.path}:${f.line}` : f.path }}</span>
          <code v-if="f.line && f.excerpt" class="sf-excerpt">{{ f.excerpt }}</code>
          <button v-if="f.line" type="button" class="sf-toggle" @click="toggle(f)">
            {{ openPath === key(f) ? t('skill-scan.hide') : t('skill-scan.view') }}
          </button>
          <template v-if="openPath === key(f)">
            <p v-if="error" class="sf-error" role="alert">{{ error }}</p>
            <p v-else-if="file?.binary" class="sf-note">{{ t('skill-scan.binary') }}</p>
            <template v-else-if="file">
              <pre class="sf-file">{{ file.text }}</pre>
              <p v-if="file.truncated" class="sf-note">{{ t('skill-scan.truncated') }}</p>
            </template>
          </template>
        </li>
        <li v-if="g.level === 'notice' && compiled.length" data-rule="compiled-files">
          <strong>{{ t('skill-scan.rule.compiled-files', { count: compiled.length }) }}</strong>
          <span>{{ t('skill-scan.compiled-note') }}</span>
          <button type="button" class="sf-toggle" @click="showCompiled = !showCompiled">
            {{ showCompiled ? t('skill-scan.hide') : t('skill-scan.view') }}
          </button>
          <template v-if="showCompiled">
            <span v-for="f in compiled" :key="f.path" class="sf-where">{{ f.path }}</span>
          </template>
        </li>
      </ul>
    </template>
    <p v-if="scan.partial" class="sf-note" data-testid="skill-scan-partial">{{ t('skill-scan.partial') }}</p>
  </div>
</template>

<style scoped>
.sf { display: flex; flex-direction: column; gap: 6px; }
.sf-note { margin: 0; font-size: var(--font-xs); color: var(--text-secondary); line-height: 1.5; }
.sf-level { font-size: var(--font-2xs); font-weight: 700; color: var(--attention-fg); }
.sf-level.high { color: var(--danger-fg); }
.sf-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 10px; }
.sf-list li { display: flex; flex-direction: column; align-items: flex-start; gap: 3px; min-width: 0; font-size: var(--font-xs); }
.sf-list strong { color: var(--text-bright); font-weight: 600; line-height: 1.4; }
.sf-where { font-family: var(--font-mono, monospace); font-size: var(--font-2xs); color: var(--text-secondary); overflow-wrap: anywhere; }
.sf-excerpt { display: block; max-width: 100%; box-sizing: border-box; padding: 4px 8px; border-radius: var(--radius-control); background: var(--bg-muted); font-size: var(--font-2xs); overflow-wrap: anywhere; white-space: pre-wrap; }
.sf-toggle { border: none; background: none; padding: 0; color: var(--accent-bright); cursor: pointer; font-size: var(--font-2xs); }
.sf-file { width: 100%; box-sizing: border-box; margin: 4px 0 0; padding: 8px 10px; max-height: 240px; overflow: auto; border-radius: var(--radius-control); background: var(--bg-muted); color: var(--text-primary); font-size: var(--font-2xs); line-height: var(--lh-base); white-space: pre-wrap; overflow-wrap: anywhere; }
.sf-error { margin: 0; color: var(--danger-fg); font-size: var(--font-2xs); }
</style>
