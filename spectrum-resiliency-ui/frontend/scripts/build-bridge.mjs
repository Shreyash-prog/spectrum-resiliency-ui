// Builds the Glean Bridge extension (minified) into the backend, which serves
// it as a per-user zip:  npm run build:bridge
import { build } from 'esbuild'
import { copyFileSync, mkdirSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const src = resolve(here, '../extension/glean-bridge')
const out = resolve(here, '../../backend/app/static/glean_bridge')
mkdirSync(out, { recursive: true })
await build({
  entryPoints: ['background', 'glean', 'studio', 'popup'].map((n) => `${src}/${n}.ts`),
  outdir: out, bundle: true, minify: true, format: 'iife', target: 'chrome116', legalComments: 'none',
  banner: { js: '/* Glean Bridge for Spectrum Resiliency Studio. Source: frontend/extension/glean-bridge */' },
})
for (const f of ['popup.html', 'manifest.template.json']) copyFileSync(`${src}/${f}`, `${out}/${f}`)
console.log('glean bridge ->', out)
