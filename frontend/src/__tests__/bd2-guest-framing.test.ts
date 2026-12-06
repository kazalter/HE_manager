import { describe, expect, it } from 'vitest'
import { chooseGuestFrame, guestCamera } from '../bd2/guestFraming'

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

  it('covers the camera frame and respects the subject on a narrow display', () => {
    const framing = chooseGuestFrame(artwork)!
    const desktop = guestCamera(framing, 900, 560)
    expect(desktop.zoom * 900).toBeCloseTo(3600 * 0.95)
    const phone = guestCamera(framing, 240, 700)
    expect(phone.x - phone.zoom * 120).toBeLessThan(framing.focus.left)
    expect(phone.x + phone.zoom * 120).toBeGreaterThan(framing.focus.right)
  })
})
