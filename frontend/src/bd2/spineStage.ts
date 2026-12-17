import type { SpinePlayer as Player41, SpinePlayerConfig, Vector3 } from '@esotericsoftware/spine-player'
import { API_BASE_URL } from '../config'
import type { SpineSource } from './catalog'
import type { GuestPoint } from './guestScene'
import { followGuestView, guestCamera, guestFillCamera, measureGuestFrame, type GuestView } from './guestFraming'

type Runtime41 = typeof import('@esotericsoftware/spine-player')
type Runtime42 = typeof import('@esotericsoftware/spine-player-42')
type Runtime = Runtime41 | Runtime42

export type Player = Player41
export type Point = { x: number; y: number }
type SpineBone = NonNullable<ReturnType<Player['skeleton']['findBone']>>
export type Bone = Omit<SpineBone, 'parent' | 'worldToLocal' | 'localToWorld'> & {
  parent: Bone | null
  worldToLocal(point: Point): Point
  localToWorld(point: Point): Point
}
export function findBone(player: Player | undefined, name: string) {
  return player?.skeleton.findBone(name) as Bone | null | undefined
}

export function originalGuestAnimation(player: Player, name: string) {
  const data = player.skeleton.data
  // The standalone PC client uses _v3 for its dedicated guest animations.
  return data.findAnimation(name + '_v3') ?? data.findAnimation(name)
}

interface GuestViewAnchor {
  view: GuestView
  keepCenter: boolean
}

export interface Stage {
  player: Player
  show(): void
  world(clientX: number, clientY: number): Point
  screen(point: Point, origin: DOMRect): Point
  hit(point: Point): boolean
  frameGuest(animation: string, points: GuestPoint[], anchor?: GuestViewAnchor): void
  viewGuest(): GuestView | undefined
  resetGuestView(): void
  guestFillView(): ReturnType<typeof guestFillCamera> | undefined
  updateWorld(): void
  dispose(): void
}

interface Hooks {
  // Same-origin model sessions also work through the Vite /l2d/models proxy.
  assetBase?: string
  useAtlasPma?: boolean
  initialViewport?(skeleton: InstanceType<Runtime42['Skeleton']>, runtime: Runtime42): Partial<SpinePlayerConfig['viewport']>
  frame?(stage: Stage, delta: number): void
  posed?(stage: Stage, delta: number): void
  draw?(stage: Stage, delta: number): void
  camera?: { zoom: number; x: number; y: number }
  error?(stage: Stage, error: Error): void
}

export const bd2Url = (path: string) => API_BASE_URL + path

