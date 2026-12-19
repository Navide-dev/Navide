// The low disk space notice in the main window (plan windows_79d712, feat-disk).
import { describe, expect, it } from 'vitest'
import { i18n } from '@navide/plugin-ui/foundation'

import { diskLowKey, diskLowNotice, diskRecoveredNotice } from '../diskLowNotice'

const GB = 1024 ** 3
const LOCALES = ['zh-TW', 'en-US', 'ja-JP', 'zh-CN', 'ko-KR', 'es-ES', 'fr-FR', 'de-DE', 'pt-BR', 'ru-RU', 'vi-VN'] as const

describe('diskLowNotice', () => {
  it('says which disk, how much is left and which temp folders grew', () => {
    i18n.global.locale.value = 'en-US'
    const notice = diskLowNotice({
      path: '/Users/me/work', free_bytes: 3 * GB, total_bytes: 500 * GB, threshold_bytes: 10 * GB,
      folders: [{ name: 'cache', path: '/t/cache', grew: 2 * GB }, { name: 'npm', grew: 300 * 1024 ** 2 }],
    })
    expect(notice).not.toBeNull()
    expect(notice!.key).toBe('disk-low:/Users/me/work')
    expect(notice!.title).toBe(i18n.global.t('resource.disk-low-title'))
    expect(notice!.message).toContain('/Users/me/work')
    expect(notice!.message).toContain('3.0 GB')
    expect(notice!.message).toContain('500.0 GB')
    expect(notice!.message).toContain('• cache +2.0 GB\n• npm +300 MB')
  })

  it('names its i18n key to the error ledger, so the chat is not told it as an unclear error', () => {
    expect(diskLowNotice({ path: '/w', free_bytes: GB })!.report).toEqual({ key: 'resource.disk-low-title' })
  })

  it('leaves the folder list out when there is none', () => {
    const notice = diskLowNotice({ path: 'C:\\Users\\me\\AppData\\Local\\Temp', free_bytes: GB, total_bytes: 2 * GB, folders: [] })
    expect(notice!.message).not.toContain('•')
  })

  it('ignores anything that is not a notice', () => {
    expect(diskLowNotice(null)).toBeNull()
    expect(diskLowNotice({ path: '/w' })).toBeNull()
    expect(diskLowNotice({ free_bytes: 1 })).toBeNull()
  })

  it('turns into a short "back" notice under the same key once the disk has room again', () => {
    i18n.global.locale.value = 'en-US'
    const back = diskRecoveredNotice({ path: '/Users/me/work', free_bytes: 128 * GB, total_bytes: 500 * GB })
    expect(back!.key).toBe(diskLowNotice({ path: '/Users/me/work', free_bytes: GB })!.key)
    expect(back!.title).toBe(i18n.global.t('resource.disk-recovered-title'))
    expect(back!.message).toContain('/Users/me/work')
    expect(back!.message).toContain('128.0 GB')
    expect(diskRecoveredNotice({ path: '/w' })).toBeNull()
    expect(diskRecoveredNotice(null)).toBeNull()
  })

  it('keys a withdrawn notice by its path', () => {
    expect(diskLowKey({ path: '/w' })).toBe('disk-low:/w')
    expect(diskLowKey({ path: '' })).toBeNull()
    expect(diskLowKey(undefined)).toBeNull()
  })

  it.each(LOCALES)('has every string in %s', (locale) => {
    for (const key of ['resource.disk-low-title', 'resource.disk-low-body', 'resource.disk-low-growth', 'resource.disk-low-settings', 'resource.disk-recovered-title', 'resource.disk-recovered-body']) {
      expect(i18n.global.t(key, { path: 'P', free: 'F', total: 'T', folders: 'L' }, { locale })).not.toBe(key)
    }
  })
})
