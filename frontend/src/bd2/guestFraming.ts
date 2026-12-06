import type { GuestPoint } from './guestScene'

type Spine42 = typeof import('@esotericsoftware/spine-player-42')
type Skeleton42 = InstanceType<Spine42['Skeleton']>

interface Point { x: number; y: number }

interface Bounds {
  left: number
  right: number
  bottom: number
  top: number
}

interface Artwork extends Bounds {
  background: boolean
}

const width = (box: Bounds) => box.right - box.left
const height = (box: Bounds) => box.top - box.bottom
const extent = (box: Bounds) => Math.max(width(box), height(box))
const centerX = (box: Bounds) => (box.left + box.right) / 2
const centerY = (box: Bounds) => (box.bottom + box.top) / 2
const area = (box: Bounds) => width(box) * height(box)
const clamp = (value: number, min: number, max: number) => Math.min(max, Math.max(min, value))
const matte = /(?:^|[\s_().-])(?:black\d*|bk\d*|fr\d*)(?:$|[\s_().-])|^hit_cut_bg/i
const backdrop = /(?:^|[\s_().-])(?:bg\d*|background|backdrop|sky|wall|ground|floor|noneblack\d*)(?:$|[\s_().-])/i

function measure(skeleton: Skeleton42, spine: Spine42): Artwork[] {
  const artwork: Artwork[] = []
  const vertices: number[] = []
  const clipper = new spine.SkeletonClipping()

  for (const slot of skeleton.drawOrder) {
    if (!slot.bone.active) continue
    const attachment = slot.getAttachment()
    if (attachment instanceof spine.ClippingAttachment) {
      clipper.clipStart(slot, attachment)
      continue
    }
    if ((attachment instanceof spine.RegionAttachment || attachment instanceof spine.MeshAttachment)
      && slot.color.a * attachment.color.a > 0.04 && !matte.test(slot.data.name) && !matte.test(attachment.name)) {
      const mesh = attachment instanceof spine.MeshAttachment
      const length = mesh ? attachment.worldVerticesLength : 8
      if (mesh) attachment.computeWorldVertices(slot, 0, length, vertices, 0, 2)
      else attachment.computeWorldVertices(slot, vertices, 0, 2)
      let points = vertices
      let end = length
      if (clipper.isClipping()) {
        const triangles = mesh ? attachment.triangles : [0, 1, 2, 2, 3, 0]
        clipper.clipTriangles(vertices, triangles, triangles.length)
        points = clipper.clippedVertices
        end = points.length
      }
      let left = Infinity, right = -Infinity, bottom = Infinity, top = -Infinity
      for (let i = 0; i < end; i += 2) {
        const x = points[i]!, y = points[i + 1]!
        left = Math.min(left, x)
        right = Math.max(right, x)
        bottom = Math.min(bottom, y)
        top = Math.max(top, y)
      }
      if (Number.isFinite(left + right + bottom + top) && right > left && top > bottom) {
        artwork.push({ left, right, bottom, top, background: backdrop.test(slot.data.name) || backdrop.test(attachment.name) })
      }
    }
    clipper.clipEndWithSlot(slot)
  }
  return artwork
}

function median(values: number[]) {
  values.sort((a, b) => a - b)
  return values[Math.floor(values.length / 2)]!
}

function union(items: Bounds[]): Bounds {
  return {
    left: Math.min(...items.map(box => box.left)), right: Math.max(...items.map(box => box.right)),
    bottom: Math.min(...items.map(box => box.bottom)), top: Math.max(...items.map(box => box.top)),
  }
}

export function chooseGuestFrame(artwork: Artwork[], hotspots: Point[] = [], targets: Point[] = []) {
  if (!artwork.length) return undefined
  const details = artwork.filter(box => !box.background)
  const candidates = details.length >= 4 ? details : artwork
  const typical = median(candidates.map(extent))
  const sized = candidates.filter(box => extent(box) <= typical * 7)
  // The asset can contain another complete panel parked well outside the
  // scene. Frame the active interaction around the authored origin.
  const visiblePoints = hotspots.filter(point => Math.hypot(point.x, point.y) <= typical * 5)
  const anchor = visiblePoints.length
    ? { x: median(visiblePoints.map(point => point.x)), y: median(visiblePoints.map(point => point.y)) }
    : { x: 0, y: 0 }
  const core = sized.filter(box =>
    Math.hypot(centerX(box) - anchor.x, centerY(box) - anchor.y) <= typical * 2.5,
  )
  if (!core.length) {
    const nearest = sized.reduce((best, box) =>
      Math.hypot(centerX(box) - anchor.x, centerY(box) - anchor.y)
        < Math.hypot(centerX(best) - anchor.x, centerY(best) - anchor.y) ? box : best)
    core.push(nearest)
  }
  const subject = union(core)
  const nearby = artwork.filter(box =>
    box.background && centerX(subject) >= box.left && centerX(subject) <= box.right
    && centerY(subject) >= box.bottom && centerY(subject) <= box.top
    && extent(box) <= extent(subject) * 3,
  ).sort((a, b) => area(b) - area(a))
  // Inactive handles can still have active bones parked far beyond the stage.
  const reach = extent(subject) * 0.65
  const reachable = [...hotspots, ...targets].filter(point =>
    point.x >= subject.left - reach && point.x <= subject.right + reach
    && point.y >= subject.bottom - reach && point.y <= subject.top + reach,
  )
  const focus = union([subject, ...reachable.map(p => ({ left: p.x, right: p.x, top: p.y, bottom: p.y }))])
  return { frame: nearby[0] ? union([nearby[0], focus]) : focus, focus, subject }
}

