import type { Action } from './interaction'

type Spine = typeof import('@esotericsoftware/spine-player-42')
type Skeleton = InstanceType<Spine['Skeleton']>
type Box = { left: number; bottom: number; right: number; top: number }

// Four large, opaque meshes can surround a much smaller window. The outer
// edges are intentionally off camera, so fitting all vertices shrinks the art.
export function maskWindow(masks: Box[]) {
  const wide = masks.filter(m => m.right - m.left > m.top - m.bottom)
  const tall = masks.filter(m => m.right - m.left <= m.top - m.bottom)
  if (wide.length !== 2 || tall.length !== 2) return
  const left = Math.min(...tall.map(m => m.right))
  const right = Math.max(...tall.map(m => m.left))
  const bottom = Math.min(...wide.map(m => m.top))
  const top = Math.max(...wide.map(m => m.bottom))
  if (left < right && bottom < top && wide.every(m => m.left < left && m.right > right)
    && tall.every(m => m.bottom < bottom && m.top > top)) return { left, right, bottom, top }
}

export function measureWindow(skeleton: Skeleton, runtime: Spine) {
  const masks: Box[] = []
  for (const slot of skeleton.drawOrder) {
    if (!slot.bone.active || !/^(?:tx_)?bg_black\d*$/i.test(slot.data.name)) continue
    const a = slot.getAttachment()
    if (!(a instanceof runtime.MeshAttachment || a instanceof runtime.RegionAttachment)
      || a.color.a * slot.color.a < .5) continue
    const vertices: number[] = []
    if (a instanceof runtime.MeshAttachment) a.computeWorldVertices(slot, 0, a.worldVerticesLength, vertices, 0, 2)
    else a.computeWorldVertices(slot, vertices, 0, 2)
    const xs = vertices.filter((_, i) => i % 2 === 0)
    const ys = vertices.filter((_, i) => i % 2 === 1)
    masks.push({ left: Math.min(...xs), right: Math.max(...xs), bottom: Math.min(...ys), top: Math.max(...ys) })
  }
  return maskWindow(masks)
}

export function tipActions(names: string[], bones: { data: { name: string }; worldX: number; worldY: number }[], frame: Box) {
  const result: Action[] = []
  const { left, right, bottom, top } = frame
  const size = Math.min(right - left, top - bottom) * .26
  for (const bone of bones) {
    const id = /^tip_?(\d+)$/i.exec(bone.data.name)?.[1]
    const name = id && names.find(n => n.toLowerCase() === 'click' + id)
    const { worldX: x, worldY: y } = bone
    // Off-camera markers can represent a help overlay instead of an interaction.
    if (!name || !id || x < left || x > right || y < bottom || y > top) continue
    const cx = Math.min(right - size / 2, Math.max(left + size / 2, x))
    const cy = Math.min(top - size / 2, Math.max(bottom + size / 2, y))
    result.push({ id, name, rects: [[cx, cy, size, size, 0]], hidden: false,
      activation: {}, clicks: [], timeout: 0, gesture: 0, audio: [] })
  }
  return result
}
