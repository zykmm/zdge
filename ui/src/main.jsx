// Entrada de ZDGE: ventana, navegación, idioma y estado del motor. Diseño de Ghost Tune (mismo autor), GPL-3.0-only.
import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { invoke } from "@tauri-apps/api/core";
import { getCurrentWindow, IS_APP } from "./zdge-bridge.js";
import { HomePage, engineMode } from "./home.jsx";
import { Mark, Rotor } from "./logo.jsx";
import { StatsPage } from "./stats.jsx";
import { GameModeSetup } from "./gamemode-setup.jsx";
import { HelpPage } from "./help.jsx";
import { CleanupPage, HistoryPage, ResourcesPage } from "./extras.jsx";
import { AppsPage } from "./apps.jsx";
import { Language, useT } from "./i18n.js";
import {
  ActivityIcon,
  BrushIcon,
  PackageXIcon,
  CircleQuestionMarkIcon,
  ChartLineIcon,
  Gamepad2Icon,
  LayoutDashboardIcon,
  LoaderCircleIcon,
  ScrollTextIcon,
  TriangleExclamationPointIcon,
} from "./icons.jsx";
import "./styles.css";

const NAV = [
  { id: "home", Icon: LayoutDashboardIcon, en: "Overview", es: "Inicio" },
  { id: "stats", Icon: ChartLineIcon, en: "Sessions", es: "Sesiones" },
  { id: "game-mode", Icon: Gamepad2Icon, en: "Game Mode", es: "Game Mode" },
  { id: "resources", Icon: ActivityIcon, en: "Monitor", es: "Monitor" },
  { id: "clean", Icon: BrushIcon, en: "Cleanup", es: "Limpieza" },
  { id: "apps", Icon: PackageXIcon, en: "Apps", es: "Apps" },
  { id: "history", Icon: ScrollTextIcon, en: "History", es: "Historial" },
  { id: "help", Icon: CircleQuestionMarkIcon, en: "Help", es: "Ayuda" },
];

const FALLBACK_SETTINGS = {
  enabled: true,
  trigger: "any_fullscreen",
  games: [],
  freeze: false,
  freeze_apps: [],
  priority: true,
  p_cores: true,
  services_basic: true,
  services_aggressive: false,
  standby: { mode: "gaming", list_mb: 1024, free_below_mb: 2048, interval_secs: 5 },
};

function readLang() {
  try {
    const saved = localStorage.getItem("zdge.lang");
    if (saved === "es" || saved === "en") return saved;
  } catch {}
  return typeof navigator !== "undefined" && navigator.language?.startsWith("es") ? "es" : "en";
}

function WindowButtons() {
  const t = useT();
  if (!IS_APP) return null;
  const w = getCurrentWindow();
  const glyph = { width: 10, height: 10, viewBox: "0 0 10 10", "aria-hidden": true };
  return (
    <div className="no-drag flex items-center gap-1">
      <button type="button" className="grid size-8 place-items-center rounded-lg text-ash hover:bg-white/10 hover:text-paper" aria-label={t("Minimize", "Minimizar")} onClick={() => w.minimize()}>
        <svg {...glyph}><path d="M1 5h8" stroke="currentColor" strokeWidth="1.4" /></svg>
      </button>
      <button type="button" className="grid size-8 place-items-center rounded-lg text-ash hover:bg-white/10 hover:text-paper" aria-label={t("Maximize", "Maximizar")} onClick={() => w.toggleMaximize()}>
        <svg {...glyph}><rect x="1.2" y="1.2" width="7.6" height="7.6" fill="none" stroke="currentColor" strokeWidth="1.3" /></svg>
      </button>
      <button type="button" className="grid size-8 place-items-center rounded-lg text-ash hover:bg-heat hover:text-paper" aria-label={t("Close", "Cerrar")} onClick={() => w.close()}>
        <svg {...glyph}><path d="M1.5 1.5l7 7M8.5 1.5l-7 7" stroke="currentColor" strokeWidth="1.4" /></svg>
      </button>
    </div>
  );
}

