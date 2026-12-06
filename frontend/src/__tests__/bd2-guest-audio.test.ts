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

function mockWebAudio() {
  const started: { when: number; clip: number; loop: boolean }[] = []
  const nodes: { onended?: () => void; stop: ReturnType<typeof vi.fn> }[] = []
  class Context {
    state = 'running'
    currentTime = 12.5
    decodeAudioData = async (bytes: ArrayBuffer) => ({
      duration: 2, length: 48000, numberOfChannels: 1, clip: new Uint8Array(bytes)[0]!,
    })
    close = async () => {}
    createBufferSource() {
      const node = {
        buffer: undefined as { clip: number } | undefined,
        loop: false,
        onended: undefined,
        start: (when: number) => started.push({ when, clip: node.buffer!.clip, loop: node.loop }),
        stop: vi.fn(), connect() {}, disconnect() {},
      }
      nodes.push(node)
      return node
    }
  }
  vi.stubGlobal('AudioContext', Context)
  return { started, nodes }
}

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
    const { started, nodes } = mockWebAudio()
    vi.stubGlobal('fetch', vi.fn(async () => new Response(new Uint8Array([1]))))
    const player = guestAudio(data, 'ja-JP', { [jp]: '测试字幕' })
    player.point(point, 'click', 0)
    await vi.waitFor(() => expect(started.map(sound => sound.when)).toEqual([12.5, 12.5]))
    expect(player.caption.value).toBe('测试字幕')
    nodes[0]?.onended?.()
    expect(player.caption.value).toBe('')
    player.close()
  })

  it('plays ready sound effects while a missing Japanese clip falls back to Korean', async () => {
    const { started } = mockWebAudio()
    let finishJapanese!: (response: Response) => void
    const japanese = new Promise<Response>(resolve => { finishJapanese = resolve })
    const request = vi.fn((url: string) => url.endsWith(jp + '.ogg')
      ? japanese : Promise.resolve(new Response(new Uint8Array([url.endsWith(kr + '.ogg') ? 2 : 3]))))
    vi.stubGlobal('fetch', request)
    const player = guestAudio(data, 'ja-JP', { [jp]: '日语字幕', [kr]: '韩语字幕' })

    player.point(point, 'click', 0)
    await vi.waitFor(() => expect(started.map(sound => sound.clip)).toEqual([3]))
    expect(player.caption.value).toBe('')
    finishJapanese(new Response(null, { status: 404 }))
    await vi.waitFor(() => expect(started.map(sound => sound.clip)).toEqual([3, 2]))
    expect(player.caption.value).toBe('韩语字幕')
    expect(player.warning.value).toBe('')
    player.close()
  })

  it('uses the fallback clip’s loop setting only in a phase that allows looping', async () => {
    const { started } = mockWebAudio()
    const localized: GuestAudioData = {
      points: { '1:2': { soundVoiceName: ['Common/loop', 'Common/loop'] } },
      events: {
        'event:/Voices/Common/loop_JP': { file: jp },
        'event:/Voices/Common/loop_KR': { file: kr, loop: true },
      },
    }
    vi.stubGlobal('fetch', vi.fn(async (url: string) => url.endsWith(jp + '.ogg')
      ? new Response(null, { status: 404 }) : new Response(new Uint8Array([2]))))
    const player = guestAudio(localized, 'ja-JP', {})
    player.point(point, 'click', 0)
    await vi.waitFor(() => expect(started.map(sound => sound.loop)).toEqual([true]))
    player.point(point, 'click', 1)
    await vi.waitFor(() => expect(started.map(sound => sound.loop)).toEqual([true, false]))
    player.close()
  })

  it('clears the previous audio on an explicitly silent hold loop and still plays success', async () => {
    const { started, nodes } = mockWebAudio()
    const fixture = {
      ...data,
      points: { '1:2': { ...data.points['1:2'], longPressSuccessFXName: ['done'] } },
      events: { ...data.events, done_01: { file: fx } },
    }
    vi.stubGlobal('fetch', vi.fn(async (url: string) => new Response(new Uint8Array([url.endsWith(jp + '.ogg') ? 1 : 3]))))
    const player = guestAudio(fixture, 'ja-JP', { [jp]: '测试语音' })
    player.point(point, 'click', 0)
    await vi.waitFor(() => expect(started).toHaveLength(2))

    player.point(point, 'loop', 0)
    expect(nodes.every(node => node.stop.mock.calls.length === 0)).toBe(true)
    player.point({ ...point, stopPreviousAudioOnLoop: true }, 'loop', 0)
    expect(nodes.every(node => node.stop.mock.calls.length === 1)).toBe(true)
    expect(player.caption.value).toBe('')
    expect(started).toHaveLength(2)

    player.point(point, 'success', 0)
    await vi.waitFor(() => expect(started).toHaveLength(3))
    expect(started.at(-1)).toMatchObject({ clip: 3, loop: false })
    player.close()
  })

  it('repeats only the flagged one-shot channel and stops it when the hold ends', async () => {
    const { started, nodes } = mockWebAudio()
    const hold = { ...point, hold: { mode: 2, time: 0.5, repeatAudioOnLoop: true } }
    const fixture = { ...data, points: {
      '1:2': { longPressLoopVoiceName: ['Common/one'], longPressLoopFXName: ['fx'], isLoopLongPressLoopFx: [1] },
    } }
    vi.stubGlobal('fetch', vi.fn(async (url: string) => new Response(new Uint8Array([url.endsWith(jp + '.ogg') ? 1 : 3]))))
    const player = guestAudio(fixture, 'ja-JP', { [jp]: '测试语音' })
    player.point(hold, 'loop', 0)
    await vi.waitFor(() => expect(started.map(sound => sound.clip)).toEqual([1, 3]))
    player.point(hold, 'loop-repeat', 0)
    await vi.waitFor(() => expect(started.map(sound => sound.clip)).toEqual([1, 3, 3]))
    expect(started.every(sound => !sound.loop)).toBe(true)
    expect(nodes[0]?.stop).not.toHaveBeenCalled()
    expect(nodes[1]?.stop).toHaveBeenCalledOnce()
    expect(player.caption.value).toBe('测试语音')

    player.endLoop()
    player.point(hold, 'loop-repeat', 0)
    await Promise.resolve()
    expect(nodes[0]?.stop).toHaveBeenCalledOnce()
    expect(nodes[2]?.stop).toHaveBeenCalledOnce()
    expect(player.caption.value).toBe('')
    expect(started).toHaveLength(3)
    player.close()
  })
})
