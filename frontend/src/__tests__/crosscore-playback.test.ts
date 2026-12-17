import { describe, expect, it, vi } from 'vitest'
import { type Action, hitTest } from '../crosscore/interaction'
import { Playback } from '../crosscore/playback'

function make(id: number, options: Partial<Action> = {}): Action {
  return { id: String(id), name: 'c' + id, type: 2, rects: [[0, 0, 10, 10, 0]], hidden: false,
    activation: {}, clicks: [], timeout: 0, gesture: 0, audio: [], ...options }
}

function player(...actions: Action[]) {
  const out = { start: vi.fn(() => 1), pose: vi.fn(), clear: vi.fn(), voice: vi.fn(),
    idle: vi.fn(), scene: vi.fn(), complete: vi.fn() }
  const state = new Playback(actions, [...actions.map(a => a.name), 'idle2'], out)
  return { state, out }
}

describe('CrossCore action controller', () => {
  it('keeps independent tracks and pauses indefinitely without clickTime', () => {
    const a = make(2, { type: 7, clicks: [.6, 1], activation: { 5: 1 } })
    const b = make(3, { type: 7, clicks: [1, 0] })
    const hidden = make(5, { hidden: true })
    const { state, out } = player(a, b, hidden)
    expect(state.play(a)).toBe(true)
    expect(state.visible(hidden)).toBe(true)
    state.tick(.5)
    expect(state.play(a)).toBe(false)
    expect(state.play(b)).toBe(true)
    state.tick(8)
    expect(state.snapshot()).toEqual({ 2: 1, 3: 1 })
    state.play(a)
    expect(state.visible(hidden)).toBe(false)
    state.tick(1)
    expect(state.snapshot()).toEqual({ 3: 1 })
    state.play(b)
    state.tick(.4)
    expect(out.pose).toHaveBeenLastCalledWith(3, .6, 1)
    state.tick(.6)
    expect(state.snapshot()).toEqual({})
  })

  it('times out only after reaching a stop and reverses from there', () => {
    const a = make(2, { type: 7, clicks: [.7, 1], timeout: 1000, activation: { 3: 1 } })
    const b = make(3, { hidden: true })
    const { state, out } = player(a, b)
    state.play(a)
    state.tick(.7)
    state.tick(.9)
    expect(state.progress(2)).toBe(.7)
    state.tick(.2)
    expect(out.pose.mock.lastCall?.[1]).toBeCloseTo(.5)
    state.tick(.7)
    expect(state.visible(b)).toBe(false)
  })

  it('changes the winning hitbox when a shared track crosses a threshold', () => {
    const a = make(2, { type: 7, clicks: [.6, 1], trackIndex: 9 })
    const b = make(3, { conditions: [2, 0] })
    const c = make(4, { conditions: [2, .4, .8] })
    const { state } = player(a, b, c)
    const top = () => hitTest([b, c].filter(x => state.visible(x)), { x: 0, y: 0 })
    expect(top()).toBe(b)
    state.play(a)
    state.tick(.2)
    expect(top()).toBeUndefined()
    state.tick(.3)
    expect(top()).toBe(c)
    state.resetTracks([2])
    expect(top()).toBe(b)
  })

  it('restores the destination clip to its own step, including new hot zones', () => {
    const b = make(7, { type: 7, clicks: [.4, .8, 1], activation: { 10: 1 } })
    const c = make(10, { hidden: true })
    const { state, out } = player(b, c)
    state.restore({ 2: 1, 3: 1 }, { 2: '7' })
    expect(state.visible(c)).toBe(true)
    expect(out.pose).toHaveBeenCalledWith(7, .4, 1)
    expect(state.snapshot()).toEqual({ 7: 1 })
    state.play(b)
    state.tick(.5)
    expect(state.progress(7)).toBe(.8)
    expect(out.voice).toHaveBeenCalledWith(b, 1)
  })

  it('switches idle on schedule, resets layers and chains to a hidden body action', () => {
    const a = make(2, { type: 7, clicks: [.5, 1] })
    const b = make(3, { idle: { anim: 'idle2', delay: 500 }, nextClick: 4 })
    const c = make(4, { hidden: true })
    const { state, out } = player(a, b, c)
    state.play(a)
    state.tick(.5)
    state.play(b)
    state.tick(.5)
    expect(out.idle).toHaveBeenCalledWith('idle2')
    expect(state.snapshot()).toEqual({})
    expect(state.play(b)).toBe(false)
    state.tick(.5)
    expect(state.current).toBe('c4')
  })

  it('tracks signed incremental drags and unlocks a dependent action', () => {
    const a = make(2, { type: 9, gesture: 1, drag: { speed: 2, limitPerc: .6, splitPerc: .5, stopTime: 1 } })
    const b = make(3, { needClicks: [2], noClick: [2] })
    const { state, out } = player(a, b)
    expect(state.visible(b)).toBe(false)
    state.beginDrag(a)
    state.drag(a, -400, 0)
    state.drag(a, 50, 0)
    state.release(a)
    state.tick(.5)
    expect(out.pose).toHaveBeenLastCalledWith(2, .5, 1)
    expect(state.visible(b)).toBe(false)
    state.tick(1)
    expect(state.visible(b)).toBe(true)
  })

  it('pauses at stopPerc and limits repeat taps in the configured interval', () => {
    const a = make(2, { actions: { stopPerc: .5, stopTime: 3, stopLimit: .85, stopCount: 1 } })
    const { state } = player(a)
    state.play(a)
    state.tick(.6)
    state.tick(1)
    expect(state.busy).toBe(true)
    expect(state.play(a)).toBe(true)
    expect(state.trigger(2)).toBe(false)
    state.tick(.5)
    expect(state.busy).toBe(false)
  })
})
