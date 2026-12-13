<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import {
  ArrowLeft,
  Info,
  ListVideo,
  Loader2,
  Maximize2,
  Minimize2,
  MoreHorizontal,
  Pause,
  Play,
  Repeat1,
  RotateCcw,
  Shuffle,
  SkipBack,
  SkipForward,
  Square,
  Star,
  Trash2,
  Volume2,
  VolumeX,
} from 'lucide-vue-next'
import type { Media } from '../../types'

type PlayMode = 'stop' | 'loop' | 'order' | 'shuffle'

type WebKitFullscreenVideo = HTMLVideoElement & {
  webkitEnterFullscreen?: () => void
  webkitExitFullscreen?: () => void
}

const props = defineProps<{
  url: string
  coverUrl: string
  media: Media
  playMode: PlayMode
  hasPrev: boolean
  hasNext: boolean
  isAdmin: boolean
  metadataOpen: boolean
}>()

const emit = defineEmits<{
  videoReady: [video: HTMLVideoElement | null]
  close: []
  toggleFavorite: []
  openDetails: []
  deleteMedia: []
  cycleMode: []
  prev: []
  next: []
  fullscreenChange: [active: boolean]
}>()

const AUTO_HIDE_MS = 3500
const SPEED_OPTIONS = [0.5, 0.75, 1, 1.25, 1.5, 2]
const PLAY_MODE_LABELS: Record<PlayMode, string> = {
  stop: '播放完暂停',
  loop: '单片循环',
  order: '顺序播放',
  shuffle: '随机播放',
}

const stageRef = ref<HTMLDivElement | null>(null)
const videoRef = ref<HTMLVideoElement | null>(null)
const scrubberRef = ref<HTMLDivElement | null>(null)

const chromeVisible = ref(true)
const isPaused = ref(false)
const isBuffering = ref(true)
const loadError = ref(false)
const isMuted = ref(false)
const playbackRate = ref(1)
const currentTime = ref(0)
const duration = ref(props.media.duration || 0)
const bufferedEnd = ref(0)
const showRemaining = ref(false)
const speedMenuOpen = ref(false)
const noticeText = ref('')

const isScrubbing = ref(false)
const scrubTime = ref(0)
let scrubEndedAt = 0

const nativeFullscreen = ref(false)
const webkitFullscreen = ref(false)
const cssLandscape = ref(false)
const viewportWidth = ref(typeof window !== 'undefined' ? (window.visualViewport?.width ?? window.innerWidth) : 390)
const viewportHeight = ref(typeof window !== 'undefined' ? (window.visualViewport?.height ?? window.innerHeight) : 844)

let hideTimer: number | undefined
let noticeTimer: number | undefined
let lastEmittedFullscreen = false

const isLandscapeFullscreen = computed(() => nativeFullscreen.value || webkitFullscreen.value || cssLandscape.value)
const isPhysicalLandscape = computed(() => viewportWidth.value > viewportHeight.value)
const isLandscapeLayout = computed(() => isLandscapeFullscreen.value || isPhysicalLandscape.value)

const effectiveDuration = computed(() => {
  if (Number.isFinite(duration.value) && duration.value > 0) return duration.value
  return props.media.duration || 0
})

const displayTime = computed(() => (isScrubbing.value ? scrubTime.value : currentTime.value))
const progressPercent = computed(() => {
  if (effectiveDuration.value <= 0) return 0
  return Math.min(100, Math.max(0, (displayTime.value / effectiveDuration.value) * 100))
})
const bufferedPercent = computed(() => {
  if (effectiveDuration.value <= 0) return 0
  return Math.min(100, Math.max(0, (bufferedEnd.value / effectiveDuration.value) * 100))
})

const playModeLabel = computed(() => PLAY_MODE_LABELS[props.playMode])
const playModeIcon = computed(() => ({
  stop: Square,
  loop: Repeat1,
  order: ListVideo,
  shuffle: Shuffle,
}[props.playMode]))

const stageStyle = computed(() => {
  if (!cssLandscape.value) return undefined
  return {
    width: `${viewportHeight.value}px`,
    height: `${viewportWidth.value}px`,
  }
})

