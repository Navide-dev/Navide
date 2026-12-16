// "Reclaim now" ends several idle panes at once, so the user's press asks first
// and names how many will close.
import { describe, expect, it } from 'vitest'
import { i18n } from '@navide/plugin-ui/foundation'
import { reclaimNowConfirmDialog } from '../reclaimNowConfirm'

const t = i18n.global.t

describe('reclaimNowConfirmDialog', () => {
  it('names how many idle panes will close, with OK and Cancel', () => {
    i18n.global.locale.value = 'en-US'
    const d = reclaimNowConfirmDialog(t, 3)
    expect(d).toEqual({ title: 'Reclaim now', message: 'Close 3 idle panes now?', confirmText: 'OK', cancelText: 'Cancel' })
    expect(reclaimNowConfirmDialog(t, 1).message).toBe('Close 1 idle pane now?')
  })

  it('uses the phone wording in Traditional Chinese', () => {
    i18n.global.locale.value = 'zh-TW'
    const d = reclaimNowConfirmDialog(t, 3)
    expect(d).toEqual({ title: '立即回收', message: '現在關閉 3 個閒置的分格？', confirmText: '確定', cancelText: '取消' })
    i18n.global.locale.value = 'en-US'
  })
})
