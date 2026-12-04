import { defineConfig } from 'vite'
export default defineConfig({ root: __dirname, base: './', build: { target: 'esnext', outDir: process.env.LOOKDEV_OUT || 'dist', emptyOutDir: true, chunkSizeWarningLimit: 4000 } })
