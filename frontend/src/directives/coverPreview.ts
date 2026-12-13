import type { ObjectDirective } from 'vue'
import { authUrl, STREAM_URL } from '../config'
import type { Media } from '../types'

type Cover = Pick<Media, 'id' | 'media_type' | 'is_missing' | 'progress'>
type Binding = { id: number; progress: number; dispose: () => void }
const bindings = new WeakMap<HTMLElement, Binding>()
let stopActive: (() => void) | undefined

function allowPreview(event: PointerEvent) {
  const connection = (navigator as Navigator & { connection?: { saveData?: boolean } }).connection
  return event.pointerType === 'mouse' && !event.buttons && !document.hidden &&
    !connection?.saveData && window.matchMedia?.('(any-hover: hover) and (any-pointer: fine)').matches &&
    !window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

// Bind to the cover image, leaving overlays and card click handlers untouched.
// Rows use a full-width button over the thumbnail, so listen on its parent row.
function bind(image: HTMLImageElement, media: Cover, row: boolean) {
  const existing = bindings.get(image)
  const id = media.media_type === 'video' && !media.is_missing ? media.id : 0
  if (existing?.id === id && existing.progress === media.progress) return
  existing?.dispose()
  const frame = image.parentElement
  const host = row ? frame?.parentElement : frame
  if (!id || !frame || !host) return

  const enter = (event: PointerEvent) => {
    if (!allowPreview(event)) return
    stopActive?.()
    const controller = new AbortController()
    const { signal } = controller
    let video: HTMLVideoElement | undefined
    const stop = () => {
      if (signal.aborted) return
      cancel = undefined
      controller.abort()
      clearTimeout(timer)
      if (stopActive === stop) stopActive = undefined
      if (!video) return
      video.pause()
      video.removeAttribute('src')
      video.load()
      video.remove()
      frame.classList.remove('is-previewing')
    }
    stopActive = stop
    const timer = window.setTimeout(() => {
      if (!image.isConnected || document.hidden) return stop()
      const player = video = document.createElement('video')
      player.className = 'he-cover-preview'
      player.muted = true
      player.defaultMuted = true
      player.playsInline = true
      player.disablePictureInPicture = true
      player.disableRemotePlayback = true
      player.setAttribute('aria-hidden', 'true')
      // Use the normal authenticated range stream, without mounting the detail
      // player, its watch-history writes, or its progress event handlers.
      let start = 0
      player.addEventListener('loadedmetadata', () => {
        const duration = player.duration
        if (!Number.isFinite(duration) || duration <= 12) return
        const resume = media.progress > 0 && media.progress < duration - 12
        start = resume ? media.progress : Math.min(duration * 0.1, 30)
        player.currentTime = start
      }, { signal, once: true })
      player.addEventListener('playing', () => {
        if (!player.videoWidth) return stop()
        frame.classList.add('is-previewing')
      }, { signal, once: true })
      player.addEventListener('timeupdate', () => {
        if (player.currentTime >= start + 12) player.currentTime = start
      }, { signal })
      player.addEventListener('ended', () => {
        player.currentTime = start
        void player.play().catch(stop)
      }, { signal })
      player.addEventListener('error', stop, { signal })
      image.after(player)
      player.src = authUrl(STREAM_URL + '/' + id)
      void player.play().catch(stop)
    }, 350)

    host.addEventListener('pointerleave', stop, { signal })
    host.addEventListener('pointercancel', stop, { signal })
    document.addEventListener('pointerdown', stop, { signal, capture: true })
    document.addEventListener('click', stop, { signal, capture: true })
    document.addEventListener('visibilitychange', stop, { signal })
    document.addEventListener('scroll', stop, { signal, capture: true, passive: true })
    window.addEventListener('blur', stop, { signal })
    window.addEventListener('pagehide', stop, { signal })
    window.addEventListener('keydown', stop, { signal })
    cancel = stop
  }

  let cancel: (() => void) | undefined
  host.addEventListener('pointerenter', enter)
  bindings.set(image, {
    id, progress: media.progress,
    dispose() {
      cancel?.()
      host.removeEventListener('pointerenter', enter)
      bindings.delete(image)
    },
  })
}

export const vCoverPreview: ObjectDirective<HTMLImageElement, Cover, 'row'> = {
  mounted: (image, binding) => bind(image, binding.value, !!binding.modifiers.row),
  updated: (image, binding) => bind(image, binding.value, !!binding.modifiers.row),
  beforeUnmount: image => bindings.get(image)?.dispose(),
}
