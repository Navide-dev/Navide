import { existsSync } from 'node:fs'
import { loadPluginDir } from './installedPlugins'
import type { FrontendPluginManager, BundledMiniIdeSource } from './frontendPluginManager'
import { bundledMiniIdeDir, officialPluginArtifactPackageDir } from './frontendPluginManager'
import { UNIVERSAL_PLUGIN_TARGET } from './pluginTarget'

export const MINI_IDE_CONTRIBUTION = 'navide.mini-ide.window'

export function bundledMiniIdeV2Dir(source: BundledMiniIdeSource): string {
  return officialPluginArtifactPackageDir(source, 'navide.mini-ide', UNIVERSAL_PLUGIN_TARGET)
}

/** The old artifact is a recovery implementation of an installed IDE, never
 * a substitute for installation. Removal/opt-out is checked by the caller. */
export function activateInstalledMiniIdeRecovery(
  manager: FrontendPluginManager,
  source: BundledMiniIdeSource,
): { registered: boolean; reason?: string } {
  const selected = manager.getDescriptor('navide.mini-ide')
  const installed = manager.listInstalledPackages().some(item => item.id === 'navide.mini-ide')
  if (!selected || !installed) return { registered: false, reason: 'IDE plugin is not installed' }
  const legacy = loadPluginDir(bundledMiniIdeDir(source))
  if (!legacy.descriptor || legacy.descriptor.id !== 'navide.mini-ide' ||
    !existsSync(legacy.descriptor.entryFile)) {
    return { registered: false, reason: 'installed IDE recovery artifact is unavailable' }
  }
  manager.replaceBuiltinForRecovery(legacy.descriptor)
  return { registered: true }
}

/** What G4 counts before the legacy copy can go: each entry into the old
 * recovery path and each time the old copy is actually opened. One line per
 * use with a running per-session count, so main.log can be grepped for
 * `[mini-ide-legacy]` across launches and platforms. */
export type MiniIdeLegacyUse = 'recovery-entry' | 'legacy-copy-opened'

export function createMiniIdeLegacyUseLog(log: (line: string) => void): (
  use: MiniIdeLegacyUse,
  detail: string,
) => void {
  const counts: Record<MiniIdeLegacyUse, number> = { 'recovery-entry': 0, 'legacy-copy-opened': 0 }
  return (use, detail) => {
    counts[use] += 1
    log(`[mini-ide-legacy] ${use} #${counts[use]} this session: ${detail}`)
  }
}