export function measureGuestFrame(spine: Spine42, live: Skeleton42, animation: string, points: GuestPoint[] = []) {
  const idle = live.data.findAnimation(animation)
  if (!idle) return undefined
  // Sample a separate skeleton so reframing never changes the current reaction.
  const sample = new spine.Skeleton(live.data)
  sample.setSkin(live.skin)
  sample.setToSetupPose()
  const time = idle.duration * 0.18
  idle.apply(sample, 0, time, false, [], 1, spine.MixBlend.setup, spine.MixDirection.mixIn)
  sample.updateWorldTransform(spine.Physics.reset)
  // Keep the nearest reachable edge in view, including a little room for the
  // dragged collider to enter it. Some destinations are larger than the art.
  const hotspots: Point[] = []
  const targets: Point[] = []
  for (const point of points) {
    const bone = sample.findBone(point.bone)
    if (!bone?.active) continue
    const middle = point.corners.reduce((sum, [x, y]) =>
      ({ x: sum.x + x / point.corners.length, y: sum.y + y / point.corners.length }), { x: 0, y: 0 })
    const handle = bone.localToWorld(new spine.Vector2(middle.x, middle.y))
    hotspots.push(handle)
    if (!point.drag) continue
    const start = { x: bone.worldX, y: bone.worldY }
    for (const region of point.destinations ?? []) {
      const target = region && sample.findBone(region.bone)
      if (!region || !target?.active || region.corners.length !== 4) continue
      const polygon = region.corners.map(([x, y]) => target.localToWorld(new spine.Vector2(x, y)))
      const center = polygon.reduce((sum, pt) => ({ x: sum.x + pt.x / 4, y: sum.y + pt.y / 4 }), { x: 0, y: 0 })
      // Intersect the segment from the handle to the center with the rectangle.
      let entry = 0
      for (let i = 0; i < polygon.length; i++) {
        const a = polygon[i]!, b = polygon[(i + 1) % polygon.length]!
        const side = (p: Point) => (b.x - a.x) * (p.y - a.y) - (b.y - a.y) * (p.x - a.x)
        const from = side(start), to = side(center)
        if (from * to < 0) entry = Math.max(entry, from / (from - to))
      }
      if (entry > 0) {
        const t = entry + (1 - entry) * 0.1
        targets.push({ x: start.x + t * (center.x - start.x), y: start.y + t * (center.y - start.y) })
      }
    }
  }
  return chooseGuestFrame(measure(sample, spine), hotspots, targets)
}

type GuestFrame = NonNullable<ReturnType<typeof chooseGuestFrame>>

export interface GuestView extends Point {
  // World units along the shorter canvas edge, independent of pixel density.
  span: number
}

export function guestCamera(framing: GuestFrame, w: number, h: number) {
  const { frame, focus, subject } = framing
  const zoom = Math.max(width(focus) / w, height(focus) / h) * 1.07
  const halfW = w * zoom / 2
  const halfH = h * zoom / 2
  const place = (center: number, min: number, max: number, half: number) =>
    max - min > half * 2 ? clamp(center, min + half, max - half) : (min + max) / 2
  const padX = width(focus) * 0.032
  const padY = height(focus) * 0.032
  return {
    zoom,
    x: clamp(place(centerX(subject), frame.left, frame.right, halfW), focus.right + padX - halfW, focus.left - padX + halfW),
    y: clamp(place(centerY(subject), frame.bottom, frame.top, halfH), focus.top + padY - halfH, focus.bottom - padY + halfH),
  }
}

export function followGuestView(view: GuestView, framing: GuestFrame, w: number, h: number): GuestView {
  const { focus, subject } = framing
  const zoom = view.span / Math.min(w, h)
  const keepVisible = (position: number, half: number, min: number, max: number) => {
    if (max - min <= 2 * half) {
      const margin = Math.min(half * 0.04, half - (max - min) / 2)
      return clamp(position, max - half + margin, min + half - margin)
    }
    const center = (min + max) / 2
    return clamp(position, Math.max(min + half, center - half / 2), Math.min(max - half, center + half / 2))
  }
  // Pan just enough to bring nearby controls into view. If the focus is too
  // large at the current scale, prioritize the artwork on that axis.
  const horizontal = width(focus) <= w * zoom ? focus : subject
  const vertical = height(focus) <= h * zoom ? focus : subject
  return {
    ...view,
    x: keepVisible(view.x, w * zoom / 2, horizontal.left, horizontal.right),
    y: keepVisible(view.y, h * zoom / 2, vertical.bottom, vertical.top),
  }
}

export function guestFillCamera(framing: GuestFrame, w: number, h: number, view: GuestView) {
  const { subject } = framing
  return {
    zoom: (view.span / Math.min(w, h)) / Math.min(width(subject) / w, height(subject) / h),
    x: centerX(subject) - view.x,
    y: centerY(subject) - view.y,
  }
}
