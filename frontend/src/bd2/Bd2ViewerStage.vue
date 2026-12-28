<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { Eye, EyeOff, Focus, Loader2, Maximize, Minimize, Minus, MousePointer2, Move, Pause, Play, Plus, RotateCcw } from 'lucide-vue-next'
import { UiButton, controlClass } from '../components/ui'
import '@esotericsoftware/spine-player/dist/spine-player.css'
import type { Bd2Mode, GuestSource, SpineSource } from './catalog'
import { guestInteractions, readGuestScene, startGuestPose, type GuestGroup, type GuestScene } from './guestScene'
import { useLibrary } from '../viewer/library'
import { guestAudio, type VoiceLanguage } from './guestAudio'
import { sampleSkill, skillTimeline, type SkillTimeline } from './skillTimeline'
import { bd2Url, mountSpine, originalGuestAnimation, type Point, type Stage } from './spineStage'

const props = defineProps<{
  mode: Bd2Mode
  model: SpineSource | null
  guest: GuestSource | null
  title: string
}>()

const panel = ref<HTMLElement | null>(null)
const shell = ref<HTMLElement | null>(null)
const host = ref<HTMLElement | null>(null)
const loading = ref(true)
const switching = ref(false)
const error = ref('')
const controlsError = ref('')
const playing = ref(true)
const showMarks = ref(false)
const fullView = ref(false)
const fullControlsVisible = ref(false)
const viewportOnly = ref(false)
const hideEffects = ref(false)
const zoom = ref(1)
const adjustingView = ref(false)
const clips = ref<string[]>([])
const skins = ref<string[]>([])
const selectedSkin = ref('')
const displayedAnimation = ref('')
const manualClip = ref('')
const elapsed = ref(0)
const timeline = shallowRef<SkillTimeline | null>(null)
const scene = shallowRef<GuestScene | null>(null)
const guestController = shallowRef<ReturnType<typeof guestInteractions> | null>(null)
const ready = ref(false)
const viewer = useLibrary()
const language = ref<VoiceLanguage>(localStorage.getItem('bd2-guest-language') === 'ko-KR' ? 'ko-KR' : 'ja-JP')
watch(() => viewer?.profile.language, value => { if (value) language.value = value }, { immediate: true })
function saveLanguage() {
  void viewer?.sync({language: language.value, language_at: Date.now()})
}
const soundEnabled = ref(localStorage.getItem('bd2-guest-sound') !== 'off')
const captionsEnabled = ref(localStorage.getItem('bd2-guest-captions') === 'on')
const captions = shallowRef<Record<string, string>>({})
const audio = shallowRef<ReturnType<typeof guestAudio> | null>(null)

function configureAudio() {
  audio.value?.close()
  const data = scene.value?.audio
  audio.value = data?.events && data.points && soundEnabled.value ? guestAudio(data, language.value, captions.value) : null
  if (audio.value && group.value && scene.value) audio.value.prepare(group.value, scene.value.points)
}
watch([language, soundEnabled], () => {
  localStorage.setItem('bd2-guest-language', language.value)
  localStorage.setItem('bd2-guest-sound', soundEnabled.value ? 'on' : 'off')
  configureAudio()
  audio.value?.unlock()
})
watch(captionsEnabled, value => localStorage.setItem('bd2-guest-captions', value ? 'on' : 'off'))
const camera = { zoom: 1, x: 0, y: 0 }
let stage: Stage | null = null
let pose: SpineSource | null = null
let poseRequest: AbortController | undefined
let playbackTime = 0
let publishedAt = 0
let controlsTimer: number | undefined
let pointer: { id: number; origin: Point; last: Point; kind: 'guest' | 'pan' | 'tap'; moved: boolean } | undefined

const group = computed(() => guestController.value?.group.value ?? null)
const currentTool = computed(() => guestController.value?.tool.value ?? 0)
const gauge = computed(() => guestController.value?.gauge.value ?? null)
const score = computed(() => Math.round(guestController.value?.score.value ?? 0))
const cameraControlsVisible = computed(() => props.mode !== 'guest' || adjustingView.value)
const minZoom = computed(() => props.mode === 'guest' ? 0.35 : 0.75)
const maxZoom = computed(() => props.mode === 'guest' ? 10 : 3)
const markers = computed(() => showMarks.value && !adjustingView.value && !switching.value ? guestController.value?.markers.value ?? [] : [])
const skillTime = computed(() => !manualClip.value && props.mode === 'cutscene' && (timeline.value?.duration ?? 0) > 0)
const standingIdle = computed(() => props.model?.animation_aliases?.idle ?? 'idle')
const standingMotion = computed(() => props.model?.animation_aliases?.motion ?? 'motion')
const interactionAvailable = computed(() => props.mode === 'standing'
  && clips.value.includes(standingMotion.value) && clips.value.includes(standingIdle.value))
const effectPattern = /(lighting|effect|glow|shine|spark|particle|flash|aura|blur|_light\b|\blight_)/i

async function requestJson(url: string, signal: AbortSignal) {
  const response = await fetch(bd2Url(url), { signal })
  if (!response.ok) throw new Error('预览配置读取失败')
  return response.json() as Promise<unknown>
}

