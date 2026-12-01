import { computed, watch, type Ref } from 'vue'
import { useZoomScroller, type ZoomScrollerOptions } from './useZoomScroller'
import { useWebtoonDocument } from './useWebtoonDocument'
import { useNativeWebtoonZoom } from './useNativeWebtoonZoom'

/** Mobile uses native-1x vertical scroll with unlocked 2D zoom/pan; desktop keeps mouse/keyboard zoom. */
export function useWebtoonScroller(options: Omit<ZoomScrollerOptions, 'centered' | 'boundedPinch'> & { native: Ref<boolean>; onScroll: () => void }) {
  const zoom = useZoomScroller({ ...options, boundedPinch: true, keyboard: () => !options.native.value && (options.keyboard?.() ?? true) })
  let active = false, scrolled = false, startX = 0, startY = 0
  const moved = (touch?: Touch) => !!touch && Math.hypot(touch.clientX - startX, touch.clientY - startY) > 8
  const onScroll = () => {
    if (active) scrolled = true
    options.onScroll()
  }
  const nativeZoom = useNativeWebtoonZoom({
    active: options.native,
    scroller: options.scroller,
    content: options.content,
    maxScale: options.maxScale,
    doubleTapScale: options.doubleTapScale,
    onScroll,
    onPinchStart: options.onPinchStart,
    onDoubleTap: options.onDoubleTap,
  })
  watch(options.native, enabled => { active = false; scrolled = false; if (enabled) zoom.reset() }, { flush: 'sync' })
  useWebtoonDocument(options.native, onScroll)
  return {
    ...zoom,
    scale: computed(() => options.native.value ? nativeZoom.scale.value : zoom.scale.value),
    isZoomed: computed(() => options.native.value ? nativeZoom.isZoomed.value : zoom.isZoomed.value),
    zoomPercent: computed(() => options.native.value ? nativeZoom.zoomPercent.value : zoom.zoomPercent.value),
    isGesturing: computed(() => options.native.value ? nativeZoom.isGesturing.value : zoom.isGesturing.value),
    zoomTo: (desired: number, clientX?: number, clientY?: number, animated = true) =>
      options.native.value ? nativeZoom.zoomTo(desired, clientX, clientY, animated) : zoom.zoomTo(desired, clientX, clientY, animated),
    zoomIn: (step?: number) => options.native.value ? nativeZoom.zoomIn(step) : zoom.zoomIn(step),
    zoomOut: (step?: number) => options.native.value ? nativeZoom.zoomOut(step) : zoom.zoomOut(step),
    reset: (animated = false) => options.native.value ? nativeZoom.reset(animated) : zoom.reset(animated),
    onScroll,
    onTouchStart(event: TouchEvent) {
      if (options.native.value) return
      if (!active) { scrolled = false; startX = event.touches[0]?.clientX ?? 0; startY = event.touches[0]?.clientY ?? 0 }
      active = true
      if (event.touches.length !== 1) scrolled = true
      zoom.onTouchStart(event)
    },
    onTouchMove(event: TouchEvent) {
      if (options.native.value) return
      if (event.touches.length !== 1 || moved(event.touches[0])) scrolled = true
      zoom.onTouchMove(event)
    },
    onTouchEnd(event: TouchEvent) {
      if (options.native.value) return
      if (event.type === 'touchcancel' || moved(event.changedTouches[0])) scrolled = true
      active = event.touches.length > 0
      zoom.onTouchEnd(event)
    },
    onGesture(event: Event) { if (!options.native.value) zoom.onGesture(event) },
    onMouseDown(event: MouseEvent) { if (!options.native.value) zoom.onMouseDown(event) },
    wasDoubleTap: () => options.native.value ? nativeZoom.wasDoubleTap() : zoom.wasDoubleTap(),
    wasGesture() {
      if (options.native.value) return nativeZoom.wasGesture()
      const suppress = zoom.wasGesture() || scrolled; scrolled = false; return suppress
    },
  }
}
