import { afterEach, describe, expect, it, vi } from 'vitest'
import { guestAudio, pointSounds, type GuestAudioData } from '../bd2/guestAudio'
import type { GuestPoint } from '../bd2/guestScene'

const jp = '1'.repeat(64), kr = '2'.repeat(64), fx = '3'.repeat(64)
const point: GuestPoint = { group: 1, id: 2, key: 'p', tool: 0, bone: 'handle', corners: [], drag: true }
const data: GuestAudioData = {
  points: { '1:2': {
    soundVoiceName: ['Common/one'], soundFXName: ['fx'],
    longPressLoopFXName: ['loop'], isLongPressFXAutoIndex: 1, isLoopLongPressLoopFx: [1],
  } },
  events: {
    'Common/one': { file: jp, languages: { 'ja-JP': jp, 'ko-KR': kr } },
    fx: { file: fx }, loop_02: { file: fx },
  },
}
afterEach(() => vi.unstubAllGlobals())

describe('guest audio', () => {
  it('matches language maps, native FMOD paths, and destination-indexed loops', () => {
    expect(pointSounds(data, 'ja-JP', point, 'click', 0).map(s => s.hash)).toEqual([jp, fx])
    expect(pointSounds(data, 'ko-KR', point, 'click', 0).map(s => s.hash)).toEqual([kr, fx])
    const older = { ...data, events: { 'event:/Voices/Common/one_KR': { file: kr } } }
    expect(pointSounds(older, 'ja-JP', point, 'click', 0).map(s => s.hash)).toEqual([kr])
    expect(pointSounds(data, 'ja-JP', point, 'loop', 1)).toEqual([{ hash: fx, loop: true, voice: false }])
    expect(pointSounds(data, 'ja-JP', point, 'fail', 1)).toEqual([])
  })

  it('prefers a Japanese voice alias to the default file and falls back by action', () => {
    const legacy = { ...data, events: {
      'Common/one': { file: kr },
      'event:/Voices/Common/one_JP': { file: jp },
    } }
    expect(pointSounds(legacy, 'ja-JP', point, 'click', 0).map(sound => sound.hash)).toEqual([jp])
    expect(pointSounds(legacy, 'ko-KR', point, 'click', 0).map(sound => sound.hash)).toEqual([kr])

    const invalidJapanese = { ...legacy, events: {
      'Common/one': { file: kr, languages: { 'ja-JP': 'invalid' } },
    } }
    expect(pointSounds(invalidJapanese, 'ja-JP', point, 'click', 0).map(sound => sound.hash)).toEqual([kr])
  })

  it('starts both sounds together and clears the verified caption with its voice', async () => {
    const started: number[] = []
    const nodes: { onended?: () => void }[] = []
    class Context {
      state = 'running'
      currentTime = 12.5
      decodeAudioData = async () => ({ duration: 2, length: 48000, numberOfChannels: 1 })
      close = async () => {}
      createBufferSource() {
        const node = { onended: undefined, start: (when: number) => started.push(when), stop() {}, connect() {}, disconnect() {} }
        nodes.push(node)
        return node
      }
    }
    vi.stubGlobal('AudioContext', Context)
    vi.stubGlobal('fetch', vi.fn(async () => new Response(new Uint8Array([1]))))
    const player = guestAudio(data, 'ja-JP', { [jp]: '测试字幕' })
    player.point(point, 'click', 0)
    await vi.waitFor(() => expect(started).toEqual([12.5, 12.5]))
    expect(player.caption.value).toBe('测试字幕')
    nodes[0]?.onended?.()
    expect(player.caption.value).toBe('')
    player.close()
  })
})
