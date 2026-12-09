// Puente entre la interfaz y el motor de ZDGE (ui_server.py). Reemplaza a @tauri-apps/api.
// El servidor solo escucha en 127.0.0.1 y exige el token que inyecta en la página, para que ninguna web
// abierta en el navegador pueda mandar órdenes a ZDGE.
const TOKEN = window.__ZDGE_TOKEN || new URLSearchParams(location.search).get('t') || '';

export async function invoke(cmd, args = {}) {
  const r = await fetch(`/invoke/${cmd}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-ZDGE': TOKEN },
    body: JSON.stringify(args ?? {}),
  });
  const body = await r.json().catch(() => null);
  if (!r.ok) throw body?.error ?? `HTTP ${r.status}`;
  return body?.result ?? null;
}

// Eventos del motor (bench://sample, ...) por Server-Sent Events: una sola conexión compartida.
const handlers = new Map();
let source = null;
function ensureSource() {
  if (source) return;
  source = new EventSource(`/events?t=${encodeURIComponent(TOKEN)}`);
  source.onmessage = (m) => {
    try {
      const { event, payload } = JSON.parse(m.data);
      (handlers.get(event) ?? []).forEach((h) => h({ event, payload }));
    } catch {}
  };
}

export async function listen(event, handler) {
  ensureSource();
  if (!handlers.has(event)) handlers.set(event, new Set());
  handlers.get(event).add(handler);
  return () => handlers.get(event)?.delete(handler);
}

// En la app (ZDGE.exe, Tauri) los botones de la barra mueven la ventana de verdad; en Edge modo app la ventana tiene
// su propia barra de Windows, así que ahí solo existen por compatibilidad.
const TAURI_WINDOW = window.__TAURI__?.window;
export const IS_APP = !!TAURI_WINDOW;

export function getCurrentWindow() {
  if (TAURI_WINDOW) return TAURI_WINDOW.getCurrentWindow();
  return {
    minimize: async () => {},
    toggleMaximize: async () => {},
    close: async () => window.close(),
  };
}

export async function getVersion() {
  return invoke('app_version');
}

export async function openUrl(url) {
  return invoke('open_url', { url });
}

// Latido: si la ventana se cierra, el servidor se apaga solo a los pocos segundos.
setInterval(() => fetch('/ping', { method: 'POST', headers: { 'X-ZDGE': TOKEN } }).catch(() => {}), 4000);
