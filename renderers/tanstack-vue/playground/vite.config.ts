import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vitest/config'

export default defineConfig({
  // This folder, so `pnpm dev` serves the playground's index.html.
  root: decodeURIComponent(new URL('.', import.meta.url).pathname),
  plugins: [vue()],
  server: { host: '0.0.0.0', port: 5179, strictPort: true },
})
