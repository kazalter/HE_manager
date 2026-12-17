import { defineConfig } from 'vite'
import { neutralTheme } from '@astryxdesign/theme-neutral/built'
import vue from '@vitejs/plugin-vue'
import tailwindcss from '@tailwindcss/vite'
import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'

// Translate Neutral's light-dark() colors once. HE utilities expect space-separated
// sRGB channels, and importing the theme object in the browser pulls in its icon registry.
function neutralColors(mode: 'light' | 'dark') {
  const rgb = (name: string) => {
    const value = String(neutralTheme.tokens[`--color-${name}`])
    const pair = /^light-dark\(#([0-9a-f]{6}),\s*#([0-9a-f]{6})\)$/i.exec(value)
    if (!pair) throw new Error(`Unsupported Astryx color ${name}: ${value}`)
    return pair[mode === 'light' ? 1 : 2]!.match(/../g)!.map(c => parseInt(c, 16)).join(' ')
  }
  return {
    background: rgb('background-body'), sidebar: rgb('background-surface'),
    surface: rgb('background-surface'), 'surface-2': rgb('background-gray'),
    'surface-3': rgb('accent-muted'), line: rgb('border-emphasized'),
    'line-strong': rgb('border-control'), ink: rgb('text-primary'),
    muted: rgb('text-secondary'), subtle: rgb('text-secondary'), faint: rgb('text-secondary'),
    accent: rgb('accent'), 'accent-glow': rgb('text-info'), 'on-accent': rgb('on-accent'),
  }
}

const buildId = process.env.HE_BUILD_ID || new Date().toISOString()
const projectDir = fileURLToPath(new URL('.', import.meta.url))
function sourceInfo() {
  try {
    const git = (...args: string[]) => execFileSync('git', ['-C', projectDir, ...args], { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] }).trim()
    const revision = git('rev-parse', 'HEAD')
    if (!/^[0-9a-f]{40}$/i.test(revision)) throw new Error('invalid revision')
    return { revision, dirty: Boolean(git('status', '--porcelain', '--untracked-files=no')) }
  } catch { return { revision: null, dirty: null } }
}
const source = sourceInfo()
const buildInfo = { buildId, sourceRevision: source.revision, sourceDirty: source.dirty }

export default defineConfig({
  server: {
    proxy: {
      '/l2d/models/': { target: 'http://127.0.0.1:8010' },
      '/l2d/': { target: 'http://127.0.0.1:5174', ws: true },
    },
  },
  define: {
    '__HE_NEUTRAL__': JSON.stringify({ light: neutralColors('light'), dark: neutralColors('dark') }),
    'import.meta.env.HE_BUILD_ID': JSON.stringify(buildId),
    'import.meta.env.HE_SOURCE_REVISION': JSON.stringify(source.revision),
    'import.meta.env.HE_SOURCE_DIRTY': JSON.stringify(source.dirty),
  },
  plugins: [
    vue(),
    tailwindcss(),
    {
      name: 'he-build-version',
      generateBundle() { this.emitFile({ type: 'asset', fileName: 'version.json', source: JSON.stringify(buildInfo) }) },
    },
  ],
  build: {
    emptyOutDir: true,
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes('node_modules')) {
            // Avoid pulling the optional React adapter into the initial Vue bundle.
            if (/\/node_modules\/(?:@astryxdesign|@stylexjs|react|react-dom|lucide-react|scheduler|@formatjs|intl-messageformat)\//.test(id)) return
            if (id.includes('artplayer')) {
              return 'artplayer'
            }
            // Leave the two lazy Spine runtimes in their own dependency graphs.
            if (id.includes('@esotericsoftware/spine-')) return
            if (id.includes('lucide-vue-next')) {
              return 'lucide-icons'
            }
            if (id.includes('vue') || id.includes('vue-router') || id.includes('axios')) {
              return 'vendor-core'
            }
            return 'vendor-others'
          }
        }
      }
    },
    chunkSizeWarningLimit: 800
  }
})
