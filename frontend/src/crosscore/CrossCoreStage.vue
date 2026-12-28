<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import axios from 'axios'
import { Check, Focus, ListVideo, Maximize, Minimize, Minus, Move, Pause, Scan, Play, Plus, RotateCcw, Volume2, VolumeX } from 'lucide-vue-next'
import { desktopBridge } from '../desktop'
import { UiButton, UiSpinner } from '../components/ui'
import { mountSpine, type Stage } from '../bd2/spineStage'
import { entryIdle, hitTest, library, tapClips, transitionClip, type Action, type SceneSwitch } from './interaction'
import { Playback } from './playback'
import Challenge, { challengeKind } from './Challenge.vue'
import { measureWindow, prefabWindow, tipActions } from './framing'

const props = defineProps<{ skin: string; resume?: string; voiceReady?: boolean; still?: boolean }>()
const emit = defineEmits<{ played: [id: string] }>()
type Track = { file: string; category: string; text: string }
type Scene = { model?: string; intro?: Action; tracks?: Track[]; ui?: { pos: number[]; scale: number }; actions: Action[]; voices?: Action['audio']; scenes?: string[]; asmrScene?: string; tipSwitch?: SceneSwitch & { tip: number } }
const currentId = ref(props.skin)
const scenes = ref<string[]>([])
const asmrScene = ref<string>()
const switching = ref(false)
let loadingScene: AbortController | undefined
const host = ref<HTMLElement>()
const panel = ref<HTMLElement>()
const marks = ref<SVGGElement>()
const actions = ref<Action[]>([])
const visible = ref<Action[]>([])
const names = ref<string[]>([])
const idle = ref('')
const animation = ref('')
const error = ref('')
const caption = ref('')
const muted = ref(false)
const tracks = ref<Track[]>([])
const selectedTrack = ref('')
const player = ref<HTMLAudioElement>()
const activeTrack = computed(() => tracks.value.find(t => t.file === selectedTrack.value))
const voices = ref<Action['audio']>([])
const hasVoice = computed(() => !!voices.value.length || actions.value.some(a => a.audio.some(line => line.file)))
const hints = ref(false)
const full = ref(false)
const paused = ref(false)
const ready = ref(false)
const adjusting = ref(false)
const preview = ref(false)
const camera = ref({ zoom: 1, x: 0, y: 0 })
const fallback = ref<string[]>([])
const legend = computed(() => {
  if (fallback.value.length) return scenes.value.length > 1
    ? '推测触点，绿色切换场景，蓝色播放动作' : '蓝色为推测触点，点击其他位置轮播动作'
  return scenes.value.length > 1 ? '蓝色可点击，金色可拖拽，绿色切换场景' : '蓝色可点击，金色可拖拽'
})
const canTapAnywhere = computed(() => !adjusting.value && (fallback.value.length > 0 || (!actions.value.length && voices.value.length > 0)))
const viewKey = 'he-crosscore-view:' + props.skin
let tapIndex = 0
const cursor = new Map<string, number>()
let controller: AbortController | undefined
let stage: Stage | undefined
let pointer: { id: number; x: number; y: number; action?: Action; moved: boolean } | undefined
let captionTimer: ReturnType<typeof setTimeout> | undefined
let audio: HTMLAudioElement | undefined

function silence() {
  player.value?.pause()
  stopDialogue()
}
function stopDialogue() {
  clearTimeout(captionTimer)
  caption.value = ''
  audio?.pause()
  audio = undefined
}
function speak(action?: Action, step?: number) {
  silence()
  const bound = action?.audio.length ? action : undefined
  const lines = bound?.audio ?? voices.value
  if (!lines.length) return
  const key = bound?.id ?? 'general'
  const index = step !== undefined && step >= 0 ? step : cursor.get(key) || 0
  const line = lines[index % lines.length]
  if (!line) return
  cursor.set(key, index + 1)
  caption.value = line.text
  captionTimer = setTimeout(() => { caption.value = '' }, Math.max(3500, line.text.length * 160))
  if (line.file && !muted.value) {
    audio = new Audio(library + '/' + currentId.value + '/files/voice/' + encodeURIComponent(line.file))
    const playing = audio
    void playing.play().catch(() => {
      if (audio === playing && !caption.value) {
        caption.value = '语音播放失败'
        clearTimeout(captionTimer)
        captionTimer = setTimeout(() => { caption.value = '' }, 2500)
      }
    })
  }
}
let playbackState: ReturnType<typeof createPlayback> | undefined
let intro: Action | undefined
let gameKind = ''
const game = ref('')
const challenge = ref<InstanceType<typeof Challenge>>()
const held = ref<{ action: Action; x: number; y: number }>()
const removed = new Map<string, string[]>()
let lens: Stage | undefined
let longPress: ReturnType<typeof setTimeout> | undefined
let switchingClipDone: (() => void) | undefined

