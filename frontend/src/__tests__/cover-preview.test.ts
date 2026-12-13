import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount } from '@vue/test-utils'
import MediaCard from '../components/MediaCard.vue'
import MediaViewCard from '../components/MediaViewCard.vue'
import type { Media } from '../types'

const video = { id: 17, media_type: 'video', duration: 120, progress: 31, extension: '.mp4', title: '预览', file_size: 1024 } as Media
const mounted: { unmount: () => void }[] = []
function card(media = video) {
  const wrapper = mount(MediaCard, { props: { media }, attachTo: document.body })
  mounted.push(wrapper)
  return wrapper
}
const enter = (element: Element, pointerType = 'mouse') =>
  element.dispatchEvent(new PointerEvent('pointerenter', { pointerType }))
const leave = (element: Element) => element.dispatchEvent(new PointerEvent('pointerleave'))
let reduced = false
beforeEach(() => {
  reduced = false
  vi.useFakeTimers()
  vi.spyOn(window, 'matchMedia').mockImplementation(q => ({ matches: q.includes('reduced-motion') ? reduced : true }) as MediaQueryList)
  vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue()
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {})
  vi.spyOn(HTMLMediaElement.prototype, 'load').mockImplementation(() => {})
})
afterEach(() => {
  mounted.splice(0).forEach(wrapper => wrapper.unmount())
  vi.restoreAllMocks()
  vi.useRealTimers()
})

describe('video cover preview', () => {
  it('waits before creating a player, resumes silently and stops on pointer exit', () => {
    const wrapper = card()
    const frame = wrapper.get('.he-media-card__frame').element
    enter(frame)
    vi.advanceTimersByTime(300)
    expect(wrapper.find('video').exists()).toBe(false)
    vi.advanceTimersByTime(60)
    const player = wrapper.get('video').element as HTMLVideoElement
    expect(player.muted).toBe(true)
    expect(player.src).toContain('/stream/17')
    expect(player.play).toHaveBeenCalledTimes(1)
    Object.defineProperty(player, 'duration', { value: 120 })
    Object.defineProperty(player, 'videoWidth', { value: 640 })
    player.dispatchEvent(new Event('loadedmetadata'))
    expect(player.currentTime).toBe(31)
    player.dispatchEvent(new Event('playing'))
    expect(frame.classList.contains('is-previewing')).toBe(true)
    player.currentTime = 44
    player.dispatchEvent(new Event('timeupdate'))
    expect(player.currentTime).toBe(31)
    expect(video.progress).toBe(31)
    leave(frame)
    expect(player.pause).toHaveBeenCalled()
    expect(player.hasAttribute('src')).toBe(false)
    expect(wrapper.find('video').exists()).toBe(false)
    expect(frame.classList.contains('is-previewing')).toBe(false)
  })

  it('ignores rapid passes, non-video, missing, touch and reduced motion', () => {
    const frame = card().get('.he-media-card__frame').element
    enter(frame)
    leave(frame)
    enter(frame, 'touch')
    enter(card({ ...video, media_type: 'image' }).get('.he-media-card__frame').element)
    enter(card({ ...video, is_missing: true }).get('.he-media-card__frame').element)
    reduced = true
    enter(frame)
    vi.advanceTimersByTime(600)
    expect(HTMLMediaElement.prototype.play).not.toHaveBeenCalled()
  })

  it('plays only one preview and restores the poster on error, scroll, click or unmount', async () => {
    const first = card()
    const frame = first.get('.he-media-card__frame').element
    const list = mount(MediaViewCard, { props: { mode: 'list', media: { ...video, id: 18 } }, attachTo: document.body })
    mounted.push(list)
    const hover = (el: Element) => { enter(el); vi.advanceTimersByTime(400) }
    hover(frame)
    hover(list.element)
    expect(first.find('video').exists()).toBe(false)
    expect(list.get('video').attributes('src')).toContain('/stream/18')
    await list.get('video').trigger('error')
    expect(list.find('video').exists()).toBe(false)
    hover(frame)
    document.dispatchEvent(new Event('scroll'))
    expect(first.find('video').exists()).toBe(false)
    hover(list.element)
    await list.get('button').trigger('click')
    expect(list.emitted('open')).toHaveLength(1)
    expect(list.find('video').exists()).toBe(false)
    hover(frame)
    await first.setProps({ media: { ...video, id: 33 } })
    expect(first.find('video').exists()).toBe(false)
    hover(frame)
    const player = first.get('video').element
    first.unmount()
    mounted.shift()
    expect(player.hasAttribute('src')).toBe(false)
  })
})
