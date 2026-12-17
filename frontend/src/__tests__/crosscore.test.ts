import { describe, expect, it } from 'vitest'
import { dragFraction, hitTest, nextStep, type Action } from '../crosscore/interaction'

const action: Action = {
  id: '3', name: 'motion', rects: [[20, 50, 40, 10, 90]], hidden: false,
  activation: {}, clicks: [.5, 1, 0], timeout: 350, gesture: 3, drag: { speed: 2, limitPerc: .8 }, audio: [],
}

describe('CrossCore', () => {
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
