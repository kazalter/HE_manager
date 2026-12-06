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

export function chooseGuestFrame(artwork: Artwork[], hotspots: Point[] = []) {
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
  const focus = union(core)
  const nearby = artwork.filter(box =>
    box.background && centerX(focus) >= box.left && centerX(focus) <= box.right
    && centerY(focus) >= box.bottom && centerY(focus) <= box.top
    && extent(box) <= extent(focus) * 3,
  ).sort((a, b) => area(b) - area(a))
  const background = nearby[0]
  const frame = background ? union([background, focus]) : focus
  return { frame, focus }
}

export function measureGuestFrame(spine: Spine42, live: Skeleton42, animation: string, hotspots: Point[] = []) {
  const idle = live.data.findAnimation(animation)
  if (!idle) return undefined
  // Sample a separate skeleton so reframing never changes the current reaction.
  const sample = new spine.Skeleton(live.data)
  sample.setSkin(live.skin)
  sample.setToSetupPose()
  const time = idle.duration * 0.18
  idle.apply(sample, 0, time, false, [], 1, spine.MixBlend.setup, spine.MixDirection.mixIn)
  sample.updateWorldTransform(spine.Physics.reset)
  return chooseGuestFrame(measure(sample, spine), hotspots)
}

export function guestCamera(framing: NonNullable<ReturnType<typeof chooseGuestFrame>>, w: number, h: number) {
  const { frame, focus } = framing
  // Cover where the canvas ratio permits it. For extreme aspect ratios,
  // retain the interaction area. A small bleed trims authored frame edges.
  const zoom = Math.max(
    Math.min(width(frame) / w, height(frame) / h) * 0.95,
    width(focus) * 1.07 / w,
    height(focus) * 1.07 / h,
  )
  const halfW = w * zoom / 2
  const halfH = h * zoom / 2
  const place = (center: number, min: number, max: number, half: number) =>
    max - min > half * 2 ? clamp(center, min + half, max - half) : (min + max) / 2
  return {
    zoom,
    x: clamp(place(centerX(focus), frame.left, frame.right, halfW), focus.right - halfW, focus.left + halfW),
    y: clamp(place(centerY(focus), frame.bottom, frame.top, halfH), focus.top - halfH, focus.bottom + halfH),
  }
}