export async function mountSpine(
  host: HTMLElement, source: SpineSource, signal: AbortSignal, hooks: Hooks,
  animation?: string,
): Promise<Stage> {
  const runtime: Runtime = source.runtime === '4.2'
    ? await import('@esotericsoftware/spine-player-42')
    : await import('@esotericsoftware/spine-player')
  signal.throwIfAborted()
  const layer = document.createElement('div')
  layer.className = 'bd2-spine-layer'
  layer.style.visibility = 'hidden'
  host.append(layer)

  return new Promise((resolve, reject) => {
    // 4.1 and 4.2 share the animation, camera and mesh methods used by this
    // adapter. World transforms are the one version-specific operation.
    let player: Player | undefined
    let stage: Stage | undefined
    let closed = false
    let guestFrame: ReturnType<typeof measureGuestFrame>
    let guestView: GuestView | undefined
    let followGuest = false
    function currentGuestView(w: number, h: number) {
      if (!guestFrame || !w || !h) return undefined
      if (!guestView) {
        const fit = guestCamera(guestFrame, w, h)
        guestView = { x: fit.x, y: fit.y, span: fit.zoom * Math.min(w, h) }
      } else if (followGuest) {
        guestView = followGuestView(guestView, guestFrame, w, h)
      }
      followGuest = false
      return guestView
    }
    const dispose = () => {
      if (closed) return
      closed = true
      signal.removeEventListener('abort', abort)
      try {
        player?.stopRendering()
        player?.dispose()
      } finally {
        layer.remove()
      }
    }
    const abort = () => {
      dispose()
      reject(signal.reason)
    }
    const fail = (error: Error) => {
      dispose()
      if (stage) hooks.error?.(stage, error)
      else reject(error)
    }
    signal.addEventListener('abort', abort, { once: true })
    const base = hooks.assetBase ?? API_BASE_URL
    const skeletonUrl = base + source.skeleton_url
    const config = {
      ...(skeletonUrl.split('?')[0]?.endsWith('.json') ? { jsonUrl: skeletonUrl } : { binaryUrl: skeletonUrl }),
      atlasUrl: base + source.atlas_url,
      animation,
      showControls: false,
      // 4.1's dispose() assumes its loading screen exists. The layer stays
      // hidden until ready, so HE Manager still owns the visible loading UI.
      showLoading: source.runtime === '4.1',
      interactive: false,
      alpha: true,
      defaultMix: 0,
      premultipliedAlpha: false,
      backgroundColor: '00000000',
      fullScreenBackgroundColor: '101216',
      viewport: {
        // Guests use a measured camera below. A valid initial viewport skips
        // Spine's full-animation framing pass over oversized backdrop meshes.
        ...(animation ? { x: -800, y: -800, width: 1600, height: 1600 } : {}),
        padLeft: '7%', padRight: '7%', padTop: '7%', padBottom: '7%', transitionTime: 0,
      },
      success: (ready: Player) => {
        if (closed) return
        // Spine reads this setting at draw time. Use the loaded atlas before the
        // first frame so soft edges on PMA textures don't get multiplied twice.
        if (hooks.useAtlasPma) {
          const atlas: InstanceType<Runtime42['TextureAtlas']> | undefined = ready.assetManager.get(config.atlasUrl)
          config.premultipliedAlpha = atlas?.pages[0]?.pma ?? false
        }
        stage = createStage(ready, runtime, layer, dispose, {
          frameGuest(name, points, anchor) {
            if ('Physics' in runtime) {
              const skeleton = ready.skeleton as unknown as InstanceType<Runtime42['Skeleton']>
              const animation = originalGuestAnimation(ready, name)
              guestFrame = animation ? measureGuestFrame(runtime, skeleton, animation.name, points) : undefined
              guestView = anchor?.view
              followGuest = Boolean(anchor && !anchor.keepCenter)
            }
          },
          viewGuest() {
            return currentGuestView(ready.canvas.width, ready.canvas.height)
          },
          resetGuestView() {
            guestView = undefined
            followGuest = false
          },
          guestFillView() {
            const { width, height } = ready.canvas
            const view = currentGuestView(width, height)
            if (guestFrame && view) return guestFillCamera(guestFrame, width, height, view)
          },
        })
        if (hooks.initialViewport && 'Physics' in runtime) {
          // Set before the player's first viewport calculation, while the layer is hidden.
          stage.updateWorld()
          Object.assign(config.viewport, hooks.initialViewport(
            ready.skeleton as unknown as InstanceType<Runtime42['Skeleton']>, runtime,
          ))
        }
        resolve(stage)
      },
      error: (_player: Player, message: string) => {
        queueMicrotask(() => {
          if (!closed) fail(new Error(message || 'Spine 素材加载失败'))
        })
      },
      frame: (_player: Player, delta: number) => {
        if (stage && !closed) hooks.frame?.(stage, delta)
      },
      update: (current: Player, delta: number) => {
        if (hooks.camera) {
          const camera = current.sceneRenderer.camera
          const { width, height } = current.canvas
          const view = currentGuestView(width, height)
          if (view) {
            camera.zoom = view.span / Math.min(width, height)
            camera.position.x = view.x
            camera.position.y = view.y
          }
          camera.zoom /= hooks.camera.zoom
          camera.position.x += hooks.camera.x
          camera.position.y += hooks.camera.y
        }
        if (stage && !closed) hooks.posed?.(stage, delta)
      },
      draw: (_player: Player, delta: number) => {
        if (stage && !closed) hooks.draw?.(stage, delta)
      },
    }
    try {
      const SpinePlayer = runtime.SpinePlayer as unknown as typeof Player41
      player = new SpinePlayer(layer, config as unknown as SpinePlayerConfig)
    } catch (reason) {
      fail(reason instanceof Error ? reason : new Error(String(reason)))
    }
  })
}

