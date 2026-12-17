<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import axios from 'axios'
import { Focus, Maximize, Minimize, Minus, Pause, Play, Plus, RotateCcw, Volume2, VolumeX } from 'lucide-vue-next'
import { desktopBridge } from '../desktop'
import { UiButton, UiSpinner } from '../components/ui'
import { mountSpine, type Stage } from '../bd2/spineStage'
import { dragFraction, hitTest, library, nextStep, type Action, type Sequence } from './interaction'

const props = defineProps<{ skin: string }>()
const base = library + '/' + props.skin
const files = base + '/files/'
const host = ref<HTMLElement>()
const panel = ref<HTMLElement>()
const marks = ref<SVGGElement>()
const actions = ref<Action[]>([])
const enabled = ref<Record<string, number>>({})
const visible = computed(() => actions.value.filter(a => enabled.value[a.id] ?? !a.hidden))
const names = ref<string[]>([])
const idle = ref('')
const animation = ref('')
const error = ref('')
const caption = ref('')
const muted = ref(false)
const hasVoice = computed(() => actions.value.some(a => a.audio.some(line => line.file)))
const hints = ref(false)
const full = ref(false)
const paused = ref(false)
const ready = ref(false)
const camera = { zoom: 1, x: 0, y: 0 }
const cursor = new Map<string, number>()
let controller: AbortController | undefined
let stage: Stage | undefined
let sequence: Sequence | undefined
let clip: { action?: Action; end: number; direction: number; final: boolean } | undefined
let pointer: { id: number; x: number; y: number; action?: Action; moved: boolean } | undefined
let idleTimer: ReturnType<typeof setTimeout> | undefined
let captionTimer: ReturnType<typeof setTimeout> | undefined
let audio: HTMLAudioElement | undefined

