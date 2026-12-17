import { dragFraction, selectClip, type Action } from './interaction'

export function trackOf(a: Action) {
  return (a.type ?? (a.clicks.length ? 7 : 2)) < 6 ? 1 : a.trackIndex ?? (Number(a.id) || 1)
}

interface PlayerHooks {
  start(track: number, name: string, instant: boolean): number
  pose(track: number, seconds: number, alpha: number): void
  clear(track: number, fade: number): void
  idle(name: string): void
  voice(action: Action, index?: number): void
  scene(action: Action): void
  complete(id: string): void
}

type Phase = 'run' | 'held' | 'drag' | 'recover' | 'repeat'
interface Motion {
  action: Action
  name: string
  duration: number
  position: number
  target: number
  step: number
  phase: Phase
  until: number
  repeats: number
  elapsed: number
}

// The animation clock is shared with Spine, so pause also freezes deadlines.
export class Playback {
  private clock = 0
  private debounce = 0
  private layers = new Map<number, Motion>()
  private byId = new Map<string, Action>()
  private enabled = new Map<string, boolean>()
  private clicked = new Set<string>()
  private order = new Map<string, number>()
  private pendingIdle?: { at: number; action: Action }
  private next?: { id: number; at: number }

  private clips: string[]
  private output: PlayerHooks

  constructor(actions: Action[], clips: string[], output: PlayerHooks) {
    this.clips = clips
    this.output = output
    for (const a of actions) this.byId.set(a.id, a)
  }

  private layer(id: number) {
    const a = this.byId.get(String(id))
    return a && this.layers.get(trackOf(a))
  }

  private conditions(a: Action) {
    if (!a.conditions) return true
    const [id, min, max] = a.conditions
    const entry = this.layer(id)
    const progress = entry?.position ?? 0
    if (max !== undefined) return progress >= min && progress <= max
    return min === 0 ? !entry : !!entry && progress >= min
  }

  visible(a: Action) {
    return !this.entering && a.rects.length > 0 && (this.enabled.get(a.id) ?? !a.hidden) && this.conditions(a)
      && !a.noClick?.some(id => this.layer(id)?.position)
      && !a.needClicks?.some(id => !this.clicked.has(String(id)))
  }

  progress(id: number) {
    const m = this.layer(id)
    return !m ? 0 : m.phase === 'held' ? m.position : -1
  }

  get entering() { return this.layers.get(1)?.name === 'in' }

  skipIntro() {
    if (!this.entering) return
    this.remove(1, .1)
    this.debounce = 0
  }

  get busy() { return this.layers.has(1) }
  get current() {
    let name = ''
    for (const motion of this.layers.values()) {
      if (motion.phase !== 'held') name = motion.name
    }
    return name
  }

  private activate(a: Action, invert: boolean) {
    for (const [id, flag] of Object.entries(a.activation)) this.enabled.set(id, (flag === 1) !== invert)
  }

  private remove(track: number, fade = 0) {
    const motion = this.layers.get(track)
    if (!motion) return
    if (motion.step) this.activate(motion.action, true)
    this.layers.delete(track)
    this.output.clear(track, fade)
  }

  resetTracks(ids: number[]) {
    for (const id of ids) {
      const a = this.byId.get(String(id))
      if (a) this.remove(trackOf(a), .2)
    }
  }

  snapshot() {
    const steps: Record<string, number> = {}
    for (const [track, m] of this.layers) if (m.step) steps[track] = m.step
    return steps
  }

  restore(steps: Record<string, number>, map?: Record<string, string>) {
    for (const [from, to] of Object.entries(map ?? {})) {
      const a = this.byId.get(to)
      const step = steps[from]
      if (!a) continue
      if (!step) {
        this.remove(trackOf(a))
        continue
      }
      if (!a.clicks[step - 1] || !this.clips.includes(a.name)) continue
      const motion = this.start(a, a.name, step, true)
      motion.position = motion.target
      this.activate(a, step % 2 === 0)
      this.pose(motion)
      this.hold(motion)
    }
  }

  private changeIdle(a: Action) {
    const steps = this.snapshot()
    const keep = new Set([trackOf(a)])
    for (const id of a.idle?.keep ?? []) {
      const kept = this.byId.get(String(id))
      if (kept) keep.add(trackOf(kept))
    }
    for (const track of this.layers.keys()) if (!keep.has(track)) this.remove(track)
    if (a.idle && this.clips.includes(a.idle.anim)) this.output.idle(a.idle.anim)
    this.restore(steps, a.inherit)
  }

  private start(action: Action, name: string, step = 0, instant = false) {
    const track = trackOf(action)
    const previous = this.layers.get(track)
    const duration = this.output.start(track, name, instant || !!action.noFade)
    const motion: Motion = {
      action, name, duration: Math.max(.001, duration),
      position: step > 1 ? previous?.position ?? 0 : 0,
      target: action.clicks[step - 1] ?? action.actions?.stopPerc ?? 1,
      step, phase: 'run', until: 0, repeats: action.actions?.stopCount ?? 3, elapsed: instant ? 1 : 0,
    }
    this.layers.delete(track)
    this.layers.set(track, motion)
    this.pose(motion)
    return motion
  }

  private pose(m: Motion) {
    const track = trackOf(m.action)
    const fade = track === 1 && !m.action.noFade && m.phase !== 'drag'
    this.output.pose(track, m.position * m.duration, fade ? Math.min(1, m.elapsed / .2) : 1)
  }

