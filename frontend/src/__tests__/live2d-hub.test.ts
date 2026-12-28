import { mount, flushPromises } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import { expect, it, vi } from 'vitest'
import appRouter from '../router'
import Live2dHub from '../views/Live2dHub.vue'

vi.mock('../views/HomeView.vue', () => ({ __esModule: true, default: {} }))
vi.mock('../views/Live2dView.vue', () => ({ __esModule: true, default: { template: '<p>azur-stage</p>' } }))
vi.mock('../views/Bd2SpineView.vue', () => ({ __esModule: true, default: { template: '<p>bd2-stage</p>' } }))
vi.mock('../views/CrossCoreView.vue', () => ({ __esModule: true, default: { template: '<p>crosscore-stage</p>' } }))

it('switches games with only one mounted player and keeps deep links working', async () => {
  const router = createRouter({ history: createMemoryHistory(), routes: appRouter.options.routes })
  await router.push('/live2d?game=azur')
  const wrapper = mount(Live2dHub, { global: { plugins: [router] } })
  expect(wrapper.findAll('nav a')).toHaveLength(3)
  expect(wrapper.text()).toContain('azur-stage')
  await wrapper.findAll('nav a')[2]!.trigger('click')
  await flushPromises()
  expect(router.currentRoute.value.query.game).toBe('crosscore')
  expect(wrapper.text()).toContain('crosscore-stage')
  expect(wrapper.text()).not.toContain('azur-stage')
  await router.push('/bd2-spine?embed=true&skin=one')
  await flushPromises()
  expect(router.currentRoute.value.query).toEqual({ embed: 'true', skin: 'one', game: 'bd2' })
  expect(wrapper.find('nav').exists()).toBe(false)
  expect(wrapper.get('p').text()).toBe('bd2-stage')
  expect(router.resolve('/bd2-spine/embed').name).toBe('bd2-spine-embed')
  wrapper.unmount()
})

it('opens the unified library before mounting a game and hides management for members', async () => {
  const router = createRouter({ history: createMemoryHistory(), routes: appRouter.options.routes })
  await router.push('/live2d')
  const wrapper = mount(Live2dHub, { global: { plugins: [router], stubs: { ViewerGallery:true } } })
  expect(wrapper.text()).toContain('我的收藏')
  expect(wrapper.text()).toContain('最近观看')
  expect(wrapper.text()).not.toContain('资源管理')
  expect(wrapper.text()).not.toContain('azur-stage')
  await router.push('/live2d?game=azur&skin=a')
  await flushPromises()
  expect(wrapper.text()).toContain('azur-stage')
  wrapper.unmount()
})
