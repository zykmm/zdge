import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';
import { fileURLToPath } from 'node:url';

// La interfaz habla con el motor de ZDGE (ui_server.py) en vez de con Tauri: los módulos de Tauri se
// sustituyen por src/zdge-bridge.js, que llama a /invoke/<comando> por HTTP local.
const bridge = fileURLToPath(new URL('./src/zdge-bridge.js', import.meta.url));

export default defineConfig({
  plugins: [react(), tailwindcss()],
  clearScreen: false,
  resolve: {
    alias: {
      '@tauri-apps/api/core': bridge,
      '@tauri-apps/api/event': bridge,
      '@tauri-apps/api/window': bridge,
      '@tauri-apps/api/app': bridge,
      '@tauri-apps/plugin-opener': bridge,
    },
  },
  build: { chunkSizeWarningLimit: 2000 },
  server: { port: 1420, strictPort: true },
});
