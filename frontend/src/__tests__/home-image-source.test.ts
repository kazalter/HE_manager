import { afterEach, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import axios from 'axios'
import HomeView from '../views/HomeView.vue'
import { authState } from '../auth'

let unmount: (() => void) | undefined
afterEach(() => {
  unmount?.()
  vi.restoreAllMocks()
  vi.unstubAllEnvs()
})

async function openImages(path: string, defaultSource = 'x') {
  vi.stubEnv('VITE_IMAGE_DEFAULT_SOURCE', defaultSource)
  localStorage.clear()
  sessionStorage.clear()
  authState.user = { id: 1, username: 'reader', is_admin: false, is_active: true, created_at: '' }
  const get = vi.spyOn(axios, 'get').mockResolvedValue({ data: [], headers: { 'x-total-count': '500' } })
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/:pathMatch(.*)*', component: { template: '<div />' } }],
  })
  await router.push(path)
  const wrapper = mount(HomeView, {
    props: { mediaType: 'image' }, global: { plugins: [router], stubs: { MediaDetail: true } },
  })
  unmount = () => wrapper.unmount()
  await flushPromises()
  const sources = () => get.mock.calls
    .filter(([url]) => String(url).endsWith('/media'))
    .map(([, config]) => config?.params.source_site)
  const select = async (text: string) => {
    get.mockClear()
    await wrapper.findAll('button').find(button => button.text() === text)!.trigger('click')
    await flushPromises()
  }
  return { router, wrapper, sources, select }
}

it('scopes the image grid and recent images together and preserves explicit all sources', async () => {
  const { router, sources, select } = await openImages('/type/image?page=2')
  expect(sources()).toEqual(['x', 'x'])
  await select('本地图片')
  expect(router.currentRoute.value.query).toMatchObject({ source: 'local' })
  expect(router.currentRoute.value.query.page).toBeUndefined()
  expect(sources()).toEqual(['local', 'local'])
  await select('全部')
  expect(router.currentRoute.value.query.source).toBe('all')
  expect(sources()).toEqual([undefined, undefined])
  await select('X 收藏')
  expect(router.currentRoute.value.query.source).toBeUndefined()
  expect(sources()).toEqual(['x', 'x'])
})

it.each([
  ['/type/image?source=local', 'x', 'local'],
  ['/type/image?source=all', 'x', undefined],
  ['/type/image?favorite=true', 'x', undefined],
  ['/type/image', '', undefined],
] as const)('opens %s with the expected source', async (path, setting, expected) => {
  const { sources } = await openImages(path, setting)
  expect(sources()).toEqual([expected, expected])
})
