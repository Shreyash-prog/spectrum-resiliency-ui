import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import { fileURLToPath, URL } from 'node:url'

const api = process.env.VITE_API_TARGET || 'http://127.0.0.1:8000'

/// <reference types="vitest" />
export default defineConfig({
  plugins: [react()],
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  server: { port: 5173, proxy: { '/api': api, '/health': api } },
  preview: { port: 4173, proxy: { '/api': api, '/health': api } },
  build: {
    outDir: 'dist',
    chunkSizeWarningLimit: 1600,
    rollupOptions: {
      output: {
        manualChunks: {
          react: ['react', 'react-dom', 'react-router-dom'],
          charts: ['recharts'],
          editor: ['@uiw/react-codemirror', '@codemirror/lang-json', '@codemirror/lang-sql'],
        },
      },
    },
  },
  test: { environment: 'node', include: ['src/**/*.test.ts', 'src/**/*.test.tsx'] },   // a .test.tsx file asks for jsdom itself (// @vitest-environment jsdom)
})
