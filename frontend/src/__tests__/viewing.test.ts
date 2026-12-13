import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { effectScope, ref, shallowRef } from 'vue'
import { useViewing } from '../composables/useViewing'
import type { Media } from '../types'

vi.mock('../auth', () => ({ authIdentity: () => 'user', authHeaders: () => ({}) }))
vi.mock('../utils/assistantApi', () => ({ newClientRequestId: () => 'visit' }))
const rules = { video_seconds: 60, video_percent: 30, manga_seconds: 60, manga_pages: 3, idle_seconds: 180, merge_minutes: 30 }
let scope = effectScope()
const reports: { active_ms: number; pages: number }[] = []
const advance = (ms: number) => vi.advanceTimersByTimeAsync(ms)
beforeEach(() => {
  vi.useFakeTimers()
  scope = effectScope()
  reports.length = 0
  vi.stubGlobal('fetch', vi.fn(async (_: string, init: RequestInit) => {
    if (init.body) reports.push(JSON.parse(String(init.body)))
    return { ok: true, json: async () => ({ rules, accepted: true }) }
  }))
})
afterEach(() => { scope.stop(); vi.restoreAllMocks(); vi.useRealTimers(); vi.unstubAllGlobals() })

function track(kind: Media['media_type'], pages = () => [] as number[]) {
  const media = ref({ id: 1, media_type: kind, duration: 10, page_count: 20 } as Media)
  const player = Object.assign(new EventTarget(), { paused: true, ended: false, readyState: 4, playbackRate: 1, currentTime: 0, seeking: false })
  scope.run(() => useViewing(media, shallowRef(player as unknown as HTMLVideoElement), pages, ref(20)))
  return player
}
it('ignores images and audio entirely', async () => {
  track('image')
  track('audio')
  await advance(65000)
  expect(fetch).not.toHaveBeenCalled()
})
it('ignores paused, buffering, seeking and hidden time, counts real playback on short videos', async () => {
  const player = track('video')
  let hidden = false
  vi.spyOn(document, 'hidden', 'get').mockImplementation(() => hidden)
  const play = async () => {
    for (let i = 0; i < 16; i++) { player.currentTime += 0.25; await advance(250) }
  }
  await play()
  player.paused = false
  player.readyState = 2
  await play()
  player.readyState = 4
  player.seeking = true
  await play()
  player.seeking = false
  hidden = true
  await play()
  hidden = false
  await advance(250)
  player.currentTime += 200
  await advance(250)
  expect(reports).toHaveLength(0)
  await play()
  expect(reports).toEqual([{ active_ms: 3000, pages: 0, visit: 'visit', duration: 10 }])
})
it('requires distinct displayed pages as well as active time and stops on idle', async () => {
  let pages: number[] = []
  track('manga', () => pages)
  await advance(65000)
  pages = [0, 1]
  await advance(61000)
  expect(reports).toHaveLength(0)
  pages = [1, 2]
  await advance(500)
  expect(reports[0]).toMatchObject({ pages: 3, active_ms: 61500 })
  await advance(182000)
  const count = reports.length
  await advance(30000)
  expect(reports).toHaveLength(count)
})

it('reports the completion promptly on a natural crossing but not a seek', async () => {
  const player = track('video')
  player.paused = false
  await advance(250)
  for (let i = 0; i < 16; i++) { player.currentTime += 0.25; await advance(250) }
  expect(reports).toHaveLength(1)
  player.dispatchEvent(new Event('seeking'))
  player.currentTime = 9.8
  player.dispatchEvent(new Event('seeked'))
  await advance(500)
  expect(reports.some(row => 'completed' in row)).toBe(false)
  player.currentTime = 9.25
  player.dispatchEvent(new Event('playing'))
  player.currentTime = 9.5
  await advance(250)
  expect(reports.at(-1)).toMatchObject({ completed: true })
})

it('only completes qualified manga when the last page is displayed', async () => {
  let pages = [0, 1]
  track('manga', () => pages)
  await advance(15000)
  pages = [2]
  await advance(45500)
  expect(reports.some(row => 'completed' in row)).toBe(false)
  pages = [19]
  await advance(500)
  expect(reports.at(-1)).toMatchObject({ completed: true })
})
