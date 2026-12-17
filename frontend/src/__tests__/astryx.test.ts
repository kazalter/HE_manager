import { afterEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import { applyColorMode, applyDesign, applyTheme, initTheme, themeOptionsForMode, themeState } from '../theme'
import LibrarySearch from '../components/ui/LibrarySearch.vue'
import UiSegmented from '../components/ui/UiSegmented.vue'

const root = document.documentElement
const channel = (token: string) => root.style.getPropertyValue('--color-' + token)

afterEach(() => {
  vi.unstubAllGlobals()
  applyDesign('classic')
  applyColorMode('dark')
  applyTheme('midnight')
  localStorage.clear()
})

describe('Astryx shell', () => {
  it('initializes Neutral, preserves custom colors and switches without losing preferences', () => {
    initTheme()
    expect(root.dataset.design).toBe('astryx')
    expect(channel('background')).toBe('27 27 27')
    expect(themeOptionsForMode('dark')[0]?.preview?.accent).toBe('#f1f1f1')
    applyColorMode('light')
    expect(channel('background')).toBe('241 241 241')
    applyTheme('#005577')
    const accent = channel('accent')
    applyDesign('classic')
    expect(channel('accent')).toBe(accent)
    expect(channel('background')).not.toBe('241 241 241')
    initTheme()
    expect(themeState.design).toBe('classic')
    localStorage.setItem('he-manager-design', 'astryx')
    window.dispatchEvent(new StorageEvent('storage', { key: 'he-manager-design' }))
    expect(root.dataset.design).toBe('astryx')
    expect(channel('accent')).toBe(accent)
    expect(channel('background')).toBe('241 241 241')
    expect(themeState.theme).toBe('#005577')
    expect(themeState.mode).toBe('light')
  })

  it('keeps the character query across design changes and supports an external reset', async () => {
    vi.stubGlobal('CSSScopeRule', class {})
    initTheme()
    const wrapper = mount(LibrarySearch, {
      props: { modelValue: '波', label: '搜索角色或装束' },
      attachTo: document.body,
    })
    try {
      await vi.waitFor(() => expect(wrapper.find('[data-astryx-theme] input').exists()).toBe(true), { timeout: 5000 })
      const field = () => wrapper.get('input').element as HTMLInputElement
      expect(field().value).toBe('波')
      await wrapper.setProps({ modelValue: '' })
      await vi.waitFor(() => expect(field().value).toBe(''))
      await wrapper.setProps({ modelValue: '装束' })
      await vi.waitFor(() => expect(field().value).toBe('装束'))
      await wrapper.get('button[aria-label="清除搜索"]').trigger('click')
      expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([''])
      expect(document.activeElement).toBe(field())
      await wrapper.setProps({ modelValue: '测试' })
      await vi.waitFor(() => expect(field().value).toBe('测试'))
      applyDesign('classic')
      await vi.waitFor(() => expect(wrapper.find('.he-search-field input').exists()).toBe(true))
      expect(field().value).toBe('测试')
    } finally { wrapper.unmount() }
  })

  it('preserves numeric options in the Astryx segmented control', async () => {
    vi.stubGlobal('CSSScopeRule', class {})
    initTheme()
    const wrapper = mount(UiSegmented, {
      props: {
        label: '列数', modelValue: 2,
        options: [{ label: '2列', value: 2 }, { label: '4列', value: 4 }],
      },
      attachTo: document.body,
    })
    try {
      await vi.waitFor(() => expect(wrapper.findAll('[data-astryx-theme] button')).toHaveLength(2), { timeout: 5000 })
      await wrapper.findAll('button')[1]!.trigger('click')
      expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([4])
    } finally { wrapper.unmount() }
  })
})
