import { formatList } from '@navide/plugin-ui/foundation'
import type { ManifestDisclosure } from '../../../shared/pluginDisclosure'

type Translate = (key: string, values?: Record<string, unknown>) => string

/** A list in the reader's language. en-US, zh-TW and ja-JP keep their
 *  established "a, b" / "a、b" joins; every other locale uses Intl.ListFormat. */
export function disclosureList(locale: string, values: unknown): string {
  const items = Array.isArray(values) ? values.map(String) : []
  if (locale === 'en-US') return items.join(', ')
  if (locale === 'zh-TW' || locale === 'ja-JP') return items.join('、')
  return formatList(items, locale)
}

/** A declared host that names one machine, whose every service and port the
 *  backend can reach: `localhost` or an IPv4 address. */
export function isWholeMachineHost(host: string): boolean {
  return host === 'localhost' || /^\d+\.\d+\.\d+\.\d+$/.test(host)
}

/** `agents.turnEnded` → `turnEnded`: the namespace is the clause's own word. */
const eventName = (event: string): string => event.replace(/^agents\./, '')

/** The summary clauses of a disclosure (contract 3.2), each worded from its
 *  i18n template, never from text the publisher wrote. */
export function disclosureClauses(t: Translate, locale: string, disclosure: ManifestDisclosure): string[] {
  return disclosure.summary.clauses.flatMap((clause): string | string[] => {
    const p = clause.params as Record<string, unknown>
    if (clause.key === 'files') return t(`pluginDisclosure.summary.files.${String(p.access)}`)
    if (clause.key === 'shell') {
      return t(`pluginDisclosure.summary.shell.${String(p.mode)}`, { executables: disclosureList(locale, p.executables) })
    }
    if (clause.key === 'agentTools') return t('pluginDisclosure.summary.agentTools', p)
    if (clause.key === 'network' || clause.key === 'networkBackend') {
      const text = t(`pluginDisclosure.summary.${clause.key}`, { hosts: disclosureList(locale, p.hosts) })
      if (clause.key === 'network') return text
      // Every port of a local machine or an address is reachable: say so (C2).
      const local = (Array.isArray(p.hosts) ? p.hosts.map(String) : []).filter(isWholeMachineHost)
      return local.length === 0 ? text : [text, t('pluginDisclosure.summary.networkBackendAllPorts', { hosts: disclosureList(locale, local) })]
    }
    if (clause.key === 'agentEvents') {
      return t('pluginDisclosure.summary.agentEvents', { events: disclosureList(locale, (p.events as string[]).map(eventName)) })
    }
    if (clause.key === 'channelAdapters') {
      return t('pluginDisclosure.summary.channelAdapters', {
        platforms: disclosureList(locale, p.platforms),
        hosts: disclosureList(locale, p.hosts),
      })
    }
    if (clause.key === 'pluginCalls') return t('pluginDisclosure.summary.pluginCalls', { plugins: disclosureList(locale, p.plugins) })
    if (clause.key === 'api' || clause.key === 'pipelineNodes') return t(`pluginDisclosure.summary.${clause.key}`, { count: p.count })
    return t(`pluginDisclosure.summary.${clause.key}`)
  })
}

/** The one-line plain summary every card opens with (D1, D5). */
export function disclosureSummaryLine(t: Translate, locale: string, disclosure: ManifestDisclosure): string {
  return disclosureClauses(t, locale, disclosure).join(/^(zh|ja)(-|$)/i.test(locale) ? '；' : '; ')
}