function showZones() {
  const state = playbackState
  if (!state) return
  animation.value = state.current
  const zones = actions.value.filter(a => state.visible(a))
  if (zones.length !== visible.value.length || zones.some((a, i) => visible.value[i] !== a)) visible.value = zones
}

function createPlayback(current: Stage) {
  const { animationState: spine, skeleton } = current.player
  const events: string[] = []
  type Cue = { time: number; data: { name: string } }
  const timelines = new Map<number, { last: number; cues: Cue[] }>()
  const state = new Playback(actions.value, names.value, {
    start(track, name, instant) {
      const entry = spine.setAnimation(track, name, false)
      entry.timeScale = 0
      entry.mixDuration = instant ? 0 : .2
      // Some clips consist of a single frame-zero event. A callback during
      // Spine's next apply would miss clips cleared in this same update.
      const cues = entry.animation?.timelines.flatMap(t => (t as { events?: Cue[] }).events ?? []) ?? []
      timelines.set(track, { last: -1, cues })
      return entry.animationEnd
    },
    pose(track, time, alpha) {
      const entry = spine.getCurrent(track)
      if (!entry) return
      const line = timelines.get(track)
      if (line) {
        for (const cue of line.cues) {
          if (cue.time > line.last && cue.time <= time + 1e-6) events.push(cue.data.name)
        }
        line.last = time + 1e-6
      }
      entry.trackTime = time
      entry.alpha = alpha
    },
    clear(track, fade) {
      timelines.delete(track)
      if (fade) spine.setEmptyAnimation(track, fade)
      else {
        spine.clearTrack(track)
        skeleton.setToSetupPose()
      }
    },
    idle(name) {
      idle.value = name
      spine.setAnimation(0, name, true)
    },
    voice(action, index) {
      if (action.audio.length) speak(action, index)
      else if (!action.type && fallback.value.includes(action.name)) speak()
    },
    scene(action) { void switchScene(action.switch!.target, action) },
    complete(id) {
      challenge.value?.complete(id)
      if (switching.value && !state.busy) switchingClipDone?.()
    },
  })
  return Object.assign(state, {
    drain() {
      for (const name of events.splice(0)) {
        const trigger = /^Trigger[Il]ndex_(\d+)$/.exec(name)
        if (trigger) state.trigger(trigger[1]!)
        else if (/^SpineUI$/i.test(name) && !switching.value && gameKind) {
          game.value = game.value ? '' : gameKind
        }
      }
    },
  })
}

function tick(delta: number) {
  if (paused.value || document.hidden || !playbackState) return
  playbackState.tick(delta)
  playbackState.drain()
  challenge.value?.tick(delta)
  showZones()
}

function posed(current: Stage) {
  for (const slots of removed.values()) {
    for (const name of slots) {
      const slot = current.player.skeleton.findSlot(name)
      if (slot) slot.color.a = 0
    }
  }
}

function restoreProp(a: Action) {
  for (const name of removed.get(a.id) ?? []) {
    const slot = stage?.player.skeleton.findSlot(name)
    if (slot) slot.color.a = 1
  }
  removed.delete(a.id)
}

function beginProp(a: Action) {
  if (!pointer || !stage || !a.object || !playbackState?.beginDrag(a)) return
  const [x, y] = a.object.rect
  const pos = a.object.layer ? stage.world(pointer.x, pointer.y) : { x, y }
  held.value = { action: a, x: pos.x, y: pos.y }
  removed.set(a.id, a.object.slots)
  if (a.object.layer && lens) {
    const entry = lens.player.animationState.getCurrent(0)
    if (entry) entry.trackTime = stage.player.animationState.getCurrent(0)?.trackTime ?? 0
    lens.player.canvas.style.visibility = ''
    lens.player.play()
    lens.show()
  }
}

