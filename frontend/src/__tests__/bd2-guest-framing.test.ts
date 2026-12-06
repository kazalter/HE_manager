import { describe, expect, it } from 'vitest'
import { chooseGuestFrame, followGuestView, guestCamera, guestFillCamera } from '../bd2/guestFraming'

describe('BD2 guest framing', () => {
  const artwork = [
    { left: -1800, right: 1800, bottom: -2000, top: 2000, background: true },
    { left: -650, right: -100, bottom: -500, top: 600, background: false },
    { left: -300, right: 600, bottom: -700, top: 300, background: false },
    { left: -250, right: 250, bottom: 400, top: 900, background: false },
    { left: -500, right: 450, bottom: -710, top: 700, background: false },
  ]

  it('frames the active artwork even when another panel has more attachments', () => {
    const offstage = Array.from({ length: 12 }, (_, i) => ({
      left: -5200 + i, right: -4200 + i, bottom: -600, top: 900, background: false,
    }))
    const frame = chooseGuestFrame([...artwork, ...offstage], [
      { x: -200, y: 400 }, { x: 335, y: -200 }, { x: -4840, y: 100 },
      { x: 50_000, y: -50_000 },
    ])!
    expect(frame.focus).toEqual({ left: -650, right: 600, bottom: -710, top: 900 })
    expect(frame.frame).toEqual({ left: -1800, right: 1800, bottom: -2000, top: 2000 })
  })

  it('keeps an active drag destination and touch handles inside the canvas', () => {
    const end = { x: -930, y: -1700 }
    const frame = chooseGuestFrame(artwork, [], [end])!
    for (const [w, h] of [[390, 520], [1200, 450]] as const) {
      const camera = guestCamera(frame, w, h)
      expect(camera.y - camera.zoom * h / 2).toBeLessThan(end.y)
      expect(camera.x - camera.zoom * w / 2).toBeLessThan(end.x)
      expect(camera.y + camera.zoom * h / 2).toBeGreaterThan(frame.focus.top)
    }
  })

  it('ignores parked handles and faraway drag targets when setting the viewport', () => {
    const nearby = { x: -930, y: -1700 }
    const frame = chooseGuestFrame(artwork, [{ x: 50_000, y: -50_000 }], [
      nearby, { x: 96_000_000, y: 1_000_000_000 }, { x: NaN, y: 50 },
    ])!
    expect(frame.focus).toEqual({ left: -930, right: 600, bottom: -1700, top: 900 })
    const fit = guestCamera(frame, 1000, 640)
    expect(fit.zoom).toBeCloseTo(2600 * 1.07 / 640)
  })

  it('fits the subject without zooming out to cover an oversized backdrop', () => {
    const framing = chooseGuestFrame(artwork)!
    const desktop = guestCamera(framing, 900, 560)
    expect(desktop.zoom * 560).toBeCloseTo(1610 * 1.07)
    const phone = guestCamera(framing, 240, 700)
    expect(phone.x - phone.zoom * 120).toBeLessThan(framing.focus.left)
    expect(phone.x + phone.zoom * 120).toBeGreaterThan(framing.focus.right)
  })

  it('centers the subject and covers the canvas on request', () => {
    const framing = chooseGuestFrame(artwork, [], [{ x: -930, y: -1700 }])!
    const carried = { x: 50, y: 200, span: 1680 }
    const fill = guestFillCamera(framing, 900, 560, carried)
    expect(carried.span * 900 / 560 / fill.zoom).toBeCloseTo(1250)
    expect(carried.span / fill.zoom).toBeLessThan(1610)
    expect(carried.x + fill.x).toBeCloseTo(-25)
    expect(carried.y + fill.y).toBeCloseTo(95)
  })

  it('keeps the camera steady when the next pose and its controls fit', () => {
    const view = { x: 0, y: 0, span: 100 }
    const next = chooseGuestFrame([{ left: -30, right: 40, bottom: -20, top: 45, background: false }],
      [{ x: 55, y: 0 }])!
    expect(followGuestView(view, next, 200, 100)).toEqual(view)
    expect(followGuestView(view, next, 400, 200)).toEqual(view)
    expect(followGuestView(view, next, 100, 100)).toEqual({ ...view, x: 7 })
  })

  it('follows a displaced subject at the same scale when its bounds exceed the canvas', () => {
    const view = { x: 0, y: 0, span: 100 }
    const next = chooseGuestFrame([{ left: 200, right: 330, bottom: -40, top: 30, background: false }],
      [{ x: 210, y: 90 }])!
    expect(followGuestView(view, next, 100, 100)).toEqual({ ...view, x: 250 })
    const wide = chooseGuestFrame([{ left: 200, right: 600, bottom: -40, top: 30, background: false }])!
    expect(followGuestView(view, wide, 100, 100)).toEqual({ ...view, x: 375 })
  })
})
