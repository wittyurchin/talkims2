import basicSsl from '@vitejs/plugin-basic-ssl'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// Phones only allow microphone access on secure origins, so the dev server can serve
// HTTPS with a self-signed certificate when VITE_HTTPS=1 (accept the warning once).
// /api is proxied to the TalkIMS API so the browser talks to a single origin.
const https = process.env.VITE_HTTPS === '1'
const apiTarget = process.env.TALKIMS_API_URL ?? 'http://localhost:8000'

export default defineConfig({
  plugins: [react(), ...(https ? [basicSsl()] : [])],
  server: {
    host: true,
    port: 5173,
    proxy: {
      '/api': { target: apiTarget, changeOrigin: false },
    },
  },
})
