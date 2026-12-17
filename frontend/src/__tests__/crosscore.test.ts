import { describe, expect, it } from 'vitest'
import { dragFraction, entryIdle, hitTest, mapActivation, nextStep, selectClip, tapClips, transitionClip, type Action } from '../crosscore/interaction'
import { maskWindow, prefabWindow, tipActions } from '../crosscore/framing'

const action: Action = {
  id: '3', name: 'motion', rects: [[20, 50, 40, 10, 90]], hidden: false,
  activation: {}, clicks: [.5, 1, 0], timeout: 350, gesture: 3, drag: { speed: 2, limitPerc: .8 }, audio: [],
}

describe('CrossCore', () => {
  it('cycles ordered variants and samples only available weighted clips', () => {
    const cursor = new Map([['3', 7]])
    const clips = ['a', 'b']
    const ordered = { ...action, order: ['a', 'missing', 'b'] }
    expect([1, 2, 3].map(() => selectClip(ordered, clips, cursor))).toEqual(['a', 'b', 'a'])
    expect(cursor.get('3')).toBe(7)
    const weighted: Action = { ...action, random: [['a', .2], ['missing', .5], ['b', .3]] }
    expect(selectClip(weighted, clips, cursor, .39)).toBe('a')
    expect(selectClip(weighted, clips, cursor, .41)).toBe('b')
  })
  it('rotates around the center and prioritizes overlapping front regions', () => {
    expect(hitTest([action], { x: 30, y: 50 })).toBeUndefined()
    expect(hitTest([action, { ...action, id: '9' }], { x: 20, y: 65 })?.id).toBe('9')
  })
  it('resumes, reverses and times out repeated clicks', () => {
    const one = nextStep(action, undefined, 80)
    expect(one).toMatchObject({ start: 0, end: .5, final: false })
    const two = nextStep(action, one.next, 100)
    expect(two).toMatchObject({ start: .5, end: 1, final: false })
    expect(nextStep(action, two.next, 200)).toMatchObject({ start: 1, end: 0, final: true })
    expect(nextStep(action, two.next, 451).index).toBe(0)
    expect(nextStep({ ...action, id: '4' }, two.next, 112).index).toBe(0)
  })
  it('applies the configured drag axis, speed and limit', () => {
    expect(dragFraction(action, 250, -10).progress).toBe(.5)
    expect(dragFraction(action, 900, 0).progress).toBe(.8)
    expect(dragFraction({ ...action, gesture: 4 }, 0, -200).progress).toBe(.4)
    expect(dragFraction(action, -200, 0).progress).toBe(0)
  })
})

describe('CrossCore masked scenes', () => {
  const masks = [
    { left: -6900, right: 6500, bottom: -3800, top: -500 },
    { left: -6600, right: -980, bottom: -4500, top: 5800 },
    { left: 1210, right: 6100, bottom: -4100, top: 5400 },
    { left: -7000, right: 6800, bottom: 1130, top: 5500 },
  ]
  const names = ['click9', 'click10', 'click11', 'click12', 'guochang', 'idle3']
  it('frames the opening only when all four mattes surround the artwork', () => {
    expect(maskWindow(masks)).toEqual({ left: -980, right: 1210, bottom: -500, top: 1130 })
    expect(maskWindow(masks.slice(1))).toBeUndefined()
    expect(maskWindow([...masks.slice(0, 3), { ...masks[3]!, left: 1 }])).toBeUndefined()
  })
  it('maps numbered tips and excludes offscreen helpers from rotation', () => {
    const bones = [[9, 159, 202], [10, -890, 763], [11, 848, -304], [12, -1363, 635]].map(
      ([id, x, y]) => ({ data: { name: 'tip_' + id }, worldX: x!, worldY: y! }))
    const tips = tipActions(names, bones, maskWindow(masks)!)
    expect(tapClips(names, tips)).toEqual(['click9', 'click10', 'click11'])
    expect(hitTest(tips, { x: -890, y: 763 })?.name).toBe('click10')
    expect(hitTest(tips, { x: 848, y: -304 })?.name).toBe('click11')
    expect(tapClips(['click10', 'idle2', 'click2', 'in'], [])).toEqual(['click2', 'click10'])
    expect(tapClips(['idle', 'transition'], [])).toEqual([])
  })
})

describe('CrossCore scene changes', () => {
  it('selects a stable idle and handles reverse transitions and single-clip cutaways', () => {
    expect(entryIdle(['click1', 'idle10', 'idle2'])).toBe('idle2')
    expect(transitionClip(['guochang1', 'guochang2'], true)).toBe('guochang2')
    expect(transitionClip(['click11'], true)).toBe('click11')
  })
  it('carries only the configured activations across roles, including disabled states', () => {
    expect(mapActivation({ 1: 0, 2: 1, 3: 1 }, {
      target: 'second', ms: 300, map: { 1: '7', 2: '9', 4: '5' },
    })).toEqual({ 7: 0, 9: 1 })
  })
})

it('resolves a shared tip to a switch without cycling the transition as a click', () => {
  const bounds = { width: 210000, height: 98000, x: -100000, y: -45000 }
  const box = prefabWindow(bounds, { pos: [0, -640], scale: .32 }, true)!
  const actions = tipActions(['click1_1', 'guochang'], [
    { data: { name: 'tip_1' }, worldX: 0, worldY: 2000 },
    { data: { name: 'tip_4' }, worldX: -3000, worldY: 2000 },
  ], box, { tip: 4, target: 'next', via: 'cut', ms: 2667 })
  expect(hitTest(actions, { x: -3000, y: 2000 })?.switch?.target).toBe('next')
  expect(tapClips([], actions)).toEqual(['click1_1'])
})