function explain(reason: unknown, fallback: string) {
  return reason instanceof Error && reason.message ? reason.message : fallback
}

function clearPointer() {
  const active = pointer
  pointer = undefined
  guestController.value?.cancel()
  if (active && shell.value?.hasPointerCapture(active.id)) shell.value.releasePointerCapture(active.id)
}

function cancelUnfocusedGuest() {
  if (pointer?.kind === 'guest') clearPointer()
}

function toggleViewAdjustment() {
  clearPointer()
  adjustingView.value = !adjustingView.value
}

function resetView() {
  Object.assign(camera, { zoom: 1, x: 0, y: 0 })
  zoom.value = 1
  stage?.resetGuestView()
}

function setZoom(value: number) {
  camera.zoom = Math.max(minZoom.value, Math.min(maxZoom.value, value))
  zoom.value = camera.zoom
}

function adjustZoom(factor: number) {
  setZoom(camera.zoom * factor)
}

function fillGuestView() {
  const view = stage?.guestFillView()
  if (!view) return
  camera.x = view.x
  camera.y = view.y
  setZoom(view.zoom)
}

function guestViewAnchor(current: Stage | null) {
  const view = current?.viewGuest()
  if (view) return { view, keepCenter: camera.zoom !== 1 || camera.x !== 0 || camera.y !== 0 }
}

function reloadPoseContent(next: Stage) {
  const data = next.player.skeleton.data
  clips.value = data.animations.map(animation => animation.name)
  if (props.mode === 'cutscene' && props.model?.edition === 'r18' && timeline.value) {
    clips.value = [...new Set(timeline.value.clips.map(clip => clip.name))]
  }
  if (props.mode === 'standing' && props.model?.animation_aliases) {
    const aliases = props.model.animation_aliases
    clips.value = clips.value.filter(name => {
      const alias = aliases[name.replace(/_v[0-9]+$/, '')]
      return !alias || name === alias
    })
  }
  skins.value = data.skins.map(skin => skin.name)
  selectedSkin.value = next.player.skeleton.skin?.name ?? data.defaultSkin?.name ?? ''
  playing.value ? next.player.play() : next.player.pause()
}

function mount(source: SpineSource, signal: AbortSignal, animation?: string) {
  const container = host.value
  if (!container) throw new Error('预览区还未就绪')
  return mountSpine(container, source, signal, {
    camera,
    frame(current, delta) {
      if (stage !== current || props.mode !== 'cutscene' || manualClip.value || !timeline.value) return
      const limit = timeline.value.duration
      playbackTime = Math.min(limit, playbackTime + delta)
      sampleSkill(current.player, timeline.value, playbackTime)
      if (performance.now() - publishedAt >= 55 || playbackTime >= limit) {
        elapsed.value = playbackTime
        publishedAt = performance.now()
      }
      if (limit > 0 && playbackTime === limit && playing.value) {
        // Apply the final sample before freezing the image.
        current.player.animationState.apply(current.player.skeleton)
        current.updateWorld()
        setPlaying(false)
      }
    },
    posed(current, delta) {
      if (stage !== current) return
      guestController.value?.tick(delta)
      if (!hideEffects.value) return
      for (const slot of current.player.skeleton.slots) {
        const name = slot.attachment?.name
        if (name && effectPattern.test(slot.data.name + ' ' + name)) {
          // Both runtimes accept a null attachment although 4.1's declaration omits it.
          Reflect.apply(slot.setAttachment, slot, [null])
        }
      }
    },
    draw(current) {
      if (stage !== current) return
      displayedAnimation.value = current.player.animationState.getCurrent(0)?.animation?.name ?? ''
      if (shell.value && showMarks.value && !adjustingView.value && !switching.value) {
        guestController.value?.draw(shell.value.getBoundingClientRect(), performance.now())
      }
    },
    error(current, reason) {
      if (signal.aborted || stage !== current) return
      error.value = explain(reason, 'Spine 素材加载失败')
      ready.value = false
    },
  }, animation)
}

function useStage(next: Stage, source: SpineSource) {
  const old = stage
  stage = next
  pose = source
  reloadPoseContent(next)
  next.show()
  if (old !== next) old?.dispose()
}

function waitForMotion(name: string, current: Stage, signal: AbortSignal) {
  const { player } = current
  const animation = originalGuestAnimation(player, name)
  if (!animation || animation.duration <= 0) return Promise.resolve()
  return new Promise<void>((resolve, reject) => {
    const entry = player.animationState.setAnimation(0, animation.name, false)
    const timeout = window.setTimeout(done, Math.max(animation.duration * 2200, 1800))
    function clean() {
      entry.listener = {}
      clearTimeout(timeout)
      signal.removeEventListener('abort', abort)
    }
    function done() { clean(); resolve() }
    function abort() { clean(); reject(signal.reason) }
    entry.listener = { complete: done }
    signal.addEventListener('abort', abort, { once: true })
  })
}

