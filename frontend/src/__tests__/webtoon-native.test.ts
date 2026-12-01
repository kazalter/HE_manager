import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h, nextTick, ref } from 'vue'
import { mount } from '@vue/test-utils'
import { useWebtoonScroller } from '../composables/useWebtoonScroller'

let wrapper: ReturnType<typeof mount> | undefined
let frames: FrameRequestCallback[] = []
let now = 1000
const paint = () => {
  now += 16
  const callbacks = frames
  frames = []
  callbacks.forEach(callback => callback(now))
}
const touchEvent = (points: number[][], changed: number[][] = [], type = 'touchmove') => {
  const event = new Event(type, { cancelable: true, bubbles: true })
  Object.defineProperties(event, {
    touches: { value: points.map(([clientX, clientY]) => ({ clientX, clientY })) },
    changedTouches: { value: changed.map(([clientX, clientY]) => ({ clientX, clientY })) },
  })
  return event as unknown as TouchEvent
}

const originalWidth = window.innerWidth
beforeEach(() => {
  frames = []
  now = 1000
  window.innerWidth = 390
  vi.stubGlobal('innerHeight', 800)
  vi.stubGlobal('scrollX', 0)
  vi.stubGlobal('scrollY', 0)
  vi.spyOn(performance, 'now').mockImplementation(() => now)
  vi.spyOn(window, 'requestAnimationFrame').mockImplementation(callback => { frames.push(callback); return frames.length })
  vi.spyOn(window, 'cancelAnimationFrame').mockImplementation(() => { frames = [] })
  document.head.innerHTML = '<meta name="viewport" content="width=device-width, initial-scale=1.0">'
  document.body.innerHTML = ''
})
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  paint()
  paint()
  window.innerWidth = originalWidth
  document.body.innerHTML = ''
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

function create(scrollMock?: (x: number, y: number) => void) {
  const active = ref(true), onScroll = vi.fn(), onPinchStart = vi.fn(), onDoubleTap = vi.fn()
  const viewport = Object.assign(new EventTarget(), { scale: 1, height: 800, pageTop: 0 })
  vi.stubGlobal('visualViewport', viewport)
  vi.spyOn(window, 'scrollTo').mockImplementation(((x: number | ScrollToOptions, y?: number) => {
    const nextX = typeof x === 'number' ? x : (x.left ?? window.scrollX)
    const nextY = typeof x === 'number' ? (y ?? 0) : (x.top ?? window.scrollY)
    vi.stubGlobal('scrollX', nextX)
    vi.stubGlobal('scrollY', nextY)
    viewport.pageTop = nextY
    scrollMock?.(nextX, nextY)
  }) as typeof window.scrollTo)

  const scroller = document.createElement('div'), content = document.createElement('div')
  scroller.append(content)
  document.body.append(scroller)
  const zoomLevel = () => Number(content.style.getPropertyValue('--he-zoom') || 1)
  Object.defineProperty(content, 'offsetHeight', { get: () => 4000 * zoomLevel(), configurable: true })
  content.getBoundingClientRect = () => ({ top: -window.scrollY, left: 0, width: 390 * zoomLevel(), height: 4000 * zoomLevel() }) as DOMRect

  let reader!: ReturnType<typeof useWebtoonScroller>
  wrapper = mount(defineComponent({ setup() {
    reader = useWebtoonScroller({
      native: active,
      scroller: ref(scroller),
      content: ref(content),
      onScroll,
      onPinchStart,
      onDoubleTap,
      applyScale: (element, scale) => element.style.setProperty('--he-zoom', String(scale)),
      doubleTapScale: () => 2,
    })
    return () => h('div')
  } }))
  return { active, onScroll, onPinchStart, onDoubleTap, viewport, scroller, content, reader }
}

