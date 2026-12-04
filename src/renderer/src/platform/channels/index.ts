/**
 * One file per chat platform; this assembler is the canonical list. Adding a
 * platform: copy `_template.ts` to `<id>.ts`, then register it here (one line,
 * in display order). The backend registry (channels/registry.py) owns the same
 * id set; the registry test cross-checks it.
 */

import { shallowRef } from 'vue'
import type { ChannelField, ChannelPlatformSpec } from './types'
import { SPEC as telegram } from './telegram'
import { SPEC as discord } from './discord'
import { SPEC as slack } from './slack'
import { SPEC as feishu } from './feishu'
import { SPEC as dingtalk } from './dingtalk'
import { SPEC as matrix } from './matrix'
import { SPEC as mattermost } from './mattermost'
import { SPEC as imessage } from './imessage'

export type { ChannelField, ChannelLinkTarget, ChannelPlatformSpec } from './types'

// Display order (Settings, pickers) — deliberate, not alphabetical.
const ORDERED = [telegram, discord, slack, feishu, dingtalk, matrix, mattermost, imessage] as const

export type ChannelPlatform = (typeof ORDERED)[number]['id']

/** A registered spec: `id` narrowed to the known platform union. */
export type RegisteredChannelPlatform = ChannelPlatformSpec & { id: ChannelPlatform }

export const CHANNEL_PLATFORM_SPECS: readonly RegisteredChannelPlatform[] = ORDERED
export const CHANNEL_PLATFORM_IDS: readonly ChannelPlatform[] = ORDERED.map((s) => s.id)

const BY_ID = new Map<string, RegisteredChannelPlatform>(ORDERED.map((s) => [s.id, s]))

/** A chat platform a Navide plugin provides (0.2.53, `backend.channelAdapters`),
 *  as the backend lists it under `plugin`. Its id is `ext.<pluginId>.<adapterId>`. */
export interface PluginChannelDescriptor {
  plugin_id: string
  plugin_version: string
  adapter_id: string
  display_name: string
  fields: { key: string; label: string; secret: boolean; optional?: boolean }[]
  /** Hosts the bot's credential is sent to; absent from an older backend. */
  hosts?: string[]
}

/** A plugin platform's spec: built from its descriptor, labels in its own words. */
export type PluginChannelPlatform = RegisteredChannelPlatform & {
  plugin: { pluginId: string; displayName: string; labels: Readonly<Record<string, string>>; hosts: readonly string[] }
}

export const PLUGIN_CHANNEL_PREFIX = 'ext.'

const pluginSpecs = shallowRef<ReadonlyMap<string, PluginChannelPlatform>>(new Map())

/** Replace the plugin platforms from the backend's list (useChannels). */
export function setPluginChannelPlatforms(entries: readonly { platform: string; plugin?: PluginChannelDescriptor | null }[]): void {
  const next = new Map<string, PluginChannelPlatform>()
  for (const { platform, plugin } of entries) {
    if (!platform.startsWith(PLUGIN_CHANNEL_PREFIX) || !plugin) continue
    next.set(platform, {
      id: platform as ChannelPlatform,
      badge: plugin.display_name.slice(0, 2).toUpperCase(),
      fields: plugin.fields.map((f) => ({ key: f.key, secret: f.secret, ...(f.optional ? { optional: true } : {}) })),
      link: {
        targets: [{ target: 'direct', label: 'channels.link.get-code' }],
        codeCommand: 'link',
        sendCodeKey: () => 'channels.link.send-code',
        waitingKey: 'channels.link.waiting',
      },
      plugin: {
        pluginId: plugin.plugin_id,
        displayName: plugin.display_name,
        labels: Object.fromEntries(plugin.fields.map((f) => [f.key, f.label])),
        hosts: plugin.hosts ?? [],
      },
    })
  }
  pluginSpecs.value = next
}

/** The plugin platforms the backend lists now, in its order. */
export function pluginChannelPlatforms(): PluginChannelPlatform[] {
  return [...pluginSpecs.value.values()]
}

/** The spec for a platform id; undefined for an id this build does not know. */
export function channelPlatform(id: string): RegisteredChannelPlatform | undefined {
  return BY_ID.get(id) ?? pluginSpecs.value.get(id)
}

type Translate = (key: string) => string

/** A platform's display name: the translation for a built-in one, the
 *  plugin's own name for a plugin one (the id itself once it is gone). */
export function channelPlatformLabel(t: Translate, platform: string): string {
  if (platform.startsWith(PLUGIN_CHANNEL_PREFIX)) return pluginSpecs.value.get(platform)?.plugin.displayName ?? platform
  return t(`channels.platform.${platform}`)
}

/** A credential field's label: translated for a built-in platform, the
 *  plugin's own label for a plugin one. */
export function channelFieldLabel(t: Translate, platform: string, key: string): string {
  const spec = pluginSpecs.value.get(platform)
  return spec ? spec.plugin.labels[key] ?? key : t(`channels.field.${key}`)
}

/** The credential field whose `clipboardPattern` `text` matches; null when none does. */
export function clipboardTokenField(fields: readonly ChannelField[], text: string): string | null {
  const value = text.trim()
  return fields.find((f) => f.clipboardPattern?.test(value))?.key ?? null
}
