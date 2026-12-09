// Entrada original de ZDGE. Copyright (C) 2026 ZDGE contributors. GPL-3.0-only.
// Cuatro tareas: Inicio, Estadísticas, Game Mode y Ayuda. Idioma visible siempre.
import React, { useCallback, useEffect, useMemo, useState } from "react";
import { createRoot } from "react-dom/client";
import { invoke } from "@tauri-apps/api/core";
import { HomePage } from "./home.jsx";
import { StatsPage } from "./stats.jsx";
import { GameModeSetup } from "./gamemode-setup.jsx";
import { HelpPage } from "./help.jsx";
import { CleanupPage, HistoryPage, ResourcesPage } from "./extras.jsx";
import { Language, useT } from "./i18n.js";
import {
  CircleQuestionMarkIcon,
  ChartLineIcon,
  Gamepad2Icon,
  LayoutDashboardIcon,
  LoaderCircleIcon,
  TriangleExclamationPointIcon,
} from "./icons.jsx";
import "./index.css";
import "./zdge.css";

const NAV = [
  { id: "home", Icon: LayoutDashboardIcon, en: "Overview", es: "Inicio" },
  { id: "stats", Icon: ChartLineIcon, en: "Sessions", es: "Sesiones" },
  { id: "game-mode", Icon: Gamepad2Icon, en: "Game Mode", es: "Game Mode" },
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

function Chrome({ route, go, lang, setLang, error, onRetry }) {
  const t = useT();
  return (
    <div className="relative flex h-full">
      <div className="app-bg" aria-hidden="true" />
      <aside className="glass-dark relative z-10 flex w-60 shrink-0 flex-col gap-1 p-4">
        <div className="flex items-center gap-2 px-3 py-4">
          <img src="/zdge.svg" alt="" className="size-8" width={32} height={32} />
          <div>
            <p className="wide text-lg font-semibold leading-none">ZDGE</p>
            <p className="mt-1 text-xs text-ash">{t("Measure first.", "Primero mide.")}</p>
          </div>
        </div>
        <nav aria-label={t("Main navigation", "Navegación principal")} className="flex flex-col gap-1">
          {NAV.map(({ id, Icon, en, es }) => (
            <button
              key={id}
              type="button"
              className="nav-item flex cursor-pointer items-center gap-3 rounded-2xl px-3 py-2.5 text-left text-sm font-semibold text-ash"
              aria-current={route === id ? "page" : undefined}
              onClick={() => go(id)}
            >
              <Icon aria-hidden="true" className="size-4" strokeWidth={1.75} />
              {t(en, es)}
            </button>
          ))}
        </nav>
        <div className="mt-auto px-3 pb-2 text-xs leading-relaxed text-graphite">
          <p>GPL-3.0-only</p>
          <a
            className="mt-1 inline-block text-ash underline decoration-transparent underline-offset-2 transition-colors hover:text-paper hover:decoration-paper"
            href="https://github.com/zykmm/zdge"
            target="_blank"
            rel="noreferrer"
          >
            GitHub
          </a>
        </div>
      </aside>

      <div className="relative z-10 flex min-w-0 flex-1 flex-col">
        <header className="glass flex items-center justify-between gap-4 px-8 py-3">
          <p className="text-sm text-ash" role="status">
            {error ? (
              <span className="flex items-center gap-2 text-amber-300">
                <TriangleExclamationPointIcon aria-hidden="true" className="size-4" />
                {t("Engine connection lost", "Sin conexión con el motor")}
              </span>
            ) : (
              t("Local engine connected", "Motor local conectado")
            )}
          </p>
          <label className="flex items-center gap-2 text-sm text-ash">
            {t("Language", "Idioma")}
            <select
              className="field rounded-full px-3 py-1.5 text-sm text-paper"
              value={lang}
              onChange={(e) => setLang(e.target.value)}
            >
              <option value="es">Español</option>
              <option value="en">English</option>
            </select>
          </label>
        </header>

        <main id="main" className="scroll-area flex-1" tabIndex={-1}>
          {error && (
            <div className="mx-10 mt-6 flex items-center justify-between gap-4 rounded-2xl border border-amber-300/30 bg-amber-300/[0.06] px-5 py-4">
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
          <div key={route} className="page-enter">
            {route === "home" && <HomePage state={{ gameMode: true, go }} />}
            {route === "stats" && <StatsPage state={{ gameMode: true, go }} />}
            {route === "game-mode" && <GameModeRoute go={go} />}
            {route === "resources" && <ResourcesPage />}
            {route === "history" && <HistoryPage />}
            {route === "clean" && <CleanupPage />}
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
    <div className="px-10 py-10">
      <h1 className="display text-5xl">{t("Game Mode", "Game Mode")}</h1>
      <p className="mt-4 max-w-2xl leading-relaxed text-ash">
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
  const [error, setError] = useState(false);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    document.documentElement.lang = lang;
    try {
      localStorage.setItem("zdge.lang", lang);
    } catch {}
  }, [lang]);

  useEffect(() => {
    let alive = true;
    invoke("app_version")
      .then(() => alive && setError(false))
      .catch(() => alive && setError(true));
    return () => {
      alive = false;
    };
  }, [tick]);

  const go = useCallback((id) => {
    setRoute(id);
    document.getElementById("main")?.scrollTo({ top: 0 });
    document.getElementById("main")?.focus({ preventScroll: true });
  }, []);

  const value = useMemo(() => lang, [lang]);

  return (
    <Language.Provider value={value}>
      <Chrome
        route={route}
        go={go}
        lang={lang}
        setLang={setLang}
        error={error}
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