function drop(cancelled: boolean) {
  if (!held.value) return
  const { action, x, y } = held.value
  const prop = action.object!
  const target = prop.targets.find(([tx, ty]) => Math.hypot(tx - x, ty - y) < prop.radius)
  if (cancelled || target || prop.layer) restoreProp(action)
  if (!cancelled && target) playbackState?.play({ ...action, name: target[2], object: undefined }, 'force')
  if (prop.layer && lens) {
    lens.player.pause()
    lens.player.canvas.style.visibility = 'hidden'
  }
  held.value = undefined
}

function draw(current: Stage) {
  const group = marks.value
  if (!group || !host.value) return
  const origin = host.value.getBoundingClientRect()
  const a = current.screen({ x: 0, y: 0 }, origin)
  const b = current.screen({ x: 100, y: 100 }, origin)
  if (lens && held.value?.action.object?.layer) {
    const { x, y, action } = held.value
    const [, , w, h] = action.object!.rect
    const p = current.screen({ x: x - w / 2, y: y + h / 2 }, origin)
    const q = current.screen({ x: x + w / 2, y: y - h / 2 }, origin)
    const style = lens.player.canvas.style
    style.maskPosition = p.x + 'px ' + p.y + 'px'
    style.maskSize = (q.x - p.x) + 'px ' + (q.y - p.y) + 'px'
  }
  const transform = 'translate(' + a.x + ' ' + a.y + ') scale(' + (b.x - a.x) / 100 + ' ' + (b.y - a.y) / 100 + ')'
  if (group.getAttribute('transform') !== transform) group.setAttribute('transform', transform)
}
function down(event: PointerEvent) {
  if (!stage || !ready.value || switching.value || game.value || pointer || event.button !== 0 || !event.isPrimary) return
  if (!adjusting.value && playbackState?.entering) {
    playbackState.skipIntro()
    stopDialogue()
    showZones()
    return
  }
  const x = event.clientX, y = event.clientY
  const action = adjusting.value ? undefined : hitTest(visible.value, stage.world(x, y))
  pointer = { id: event.pointerId, x, y, action, moved: false }
  host.value?.setPointerCapture(event.pointerId)
  if (!action) return
  if (paused.value) playback()
  if (action.object && !removed.has(action.id)) {
    if (action.gesture === 6) longPress = setTimeout(() => beginProp(action), 300)
    else beginProp(action)
  } else if (action.drag && action.gesture && !playbackState?.beginDrag(action)) pointer.action = undefined
}

function move(event: PointerEvent) {
  if (!stage || !pointer || event.pointerId !== pointer.id) return
  const dx = event.clientX - pointer.x, dy = event.clientY - pointer.y
  if (Math.hypot(dx, dy) > 5) pointer.moved = true
  const action = pointer.action
  if (action?.drag && action.gesture) {
    playbackState?.drag(action, dx, dy)
  } else if (held.value || (adjusting.value && pointer.moved)) {
    const a = stage.world(pointer.x, pointer.y), b = stage.world(event.clientX, event.clientY)
    if (held.value) {
      held.value.x += b.x - a.x
      held.value.y += b.y - a.y
    } else {
      camera.value.x += a.x - b.x
      camera.value.y += a.y - b.y
    }
  } else return
  pointer.x = event.clientX
  pointer.y = event.clientY
}

function cancelPointer() {
  clearTimeout(longPress)
  if (pointer?.action?.drag) playbackState?.release(pointer.action, true)
  drop(true)
  pointer = undefined
}

function up(event: PointerEvent) {
  if (!stage || !pointer || event.pointerId !== pointer.id) return
  if (event.type !== 'pointerup') return cancelPointer()
  clearTimeout(longPress)
  move(event)
  const { action, moved } = pointer
  pointer = undefined
  if (adjusting.value) return
  if (held.value) drop(!moved && !action?.object?.layer)
  else if (action?.object && removed.has(action.id)) {
    restoreProp(action)
    if (action.name) playbackState?.play(action, 'force')
  } else if (action?.drag && action.gesture) playbackState?.release(action)
  else if (!action?.object && !moved) tap(action)
  showZones()
}

function tap(action?: Action) {
  if (switching.value || game.value) return
  if (action) playbackState?.play(action)
  else if (fallback.value.length) {
    const name = fallback.value[tapIndex++ % fallback.value.length]!
    previewClip(name)
  } else if (!actions.value.length && voices.value.length) speak()
  showZones()
}