function EngineCard({ status, go }) {
  const t = useT();
  const mode = engineMode(status);
  const label = {
    loading: t("Connecting", "Conectando"),
    setup: t("Not active", "Sin activar"),
    off: t("Off", "Apagado"),
    starting: t("Starting", "Arrancando"),
    stopped: t("Stopped", "Parado"),
    ready: t("Armed", "Activo"),
    active: t("Boosting", "Optimizando"),
  }[mode];
  const live = mode === "active" || mode === "ready";
  const warn = mode === "setup" || mode === "stopped";
  return (
    <button
      type="button"
      onClick={() => go("home")}
      className="panel cut cut-sm group mt-auto flex w-full cursor-pointer items-center gap-3 p-3 text-left transition-transform duration-200 active:scale-[0.98]"
    >
      <Rotor mode={mode === "active" ? "active" : live ? "ready" : warn ? "warn" : "off"} className="size-11">
        <span className={`size-1.5 rounded-full ${live ? "bg-volt" : warn ? "bg-heat" : "bg-graphite"} ${mode === "active" ? "pulse-dot" : ""}`} />
      </Rotor>
      <span className="min-w-0 flex-1">
        <span className="label block">Game Mode</span>
        <span className={`mt-1 block truncate text-sm font-bold ${live ? "text-volt" : warn ? "text-[#ffa08a]" : "text-paper"}`}>
          {mode === "active" && status?.game_name ? status.game_name : label}
        </span>
      </span>
    </button>
  );
}

/** Menú con un solo indicador que se desliza hasta el elemento activo. */
function Nav({ route, go }) {
  const t = useT();
  const refs = useRef({});
  const [y, setY] = useState(0);
  useLayoutEffect(() => {
    const el = refs.current[route];
    if (el) setY(el.offsetTop);
  }, [route]);
  return (
    <nav aria-label={t("Main navigation", "Navegación principal")} className="nav flex flex-col gap-1">
      <span className="nav-pill" style={{ transform: `translateY(${y}px)` }} aria-hidden="true" />
      {NAV.map(({ id, Icon, en, es }) => (
        <button
          key={id}
          ref={(el) => (refs.current[id] = el)}
          type="button"
          className="nav-item flex cursor-pointer items-center gap-3 px-3 text-left text-sm font-semibold text-ash"
          aria-current={route === id ? "page" : undefined}
          onClick={() => go(id)}
        >
          <Icon aria-hidden="true" className="size-4 shrink-0" strokeWidth={1.75} />
          {t(en, es)}
        </button>
      ))}
    </nav>
  );
}

function Chrome({ route, dir, go, lang, setLang, error, onRetry, status }) {
  const t = useT();
  return (
    <div className="relative flex h-full">
      <div className="app-bg" aria-hidden="true" />
      <aside className="glass-dark relative z-10 flex w-64 shrink-0 flex-col p-4">
        <div className="titlebar-drag flex items-center gap-3 px-2 pb-8 pt-4">
          <Mark className="size-8 shrink-0 text-paper" live={status?.active} />
          <p className="display-x text-[1.375rem] leading-none">ZDGE</p>
        </div>
        <Nav route={route} go={go} />
        <EngineCard status={status} go={go} />
        <div className="flex items-center justify-between px-2 pt-4 text-xs text-graphite">
          <span>v1.1 · GPL-3.0</span>
          <button type="button" className="cursor-pointer text-ash hover:text-paper" onClick={() => invoke("open_url", { url: "https://github.com/zykmm/zdge" })}>
            GitHub
          </button>
        </div>
      </aside>

      <div className="relative z-10 flex min-w-0 flex-1 flex-col">
        <header className="glass titlebar-drag flex h-14 items-center justify-between gap-4 pl-12 pr-3">
          <p className="flex items-center gap-2 text-sm text-ash" role="status">
            {error ? (
              <span className="flex items-center gap-2 text-amber-300">
                <TriangleExclamationPointIcon aria-hidden="true" className="size-4" />
                {t("Engine connection lost", "Sin conexión con el motor")}
              </span>
            ) : (
              <>
                <span className="size-1.5 rounded-full bg-volt" />
                {t("Local engine connected", "Motor local conectado")}
              </>
            )}
          </p>
          <div className="no-drag flex items-center gap-4">
            <div className="lang-toggle" role="group" aria-label={t("Language", "Idioma")}>
              {["es", "en"].map((l) => (
                <button key={l} type="button" aria-pressed={lang === l} onClick={() => setLang(l)}>
                  {l.toUpperCase()}
                </button>
              ))}
            </div>
            <WindowButtons />
          </div>
        </header>

        <main id="main" className="scroll-area flex-1 outline-none" tabIndex={-1}>
          {error && (
            <div className="mx-10 mt-6 flex items-center justify-between gap-4 rounded-2xl border border-amber-300/30 bg-amber-300/[0.06] px-5 py-4" role="alert">
              <p className="text-sm leading-relaxed text-ash">
                {t(
                  "ZDGE could not reach the local engine. Your games and settings are unchanged.",
                  "ZDGE no pudo conectar con el motor local. Tus juegos y ajustes no han cambiado.",
                )}
              </p>
              <button type="button" className="btn btn-ghost shrink-0 px-4 py-2 text-sm" onClick={onRetry}>
                {t("Try again", "Reintentar")}
              </button>
            </div>
          )}
          <div key={route} className="page-enter" style={{ "--dir": dir }}>
            {route === "home" && <HomePage state={{ go }} />}
            {route === "stats" && <StatsPage state={{ go }} />}
            {route === "game-mode" && <GameModeRoute go={go} />}
            {route === "resources" && <ResourcesPage />}
            {route === "history" && <HistoryPage />}
            {route === "clean" && <CleanupPage />}
            {route === "apps" && <AppsPage />}
            {route === "help" && <HelpPage go={go} />}
          </div>
        </main>
      </div>
    </div>
  );
}

