import { computed, ref, shallowRef } from 'vue'
import { findBone, originalGuestAnimation, type Bone, type Player, type Point, type Stage } from './spineStage'

import type { GuestAudioData, GuestPhase } from './guestAudio'

type Coordinates = [number, number]
interface Range { x: number; y: number }
interface Region { bone: string; corners: Coordinates[] }

export interface GuestGroup {
  id: number
  animation: string
  skeleton?: string | null
  switchAnimation?: string
  keepTool?: boolean
  tools: { id: number; skin: string }[]
  gauge?: {
    IsOn: boolean
    StartScore: number
    MinMaxScore: Range
    AutoDecreaseScoreMinMaxLimit?: Range
    AutoDecreaseScorePerSecond?: number
    MotionNameByScoreList?: {
      Score: number
      MixAnimationName: string
      VoiceSoundEventName?: string
      SFXSoundEventName?: string
      IsCanPlayWhenIncreaseScore?: boolean
      IsCanPlayWhenDecreaseScore?: boolean
    }[]
  }
}

export interface GuestPoint extends Region {
  id?: number
  key: string
  group: number
  tool: number
  drag?: boolean
  radius?: number
  sourceActionType?: number
  animations?: string[]
  motions?: string[]
  collider?: Coordinates[]
  destinations?: (Region | null)[]
  destinationPriority?: 'current' | 'newest'
  zone?: Region | null
  tapTrigger?: 'press' | 'release'
  clickMax?: number
  clickReset?: number
  random?: boolean
  nextGroup?: number
  resetOnRelease?: boolean
  stopPreviousAudioOnLoop?: boolean
  hold?: { mode: number; time: number; loop?: string[]; success?: string[]; fail?: string[]; repeatAudioOnLoop?: boolean }
  hidden?: { points?: string[]; duration?: number; exclusive?: boolean; reset?: boolean; closeParent?: boolean }
  gauge?: {
    IsOn: boolean
    InteractableMinMaxRange: Range
    Scores?: number[]
    LongPressSuccessScore?: number
    LongPressFailScore?: number
  }
}

export interface GuestScene {
  skeleton: string
  audio?: GuestAudioData
  groups: GuestGroup[]
  points: GuestPoint[]
}

export interface Marker extends Point {
  key: string
  action: '点按' | '拖动' | '长按' | '拖动并长按'
  active: boolean
  progress: number
}

interface Gesture {
  point: GuestPoint
  id: number
  start: Point
  began: number
  tolerance: number
  moved: boolean
  complete: boolean
  destination: number
  overlappingDestinations?: Set<number>
  loopStarted: boolean
  dragWorldPosition?: Point
  dragOffset?: Point
  dragBounds?: { zone: Point[]; destinations: (Point[] | null)[] }
  dragTrack?: ReturnType<Player['animationState']['setAnimation']>
}

const moveThreshold = 7
const dragReturnSeconds = 0.18
const hasRegion = (corners: Coordinates[] | undefined) =>
  Array.isArray(corners) && corners.length >= 3 && corners.every(pair =>
    Array.isArray(pair) && pair.length === 2 && pair.every(Number.isFinite))

const publishedInteractionDefaults: Partial<Record<string, {
  pointKey: string
  options: Pick<GuestPoint, 'tapTrigger' | 'destinationPriority' | 'stopPreviousAudioOnLoop'>
  holdOptions?: Pick<NonNullable<GuestPoint['hold']>, 'repeatAudioOnLoop'>
}>> = {
  illust_dating21: {
    pointKey: '-3086921495439732494',
    options: { destinationPriority: 'newest', stopPreviousAudioOnLoop: true },
    holdOptions: { repeatAudioOnLoop: true },
  },
  illust_dating23: { pointKey: '-3211027075416700391', options: { tapTrigger: 'press' } },
}

