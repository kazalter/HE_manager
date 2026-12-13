import { watch, type Ref } from 'vue'
import { authHeaders, authIdentity } from '../auth'
import { API_BASE_URL } from '../config'
import type { Media, ViewingStats } from '../types'
import { newClientRequestId } from '../utils/assistantApi'

export interface ViewingRules {
  video_seconds: number
  video_percent: number
  manga_seconds: number
  manga_pages: number
  idle_seconds: number
  merge_minutes: number
}

// Mounted exclusively in the full reader/player. Cover previews have no tracker.
export function useViewing(media: Ref<Media>, video: Ref<HTMLVideoElement | null>,
  visiblePages: () => number[], totalPages: Ref<number | null>) {
  watch(() => media.value.id, (id, _, onCleanup) => {
    const item = media.value
    const identity = authIdentity()
    const manga = item.media_type === 'manga'
    if (!identity || item.is_missing || (!manga && item.media_type !== 'video')) return
    const url = API_BASE_URL + '/stats/viewing/' + id
    const headers = { ...authHeaders(), 'Content-Type': 'application/json' }
    let rules: ViewingRules | undefined
    let visit = newClientRequestId()
    const seen = new Set<number>()
    let active = 0, sent = 0, retryAt = 0, lastActive = Date.now()
    let lastTick = performance.now(), interaction = lastTick
    let previousVideo: HTMLVideoElement | null = null, position = 0
    let completed = false
    let duration = item.duration || 0
    let lastPages = '', disposed = false, revision = 0
    function publish(stats?: ViewingStats) {
      if (!stats || authIdentity() !== identity) return
      if (!disposed && media.value.id === id) media.value.viewing = stats
      window.dispatchEvent(new CustomEvent('he:viewing', { detail: stats }))
    }
    async function load() {
      try {
        const res = await fetch(url, { headers })
        if (!res.ok) return
        const data = await res.json()
        if (disposed || authIdentity() !== identity) return
        rules = data.rules
        clearInterval(retryLoad)
        publish(data.viewing)
      } catch { /* Retry while the viewer stays open. */ }
    }
    const retryLoad = window.setInterval(() => {
      if (!rules && identity === authIdentity()) void load()
    }, 15000)
    void load()

    async function flush(force = false) {
      if (!rules || authIdentity() !== identity) return
      const ms = Math.floor(active)
      if (ms <= sent || (!force && (Date.now() < retryAt || (sent && ms - sent < 15000)))) return
      if (manga) {
        const required = Math.min(rules.manga_pages, totalPages.value || item.page_count || rules.manga_pages)
        if (ms < rules.manga_seconds * 1000 || seen.size < required) return
      } else if (ms < Math.round(1000 * Math.min(rules.video_seconds,
        duration ? duration * rules.video_percent / 100 : Infinity))) return
      const request = ++revision
      sent = ms
      try {
        const res = await fetch(url, { method: 'POST', headers, keepalive: true,
          body: JSON.stringify({ visit, active_ms: ms, pages: seen.size, duration, ...(completed && { completed }) }) })
        if (!res.ok) throw Error()
        const data = await res.json()
        if (request !== revision) return
        if (!data.accepted) throw Error()
        publish(data.viewing)
      } catch {
        if (request === revision) { sent = 0; retryAt = Date.now() + 5000 }
      }
    }
    function resetBaseline() {
      lastTick = performance.now()
      previousVideo = null
    }
    function interact() { interaction = performance.now() }
    function tick(finishing = false) {
      const now = performance.now(), elapsed = now - lastTick
      lastTick = now
      if (document.hidden || identity !== authIdentity() || elapsed > 2000) {
        previousVideo = null
        return
      }
      let credit = 0, reachedEnd = false
      let pages: number[] = []
      if (manga) {
        pages = visiblePages()
        const count = totalPages.value || item.page_count || 0
        reachedEnd = count > 0 && pages.includes(count - 1)
        const key = pages.join(',')
        if (key && key !== lastPages) interaction = now
        lastPages = key
        if (pages.length && now - interaction <= (rules?.idle_seconds ?? 180) * 1000) credit = elapsed
      } else {
        const element = video.value
        if (!element || element.seeking || (!finishing && (element.paused || element.ended || element.readyState < 3))) {
          previousVideo = null
          return
        }
        if (!duration && Number.isFinite(element.duration)) duration = element.duration
        const played = (element.currentTime - position) * 1000 / element.playbackRate
        if (previousVideo === element && played > 0 && played <= elapsed + 180) credit = Math.min(played, elapsed)
        // A seek, buffering or resuming past the threshold cannot produce a crossing.
        const length = Number.isFinite(element.duration) && element.duration > 0 ? element.duration : duration
        reachedEnd = length > 0 && position < length * 0.95 && element.currentTime >= length * 0.95
        previousVideo = element
        position = element.currentTime
      }
      if (!credit) return
      if (rules && Date.now() - lastActive > rules.merge_minutes * 60000) {
        void flush(true)
        visit = newClientRequestId()
        active = sent = retryAt = 0
        completed = false
        seen.clear()
        revision++
      }
      lastActive = Date.now()
      for (const page of pages) seen.add(page)
      active += credit
      const justFinished = reachedEnd && !completed
      completed ||= reachedEnd
      void flush(justFinished)
    }
    const stopVideo = watch(video, (element, _, cleanup) => {
      resetBaseline()
      if (!element) return
      const start = () => {
        resetBaseline()
        previousVideo = element
        position = element.currentTime
      }
      const interrupt = (event: Event) => {
        if (event.type === 'pause' || event.type === 'ended') tick(true)
        resetBaseline()
        void flush(true)
      }
      element.addEventListener('playing', start)
      const events = ['seeking', 'seeked', 'waiting', 'pause', 'ended', 'ratechange']
      for (const name of events) element.addEventListener(name, interrupt)
      cleanup(() => {
        element.removeEventListener('playing', start)
        for (const name of events) element.removeEventListener(name, interrupt)
      })
    }, { immediate: true })
    const inputs = ['pointerdown', 'keydown', 'wheel', 'touchmove', 'scroll']
    if (manga) for (const name of inputs) document.addEventListener(name, interact, { passive: true, capture: true })
    const visibility = () => { resetBaseline(); void flush(true) }
    document.addEventListener('visibilitychange', visibility)
    window.addEventListener('pagehide', visibility)
    const timer = window.setInterval(tick, manga ? 500 : 250)
    onCleanup(() => {
      disposed = true
      clearInterval(timer)
      clearInterval(retryLoad)
      stopVideo()
      if (manga) for (const name of inputs) document.removeEventListener(name, interact, true)
      document.removeEventListener('visibilitychange', visibility)
      window.removeEventListener('pagehide', visibility)
      void flush(true)
    })
  }, { immediate: true })
}
