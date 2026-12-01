import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import axios from 'axios'
import MobileVideoPlayer from '../components/media-detail/MobileVideoPlayer.vue'
import MediaDetail from '../components/MediaDetail.vue'
import type { Media } from '../types'

const sampleMedia = (overrides: Partial<Media> = {}): Media => ({
  id: 42,
  title: '竖屏测试视频标题',
  relative_path: 'videos/sample.mp4',
  media_type: 'video',
  extension: '.mp4',
  file_size: 1024 * 1024 * 12,
  cover_path: 'cover_42.jpg',
  duration: 120,
  width: 1920,
  height: 1080,
  page_count: null,
  rating: 4,
  favorite: false,
  view_status: 'viewing',
  progress: 0,
  last_opened_at: null,
  source_url: null,
  source_site: null,
  is_missing: false,
  missing_since: null,
  created_at: '2026-01-01T00:00:00Z',
  tags: [{ id: 1, name: '测试标签', namespace: 'general', count: 3 }],
  ...overrides,
})

const wrappers: ReturnType<typeof mount>[] = []

const setViewport = (width: number, height: number) => {
  Object.defineProperty(window, 'innerWidth', { configurable: true, writable: true, value: width })
  Object.defineProperty(window, 'innerHeight', { configurable: true, writable: true, value: height })
}

const stubVideoElement = (video: HTMLVideoElement, initialPaused = false) => {
  let paused = initialPaused
  let time = 0
  let rate = 1
  let muted = false
  let volume = 0.5
  Object.defineProperty(video, 'paused', { configurable: true, get: () => paused })
  Object.defineProperty(video, 'duration', { configurable: true, value: 120 })
  Object.defineProperty(video, 'currentTime', {
    configurable: true,
    get: () => time,
    set: (v: number) => { time = v },
  })
  Object.defineProperty(video, 'playbackRate', {
    configurable: true,
    get: () => rate,
    set: (v: number) => { rate = v },
  })
  Object.defineProperty(video, 'muted', {
    configurable: true,
    get: () => muted,
    set: (v: boolean) => { muted = v },
  })
  Object.defineProperty(video, 'volume', {
    configurable: true,
    get: () => volume,
    set: (v: number) => { volume = v },
  })
  const playSpy = vi.fn(() => {
    paused = false
    video.dispatchEvent(new Event('play'))
    return Promise.resolve()
  })
  const pauseSpy = vi.fn(() => {
    paused = true
    video.dispatchEvent(new Event('pause'))
  })
  Object.defineProperty(video, 'play', { configurable: true, value: playSpy })
  Object.defineProperty(video, 'pause', { configurable: true, value: pauseSpy })
  return { playSpy, pauseSpy, getTime: () => time }
}

const createPointerEvent = (type: string, coords: { clientX?: number; clientY?: number }) => {
  const evt = new Event(type, { bubbles: true, cancelable: true }) as PointerEvent
  Object.defineProperty(evt, 'pointerId', { value: 1 })
  Object.defineProperty(evt, 'clientX', { value: coords.clientX ?? 0 })
  Object.defineProperty(evt, 'clientY', { value: coords.clientY ?? 0 })
  return evt
}

afterEach(async () => {
  for (const wrapper of wrappers.splice(0)) wrapper.unmount()
  await flushPromises()
  vi.restoreAllMocks()
  vi.useRealTimers()
  document.body.innerHTML = ''
  delete (HTMLElement.prototype as { requestFullscreen?: unknown }).requestFullscreen
  delete (document as { exitFullscreen?: unknown }).exitFullscreen
  Object.defineProperty(document, 'fullscreenElement', { configurable: true, value: null })
})

