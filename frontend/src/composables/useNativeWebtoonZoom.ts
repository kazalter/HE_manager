import { computed, onBeforeUnmount, ref, watch, type Ref } from 'vue'
import { animateFrames, springAtRest, stepSpring, type SpringValue } from '../utils/spring'

export interface NativeWebtoonZoomOptions {
  active: Ref<boolean>
  scroller: Ref<HTMLElement | null>
  content: Ref<HTMLElement | null>
  maxScale?: () => number
  doubleTapScale?: () => number
  onScroll: () => void
  onPinchStart?: () => void
  onDoubleTap?: () => void
}

const SPRING_OMEGA = 24
const TAP_SLOP = 10
const TAP_MS = 350
const DOUBLE_TAP_MS = 300
const DOUBLE_TAP_SLOP = 30

interface PinchState {
  s0: number
  d0: number
  mx0: number
  my0: number
  panX0: number
  scrollY0: number
  contentDocTop: number
  contentTopViewport: number
  contentHeight: number
  liveScale: number
  livePanX: number
  liveScrollY: number
}

interface PanState {
  startX: number
  startY: number
  lastX: number
  lastY: number
  panY: number
  moved: boolean
  samples: Array<{ t: number; dx: number; dy: number }>
}

const clamp = (value: number, low: number, high: number) => Math.max(low, Math.min(high, value))

/**
 * Hybrid zoom and unlocked 2D pan for mobile native document webtoon:
 * - At 1x scale: 1-finger vertical scrolling stays 100% native (no preventDefault).
 * - When zoomed (> 1x): 1-finger dragging intercepts touchmove to pan both X and Y
 *   simultaneously with zero browser axis-rail locking, plus 2D inertial glide.
 * - 2-finger pinch & double-tap zoom smoothly via GPU transform then commit --he-zoom.
 */
