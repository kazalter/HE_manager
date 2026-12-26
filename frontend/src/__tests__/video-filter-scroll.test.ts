import { expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import axios from 'axios'
import App from '../App.vue'
import HomeView from '../views/HomeView.vue'
import { authState } from '../auth'

it('clears a video filter at the top even when the unfiltered first page has a saved position', async () => {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/type/video', component: HomeView, props: { mediaType: 'video' } },
      { path: '/:pathMatch(.*)*', component: { template: '<div />' } },
    ],
  })
  await router.push('/type/video')
  const previous = { ...authState }
  vi.stubGlobal('fetch', vi.fn(async () => new Response('{}')))
  authState.ready = true
  authState.user = { id: 1, username: 'reader', is_admin: false, is_active: true, created_at: '' }
  const folder = { media_type: 'video_collection', id: '15:Demo', title: 'Demo', count: 80, covers: [] }
  const get = vi.spyOn(axios, 'get').mockImplementation(async (url, config) => ({
    data: url === '/media' && config?.params.group_videos ? [folder] : [],
    headers: { 'x-total-count': '72' },
  }))
  const wrapper = mount(App, { global: { plugins: [router] } })
  try {
    await flushPromises()
    const main = wrapper.get('main').element
    main.scrollTop = 1800
    await router.push('/type/video?page=2')
    await flushPromises()
    main.scrollTop = 450
    await wrapper.get('[aria-label^="打开合集"]').trigger('click')
    await flushPromises()
    await wrapper.findAll('button').find(b => b.text() === '返回列表')!.trigger('click')
    await flushPromises()
    expect(main.scrollTop).toBe(450)
    await wrapper.get('[aria-label="只看收藏"]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({ favorite: 'true' })
    await wrapper.findAll('button').find(b => b.text() === '清除筛选')!.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query).toEqual({})
    expect(get).toHaveBeenLastCalledWith('/media', expect.objectContaining({
      params: expect.objectContaining({ offset: 0, favorite: undefined }),
    }))
    expect(main.scrollTop).toBe(0)
  } finally {
    wrapper.unmount()
    Object.assign(authState, previous)
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  }
})