describe('MobileVideoPlayer', () => {
  it('toggles surrounding UI chrome on stage tap without calling play or pause', async () => {
    setViewport(390, 844)
    const wrapper = mount(MobileVideoPlayer, {
      props: {
        url: '/stream/42',
        coverUrl: '/thumbnails/cover_42.jpg',
        media: sampleMedia(),
        playMode: 'stop',
        hasPrev: true,
        hasNext: true,
        isAdmin: true,
        metadataOpen: false,
      },
      attachTo: document.body,
    })
    wrappers.push(wrapper)
    const videoEl = wrapper.get('video').element as HTMLVideoElement
    const { playSpy, pauseSpy } = stubVideoElement(videoEl, false)
    await flushPromises()
    playSpy.mockClear()
    pauseSpy.mockClear()

    expect(wrapper.attributes('data-chrome-visible')).toBe('true')
    await wrapper.trigger('click')
    expect(wrapper.attributes('data-chrome-visible')).toBe('false')
    expect(playSpy).not.toHaveBeenCalled()
    expect(pauseSpy).not.toHaveBeenCalled()

    await wrapper.trigger('click')
    expect(wrapper.attributes('data-chrome-visible')).toBe('true')
    expect(playSpy).not.toHaveBeenCalled()
    expect(pauseSpy).not.toHaveBeenCalled()
  })

  it('controls playback strictly via the play/pause button', async () => {
    setViewport(390, 844)
    const wrapper = mount(MobileVideoPlayer, {
      props: {
        url: '/stream/42',
        coverUrl: '',
        media: sampleMedia(),
        playMode: 'stop',
        hasPrev: false,
        hasNext: false,
        isAdmin: false,
        metadataOpen: false,
      },
      attachTo: document.body,
    })
    wrappers.push(wrapper)
    const videoEl = wrapper.get('video').element as HTMLVideoElement
    const { playSpy, pauseSpy } = stubVideoElement(videoEl, false)
    await flushPromises()
    playSpy.mockClear()

    await wrapper.get('button[aria-label="暂停"]').trigger('click')
    expect(pauseSpy).toHaveBeenCalledOnce()

    await wrapper.get('button[aria-label="播放"]').trigger('click')
    expect(playSpy).toHaveBeenCalledOnce()
  })

  it('uses CSS 90-deg landscape fallback when native requestFullscreen is unavailable and exits cleanly on top back', async () => {
    setViewport(390, 844)
    const wrapper = mount(MobileVideoPlayer, {
      props: {
        url: '/stream/42',
        coverUrl: '',
        media: sampleMedia(),
        playMode: 'stop',
        hasPrev: false,
        hasNext: false,
        isAdmin: false,
        metadataOpen: false,
      },
      attachTo: document.body,
    })
    wrappers.push(wrapper)
    stubVideoElement(wrapper.get('video').element as HTMLVideoElement, false)
    await flushPromises()

    expect(wrapper.find('[data-testid="portrait-info-strip"]').exists()).toBe(true)
    await wrapper.get('[data-testid="landscape-fullscreen-btn"]').trigger('click')
    await flushPromises()

    expect(wrapper.classes()).toContain('is-css-landscape')
    expect(wrapper.find('[data-testid="portrait-info-strip"]').exists()).toBe(false)
    expect(wrapper.emitted('fullscreenChange')?.at(-1)).toEqual([true])

    // First back click exits landscape fullscreen instead of closing viewer
    await wrapper.get('button[aria-label="退出横屏全屏"]').trigger('click')
    await flushPromises()
    expect(wrapper.classes()).not.toContain('is-css-landscape')
    expect(wrapper.emitted('close')).toBeUndefined()
    expect(wrapper.emitted('fullscreenChange')?.at(-1)).toEqual([false])

    // Second back click in portrait emits close
    await wrapper.get('button[aria-label="返回媒体列表"]').trigger('click')
    expect(wrapper.emitted('close')).toHaveLength(1)
  })

  it('invokes native requestFullscreen and screen.orientation.lock("landscape") when available', async () => {
    setViewport(390, 844)
    let fsEl: Element | null = null
    Object.defineProperty(document, 'fullscreenElement', { configurable: true, get: () => fsEl })
    const lockSpy = vi.fn().mockResolvedValue(undefined)
    const unlockSpy = vi.fn()
    Object.defineProperty(screen, 'orientation', {
      configurable: true,
      value: { lock: lockSpy, unlock: unlockSpy },
    })
    const wrapper = mount(MobileVideoPlayer, {
      props: {
        url: '/stream/42',
        coverUrl: '',
        media: sampleMedia(),
        playMode: 'stop',
        hasPrev: false,
        hasNext: false,
        isAdmin: false,
        metadataOpen: false,
      },
      attachTo: document.body,
    })
    wrappers.push(wrapper)
    stubVideoElement(wrapper.get('video').element as HTMLVideoElement, false)
    const stageEl = wrapper.element as HTMLElement
    const reqFs = vi.fn().mockImplementation(async () => {
      fsEl = stageEl
      setViewport(844, 390)
      document.dispatchEvent(new Event('fullscreenchange'))
    })
    const exitFs = vi.fn().mockImplementation(async () => {
      fsEl = null
      setViewport(390, 844)
      document.dispatchEvent(new Event('fullscreenchange'))
    })
    Object.defineProperty(stageEl, 'requestFullscreen', { configurable: true, value: reqFs })
    Object.defineProperty(document, 'exitFullscreen', { configurable: true, value: exitFs })

    await wrapper.get('[data-testid="landscape-fullscreen-btn"]').trigger('click')
    await flushPromises()
    expect(reqFs).toHaveBeenCalledOnce()
    expect(lockSpy).toHaveBeenCalledWith('landscape')
    expect(wrapper.emitted('fullscreenChange')).toContainEqual([true])

    await wrapper.get('[data-testid="landscape-fullscreen-btn"]').trigger('click')
    await flushPromises()
    expect(exitFs).toHaveBeenCalledOnce()
    expect(unlockSpy).toHaveBeenCalled()
    expect(wrapper.emitted('fullscreenChange')?.at(-1)).toEqual([false])
  })

  it('routes fullscreen tap directly to WebKit native video player on iOS/WebKit and syncs state on webkitendfullscreen', async () => {
    setViewport(390, 844)
    const wrapper = mount(MobileVideoPlayer, {
      props: {
        url: '/stream/42',
        coverUrl: '',
        media: sampleMedia({ duration: 120 }),
        playMode: 'stop',
        hasPrev: false,
        hasNext: false,
        isAdmin: false,
        metadataOpen: false,
      },
      attachTo: document.body,
    })
    wrappers.push(wrapper)
    const videoEl = wrapper.get('video').element as HTMLVideoElement & {
      webkitEnterFullscreen?: () => void
      webkitExitFullscreen?: () => void
    }
    stubVideoElement(videoEl, false)
    const enterWebkitSpy = vi.fn(() => {
      videoEl.dispatchEvent(new Event('webkitbeginfullscreen'))
    })
    const exitWebkitSpy = vi.fn()
    Object.defineProperty(videoEl, 'webkitEnterFullscreen', { configurable: true, value: enterWebkitSpy })
    Object.defineProperty(videoEl, 'webkitExitFullscreen', { configurable: true, value: exitWebkitSpy })

    await wrapper.get('[data-testid="landscape-fullscreen-btn"]').trigger('click')
    expect(enterWebkitSpy).toHaveBeenCalledOnce()
    expect(wrapper.classes()).not.toContain('is-css-landscape')
    expect(wrapper.emitted('fullscreenChange')?.at(-1)).toEqual([true])

    // Simulate user pausing and scrubbing inside the native OS player, then exiting
    videoEl.pause()
    videoEl.currentTime = 45
    videoEl.dispatchEvent(new Event('webkitendfullscreen'))
    await flushPromises()

    expect(wrapper.emitted('fullscreenChange')?.at(-1)).toEqual([false])
    expect(wrapper.find('button[aria-label="播放"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('0:45 / 2:00')
    expect(wrapper.attributes('data-chrome-visible')).toBe('true')
  })

  it('seeks accurately along clientX in portrait and clientY when CSS-rotated landscape', async () => {
    setViewport(390, 844)
    const wrapper = mount(MobileVideoPlayer, {
      props: {
        url: '/stream/42',
        coverUrl: '',
        media: sampleMedia({ duration: 120 }),
        playMode: 'stop',
        hasPrev: false,
        hasNext: false,
        isAdmin: false,
        metadataOpen: false,
      },
      attachTo: document.body,
    })
    wrappers.push(wrapper)
    const { getTime } = stubVideoElement(wrapper.get('video').element as HTMLVideoElement, false)
    await flushPromises()

    const scrubber = wrapper.get('[data-testid="video-scrubber"]').element as HTMLElement
    vi.spyOn(scrubber, 'getBoundingClientRect').mockReturnValue({
      left: 20, top: 700, width: 200, height: 32, right: 220, bottom: 732, x: 20, y: 700, toJSON: () => ({}),
    })

    scrubber.dispatchEvent(createPointerEvent('pointerdown', { clientX: 70, clientY: 716 }))
    scrubber.dispatchEvent(createPointerEvent('pointerup', { clientX: 120, clientY: 716 }))
    await flushPromises()
    expect(getTime()).toBeCloseTo(60, 1)

    // Enter CSS landscape fallback (viewport stays 390x844)
    await wrapper.get('[data-testid="landscape-fullscreen-btn"]').trigger('click')
    await flushPromises()
    expect(wrapper.classes()).toContain('is-css-landscape')

    vi.spyOn(scrubber, 'getBoundingClientRect').mockReturnValue({
      left: 30, top: 100, width: 32, height: 400, right: 62, bottom: 500, x: 30, y: 100, toJSON: () => ({}),
    })
    scrubber.dispatchEvent(createPointerEvent('pointerdown', { clientX: 46, clientY: 200 }))
    scrubber.dispatchEvent(createPointerEvent('pointerup', { clientX: 46, clientY: 400 }))
    await flushPromises()
    // (400 - 100) / 400 = 0.75 * 120 = 90s
    expect(getTime()).toBeCloseTo(90, 1)
  })

  it('changes playback speed and toggles mute', async () => {
    setViewport(390, 844)
    const wrapper = mount(MobileVideoPlayer, {
      props: {
        url: '/stream/42',
        coverUrl: '',
        media: sampleMedia(),
        playMode: 'stop',
        hasPrev: false,
        hasNext: false,
        isAdmin: false,
        metadataOpen: false,
      },
      attachTo: document.body,
    })
    wrappers.push(wrapper)
    const videoEl = wrapper.get('video').element as HTMLVideoElement
    stubVideoElement(videoEl, false)
    await flushPromises()

    await wrapper.get('button[aria-label="播放速度"]').trigger('click')
    const speedBtn = wrapper.findAll('[role="menuitemradio"]').find(btn => btn.text() === '1.5x')!
    await speedBtn.trigger('click')
    expect(videoEl.playbackRate).toBe(1.5)
    expect(wrapper.get('button[aria-label="播放速度"]').text()).toBe('1.5x')

    await wrapper.get('button[aria-label="静音"]').trigger('click')
    expect(videoEl.muted).toBe(true)
    await wrapper.get('button[aria-label="取消静音"]').trigger('click')
    expect(videoEl.muted).toBe(false)
  })

  it('integrates with MediaDetail on portrait viewport and opens MetadataPanel as a bottom sheet', async () => {
    setViewport(390, 844)
    vi.spyOn(axios, 'get').mockResolvedValue({ data: [] })
    vi.spyOn(axios, 'patch').mockResolvedValue({ data: sampleMedia() })
    const wrapper = mount(MediaDetail, {
      props: {
        initialMedia: sampleMedia(),
        allMedia: [sampleMedia()],
      },
      global: {
        stubs: { Teleport: true },
      },
      attachTo: document.body,
    })
    wrappers.push(wrapper)
    await flushPromises()

    expect(wrapper.findComponent(MobileVideoPlayer).exists()).toBe(true)
    expect(wrapper.find('.he-viewer-header').exists()).toBe(false)
    expect(wrapper.find('.he-metadata-inline').exists()).toBe(false)
    expect(wrapper.find('.he-metadata-sheet').exists()).toBe(false)

    const detailBtn = wrapper.findAll('button').find(btn => btn.text().includes('详情'))!
    expect(detailBtn).toBeTruthy()
    await detailBtn.trigger('click')
    await flushPromises()

    expect(wrapper.find('.he-metadata-sheet').exists()).toBe(true)
    expect(wrapper.find('.he-metadata-sheet').text()).toContain('竖屏测试视频标题')

    await wrapper.get('button[aria-label="关闭媒体信息"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('.he-metadata-sheet').exists()).toBe(false)
  })
})
