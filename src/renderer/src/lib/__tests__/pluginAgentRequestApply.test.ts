import { readdirSync, readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { describe, expect, it, vi } from 'vitest'
import {
  applyApprovedRequest,
  AUTO_FAILURE_ERRORS,
  AUTO_FAILURE_REASONS,
  autoFailureReason,
  recoverApplyingRequests,
  recoveryResult,
  type InstalledPackage,
  type PluginRequestApplyDeps,
  type PluginRequestRecord, isAppliableKind, ROLLBACK_CONSENT_REQUIRED_TEXT } from '../pluginAgentRequestApply'

function record(kind: PluginRequestRecord['kind'], version: string | null, status = 'applying'): PluginRequestRecord {
  return {
    approval_id: `a-${kind}`,
    kind,
    status,
    target: { id: 'nerdtechnic.devmap', namespace: 'nerdtechnic', name: 'devmap', version, fromVersion: '0.2.0' },
  }
}

function deps(installed: InstalledPackage[]): PluginRequestApplyDeps & {
  finish: ReturnType<typeof vi.fn>
} {
  return {
    install: vi.fn(async () => undefined),
    installStaged: vi.fn(async () => undefined),
    rollback: vi.fn(async () => undefined),
    remove: vi.fn(async () => undefined),
    enable: vi.fn(async () => undefined),
    disable: vi.fn(async () => undefined),
    clearSecrets: vi.fn(async () => undefined),
    listInstalled: vi.fn(async () => installed),
    finish: vi.fn(async () => undefined),
  }
}

describe('recovery of requests a restart left applying', () => {
  it('completes a remove whose package is gone and an update or rollback at the target version', () => {
    expect(recoveryResult(record('plugin-remove', null), [])).toEqual({ status: 'completed', error: null })
    const at = [{ id: 'nerdtechnic.devmap', packageVersion: '0.3.0' }]
    expect(recoveryResult(record('plugin-update', '0.3.0'), at)).toEqual({ status: 'completed', error: null })
    expect(recoveryResult(record('plugin-rollback', '0.3.0'), at)).toEqual({ status: 'completed', error: null })
    expect(recoveryResult(record('plugin-install', '0.3.0'), at)).toEqual({ status: 'completed', error: null })
  })

  it('marks everything else failed with interrupted', () => {
    const at = [{ id: 'nerdtechnic.devmap', packageVersion: '0.2.0' }]
    expect(recoveryResult(record('plugin-remove', null), at)).toEqual({ status: 'failed', error: 'interrupted' })
    expect(recoveryResult(record('plugin-update', '0.3.0'), at)).toEqual({ status: 'failed', error: 'interrupted' })
    expect(recoveryResult(record('plugin-install', '0.3.0'), [])).toEqual({ status: 'failed', error: 'interrupted' })
  })

  it('finishes only the applying requests', async () => {
    const d = deps([{ id: 'nerdtechnic.devmap', packageVersion: '0.3.0' }])
    const settled = await recoverApplyingRequests(
      [record('plugin-update', '0.3.0'), record('plugin-install', '0.3.0', 'pending'), record('plugin-remove', null)],
      d,
    )
    expect(settled).toEqual([
      { approvalId: 'a-plugin-update', status: 'completed', error: null },
      { approvalId: 'a-plugin-remove', status: 'failed', error: 'interrupted' },
    ])
    expect(d.finish).toHaveBeenCalledTimes(2)
  })
})

describe('applyApprovedRequest', () => {
  it('runs the window flow for each kind and reports what the installed packages show', async () => {
    const updated = deps([{ id: 'nerdtechnic.devmap', packageVersion: '0.3.0' }])
    await expect(applyApprovedRequest(record('plugin-update', '0.3.0'), updated)).resolves.toEqual({ status: 'completed', error: null })
    expect(updated.install).toHaveBeenCalledWith('nerdtechnic', 'devmap', '0.3.0')
    expect(updated.finish).toHaveBeenCalledWith('a-plugin-update', { status: 'completed', error: null })

    const rolled = deps([{ id: 'nerdtechnic.devmap', packageVersion: '0.1.0', rollbackToVersion: '0.1.0' }])
    await applyApprovedRequest(record('plugin-rollback', '0.1.0'), rolled)
    expect(rolled.rollback).toHaveBeenCalledWith('nerdtechnic.devmap')

    const removed = deps([])
    await expect(applyApprovedRequest(record('plugin-remove', null), removed)).resolves.toEqual({ status: 'completed', error: null })
    expect(removed.remove).toHaveBeenCalledWith('nerdtechnic.devmap')
  })

  it('reports a cancelled trust dialog as not applied and a thrown error as its message', async () => {
    const cancelled = deps([{ id: 'nerdtechnic.devmap', packageVersion: '0.2.0' }])
    await expect(applyApprovedRequest(record('plugin-update', '0.3.0'), cancelled)).resolves.toEqual({
      status: 'failed', error: 'not-applied',
    })
    const thrown = deps([])
    thrown.install = vi.fn(async () => { throw new Error('signature check failed') })
    await expect(applyApprovedRequest(record('plugin-install', '0.3.0'), thrown)).resolves.toEqual({
      status: 'failed', error: 'signature check failed',
    })
    expect(thrown.finish).toHaveBeenCalledWith('a-plugin-install', { status: 'failed', error: 'signature check failed' })
  })
})

describe('a rollback only to the version the user approved', () => {
  it('does not roll back when the kept version is another one, and says why', async () => {
    const d = deps([{ id: 'nerdtechnic.devmap', packageVersion: '0.3.0', rollbackToVersion: '0.2.0' }])
    await expect(applyApprovedRequest(record('plugin-rollback', '0.1.0'), d)).resolves.toEqual({
      status: 'failed', error: 'the version kept for rollback is 0.2.0, not the approved 0.1.0',
    })
    expect(d.rollback).not.toHaveBeenCalled()
    expect(d.finish).toHaveBeenCalledWith('a-plugin-rollback', {
      status: 'failed', error: 'the version kept for rollback is 0.2.0, not the approved 0.1.0',
    })
  })

  it('tells the agent plainly when going back still needs the user\'s renewed consent (L4)', async () => {
    const d = deps([{ id: 'nerdtechnic.devmap', packageVersion: '0.3.0', rollbackToVersion: '0.2.0' }])
    d.rollback = vi.fn(async () => { throw new Error('ROLLBACK_CONSENT_REQUIRED [nerdtechnic.devmap]: going back to the file version 0.2.0 needs your consent again') })
    await expect(applyApprovedRequest(record('plugin-rollback', '0.2.0'), d)).resolves.toEqual({
      status: 'failed', error: ROLLBACK_CONSENT_REQUIRED_TEXT,
    })
    expect(ROLLBACK_CONSENT_REQUIRED_TEXT.startsWith('consent-required:')).toBe(true)
    expect(ROLLBACK_CONSENT_REQUIRED_TEXT).not.toContain('ROLLBACK_CONSENT_REQUIRED [')
  })

  it('does not roll back when no version is kept', async () => {
    const d = deps([{ id: 'nerdtechnic.devmap', packageVersion: '0.3.0' }])
    await expect(applyApprovedRequest(record('plugin-rollback', '0.2.0'), d)).resolves.toMatchObject({ status: 'failed' })
    expect(d.rollback).not.toHaveBeenCalled()
  })
})

describe('recovery leaves alone what another open window is applying', () => {
  it('skips the requests a live main window approved', async () => {
    const d = deps([])
    const settled = await recoverApplyingRequests(
      [record('plugin-install', '0.3.0'), record('plugin-remove', null)],
      d,
      new Set(['a-plugin-install']),
    )
    expect(settled).toEqual([{ approvalId: 'a-plugin-remove', status: 'completed', error: null }])
    expect(d.finish).toHaveBeenCalledTimes(1)
  })
})

describe('a plugin-enable request (B2-c option B)', () => {
  it('enables only when approved and applied, and checks the package really is enabled', async () => {
    const enabled = deps([{ id: 'nerdtechnic.devmap', packageVersion: '0.2.0', disabled: false }])
    await expect(applyApprovedRequest(record('plugin-enable', '0.2.0'), enabled)).resolves.toEqual({ status: 'completed', error: null })
    expect(enabled.enable).toHaveBeenCalledWith('nerdtechnic.devmap')
    const still = deps([{ id: 'nerdtechnic.devmap', packageVersion: '0.2.0', disabled: true }])
    await expect(applyApprovedRequest(record('plugin-enable', '0.2.0'), still)).resolves.toEqual({ status: 'failed', error: 'not-applied' })
  })

  it('recovers as completed only when the package is enabled', () => {
    expect(recoveryResult(record('plugin-enable', '0.2.0'), [{ id: 'nerdtechnic.devmap', disabled: false }])).toEqual({ status: 'completed', error: null })
    expect(recoveryResult(record('plugin-enable', '0.2.0'), [{ id: 'nerdtechnic.devmap', disabled: true }])).toEqual({ status: 'failed', error: 'interrupted' })
    expect(recoveryResult(record('plugin-enable', '0.2.0'), [])).toEqual({ status: 'failed', error: 'interrupted' })
  })
})

describe('a plugin-disable request (a bundled Navide plugin)', () => {
  const builtin = (status = 'applying'): PluginRequestRecord => ({
    approval_id: 'a-plugin-disable',
    kind: 'plugin-disable',
    status,
    target: { id: 'navide.git', namespace: 'navide', name: 'git', version: null, fromVersion: null },
  })

  it('turns it off with the Disabled switch and checks it really is off', async () => {
    const off = deps([{ id: 'navide.git', disabled: true }])
    await expect(applyApprovedRequest(builtin(), off)).resolves.toEqual({ status: 'completed', error: null })
    expect(off.disable).toHaveBeenCalledWith('navide.git')
    expect(off.enable).not.toHaveBeenCalled()
    expect(off.finish).toHaveBeenCalledWith('a-plugin-disable', { status: 'completed', error: null })
    const still = deps([{ id: 'navide.git', disabled: false }])
    await expect(applyApprovedRequest(builtin(), still)).resolves.toEqual({ status: 'failed', error: 'not-applied' })
  })

  it('is appliable and recovers as completed only when the plugin is off', () => {
    expect(isAppliableKind('plugin-disable')).toBe(true)
    expect(recoveryResult(builtin(), [{ id: 'navide.git', disabled: true }])).toEqual({ status: 'completed', error: null })
    expect(recoveryResult(builtin(), [{ id: 'navide.git', disabled: false }])).toEqual({ status: 'failed', error: 'interrupted' })
  })
})

describe('isAppliableKind', () => {
  it('names exactly the kinds applyApprovedRequest carries out', () => {
    expect(['plugin-install', 'plugin-update', 'plugin-rollback', 'plugin-remove', 'plugin-enable'].every(isAppliableKind)).toBe(true)
    // A kind added on the backend first must not be approvable before this side applies it.
    expect(isAppliableKind('skill')).toBe(false)
  })
})

describe('W1 (S2): an approved agent file request', () => {
  const fileRecord = (stagingId?: string): PluginRequestRecord => ({
    approval_id: 'a-file',
    kind: 'plugin-install-file',
    status: 'applying',
    target: {
      id: 'acme.todo', namespace: 'acme', name: 'todo', version: '1.0.0', fromVersion: null,
      ...(stagingId ? { stagingId, digest: 'ab'.repeat(32) } : {}),
    },
  })

  it('installs the staged copy through the window\'s consent flow, bound to the card\'s digest', async () => {
    const d = deps([{ id: 'acme.todo', packageVersion: '1.0.0' }])
    expect(isAppliableKind('plugin-install-file')).toBe(true)
    await expect(applyApprovedRequest(fileRecord('cd'.repeat(16)), d)).resolves.toEqual({ status: 'completed', error: null })
    expect(d.installStaged).toHaveBeenCalledWith('cd'.repeat(16), 'ab'.repeat(32))
    expect(d.install).not.toHaveBeenCalled()
  })

  it('fails a request with no staged copy, and one the user cancelled in the dialog', async () => {
    const none = deps([])
    expect(await applyApprovedRequest(fileRecord(), none)).toEqual({ status: 'failed', error: 'the request names no staged package' })
    expect(none.installStaged).not.toHaveBeenCalled()
    const cancelled = deps([])
    expect(await applyApprovedRequest(fileRecord('cd'.repeat(16)), cancelled)).toEqual({ status: 'failed', error: 'not-applied' })
  })
})

describe('plugin-clear-secrets', () => {
  it('deletes the secrets only when carried out after approval, and finishes completed', async () => {
    expect(isAppliableKind('plugin-clear-secrets')).toBe(true)
    const d = deps([{ id: 'nerdtechnic.devmap', packageVersion: '0.2.0' }])
    await expect(applyApprovedRequest(record('plugin-clear-secrets', '0.2.0'), d))
      .resolves.toEqual({ status: 'completed', error: null })
    expect(d.clearSecrets).toHaveBeenCalledWith('nerdtechnic.devmap')
    expect(d.finish).toHaveBeenCalledWith('a-plugin-clear-secrets', { status: 'completed', error: null })
  })

  it('reports a failed deletion, and reads a restart that left one applying as interrupted', async () => {
    const d = deps([])
    ;(d.clearSecrets as ReturnType<typeof vi.fn>).mockRejectedValueOnce(new Error('store unavailable'))
    await expect(applyApprovedRequest(record('plugin-clear-secrets', '0.2.0'), d))
      .resolves.toEqual({ status: 'failed', error: 'store unavailable' })
    expect(recoveryResult(record('plugin-clear-secrets', '0.2.0'), [{ id: 'nerdtechnic.devmap', packageVersion: '0.2.0' }]))
      .toEqual({ status: 'failed', error: 'interrupted' })
  })
})

describe('an auto request (approved by the user\'s own instruction or in a chat)', () => {
  it('removes with the data answer the agent gave, without the remove dialog', async () => {
    const d = { ...deps([]), removeAnswered: vi.fn(async () => undefined) }
    const auto = { ...record('plugin-remove', null), auto: true, target: { ...record('plugin-remove', null).target, deleteData: true } }
    const result = await applyApprovedRequest(auto, d)
    expect(d.removeAnswered).toHaveBeenCalledWith('nerdtechnic.devmap', true)
    expect(d.remove).not.toHaveBeenCalled()
    expect(result).toEqual({ status: 'completed', error: null })
  })

  it('installs and updates with no install dialog: the approved card was the consent', async () => {
    const d = { ...deps([{ id: 'nerdtechnic.devmap', packageVersion: '0.3.0' }]), installApproved: vi.fn(async () => null) }
    for (const kind of ['plugin-install', 'plugin-update'] as const) {
      const result = await applyApprovedRequest({ ...record(kind, '0.3.0'), auto: true }, d)
      expect(result).toEqual({ status: 'completed', error: null })
    }
    expect(d.installApproved).toHaveBeenCalledTimes(2)
    expect(d.installApproved).toHaveBeenCalledWith('nerdtechnic', 'devmap', '0.3.0', null, 'instruction')
    expect(d.install).not.toHaveBeenCalled()
  })

  it('installs an approved file from its staged copy with no dialog, bound to the card\'s digest', async () => {
    const d = { ...deps([{ id: 'nerdtechnic.devmap', packageVersion: '0.3.0' }]), installStagedApproved: vi.fn(async () => null) }
    const file = record('plugin-install-file', '0.3.0')
    const manifest = { plugin: { id: 'nerdtechnic.devmap', version: '0.3.0' } } as never
    await applyApprovedRequest({ ...file, auto: true, consent: 'card', card: { manifest }, target: { ...file.target, stagingId: 's-1', digest: 'abc' } }, d)
    expect(d.installStagedApproved).toHaveBeenCalledWith('s-1', 'abc', manifest, 'card')
    expect(d.installStaged).not.toHaveBeenCalled()
  })

  it('reports what the verified package discloses, and hands back the full list when a card listed less', async () => {
    const verified = { plugin: { id: 'nerdtechnic.devmap', version: '0.3.0' } } as never
    const done = { ...deps([{ id: 'nerdtechnic.devmap', packageVersion: '0.3.0' }]), installApproved: vi.fn(async () => verified) }
    await applyApprovedRequest({ ...record('plugin-install', '0.3.0'), auto: true }, done)
    expect(done.finish).toHaveBeenCalledWith('a-plugin-install', { status: 'completed', error: null, disclosure: verified })
    const widened = Object.assign(new Error('disclosure-changed'), { verified })
    const again = { ...deps([]), installApproved: vi.fn(async () => { throw widened }) }
    await applyApprovedRequest({ ...record('plugin-install', '0.3.0'), auto: true, consent: 'card' }, again)
    expect(again.finish).toHaveBeenCalledWith('a-plugin-install', { status: 'failed', error: 'disclosure-changed', disclosure: verified })
  })

  it('rolls an approved agent request back with no dialog, reporting what it went back to', async () => {
    const verified = { plugin: { id: 'nerdtechnic.devmap', version: '0.1.0' } } as never
    const d = {
      ...deps([]),
      listInstalled: vi.fn()
        .mockResolvedValueOnce([{ id: 'nerdtechnic.devmap', packageVersion: '0.2.0', rollbackToVersion: '0.1.0' }])
        .mockResolvedValue([{ id: 'nerdtechnic.devmap', packageVersion: '0.1.0' }]),
      rollbackApproved: vi.fn(async () => verified),
    }
    await applyApprovedRequest({ ...record('plugin-rollback', '0.1.0'), auto: true, consent: 'card' }, d)
    expect(d.rollbackApproved).toHaveBeenCalledWith('nerdtechnic.devmap', null, 'card')
    expect(d.rollback).not.toHaveBeenCalled()
    expect(d.finish).toHaveBeenCalledWith('a-plugin-rollback', { status: 'completed', error: null, disclosure: verified })
  })

  it('finishes failed with the reason when the package does not verify', async () => {
    const d = { ...deps([]), installApproved: vi.fn(async () => { throw new Error("Error invoking remote method 'plugins:prepareInstall': PluginVerifyError: bad") }) }
    const result = await applyApprovedRequest({ ...record('plugin-install', '0.3.0'), auto: true }, d)
    expect(result.status).toBe('failed')
    expect(autoFailureReason(result.error ?? '')).toBe('signature')
  })

  it('asks as before when the request was approved in this window', async () => {
    const d = { ...deps([]), removeAnswered: vi.fn(async () => undefined) }
    const approvedHere = { ...record('plugin-remove', null), target: { ...record('plugin-remove', null).target, deleteData: false } }
    await applyApprovedRequest(approvedHere, d)
    expect(d.remove).toHaveBeenCalledWith('nerdtechnic.devmap')
    expect(d.removeAnswered).not.toHaveBeenCalled()
  })
})

describe('the notice after an auto request', () => {
  const LOCALES = fileURLToPath(new URL('../../i18n/locales', import.meta.url))
  const source = readFileSync(fileURLToPath(new URL('../pluginAgentRequestApply.ts', import.meta.url)), 'utf8')

  /** Every error this path finishes a request with, and one of each shape a
   *  thrown error can take. */
  const ERRORS: Array<[string, string]> = [
    ['not-applied', 'cancelled'],
    ['interrupted', 'interrupted'],
    ['the request names no staged package', 'incomplete'],
    ['the request names no version', 'incomplete'],
    [ROLLBACK_CONSENT_REQUIRED_TEXT, 'consent-required'],
    ['the version kept for rollback is none, not the approved 1.0.0', 'version-gone'],
    ['download failed: HTTP 503', 'download-failed'],
    ['TypeError: fetch failed', 'download-failed'],
    ['PLUGIN_SIGNATURE_INVALID', 'unknown'],
    ["Error invoking remote method 'plugins:prepareInstall': PluginVerifyError: package digest x", 'signature'],
    ['RegistryTrustError: REGISTRY_SIGNATURE_INVALID', 'signature'],
    ['the file is not the one the request showed', 'signature'],
    // A revoked file is only warned of on the card: no request finishes with it.
    ['signature-revoked', 'unknown'],
    ['disclosure-changed', 'disclosure-changed'],
    ['disclosure-unconfirmed', 'disclosure-unconfirmed'],
  ]

  it.each(ERRORS)('reads %j as %s', (error, reason) => {
    expect(autoFailureReason(error)).toBe(reason)
  })

  it('maps every error literal the file finishes with', () => {
    const literals = [...source.matchAll(/(?:failure = |error: )'([^']+)'/g)].map((m) => m[1])
    expect(literals.length).toBeGreaterThan(0)
    for (const error of literals) expect(autoFailureReason(error), error).not.toBe('unknown')
  })

  it('has every reason and every kind worded in each locale, with no internal code', () => {
    const kinds = [...new Set([...source.matchAll(/'plugin-([a-z-]+)'/g)].map((m) => m[1]))]
    for (const file of readdirSync(LOCALES).filter((f) => f.endsWith('.json'))) {
      const auto = JSON.parse(readFileSync(`${LOCALES}/${file}`, 'utf8'))['plugin-request'].auto
      for (const reason of AUTO_FAILURE_REASONS) {
        expect(auto.reason[reason], `${file} ${reason}`).toBeTruthy()
        for (const code of [...Object.keys(AUTO_FAILURE_ERRORS), ...AUTO_FAILURE_REASONS].filter((c) => c.includes('-'))) {
          expect(auto.reason[reason], `${file} ${reason}`).not.toContain(code)
        }
      }
      for (const kind of kinds) {
        expect(auto.done[kind], `${file} done.${kind}`).toContain('{plugin}')
        expect(auto.failed[kind], `${file} failed.${kind}`).toContain('{reason}')
      }
    }
  })
})