async function changePose(next: GuestGroup, motion?: string, reset = false, interaction = false) {
  const item = props.guest
  const config = scene.value
  const controller = guestController.value
  if (!item || !config || !controller) return
  const model = item.poses[next.skeleton || config.skeleton]
  if (!model) return
  poseRequest?.abort()
  const request = new AbortController()
  poseRequest = request
  switching.value = true
  controlsError.value = ''
  clearPointer()
  controller.clear()
  if (!interaction) audio.value?.stop()
  audio.value?.prepare(next, config.points)
  setPlaying(true)
  let replacement: Stage | undefined
  const previous = stage
  try {
    if (motion && previous) await waitForMotion(motion, previous, request.signal)
    request.signal.throwIfAborted()
    if (model !== pose || !previous) replacement = await mount(model, request.signal, next.animation)
    const upcoming = replacement ?? previous
    if (!upcoming) throw new Error('姿势素材未能加载')
    const anchor = reset ? undefined : guestViewAnchor(previous)
    startGuestPose(upcoming.player, next, !reset && Boolean(previous))
    if (replacement) useStage(replacement, model)
    controller.setGroup(next, reset)
    upcoming.frameGuest(next.animation, controller.currentPoints(), anchor)
    if (reset) resetView()
  } catch (reason) {
    if (replacement && replacement !== stage) replacement.dispose()
    if (request.signal.aborted) return
    const oldGroup = controller.group.value
    if (previous && oldGroup) startGuestPose(previous.player, oldGroup, false)
    const message = explain(reason, '姿势素材未能加载')
    if (stage) controlsError.value = message
    else throw reason
  } finally {
    if (poseRequest === request) {
      poseRequest = undefined
      switching.value = false
    }
  }
}

function teardown() {
  clearPointer()
  guestController.value?.clear()
  guestController.value = null
  audio.value?.close()
  audio.value = null
  captions.value = {}
  poseRequest?.abort()
  poseRequest = undefined
  stage?.dispose()
  stage = null
  pose = null
  scene.value = null
  ready.value = false
}

const revision = ref(0)
watch([() => props.mode, () => props.model, () => props.guest, host, revision], async (_, __, cleanup) => {
  if (!host.value) return
  const request = new AbortController()
  cleanup(() => { request.abort(); teardown() })
  teardown()
  adjustingView.value = false
  resetView()
  error.value = ''
  controlsError.value = ''
  displayedAnimation.value = ''
  loading.value = true
  switching.value = false
  playing.value = true
  manualClip.value = ''
  playbackTime = 0
  elapsed.value = 0
  timeline.value = null
  clips.value = []
  skins.value = []
  try {
    if (props.mode === 'guest' && props.guest) {
      const item = props.guest
      const config = readGuestScene(await requestJson(item.config_url, request.signal), item.id, Object.keys(item.poses))
      request.signal.throwIfAborted()
      if (item.subtitles_url) {
        const lines = await requestJson(item.subtitles_url, request.signal).catch(() => null)
        request.signal.throwIfAborted()
        if (lines && typeof lines === 'object') captions.value = Object.fromEntries(
          Object.entries(lines).filter(([hash, line]) => /^[a-f0-9]{64}$/.test(hash) && typeof line === 'string' && line.trim()),
        )
      }
      scene.value = config
      configureAudio()
      guestController.value = guestInteractions(config, () => stage, (next, motion) => {
        void changePose(next, motion, false, true).catch(reason => { controlsError.value = explain(reason, '姿势素材未能加载') })
      }, {
        point: (point, phase, index) => audio.value?.point(point, phase, index),
        gauge: (voice, fx) => audio.value?.gauge(voice, fx),
        endLoop: () => audio.value?.endLoop(),
      })
      await changePose(config.groups[0]!, undefined, true)
    } else if (props.model) {
      const model = props.model
      const timelineInput = model.timeline_url
        ? await requestJson(model.timeline_url, request.signal).catch(() => null)
        : null
      const next = await mount(model, request.signal)
      if (props.mode === 'standing' && next.player.skeleton.data.findAnimation(standingIdle.value)) {
        next.player.setAnimation(standingIdle.value, true)
      }
      request.signal.throwIfAborted()
      if (props.mode === 'cutscene') {
        timeline.value = skillTimeline(next.player, timelineInput)
        if (model.edition === 'r18' && !timeline.value.matched) {
          next.dispose()
          throw new Error('R18 技能时间轴与素材不匹配')
        }
        if (timeline.value.clips[0]) next.player.setViewport(timeline.value.clips[0].name)
      }
      useStage(next, model)
    }
    request.signal.throwIfAborted()
    ready.value = Boolean(stage)
  } catch (reason) {
    if (!request.signal.aborted) error.value = explain(reason, '素材加载失败')
  } finally {
    if (!request.signal.aborted) loading.value = false
  }
}, { immediate: true, flush: 'post' })

function cancelHiddenGesture() {
  if (document.hidden) {
    clearPointer()
    audio.value?.stop()
  }
}

function showFullControls() {
  window.clearTimeout(controlsTimer)
  controlsTimer = undefined
  fullControlsVisible.value = true
}