const formatTime = (rawSeconds: number) => {
  if (!Number.isFinite(rawSeconds) || rawSeconds < 0) return '0:00'
  const total = Math.floor(rawSeconds)
  const h = Math.floor(total / 3600)
  const m = Math.floor((total % 3600) / 60)
  const s = total % 60
  return h > 0
    ? `${h}:${m.toString().padStart(2, '0')}:${s.toString().padStart(2, '0')}`
    : `${m}:${s.toString().padStart(2, '0')}`
}

const formatSize = (bytes: number) => {
  if (!bytes) return ''
  const k = 1024
  const sizes = ['B', 'KB', 'MB', 'GB', 'TB']
  const i = Math.floor(Math.log(bytes) / Math.log(k))
  return `${parseFloat((bytes / Math.pow(k, i)).toFixed(1))} ${sizes[i]}`
}

const metaLine = computed(() => {
  const parts: string[] = []
  if (props.media.width && props.media.height) parts.push(`${props.media.width}×${props.media.height}`)
  const size = formatSize(props.media.file_size)
  if (size) parts.push(size)
  if (props.media.rating > 0) parts.push(`★ ${props.media.rating}`)
  for (const tag of props.media.tags.slice(0, 2)) {
    parts.push(`#${tag.name}`)
  }
  return parts.join(' · ')
})

const timeLabel = computed(() => {
  if (showRemaining.value && effectiveDuration.value > 0) {
    return `-${formatTime(Math.max(0, effectiveDuration.value - displayTime.value))}`
  }
  return `${formatTime(displayTime.value)} / ${formatTime(effectiveDuration.value)}`
})

const emitFullscreenIfChanged = () => {
  const next = isLandscapeFullscreen.value
  if (next !== lastEmittedFullscreen) {
    lastEmittedFullscreen = next
    emit('fullscreenChange', next)
  }
}

const clearHideTimer = () => {
  if (hideTimer !== undefined) {
    window.clearTimeout(hideTimer)
    hideTimer = undefined
  }
}

const scheduleAutoHide = () => {
  clearHideTimer()
  if (
    !chromeVisible.value ||
    isPaused.value ||
    isScrubbing.value ||
    speedMenuOpen.value ||
    props.metadataOpen ||
    loadError.value
  ) {
    return
  }
  hideTimer = window.setTimeout(() => {
    hideTimer = undefined
    if (!isPaused.value && !isScrubbing.value && !speedMenuOpen.value && !props.metadataOpen && !loadError.value) {
      chromeVisible.value = false
    }
  }, AUTO_HIDE_MS)
}

const showNotice = (text: string) => {
  noticeText.value = text
  window.clearTimeout(noticeTimer)
  noticeTimer = window.setTimeout(() => {
    noticeText.value = ''
  }, 1600)
}

const updateViewportSize = () => {
  viewportWidth.value = window.visualViewport?.width ?? window.innerWidth
  viewportHeight.value = window.visualViewport?.height ?? window.innerHeight
  if (cssLandscape.value && viewportWidth.value > viewportHeight.value) {
    cssLandscape.value = false
    emitFullscreenIfChanged()
  }
}

const unlockOrientation = () => {
  try {
    const orientation = screen.orientation as (ScreenOrientation & { unlock?: () => void }) | undefined
    orientation?.unlock?.()
  } catch {
    // Ignore when orientation unlock is unsupported
  }
}

const isIOSDevice = () =>
  typeof navigator !== 'undefined' &&
  (/iPhone|iPod/i.test(navigator.userAgent) ||
    (/iPad/i.test(navigator.userAgent) && navigator.maxTouchPoints > 1))