  trigger(id: string | number, force = true) {
    const a = this.byId.get(String(id))
    return !!a && this.play(a, force ? 'force' : 'auto')
  }

  play(a: Action, source: 'tap' | 'auto' | 'force' = 'tap') {
    if (source === 'tap' && !this.visible(a)) return false
    if (a.switch && !a.switch.via && !a.switch.ms) {
      this.output.scene(a)
      return true
    }
    if (source === 'tap' && this.clock < this.debounce) return false
    if (!this.conditions(a)) return false
    const track = trackOf(a)
    const old = this.layers.get(track)
    if (source !== 'force') {
      if (this.busy && (track === 1 || a.needIdle || a.guochange) && !a.actions) return false
      if (old && (a.guochange || a.clicks.length) && old.phase !== 'held') return false
      if (a.noClick?.some(id => this.layer(id)?.position) ||
          a.needClicks?.some(id => !this.clicked.has(String(id)))) return false
    }
    if (old && a.actions) {
      if (old.action.id !== a.id || old.position < a.actions.stopPerc ||
          old.position > a.actions.stopLimit || old.repeats <= 0) return false
      old.repeats--
      old.position = a.actions.stopPerc
      old.target = 1
      old.phase = 'run'
      this.debounce = this.clock + .5
      return true
    }
    this.clicked.add(a.id)
    this.resetTracks(a.reset7 ?? [])
    const name = selectClip(a, this.clips, this.order)
    const step = track !== 1 && a.clicks.length ? ((this.layers.get(track)?.step ?? 0) % a.clicks.length) + 1 : 0
    this.activate(a, !!step && step % 2 === 0)
    if (a.idle) this.pendingIdle = { action: a, at: this.clock + a.idle.delay / 1000 }
    this.debounce = this.clock + (name ? .5 : 0)
    if (name && this.clips.includes(name)) {
      this.start(a, name, step)
      const variant = a.order?.indexOf(name) ?? a.random?.findIndex(([n]) => n === name)
      this.output.voice(a, step ? step - 1 : variant)
    } else if (!a.switch) {
      if (a.audio.length) this.output.voice(a)
      this.finish(a)
    }
    if (a.switch) this.output.scene(a)
    return true
  }

  beginDrag(a: Action) {
    const old = this.layers.get(trackOf(a))
    if (!this.visible(a) || this.busy || old?.phase === 'recover') return false
    if (!a.object) {
      if (!a.drag || !this.clips.includes(a.name)) return false
      const m = old?.name === a.name ? old : this.start(a, a.name, 0, true)
      m.phase = 'drag'
    }
    this.clicked.add(a.id)
    this.output.voice(a)
    return true
  }

  drag(a: Action, dx: number, dy: number) {
    const m = this.layers.get(trackOf(a))
    if (m?.phase !== 'drag') return
    m.position = dragFraction(a, dx, dy, m.position).progress
    this.pose(m)
  }

  release(a: Action, cancelled = false) {
    const m = this.layers.get(trackOf(a))
    if (m?.phase !== 'drag') return
    const stop = a.drag?.stopTime ?? -1
    const split = a.drag?.splitPerc ?? 1
    if (cancelled) this.remove(trackOf(a))
    else if (stop < 0) m.phase = 'held'
    else {
      m.phase = 'recover'
      m.until = this.clock + stop
      m.target = split !== 1 && split - m.position < .01 ? 1 : 0
    }
  }

  private hold(m: Motion) {
    m.phase = 'held'
    m.until = m.action.timeout && m.position ? this.clock + m.action.timeout / 1000 : Infinity
  }

  private finish(a: Action) {
    if (a.nextClick) this.next = { at: this.clock, id: a.nextClick }
    this.output.complete(a.id)
  }

  private advance(track: number, m: Motion, delta: number) {
    if (m.phase === 'drag') return
    if (m.phase !== 'run') {
      if (this.clock < m.until) return
      if (m.phase === 'held') {
        if (!m.step) return
        m.target = 0
        m.step = m.action.clicks.length
      }
      m.phase = 'run'
    }
    m.elapsed += delta
    const diff = m.target - m.position
    m.position += Math.sign(diff) * Math.min(Math.abs(diff), delta / m.duration)
    this.pose(m)
    if (Math.abs(m.position - m.target) > 1e-7) return
    const a = m.action
    if (a.actions && m.target !== 1) {
      m.target = 1
      m.phase = 'repeat'
      m.until = this.clock + a.actions.stopTime
      return
    }
    if (m.step && m.step < a.clicks.length) this.hold(m)
    else if (m.step || track === 1 || a.guochange || a.noFade || a.drag) this.remove(track, m.step ? 0 : .5)
    else this.hold(m)
    this.finish(a)
  }

  tick(delta: number) {
    this.clock += delta
    for (const [track, motion] of [...this.layers]) {
      if (this.layers.get(track) === motion) this.advance(track, motion, delta)
    }
    if (this.pendingIdle && this.clock >= this.pendingIdle.at) {
      const { action } = this.pendingIdle
      this.pendingIdle = undefined
      this.changeIdle(action)
    }
    if (this.next && this.clock >= this.next.at) {
      const { id } = this.next
      this.next = undefined
      if (this.busy) this.next = { id, at: this.clock + .501 }
      else this.trigger(id, false)
    }
  }
}
