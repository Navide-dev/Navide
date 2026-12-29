import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createNotifySoundStandIn, outputAlsoRecords, type NotifySoundDeps } from './notify-sound'

const device = (over: Record<string, unknown>) => ({ coreaudio_device_output: 2, ...over })
const profile = (...items: unknown[]) => JSON.stringify({ SPAudioDataType: [{ _items: items }] })
const DEFAULT_OUTPUT = { coreaudio_default_audio_output_device: 'spaudio_yes' }
const DUPLEX = profile(device({ ...DEFAULT_OUTPUT, coreaudio_device_input: 2 }))
const LAPTOP = profile(
  device({ coreaudio_device_input: 1, coreaudio_default_audio_input_device: 'spaudio_yes' }),
  device(DEFAULT_OUTPUT),
)

function setup(over: Partial<NotifySoundDeps> = {}) {
  const deps = {
    mac: () => true,
    microphone: vi.fn(() => 'not-determined'),
    readDevices: vi.fn(async () => DUPLEX),
    beep: vi.fn(),
    ...over,
  }
  return { deps, playInstead: createNotifySoundStandIn(deps) }
}

beforeEach(() => void vi.useFakeTimers())
afterEach(() => void vi.useRealTimers())

describe('outputAlsoRecords', () => {
  it('looks at the default output device only', () => {
    expect(outputAlsoRecords(DUPLEX)).toBe(true)
    expect(outputAlsoRecords(LAPTOP)).toBe(false)
  })

  it.each(['', 'not json', 'null', '{}', '{"SPAudioDataType":{}}', '{"SPAudioDataType":[null,{"_items":[null]}]}'])(
    'is false for an answer it cannot read: %j', (text) => {
      expect(outputAlsoRecords(text)).toBe(false)
    })
})

describe('the sound played instead of the chime', () => {
  it('is the system alert when macOS would ask for the microphone', async () => {
    const { deps, playInstead } = setup()
    expect(await playInstead('done')).toBe(true)
    expect(deps.beep).toHaveBeenCalledTimes(1)
    await vi.runAllTimersAsync()
    expect(deps.beep).toHaveBeenCalledTimes(1)
  })

  it('sounds twice when a pane waits for the user', async () => {
    const { deps, playInstead } = setup()
    expect(await playInstead('attention')).toBe(true)
    await vi.runAllTimersAsync()
    expect(deps.beep).toHaveBeenCalledTimes(2)
  })

  it.each(['granted', 'denied', 'restricted'])('is none once the microphone was decided: %s', async (status) => {
    const { deps, playInstead } = setup({ microphone: () => status })
    expect(await playInstead('done')).toBe(false)
    expect(deps.readDevices).not.toHaveBeenCalled()
    expect(deps.beep).not.toHaveBeenCalled()
  })

  it('is none when the output device has no input', async () => {
    const { deps, playInstead } = setup({ readDevices: async () => LAPTOP })
    expect(await playInstead('done')).toBe(false)
    expect(deps.beep).not.toHaveBeenCalled()
  })

  it('is none off macOS, and nothing is looked up there', async () => {
    const { deps, playInstead } = setup({ mac: () => false })
    expect(await playInstead('done')).toBe(false)
    expect(deps.microphone).not.toHaveBeenCalled()
    expect(deps.readDevices).not.toHaveBeenCalled()
  })

  it.each([
    ['rejects', () => Promise.reject(new Error('ENOENT'))],
    ['throws', () => { throw new Error('spawn') }],
  ])('is none when the lookup %s', async (_how, readDevices) => {
    const { deps, playInstead } = setup({ readDevices })
    expect(await playInstead('done')).toBe(false)
    expect(deps.beep).not.toHaveBeenCalled()
  })

  it('is none when the microphone status cannot be read', async () => {
    const { playInstead } = setup({ microphone: () => { throw new Error('tcc') } })
    expect(await playInstead('done')).toBe(false)
  })

  it('is none, after 2 seconds, when the lookup never answers', async () => {
    const { deps, playInstead } = setup({ readDevices: () => new Promise<string>(() => {}) })
    const answered = vi.fn()
    void playInstead('done').then(answered)
    await vi.advanceTimersByTimeAsync(1_999)
    expect(answered).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(1)
    expect(answered).toHaveBeenCalledWith(false)
    expect(deps.beep).not.toHaveBeenCalled()
  })

  it('looks the devices up once for sounds close together, and again after 30 seconds', async () => {
    const readDevices = vi.fn(async () => DUPLEX)
    const { playInstead } = setup({ readDevices })
    await Promise.all([playInstead('done'), playInstead('done')])
    await playInstead('done')
    expect(readDevices).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(30_001)
    readDevices.mockResolvedValue(LAPTOP)
    expect(await playInstead('done')).toBe(false)
    expect(readDevices).toHaveBeenCalledTimes(2)
  })
})
