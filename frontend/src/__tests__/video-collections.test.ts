import { afterEach, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import axios from 'axios'
import { authState } from '../auth'
import HomeView from '../views/HomeView.vue'

vi.mock('../components/asyncComponents', () => ({
  AsyncMediaDetail: {
    props: ['initialMedia', 'allMedia'],
    template: '<button class="viewer" @click="$emit(\'close\')">{{ initialMedia.title }} / {{ allMedia.length }}</button>',
  },
}))

const folder = { media_type: 'video_collection', id: '15:Artist & Co', title: 'Artist & Co', count: 80, covers: ['a', 'b', 'c'] }
const video = (id: number) => ({
  media_type: 'video', id, title: `Clip ${id}`, extension: '.mp4', tags: [], duration: 30, file_size: 120,
})
let unmount: () => void
afterEach(() => { unmount?.(); vi.restoreAllMocks() })

async function library(view: string) {
  localStorage.clear()
  authState.user = { id: 1, username: 'reader', is_admin: false, is_active: true, created_at: '' }
  const get = vi.spyOn(axios, 'get').mockImplementation(async (url, config) => {
    const params = config?.params
    if (url === '/media/2') return { data: video(2) }
    if (url === '/media/3') return { data: video(3) }
    if (url !== '/media' || params.sort === 'opened') return { data: [] }
    if (params.group_videos) return { data: [folder, video(3)], headers: { 'x-total-count': '40', 'x-video-count': '119' } }
    return { data: [video(1), video(2)], headers: { 'x-total-count': params.video_collection ? '80' : '119' } }
  })
  const router = createRouter({
    history: createMemoryHistory(), routes: [{ path: '/type/video', component: { template: '<div />' } }],
  })
  await router.push(`/type/video?view=${view}&page=2&source=local`)
  const wrapper = mount(HomeView, { props: { mediaType: 'video' }, global: { plugins: [router] } })
  unmount = () => wrapper.unmount()
  await flushPromises()
  const lastList = () => get.mock.calls.filter(([url, config]) => url === '/media' && config?.params.sort !== 'opened').at(-1)?.[1]?.params
  return { wrapper, router, get, lastList }
}

it.each(['poster', 'list', 'wide'])('opens a folder in %s without marking a video opened, and restores the outer page', async view => {
  const { wrapper, router, get, lastList } = await library(view)
  expect(lastList()).toMatchObject({ group_videos: true, source_site: 'local', offset: 36 })
  expect(wrapper.text()).toContain('119 个视频')
  expect(wrapper.findAll('[data-media-grid] [aria-label^="收藏 "]')).toHaveLength(1)
  await wrapper.get('[aria-label="打开合集 Artist & Co，80 个视频"]').trigger('click')
  await flushPromises()
  expect(lastList()).toMatchObject({ video_collection: folder.id, source_site: 'local', offset: 0 })
  expect(lastList().group_videos).toBeUndefined()
  expect(get.mock.calls.some(([url]) => url.startsWith('/media/'))).toBe(false)
  await wrapper.get('[aria-label="下一页"]').trigger('click')
  await flushPromises()
  expect(lastList()).toMatchObject({ video_collection: folder.id, offset: 36 })
  await wrapper.get(view === 'poster' ? '[data-media-id="2"]' : '[aria-label="Clip 2"]').trigger('click')
  await flushPromises()
  expect(wrapper.get('.viewer').text()).toBe('Clip 2 / 2')
  await wrapper.get('.viewer').trigger('click')
  await flushPromises()
  expect(router.currentRoute.value.query).toMatchObject({ collection: folder.id, page: '2' })
  await wrapper.findAll('button').find(b => b.text() === '返回列表')!.trigger('click')
  await flushPromises()
  expect(lastList()).toMatchObject({ group_videos: true, offset: 36 })
  expect(router.currentRoute.value.query.collection).toBeUndefined()
})

it('keeps folder cards out of playback and supports switching to individual videos', async () => {
  const { wrapper, lastList } = await library('poster')
  await wrapper.get('[data-media-id="3"]').trigger('click')
  await flushPromises()
  expect(wrapper.get('.viewer').text()).toBe('Clip 3 / 1')
  await wrapper.get('.viewer').trigger('click')
  await flushPromises()
  await wrapper.findAll('[aria-label="视频分组"] button').find(b => b.text() === '逐个显示')!.trigger('click')
  await flushPromises()
  expect(lastList().group_videos).toBeUndefined()
  expect(lastList().offset).toBe(0)
  expect(wrapper.findAll('[data-media-id]')).toHaveLength(2)
})