function GameModeRoute({ go }) {
  const t = useT();
  const [state, setState] = useState(null);
  const [procs, setProcs] = useState([]);
  const [refreshing, setRefreshing] = useState(false);
  const [note, setNote] = useState(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    setRefreshing(true);
    invoke("gm_get_state")
      .then((r) => setState(r))
      .catch((e) => setNote(String(e)))
      .finally(() => setRefreshing(false));
    invoke("gm_list_processes")
      .then(setProcs)
      .catch(() => {});
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const settings = state?.settings ?? FALLBACK_SETTINGS;
  const onChange = (next) => {
    setState((s) => ({ ...(s ?? {}), settings: next }));
    setBusy(true);
    invoke("gm_apply", { settings: next })
      .then((r) => setState((s) => ({ ...(s ?? {}), settings: r.settings, status: r.status })))
      .catch((e) => setNote(String(e)))
      .finally(() => setBusy(false));
  };

  if (!state) {
    return (
      <div className="grid flex-1 place-items-center py-24">
        <LoaderCircleIcon aria-label={t("Loading…", "Cargando…")} className="size-6 animate-spin text-ash" />
      </div>
    );
  }

  return (
    <div className="page">
      <h1 className="display-x text-5xl"><span className="slant">Game Mode</span></h1>
      <p className="lead mt-4">
        {t(
          "What ZDGE does while you play. Everything is reversible: when you close the game, Windows goes back to how it was.",
          "Lo que ZDGE hace mientras juegas. Todo es reversible: al cerrar el juego, Windows vuelve a como estaba.",
        )}
      </p>
      {note && (
        <p className="mt-4 flex items-start gap-2 text-sm text-amber-300" role="alert">
          <TriangleExclamationPointIcon aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
          {note}
        </p>
      )}
      {busy && (
        <p className="mt-4 flex items-center gap-2 text-sm text-ash" role="status">
          <LoaderCircleIcon aria-hidden="true" className="size-4 animate-spin" />
          {t("Saving…", "Guardando…")}
        </p>
      )}
      <GameModeSetup
        settings={settings}
        onChange={onChange}
        hybrid={!!state.hybrid}
        procs={procs}
        refreshing={refreshing}
        onRefresh={load}
        appMeta={state.apps}
        onStats={() => go("stats")}
      />
    </div>
  );
}

function App() {
  const [lang, setLang] = useState(readLang);
  const [route, setRoute] = useState("home");
  const [dir, setDir] = useState(1);
  const [error, setError] = useState(false);
  const [status, setStatus] = useState(null);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    document.documentElement.lang = lang;
    try {
      localStorage.setItem("zdge.lang", lang);
    } catch {}
  }, [lang]);

  // conexión y estado del motor: se comprueban siempre, no solo al abrir
  useEffect(() => {
    let alive = true;
    const poll = () =>
      invoke("gm_get_status")
        .then((s) => alive && (setStatus(s), setError(false)))
        .catch(() => alive && setError(true));
    poll();
    const id = setInterval(poll, 4000);
    return () => {
      alive = false;
      clearInterval(id);
    };
  }, [tick]);

  const current = useRef("home");
  const go = useCallback((id) => {
    const order = NAV.map((n) => n.id);
    setDir(order.indexOf(id) >= order.indexOf(current.current) ? 1 : -1);
    current.current = id;
    setRoute(id);
    document.getElementById("main")?.scrollTo({ top: 0 });
    document.getElementById("main")?.focus({ preventScroll: true });
  }, []);

  const value = useMemo(() => lang, [lang]);

  return (
    <Language.Provider value={value}>
      <Chrome
        route={route}
        dir={dir}
        go={go}
        lang={lang}
        setLang={setLang}
        error={error}
        status={status}
        onRetry={() => setTick((n) => n + 1)}
      />
    </Language.Provider>
  );
}

createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);