// Every error toast a window shows is also an error diagnostic, so it reaches
// the on-disk error ledger and, from there, the user's chat (backend:
// diagnostics.record, code "toast.error").
import { setErrorToastListener } from '@navide/plugin-ui/foundation'
import { recordDiagnostic } from './uiDiagnostics'

export const TOAST_ERROR_CODE = 'toast.error'

export function reportErrorToasts(): void {
  setErrorToastListener((message, title) => {
    recordDiagnostic({ level: 'error', code: TOAST_ERROR_CODE, message: title ? `${title}: ${message}` : message })
  })
}