function silence() {
  clearTimeout(captionTimer)
  caption.value = ''
  audio?.pause()
  audio = undefined
}
function speak(action: Action, step: number) {
  silence()
  if (!action.audio.length) return
  const index = action.clicks.length ? step : cursor.get(action.id) || 0
  const line = action.audio[index % action.audio.length]
  if (!line) return
  cursor.set(action.id, index + 1)
  caption.value = line.text
  captionTimer = setTimeout(() => { caption.value = '' }, Math.max(3500, line.text.length * 160))
  if (line.file && !muted.value) {
    audio = new Audio(files + 'voice/' + encodeURIComponent(line.file))
    void audio.play().catch(() => {})
  }
}
function finish(action: Action) {
  Object.assign(enabled.value, action.activation)
  const next = action.idle
  if (!next || !names.value.includes(next.anim)) return
  clearTimeout(idleTimer)
  idleTimer = setTimeout(() => {
    idle.value = next.anim
    stage?.player.animationState.setAnimation(0, idle.value, true)
  }, next.delay)
}
function stopClip() {
  clip = undefined
  animation.value = ''
  stage?.player.animationState.setEmptyAnimation(1, .1)
}
function run(name: string, action?: Action, drag = false) {
  if (!stage) return
  const step = action ? nextStep(action, sequence, performance.now()) : undefined
  sequence = step?.next
  if (action && step) speak(action, step.index)
  else silence()
  if (!names.value.includes(name)) {
    if (action && step?.final) finish(action)
    return
  }
  paused.value = false
  stage.player.play()
  const entry = stage.player.animationState.setAnimation(1, name, false)
  // Drive track 1 by hand so a click sequence can pause at a fraction
  // of the clip, reverse, or follow a drag. Track 0 continues to idle.
  entry.timeScale = 0
  entry.trackTime = (step?.start || 0) * entry.animationEnd
  animation.value = name
  const immediate = action && !action.clicks.length && !drag
  if (immediate) finish(action)
  clip = { action: immediate ? undefined : action, end: (step?.end ?? 1) * entry.animationEnd,
    direction: drag ? 0 : step?.end === 0 ? -1 : 1, final: step?.final ?? true }
}
function tick(current: Stage, delta: number) {
  if (!clip?.direction || !delta) return
  const entry = current.player.animationState.getCurrent(1)
  if (!entry) return
  const remaining = (clip.end - entry.trackTime) * clip.direction
  if (remaining > 0) {
    entry.trackTime += clip.direction * Math.min(delta, remaining)
    return
  }
  if (clip.final) {
    if (clip.action) finish(clip.action)
    stopClip()
  } else clip.direction = 0
}
function draw(current: Stage) {
  const group = marks.value
  if (!group || !host.value) return
  const origin = host.value.getBoundingClientRect()
  const a = current.screen({ x: 0, y: 0 }, origin)
  const b = current.screen({ x: 100, y: 100 }, origin)
  const transform = 'translate(' + a.x + ' ' + a.y + ') scale(' + (b.x - a.x) / 100 + ' ' + (b.y - a.y) / 100 + ')'
  if (group.getAttribute('transform') !== transform) group.setAttribute('transform', transform)
}
function down(event: PointerEvent) {
  if (!stage || pointer || event.button !== 0) return
  const x = event.clientX, y = event.clientY
  const action = hitTest(visible.value, stage.world(x, y))
  pointer = { id: event.pointerId, x, y, action, moved: false }
  host.value?.setPointerCapture(event.pointerId)
  if (action?.drag && action.gesture) run(action.name, action, true)
}
function move(event: PointerEvent) {
  if (!stage || !pointer || event.pointerId !== pointer.id) return
  const dx = event.clientX - pointer.x, dy = event.clientY - pointer.y
  if (Math.hypot(dx, dy) > 5) pointer.moved = true
  const action = pointer.action
  if (action?.drag && action.gesture) {
    const entry = stage.player.animationState.getCurrent(1)
    if (entry && clip?.action === action) entry.trackTime = dragFraction(action, dx, dy).progress * entry.animationEnd
  } else if (pointer.moved) {
    const a = stage.world(pointer.x, pointer.y), b = stage.world(event.clientX, event.clientY)
    camera.x += a.x - b.x
    camera.y += a.y - b.y
    pointer.x = event.clientX
    pointer.y = event.clientY
  }
}
function up(event: PointerEvent) {
  if (!stage || !pointer || event.pointerId !== pointer.id) return
  const { action, x, y, moved } = pointer
  pointer = undefined
  const cancelled = event.type !== 'pointerup'
  if (action?.drag && action.gesture) {
    const { progress, limit } = dragFraction(action, event.clientX - x, event.clientY - y)
    if (!cancelled && progress >= limit && clip?.action === action) clip.direction = 1
    else stopClip()
  } else if (!cancelled && !moved && Math.hypot(event.clientX - x, event.clientY - y) < 7) {
    if (action) run(action.name, action)
    else if (!actions.value.length && stage.hit(stage.world(x, y))) {
      const fallback = names.value.find(n => /^click/i.test(n)) || names.value.find(n => n !== idle.value)
      if (fallback) run(fallback)
    }
  }
}
function zoom(factor: number) {
  camera.zoom = Math.max(.5, Math.min(5, camera.zoom * factor))
}
function reset() {
  Object.assign(camera, { zoom: 1, x: 0, y: 0 })
  clearTimeout(idleTimer)
  enabled.value = {}
  sequence = undefined
  cursor.clear()
  silence()
  stopClip()
  idle.value = names.value.find(n => /^idle$/i.test(n)) || names.value.find(n => /^idle/i.test(n)) || names.value[0] || ''
  if (idle.value) stage?.player.setAnimation(idle.value, true)
  paused.value = false
  stage?.player.play()
}
function playback() {
  paused.value = !paused.value
  if (paused.value) { stage?.player.pause(); silence() }
  else stage?.player.play()
}
function toggleFullscreen() {
  if (full.value) void document.exitFullscreen()
  else void panel.value?.requestFullscreen()
}
function fullscreenChanged() { full.value = document.fullscreenElement === panel.value }
function visibility() {
  if (document.hidden) { silence(); stage?.player.pause() }
  else if (!paused.value) stage?.player.play()
}
async function load() {
  controller?.abort()
  controller = new AbortController()
  const { signal } = controller
  ready.value = false
  error.value = ''
  try {
    const [scene] = await Promise.all([
      axios.get<{ actions: Action[] }>(base + '/scene', { signal }),
      desktopBridge ? undefined : axios.post('/l2d/models/session', null, { signal }),
    ])
    signal.throwIfAborted()
    actions.value = scene.data.actions
    stage = await mountSpine(host.value!, {
      id: props.skin, skeleton_url: files + 'character.json', atlas_url: files + 'character.atlas', runtime: '4.2',
    }, signal, { assetBase: '', camera, frame: tick, draw, error: () => {
      ready.value = false
      silence()
      error.value = '播放中断，请重新加载'
    } })
    signal.throwIfAborted()
    names.value = stage.player.skeleton.data.animations.map(a => a.name)
    actions.value = actions.value.filter(a => names.value.includes(a.name) || a.audio.length || a.idle || Object.keys(a.activation).length)
    if (!names.value.length) throw new Error()
    reset()
    stage.show()
    ready.value = true
  } catch (reason) {
    if (!signal.aborted) {
      stage?.dispose()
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
  controller?.abort()
  clearTimeout(idleTimer)
  silence()
  document.removeEventListener('fullscreenchange', fullscreenChanged)
  document.removeEventListener('visibilitychange', visibility)
})
</script>

<template>
  <div ref="panel" class="stage">
    <div ref="host" class="host" @pointerdown="down" @pointermove="move" @pointerup="up" @pointercancel="up" @lostpointercapture="up" @wheel.prevent="zoom($event.deltaY > 0 ? .9 : 1.1)"></div>
    <svg v-if="hints && ready" class="marks" aria-hidden="true">
      <g ref="marks">
        <g v-for="action in visible" :key="action.id">
          <rect v-for="([x,y,w,h,angle], i) in action.rects" :key="i" :x="-w/2" :y="-h/2" :width="w" :height="h"
            :transform="'translate(' + x + ' ' + y + ') rotate(' + angle + ')'" :class="{ drag: action.drag }" vector-effect="non-scaling-stroke" />
        </g>
      </g>
    </svg>
    <div v-if="error" class="notice" role="alert">{{ error }}<UiButton size="sm" @click="load">重新加载</UiButton></div>
    <div v-else-if="!ready" class="notice" role="status"><UiSpinner :size="18" />正在读取装束</div>
    <template v-else>
      <div class="controls" role="group" aria-label="播放与视角">
        <button type="button" :title="paused ? '播放' : '暂停'" @click="playback"><component :is="paused ? Play : Pause" :size="17" /></button>
        <button v-if="hasVoice" type="button" :title="muted ? '打开语音' : '静音'" @click="muted = !muted; if (muted) silence()"><component :is="muted ? VolumeX : Volume2" :size="17" /></button>
        <button type="button" title="缩小" @click="zoom(.85)"><Minus :size="17" /></button>
        <button type="button" title="放大" @click="zoom(1.18)"><Plus :size="17" /></button>
        <button type="button" title="重置互动和视角" @click="reset"><RotateCcw :size="17" /></button>
        <button v-if="panel?.requestFullscreen" type="button" :title="full ? '退出全屏' : '全屏'" @click="toggleFullscreen"><component :is="full ? Minimize : Maximize" :size="17" /></button>
      </div>
      <p v-if="caption" role="status" class="subtitle">{{ caption }}</p>
      <div class="picker">
        <button v-if="actions.length" type="button" :aria-pressed="hints" @click="hints = !hints"><Focus :size="16" />热区 {{ visible.length }}</button>
        <select aria-label="播放动作" :value="animation" @change="run(($event.target as HTMLSelectElement).value)">
          <option value="" disabled>播放动作</option>
          <option v-for="name in names" :key="name" :value="name">{{ name }}</option>
        </select>
      </div>
      <span v-if="hints" class="legend">蓝色可点击，金色可拖拽</span>
    </template>
  </div>
</template>

<style scoped>
.stage { position: relative; height: clamp(350px, 67dvh, 960px); background: #101216; color: #f3f3f5; overflow: hidden; border-radius: 0 0 12px 12px; isolation: isolate; }
.stage:fullscreen { height: 100%; border-radius: 0; }
.host, .marks, .host :deep(.bd2-spine-layer), .host :deep(.spine-player), .host :deep(canvas) { position: absolute; inset: 0; width: 100%; height: 100%; }
.host { cursor: grab; touch-action: none; }
.host:active { cursor: grabbing; }
.host :deep(.spine-player-error) { display: none; }
.marks { pointer-events: none; }
rect { stroke: #8ccfff; fill: #5ac5ff30; stroke-width: 1.5px; }
rect.drag { fill: #ffb45238; stroke: #ffd392; }
.controls, .picker, .legend, .subtitle { position: absolute; padding: 4px; background: #101216db; border: 1px solid #ffffff26; border-radius: 10px; font-size: .83rem; }
.controls, .picker { display: flex; align-items: center; gap: 2px; }
.controls { top: 12px; right: 12px; }
.picker { bottom: 12px; left: 12px; }
button, select { display: inline-flex; align-items: center; gap: 6px; justify-content: center; border-radius: 6px; padding: 0 9px; height: 35px; }
select { max-width: 39vw; color: inherit; background: #20222c; }
button:hover, button[aria-pressed=true] { background: #ffffff27; }
.legend { bottom: 68px; left: 12px; padding: 5px 9px; pointer-events: none; }
.subtitle { width: max-content; max-width: 88%; left: 50%; transform: translateX(-50%); bottom: 106px; padding: 7px 14px; text-align: center; pointer-events: none; }
.notice { display: flex; flex-wrap: wrap; align-items: center; justify-content: center; gap: 12px; position: absolute; inset: 0; padding: 16px; font-size: .88rem; }
@media (max-width: 800px) { .stage { height: clamp(300px, 53dvh, 620px); } }
</style>
