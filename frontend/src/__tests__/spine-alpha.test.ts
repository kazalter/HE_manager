import { expect, it, vi } from 'vitest'
import { mountSpine } from '../bd2/spineStage'

const loaded = vi.hoisted(() => ({ header: '', pma: false }))

vi.mock('@esotericsoftware/spine-player-42', async () => {
  const { TextureAtlas } = await vi.importActual<typeof import('@esotericsoftware/spine-player-42')>('@esotericsoftware/spine-player-42')
  return {
    SpinePlayer: class {
      assetManager = {
        get: (url: string) => url === '/model.atlas' && new TextureAtlas('character.png\nsize:64,64\n' + loaded.header),
      }
      constructor(_: HTMLElement, config: { success: (player: unknown) => void; premultipliedAlpha: boolean }) {
        config.success(this)
        loaded.pma = config.premultipliedAlpha
      }
      stopRendering() {}
      dispose() {}
    },
  }
})

it.each([
  ['pma:true', true, true],
  ['\tpma: true', true, true],
  ['pma:false', true, false],
  ['', true, false],
  ['pma:true', false, false],
] as const)('uses atlas header %j when enabled=%s for the first draw', async (header, useAtlasPma, expected) => {
  loaded.header = header
  const stage = await mountSpine(document.createElement('div'), {
    id: 'test', runtime: '4.2', skeleton_url: '/model.json', atlas_url: '/model.atlas',
  }, new AbortController().signal, { assetBase: '', useAtlasPma })
  stage.dispose()
  expect(loaded.pma).toBe(expected)
})
