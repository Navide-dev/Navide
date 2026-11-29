// 0.2.51: one Navide Cloud account. The account window announces a sign-in;
// a page that needs the Marketplace developer account (it follows Navide
// Cloud) then re-syncs a few times, because the Cloud link is still
// connecting right after the sign-in answers.
import { onBeforeUnmount, onMounted } from 'vue'
import type { DeveloperPublicState } from '../../../shared/marketplaceDeveloper'

export const CLOUD_SIGNED_IN_EVENT = 'navide:cloud-signed-in'
const RETRY_MS = 3000
const ATTEMPTS = 10

export function announceCloudSignIn(): void {
  window.dispatchEvent(new Event(CLOUD_SIGNED_IN_EVENT))
}

/** Calls `onState` with each synced state until one is signed in, the attempts run out or the page goes. */
export function useCloudSignInFollow(onState: (state: DeveloperPublicState) => void, retryMs = RETRY_MS): void {
  let timer: ReturnType<typeof setTimeout> | null = null
  let run = 0
  const stop = (): void => {
    if (timer) clearTimeout(timer)
    timer = null
    run += 1
  }
  const follow = (): void => {
    stop()
    const current = run
    let left = ATTEMPTS
    const attempt = async (): Promise<void> => {
      const sync = window.agentTeam?.developer?.syncCloudAccount
      if (!sync || current !== run) return
      const state = await sync().catch(() => null)
      if (current !== run) return
      if (state) onState(state)
      if (state && (state.signedIn.account || state.signedIn.publisher)) return
      left -= 1
      if (left > 0) timer = setTimeout(() => void attempt(), retryMs)
    }
    void attempt()
  }
  onMounted(() => window.addEventListener(CLOUD_SIGNED_IN_EVENT, follow))
  onBeforeUnmount(() => {
    window.removeEventListener(CLOUD_SIGNED_IN_EVENT, follow)
    stop()
  })
}
