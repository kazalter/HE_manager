import type { Point } from '../bd2/spineStage'

export const library = '/l2d/models/crosscore'
export type Rect = [number, number, number, number, number]
export interface SceneSwitch {
  target: string
  via?: string
  ms: number
  follow?: string
  map?: Record<string, string>
}
export interface Action {
  switch?: SceneSwitch
  order?: string[]
  random?: [string, number][]
  subAction?: boolean
  id: string
  name: string
  rects: Rect[]
  hidden: boolean
  activation: Record<string, number>
  idle?: { anim: string; delay: number }
  clicks: number[]
  timeout: number
  gesture: number
  drag?: { speed: number; limitPerc: number }
  audio: { file: string; text: string }[]
}

export function selectClip(action: Action, clips: string[], cursor: Map<string, number>, roll = Math.random()) {
  const ordered = action.order?.filter(name => clips.includes(name))
  if (ordered?.length) {
    const key = 'order:' + action.id
    const index = cursor.get(key) ?? 0
    cursor.set(key, index + 1)
    return ordered[index % ordered.length]!
  }
  const choices = action.random?.filter(([name]) => clips.includes(name))
  if (choices?.length) {
    let remaining = roll * choices.reduce((sum, [, weight]) => sum + weight, 0)
    for (const [name, weight] of choices) {
      remaining -= weight
      if (remaining < 0) return name
    }
  }
  return action.name
}

export function hitTest(actions: Action[], point: Point) {
  // Later entries are on top. Rotate the point into each rect's local axes.
  return actions.slice().reverse().find(action => action.rects.some(([x, y, width, height, angle]) => {
    const radians = angle * Math.PI / 180
    const c = Math.cos(radians), s = Math.sin(radians)
    const dx = point.x - x, dy = point.y - y
    return Math.abs(dx * c + dy * s) <= width / 2 && Math.abs(dy * c - dx * s) <= height / 2
  }))
}

export function dragFraction(action: Action, dx: number, dy: number) {
  const distance = action.gesture === 3 ? dx : -dy
  const limit = Math.min(1, Math.max(0.05, action.drag?.limitPerc || 1))
  return { limit, progress: Math.min(limit, Math.max(0, distance * (action.drag?.speed || 2) / 1000)) }
}

export interface Sequence { id: string; at: number; index: number }
export function nextStep(action: Action, previous: Sequence | undefined, now: number) {
  const index = previous && previous.id === action.id && now - previous.at <= action.timeout
    ? previous.index + 1 : 0
  const end = action.clicks[index] ?? 1
  const start = end === 0 ? 1 : action.clicks[index - 1] ?? 0
  const final = index + 1 >= action.clicks.length
  return { index, start, end, final, next: final ? undefined : { id: action.id, index, at: now } }
}

// Only cycle tap clips. A transition or an alternate idle is not a tap.
export function tapClips(names: string[], inferred: Action[]) {
  return inferred.length ? [...new Set(inferred.filter(a => !a.switch).map(a => a.name))]
    : names.filter(n => /^(click|touch|tap)/i.test(n)).sort((a, b) => a.localeCompare(b, 'en', { numeric: true }))
}

export function entryIdle(names: string[]) {
  return names.find(n => /^idle$/i.test(n))
    || names.filter(n => /^idle/i.test(n)).sort((a, b) => a.localeCompare(b, 'en', { numeric: true }))[0]
    || names[0] || ''
}

export function transitionClip(names: string[], returning: boolean) {
  const transitions = names.filter(n => /^guochang|^transition/i.test(n))
  return transitions[returning ? 1 : 0] ?? transitions[0] ?? names[0]
}

export function mapActivation(enabled: Record<string, number>, change?: SceneSwitch) {
  const result: Record<string, number> = {}
  for (const [from, to] of Object.entries(change?.map ?? {})) {
    if (enabled[from] !== undefined) result[to] = enabled[from]
  }
  return result
}
