// Reads what the icon-button tooltip shows for `el`, as "<name> (<key>)" or
// just "<name>" when the action has no key. Opens it the way keyboard focus
// does, then closes it again.
import type { DOMWrapper } from '@vue/test-utils'

export async function iconTipText(el: Pick<DOMWrapper<Element>, 'trigger'>): Promise<string | undefined> {
  await el.trigger('focus')
  const tip = document.querySelector<HTMLElement>('.navide-icon-tip')
  const label = tip && !tip.hidden ? tip.querySelector('.nit-label')?.textContent : undefined
  const key = tip?.querySelector('.nit-key')?.textContent
  await el.trigger('blur')
  if (!label) return undefined
  return key ? `${label} (${key})` : label
}