function previewClip(name: string) {
  if (paused.value) playback()
  if (name === 'in') playbackState?.resetTracks(actions.value.filter(a => !a.inIgnore).map(a => Number(a.id)))
  const item = name === 'in' ? intro : actions.value.find(a => a.subAction && a.name === name)
  playbackState?.play(item ?? { id: 'preview', name, audio: [], activation: {}, clicks: [], gesture: 0,
    hidden: false, timeout: 0, rects: [] }, 'force')
  showZones()
}

function zoom(factor: number) {
  camera.value.zoom = Math.max(.4, Math.min(8, camera.value.zoom * factor))
}
function wheel(event: WheelEvent) {
  if (!adjusting.value || !event.deltaY) return
  event.preventDefault()
  zoom(event.deltaY > 0 ? .9 : 1.1)
}
function resetView() {
  Object.assign(camera.value, { zoom: 1, x: 0, y: 0 })
}
function restoreView() {
  resetView()
  try {
    const { x, y, zoom } = JSON.parse(localStorage.getItem(viewKey) || '{}')
    if ([x, y, zoom].every(Number.isFinite) && zoom >= .4 && zoom <= 8) {
      Object.assign(camera.value, { x, y, zoom })
    }
  } catch { /* Storage may be unavailable. */ }
}
function toggleAdjustment() {
  cancelPointer()
  preview.value = false
  adjusting.value = !adjusting.value
  if (!adjusting.value) {
    try { localStorage.setItem(viewKey, JSON.stringify(camera.value)) } catch { /* Session only. */ }
  }
}
function reset() {
  tapIndex = 0
  cancelPointer()
  removed.clear()
  game.value = ''
  cursor.clear()
  silence()
  stage?.player.animationState.clearTracks()
  stage?.player.skeleton.setToSetupPose()
  playbackState = stage && createPlayback(stage)
  showZones()
  idle.value = entryIdle(names.value)
  if (idle.value) stage?.player.setAnimation(idle.value, true)
  paused.value = false
  stage?.player.play()
}
function playback() {
  paused.value = !paused.value
  if (paused.value) { cancelPointer(); stage?.player.pause(); silence() }
  else stage?.player.play()
}
function toggleFullscreen() {
  if (full.value) void document.exitFullscreen()
  else void panel.value?.requestFullscreen()
}
function fullscreenChanged() { full.value = document.fullscreenElement === panel.value }
function visibility() {
  if (document.hidden) { cancelPointer(); silence(); stage?.player.pause() }
  else if (!paused.value) stage?.player.play()
}
watch(() => props.voiceReady, async available => {
  const signal = controller?.signal
  if (!available || !signal) return
  try {
    const { data } = await axios.get<Scene>(library + '/' + currentId.value + '/scene', { signal })
    if (signal.aborted) return
    tracks.value = data.tracks ?? []
    voices.value = data.voices ?? []
    for (const action of actions.value) {
      const updated = data.actions.find(item => item.id === action.id)
      if (updated) action.audio = updated.audio
    }
  } catch {
    if (!signal.aborted) caption.value = '语音读取失败，请刷新页面'
  }
})
async function prepare(id: string, signal: AbortSignal, cut = false) {
  const path = library + '/' + id
  let inferred: Action[] = []
  let viewport: Record<string, number> = {}
  const { data } = await axios.get<Scene>(path + '/scene', { signal, timeout: 15000 })
  signal.throwIfAborted()
  const model = await mountSpine(host.value!, {
    id, skeleton_url: path + '/files/character.json', atlas_url: path + '/files/character.atlas', runtime: '4.2',
  }, signal, { assetBase: '', useAtlasPma: true, camera: camera.value,
    frame(current, delta) { if (stage === current) tick(delta) },
    posed(current) { if (stage === current) posed(current) },
    draw(current) { if (stage === current) draw(current) },
    initialViewport(skeleton, runtime) {
      let ui = data.ui
      if (ui && ui.scale < 0) {
        skeleton.scaleX = -Math.abs(skeleton.scaleX)
        skeleton.updateWorldTransform(runtime.Physics.update)
        ui = { ...ui, scale: -ui.scale }
      }
      const mask = measureWindow(skeleton, runtime)
      const linked = !!data.scenes || cut || !!ui && Math.max(skeleton.data.width, skeleton.data.height) * ui.scale > 6000
      const box = mask ?? prefabWindow(skeleton.data, ui, linked)
      if (!box) return { padLeft: '2%', padRight: '2%', padTop: '2%', padBottom: '2%' }
      inferred = tipActions(skeleton.data.animations.map(a => a.name), skeleton.bones, box, data.tipSwitch)
      if (!mask && !linked && !inferred.length && !id.includes('_asmr')) {
        return { padLeft: '2%', padRight: '2%', padTop: '2%', padBottom: '2%' }
      }
      viewport = { x: box.left, y: box.bottom, width: box.right - box.left, height: box.top - box.bottom,
        padLeft: 0, padRight: 0, padTop: 0, padBottom: 0 }
      return viewport
    },
    error(current) {
      if (current !== stage) return
      ready.value = false
      silence()
      error.value = '播放中断，请重新加载'
    },
  })
  signal.throwIfAborted()
  const clips = model.player.skeleton.data.animations.map(a => a.name)
  if (!clips.length) { model.dispose(); throw new Error('empty model') }
  if (!cut) model.player.setAnimation(entryIdle(clips), true)
  model.player.pause()
  const overlay = data.actions.find(a => a.object?.layer)?.object?.layer
  return { id, model, clips, data, inferred, overlay, signal, viewport }
}

