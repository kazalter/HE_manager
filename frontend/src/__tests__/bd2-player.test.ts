import { describe, expect, it, vi } from 'vitest'
import { guestInteractions, readGuestScene, startGuestPose, type GuestScene } from '../bd2/guestScene'
import { sampleSkill, skillTimeline } from '../bd2/skillTimeline'
import type { Player, Stage } from '../bd2/spineStage'

interface TestTrack {
  animation: { name: string; duration: number }
  trackTime: number
  timeScale: number
  isComplete(): boolean
  listener?: { complete(entry: TestTrack): void }
}

function harness(extraAnimations: string[] = []) {
  const fixed = {
    active: true, localToWorld: (point: { x: number; y: number }) => point,
    worldToLocal: (point: { x: number; y: number }) => point,
  }
  const parent = {
    ...fixed, x: 0, y: 0,
    localToWorld: (point: { x: number; y: number }) => ({ x: point.x + parent.x, y: point.y + parent.y }),
    worldToLocal: (point: { x: number; y: number }) => ({ x: point.x - parent.x, y: point.y - parent.y }),
  }
  const bone = {
    ...fixed, parent, data: { x: 0, y: 0 }, x: 0, y: 0,
    localToWorld: (point: { x: number; y: number }) => parent.localToWorld({ x: point.x + bone.x, y: point.y + bone.y }),
  }
  const animations = ['idle1', 'idle2', 'tap', 'held', 'missed', 'drag', 'released', 'next', 'A_cut', 'B_cut', ...extraAnimations]
    .map(name => ({ name, duration: 1 }))
  const tracks = new Map<number, TestTrack>()
  const state = {
    setAnimation: vi.fn((track: number, name: string, loop: boolean) => {
      const entry = { animation: { name, duration: 1 }, trackTime: 0, timeScale: 1, isComplete: () => !loop }
      tracks.set(track, entry)
      return entry
    }),
    addEmptyAnimation: vi.fn(),
    addAnimation: vi.fn(),
    getCurrent: vi.fn((track: number) => tracks.get(track) ?? null),
    clearTrack: vi.fn((track: number) => { tracks.delete(track) }),
    clearTracks: vi.fn(() => tracks.clear()),
    apply: vi.fn(),
  }
  const stage = {
    player: {
      animationState: state,
      setAnimation: vi.fn(),
      skeleton: {
        data: { animations, findAnimation: (name: string) => animations.find(animation => animation.name === name) },
        findBone: (key: string) => key === 'moveable' ? bone : key === 'parent' ? parent : fixed,
        setToSetupPose: () => { bone.x = 0; bone.y = 0 },
        setSlotsToSetupPose: vi.fn(),
        setSkin: vi.fn(),
      },
    },
    world: (x: number, y: number) => ({ x, y }),
    updateWorld: vi.fn(),
  } as unknown as Stage
  return { stage, state, bone, parent }
}

const box: [number, number][] = [[0, 0], [0, 8], [8, 8], [8, 0]]
const scene: GuestScene = {
  skeleton: 'pose',
  groups: [{ id: 1, animation: 'idle1', tools: [] }, { id: 2, animation: 'idle2', tools: [] }],
  points: [
    { key: 'tap', group: 1, tool: 0, bone: 'fixed', corners: box, animations: ['tap'] },
    { key: 'hold', group: 1, tool: 0, bone: 'fixed', corners: box, hold: { mode: 1, time: 0.2, success: ['held'], fail: ['missed'] } },
    {
      key: 'drag', group: 1, tool: 0, bone: 'moveable', corners: box, collider: box, drag: true, animations: ['drag', 'released'],
      nextGroup: 2, motions: ['next'], destinations: [{ bone: 'fixed', corners: [[100, 0], [100, 8], [108, 8], [108, 0]] }],
    },
  ],
}

