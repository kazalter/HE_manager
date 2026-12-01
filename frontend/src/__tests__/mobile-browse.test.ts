import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import axios from 'axios'
import HomeView from '../views/HomeView.vue'
import MediaCard from '../components/MediaCard.vue'
import MediaViewCard from '../components/MediaViewCard.vue'
import MobileNavigation from '../components/MobileNavigation.vue'
import { authState } from '../auth'
import { applyDensity, densityState } from '../density'
import type { Media } from '../types'

const defaultInnerWidth = window.innerWidth
const wrappers: ReturnType<typeof mount>[] = []
beforeEach(() => {
  localStorage.clear(); sessionStorage.clear()
  authState.user = { id: 1, username: 'reader', is_admin: false, is_active: true, created_at: '' }
  vi.spyOn(axios, 'get').mockImplementation(async (url) => ({ data: String(url).endsWith('/tags') ? [] : [], headers: { 'x-total-count': '144' } }))
})
afterEach(() => {
  wrappers.forEach(wrapper => wrapper.unmount())
  wrappers.length = 0
  window.innerWidth = defaultInnerWidth
  applyDensity('comfortable')
  delete document.documentElement.dataset.density
  document.documentElement.style.removeProperty('--density')
  vi.restoreAllMocks()
})
const routerFor = () => createRouter({ history: createMemoryHistory(), routes: [{ path: '/:pathMatch(.*)*', component: { template: '<div />' } }] })