const enterLandscapeFullscreen = async () => {
  const el = stageRef.value as (HTMLDivElement & { requestFullscreen?: () => Promise<void> }) | null
  const video = videoRef.value as WebKitFullscreenVideo | null

  // Call iOS/WebKit native video fullscreen synchronously inside the tap gesture
  // so the OS hides the status bar and rotates into its native player.
  if (video && typeof video.webkitEnterFullscreen === 'function' && (isIOSDevice() || !el || typeof el.requestFullscreen !== 'function')) {
    try {
      video.webkitEnterFullscreen()
      webkitFullscreen.value = true
      emitFullscreenIfChanged()
      return
    } catch {
      webkitFullscreen.value = false
    }
  }

  if (el && typeof el.requestFullscreen === 'function') {
    try {
      await el.requestFullscreen()
      nativeFullscreen.value = document.fullscreenElement === el
    } catch {
      nativeFullscreen.value = false
    }
  }

  try {
    const orientation = screen.orientation as (ScreenOrientation & { lock?: (mode: string) => Promise<void> }) | undefined
    if (orientation && typeof orientation.lock === 'function') {
      await orientation.lock('landscape')
    }
  } catch {
    // Orientation lock is unsupported or rejected (e.g. iOS Safari/PWA or portrait lock)
  }

  updateViewportSize()
  if (viewportWidth.value <= viewportHeight.value) {
    cssLandscape.value = true
  }
  emitFullscreenIfChanged()
  scheduleAutoHide()
}

const exitLandscapeFullscreen = async () => {
  const video = videoRef.value as WebKitFullscreenVideo | null
  if (webkitFullscreen.value && video && typeof video.webkitExitFullscreen === 'function') {
    try {
      video.webkitExitFullscreen()
    } catch {
      // Ignore WebKit fullscreen exit failure
    }
  }
  webkitFullscreen.value = false
  cssLandscape.value = false
  unlockOrientation()
  if (document.fullscreenElement && typeof document.exitFullscreen === 'function') {
    try {
      await document.exitFullscreen()
    } catch {
      // Ignore fullscreen exit failure
    }
  }
  nativeFullscreen.value = false
  emitFullscreenIfChanged()
  scheduleAutoHide()
}

const toggleLandscapeFullscreen = () => {
  if (isLandscapeFullscreen.value) {
    void exitLandscapeFullscreen()
  } else {
    void enterLandscapeFullscreen()
  }
}

const onFullscreenChange = () => {
  const active = !!stageRef.value && document.fullscreenElement === stageRef.value
  nativeFullscreen.value = active
  if (!active) {
    cssLandscape.value = false
    unlockOrientation()
  }
  emitFullscreenIfChanged()
}

const onStageClick = () => {
  if (Date.now() - scrubEndedAt < 120) return
  if (speedMenuOpen.value) {
    speedMenuOpen.value = false
    scheduleAutoHide()
    return
  }
  chromeVisible.value = !chromeVisible.value
  if (chromeVisible.value) {
    scheduleAutoHide()
  } else {
    clearHideTimer()
  }
}

const handleTopBack = async () => {
  if (isLandscapeFullscreen.value) {
    await exitLandscapeFullscreen()
    return
  }
  emit('close')
}

const requestOpenDetails = async () => {
  speedMenuOpen.value = false
  if (isLandscapeFullscreen.value) {
    await exitLandscapeFullscreen()
  }
  emit('openDetails')
}

const handleCycleMode = () => {
  emit('cycleMode')
  nextTick(() => {
    showNotice(`播放模式: ${playModeLabel.value}`)
  })
  scheduleAutoHide()
}

const togglePlay = () => {
  const video = videoRef.value
  if (!video) return
  if (video.paused || video.ended) {
    if (video.ended) video.currentTime = 0
    isPaused.value = false
    const playPromise = video.play?.()
    if (playPromise && typeof playPromise.catch === 'function') {
      playPromise.catch(() => {
        isPaused.value = video.paused
      })
    }
    scheduleAutoHide()
  } else {
    video.pause()
    isPaused.value = true
    clearHideTimer()
  }
}

const toggleMute = () => {
  const video = videoRef.value
  if (!video) return
  if (video.muted || video.volume === 0) {
    video.muted = false
    if (video.volume === 0) video.volume = 0.5
    isMuted.value = false
  } else {
    video.muted = true
    isMuted.value = true
  }
  scheduleAutoHide()
}

const selectSpeed = (speed: number) => {
  const video = videoRef.value
  playbackRate.value = speed
  if (video) video.playbackRate = speed
  speedMenuOpen.value = false
  showNotice(`${speed}x`)
  scheduleAutoHide()
}

const toggleSpeedMenu = () => {
  speedMenuOpen.value = !speedMenuOpen.value
  if (speedMenuOpen.value) clearHideTimer()
  else scheduleAutoHide()
}