export function readGuestScene(value: unknown, expectedId: string, poseIds: string[]): GuestScene {
  const document = value as { schemaVersion?: number; sceneId?: string; scene?: GuestScene } | null
  const scene = document?.scene
  if (document?.schemaVersion !== 1 || document.sceneId !== expectedId || !scene
    || typeof scene.skeleton !== 'string' || !Array.isArray(scene.groups) || !scene.groups.length
    || !Array.isArray(scene.points) || scene.groups.some(group =>
      !group || !Number.isInteger(group.id) || typeof group.animation !== 'string'
      || !poseIds.includes(group.skeleton || scene.skeleton) || !Array.isArray(group.tools),
    )) {
    throw new Error('场景配置与已安装的姿势素材不匹配')
  }
  const defaults = publishedInteractionDefaults[expectedId]
  const points = scene.points.filter(point => point && typeof point.key === 'string'
    && typeof point.bone === 'string' && hasRegion(point.corners))
    .map(point => {
      if (!defaults || point.key !== defaults.pointKey) return point
      const configured = { ...defaults.options, ...point }
      if (defaults.holdOptions && point.hold) configured.hold = { ...defaults.holdOptions, ...point.hold }
      return configured
    })
  return { ...scene, points }
}

function inside(polygon: Coordinates[], pt: Point) {
  let hit = false
  for (let i = 0, j = polygon.length - 1; i < polygon.length; j = i++) {
    const [x1, y1] = polygon[i]!
    const [x2, y2] = polygon[j]!
    if ((y1 > pt.y) !== (y2 > pt.y) && pt.x < (x2 - x1) * (pt.y - y1) / (y2 - y1) + x1) hit = !hit
  }
  return hit
}

function center(point: Region): Point {
  const sum = point.corners.reduce((pos, [x, y]) => ({ x: pos.x + x, y: pos.y + y }), { x: 0, y: 0 })
  return { x: sum.x / point.corners.length, y: sum.y / point.corners.length }
}

function worldCorners(region: Region, bone: Bone) {
  return region.corners.map(([x, y]) => bone.localToWorld({ x, y }))
}

function polygonsOverlap(first: Point[], second: Point[]) {
  for (const polygon of [first, second]) {
    for (let i = 0; i < polygon.length; i++) {
      const a = polygon[i]!, b = polygon[(i + 1) % polygon.length]!
      const project = ({ x, y }: Point) => x * (a.y - b.y) + y * (b.x - a.x)
      const one = first.map(project), two = second.map(project)
      if (Math.max(...one) < Math.min(...two) || Math.max(...two) < Math.min(...one)) return false
    }
  }
  return true
}

