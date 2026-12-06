import { ref } from 'vue'
import { bd2Url } from './spineStage'
import type { GuestGroup, GuestPoint } from './guestScene'

export type VoiceLanguage = 'ja-JP' | 'ko-KR'
export type GuestPhase = 'click' | 'motion' | 'loop' | 'loop-repeat' | 'success' | 'fail'
type SoundRow = Record<string, string[] | number[] | number>
export interface GuestAudioData {
  points: Record<string, SoundRow>
  events: Record<string, { file?: string; loop?: boolean; languages?: Partial<Record<VoiceLanguage, string>> }>
}
interface Clip { hash: string; loop: boolean }
interface Sound extends Clip { voice: boolean; fallbacks?: Clip[] }
interface Playback { node?: AudioBufferSourceNode }
const phases = { click: 'sound', motion: 'soundMotion', loop: 'longPressLoop', success: 'longPressSuccess', fail: 'longPressFail' }

const voiceSuffix = { 'ja-JP': 'JP', 'ko-KR': 'KR' }
const validHash = (hash: string | undefined): hash is string => typeof hash === 'string' && /^[a-f0-9]{64}$/.test(hash)

function resolveSound(data: GuestAudioData, name: string | undefined, voice: boolean, language: VoiceLanguage, loop = false): Sound[] {
  if (!name) return []
  const entry = data.events[name]
  if (voice) {
    const localizedSound = (locale: VoiceLanguage) => {
      const localized = data.events['event:/Voices/' + name + '_' + voiceSuffix[locale]]
      const hash = [entry?.languages?.[locale], localized?.languages?.[locale], localized?.file].find(validHash)
      return hash ? { hash, loop: loop || Boolean(entry?.loop ?? localized?.loop) } : undefined
    }
    const defaultSound = validHash(entry?.file) ? { hash: entry.file, loop: loop || Boolean(entry.loop) } : undefined
    const candidates = language === 'ja-JP'
      ? [localizedSound('ja-JP'), localizedSound('ko-KR'), defaultSound]
      : [localizedSound('ko-KR'), defaultSound, localizedSound('ja-JP')]
    const [sound, ...alternatives] = candidates.filter(candidate => candidate !== undefined)
    if (!sound) return []
    const seen = new Set([sound.hash])
    const fallbacks = alternatives.filter(candidate => {
      if (seen.has(candidate.hash)) return false
      seen.add(candidate.hash)
      return true
    })
    return fallbacks.length ? [{ ...sound, voice, fallbacks }] : [{ ...sound, voice }]
  }
  const hash = [entry?.languages?.[language], entry?.languages?.['ko-KR'], entry?.file].find(validHash)
  return hash ? [{ hash, voice, loop: loop || Boolean(entry?.loop) }] : []
}

export function pointSounds(data: GuestAudioData, language: VoiceLanguage, point: GuestPoint, phase: GuestPhase, index: number) {
  const row = data.points[point.group + ':' + point.id]
  if (!row || index < 0) return []
  const repeat = phase === 'loop-repeat'
  const action = repeat ? 'loop' : phase
  const repeatOnAnimation = action === 'loop' && point.hold?.repeatAudioOnLoop === true
  if (repeat && !repeatOnAnimation) return []
  return ['Voice', 'FX'].flatMap(kind => {
    const names = row[phases[action] + kind + 'Name']
    if (!Array.isArray(names)) return []
    const autoIndex = action !== 'click' && action !== 'motion' && row['isLongPress' + kind + 'AutoIndex']
    const raw = names[autoIndex ? 0 : index]
    if (typeof raw !== 'string' || !raw) return []
    const name = autoIndex ? raw + '_' + String(index + 1).padStart(2, '0') : raw
    const flags = row['isLoopLongPressLoop' + (kind === 'FX' ? 'Fx' : kind)]
    const repeatEnabled = action === 'loop' && Array.isArray(flags) && flags[autoIndex ? 0 : index] === 1
    if (repeat && !repeatEnabled) return []
    const sounds = resolveSound(data, name, kind === 'Voice', language, repeatEnabled && !repeatOnAnimation)
    const held = action === 'loop' || (point.drag && action === 'click' && index === 0)
    if (held && !repeatOnAnimation) return sounds
    return sounds.map(sound => ({
      ...sound, loop: false,
      ...(sound.fallbacks && { fallbacks: sound.fallbacks.map(clip => ({ ...clip, loop: false })) }),
    }))
  })
}