const retryLoad = () => {
  const video = videoRef.value
  if (!video) return
  loadError.value = false
  isBuffering.value = true
  video.load()
  const playPromise = video.play?.()
  if (playPromise && typeof playPromise.catch === 'function') {
    playPromise.catch(() => {
      isPaused.value = true
      isBuffering.value = false
    })
  }
}

const getScrubFraction = (event: PointerEvent) => {
  const track = scrubberRef.value
  if (!track) return 0
  const rect = track.getBoundingClientRect()
  const raw = cssLandscape.value
    ? (rect.height > 0 ? (event.clientY - rect.top) / rect.height : 0)
    : (rect.width > 0 ? (event.clientX - rect.left) / rect.width : 0)
  return Math.min(1, Math.max(0, raw))
}

const onScrubberPointerDown = (event: PointerEvent) => {
  if (effectiveDuration.value <= 0) return
  isScrubbing.value = true
  clearHideTimer()
  try {
    scrubberRef.value?.setPointerCapture?.(event.pointerId)
  } catch {
    // Ignore when pointer capture is unavailable (e.g. synthetic events in tests)
  }
  scrubTime.value = getScrubFraction(event) * effectiveDuration.value
}

const onScrubberPointerMove = (event: PointerEvent) => {
  if (!isScrubbing.value) return
  scrubTime.value = getScrubFraction(event) * effectiveDuration.value
}

const finishScrub = (event: PointerEvent, commit: boolean) => {
  if (!isScrubbing.value) return
  const nextTime = getScrubFraction(event) * effectiveDuration.value
  scrubTime.value = nextTime
  if (commit && videoRef.value) {
    videoRef.value.currentTime = nextTime
    currentTime.value = nextTime
  }
  isScrubbing.value = false
  scrubEndedAt = Date.now()
  try {
    if (scrubberRef.value?.hasPointerCapture?.(event.pointerId)) {
      scrubberRef.value.releasePointerCapture(event.pointerId)
    }
  } catch {
    // Ignore
  }
  scheduleAutoHide()
}

const onLoadedMetadata = () => {
  const video = videoRef.value
  if (!video) return
  if (Number.isFinite(video.duration) && video.duration > 0) {
    duration.value = video.duration
  }
  currentTime.value = video.currentTime || 0
  isPaused.value = video.paused
}

const onCanPlay = () => {
  isBuffering.value = false
  loadError.value = false
  if (videoRef.value) isPaused.value = videoRef.value.paused
}

const onPlay = () => {
  isPaused.value = false
  isBuffering.value = false
  scheduleAutoHide()
}

const onPause = () => {
  isPaused.value = true
  clearHideTimer()
}

const onEnded = () => {
  isPaused.value = true
  chromeVisible.value = true
  clearHideTimer()
}

const onTimeUpdate = () => {
  const video = videoRef.value
  if (!video || isScrubbing.value) return
  currentTime.value = video.currentTime || 0
  if (Number.isFinite(video.duration) && video.duration > 0) {
    duration.value = video.duration
  }
}

const onProgress = () => {
  const video = videoRef.value
  if (!video || !video.buffered || video.buffered.length === 0) return
  bufferedEnd.value = video.buffered.end(video.buffered.length - 1)
}

const onVolumeChange = () => {
  const video = videoRef.value
  if (!video) return
  isMuted.value = video.muted || video.volume === 0
}

const onRateChange = () => {
  const video = videoRef.value
  if (!video) return
  playbackRate.value = video.playbackRate || 1
}

const onVideoError = () => {
  isBuffering.value = false
  loadError.value = true
  chromeVisible.value = true
  clearHideTimer()
}

const syncPlaybackOptionsAndPlay = () => {
  const video = videoRef.value
  if (!video) return
  video.muted = isMuted.value
  video.playbackRate = playbackRate.value
  const playPromise = video.play?.()
  if (playPromise && typeof playPromise.catch === 'function') {
    playPromise.catch(() => {
      isPaused.value = true
      isBuffering.value = false
      clearHideTimer()
    })
  }
}

watch(() => props.url, async () => {
  currentTime.value = 0
  duration.value = props.media.duration || 0
  bufferedEnd.value = 0
  isBuffering.value = true
  loadError.value = false
  speedMenuOpen.value = false
  chromeVisible.value = true
  await nextTick()
  syncPlaybackOptionsAndPlay()
  scheduleAutoHide()
})

