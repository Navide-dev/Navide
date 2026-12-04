// Hand-off from a navide://dev link (App.vue) to the Developer Mode page
// (ExtensionsPane.vue). A link only names a folder; the pane shows it in the
// ordinary consent dialog and nothing is loaded until the user approves (C4).
import { shallowRef } from 'vue'
import type { DeepLinkDevFolderTarget } from '../../shared/deepLink'

/** The folder a deep link asked to load, until the Extensions pane takes it. */
export const devFolderLinkRequest = shallowRef<DeepLinkDevFolderTarget | null>(null)

export function requestDevFolderLink(target: DeepLinkDevFolderTarget): void {
  // A fresh object each time, so the same folder again still triggers the watcher.
  devFolderLinkRequest.value = { kind: 'dev-folder', path: target.path }
}

export function takeDevFolderLinkRequest(): DeepLinkDevFolderTarget | null {
  const request = devFolderLinkRequest.value
  devFolderLinkRequest.value = null
  return request
}