function createStage(player: Player, runtime: Runtime, layer: HTMLElement, dispose: () => void, framing: Pick<Stage, 'frameGuest' | 'viewGuest' | 'resetGuestView' | 'guestFillView'>): Stage {
  const vertices: number[] = []
  const quad = [0, 1, 2, 2, 3, 0]
  const vector = (x: number, y: number) => new runtime.Vector3(x, y, 0) as Vector3
  return {
    player,
    ...framing,
    show() { layer.style.visibility = '' },
    world(clientX, clientY) {
      const rect = player.canvas.getBoundingClientRect()
      return player.sceneRenderer.camera.screenToWorld(
        vector((clientX - rect.left) * player.canvas.width / rect.width, (clientY - rect.top) * player.canvas.height / rect.height),
        player.canvas.width, player.canvas.height,
      )
    },
    screen(point, origin) {
      const rect = player.canvas.getBoundingClientRect()
      const projected = player.sceneRenderer.camera.worldToScreen(vector(point.x, point.y), player.canvas.width, player.canvas.height)
      return {
        x: rect.left - origin.left + projected.x * rect.width / player.canvas.width,
        y: rect.top - origin.top + rect.height - projected.y * rect.height / player.canvas.height,
      }
    },
    hit(point) {
      const slots = player.skeleton.drawOrder
      for (let i = slots.length - 1; i >= 0; --i) {
        const slot = slots[i]!
        const attachment = slot.getAttachment()
        if (!slot.bone.active || slot.color.a <= 0.03 || !attachment) continue
        if (attachment instanceof runtime.RegionAttachment) {
          const region = attachment as InstanceType<Runtime41['RegionAttachment']>
          if (region.color.a <= 0.03) continue
          region.computeWorldVertices(slot, vertices, 0, 2)
          if (containsTriangles(vertices, quad, point)) return true
        } else if (attachment instanceof runtime.MeshAttachment) {
          const mesh = attachment as InstanceType<Runtime41['MeshAttachment']>
          if (mesh.color.a <= 0.03) continue
          mesh.computeWorldVertices(slot, 0, mesh.worldVerticesLength, vertices, 0, 2)
          if (containsTriangles(vertices, mesh.triangles, point)) return true
        }
      }
      return false
    },
    updateWorld() {
      if ('Physics' in runtime) {
        const skeleton = player.skeleton as unknown as InstanceType<Runtime42['Skeleton']>
        skeleton.updateWorldTransform(runtime.Physics.pose)
      } else {
        player.skeleton.updateWorldTransform()
      }
    },
    dispose,
  }
}

function containsTriangles(vertices: number[], triangles: ArrayLike<number>, point: Point) {
  for (let i = 0; i < triangles.length; i += 3) {
    const a = triangles[i]! * 2
    const b = triangles[i + 1]! * 2
    const c = triangles[i + 2]! * 2
    const ax = vertices[a]!, ay = vertices[a + 1]!
    const bx = vertices[b]!, by = vertices[b + 1]!
    const cx = vertices[c]!, cy = vertices[c + 1]!
    if (Math.abs((bx - ax) * (cy - ay) - (by - ay) * (cx - ax)) < 0.00001) continue
    const ab = (bx - ax) * (point.y - ay) - (by - ay) * (point.x - ax)
    const bc = (cx - bx) * (point.y - by) - (cy - by) * (point.x - bx)
    const ca = (ax - cx) * (point.y - cy) - (ay - cy) * (point.x - cx)
    if (!((ab < 0 || bc < 0 || ca < 0) && (ab > 0 || bc > 0 || ca > 0))) return true
  }
  return false
}