function hideFullControls(delay = 700) {
  if (!fullView.value || !fullControlsVisible.value || controlsTimer !== undefined) return
  controlsTimer = window.setTimeout(() => {
    controlsTimer = undefined
    fullControlsVisible.value = false
  }, delay)
}

function overFullControls(event: PointerEvent) {
  return event.target instanceof Element && Boolean(event.target.closest('.bd2-camera-controls, .bd2-playback'))
}

function nearFullEdge(event: PointerEvent) {
  const bounds = panel.value?.getBoundingClientRect()
  if (!bounds) return false
  const distance = Math.min(
    event.clientX - bounds.left, bounds.right - event.clientX,
    event.clientY - bounds.top, bounds.bottom - event.clientY,
  )
  return distance >= 0 && distance < 44
}

function moveInFullscreen(event: PointerEvent) {
  if (!fullView.value || event.pointerType === 'touch' || pointer) return
  if (overFullControls(event) || nearFullEdge(event)) showFullControls()
  else hideFullControls()
}

function startFullscreenTouch(event: PointerEvent) {
  if (fullView.value && event.pointerType === 'touch' && overFullControls(event)) showFullControls()
}

function finishFullscreenPointer(event: PointerEvent) {
  if (!fullView.value) return
  if (event.pointerType !== 'touch') {
    moveInFullscreen(event)
  } else if (overFullControls(event) || nearFullEdge(event)) {
    showFullControls()
    hideFullControls(2800)
  }
}

function syncFullscreen() {
  const active = viewportOnly.value || (panel.value !== null && document.fullscreenElement === panel.value)
  if (fullView.value === active) return
  clearPointer()
  fullView.value = active
  window.clearTimeout(controlsTimer)
  controlsTimer = undefined
  if (active) {
    showFullControls()
    hideFullControls(1100)
  } else {
    fullControlsVisible.value = false
  }
}

function exitViewport(event: KeyboardEvent) {
  if (event.key === 'Escape' && viewportOnly.value) {
    viewportOnly.value = false
    syncFullscreen()
  }
}

onMounted(() => {
  window.addEventListener('blur', cancelUnfocusedGuest)
  document.addEventListener('visibilitychange', cancelHiddenGesture)
  document.addEventListener('fullscreenchange', syncFullscreen)
  document.addEventListener('keydown', exitViewport)
})
onBeforeUnmount(() => {
  window.removeEventListener('blur', cancelUnfocusedGuest)
  document.removeEventListener('visibilitychange', cancelHiddenGesture)
  document.removeEventListener('fullscreenchange', syncFullscreen)
  document.removeEventListener('keydown', exitViewport)
  window.clearTimeout(controlsTimer)
  teardown()
})

function setPlaying(value: boolean) {
  playing.value = value
  if (value) stage?.player.play()
  else {
    clearPointer()
    audio.value?.stop()
    stage?.player.pause()
  }
}

function togglePlay() {
  if (!playing.value && skillTime.value && playbackTime >= (timeline.value?.duration ?? Infinity)) seek(0)
  setPlaying(!playing.value)
}

function seek(time: number) {
  if (!stage || !timeline.value) return
  playbackTime = Math.max(0, Math.min(timeline.value.duration, time))
  elapsed.value = playbackTime
  sampleSkill(stage.player, timeline.value, playbackTime)
  stage.player.animationState.apply(stage.player.skeleton)
  stage.updateWorld()
}

function restart() {
  if (!stage) return
  if (props.mode === 'cutscene' && !manualClip.value) seek(0)
  else if (props.mode === 'guest' && scene.value) {
    void changePose(scene.value.groups[0]!, undefined, true)
  } else {
    const clip = manualClip.value || (clips.value.includes(standingIdle.value) ? standingIdle.value : clips.value[0])
    if (clip) stage.player.setAnimation(clip, true)
  }
  setPlaying(true)
}

function setClip(name: string) {
  if (!stage) return
  manualClip.value = name
  if (name) stage.player.setAnimation(name, true)
  else if (props.mode === 'cutscene') seek(0)
  else restart()
  setPlaying(true)
}

function setSkin(name: string) {
  if (!stage) return
  const { skeleton, animationState } = stage.player
  const skin = skeleton.data.findSkin(name)
  if (!skin) return
  selectedSkin.value = name
  skeleton.setSkin(skin)
  skeleton.setSlotsToSetupPose()
  animationState.apply(skeleton)
  stage.updateWorld()
}

function toggleEffects() {
  hideEffects.value = !hideEffects.value
  if (!hideEffects.value && stage) {
    const { skeleton, animationState } = stage.player
    skeleton.setSlotsToSetupPose()
    animationState.apply(skeleton)
    stage.updateWorld()
  }
}

function tapStanding() {
  if (!stage || !interactionAvailable.value || manualClip.value) return
  const state = stage.player.animationState
  if (state.getCurrent(0)?.animation?.name === standingMotion.value) return
  state.setAnimation(0, standingMotion.value, false)
  state.addAnimation(0, standingIdle.value, true, 0)
  setPlaying(true)
}