describe('BD2 guest pointer lifecycle', () => {
  it('plays the standalone PC pose, transition, and reaction and uses the base clip for shared actions', () => {
    const { stage, state } = harness(['idle1_v2', 'idle1_v3', 'next_v3', 'tap_v2', 'tap_v3', 'held_v2'])
    const group = { ...scene.groups[0]!, switchAnimation: 'next' }
    startGuestPose(stage.player, group, true)
    expect(stage.player.setAnimation).toHaveBeenCalledWith('idle1_v3', true)
    expect(state.setAnimation).toHaveBeenCalledWith(0, 'next_v3', false)
    expect(state.addAnimation).toHaveBeenCalledWith(0, 'idle1_v3', true, 0)

    const session = guestInteractions(scene, () => stage, vi.fn())
    session.setGroup(group, true)
    session.activate('tap')
    expect(state.setAnimation).toHaveBeenLastCalledWith(1, 'tap_v3', false)
    session.activate('hold')
    expect(state.setAnimation).toHaveBeenLastCalledWith(1, 'held', false)
  })

  it('leaves a canceled tap and a moved tap uncommitted', () => {
    const { stage, state } = harness()
    const session = guestInteractions(scene, () => stage, vi.fn())
    session.setGroup(scene.groups[0]!, true)

    expect(session.begin(1, { x: 4, y: 4 }, 'tap')).toBe(true)
    session.cancel()
    session.release(1)
    expect(state.setAnimation).not.toHaveBeenCalled()
    session.begin(2, { x: 4, y: 4 }, 'tap')
    session.move(2, { x: 40, y: 40 })
    session.release(2)
    expect(state.setAnimation).not.toHaveBeenCalled()

    session.begin(3, { x: 4, y: 4 }, 'tap')
    session.release(3)
    expect(state.setAnimation).toHaveBeenCalledWith(1, 'tap', false)
  })

  it('plays a press-triggered action once, before release', () => {
    const { stage, state } = harness()
    const point = { ...scene.points[0]!, tapTrigger: 'press' as const }
    const sound = { point: vi.fn(), endLoop: vi.fn(), gauge: vi.fn() }
    const session = guestInteractions({ ...scene, points: [point] }, () => stage, vi.fn(), sound)
    session.setGroup(scene.groups[0]!, true)

    expect(session.begin(1, { x: 4, y: 4 }, 'tap')).toBe(true)
    expect(state.setAnimation).toHaveBeenCalledExactlyOnceWith(1, 'tap', false)
    expect(sound.point).toHaveBeenCalledExactlyOnceWith(point, 'click', 0)
    expect(session.begin(2, { x: 4, y: 4 }, 'tap')).toBe(false)
    session.release(1)
    expect(sound.point).toHaveBeenCalledTimes(1)
    session.activate('tap')
    expect(sound.point).toHaveBeenCalledTimes(2)
  })

  it('completes a touch hold on wall time despite jitter and a slow frame, once per press', () => {
    const { stage, state } = harness()
    let time = 1
    const session = guestInteractions(scene, () => stage, vi.fn(), undefined, () => time)
    session.setGroup(scene.groups[0]!, true)
    session.begin(1, { x: 4, y: 4 }, 'hold', 'touch')
    session.move(1, { x: 14, y: 4 })
    time += 0.25
    session.tick(0.016)
    expect(state.setAnimation.mock.calls.filter(call => call[1] === 'held')).toHaveLength(1)
    session.release(1)
    session.begin(2, { x: 4, y: 4 }, 'hold')
    session.clear()
    time += 1
    session.tick(0.016)
    session.release(2)
    expect(state.setAnimation.mock.calls.filter(call => call[1] === 'held' || call[1] === 'missed')).toHaveLength(1)
  })

  it('changes poses on collider overlap while the pointer is still down', () => {
    const { stage } = harness()
    const change = vi.fn()
    const session = guestInteractions(scene, () => stage, change)
    session.setGroup(scene.groups[0]!, true)
    session.begin(1, { x: 4, y: 4 }, 'drag')
    session.move(1, { x: 48, y: 0 })
    session.release(1)
    expect(change).not.toHaveBeenCalled()
    session.begin(2, { x: 4, y: 4 }, 'drag')
    session.move(2, { x: 100, y: 0 })
    expect(change).toHaveBeenCalledExactlyOnceWith(scene.groups[1], 'next')
    session.release(2)
    expect(change).toHaveBeenCalledTimes(1)
  })

  it('returns from the last dragged position without jumping to the pointer-up position', () => {
    const { stage, state, bone } = harness()
    const change = vi.fn()
    let time = 0
    let displayedX = 0
    vi.mocked(stage.updateWorld).mockImplementation(() => { displayedX = bone.x })
    const session = guestInteractions(scene, () => stage, change, undefined, () => time)
    session.setGroup(scene.groups[0]!, true)
    session.begin(1, { x: 4, y: 4 }, 'drag')
    session.move(1, { x: 54, y: 4 })
    expect(displayedX).toBe(50)
    expect(state.addEmptyAnimation).not.toHaveBeenCalledWith(1, 0.08, 0)

    session.release(1, { x: 104, y: 4 })
    expect(change).not.toHaveBeenCalled()
    expect(state.setAnimation).toHaveBeenLastCalledWith(1, 'released', false)
    expect(displayedX).toBe(50)

    time = 0.09
    session.tick(0.09)
    expect(displayedX).toBeCloseTo(25)
    expect(bone.x).toBe(0)

    time = 0.2
    stage.updateWorld()
    session.tick(0.11)
    expect(displayedX).toBe(0)

    session.begin(2, { x: 4, y: 4 }, 'drag')
    session.move(2, { x: 54, y: 4 })
    session.cancel()
    expect(state.getCurrent(1)).toBeNull()
  })

  it.each(['fixed', 'parent'])('keeps the dragged bone in the %s target when its parent animates under a stationary pointer', targetBone => {
    const { stage, bone, parent } = harness()
    const drag = { ...scene.points[2]!, nextGroup: 0, motions: [],
      zone: { bone: targetBone, corners: [[0, -40], [0, 40], [200, 40], [200, -40]] as [number, number][] },
      destinations: scene.points[2]!.destinations!.map(region => region && { ...region, bone: targetBone }),
      hold: { mode: 2, time: 0.5, success: ['held'], fail: ['missed'] } }
    const sound = { point: vi.fn(), endLoop: vi.fn(), gauge: vi.fn() }
    let time = 0
    const session = guestInteractions({ ...scene, points: [drag] }, () => stage, vi.fn(), sound, () => time)
    session.setGroup(scene.groups[0]!, true)
    session.begin(1, { x: 4, y: 4 }, 'drag')
    session.move(1, { x: 104, y: 4 })

    for (const [elapsed, x, y] of [[0.3, -70, 60], [0.8, 30, -15]] as const) {
      time = elapsed
      parent.x = x
      parent.y = y
      session.tick(0.016)
      expect(bone.localToWorld({ x: 0, y: 0 })).toEqual({ x: 100, y: 0 })
    }

    expect(sound.point).not.toHaveBeenCalledWith(drag, 'success', 0)
    session.move(1, { x: 104, y: 4 })
    session.release(1)
    expect(sound.point).toHaveBeenCalledWith(drag, 'success', 0)
    expect(bone.localToWorld({ x: 0, y: 0 })).toEqual({ x: 30, y: -15 })
  })

  it('restarts a destination hold after leaving and resolves success only on release', () => {
    const { stage, state } = harness()
    const drag = { ...scene.points[2]!, nextGroup: 0, motions: [],
      hold: { mode: 2, time: 0.5, success: ['held'], fail: ['missed'] } }
    let time = 0
    const sound = { point: vi.fn(), endLoop: vi.fn(), gauge: vi.fn() }
    const session = guestInteractions({ ...scene, points: [drag] }, () => stage, vi.fn(), sound, () => time)
    session.setGroup(scene.groups[0]!, true)
    session.begin(1, { x: 4, y: 4 }, 'drag')
    session.move(1, { x: 100, y: 0 })
    time = 1
    session.move(1, { x: 48, y: 0 })
    session.move(1, { x: 100, y: 0 })
    time += 0.25
    session.release(1)
    expect(sound.point).toHaveBeenCalledWith(drag, 'fail', 0)
    session.begin(2, { x: 4, y: 4 }, 'drag')
    session.move(2, { x: 100, y: 0 })
    time += 0.55
    session.tick(0.01)
    expect(state.setAnimation).not.toHaveBeenCalledWith(1, 'held', false)
    session.release(2)
    expect(sound.point).toHaveBeenCalledWith(drag, 'success', 0)
  })

  it('keeps the dwell time across overlapping targets until the collider leaves its current target', () => {
    const { stage } = harness()
    const drag = { ...scene.points[2]!, nextGroup: 0, motions: [],
      destinations: [
        { bone: 'fixed', corners: box.map(([x, y]): [number, number] => [x + 100, y]) },
        { bone: 'fixed', corners: box.map(([x, y]): [number, number] => [x + 110, y]) },
      ],
      hold: { mode: 2, time: 0.5, success: ['held', 'held'], fail: ['missed', 'missed'] },
    }
    let time = 0
    const sound = { point: vi.fn(), endLoop: vi.fn(), gauge: vi.fn() }
    const session = guestInteractions({ ...scene, points: [drag] }, () => stage, vi.fn(), sound, () => time)
    session.setGroup(scene.groups[0]!, true)

    session.begin(1, { x: 4, y: 4 }, 'drag')
    session.move(1, { x: 117, y: 4 })
    time = 0.4
    session.move(1, { x: 109, y: 4 })
    time = 0.6
    session.release(1)
    expect(sound.point).toHaveBeenCalledWith(drag, 'success', 1)

    session.begin(2, { x: 4, y: 4 }, 'drag')
    session.move(2, { x: 117, y: 4 })
    time = 1.4
    session.move(2, { x: 105, y: 4 })
    time = 1.6
    session.release(2)
    expect(sound.point).toHaveBeenCalledWith(drag, 'fail', 0)
  })

  it('starts a new dwell while still overlapping the previous destination and settles on release', () => {
    const { stage } = harness()
    const drag = { ...scene.points[2]!, nextGroup: 0, motions: [],
      destinationPriority: 'newest' as const,
      destinations: [100, 106].map(offset => ({
        bone: 'fixed', corners: box.map(([x, y]): [number, number] => [x + offset, y]),
      })),
      hold: { mode: 2, time: 0.5, success: ['held', 'held'], fail: ['missed', 'missed'] },
    }
    let time = 0
    const sound = { point: vi.fn(), endLoop: vi.fn(), gauge: vi.fn() }
    const session = guestInteractions({ ...scene, points: [drag] }, () => stage, vi.fn(), sound, () => time)
    session.setGroup(scene.groups[0]!, true)

    session.begin(1, { x: 4, y: 4 }, 'drag')
    session.move(1, { x: 99, y: 4 })
    time = 0.6
    session.move(1, { x: 104, y: 4 })
    time = 0.8
    session.release(1)
    expect(sound.point).toHaveBeenCalledWith(drag, 'fail', 1)

    time = 1
    session.begin(2, { x: 4, y: 4 }, 'drag')
    session.move(2, { x: 99, y: 4 })
    time = 1.3
    session.move(2, { x: 104, y: 4 })
    time = 1.9
    session.tick(0.02)
    expect(sound.point).not.toHaveBeenCalledWith(drag, 'success', expect.any(Number))
    session.release(2)
    expect(sound.point).toHaveBeenCalledWith(drag, 'success', 1)
  })

  it('keeps the running dwell when the newest destination falls back to an existing overlap', () => {
    const { stage } = harness()
    const drag = { ...scene.points[2]!, nextGroup: 0, motions: [],
      destinationPriority: 'newest' as const,
      destinations: [100, 106].map(offset => ({
        bone: 'fixed', corners: box.map(([x, y]): [number, number] => [x + offset, y]),
      })),
      hold: { mode: 2, time: 0.5, loop: ['held', 'tap'], success: ['held', 'held'], fail: ['missed', 'missed'] },
    }
    let time = 0
    const sound = { point: vi.fn(), endLoop: vi.fn(), gauge: vi.fn() }
    const session = guestInteractions({ ...scene, points: [drag] }, () => stage, vi.fn(), sound, () => time)
    session.setGroup(scene.groups[0]!, true)

    session.begin(1, { x: 4, y: 4 }, 'drag')
    session.move(1, { x: 99, y: 4 })
    time = 0.6
    session.move(1, { x: 104, y: 4 })
    session.tick(0.02)
    expect(sound.point).toHaveBeenCalledWith(drag, 'loop', 1)
    sound.endLoop.mockClear()

    time = 0.9
    session.move(1, { x: 99, y: 4 })
    expect(sound.endLoop).toHaveBeenCalledOnce()
    session.tick(0.02)
    expect(sound.point).toHaveBeenCalledWith(drag, 'loop', 0)
    expect(sound.point.mock.calls.filter(([, phase]) => phase === 'motion').map(([, , index]) => index)).toEqual([0, 1])
    time = 1.15
    session.release(1)
    expect(sound.point).toHaveBeenCalledWith(drag, 'success', 0)
  })

  it('only accepts an animation loop callback from the active hold and destination', () => {
    const { stage, state } = harness()
    const drag = { ...scene.points[2]!, nextGroup: 0, motions: [],
      destinations: [100, 150].map(offset => ({
        bone: 'fixed', corners: box.map(([x, y]): [number, number] => [x + offset, y]),
      })),
      hold: { mode: 2, time: 0.5, loop: ['held', 'tap'], repeatAudioOnLoop: true },
    }
    const sound = { point: vi.fn(), endLoop: vi.fn(), gauge: vi.fn() }
    const session = guestInteractions({ ...scene, points: [drag] }, () => stage, vi.fn(), sound)
    session.setGroup(scene.groups[0]!, true)
    session.begin(1, { x: 4, y: 4 }, 'drag')
    session.move(1, { x: 104, y: 4 })
    session.tick(0.02)
    const first = state.getCurrent(2)!
    expect(sound.point).toHaveBeenCalledWith(drag, 'loop', 0)
    first.listener!.complete(first)

    session.move(1, { x: 154, y: 4 })
    first.listener!.complete(first)
    session.tick(0.02)
    const second = state.getCurrent(2)!
    expect(sound.point).toHaveBeenCalledWith(drag, 'loop', 1)
    second.listener!.complete(second)
    session.release(1)
    second.listener!.complete(second)

    expect(sound.point.mock.calls.filter(([, phase]) => phase === 'loop-repeat')).toEqual([
      [drag, 'loop-repeat', 0], [drag, 'loop-repeat', 1],
    ])
  })

  it('rejects a configuration whose secondary pose is absent', () => {
    expect(() => readGuestScene({
      schemaVersion: 1, sceneId: 'scene', scene: { ...scene, groups: [scene.groups[0], { ...scene.groups[1], skeleton: 'second' }] },
    }, 'scene', ['pose'])).toThrow('姿势素材')
  })

  it('loads the verified interaction options on the matching published point without overriding local configuration', () => {
    const tap = { ...scene.points[0]!, key: '-3211027075416700391' }
    const drag = { ...scene.points[2]!, key: '-3086921495439732494', hold: { mode: 2, time: 0.5 } }
    const read = (sceneId: string, points: GuestScene['points']) =>
      readGuestScene({ schemaVersion: 1, sceneId, scene: { ...scene, points } }, sceneId, ['pose']).points

    expect(read('illust_dating23', [tap, drag])).toEqual([{ ...tap, tapTrigger: 'press' }, drag])
    expect(read('illust_dating21', [tap, drag])).toEqual([tap, {
      ...drag, destinationPriority: 'newest', stopPreviousAudioOnLoop: true,
      hold: { ...drag.hold, repeatAudioOnLoop: true },
    }])
    expect(read('local-scene', [tap, drag])).toEqual([tap, drag])
    const explicitTap = { ...tap, tapTrigger: 'release' as const }
    expect(read('illust_dating23', [explicitTap])).toEqual([explicitTap])
    const explicitHold = { ...drag, hold: { ...drag.hold, repeatAudioOnLoop: false } }
    expect(read('illust_dating21', [explicitHold])[0]?.hold).toEqual(explicitHold.hold)
  })
})