type Prepared = Awaited<ReturnType<typeof prepare>>
function activate(next: Prepared, change?: SceneSwitch) {
  const previous = stage
  cancelPointer()
  const steps = playbackState?.snapshot() ?? {}
  lens?.dispose()
  lens = undefined
  intro = next.data.intro
  gameKind = challengeKind(next.data.model ?? next.id)
  stage = next.model
  currentId.value = next.id
  emit("played", next.id)
  scenes.value = next.data.scenes ?? []
  asmrScene.value = next.data.asmrScene
  selectedTrack.value = ''
  tracks.value = next.data.tracks ?? []
  voices.value = next.data.voices ?? []
  names.value = next.clips
  actions.value = next.data.actions.filter(a => a.type || a.switch || names.value.includes(a.name) || a.order?.some(n => names.value.includes(n)) ||
    a.random?.some(([n]) => names.value.includes(n)) || a.audio.length || a.idle || Object.keys(a.activation).length)
  fallback.value = actions.value.some(a => a.rects.length) ? [] : tapClips(names.value, next.inferred)
  if (!actions.value.some(a => a.rects.length)) actions.value.push(...next.inferred)
  reset()
  stage.show()
  previous?.dispose()
  if (next.overlay) {
    const path = library + '/' + next.overlay
    void mountSpine(host.value!, {
      id: next.overlay, skeleton_url: path + '/files/character.json', atlas_url: path + '/files/character.atlas', runtime: '4.2',
    }, next.signal, {
      assetBase: '', useAtlasPma: true, camera: camera.value,
      initialViewport() { return next.viewport },
    }).then(layer => {
      if (stage !== next.model || next.signal.aborted) { layer.dispose(); return }
      lens = layer
      layer.player.setAnimation('idle1', true)
      const style = layer.player.canvas.style
      style.maskImage = 'url("' + library + '/' + next.id + '/files/interaction-phone_mask.png")'
      style.maskRepeat = 'no-repeat'
      if (held.value) layer.show()
      else layer.player.pause()
    }).catch(() => { if (!next.signal.aborted) caption.value = '无法读取放大镜图层' })
  }
  ready.value = true
  if (change?.follow) playbackState?.trigger(change.follow)
  playbackState?.restore(steps, change?.map)
  if (change && gameKind === 'rhythm') game.value = gameKind
  showZones()
  if (document.hidden) stage.player.pause()
}