watch(() => props.metadataOpen, (open) => {
  if (open) {
    clearHideTimer()
    chromeVisible.value = true
  } else {
    scheduleAutoHide()
  }
})

const onWebkitBeginFullscreen = () => {
  webkitFullscreen.value = true
  emitFullscreenIfChanged()
}

const onWebkitEndFullscreen = () => {
  webkitFullscreen.value = false
  const video = videoRef.value
  if (video) {
    currentTime.value = video.currentTime || 0
    if (Number.isFinite(video.duration) && video.duration > 0) {
      duration.value = video.duration
    }
    isPaused.value = video.paused
    isMuted.value = video.muted || video.volume === 0
    playbackRate.value = video.playbackRate || 1
  }
  chromeVisible.value = true
  emitFullscreenIfChanged()
  scheduleAutoHide()
}

onMounted(() => {
  updateViewportSize()
  window.addEventListener('resize', updateViewportSize, { passive: true })
  window.visualViewport?.addEventListener('resize', updateViewportSize, { passive: true })
  window.addEventListener('orientationchange', updateViewportSize, { passive: true })
  document.addEventListener('fullscreenchange', onFullscreenChange)
  videoRef.value?.addEventListener('webkitbeginfullscreen', onWebkitBeginFullscreen)
  videoRef.value?.addEventListener('webkitendfullscreen', onWebkitEndFullscreen)
  emit('videoReady', videoRef.value)
  syncPlaybackOptionsAndPlay()
  scheduleAutoHide()
})

onBeforeUnmount(() => {
  clearHideTimer()
  window.clearTimeout(noticeTimer)
  window.removeEventListener('resize', updateViewportSize)
  window.visualViewport?.removeEventListener('resize', updateViewportSize)
  window.removeEventListener('orientationchange', updateViewportSize)
  document.removeEventListener('fullscreenchange', onFullscreenChange)
  videoRef.value?.removeEventListener('webkitbeginfullscreen', onWebkitBeginFullscreen)
  videoRef.value?.removeEventListener('webkitendfullscreen', onWebkitEndFullscreen)
  const video = videoRef.value as WebKitFullscreenVideo | null
  if (webkitFullscreen.value && video && typeof video.webkitExitFullscreen === 'function') {
    try {
      video.webkitExitFullscreen()
    } catch {
      // Ignore
    }
  }
  unlockOrientation()
  if (document.fullscreenElement === stageRef.value && typeof document.exitFullscreen === 'function') {
    void document.exitFullscreen().catch(() => {})
  }
  emit('fullscreenChange', false)
  emit('videoReady', null)
})

defineExpose({
  isLandscapeFullscreen: () => isLandscapeFullscreen.value,
  exitLandscapeFullscreen,
  togglePlay,
})
</script>