describe('native mobile webtoon', () => {
  it('leaves 1x single-finger vertical touch native and handles 2-finger pinch + unlocked 2D pan with inertia when zoomed', async () => {
    const { reader, content, scroller, onPinchStart } = create()
    await nextTick()

    // At 1x scale, 1-finger touchmove is never preventDefaulted.
    scroller.dispatchEvent(touchEvent([[200, 500]], [], 'touchstart'))
    const unzoomedMove = touchEvent([[200, 380]], [], 'touchmove')
    scroller.dispatchEvent(unzoomedMove)
    expect(unzoomedMove.defaultPrevented).toBe(false)
    expect(content.style.transform).toBe('')
    scroller.dispatchEvent(touchEvent([], [[200, 380]], 'touchend'))

    // 2-finger pinch zooms smoothly from 1x to 2x.
    scroller.dispatchEvent(touchEvent([[150, 400], [250, 400]], [], 'touchstart'))
    expect(onPinchStart).toHaveBeenCalledTimes(1)
    const pinchMove = touchEvent([[100, 400], [300, 400]], [], 'touchmove')
    scroller.dispatchEvent(pinchMove)
    expect(pinchMove.defaultPrevented).toBe(true)
    expect(reader.isGesturing.value).toBe(true)
    expect(content.style.transform).toContain('scale(2)')
    scroller.dispatchEvent(touchEvent([], [[100, 400], [300, 400]], 'touchend'))
    expect(reader.isGesturing.value).toBe(false)
    expect(reader.scale.value).toBeCloseTo(2)
    expect(content.style.getPropertyValue('--he-zoom')).toBe('2')

    // When zoomed, a single continuous 1-finger drag moving vertically then horizontally moves BOTH axes without locking.
    const startY = window.scrollY
    scroller.dispatchEvent(touchEvent([[200, 400]], [], 'touchstart'))
    now += 16
    const verticalMove = touchEvent([[200, 320]], [], 'touchmove')
    scroller.dispatchEvent(verticalMove)
    expect(verticalMove.defaultPrevented).toBe(true)
    expect(window.scrollY).toBeGreaterThan(startY)

    now += 16
    const horizontalMove = touchEvent([[120, 320]], [], 'touchmove')
    scroller.dispatchEvent(horizontalMove)
    expect(horizontalMove.defaultPrevented).toBe(true)
    const matchAfterHoriz = /translate3d\(([-\d.e]+)px,/.exec(content.style.transform)
    expect(matchAfterHoriz).not.toBeNull()
    const panXAfterHoriz = -Number(matchAfterHoriz![1])
    expect(panXAfterHoriz).toBeGreaterThan(0)

    now += 16
    const diagMove = touchEvent([[80, 260]], [], 'touchmove')
    scroller.dispatchEvent(diagMove)
    const yBeforeRelease = window.scrollY
    const panXBeforeRelease = -Number(/translate3d\(([-\d.e]+)px,/.exec(content.style.transform)![1])
    expect(yBeforeRelease).toBeGreaterThan(startY + 80)
    expect(panXBeforeRelease).toBeGreaterThan(panXAfterHoriz)

    scroller.dispatchEvent(touchEvent([], [[80, 260]], 'touchend'))
    expect(reader.wasGesture()).toBe(true)
    // 2D inertia keeps gliding on both axes.
    paint(); paint()
    expect(window.scrollY).toBeGreaterThan(yBeforeRelease)
    const panXAfterInertia = -Number(/translate3d\(([-\d.e]+)px,/.exec(content.style.transform)![1])
    expect(panXAfterInertia).toBeGreaterThan(panXBeforeRelease)
  })

  it('toggles zoom on double-tap and cleans up listeners', async () => {
    const { reader, onDoubleTap, scroller } = create()
    await nextTick()

    const tap = (x: number, y: number) => {
      scroller.dispatchEvent(touchEvent([[x, y]], [], 'touchstart'))
      scroller.dispatchEvent(touchEvent([], [[x, y]], 'touchend'))
    }
    tap(200, 400)
    now += 100
    tap(202, 401)
    expect(onDoubleTap).toHaveBeenCalledOnce()
    expect(reader.wasDoubleTap()).toBe(true)
    for (let i = 0; i < 120; i++) paint()
    expect(reader.scale.value).toBeCloseTo(2)

    now += 100
    tap(200, 400)
    now += 100
    tap(200, 400)
    for (let i = 0; i < 120; i++) paint()
    expect(reader.scale.value).toBe(1)
  })

  it('saves and restores main scroll container position when entering and exiting webtoon document', async () => {
    const main = document.createElement('main')
    main.id = 'he-main-content'
    main.className = 'main-scroll-container'
    let mainTop = 420
    Object.defineProperty(main, 'scrollTop', {
      get: () => mainTop,
      set: (value: number) => { mainTop = value },
      configurable: true,
    })
    document.body.append(main)
    vi.stubGlobal('scrollY', 24)

    const scrollSpy = vi.fn()
    const { active, viewport, onScroll } = create(scrollSpy)
    expect(document.documentElement.classList.contains('he-webtoon-document')).toBe(true)
    expect(document.querySelector('meta[name=viewport]')?.getAttribute('content')).toContain('maximum-scale=1, user-scalable=no')

    // Simulate scrolling inside the reader and #app { display: none } losing main's scrollTop.
    window.scrollTo(0, 1800)
    mainTop = 0
    window.dispatchEvent(new Event('scroll')); viewport.dispatchEvent(new Event('scroll')); viewport.dispatchEvent(new Event('resize'))
    expect(onScroll).toHaveBeenCalledTimes(3)

    active.value = false; await nextTick()
    expect(document.documentElement.classList.contains('he-webtoon-document')).toBe(false)
    expect(document.querySelector('meta[name=viewport]')?.getAttribute('content')).toBe('width=device-width, initial-scale=1.0')
    expect(scrollSpy).toHaveBeenCalledWith(0, 0)
    expect(window.scrollY).toBe(24)
    expect(mainTop).toBe(420)

    // Simulate layout/viewport drift and verify 2-frame rAF restore locks scrollTop back to 420.
    mainTop = 510
    paint()
    expect(mainTop).toBe(420)
    expect(window.scrollY).toBe(24)
    paint()
    expect(mainTop).toBe(420)
  })

  it('resets zoom on exit and cancels a stale viewport restoration if the reader reopens immediately', async () => {
    const { active, viewport } = create()
    viewport.scale = 3
    active.value = false; await nextTick()
    expect(document.querySelector('meta[name=viewport]')?.getAttribute('content')).toContain('initial-scale=1.0001')
    active.value = true; await nextTick(); paint(); paint()
    expect(document.querySelector('meta[name=viewport]')?.getAttribute('content')).toContain('maximum-scale=1')
    active.value = false; await nextTick(); paint(); paint()
    expect(document.querySelector('meta[name=viewport]')?.getAttribute('content')).toBe('width=device-width, initial-scale=1.0')
  })

  it('cleans up when closed in the same tick as a mode change, before the post-render watcher runs', () => {
    const { active, onScroll, viewport } = create()
    active.value = false
    wrapper!.unmount(); wrapper = undefined
    window.dispatchEvent(new Event('scroll')); viewport.dispatchEvent(new Event('resize'))
    expect(onScroll).not.toHaveBeenCalled()
    expect(document.documentElement.classList.contains('he-webtoon-document')).toBe(false)
    expect(document.querySelector('meta[name=viewport]')?.getAttribute('content')).toBe('width=device-width, initial-scale=1.0')
  })
})