export function useNativeWebtoonZoom(options: NativeWebtoonZoomOptions) {
  const scale = ref(1)
  const isZoomed = computed(() => scale.value > 1.001)
  const zoomPercent = computed(() => Math.round(scale.value * 100))
  const isGesturing = ref(false)

  const maxScale = () => Math.max(1, options.maxScale?.() ?? 5)
  const viewWidth = () => Math.max(1, window.innerWidth)
  const viewHeight = () => Math.max(1, window.visualViewport?.height ?? window.innerHeight)
  const maxPanX = (s = scale.value) => Math.max(0, viewWidth() * (s - 1))
  const maxScrollY = () => Math.max(0, (options.content.value?.offsetHeight ?? document.documentElement.scrollHeight) - viewHeight())

  let panX = 0
  let pinch: PinchState | null = null
  let pan: PanState | null = null
  let tap: { x: number; y: number; time: number; moved: boolean } | null = null
  let lastTap: { x: number; y: number; time: number } | null = null
  let suppressClick = false
  let doubleTapAt = 0
  let stopSpring: (() => void) | null = null
  let springTarget: { scale: number; panX: number; scrollY: number } | null = null
  let inertiaFrame = 0
  let boundTarget: HTMLElement | null = null

  const cancelInertia = () => {
    if (inertiaFrame) {
      cancelAnimationFrame(inertiaFrame)
      inertiaFrame = 0
    }
  }

  const cancelSpring = () => {
    stopSpring?.()
    stopSpring = null
    springTarget = null
  }

  const applyTransformOnly = (s = scale.value) => {
    const content = options.content.value
    if (!content) return
    content.style.transformOrigin = '0 0'
    content.style.willChange = ''
    content.style.transform = s > 1.001 ? `translate3d(${-panX}px, 0, 0)` : ''
  }

  const applyCommitted = (nextScale: number, nextPanX: number, nextScrollY: number) => {
    const clampedScale = clamp(nextScale, 1, maxScale())
    const content = options.content.value
    const k = clampedScale / scale.value
    const estimatedDocTop = content ? content.getBoundingClientRect().top + window.scrollY : 0
    const estimatedHeight = content ? content.offsetHeight * k : document.documentElement.scrollHeight
    scale.value = clampedScale
    panX = clampedScale > 1.001 ? clamp(nextPanX, 0, maxPanX(clampedScale)) : 0
    if (content) {
      content.style.setProperty('--he-zoom', String(clampedScale))
      applyTransformOnly(clampedScale)
    }
    const maxY = Math.max(0, (content ? Math.max(estimatedHeight, content.offsetHeight) : estimatedHeight) + estimatedDocTop - viewHeight())
    window.scrollTo(0, clamp(nextScrollY, 0, maxY))
    options.onScroll()
  }

  const finishSpringNow = () => {
    if (!springTarget) return
    const target = springTarget
    cancelSpring()
    isGesturing.value = false
    applyCommitted(target.scale, target.panX, target.scrollY)
  }

  const zoomTo = (desired: number, clientX?: number, clientY?: number, animated = true) => {
    cancelInertia()
    cancelSpring()
    const nextScale = clamp(desired, 1, maxScale())
    const content = options.content.value
    if (!content || !options.active.value) {
      scale.value = nextScale
      panX = nextScale > 1.001 ? clamp(panX, 0, maxPanX(nextScale)) : 0
      if (content) {
        content.style.setProperty('--he-zoom', String(nextScale))
        applyTransformOnly(nextScale)
      }
      return
    }

    const s0 = scale.value
    const k = nextScale / s0
    const scrollY0 = window.scrollY
    const contentTopViewport = content.getBoundingClientRect().top
    const contentDocTop = contentTopViewport + scrollY0
    const contentHeight = content.offsetHeight
    const focalX = clientX ?? viewWidth() / 2
    const focalY = clientY ?? viewHeight() / 2

    const lx = focalX + panX
    const ly = focalY - contentTopViewport
    const targetPanX = clamp(k * lx - focalX, 0, maxPanX(nextScale))
    const maxY = Math.max(0, contentHeight * k + contentDocTop - viewHeight())
    const targetScrollY = clamp(scrollY0 + k * ly - (focalY - contentTopViewport), 0, maxY)

    if (!animated) {
      isGesturing.value = false
      applyCommitted(nextScale, targetPanX, targetScrollY)
      return
    }

    isGesturing.value = true
    springTarget = { scale: nextScale, panX: targetPanX, scrollY: targetScrollY }
    const targetTx = -targetPanX
    const targetTy = scrollY0 - targetScrollY
    content.style.transformOrigin = '0 0'
    content.style.willChange = 'transform'

    const springs: Record<'k' | 'tx' | 'ty', SpringValue> = {
      k: { value: 1, velocity: 0, target: k },
      tx: { value: -panX, velocity: 0, target: targetTx },
      ty: { value: 0, velocity: 0, target: targetTy },
    }
    stopSpring = animateFrames(elapsed => {
      for (const spring of Object.values(springs)) stepSpring(spring, elapsed, SPRING_OMEGA)
      const done = springAtRest(springs.k, 0.0005) && springAtRest(springs.tx, 0.3) && springAtRest(springs.ty, 0.3)
      if (done) {
        stopSpring = null
        springTarget = null
        isGesturing.value = false
        applyCommitted(nextScale, targetPanX, targetScrollY)
        return false
      }
      content.style.transform = `translate3d(${springs.tx.value}px, ${springs.ty.value}px, 0) scale(${springs.k.value})`
      return true
    })
  }

  const zoomIn = (step = 0.25) => zoomTo(scale.value + step)
  const zoomOut = (step = 0.25) => zoomTo(scale.value - step)
  const reset = (animated = false) => {
    cancelInertia()
    cancelSpring()
    pinch = null
    pan = null
    isGesturing.value = false
    if (scale.value <= 1.001 && panX === 0) {
      if (options.content.value) {
        options.content.value.style.setProperty('--he-zoom', '1')
        options.content.value.style.transform = ''
        options.content.value.style.willChange = ''
      }
      return
    }
    if (!animated || !options.active.value || !options.content.value) {
      const content = options.content.value
      const s0 = scale.value
      const prevScrollY = window.scrollY
      scale.value = 1
      panX = 0
      if (content) {
        content.style.setProperty('--he-zoom', '1')
        content.style.transform = ''
        content.style.transformOrigin = ''
        content.style.willChange = ''
      }
      if (options.active.value && s0 > 1.001) {
        window.scrollTo(0, clamp(prevScrollY / s0, 0, maxScrollY()))
      }
      return
    }
    zoomTo(1, undefined, undefined, true)
  }

  const midpoint = (touches: TouchList) => ({
    x: (touches[0]!.clientX + touches[1]!.clientX) / 2,
    y: (touches[0]!.clientY + touches[1]!.clientY) / 2,
    d: Math.max(1, Math.hypot(touches[0]!.clientX - touches[1]!.clientX, touches[0]!.clientY - touches[1]!.clientY)),
  })

  const startPinch = (touches: TouchList) => {
    const content = options.content.value
    if (!content) return
    cancelInertia()
    finishSpringNow()
    pan = null
    const point = midpoint(touches)
    const contentTopViewport = content.getBoundingClientRect().top
    const scrollY0 = window.scrollY
    content.style.transformOrigin = '0 0'
    content.style.willChange = 'transform'
    pinch = {
      s0: scale.value,
      d0: point.d,
      mx0: point.x,
      my0: point.y,
      panX0: panX,
      scrollY0,
      contentDocTop: contentTopViewport + scrollY0,
      contentTopViewport,
      contentHeight: content.offsetHeight,
      liveScale: scale.value,
      livePanX: panX,
      liveScrollY: scrollY0,
    }
    isGesturing.value = true
  }

  const startPanFromTouch = (touch: Touch) => {
    pan = {
      startX: touch.clientX,
      startY: touch.clientY,
      lastX: touch.clientX,
      lastY: touch.clientY,
      panY: window.scrollY,
      moved: false,
      samples: [{ t: performance.now(), dx: 0, dy: 0 }],
    }
  }

  const startInertia = (samples: Array<{ t: number; dx: number; dy: number }>) => {
    cancelInertia()
    const now = performance.now()
    const recent = samples.filter(sample => now - sample.t <= 80)
    if (recent.length < 2) return
    const totalDx = recent.reduce((sum, sample) => sum + sample.dx, 0)
    const totalDy = recent.reduce((sum, sample) => sum + sample.dy, 0)
    const dt = Math.max(8, now - recent[0]!.t)
    let vx = -totalDx / dt
    let vy = -totalDy / dt
    if (Math.hypot(vx, vy) < 0.08) return

    let lastTime = now
    let currentY = window.scrollY
    const step = (frameNow: number) => {
      const elapsed = Math.min(32, Math.max(1, frameNow - lastTime))
      lastTime = frameNow
      const decay = Math.pow(0.95, elapsed / 16)
      vx *= decay
      vy *= decay

      const maxX = maxPanX()
      const nextX = clamp(panX + vx * elapsed, 0, maxX)
      if (nextX <= 0 || nextX >= maxX) vx = 0
      panX = nextX

      const maxY = maxScrollY()
      const nextY = clamp(currentY + vy * elapsed, 0, maxY)
      if (nextY <= 0 || nextY >= maxY) vy = 0
      currentY = nextY

      applyTransformOnly()
      window.scrollTo(0, currentY)
      options.onScroll()

      if (Math.hypot(vx, vy) < 0.04) {
        inertiaFrame = 0
        return
      }
      inertiaFrame = requestAnimationFrame(step)
    }
    inertiaFrame = requestAnimationFrame(step)
  }

  const handleTap = (x: number, y: number) => {
    const now = performance.now()
    if (options.doubleTapScale && lastTap && now - lastTap.time < DOUBLE_TAP_MS && Math.hypot(x - lastTap.x, y - lastTap.y) < DOUBLE_TAP_SLOP) {
      lastTap = null
      doubleTapAt = now
      suppressClick = true
      zoomTo(isZoomed.value ? 1 : options.doubleTapScale(), x, y, true)
      options.onDoubleTap?.()
      return
    }
    lastTap = { x, y, time: now }
  }

  const onTouchStart = (event: TouchEvent) => {
    if (!options.active.value) return
    cancelInertia()
    if (event.touches.length >= 2) {
      const wasPinching = !!pinch
      tap = null
      lastTap = null
      suppressClick = true
      startPinch(event.touches)
      if (!wasPinching) options.onPinchStart?.()
      return
    }
    if (!pinch) finishSpringNow()
    if (!pinch && event.touches.length === 1) suppressClick = false
    const touch = event.touches[0]
    tap = touch ? { x: touch.clientX, y: touch.clientY, time: performance.now(), moved: false } : null
    if (!pinch && event.touches.length === 1 && touch && isZoomed.value) {
      startPanFromTouch(touch)
    } else {
      pan = null
    }
  }

  const onTouchMove = (event: TouchEvent) => {
    if (!options.active.value) return
    if (pinch && event.touches.length >= 2) {
      if (event.cancelable) event.preventDefault()
      const content = options.content.value
      if (!content) return
      const point = midpoint(event.touches)
      const nextScale = clamp(pinch.s0 * point.d / pinch.d0, 1, maxScale())
      const k = nextScale / pinch.s0
      const lx = pinch.mx0 + pinch.panX0
      const ly = pinch.my0 - pinch.contentTopViewport
      const rawTx = point.x - k * lx
      const rawTy = point.y - pinch.contentTopViewport - k * ly
      const nextPanX = clamp(-rawTx, 0, maxPanX(nextScale))
      const maxY = Math.max(0, pinch.contentHeight * k + pinch.contentDocTop - viewHeight())
      const nextScrollY = clamp(pinch.scrollY0 - rawTy, 0, maxY)
      const tx = -nextPanX
      const ty = pinch.scrollY0 - nextScrollY
      pinch.liveScale = nextScale
      pinch.livePanX = nextPanX
      pinch.liveScrollY = nextScrollY
      content.style.transform = `translate3d(${tx}px, ${ty}px, 0) scale(${k})`
      return
    }
    const touch = event.touches[0]
    if (pan && touch && isZoomed.value) {
      if (event.cancelable) event.preventDefault()
      const dx = touch.clientX - pan.lastX
      const dy = touch.clientY - pan.lastY
      pan.lastX = touch.clientX
      pan.lastY = touch.clientY
      if (!pan.moved && Math.hypot(touch.clientX - pan.startX, touch.clientY - pan.startY) > TAP_SLOP) {
        pan.moved = true
      }
      const now = performance.now()
      pan.samples.push({ t: now, dx, dy })
      while (pan.samples.length && now - pan.samples[0]!.t > 100) pan.samples.shift()

      panX = clamp(panX - dx, 0, maxPanX())
      pan.panY = clamp(pan.panY - dy, 0, maxScrollY())
      applyTransformOnly()
      window.scrollTo(0, pan.panY)
      options.onScroll()
      return
    }
    // At 1x scale, never call preventDefault so vertical document scroll stays native.
    if (tap && touch && Math.hypot(touch.clientX - tap.x, touch.clientY - tap.y) > TAP_SLOP) {
      tap.moved = true
    }
  }

  const onTouchEnd = (event: TouchEvent) => {
    if (!options.active.value) return
    if (pinch) {
      if (event.type !== 'touchcancel' && event.touches.length >= 2) {
        startPinch(event.touches)
        return
      }
      const committed = pinch
      pinch = null
      isGesturing.value = false
      applyCommitted(committed.liveScale, committed.livePanX, committed.liveScrollY)
      const remaining = event.touches[0]
      if (event.type !== 'touchcancel' && remaining && isZoomed.value) {
        startPanFromTouch(remaining)
        pan!.moved = true
      }
      tap = null
      return
    }
    if (pan) {
      if (event.type !== 'touchcancel' && event.touches.length > 0) {
        const nextTouch = event.touches[0]!
        pan.lastX = nextTouch.clientX
        pan.lastY = nextTouch.clientY
        return
      }
      const finishedPan = pan
      const start = tap
      pan = null
      tap = null
      if (finishedPan.moved) {
        suppressClick = true
        if (event.type !== 'touchcancel') startInertia(finishedPan.samples)
        return
      }
      const touch = event.changedTouches[0]
      if (event.type !== 'touchcancel' && start && touch && performance.now() - start.time < TAP_MS) {
        handleTap(touch.clientX, touch.clientY)
      }
      return
    }
    const start = tap
    tap = null
    const touch = event.changedTouches[0]
    if (event.type === 'touchcancel' || event.touches.length || !start || !touch) return
    if (!start.moved && performance.now() - start.time < TAP_MS) {
      handleTap(touch.clientX, touch.clientY)
    }
  }

  const onGesture = (event: Event) => {
    if (options.active.value && event.cancelable) event.preventDefault()
  }

  const unbind = () => {
    if (!boundTarget) return
    boundTarget.removeEventListener('touchstart', onTouchStart)
    boundTarget.removeEventListener('touchmove', onTouchMove)
    boundTarget.removeEventListener('touchend', onTouchEnd)
    boundTarget.removeEventListener('touchcancel', onTouchEnd)
    boundTarget.removeEventListener('gesturestart', onGesture)
    boundTarget.removeEventListener('gesturechange', onGesture)
    boundTarget = null
  }

  const bind = (target: HTMLElement | null) => {
    if (boundTarget === target) return
    unbind()
    if (!target || !options.active.value) return
    boundTarget = target
    target.addEventListener('touchstart', onTouchStart, { passive: true })
    target.addEventListener('touchmove', onTouchMove, { passive: false })
    target.addEventListener('touchend', onTouchEnd, { passive: true })
    target.addEventListener('touchcancel', onTouchEnd, { passive: true })
    target.addEventListener('gesturestart', onGesture, { passive: false })
    target.addEventListener('gesturechange', onGesture, { passive: false })
  }

  watch([options.active, options.scroller], ([enabled, target]) => {
    if (!enabled) {
      unbind()
      reset(false)
      return
    }
    bind(target)
    if (options.content.value) {
      options.content.value.style.setProperty('--he-zoom', String(scale.value))
    }
  }, { immediate: true, flush: 'post' })

  onBeforeUnmount(() => {
    unbind()
    cancelInertia()
    cancelSpring()
  })

  const wasGesture = () => {
    const suppressed = suppressClick
    suppressClick = false
    return suppressed
  }
  const wasDoubleTap = () => {
    const handled = doubleTapAt > 0 && performance.now() - doubleTapAt < 500
    doubleTapAt = 0
    return handled
  }

  return {
    scale,
    isZoomed,
    zoomPercent,
    isGesturing,
    zoomTo,
    zoomIn,
    zoomOut,
    reset,
    wasGesture,
    wasDoubleTap,
  }
}
