import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import axios from 'axios'
import { authState } from '../auth'
import { applyDesign } from '../theme'
import NavigationRail from '../components/NavigationRail.vue'
import HomeView from '../views/HomeView.vue'
import SettingsView from '../views/SettingsView.vue'
import CrossCoreView from '../views/CrossCoreView.vue'

const originalWidth = window.innerWidth
const routes = [{ path: '/:pathMatch(.*)*', component: { template: '<div />' } }]
const admin = { id: 1, username: 'admin', is_admin: true, is_active: true, created_at: '' }
const openRoute = async (path: string) => {
  const router = createRouter({ history: createMemoryHistory(), routes })
  await router.push(path)
  return router
}

beforeEach(() => {
  window.innerWidth = 1200
  // Exercise the synchronous native control path in these routing tests.
  vi.stubGlobal('CSSScopeRule', undefined)
  applyDesign('astryx')
  authState.user = admin
  vi.spyOn(axios, 'post').mockResolvedValue({ data: {} })
  vi.spyOn(axios, 'get').mockResolvedValue({ data: [], headers: { 'x-total-count': '0' } })
})
afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  window.innerWidth = originalWidth
  authState.user = null
  applyDesign('classic')
  localStorage.clear()
  sessionStorage.clear()
})

describe('Astryx navigation and content panels', () => {
  it('keeps media types out of the app rail, including narrow and non-admin layouts', async () => {
    const router = await openRoute('/type/manga?favorite=true')
    const wrapper = mount(NavigationRail, { props: { user: admin }, global: { plugins: [router] } })
    try {
      expect(wrapper.get('nav [aria-current="page"]').text()).toBe('收藏')
      expect(wrapper.find('a[href="/type/video"]').exists()).toBe(false)
      expect(wrapper.find('nav a[href="/live2d"]').exists()).toBe(true)
      expect(wrapper.find('.he-rail-settings').exists()).toBe(true)
      await wrapper.setProps({ user: { ...admin, is_admin: false }, collapsed: true })
      expect(wrapper.find('.he-rail-settings').exists()).toBe(false)
      expect(wrapper.find('a[href="/users"]').exists()).toBe(false)
      expect(wrapper.get('a[href="/live2d"]').attributes('title')).toBe('HE Viewer')
    } finally { wrapper.unmount() }
  })

  it('keeps filters and recent typing while changing category and resets pagination', async () => {
    const router = await openRoute('/?favorite=true&tag=art&sort=rating&page=3')
    const wrapper = mount(HomeView, { global: { plugins: [router], stubs: { MediaDetail: true } } })
    try {
      await flushPromises()
      await wrapper.get('.he-home-search input').setValue('蓝天')
      await wrapper.findAll('nav[aria-label="媒体分类"] a').find(a => a.text() === '视频')!.trigger('click')
      await flushPromises()
      expect(router.currentRoute.value.path).toBe('/type/video')
      expect(router.currentRoute.value.query).toMatchObject({ favorite: 'true', tag: 'art', sort: 'rating', search: '蓝天' })
      expect(router.currentRoute.value.query.page).toBeUndefined()
    } finally { wrapper.unmount() }
  })

  it('opens a settings section from its URL, supports Back and hides admin-only sections', async () => {
    const router = await openRoute('/settings?section=appearance')
    const wrapper = mount(SettingsView, { attachTo: document.body, global: { plugins: [router], stubs: {
      ViewingSettings: true, VideoCoverSettings: true, AssistantModelSettings: true, MetadataEnrichmentSettings: true,
    } } })
    try {
      await flushPromises()
      expect(wrapper.get('#settings-appearance').isVisible()).toBe(true)
      expect(wrapper.get('#settings-folders').isVisible()).toBe(false)
      await wrapper.get('select.settings-picker').setValue('settings-proxy')
      await flushPromises()
      expect(router.currentRoute.value.query.section).toBe('proxy')
      expect(wrapper.get('#settings-proxy').isVisible()).toBe(true)
      const input = wrapper.get('#external-favorites-proxy')
      await input.setValue('http://localhost:8123')
      router.back()
      await flushPromises()
      expect(wrapper.get('#settings-appearance').isVisible()).toBe(true)
      router.forward()
      await flushPromises()
      expect((wrapper.get('#external-favorites-proxy').element as HTMLInputElement).value).toBe('http://localhost:8123')
      authState.user = { ...admin, is_admin: false }
      await router.push('/settings?section=assistant')
      await flushPromises()
      expect(wrapper.find('#settings-assistant').exists()).toBe(false)
      expect(wrapper.get('#settings-folders').isVisible()).toBe(true)
    } finally { wrapper.unmount() }
  })

  it('collapses the character list without resetting search or remounting the viewer', async () => {
    vi.mocked(axios.get).mockResolvedValue({ data: { job: {}, skins: [
      { id: 'demo', character: '示例', name: '白昼', actions: 1 },
    ] } })
    const wrapper = mount(CrossCoreView, { attachTo: document.body, props: { embedded: true } })
    try {
      await flushPromises()
      const panel = wrapper.get('#cc-list')
      const stage = wrapper.get('.viewer').element
      await panel.get('input').setValue('示例')
      await wrapper.get('[aria-label="收起角色列表"]').trigger('click')
      expect(panel.isVisible()).toBe(false)
      await wrapper.get('[aria-label="展开角色列表"]').trigger('click')
      expect(panel.isVisible()).toBe(true)
      expect((panel.get('input').element as HTMLInputElement).value).toBe('示例')
      expect(wrapper.get('.viewer').element).toBe(stage)
    } finally { wrapper.unmount() }
  })
})