describe('mobile browsing continuity', () => {
  it('restores URL filters and page without resetting pagination when returning', async () => {
    const router = routerFor()
    await router.push('/?search=kept&tag=art&sort=rating&source=local&page=3')
    const wrapper = mount(HomeView, { global: { plugins: [router], stubs: { MediaDetail: true } } })
    wrappers.push(wrapper)
    await flushPromises()
    expect((wrapper.find('input[aria-label="搜索标题或文件名"]').element as HTMLInputElement).value).toBe('kept')
    expect(axios.get).toHaveBeenCalledWith('/media', expect.objectContaining({ params: expect.objectContaining({ offset: 72, search: 'kept', tag: 'art', sort: 'rating', source_site: 'local' }) }))
    expect(router.currentRoute.value.query.page).toBe('3')
    await router.push('/?favorite=true&page=2')
    await flushPromises()
    expect(axios.get).toHaveBeenLastCalledWith('/media', expect.objectContaining({ params: expect.objectContaining({ offset: 36, favorite: true, search: undefined }) }))
  })
  it('keeps independent library and favorite destinations while omitting viewer IDs', async () => {
    const router = routerFor()
    await router.push('/type/manga?page=2&media=8')
    const wrapper = mount(MobileNavigation, { global: { plugins: [router] } })
    wrappers.push(wrapper)
    await router.push('/?favorite=true&page=3')
    await flushPromises()
    const links = wrapper.findAll('a')
    expect(links[0]!.attributes('href')).toContain('/type/manga?page=2')
    expect(links[0]!.attributes('href')).not.toContain('media=')
    expect(links[2]!.attributes('href')).toContain('page=3')
    expect(links[2]!.attributes('aria-current')).toBe('page')
  })
  it('commits a dragged destination only on release and suppresses the synthetic click', async () => {
    const router = routerFor()
    await router.push('/')
    const wrapper = mount(MobileNavigation, { global: { plugins: [router] } })
    wrappers.push(wrapper)
    const surface = wrapper.get('.he-nav-surface')
    vi.spyOn(surface.element, 'getBoundingClientRect').mockReturnValue({ left: 0, width: 400 } as DOMRect)
    const pointer = { pointerId: 1, button: 0, isPrimary: true, clientY: 25 }
    await surface.trigger('pointerdown', { ...pointer, clientX: 50 })
    await surface.trigger('pointermove', { ...pointer, clientX: 355 })
    expect(router.currentRoute.value.path).toBe('/')
    expect(surface.classes()).toContain('is-dragging')
    await wrapper.findAll('a')[0]!.trigger('lostpointercapture', { pointerId: 1 })
    expect(surface.classes()).toContain('is-dragging')
    await surface.trigger('pointerup', { ...pointer, clientX: 355 })
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/more')
    await wrapper.findAll('a')[0]!.trigger('click', { button: 0, detail: 1 })
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/more')
  })
  it('cancels vertical or interrupted gestures and retains normal tap navigation', async () => {
    const router = routerFor()
    await router.push('/')
    const wrapper = mount(MobileNavigation, { global: { plugins: [router] } })
    wrappers.push(wrapper)
    const surface = wrapper.get('.he-nav-surface')
    vi.spyOn(surface.element, 'getBoundingClientRect').mockReturnValue({ left: 0, width: 400 } as DOMRect)
    const pointer = { pointerId: 1, button: 0, isPrimary: true }
    await surface.trigger('pointerdown', { ...pointer, clientX: 50, clientY: 25 })
    await surface.trigger('pointermove', { ...pointer, clientX: 55, clientY: 70 })
    await surface.trigger('pointerup', { ...pointer, clientX: 55, clientY: 70 })
    expect(router.currentRoute.value.path).toBe('/')
    await surface.trigger('pointerdown', { ...pointer, clientX: 50, clientY: 25 })
    await surface.trigger('pointermove', { ...pointer, clientX: 250, clientY: 25 })
    await surface.trigger('pointercancel', pointer)
    expect(surface.classes()).not.toContain('is-dragging')
    expect(router.currentRoute.value.path).toBe('/')
    await wrapper.findAll('a')[2]!.trigger('click', { button: 0, detail: 1 })
    await flushPromises()
    expect(router.currentRoute.value.query.favorite).toBe('true')
  })

  it('exposes a mobile view switcher popover between favorite and filter buttons and switches view & column count', async () => {
    window.innerWidth = 390
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/', component: HomeView },
        { path: '/type/manga', component: HomeView, props: { mediaType: 'manga' } },
        { path: '/type/video', component: HomeView, props: { mediaType: 'video' } },
      ],
    })
    await router.push('/type/manga')
    const wrapper = mount(HomeView, {
      props: { mediaType: 'manga' },
      global: { plugins: [router], stubs: { MediaDetail: true } },
      attachTo: document.body,
    })
    wrappers.push(wrapper)
    await flushPromises()

    const searchRowButtons = wrapper.findAll('.he-home-search > button, .he-home-search > div > button')
    const favIndex = searchRowButtons.findIndex(b => b.attributes('aria-label') === '只看收藏')
    const viewIndex = searchRowButtons.findIndex(b => b.attributes('aria-controls') === 'he-mobile-view-menu')
    const filterIndex = searchRowButtons.findIndex(b => b.attributes('aria-controls') === 'he-filter-drawer')
    expect(favIndex).toBeGreaterThanOrEqual(0)
    expect(viewIndex).toBe(favIndex + 1)
    expect(filterIndex).toBe(viewIndex + 1)

    const viewButton = searchRowButtons[viewIndex]!
    await viewButton.trigger('click')
    await flushPromises()

    const menu = wrapper.get('#he-mobile-view-menu')
    const menuItems = menu.findAll('button[role="menuitemradio"]').map(b => b.text().trim())
    expect(menuItems).toEqual(['海报网格', '紧凑列表'])
    expect(menu.text()).toContain('每行列数')
    expect(menu.findAll('[role="radio"]').map(b => b.text().trim())).toEqual(['2列', '3列', '4列'])

    await menu.findAll('[role="radio"]').find(b => b.text().trim() === '4列')!.trigger('click')
    await flushPromises()
    expect(densityState.density).toBe('compact')
    expect(document.documentElement.dataset.density).toBe('compact')

    await menu.findAll('button[role="menuitemradio"]').find(b => b.text().includes('紧凑列表'))!.trigger('click')
    await flushPromises()
    expect(localStorage.getItem('he_media_view_manga')).toBe('list')
    expect(router.currentRoute.value.query.view).toBe('list')
    expect(wrapper.find('#he-mobile-view-menu').exists()).toBe(false)

    await viewButton.trigger('click')
    await flushPromises()
    expect(wrapper.find('#he-mobile-view-menu').exists()).toBe(true)
    await wrapper.get('#he-mobile-view-menu').trigger('keydown', { key: 'Escape' })
    await flushPromises()
    expect(wrapper.find('#he-mobile-view-menu').exists()).toBe(false)

    await viewButton.trigger('click')
    await flushPromises()
    expect(wrapper.find('#he-mobile-view-menu').exists()).toBe(true)
    document.dispatchEvent(new Event('pointerdown', { bubbles: true }))
    await flushPromises()
    expect(wrapper.find('#he-mobile-view-menu').exists()).toBe(false)

    await wrapper.setProps({ mediaType: 'video' })
    await router.push('/type/video')
    await flushPromises()
    await wrapper.get('button[aria-controls="he-mobile-view-menu"]').trigger('click')
    await flushPromises()
    const videoMenuItems = wrapper.findAll('#he-mobile-view-menu button[role="menuitemradio"]').map(b => b.text().trim())
    expect(videoMenuItems).toEqual(['海报网格', '紧凑列表', '宽幅卡片'])
  })

  it('renders compact continue-watching spotlight and dock cards on portrait viewports', async () => {
    window.innerWidth = 390
    localStorage.setItem('he_continue_collapsed', 'true')
    const continueItems = [
      { id: 1, title: '继续漫画一', media_type: 'manga', cover_path: '/c1.jpg', progress: 4, page_count: 20, view_status: 'viewing', rating: 5, tags: [{ id: 1, name: '剧情' }] },
      { id: 2, title: '继续漫画二', media_type: 'manga', cover_path: '/c2.jpg', progress: 2, page_count: 10, view_status: 'viewing', tags: [] },
    ]
    vi.spyOn(axios, 'get').mockImplementation(async (url, config) => {
      if (String(url).endsWith('/tags')) return { data: [], headers: {} }
      if (config?.params?.sort === 'opened') return { data: continueItems, headers: { 'x-total-count': '2' } }
      return { data: [], headers: { 'x-total-count': '0' } }
    })

    const router = routerFor()
    await router.push('/')
    const wrapper = mount(HomeView, { global: { plugins: [router], stubs: { MediaDetail: true } } })
    wrappers.push(wrapper)
    await flushPromises()

    const hero = wrapper.get('section[aria-label="今晚继续"]')
    const actionButtons = hero.findAll('.he-hero-body button')
    expect(actionButtons.length).toBe(2)
    expect(actionButtons[0]!.classes()).toContain('min-h-8')
    expect(actionButtons[1]!.classes()).toContain('min-h-8')
    expect(actionButtons[1]!.text()).toContain('看看其他继续项')

    const dock = wrapper.get('section[aria-label="继续观看"]')
    expect(dock.get('button[title="展开继续观看"]').attributes('aria-expanded')).toBe('false')
    const dockCard = dock.get('.he-dock-item')
    expect(dockCard.classes()).toContain('w-48')

    await actionButtons[1]!.trigger('click')
    await flushPromises()
    expect(dock.get('button[title="收起继续观看"]').attributes('aria-expanded')).toBe('true')
  })

  it('clips portrait media card titles to a single line without ellipsis across card modes', () => {
    const sampleMedia = {
      id: 99,
      title: '这是一个非常长的竖版媒体标题用来验证单行截断效果',
      media_type: 'manga',
      extension: '.cbz',
      file_size: 1024,
      cover_path: '/c99.jpg',
      progress: 0,
      tags: [],
    } as unknown as Media

    const card = mount(MediaCard, { props: { media: sampleMedia } })
    wrappers.push(card)
    const cardTitle = card.get('h3')
    expect(cardTitle.classes()).toContain('overflow-hidden')
    expect(cardTitle.classes()).toContain('whitespace-nowrap')
    expect(cardTitle.classes()).toContain('text-clip')
    expect(cardTitle.classes()).not.toContain('line-clamp-2')
    expect(cardTitle.classes()).not.toContain('min-h-[2.64em]')
    expect(cardTitle.classes()).toContain('sm:line-clamp-2')

    for (const mode of ['list', 'wide'] as const) {
      const viewCard = mount(MediaViewCard, { props: { media: sampleMedia, mode } })
      wrappers.push(viewCard)
      const title = viewCard.get('h3')
      expect(title.classes()).toContain('overflow-hidden')
      expect(title.classes()).toContain('whitespace-nowrap')
      expect(title.classes()).toContain('text-clip')
      expect(title.classes()).not.toContain('line-clamp-2')
      expect(title.classes()).toContain('sm:line-clamp-2')
    }
  })

  it('embeds compact list actions inside the row without nested buttons and emits open independently', async () => {
    const sampleMedia = {
      id: 100,
      title: '列表测试作品',
      media_type: 'manga',
      extension: '.cbz',
      file_size: 2048,
      cover_path: '/c100.jpg',
      progress: 0,
      tags: [],
    } as unknown as Media
    const onAction = vi.fn()
    const viewCard = mount(MediaViewCard, {
      props: { media: sampleMedia, mode: 'list' },
      slots: {
        actions: '<button type="button" class="inline-fav">收藏</button>',
      },
    })
    wrappers.push(viewCard)

    expect(viewCard.find('button button').exists()).toBe(false)
    viewCard.get('.inline-fav').element.addEventListener('click', onAction)
    await viewCard.get('.inline-fav').trigger('click')
    expect(onAction).toHaveBeenCalledOnce()
    expect(viewCard.emitted('open')).toBeUndefined()

    await viewCard.get(`button[aria-label="${sampleMedia.title}"]`).trigger('click')
    expect(viewCard.emitted('open')).toHaveLength(1)
  })

})