async function switchScene(target: string, action?: Action) {
  if (!stage || switching.value || !scenes.value.includes(target) || target === currentId.value) return
  if (paused.value) playback()
  const change = action?.switch ?? actions.value.find(a => a.switch?.target === target)?.switch
  const pending = new AbortController()
  const bridge = new AbortController()
  loadingScene = pending
  switching.value = true
  preview.value = false
  cancelPointer()
  if (!action) silence()
  const body = action?.name && playbackState?.busy
    ? new Promise<void>(resolve => { switchingClipDone = resolve }) : undefined
  const timeout = setTimeout(() => pending.abort(), 45000)
  const cutTimeout = setTimeout(() => bridge.abort(), 18000)
  const cancelBridge = () => bridge.abort()
  pending.signal.addEventListener('abort', cancelBridge, { once: true })
  try {
    const [next, cut] = await Promise.all([
      prepare(target, pending.signal),
      change?.via ? prepare(change.via, bridge.signal, true).catch(() => undefined) : undefined,
    ])
    clearTimeout(cutTimeout)
    pending.signal.throwIfAborted()
    const clipName = cut && transitionClip(cut.clips, scenes.value.indexOf(target) < scenes.value.indexOf(currentId.value))
    let tail: Promise<void> | undefined
    const delay = (ms: number) => new Promise<void>(resolve => {
      const timer = setTimeout(resolve, ms)
      pending.signal.addEventListener('abort', () => { clearTimeout(timer); resolve() }, { once: true })
    })
    if (change && change.ms && cut && clipName && !bridge.signal.aborted) {
      const entry = cut.model.player.animationState.setAnimation(0, clipName, false)
      entry.timeScale = entry.animationEnd * 1000 / change.ms
      cut.model.show()
      cut.model.player.play()
      tail = delay(change.ms)
      await delay(change.ms / 2)
    }
    if (body) await Promise.race([body, delay(12000)])
    pending.signal.throwIfAborted()
    const old = controller
    activate(next, change)
    controller = pending
    old?.abort()
    if (tail) await tail
  } catch {
    pending.abort()
    if (loadingScene === pending) {
      if (!paused.value && !document.hidden) stage.player.play()
      silence()
      caption.value = '场景未能加载，已保留原画面，请重试'
      captionTimer = setTimeout(() => { caption.value = '' }, 3800)
    }
  } finally {
    clearTimeout(timeout)
    clearTimeout(cutTimeout)
    pending.signal.removeEventListener('abort', cancelBridge)
    bridge.abort()
    switchingClipDone = undefined
    loadingScene = undefined
    switching.value = false
  }
}

async function load() {
  controller?.abort()
  stage = undefined
  controller = new AbortController()
  const { signal } = controller
  ready.value = false
  error.value = ''
  try {
    if (!desktopBridge) await axios.post('/l2d/models/session', null, { signal })
    if (props.still) {
      const { data } = await axios.get<Scene>(library + '/' + props.skin + '/scene', { signal })
      tracks.value = data.tracks ?? []
      ready.value = true
      emit("played", props.skin)
      return
    }
    restoreView()
    const initial = await prepare(props.resume || props.skin, signal)
    signal.throwIfAborted()
    activate(initial)
  } catch (reason) {
    if (!signal.aborted) {
      controller.abort()
      error.value = axios.isAxiosError(reason) && typeof reason.response?.data?.detail === 'string'
        ? reason.response.data.detail : '装束加载失败，请检查 Spine 4.2 素材和浏览器的 WebGL 支持'
    }
  }
}
onMounted(() => {
  document.addEventListener('fullscreenchange', fullscreenChanged)
  document.addEventListener('visibilitychange', visibility)
  void load()
})
onBeforeUnmount(() => {
  loadingScene?.abort()
  loadingScene = undefined
  controller?.abort()
  cancelPointer()
  lens?.dispose()
  silence()
  document.removeEventListener('fullscreenchange', fullscreenChanged)
  document.removeEventListener('visibilitychange', visibility)
})
</script>