<template>
  <div
    ref="stageRef"
    class="he-mobile-video he-video-stage relative flex-1 min-h-0 w-full h-full select-none overflow-hidden bg-black text-white"
    :class="{
      'is-css-landscape': cssLandscape,
      'is-landscape-layout': isLandscapeLayout,
    }"
    :style="stageStyle"
    :data-chrome-visible="String(chromeVisible)"
    @click="onStageClick"
  >
    <video
      ref="videoRef"
      :src="url"
      :poster="coverUrl || undefined"
      :loop="playMode === 'loop'"
      playsinline
      webkit-playsinline="true"
      x5-playsinline="true"
      preload="auto"
      autoplay
      class="h-full w-full bg-black object-contain"
      @loadedmetadata="onLoadedMetadata"
      @loadeddata="onCanPlay"
      @canplay="onCanPlay"
      @playing="onCanPlay"
      @waiting="isBuffering = true"
      @stalled="isBuffering = true"
      @play="onPlay"
      @pause="onPause"
      @ended="onEnded"
      @timeupdate="onTimeUpdate"
      @progress="onProgress"
      @volumechange="onVolumeChange"
      @ratechange="onRateChange"
      @error="onVideoError"
    ></video>

    <div v-if="isBuffering && !loadError" class="pointer-events-none absolute inset-0 z-10 grid place-items-center" aria-hidden="true">
      <div class="grid size-12 place-items-center rounded-full bg-black/55 text-white backdrop-blur-md">
        <Loader2 :size="24" class="animate-spin" />
      </div>
    </div>

    <div
      v-if="loadError"
      class="absolute inset-0 z-30 flex flex-col items-center justify-center gap-3 bg-black/80 px-6 text-center"
      @click.stop
    >
      <p class="text-body font-medium text-white">视频加载失败</p>
      <button
        type="button"
        class="inline-flex h-10 items-center gap-2 rounded-full bg-white px-5 text-meta font-medium text-black active:scale-95"
        @click="retryLoad"
      >
        <RotateCcw :size="16" aria-hidden="true" />
        重试
      </button>
    </div>

    <div
      v-if="noticeText"
      role="status"
      aria-live="polite"
      class="pointer-events-none absolute left-1/2 top-1/2 z-30 -translate-x-1/2 -translate-y-1/2 rounded-full bg-black/80 px-4 py-1.5 text-meta font-medium text-white ring-1 ring-inset ring-white/15 backdrop-blur-md"
    >
      {{ noticeText }}
    </div>

    <div
      data-chrome-part="top"
      :inert="!chromeVisible"
      :class="chromeVisible ? 'opacity-100 translate-y-0' : 'pointer-events-none opacity-0 -translate-y-2'"
      class="he-mobile-top-bar absolute inset-x-0 top-0 z-20 flex items-center gap-2.5 bg-gradient-to-b from-black/75 via-black/35 to-transparent pb-8 transition-[opacity,transform] duration-200 ease-out"
      @click.stop
    >
      <button
        type="button"
        class="grid size-10 shrink-0 place-items-center rounded-full bg-black/45 text-white ring-1 ring-inset ring-white/12 backdrop-blur-md active:scale-95"
        :aria-label="isLandscapeFullscreen ? '退出横屏全屏' : '返回媒体列表'"
        @click="handleTopBack"
      >
        <ArrowLeft :size="20" aria-hidden="true" />
      </button>

      <h2 v-if="isLandscapeLayout" class="min-w-0 flex-1 truncate text-body font-medium text-white/95">
        {{ media.title }}
      </h2>
      <div v-else class="flex-1"></div>

      <div class="flex shrink-0 items-center gap-2">
        <slot name="cover-action" />
        <button
          v-if="isAdmin"
          type="button"
          class="grid size-10 shrink-0 place-items-center rounded-full bg-black/45 text-white/85 ring-1 ring-inset ring-white/12 backdrop-blur-md hover:bg-danger hover:text-white active:scale-95"
          aria-label="删除并丢弃此内容"
          title="删除并丢弃"
          @click="emit('deleteMedia')"
        >
          <Trash2 :size="18" aria-hidden="true" />
        </button>
        <button
          type="button"
          class="grid size-10 shrink-0 place-items-center rounded-full bg-black/45 text-white ring-1 ring-inset ring-white/12 backdrop-blur-md active:scale-95"
          aria-label="更多信息"
          title="更多信息"
          @click="requestOpenDetails"
        >
          <MoreHorizontal :size="20" aria-hidden="true" />
        </button>
      </div>
    </div>

    <div
      data-chrome-part="bottom"
      :inert="!chromeVisible"
      :class="chromeVisible ? 'opacity-100 translate-y-0' : 'pointer-events-none opacity-0 translate-y-2'"
      class="he-mobile-bottom-bar absolute inset-x-0 bottom-0 z-20 flex flex-col bg-gradient-to-t from-black/90 via-black/65 to-transparent pt-12 transition-[opacity,transform] duration-200 ease-out"
      @click.stop
    >
      <div v-if="!isLandscapeLayout" data-testid="portrait-info-strip" class="mb-2.5 flex flex-col gap-1">
        <button
          type="button"
          class="text-left focus:outline-none"
          @click="requestOpenDetails"
        >
          <h2 class="line-clamp-2 break-words text-[15px] font-semibold leading-snug text-white">
            {{ media.title }}
          </h2>
          <p v-if="metaLine" class="mt-0.5 truncate text-xs text-white/65 tabular-nums">
            {{ metaLine }}
          </p>
        </button>

        <div class="scrollbar-none mt-2 flex items-center gap-2 overflow-x-auto pb-0.5">
          <button
            type="button"
            class="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-full px-3 text-xs font-medium ring-1 ring-inset backdrop-blur-md transition-colors active:scale-95"
            :class="media.favorite
              ? 'bg-star/20 text-star ring-star/40'
              : 'bg-white/10 text-white/90 ring-white/15'"
            :aria-pressed="media.favorite"
            @click="emit('toggleFavorite'); scheduleAutoHide()"
          >
            <Star :size="14" :fill="media.favorite ? 'currentColor' : 'none'" aria-hidden="true" />
            <span>{{ media.favorite ? '已收藏' : '收藏' }}</span>
          </button>

          <button
            type="button"
            class="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-full bg-white/10 px-3 text-xs font-medium text-white/90 ring-1 ring-inset ring-white/15 backdrop-blur-md active:scale-95"
            @click="requestOpenDetails"
          >
            <Info :size="14" aria-hidden="true" />
            <span>{{ media.tags.length > 0 ? `详情 · ${media.tags.length}` : '详情' }}</span>
          </button>

          <button
            type="button"
            class="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-full bg-white/10 px-3 text-xs font-medium text-white/90 ring-1 ring-inset ring-white/15 backdrop-blur-md active:scale-95"
            :aria-label="`播放模式：${playModeLabel}`"
            @click="handleCycleMode"
          >
            <component :is="playModeIcon" :size="14" aria-hidden="true" />
            <span>{{ playModeLabel }}</span>
          </button>

          <template v-if="hasPrev || hasNext">
            <button
              type="button"
              class="grid size-8 shrink-0 place-items-center rounded-full bg-white/10 text-white/90 ring-1 ring-inset ring-white/15 backdrop-blur-md disabled:opacity-35 active:scale-95"
              :disabled="!hasPrev"
              aria-label="上一项"
              @click="emit('prev')"
            >
              <SkipBack :size="14" aria-hidden="true" />
            </button>
            <button
              type="button"
              class="grid size-8 shrink-0 place-items-center rounded-full bg-white/10 text-white/90 ring-1 ring-inset ring-white/15 backdrop-blur-md disabled:opacity-35 active:scale-95"
              :disabled="!hasNext"
              aria-label="下一项"
              @click="emit('next')"
            >
              <SkipForward :size="14" aria-hidden="true" />
            </button>
          </template>
        </div>
      </div>

      <div class="relative">
        <div
          v-if="isScrubbing"
          class="pointer-events-none absolute -top-9 left-1/2 -translate-x-1/2 whitespace-nowrap rounded-full bg-black/85 px-3 py-1 text-xs font-medium tabular-nums text-white ring-1 ring-inset ring-white/15"
        >
          {{ formatTime(scrubTime) }} / {{ formatTime(effectiveDuration) }}
        </div>

        <div
          ref="scrubberRef"
          role="slider"
          aria-label="播放进度"
          :aria-valuemin="0"
          :aria-valuemax="Math.floor(effectiveDuration)"
          :aria-valuenow="Math.floor(displayTime)"
          data-testid="video-scrubber"
          class="relative -my-1.5 flex h-8 cursor-pointer touch-none items-center"
          @pointerdown.stop="onScrubberPointerDown"
          @pointermove.stop="onScrubberPointerMove"
          @pointerup.stop="finishScrub($event, true)"
          @pointercancel.stop="finishScrub($event, false)"
        >
          <div
            class="relative w-full overflow-hidden rounded-full bg-white/25 transition-[height] duration-100"
            :class="isScrubbing ? 'h-[5px]' : 'h-[3px]'"
          >
            <div class="absolute inset-y-0 left-0 bg-white/35" :style="{ width: `${bufferedPercent}%` }"></div>
            <div class="absolute inset-y-0 left-0 bg-white" :style="{ width: `${progressPercent}%` }"></div>
          </div>
          <div
            class="pointer-events-none absolute top-1/2 -translate-x-1/2 -translate-y-1/2 rounded-full bg-white shadow transition-[width,height] duration-100"
            :class="isScrubbing ? 'size-4' : 'size-3'"
            :style="{ left: `${progressPercent}%` }"
          ></div>
        </div>
      </div>

      <div class="relative mt-0.5 flex items-center justify-between gap-2">
        <div class="flex items-center gap-1">
          <button
            type="button"
            class="grid size-11 shrink-0 place-items-center rounded-full text-white active:bg-white/15"
            :aria-label="isPaused ? '播放' : '暂停'"
            @click="togglePlay"
          >
            <Play v-if="isPaused" :size="22" fill="currentColor" aria-hidden="true" />
            <Pause v-else :size="22" fill="currentColor" aria-hidden="true" />
          </button>

          <button
            type="button"
            class="px-1.5 py-2 text-[13px] font-medium tabular-nums text-white/85 active:opacity-70"
            aria-label="切换剩余时间显示"
            @click="showRemaining = !showRemaining; scheduleAutoHide()"
          >
            {{ timeLabel }}
          </button>
        </div>

        <div class="relative flex items-center gap-0.5">
          <div
            v-if="speedMenuOpen"
            class="absolute bottom-12 right-0 flex items-center gap-1 rounded-full bg-black/85 p-1 ring-1 ring-inset ring-white/15 backdrop-blur-md"
            role="menu"
            aria-label="播放速度"
          >
            <button
              v-for="speed in SPEED_OPTIONS"
              :key="speed"
              type="button"
              role="menuitemradio"
              :aria-checked="playbackRate === speed"
              class="rounded-full px-2.5 py-1.5 text-xs font-medium tabular-nums transition-colors"
              :class="playbackRate === speed ? 'bg-white text-black' : 'text-white/85 hover:bg-white/10'"
              @click="selectSpeed(speed)"
            >
              {{ speed }}x
            </button>
          </div>

          <button
            type="button"
            class="grid h-11 min-w-[44px] place-items-center rounded-full px-2 text-[13px] font-semibold tabular-nums text-white active:bg-white/15"
            aria-label="播放速度"
            :aria-expanded="speedMenuOpen"
            @click="toggleSpeedMenu"
          >
            {{ playbackRate }}x
          </button>

          <button
            type="button"
            class="grid size-11 shrink-0 place-items-center rounded-full text-white active:bg-white/15"
            :aria-label="isMuted ? '取消静音' : '静音'"
            @click="toggleMute"
          >
            <VolumeX v-if="isMuted" :size="20" aria-hidden="true" />
            <Volume2 v-else :size="20" aria-hidden="true" />
          </button>

          <button
            type="button"
            data-testid="landscape-fullscreen-btn"
            class="grid size-11 shrink-0 place-items-center rounded-full text-white active:bg-white/15"
            :aria-label="isLandscapeFullscreen ? '退出横屏全屏' : '横屏全屏'"
            @click="toggleLandscapeFullscreen"
          >
            <Minimize2 v-if="isLandscapeFullscreen" :size="20" aria-hidden="true" />
            <Maximize2 v-else :size="20" aria-hidden="true" />
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.he-mobile-top-bar {
  padding-top: calc(12px + env(safe-area-inset-top, 0px));
  padding-left: max(14px, env(safe-area-inset-left, 0px));
  padding-right: max(14px, env(safe-area-inset-right, 0px));
}

.he-mobile-bottom-bar {
  padding-left: max(14px, env(safe-area-inset-left, 0px));
  padding-right: max(14px, env(safe-area-inset-right, 0px));
  padding-bottom: calc(12px + var(--he-safe-bottom, env(safe-area-inset-bottom, 0px)));
}

.he-mobile-video.is-css-landscape {
  position: fixed;
  top: 50%;
  left: 50%;
  z-index: 250;
  transform: translate(-50%, -50%) rotate(90deg);
}

.he-mobile-video.is-css-landscape .he-mobile-top-bar {
  padding-top: 12px;
  padding-left: max(16px, env(safe-area-inset-top, 0px));
  padding-right: max(16px, var(--he-safe-bottom, env(safe-area-inset-bottom, 0px)));
}

.he-mobile-video.is-css-landscape .he-mobile-bottom-bar {
  padding-bottom: 12px;
  padding-left: max(16px, env(safe-area-inset-top, 0px));
  padding-right: max(16px, var(--he-safe-bottom, env(safe-area-inset-bottom, 0px)));
}

.scrollbar-none {
  scrollbar-width: none;
  -ms-overflow-style: none;
}
.scrollbar-none::-webkit-scrollbar {
  display: none;
}
</style>