describe('BD2 skill cut sequencing', () => {
  it('uses the timeline offsets at a cut boundary even when seeking backwards', () => {
    const { state, stage } = harness()
    const player: Player = stage.player
    const timeline = skillTimeline(player, {
      duration: 2,
      tracks: [{ trackIndex: 0, clips: [
        { name: 'A_cut', start: 0, duration: 1, clipIn: 0.1, speed: 1, loop: false },
        { name: 'B_cut', start: 1, duration: 1, clipIn: 0.2, speed: 2, loop: false },
      ] }],
    })
    expect(timeline.matched).toBe(true)
    sampleSkill(player, timeline, 1.25)
    expect(state.setAnimation).toHaveBeenLastCalledWith(0, 'B_cut', false)
    expect(state.setAnimation.mock.results.at(-1)?.value.trackTime).toBeCloseTo(0.7)
    sampleSkill(player, timeline, 0.25)
    expect(state.setAnimation).toHaveBeenLastCalledWith(0, 'A_cut', false)
    expect(state.setAnimation.mock.results.at(-1)?.value.trackTime).toBeCloseTo(0.35)
  })

  it('uses only available cut clips when a timeline targets a different version', () => {
    const { stage } = harness()
    const timeline = skillTimeline(stage.player, { tracks: [{ trackIndex: 0, clips: [
      { name: 'missing', start: 0, duration: 1, clipIn: 0, speed: 1, loop: false },
    ] }] })
    expect(timeline.matched).toBe(false)
    expect(timeline.clips.map(clip => clip.name)).toEqual(['A_cut', 'B_cut'])
  })
})
