// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import { flushPromises, mount } from '@vue/test-utils'
import { announceCloudSignIn, useCloudSignInFollow } from '../useCloudSignInFollow'

const state = (signed: boolean) => ({
  registry: 'r', signedIn: { account: signed, publisher: false }, namespace: null,
  tokenExpiresAt: { account: null, publisher: null }, keyFingerprint: null, keyRegistered: false,
  keyConflictFingerprint: null, cloudMemberId: signed ? 'm_1' : null, reauthRequired: false, publishAutoRenew: false,
})

function host(onState: (s: unknown) => void) {
  return mount(defineComponent({ setup() { useCloudSignInFollow(onState as never, 5); return () => h('div') } }))
}

describe('useCloudSignInFollow', () => {
  afterEach(() => {
    delete (window as unknown as Record<string, unknown>).agentTeam
  })

  it('re-syncs after a sign-in until the developer account follows Navide Cloud, then stops', async () => {
    const sync = vi.fn().mockResolvedValueOnce(state(false)).mockResolvedValueOnce(state(false)).mockResolvedValue(state(true))
    ;(window as unknown as Record<string, unknown>).agentTeam = { developer: { syncCloudAccount: sync } }
    const seen: unknown[] = []
    const wrapper = host((s) => seen.push(s))
    announceCloudSignIn()
    await vi.waitFor(() => expect(sync).toHaveBeenCalledTimes(3))
    await new Promise((resolve) => setTimeout(resolve, 30))
    expect(sync).toHaveBeenCalledTimes(3)
    expect(seen.at(-1)).toMatchObject({ signedIn: { account: true } })
    wrapper.unmount()
  })

  it('does nothing without an announcement, and nothing after the page went', async () => {
    const sync = vi.fn().mockResolvedValue(state(false))
    ;(window as unknown as Record<string, unknown>).agentTeam = { developer: { syncCloudAccount: sync } }
    const wrapper = host(() => undefined)
    await flushPromises()
    expect(sync).not.toHaveBeenCalled()
    wrapper.unmount()
    announceCloudSignIn()
    await flushPromises()
    expect(sync).not.toHaveBeenCalled()
  })
})