function pointerDown(event: PointerEvent) {
  if (!stage || !shell.value || pointer || switching.value || !ready.value) return
  const target = event.target instanceof Element ? event.target : null
  const marker = target?.closest<HTMLElement>('[data-guest-point]')
  if (target?.closest('button, input, select') && !marker) return
  if (![0, 1, 2].includes(event.button)) return
  const position = { x: event.clientX, y: event.clientY }
  const kind = props.mode === 'guest' && !adjustingView.value ? 'guest'
    : adjustingView.value || event.button !== 0 ? 'pan' : 'tap'
  if (kind === 'guest' && (event.button !== 0 || !playing.value)) return
  pointer = { id: event.pointerId, origin: position, last: position, kind, moved: false }
  const current = pointer
  if (kind === 'guest') {
    audio.value?.unlock()
    if (!guestController.value?.begin(event.pointerId, position, marker?.dataset.guestPoint, event.pointerType)) {
      pointer = undefined
      return
    }
  }
  // Press actions can start a pose change that clears this pointer synchronously.
  if (pointer !== current) return
  shell.value?.setPointerCapture(event.pointerId)
  if (event.pointerType === 'mouse' && !marker) event.preventDefault()
}

function pointerMove(event: PointerEvent) {
  const current = pointer
  if (!current || current.id !== event.pointerId || !stage) return
  const position = { x: event.clientX, y: event.clientY }
  if (current.kind === 'guest') {
    guestController.value?.move(event.pointerId, position)
    return
  }
  if (Math.hypot(position.x - current.origin.x, position.y - current.origin.y) >= 7) current.moved = true
  if (current.moved && (current.kind === 'pan' || event.pointerType === 'mouse')) {
    const before = stage.world(current.last.x, current.last.y)
    const after = stage.world(position.x, position.y)
    camera.x += before.x - after.x
    camera.y += before.y - after.y
    current.last = position
  }
}

function pointerEnd(event: PointerEvent, cancelled = false) {
  const current = pointer
  if (!current || current.id !== event.pointerId) return
  pointer = undefined
  if (cancelled) guestController.value?.cancel()
  else if (current.kind === 'guest') {
    audio.value?.unlock()
    guestController.value?.release(event.pointerId, { x: event.clientX, y: event.clientY })
  }
  else if (current.kind === 'tap' && !current.moved && stage && props.mode === 'standing' && interactionAvailable.value) {
    const atStart = stage.world(current.origin.x, current.origin.y)
    const atEnd = stage.world(event.clientX, event.clientY)
    if (stage.hit(atStart) && stage.hit(atEnd)) tapStanding()
  }
  if (shell.value?.hasPointerCapture(event.pointerId)) shell.value.releasePointerCapture(event.pointerId)
}

function wheel(event: WheelEvent) {
  if (!ready.value || !cameraControlsVisible.value) return
  if (props.mode !== 'guest' && !(event.ctrlKey || event.metaKey)) return
  event.preventDefault()
  adjustZoom(Math.exp(-event.deltaY * 0.003))
}

async function toggleFullscreen() {
  const element = panel.value
  if (!element) return
  if (viewportOnly.value) {
    viewportOnly.value = false
    syncFullscreen()
  } else if (document.fullscreenElement === element) {
    await document.exitFullscreen().catch(() => { controlsError.value = '无法退出全屏预览' })
  } else {
    try {
      if (!element.requestFullscreen) throw new Error('Fullscreen unavailable')
      await element.requestFullscreen()
    } catch {
      viewportOnly.value = true
      syncFullscreen()
    }
  }
}

function chooseTool(id: number) {
  clearPointer()
  audio.value?.stop()
  const controller = guestController.value
  if (!controller || !group.value) return
  controller.setTool(id)
  stage?.frameGuest(group.value.animation, controller.currentPoints(), guestViewAnchor(stage))
}

function chooseGroup(id: number) {
  const next = scene.value?.groups.find(item => item.id === id)
  if (next && next !== group.value) void changePose(next).catch(reason => {
    controlsError.value = explain(reason, '姿势素材未能加载')
  })
}
</script>