export function guestInteractions(
  scene: GuestScene,
  stage: () => Stage | null,
  changeGroup: (group: GuestGroup, motion?: string) => void,
  sound?: {
    point(point: GuestPoint, phase: GuestPhase, index: number): void
    gauge(voice?: string, fx?: string): void
    endLoop(): void
  },
  now = () => performance.now() / 1000,
) {
  const group = shallowRef<GuestGroup | null>(null)
  const tool = ref(0)
  const score = ref(0)
  const gauge = computed(() => group.value?.gauge?.IsOn ? group.value.gauge.MinMaxScore : null)
  const markers = shallowRef<Marker[]>([])
  const revealed = new Map<string, number>()
  const hiddenKeys = new Set(scene.points.flatMap(point => point.hidden?.points ?? []))
  const clicks = new Map<string, { count: number; time: number }>()
  const retainedPositions = new Map<string, Point>()
  let gesture: Gesture | undefined
  let returningDrag: { point: GuestPoint; from: Point; began: number } | undefined
  let clock = 0
  let drawn = -1
  let lastClick = ''
  const unscaledRadii = scene.points.every(point => (point.radius ?? 0) < 90)

  const player = () => stage()?.player
  const targetBone = (point: Region) => findBone(player(), point.bone)
  const currentPoints = () => {
    const exclusive = scene.points.find(point => point.hidden?.exclusive
      && point.hidden.points?.some(key => revealed.has(key)))
    return scene.points.filter(point =>
      point.group === group.value?.id && (point.tool ?? 0) === tool.value
      && (!hiddenKeys.has(point.key) || revealed.has(point.key))
      && (!exclusive || exclusive.hidden?.points?.includes(point.key))
      && (!point.gauge?.IsOn || inRange(Math.round(score.value), point.gauge.InteractableMinMaxRange))
      && targetBone(point)?.active,
    )
  }
  const selectSkin = () => {
    const skeleton = player()?.skeleton
    if (!skeleton) return
    const skin = group.value?.tools.find(current => current.id === tool.value)?.skin
    skeleton.setSkin(skin ? skeleton.data.findSkin(skin) : skeleton.data.defaultSkin)
    skeleton.setSlotsToSetupPose()
  }

  function play(name: string | undefined, {
    track = 1, loop = false, keepLastFrame = false, onComplete,
  }: { track?: number; loop?: boolean; keepLastFrame?: boolean; onComplete?: () => void } = {}) {
    const active = player()
    const animation = name && active && originalGuestAnimation(active, name)
    if (!active || !animation) return
    const state = active.animationState
    const entry = state.setAnimation(track, animation.name, loop)
    if (onComplete) {
      entry.listener = {
        complete(completed) {
          if (state.getCurrent(track) === completed) onComplete()
        },
      }
    }
    if (!loop && !keepLastFrame) state.addEmptyAnimation(track, 0.08, 0)
    return entry
  }

  function clearDragPose() {
    const active = stage()
    if (!active) return
    const { skeleton, animationState } = active.player
    skeleton.setToSetupPose()
    animationState.apply(skeleton)
    active.updateWorld()
  }

  function cancel() {
    const current = gesture
    gesture = undefined
    sound?.endLoop()
    const state = player()?.animationState
    if (current?.dragTrack && state?.getCurrent(1) === current.dragTrack) state.clearTrack(1)
    if (state?.getCurrent(2)) state.addEmptyAnimation(2, 0.06, 0)
    if (current?.dragWorldPosition) clearDragPose()
  }

  function clear() {
    cancel()
    returningDrag = undefined
    markers.value = []
    drawn = -1
    clicks.clear()
    lastClick = ''
    revealed.clear()
    retainedPositions.clear()
    player()?.animationState.clearTrack(1)
    player()?.animationState.clearTrack(2)
    clearDragPose()
  }

  function setGroup(next: GuestGroup, reset: boolean) {
    clear()
    group.value = next
    score.value = next.gauge?.StartScore ?? 0
    if (reset || !next.keepTool || !next.tools.some(item => item.id === tool.value)) {
      tool.value = next.tools[0]?.id ?? 0
    }
    selectSkin()
  }

  function setTool(value: number) {
    if (tool.value === value || !group.value?.tools.some(item => item.id === value)) return
    clear()
    tool.value = value
    selectSkin()
  }

  function addScore(amount: number) {
    const config = group.value?.gauge
    if (!config?.IsOn || !amount || !Number.isFinite(amount)) return
    const previous = Math.round(score.value)
    score.value = Math.max(config.MinMaxScore.x, Math.min(config.MinMaxScore.y, score.value + amount))
    const next = Math.round(score.value)
    const motions = config.MotionNameByScoreList ?? []
    const reaction = next > previous
      ? [...motions].reverse().find(motion => motion.IsCanPlayWhenIncreaseScore && previous < motion.Score && motion.Score <= next)
      : motions.find(motion => motion.IsCanPlayWhenDecreaseScore && next <= motion.Score && motion.Score < previous)
    if (reaction) {
      play(reaction.MixAnimationName)
      sound?.gauge(reaction.VoiceSoundEventName, reaction.SFXSoundEventName)
    }
  }

  function reveal(point: GuestPoint, duration: number) {
    const until = clock + duration + (point.hidden?.duration ?? 0)
    for (const key of point.hidden?.points ?? []) revealed.set(key, until)
    if (point.hidden?.closeParent) {
      for (const parent of scene.points.filter(candidate => candidate.hidden?.points?.includes(point.key))) {
        for (const key of parent.hidden?.points ?? []) revealed.delete(key)
      }
    }
  }

  function follow(point: GuestPoint, destination: number) {
    const motion = point.motions?.[destination]
    const explicit = scene.groups.find(entry => entry.id === point.nextGroup)
    const fallback = motion ? scene.groups[scene.groups.findIndex(entry => entry.id === point.group) + 1] : undefined
    if (explicit || fallback) {
      changeGroup((explicit ?? fallback)!, motion)
    } else if (motion) {
      play(motion)
    }
    if (explicit || fallback || motion) sound?.point(point, 'motion', destination)
    return Boolean(explicit || fallback || motion)
  }

  function tap(point: GuestPoint) {
    if (lastClick !== point.key) clicks.delete(lastClick)
    lastClick = point.key
    const prior = clicks.get(point.key)
    const count = prior && clock - prior.time <= (point.clickReset ?? 1) ? prior.count : 0
    clicks.set(point.key, { count: count + 1, time: clock })
    const names = point.animations ?? []
    const index = point.random ? Math.floor(Math.random() * names.length) : Math.min(count, names.length - 1)
    const duration = play(names[index])?.animation?.duration ?? 0
    sound?.point(point, 'click', index)
    reveal(point, duration)
    if (point.gauge?.IsOn) {
      const scores = point.gauge.Scores ?? []
      addScore(scores[Math.min(count, scores.length - 1)] ?? 0)
    }
    if (!point.hold?.mode && count + 1 >= (point.clickMax || 1)) follow(point, 0)
  }

  function finishHold(current: Gesture, success: boolean) {
    if (current.complete) return
    current.complete = true
    const point = current.point
    player()?.animationState.addEmptyAnimation(2, 0.08, 0)
    sound?.endLoop()
    const names = success ? point.hold?.success : point.hold?.fail
    const destination = Math.max(current.destination, 0)
    const duration = play(names?.[destination] ?? names?.[0])?.animation?.duration ?? 0
    sound?.point(point, success ? 'success' : 'fail', destination)
    reveal(point, duration)
    if (point.gauge?.IsOn) addScore((success ? point.gauge.LongPressSuccessScore : point.gauge.LongPressFailScore) ?? 0)
    if (success) follow(point, destination)
  }

  function begin(pointer: number, position: Point, markerKey?: string, pointerType = 'mouse') {
    if (gesture) return false
    const active = stage()
    if (!active) return false
    const world = active.world(position.x, position.y)
    const points = currentPoints()
    const candidates = points.filter(point => {
      const bone = targetBone(point)
      return point.key === markerKey || (!markerKey && bone && inside(point.corners, bone.worldToLocal({ ...world })))
    })
    const nearest = candidates.reduce<GuestPoint | undefined>((best, point) => {
      const distance = (entry: GuestPoint) => {
        const pos = targetBone(entry)!.localToWorld(center(entry))
        return Math.hypot(pos.x - world.x, pos.y - world.y)
      }
      return !best || distance(point) < distance(best) ? point : best
    }, undefined)
    if (!nearest) return false
    const tolerance = pointerType === 'touch' && nearest.hold?.mode && !nearest.drag ? 14 : moveThreshold
    const current: Gesture = { point: nearest, id: pointer, start: position, began: now(), tolerance, moved: false, complete: false, destination: -1, loopStarted: false }
    gesture = current
    if (nearest.drag) {
      const bone = targetBone(nearest)
      const root = bone?.localToWorld({ x: 0, y: 0 })
      if (root) gesture.dragOffset = { x: root.x - world.x, y: root.y - world.y }
      const zone = nearest.zone
      const parent = bone?.parent
      if (parent && zone?.corners.length === 4 && targetBone(zone) === parent && nearest.destinations) {
        // A drag animation can move the shared parent of the handle, zone and
        // target. Judge that surface from where it was when picked up.
        current.dragBounds = {
          zone: worldCorners(zone, parent),
          destinations: nearest.destinations.map(region =>
            region?.bone === zone.bone && hasRegion(region.corners) ? worldCorners(region, parent) : null),
        }
      }
    } else if (nearest.hold?.mode) {
      play(nearest.animations?.[0])
      sound?.point(nearest, 'click', 0)
    } else if (nearest.tapTrigger === 'press') {
      current.complete = true
      tap(nearest)
    }
    return true
  }

  function move(pointer: number, position: Point) {
    const current = gesture
    if (!current || current.id !== pointer || current.complete) return
    if (!current.moved && Math.hypot(position.x - current.start.x, position.y - current.start.y) < current.tolerance) return
    const first = !current.moved
    current.moved = true
    if (!current.point.drag) {
      if (first) sound?.endLoop()
      return
    }
    const active = stage()
    const bone = targetBone(current.point)
    if (!active || !bone?.parent) return
    if (returningDrag?.point.bone === current.point.bone) returningDrag = undefined
    if (first) {
      current.began = now()
      const keepLastFrame = !current.point.hold?.mode && Boolean(current.point.animations?.[1])
      const entry = play(current.point.animations?.[0], { keepLastFrame })
      if (keepLastFrame) current.dragTrack = entry
      sound?.point(current.point, 'click', 0)
    }
    const world = active.world(position.x, position.y)
    world.x += current.dragOffset?.x ?? 0
    world.y += current.dragOffset?.y ?? 0
    current.dragWorldPosition = constrain(current, bone, world)
    applyDrag()
    updateDestination(current)
  }

  function constrain(current: Gesture, bone: Bone, world: Point): Point {
    const { point, dragBounds } = current
    const zone = point.zone
    const zoneBone = zone && targetBone(zone)
    if (zone && zoneBone && zone.corners.length === 4) {
      const [a, c, , b] = dragBounds?.zone ?? worldCorners(zone, zoneBone)
      if (a && b && c) {
        const ux = b.x - a.x, uy = b.y - a.y, vx = c.x - a.x, vy = c.y - a.y
        const det = ux * vy - uy * vx
        if (Math.abs(det) > 0.000001) {
          const dx = world.x - a.x, dy = world.y - a.y
          const u = Math.max(0, Math.min(1, (dx * vy - dy * vx) / det))
          const v = Math.max(0, Math.min(1, (dy * ux - dx * uy) / det))
          return { x: a.x + u * ux + v * vx, y: a.y + u * uy + v * vy }
        }
      }
    }
    const origin = bone.parent!.localToWorld({ x: bone.data.x, y: bone.data.y })
    const dx = world.x - origin.x, dy = world.y - origin.y, distance = Math.hypot(dx, dy)
    const radius = (point.radius ?? 0) * (unscaledRadii || (point.sourceActionType !== undefined && (point.radius ?? 0) < 90) ? 90 : 1)
    return radius > 0 && distance > radius
      ? { x: origin.x + dx * radius / distance, y: origin.y + dy * radius / distance }
      : world
  }

  function destination(current: Gesture) {
    const bone = targetBone(current.point)
    const regions = current.point.destinations
    if (!bone || !current.dragWorldPosition || !regions?.length) return { index: -1, entered: false }
    const collider = current.point.collider
    const source = hasRegion(collider) ? collider! : current.point.corners
    const actual = source.map(([x, y]) => bone.localToWorld({ x, y }))
    const overlaps = (region: Region | null | undefined, index: number) => {
      const target = region && targetBone(region)
      return Boolean(region && target && hasRegion(region.corners)
        && polygonsOverlap(actual, current.dragBounds?.destinations[index] ?? worldCorners(region, target)))
    }
    if (current.point.destinationPriority === 'newest') {
      const order = current.overlappingDestinations ??= new Set()
      let entered = false
      regions.forEach((region, index) => {
        if (!overlaps(region, index)) {
          order.delete(index)
        } else if (!order.has(index)) {
          order.add(index)
          entered = true
        }
      })
      return { index: [...order].at(-1) ?? -1, entered }
    }
    const index = overlaps(regions[current.destination], current.destination) ? current.destination : regions.findIndex(overlaps)
    return { index, entered: index >= 0 && index !== current.destination }
  }

  function applyDrag() {
    const active = stage()
    if (!active) return
    for (const [name, position] of retainedPositions) {
      const bone = active.player.skeleton.findBone(name)
      if (bone) Object.assign(bone, position)
    }
    if (retainedPositions.size) active.updateWorld()
    if (!gesture?.dragWorldPosition) return
    const bone = targetBone(gesture.point)
    if (!bone?.parent) return
    // The animation can move the parent even when the pointer is still.
    const local = bone.parent.worldToLocal({ ...gesture.dragWorldPosition })
    if (!Number.isFinite(local.x) || !Number.isFinite(local.y)) return
    Object.assign(bone, local)
    active.updateWorld()
    return local
  }

  function applyDragReturn() {
    if (!returningDrag) return
    const progress = Math.min(1, (now() - returningDrag.began) / dragReturnSeconds)
    const active = stage()
    const bone = targetBone(returningDrag.point)
    if (progress >= 1 || !active || !bone?.parent) {
      returningDrag = undefined
      return
    }
    const { x, y } = bone
    const from = bone.parent.worldToLocal({ ...returningDrag.from })
    if (!Number.isFinite(from.x) || !Number.isFinite(from.y)) return
    const weight = 1 - progress * progress * (3 - 2 * progress)
    bone.x += (from.x - x) * weight
    bone.y += (from.y - y) * weight
    active.updateWorld()
    // Keep the animated local position as the baseline for the next frame.
    bone.x = x
    bone.y = y
  }

  function updateDestination(current: Gesture) {
    const { index: next, entered } = destination(current)
    if (next === current.destination) return
    current.destination = next
    if (entered) current.began = now()
    current.loopStarted = false
    sound?.endLoop()
    player()?.animationState.addEmptyAnimation(2, 0.06, 0)
    if (next < 0) return
    if (current.point.hold?.mode) {
      if (entered) sound?.point(current.point, 'motion', next)
    } else {
      current.complete = follow(current.point, next)
    }
  }

  function releaseDrag(point: GuestPoint, from?: Point) {
    if (from && point.resetOnRelease !== false) returningDrag = { point, from, began: now() }
    play(point.animations?.[1])
    sound?.point(point, 'click', 1)
  }

  function release(pointer: number, position?: Point) {
    const current = gesture
    if (!current || current.id !== pointer) return
    const point = current.point
    if (!point.drag && position) move(pointer, position)
    if (!current.complete) {
      if (point.drag && current.moved && current.dragWorldPosition) {
        const local = applyDrag()
        updateDestination(current)
        if (current.complete) {
          if (gesture === current) cancel()
          return
        }
        if (point.resetOnRelease === false && local) retainedPositions.set(point.bone, local)
        if (point.hold?.mode && (current.destination >= 0 || !point.destinations?.length)) {
          finishHold(current, now() - current.began >= point.hold.time)
        } else if (current.destination >= 0 || !point.destinations?.length) {
          if (!follow(point, Math.max(current.destination, 0))) releaseDrag(point, current.dragWorldPosition)
        } else {
          releaseDrag(point, current.dragWorldPosition)
        }
      } else if (!point.drag && !current.moved) {
        if (point.hold?.mode) finishHold(current, now() - current.began >= point.hold.time)
        else tap(point)
      }
    }
    if (gesture === current) {
      cancel()
      applyDragReturn()
    }
  }

  function tick(delta: number) {
    clock += Math.min(delta, 0.1)
    for (const [key, until] of revealed) {
      if (until > clock) continue
      revealed.delete(key)
      if (scene.points.some(point => point.hidden?.reset && point.hidden.points?.includes(key))) {
        retainedPositions.clear()
        clicks.clear()
        clearDragPose()
      }
      if (gesture?.point.key === key) cancel()
    }
    const config = group.value?.gauge
    if (config?.IsOn && config.AutoDecreaseScorePerSecond && inRange(score.value, config.AutoDecreaseScoreMinMaxLimit)) {
      const limit = config.AutoDecreaseScoreMinMaxLimit!
      const next = Math.max(limit.x, Math.min(limit.y, score.value + delta * config.AutoDecreaseScorePerSecond))
      addScore(next - score.value)
    }
    applyDrag()
    applyDragReturn()
    const current = gesture
    if (!current || current.complete) return
    if (current.point.drag) {
      if (!current.dragWorldPosition) return
      updateDestination(current)
      if (current.complete || (current.point.destinations?.length && current.destination < 0)) return
    } else if (current.moved) {
      player()?.animationState.clearTrack(2)
      return
    }
    const hold = current.point.hold
    if (!hold?.mode) return
    if (!current.loopStarted && (!player()?.animationState.getCurrent(1)?.animation || player()?.animationState.getCurrent(1)?.isComplete())) {
      const destinationIndex = current.destination
      const index = Math.max(destinationIndex, 0)
      const repeat = hold.repeatAudioOnLoop === true ? () => {
        if (gesture === current && !current.complete && current.destination === destinationIndex
          && (current.point.drag || !current.moved)) sound?.point(current.point, 'loop-repeat', index)
      } : undefined
      current.loopStarted = true
      play(hold.loop?.[index] ?? hold.loop?.[0], { track: 2, loop: true, onComplete: repeat })
      sound?.point(current.point, 'loop', index)
    }
    if (hold.mode === 1 && now() - current.began >= hold.time) finishHold(current, true)
  }

  function draw(origin: DOMRect, timestamp: number) {
    const active = stage()
    if (!active || timestamp - drawn < 24) return
    drawn = timestamp
    markers.value = currentPoints().flatMap(point => {
      const bone = targetBone(point)
      if (!bone) return []
      const pos = active.screen(bone.localToWorld(center(point)), origin)
      if (!Number.isFinite(pos.x) || !Number.isFinite(pos.y) || pos.x < 0 || pos.y < 0
        || pos.x > origin.width || pos.y > origin.height) return []
      const current = gesture?.point === point ? gesture : undefined
      const holding = point.drag
        ? current?.dragWorldPosition && (!point.destinations?.length || current.destination >= 0)
        : !current?.moved
      const progress = current && point.hold?.mode && holding
        ? (current.complete ? 1 : Math.min(1, (now() - current.began) / Math.max(point.hold.time, 0.01)))
        : 0
      return [{ ...pos, key: point.key, action: point.drag ? (point.hold?.mode ? '拖动并长按' : '拖动') : point.hold?.mode ? '长按' : '点按', active: Boolean(current), progress }]
    })
  }

  function activate(key: string) {
    const point = currentPoints().find(point => point.key === key)
    if (!point || gesture) return
    if (point.drag) {
      const index = point.destinations?.findIndex(region => region && targetBone(region)) ?? -1
      if (point.hold?.mode) {
        finishHold({ point, id: -1, start: { x: 0, y: 0 }, began: now(), tolerance: 0, moved: true, complete: false, destination: index, loopStarted: false }, true)
      } else if (!follow(point, Math.max(index, 0))) releaseDrag(point)
    } else if (point.hold?.mode) {
      finishHold({ point, id: -1, start: { x: 0, y: 0 }, began: now(), tolerance: moveThreshold, moved: false, complete: false, destination: -1, loopStarted: false }, true)
    } else {
      tap(point)
    }
  }

  return { group, tool, score, gauge, markers, setGroup, setTool, clear, begin, move, release, cancel, tick, draw, currentPoints, activate }
}

function inRange(value: number, range: Range | undefined) {
  return range && range.x <= value && value <= range.y
}

export function startGuestPose(player: Player, group: GuestGroup, useTransition: boolean) {
  const state = player.animationState
  const idle = originalGuestAnimation(player, group.animation)
  if (!idle) throw new Error('这组素材缺少姿势动作')
  const enter = useTransition && group.switchAnimation ? originalGuestAnimation(player, group.switchAnimation) : undefined
  state.clearTracks()
  player.skeleton.setToSetupPose()
  player.setAnimation(idle.name, true)
  if (enter) {
    state.setAnimation(0, enter.name, false)
    state.addAnimation(0, idle.name, true, 0)
  }
}