<template>
  <div ref="panel" class="stage">
    <img v-if="still && ready" class="still" :src="library + '/' + skin + '/files/character.png'"
      alt="静态立绘" @error="error = '立绘加载失败'">
    <div v-if="!still" ref="host" class="host" :class="{ adjusting }" :data-animation="animation || idle" :data-scene="currentId" :aria-busy="switching"
      :role="canTapAnywhere ? 'button' : undefined" :tabindex="canTapAnywhere ? 0 : undefined"
      @keydown.enter.prevent="canTapAnywhere && tap()" @keydown.space.prevent="canTapAnywhere && tap()"
      :aria-label="adjusting ? '拖动调整画面位置' : '点击画面互动'" @pointerdown="down" @pointermove="move" @pointerup="up" @pointercancel="up" @lostpointercapture="up" @wheel="wheel"></div>
    <svg v-if="(hints || held) && ready && !adjusting && !switching && !game" class="marks" aria-hidden="true">
      <g ref="marks">
        <g v-for="action in hints ? visible : []" :key="action.id" :data-id="action.id">
          <rect v-for="([x,y,w,h,angle], i) in action.rects" :key="i" :x="-w/2" :y="-h/2" :width="w" :height="h"
            :transform="'translate(' + x + ' ' + y + ') rotate(' + angle + ')'" :class="{ drag: action.drag || action.object, change: action.switch }" :data-target="action.switch?.target" vector-effect="non-scaling-stroke" />
        </g>
        <g v-if="held && held.action.object">
          <circle v-for="[x,y,name] in held.action.object.targets" :key="name" :cx="x" :cy="y" :r="held.action.object.radius"
            stroke="#fff" fill="#25ba9480" stroke-width="2" vector-effect="non-scaling-stroke" />
          <image :href="library + '/' + currentId + '/files/' + (held.action.object.layer ? 'interaction-phone.png' : 'interaction-prop.png')"
            :transform="'translate(' + held.x + ' ' + held.y + ') rotate(' + held.action.object.rect[4] + ') scale(1 -1)'"
            :x="-held.action.object.rect[2]/2" :y="-held.action.object.rect[3]/2"
            :width="held.action.object.rect[2]" :height="held.action.object.rect[3]" />
        </g>
      </g>
    </svg>
    <Challenge v-if="game && !switching && playbackState" ref="challenge" :kind="game" :state="playbackState"
      :paused="paused" @close="game = ''" />
    <div v-if="error" class="notice" role="alert">{{ error }}<UiButton size="sm" @click="load">重新加载</UiButton></div>
    <div v-else-if="!ready" class="notice" role="status"><UiSpinner :size="18" />正在读取装束</div>
    <div v-else-if="switching" class="switching" role="status"><UiSpinner :size="15" />切换场景中</div>
    <template v-else>
      <div class="controls" role="group" aria-label="播放与视角">
        <template v-if="!adjusting && !still">
          <button type="button" :title="paused ? '播放' : '暂停'" @click="playback"><component :is="paused ? Play : Pause" :size="17" /></button>
          <button v-if="hasVoice" type="button" :title="muted ? '打开语音' : '静音'" @click="muted = !muted; audio?.pause()"><component :is="muted ? VolumeX : Volume2" :size="17" /></button>
          <button type="button" title="重置互动" @click="reset"><RotateCcw :size="17" /></button>
        </template>
        <button v-if="!still && !game" type="button" :aria-pressed="adjusting" @click="toggleAdjustment">
          <component :is="adjusting ? Check : Move" :size="16" />{{ adjusting ? '完成' : '调整画面' }}
        </button>
        <button v-if="panel?.requestFullscreen" type="button" :title="full ? '退出全屏' : '全屏'" @click="toggleFullscreen"><component :is="full ? Minimize : Maximize" :size="17" /></button>
      </div>
      <div v-if="tracks.length && !adjusting && !game" class="tracks">
        <select v-model="selectedTrack" aria-label="选听语音" @change="silence">
          <option value="">语音 · {{ tracks.length }}</option>
          <option v-for="(t, i) in tracks" :key="i" :value="t.file">
            {{ i + 1 }} · {{ t.category || t.file }} {{ t.text.slice(0, 24) }}
          </option>
        </select>
        <template v-if="activeTrack">
          <audio :key="activeTrack.file" ref="player" controls autoplay :muted="muted"
            :src="library + '/' + currentId + '/files/voice/' + encodeURIComponent(activeTrack.file)"
            @play="stopDialogue" />
          <p v-if="activeTrack.text">{{ activeTrack.text }}</p>
        </template>
      </div>
      <p v-if="caption" role="status" class="subtitle">{{ caption }}</p>
      <div v-if="adjusting" class="picker" role="group" aria-label="调整画面">
        <span>拖动移位</span>
        <button type="button" title="缩小" :disabled="camera.zoom <= .4" @click="zoom(1 / 1.2)"><Minus :size="17" /></button>
        <output>{{ Math.round(camera.zoom * 100) }}%</output>
        <button type="button" title="放大" :disabled="camera.zoom >= 8" @click="zoom(1.2)"><Plus :size="17" /></button>
        <button type="button" title="还原视角" @click="resetView"><Scan :size="16" />还原</button>
      </div>
      <div v-else-if="!still && !game" class="picker">
        <select v-if="scenes.length > 1" aria-label="切换场景" :value="currentId" @change="switchScene(($event.target as HTMLSelectElement).value)">
          <option v-for="(id, index) in scenes" :key="id" :value="id">{{ id === asmrScene ? 'ASMR 动画' : '场景 ' + (index + 1) }}</option>
        </select>
        <button v-if="actions.length" type="button" :aria-pressed="hints" @click="hints = !hints"><Focus :size="16" />热区 {{ visible.length }}</button>
        <span v-else-if="canTapAnywhere && !preview">点击画面互动</span>
        <button type="button" title="预览动作" :aria-pressed="preview" @click="preview = !preview"><ListVideo :size="17" /></button>
        <select v-if="preview" aria-label="预览动作" :value="animation" @change="previewClip(($event.target as HTMLSelectElement).value)">
          <option value="" disabled>预览动作</option>
          <option v-for="name in names" :key="name" :value="name">{{ name }}</option>
        </select>
      </div>
      <span v-if="hints && !adjusting && !game" class="legend">{{ legend }}</span>
    </template>
  </div>