<template>
  <Teleport to="body" :disabled="!viewportOnly">
    <div
      ref="panel"
      class="bd2-stage-panel"
      :class="{ 'bd2-stage-full': fullView, 'bd2-viewport-only': viewportOnly, 'bd2-full-controls-visible': fullControlsVisible }"
      @pointermove="moveInFullscreen"
      @pointerleave="hideFullControls()"
      @pointerdown="startFullscreenTouch"
      @pointerup="finishFullscreenPointer"
      @pointercancel="hideFullControls()"
    >
      <div
        ref="shell"
        class="bd2-stage"
        :class="{ 'bd2-stage-interactive': mode === 'guest', 'bd2-stage-standing': mode === 'standing', 'bd2-stage-adjusting': adjustingView }"
        :aria-label="title"
        :data-animation="displayedAnimation"
        :aria-busy="loading || switching"
        @pointerdown="pointerDown"
        @pointermove="pointerMove"
        @pointerup="pointerEnd($event)"
        @pointercancel="pointerEnd($event, true)"
        @lostpointercapture="pointerEnd($event, true)"
        @contextmenu.prevent
        @wheel="wheel"
      >
        <div ref="host" class="bd2-stage-host absolute inset-0" aria-hidden="true"></div>
        <div v-if="ready" class="bd2-camera-controls" role="group" aria-label="预览视角">
          <button
            v-if="mode === 'guest'"
            type="button"
            class="bd2-adjust-view"
            :aria-pressed="adjustingView"
            :disabled="switching"
            @click="toggleViewAdjustment"
          >
            <Move :size="16" aria-hidden="true" />
            调整画面
          </button>
          <template v-if="cameraControlsVisible">
            <button v-if="mode === 'guest'" type="button" class="bd2-fill-view" title="铺满画面" :disabled="switching" @click="fillGuestView">铺满</button>
            <button type="button" title="缩小" aria-label="缩小" :disabled="zoom <= minZoom" @click="adjustZoom(1 / 1.2)"><Minus :size="16" /></button>
            <button type="button" title="还原视角" aria-label="还原视角" @click="resetView"><Focus :size="16" /></button>
            <button type="button" title="放大" aria-label="放大" :disabled="zoom >= maxZoom" @click="adjustZoom(1.2)"><Plus :size="16" /></button>
          </template>
          <button type="button" :title="fullView ? '退出全屏' : '全屏'" :aria-label="fullView ? '退出全屏' : '全屏'" @click="toggleFullscreen"><Minimize v-if="fullView" :size="16" /><Maximize v-else :size="16" /></button>
        </div>
        <button
          v-for="mark in markers"
          :key="mark.key"
          type="button"
          class="bd2-guest-mark"
          :class="{
            'bd2-guest-mark-drag': mark.action === '拖动',
            'bd2-guest-mark-hold': mark.action === '长按',
            'bd2-guest-mark-active': mark.active,
          }"
          :data-guest-point="mark.key"
          :aria-label="mark.action + '触点'"
          :style="{ left: mark.x + 'px', top: mark.y + 'px', '--hold-opacity': 0.68 + mark.progress * 0.18 }"
          @click="event => { if (event.detail === 0 && playing && !adjustingView) { audio?.unlock(); guestController?.activate(mark.key) } }"
        >
          <span class="bd2-guest-dot"></span>
        </button>
        <p v-if="captionsEnabled && audio?.caption.value" class="bd2-guest-caption" aria-live="polite">{{ audio.caption.value }}</p>
        <div v-if="loading || error" class="bd2-stage-overlay" role="status">
          <Loader2 v-if="loading" :size="23" class="animate-spin motion-reduce:animate-none" aria-hidden="true" />
          <span v-if="loading">正在载入{{ mode === 'guest' ? '互动场景' : '动画' }}</span>
          <template v-else>
            <span>素材加载失败</span>
            <span class="max-w-sm break-words text-caption text-white/65">{{ error }}</span>
            <UiButton size="sm" @click="revision++">重试</UiButton>
          </template>
        </div>
        <div v-else-if="switching" class="bd2-pose-status" role="status"><Loader2 :size="16" class="animate-spin motion-reduce:animate-none" /> 正在切换姿势</div>
      </div>

      <div v-if="ready" class="bd2-playback">
        <div class="flex shrink-0 items-center gap-2">
          <UiButton variant="secondary" size="sm" :disabled="switching" @click="togglePlay">
            <template #icon><Pause v-if="playing" :size="16" /><Play v-else :size="16" /></template>
            {{ playing ? '暂停' : '播放' }}
          </UiButton>
          <UiButton variant="ghost" size="sm" :disabled="switching" @click="restart">
            <template #icon><RotateCcw :size="15" /></template>
            {{ mode === 'guest' ? '重置场景' : '重播' }}
          </UiButton>
        </div>
        <template v-if="mode === 'guest'">
          <label v-if="scene && scene.groups.length > 1" class="bd2-select">
            <span>姿势</span>
            <select :class="controlClass('sm')" :disabled="switching" :value="group?.id" @change="chooseGroup(Number(($event.target as HTMLSelectElement).value))">
              <option v-for="item in scene.groups" :key="item.id" :value="item.id">姿势 {{ item.id }}</option>
            </select>
          </label>
          <label v-if="group && group.tools.length > 1" class="bd2-select">
            <span>道具</span>
            <select :class="controlClass('sm')" :disabled="switching" :value="currentTool" @change="chooseTool(Number(($event.target as HTMLSelectElement).value))">
              <option v-for="item in group.tools" :key="item.id" :value="item.id">{{ item.id === 0 ? '默认' : '道具 ' + item.id }}</option>
            </select>
          </label>
          <button type="button" class="bd2-hint-switch focus-ring" role="switch" :aria-checked="showMarks" @click="showMarks = !showMarks">
            <span class="bd2-switch-track" aria-hidden="true"></span>
            <span>触点提示</span>
          </button>
          <details v-if="scene?.audio" class="bd2-options">
            <summary class="focus-ring">声音与字幕</summary>
            <div class="bd2-options-body">
              <label><input v-model="soundEnabled" type="checkbox" /> 播放互动声音</label>
              <label class="bd2-select"><span>首选配音</span><select v-model="language" @change="saveLanguage" :class="controlClass('sm')">
                <option value="ja-JP">日语（PC 版优先）</option><option value="ko-KR">韩语</option>
              </select></label>
              <label><input v-model="captionsEnabled" type="checkbox" /> 中文字幕</label>
              <small v-if="captionsEnabled && !Object.keys(captions).length">这个场景暂无已核实的中文字幕</small>
              <small v-if="audio?.warning.value" role="status">{{ audio.warning.value }}</small>
            </div>
          </details>
          <label v-if="gauge" class="bd2-meter"><span>互动进度</span><meter :min="gauge.x" :max="gauge.y" :value="score">{{ score }}</meter></label>
        </template>
        <template v-else>
          <div v-if="skillTime" class="bd2-seek">
            <input type="range" aria-label="技能演出进度" :max="timeline?.duration || 0" :value="elapsed" min="0" step="0.01" @input="seek(Number(($event.target as HTMLInputElement).value))" />
            <span class="shrink-0 text-caption text-muted tabular-nums">{{ elapsed.toFixed(1) }} / {{ timeline?.duration.toFixed(1) }} 秒</span>
          </div>
          <UiButton v-if="interactionAvailable && !manualClip" variant="ghost" size="sm" @click="tapStanding">
            <template #icon><MousePointer2 :size="15" /></template>播放互动
          </UiButton>
          <details class="bd2-options">
            <summary class="focus-ring">播放选项</summary>
            <div class="bd2-options-body">
              <label class="bd2-select">
                <span>动画</span>
                <select :class="controlClass('sm')" :value="manualClip" @change="setClip(($event.target as HTMLSelectElement).value)">
                  <option value="">{{ mode === 'cutscene' ? (timeline?.matched ? '演出时间轴' : '演出片段顺序') : '默认立绘' }}</option>
                  <option v-for="clip in clips" :key="clip" :value="clip">{{ clip }}</option>
                </select>
              </label>
              <label v-if="skins.length > 1" class="bd2-select">
                <span>Spine 皮肤</span>
                <select :class="controlClass('sm')" :value="selectedSkin" @change="setSkin(($event.target as HTMLSelectElement).value)">
                  <option v-for="skin in skins" :key="skin" :value="skin">{{ skin }}</option>
                </select>
              </label>
              <UiButton variant="ghost" size="sm" :aria-pressed="hideEffects" @click="toggleEffects">
                <template #icon><EyeOff v-if="hideEffects" :size="15" /><Eye v-else :size="15" /></template>隐藏特效层
              </UiButton>
            </div>
          </details>
        </template>
      </div>
      <p v-if="controlsError" class="border-t border-line px-4 py-2 text-caption text-danger" role="alert">{{ controlsError }}</p>
    </div>
  </Teleport>
