// @vitest-environment happy-dom
// What the prompt card picked stays in the Formatted view, under the turn it
// was picked in, after the card goes away — and across switching views.
import { afterEach, describe, expect, it } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { nextTick } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'
import RichOutputView from '../RichOutputView.vue'
import RichPromptCard from '../RichPromptCard.vue'
import type { RichTurn } from '../../lib/richTurns'

let wrapper: VueWrapper | undefined
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
})

async function view(turns: RichTurn[], paneId: string): Promise<VueWrapper> {
  wrapper = mount(RichOutputView, { props: { turns, paneId }, global: { plugins: [i18n] }, attachTo: document.body })
  await nextTick()
  return wrapper
}

const label = (text: string) => i18n.global.t('pane.rich.prompt.picked', { label: text })

describe('RichOutputView picked', () => {
  it('shows what was picked under the turn it was picked in', async () => {
    const w = await view([{ id: 1, prompt: 'first', reply: 'done' }, { id: 2, prompt: 'second', reply: '' }], 'pick-a')
    w.findComponent(RichPromptCard).vm.$emit('picked', 'Yes')
    await nextTick()
    const picked = w.findAll('[data-testid="rich-picked"]')
    expect(picked.map((p) => p.text())).toEqual([label('Yes')])
    expect(w.find('[data-turn-id="2"] [data-testid="rich-picked"]').exists()).toBe(true)
  })

  it('keeps it when the view is opened again', async () => {
    const turns = [{ id: 1, prompt: 'first', reply: '' }]
    let w = await view(turns, 'pick-b')
    w.findComponent(RichPromptCard).vm.$emit('picked', 'Tests')
    await nextTick()
    w.unmount()
    w = await view(turns, 'pick-b')
    expect(w.find('[data-testid="rich-picked"]').text()).toBe(label('Tests'))
  })

  it('shows a pick made before the first turn, and none of another pane\'s', async () => {
    const w = await view([], 'pick-c')
    w.findComponent(RichPromptCard).vm.$emit('picked', 'Trust')
    await nextTick()
    expect(w.find('[data-testid="rich-picked"]').text()).toBe(label('Trust'))
    w.unmount()
    const other = await view([], 'pick-d')
    expect(other.find('[data-testid="rich-picked"]').exists()).toBe(false)
  })
})