</template>

<style scoped>
.stage { position: relative; height: clamp(350px, 67dvh, 960px); background: #101216; color: #f3f3f5; overflow: hidden; border-radius: 0 0 12px 12px; isolation: isolate; }
.still { width: 100%; height: 100%; object-fit: contain; }
.tracks { position: absolute; top: 12px; left: 12px; display: grid; gap: 6px; max-width: min(330px, 48%); font-size: .83rem; }
.tracks select { max-width: 100%; min-width: 0; width: fit-content; }
.tracks audio { width: 100%; height: 36px; min-width: 0; }
.tracks:has(audio) { width: 330px; background: #101216eb; border-radius: 10px; padding: 6px; }
.tracks p { max-height: 5em; overflow: auto; padding: 0 6px; }
.stage:fullscreen { height: 100%; border-radius: 0; }
.host, .marks, .host :deep(.bd2-spine-layer), .host :deep(.spine-player), .host :deep(canvas) { position: absolute; inset: 0; width: 100%; height: 100%; }
.host { cursor: pointer; touch-action: none; user-select: none; }
.host:focus-visible { outline: 2px solid #8ccfff; outline-offset: -3px; }
.host.adjusting { cursor: grab; }
.host.adjusting:active { cursor: grabbing; }
.host :deep(.spine-player-error) { display: none; }
.marks { pointer-events: none; }
rect { stroke: #8ccfff; fill: #5ac5ff30; stroke-width: 1.5px; }
rect.drag { fill: #ffb45238; stroke: #ffd392; }
rect.change { fill: #37deaa40; stroke: #68ffc0; }
.switching { position: absolute; bottom: 12px; left: 12px; display: flex; align-items: center; gap: 6px; padding: 8px 12px; border-radius: 8px; background: #101216db; font-size: .83rem; }
.controls, .picker, .legend, .subtitle { position: absolute; padding: 4px; background: #101216db; border: 1px solid #ffffff26; border-radius: 10px; font-size: .83rem; }
.controls, .picker { display: flex; align-items: center; gap: 2px; }
.controls { top: 12px; right: 12px; }
.picker { bottom: 12px; left: 12px; }
.picker span { padding: 0 8px; }
output { min-width: 4ch; font-variant-numeric: tabular-nums; text-align: center; }
button:disabled { opacity: .45; }
button:focus-visible, select:focus-visible { outline: 2px solid #8ccfff; }
button, select { display: inline-flex; align-items: center; gap: 6px; justify-content: center; border-radius: 6px; padding: 0 9px; min-height: 37px; white-space: nowrap; }
select { max-width: 39vw; color: inherit; background: #20222c; }
button:hover, button[aria-pressed=true] { background: #ffffff27; }
.legend { max-width: calc(100% - 24px); bottom: 68px; left: 12px; padding: 5px 9px; pointer-events: none; }
.subtitle { width: max-content; max-width: 88%; left: 50%; transform: translateX(-50%); bottom: 106px; padding: 7px 14px; text-align: center; pointer-events: none; }
.notice { display: flex; flex-wrap: wrap; align-items: center; justify-content: center; gap: 12px; position: absolute; inset: 0; padding: 16px; font-size: .88rem; }
@media (max-width: 800px) {
  .stage { height: clamp(330px, 58dvh, 680px); }
  button { padding: 0 7px; }
  .controls, .picker { max-width: calc(100% - 16px); flex-wrap: wrap; }
  .controls { top: 8px; right: 8px; }
  .tracks { top: 62px; left: 8px; max-width: calc(100% - 16px); }
  .picker { bottom: 8px; left: 8px; }
}
</style>