</template>

<style scoped>
.bd2-stage-panel { position: relative; min-width: 0; background: rgb(var(--color-surface)); }
.bd2-stage {
  position: relative;
  overflow: hidden;
  isolation: isolate;
  height: clamp(355px, 64vh, 850px);
  background: radial-gradient(ellipse at 50% 60%, #232c3b 0%, #171e28 55%, #111720 100%);
  touch-action: pan-y;
  user-select: none;
}
.bd2-stage-interactive { touch-action: none; }
.bd2-stage-standing { cursor: pointer; }
.bd2-stage-adjusting { cursor: grab; }
.bd2-stage-adjusting:active { cursor: grabbing; }
.bd2-stage-panel.bd2-stage-full { display: flex; flex-direction: column; width: 100%; height: 100%; }
.bd2-stage-panel.bd2-stage-full .bd2-stage { flex: 1; min-height: 0; height: 100%; }
.bd2-stage-panel.bd2-viewport-only { position: fixed; inset: 0; z-index: 1000; }
.bd2-stage-full .bd2-playback {
  position: absolute;
  z-index: 10;
  inset: auto 0 0;
  padding: 9px 12px max(9px, env(safe-area-inset-bottom));
  color: #f6f8fc;
  background: rgb(12 18 27 / 72%);
}
.bd2-stage-full :is(.bd2-camera-controls, .bd2-playback) { transition: opacity 160ms ease; }
.bd2-stage-full:not(.bd2-full-controls-visible) :is(.bd2-camera-controls, .bd2-playback):not(:has(:focus-visible)) {
  opacity: 0;
  pointer-events: none;
}
@media (prefers-reduced-motion: reduce) {
  .bd2-stage-full :is(.bd2-camera-controls, .bd2-playback) { transition: none; }
}
.bd2-stage-host :deep(.bd2-spine-layer),
.bd2-stage-host :deep(.spine-player),
.bd2-stage-host :deep(canvas) { position: absolute; inset: 0; width: 100%; height: 100%; }
.bd2-stage-host :deep(.spine-player) { background: transparent; }
.bd2-stage-adjusting .bd2-stage-host :deep(canvas) { cursor: inherit; }
.bd2-stage-host :deep(.spine-player-error) { display: none; }
.bd2-camera-controls {
  position: absolute;
  z-index: 5;
  top: 12px;
  right: 12px;
  display: flex;
  padding: 2px;
  gap: 2px;
  border: 1px solid rgb(255 255 255 / 22%);
  border-radius: 10px;
  background: rgb(12 18 27 / 80%);
  color: #f6f8fc;
}
.bd2-camera-controls button {
  display: grid;
  width: 34px;
  height: 34px;
  place-items: center;
  border-radius: 7px;
}
.bd2-camera-controls :is(.bd2-adjust-view, .bd2-fill-view) {
  display: flex;
  width: auto;
  align-items: center;
  gap: 6px;
  padding-inline: 8px;
  font-size: .8rem;
  white-space: nowrap;
}
.bd2-camera-controls .bd2-adjust-view[aria-pressed='true'] { background: rgb(112 125 243 / 38%); }
.bd2-camera-controls button:disabled { opacity: .45; }
.bd2-camera-controls button:not(:disabled):hover { background: rgb(255 255 255 / 14%); }
.bd2-camera-controls button:focus-visible, .bd2-guest-mark:focus-visible { outline: 2px solid #c4e4ff; outline-offset: 2px; }
.bd2-stage-overlay {
  position: absolute;
  inset: 0;
  display: grid;
  place-content: center;
  justify-items: center;
  gap: 8px;
  padding: 24px;
  background: rgb(12 17 24 / 67%);
  color: #f6f8fc;
  text-align: center;
}
.bd2-pose-status {
  position: absolute;
  bottom: 14px;
  left: 50%;
  translate: -50%;
  display: flex;
  width: max-content;
  gap: 8px;
  align-items: center;
  padding: 7px 11px;
  border-radius: 8px;
  background: #101820e8;
  color: #f6f8fc;
  font-size: .82rem;
}
.bd2-guest-mark {
  z-index: 1;
  position: absolute;
  translate: -50% -50%;
  display: grid;
  place-items: center;
  width: 24px;
  height: 24px;
  border-radius: 50%;
  cursor: pointer;
  touch-action: none;
}
/* Keep dedicated gesture handles above clusters of tap targets. */
.bd2-guest-mark-drag { z-index: 2; }
.bd2-guest-mark-hold { z-index: 3; }
.bd2-guest-mark-active { z-index: 4; }
.bd2-guest-caption {
  position: absolute;
  bottom: 4%;
  left: 50%;
  transform: translateX(-50%);
  width: max-content;
  max-width: 88%;
  padding: 4px 10px;
  border-radius: 6px;
  color: white;
  background: rgb(0 0 0 / 68%);
  text-align: center;
  pointer-events: none;
}
.bd2-guest-dot {
  display: block;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: rgb(239 246 255 / 48%);
  box-shadow: 0 0 0 1px rgb(14 21 31 / 28%);
  pointer-events: none;
}
.bd2-guest-mark:is(:hover, :focus-visible, .bd2-guest-mark-active) .bd2-guest-dot {
  background: rgb(245 250 255 / var(--hold-opacity, .78));
}
.bd2-hint-switch {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 32px;
  padding: 0 6px;
  border-radius: 7px;
  white-space: nowrap;
  font-size: .8rem;
}
.bd2-switch-track {
  display: inline-flex;
  align-items: center;
  width: 28px;
  height: 16px;
  padding: 2px;
  border-radius: 10px;
  background: #626978;
}
.bd2-switch-track::before {
  content: '';
  width: 12px;
  height: 12px;
  border-radius: 50%;
  background: #fff;
}
.bd2-hint-switch[aria-checked='true'] .bd2-switch-track {
  justify-content: flex-end;
  background: rgb(var(--color-accent));
}
.bd2-playback { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 12px; padding: 10px 12px; }
.bd2-select, .bd2-meter { display: flex; min-width: 0; align-items: center; gap: 6px; font-size: .8rem; }
.bd2-select > span, .bd2-meter > span { white-space: nowrap; }
.bd2-meter meter { width: 84px; }
.bd2-seek { display: flex; flex: 1 1 220px; align-items: center; gap: 8px; min-width: 0; }
.bd2-seek input { min-width: 60px; flex: 1; }
.bd2-options { position: relative; margin-left: auto; }
.bd2-options summary { padding: 5px 8px; cursor: pointer; border-radius: 6px; font-size: .82rem; }
.bd2-options-body {
  z-index: 3;
  position: absolute;
  display: grid;
  min-width: 210px;
  right: 0;
  bottom: calc(100% + 8px);
  gap: 10px;
  padding: 12px;
  border: 1px solid rgb(var(--color-line));
  border-radius: 10px;
  background: rgb(var(--color-surface-2));
}
.bd2-options-body select { flex: 1; max-width: 14rem; }
@media (max-width: 640px) {
  .bd2-stage { height: clamp(300px, 52svh, 540px); }
  .bd2-camera-controls { top: 7px; right: 7px; }
  .bd2-camera-controls button { width: 35px; height: 35px; }
  .bd2-guest-mark { width: 28px; height: 28px; }
}
</style>