export function guestAudio(data: GuestAudioData, language: VoiceLanguage, subtitles: Record<string, string>) {
  const caption = ref('')
  const warning = ref('')
  const abort = new AbortController()
  const buffers = new Map<string, AudioBuffer>()
  const loading = new Map<string, Promise<AudioBuffer>>()
  const active = new Map<boolean, Playback>()
  let context: AudioContext | undefined
  let resuming: Promise<void> | undefined
  let preload = 0
  let loopPhase = false
  let usedBytes = 0

  function unlock() {
    if (abort.signal.aborted || !window.AudioContext) return
    context ??= new AudioContext()
    if (context.state !== 'running' && !resuming) {
      resuming = context.resume().catch(() => {}).finally(() => { resuming = undefined })
    }
  }

  function stopChannel(voice: boolean) {
    const playback = active.get(voice)
    active.delete(voice)
    if (voice) caption.value = ''
    const node = playback?.node
    if (!node) return
    node.onended = null
    node.stop()
    node.disconnect()
  }

  function stop() {
    loopPhase = false
    stopChannel(true)
    stopChannel(false)
  }

  function buffer(hash: string): Promise<AudioBuffer> {
    const cached = buffers.get(hash)
    if (cached) {
      buffers.delete(hash)
      buffers.set(hash, cached)
      return Promise.resolve(cached)
    }
    const pending = loading.get(hash)
    if (pending) return pending
    const task = (async () => {
      if (!window.AudioContext) throw new Error('Web Audio unavailable')
      context ??= new AudioContext()
      const response = await fetch(bd2Url('/bd2/spine/preview/guest-audio/' + hash + '.ogg'), { signal: abort.signal })
      if (!response.ok) throw new Error('Missing guest audio')
      const result = await context.decodeAudioData(await response.arrayBuffer())
      abort.signal.throwIfAborted()
      const bytes = result.length * result.numberOfChannels * 4
      while (usedBytes + bytes > 64 * 1024 * 1024 && buffers.size) {
        const [key, oldest] = buffers.entries().next().value!
        buffers.delete(key)
        usedBytes -= oldest.length * oldest.numberOfChannels * 4
      }
      buffers.set(hash, result)
      usedBytes += bytes
      return result
    })().finally(() => loading.delete(hash))
    loading.set(hash, task)
    return task
  }

  async function playSound(sound: Sound, began: number) {
    stopChannel(sound.voice)
    const playback: Playback = {}
    active.set(sound.voice, playback)
    const current = () => active.get(sound.voice) === playback && !abort.signal.aborted
    let decoded: { clip: AudioBuffer; variant: Clip } | undefined
    for (const variant of [sound, ...(sound.fallbacks ?? [])]) {
      if (!current()) return
      try {
        decoded = { clip: await buffer(variant.hash), variant }
        break
      } catch {
        // Try the next voice configured for this action.
      }
    }
    if (!current()) return
    if (!decoded) {
      warning.value = '部分互动声音未能载入'
      return
    }
    await resuming
    if (!current()) return
    if (!context || context.state !== 'running') return

    const { clip, variant: { hash, loop } } = decoded
    const offset = Math.max(0, (performance.now() - began) / 1000)
    const duration = clip.duration
    if (!duration || (!loop && offset >= duration)) return
    const node = context.createBufferSource()
    node.buffer = clip
    node.loop = loop
    node.connect(context.destination)
    playback.node = node
    if (sound.voice && typeof subtitles[hash] === 'string') caption.value = subtitles[hash]!
    node.onended = () => {
      node.disconnect()
      if (!current()) return
      active.delete(sound.voice)
      if (sound.voice) caption.value = ''
    }
    node.start(context.currentTime, loop ? offset % duration : offset)
  }

  function play(sounds: Sound[], isLoop = false) {
    if (!sounds.length || abort.signal.aborted) return
    stop()
    warning.value = ''
    loopPhase = isLoop || sounds.some(sound => sound.loop || sound.fallbacks?.some(clip => clip.loop))
    const began = performance.now()
    for (const sound of sounds) void playSound(sound, began)
  }

  function gaugeSounds(voice?: string, fx?: string) {
    return [...resolveSound(data, voice, true, language), ...resolveSound(data, fx, false, language)]
  }

  function prepare(group: GuestGroup, points: GuestPoint[]) {
    const current = ++preload
    const hashes = new Set<string>()
    for (const point of points.filter(p => p.group === group.id)) {
      for (const phase of Object.keys(phases) as (keyof typeof phases)[]) {
        const variants = Math.max(1, point.destinations?.length ?? 0, point.animations?.length ?? 0)
        for (let i = 0; i < variants; i++)
          for (const sound of pointSounds(data, language, point, phase, i)) hashes.add(sound.hash)
      }
    }
    for (const motion of group.gauge?.MotionNameByScoreList ?? [])
      for (const sound of gaugeSounds(motion.VoiceSoundEventName, motion.SFXSoundEventName)) hashes.add(sound.hash)
    const queue = hashes.values()
    async function worker() {
      while (current === preload && !abort.signal.aborted) {
        const next = queue.next()
        if (next.done) return
        try { await buffer(next.value) } catch { /* Retry on interaction. */ }
      }
    }
    for (let i = 0; i < Math.min(4, hashes.size); i++) void worker()
  }

  return {
    caption, warning, prepare, unlock, stop,
    endLoop() { if (loopPhase) stop() },
    point(point: GuestPoint, phase: GuestPhase, index: number) {
      const sounds = pointSounds(data, language, point, phase, index)
      if (phase === 'loop-repeat') {
        if (!loopPhase || abort.signal.aborted) return
        const began = performance.now()
        for (const sound of sounds) void playSound(sound, began)
      } else if (phase === 'loop' && point.stopPreviousAudioOnLoop && !sounds.length) {
        stop()
      } else {
        play(sounds, phase === 'loop')
      }
    },
    gauge(voice?: string, fx?: string) { play(gaugeSounds(voice, fx)) },
    close() {
      stop()
      abort.abort()
      buffers.clear()
      if (context) void context.close().catch(() => {})
    },
  }
}
