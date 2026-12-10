// Inicio de ZDGE: lo principal (Game Mode) arriba y claro, la última partida y el PC en directo.
import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { Sparkline, fmtDateTime, fmtNum } from "./charts.jsx";
import { useLang, useT } from "./i18n.js";
import { fluidez, fluidezLabel, useGameIcons, useSessions } from "./stats.jsx";
import { AppIcon } from "./gamemode-setup.jsx";
import { GainsPanel } from "./gains.jsx";
import { ActivityPanel, ScanCard, useActivity } from "./effort.jsx";
import { Mark, Rotor } from "./logo.jsx";
import {
  ActivityIcon,
  ChartLineIcon,
  ChevronRightIcon,
  CpuIcon,
  Gamepad2Icon,
  GpuIcon,
  LoaderCircleIcon,
  MemoryStickIcon,
  PowerIcon,
  ScrollTextIcon,
  SlidersHorizontalIcon,
  SnowflakeIcon,
  TriangleExclamationPointIcon,
  WifiIcon,
  ArrowRightIcon,
  PauseIcon,
} from "./icons.jsx";

const HISTORY = 40;

function useLive() {
  const [hist, setHist] = useState([]);
  useEffect(() => {
    let alive = true;
    const tick = () =>
      invoke("system_stats")
        .then((s) => alive && setHist((h) => [...h.slice(-(HISTORY - 1)), s]))
        .catch(() => {});
    tick();
    const id = setInterval(tick, 2000);
    return () => {
      alive = false;
      clearInterval(id);
    };
  }, []);
  return hist;
}

function useGmStatus() {
  const [st, setSt] = useState(null);
  const refresh = () => invoke("gm_get_status").then(setSt).catch(() => {});
  useEffect(() => {
    refresh();
    const id = setInterval(refresh, 3000);
    return () => clearInterval(id);
  }, []);
  return [st, refresh];
}

function LiveTile({ icon: Icon, label, value, unit, values, max, hint, tone }) {
  return (
    <li className="flex min-w-0 flex-col p-5">
      <p className="flex items-center gap-2 text-sm text-ash">
        <Icon aria-hidden={true} className="size-4" strokeWidth={1.75} />
        {label}
      </p>
      <p className="mt-3 flex items-baseline gap-1">
        <span className="num text-3xl font-bold tracking-[-0.02em]">{value ?? "–"}</span>
        {value != null && <span className="text-sm text-ash">{unit}</span>}
      </p>
      <p className="mt-1 truncate text-xs text-ash">{hint}</p>
      <div className="mt-auto pt-4">
        <Sparkline values={values} max={max} tone={tone} height={36} />
      </div>
    </li>
  );
}

function Shortcut({ icon: Icon, title, lead, onClick }) {
  return (
    <li>
      <button
        type="button"
        onClick={onClick}
        className="lift surface flex h-full w-full cursor-pointer items-start gap-4 rounded-2xl p-6 text-left"
      >
        <span className="tile grid size-11 shrink-0 place-items-center rounded-xl">
          <Icon aria-hidden={true} className="size-5" strokeWidth={1.75} />
        </span>
        <span className="min-w-0 flex-1">
          <span className="wide block text-lg font-semibold">{title}</span>
          <span className="mt-1 block text-sm leading-relaxed text-ash">{lead}</span>
        </span>
        <ChevronRightIcon aria-hidden={true} className="size-5 shrink-0 text-ash" strokeWidth={1.75} />
      </button>
    </li>
  );
}

/** Una fila de lectura: dato a la izquierda, valor a la derecha. Tres seguidas se leen como un parte, no como fichas. */
function Readout({ label, value, unit, warn }) {
  return (
    <div className="flex items-baseline justify-between gap-4 border-t border-white/[0.07] py-3 first:border-t-0">
      <dt className="text-sm text-ash">{label}</dt>
      <dd className={`num flex items-baseline gap-1.5 ${warn ? "text-amber-300" : "text-paper"}`}>
        <span className="text-2xl font-bold tracking-[-0.01em]">{value ?? "–"}</span>
        <span className="w-8 text-xs text-ash">{unit}</span>
      </dd>
    </div>
  );
}

function Streaks() {
  return (
    <div className="speed" aria-hidden="true">
      {[12, 26, 41, 58, 73, 88].map((top, i) => (
        <i key={top} style={{ top: `${top}%`, animationDelay: `${i * 0.43}s` }} />
      ))}
    </div>
  );
}

/** El estado real del motor: sin registrar, apagado en el Administrador de tareas, arrancando, listo o jugando. */
let requestedAt = 0; // cuándo pidió el usuario activar el motor: hasta 40 s después se muestra «arrancando»

export function engineMode(st) {
  if (!st) return "loading";
  if (st.active) return "active";
  if (!st.installed) return "setup";
  if (!st.enabled) return "off";
  if (st.running) return "ready";
  return Date.now() - requestedAt < 40000 ? "starting" : "stopped";
}

export function HomePage({ state }) {
  const t = useT();
  const lang = useLang();
  const live = useLive();
  const [st, refresh] = useGmStatus();
  const { data: sessions } = useSessions();
  const activity = useActivity();
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState(null);
  const now = live[live.length - 1];
  const lastSession = sessions?.filter((s) => s.minutes >= 5).at(-1);
  const gameIcons = useGameIcons(lastSession ? [lastSession] : []);
  // solo el mismo juego: mezclar Valorant (400 FPS) con Fortnite (250) dibuja subidas y bajadas que no significan nada
  const trend = (sessions ?? []).filter((s) => s.minutes >= 5 && s.game === lastSession?.game).slice(-12);
  const mounted = useRef(true);
  useEffect(() => () => (mounted.current = false), []);
  const mode = engineMode(st);
  const pct = (s) => (s ? Math.round((s.mem_used / s.mem_total) * 100) : null);

  const run = async (cmd) => {
    setBusy(true);
    setNote(null);
    try {
      await invoke(cmd);
      if (cmd === "gm_install") requestedAt = Date.now();
      if (cmd === "gm_install") mounted.current && setNote(t("Accept the Windows prompt. Game Mode starts right after.", "Acepta el aviso de Windows. Game Mode arranca justo después."));
      setTimeout(refresh, 2500);
    } catch (e) {
      mounted.current && setNote(String(e));
    } finally {
      mounted.current && setBusy(false);
    }
  };

  const copy = {
    loading: [t("Connecting…", "Conectando…"), ""],
    setup: [
      t("Activate Game Mode", "Activa Game Mode"),
      t(
        "One Windows prompt and ZDGE stays on: every game you open gets the fast cores, background work steps aside, and everything is restored when you close it.",
        "Un aviso de Windows y ZDGE queda activo: cada juego que abras tendrá los núcleos rápidos, el trabajo de fondo se aparta y todo se restaura al cerrarlo.",
      ),
    ],
    off: [
      t("Game Mode is off", "Game Mode apagado"),
      t(
        "You turned it off in Task Manager. To turn it back on: Startup apps › ZDGE › Enable.",
        "Lo apagaste en el Administrador de tareas. Para encenderlo: Aplicaciones de arranque › ZDGE › Habilitar.",
      ),
    ],
    starting: [t("Starting engine", "Arrancando motor"), t("A few seconds and it is ready.", "Unos segundos y estará listo.")],
    stopped: [
      t("Engine stopped", "Motor parado"),
      t(
        "Game Mode is registered but its engine is not running right now. Start it again: one Windows prompt and it stays on.",
        "Game Mode está registrado pero su motor no está en marcha ahora mismo. Vuelve a arrancarlo: un aviso de Windows y queda activo.",
      ),
    ],
    ready: [
      t("Armed. Open a game.", "Listo. Abre un juego."),
      t(
        "ZDGE kicks in the moment a game starts and shows you every move here. Close the game and Windows is back to how it was.",
        "ZDGE entra en acción en cuanto arranca un juego y aquí verás cada paso. Cierra el juego y Windows vuelve a como estaba.",
      ),
    ],
    active: [
      <>
        {t("Boosting", "Optimizando")}
        {st?.game_name && <span className="hero-game">{st.game_name}</span>}
      </>,
      t(
        "Your game owns the fast cores. Everything else waits its turn until you close it.",
        "Tu juego tiene los núcleos rápidos. Todo lo demás espera su turno hasta que lo cierres.",
      ),
    ],
  }[mode];

  const badge = {
    loading: ["tag-dim", t("Connecting", "Conectando")],
    setup: ["tag-heat", t("Not active", "Sin activar")],
    off: ["tag-dim", t("Off", "Apagado")],
    starting: ["tag-dim", t("Starting", "Arrancando")],
    stopped: ["tag-heat", t("Stopped", "Parado")],
    ready: ["tag-volt", t("Armed", "Activo")],
    active: [
      "tag-volt",
      { m: t("In match", "En partida"), l: t("In the lobby", "En el lobby"), c: t("Loading", "Cargando"), f: t("Minimized", "Minimizado") }[
        st?.phase
      ] ?? t("Playing", "Jugando"),
    ],
  }[mode];

  const rotorMode = mode === "active" ? "active" : mode === "ready" ? "ready" : mode === "setup" || mode === "stopped" ? "warn" : "off";

  return (
    <div className="page">
      <section className={`panel cut relative overflow-hidden ${mode === "active" ? "panel-live" : ""}`}>
        {mode === "active" && <Streaks />}
        <div className="hero-grid relative">
          <div className="flex flex-col items-start gap-8 p-10 xl:flex-row xl:items-center xl:gap-12">
            <Rotor mode={rotorMode} className="size-40 2xl:size-48">
              {mode === "loading" || mode === "starting" ? (
                <LoaderCircleIcon aria-hidden={true} className="size-7 animate-spin text-ash" strokeWidth={1.75} />
              ) : (
                <Mark className="size-10 text-paper" live={mode === "active"} />
              )}
            </Rotor>
            <div className="hero-copy w-full min-w-0 flex-1">
              <span className={`tag ${badge[0]}`}>
                <span className={`size-1.5 rounded-full ${mode === "active" || mode === "ready" ? "bg-black" : "bg-current"} ${mode === "active" ? "pulse-dot" : ""}`} />
                {badge[1]}
              </span>
              <h1 className="hero-title display-x mt-5">
                <span className="slant">{copy[0]}</span>
              </h1>
              <p className="lead mt-4 max-w-[52ch]">{copy[1]}</p>

              {mode === "active" && (
                <ul className="mt-6 flex flex-wrap gap-2 text-sm">
                  <li className="tag tag-dim">
                    <CpuIcon aria-hidden={true} className="size-3.5" /> {t(`${st.processes} apps set aside`, `${st.processes} apps apartadas`)}
                  </li>
                  {st.frozen > 0 && (
                    <li className="tag tag-dim">
                      <SnowflakeIcon aria-hidden={true} className="size-3.5" /> {t(`${st.frozen} paused`, `${st.frozen} en pausa`)}
                    </li>
                  )}
                  {st.applied?.includes("services") && (
                    <li className="tag tag-dim">
                      <PauseIcon aria-hidden={true} className="size-3.5" /> {t("services paused", "servicios en pausa")}
                    </li>
                  )}
                </ul>
              )}

              <div className="mt-8 flex flex-wrap items-center gap-3">
                {(mode === "setup" || mode === "stopped") && (
                  <button type="button" disabled={busy} onClick={() => run("gm_install")} className="btn-boost px-7 py-3.5 text-base">
                    {mode === "stopped" ? t("Start Game Mode", "Arrancar Game Mode") : t("Activate Game Mode", "Activar Game Mode")}
                    {busy ? <LoaderCircleIcon aria-hidden={true} className="size-5 animate-spin" /> : <ArrowRightIcon aria-hidden={true} className="size-5" />}
                  </button>
                )}
                {mode === "off" && (
                  <button type="button" disabled={busy} onClick={() => run("gm_open_taskmgr")} className="btn btn-solid px-6 py-3 text-base">
                    <PowerIcon aria-hidden={true} className="size-5" />
                    {t("Open Task Manager", "Abrir Administrador de tareas")}
                  </button>
                )}
                <button type="button" onClick={() => state.go("game-mode")} className="btn btn-ghost px-5 py-3">
                  <SlidersHorizontalIcon aria-hidden={true} className="size-4" />
                  {t("Game Mode settings", "Ajustes de Game Mode")}
                </button>
              </div>
              {st?.running && st.outdated && mode === "active" && (
                <p className="mt-5 max-w-xl text-sm text-ash">
                  {t(
                    "ZDGE was updated. The new version takes effect as soon as you finish this match.",
                    "ZDGE se actualizó. Lo nuevo empezará a funcionar en cuanto termines esta partida.",
                  )}
                </p>
              )}
              {note && (
                <p className="mt-5 flex items-start gap-2 text-sm text-ash" role="status">
                  <TriangleExclamationPointIcon aria-hidden={true} className="mt-0.5 size-4 shrink-0" />
                  {note}
                </p>
              )}
            </div>
          </div>

          <div className="flex flex-col border-t border-white/[0.06] bg-white/[0.02] p-10 [@media(min-width:1081px)]:border-t-0 [@media(min-width:1081px)]:border-l">
            <h2 className="text-sm font-semibold text-ash">{t("Last session", "Última partida")}</h2>
            {lastSession ? (
              <>
                <div className="mt-4 flex items-center gap-3">
                  <AppIcon meta={gameIcons[lastSession.game]} className="size-10 shrink-0" />
                  <div className="min-w-0">
                    <p className="truncate text-xl font-bold leading-tight">{lastSession.game}</p>
                    <p className="num mt-1 text-xs text-ash">
                      {fmtDateTime(lastSession.t, lang)} · {Math.round(lastSession.minutes)} min
                    </p>
                  </div>
                </div>
                <p className="mt-6 text-sm text-ash">{t("Smoothness", "Fluidez")}</p>
                <p className="mt-1 flex items-baseline gap-2">
                  <span className="num text-4xl font-black tracking-[-0.02em] text-volt">{fluidez(lastSession)}</span>
                  <span className="text-sm text-ash">/ 100</span>
                  <span className="ml-2 text-sm font-semibold text-paper">{fluidezLabel(fluidez(lastSession), t).text}</span>
                </p>
                <dl className="mt-5">
                  <Readout label={t("Average FPS", "FPS medio")} value={lastSession.avg} unit="FPS" />
                  <Readout label={t("1% low", "1 % bajo")} value={lastSession.p1 || null} unit="FPS" />
                  <Readout
                    label={t("Stutters", "Tirones")}
                    value={fmtNum(lastSession.stutter, 1, lang)}
                    unit="/min"
                    warn={lastSession.stutter > 15}
                  />
                </dl>
                {trend.length > 1 && (
                  <div className="mt-5">
                    <p className="mb-2 text-xs text-ash">
                      {t(`Average FPS, last ${trend.length} sessions`, `FPS medio, últimas ${trend.length} partidas`)}
                    </p>
                    <Sparkline values={trend.map((s) => s.avg)} height={48} />
                  </div>
                )}
                <button type="button" onClick={() => state.go("stats")} className="btn btn-ghost mt-6 self-start">
                  <ChartLineIcon aria-hidden={true} className="size-4" />
                  {t("All sessions", "Todas las partidas")}
                </button>
              </>
            ) : (
              <p className="lead mt-3">
                {t(
                  "Play with Game Mode on and your FPS, stutters and smoothness show up here.",
                  "Juega con Game Mode activo y aquí verás tus FPS, tirones y fluidez.",
                )}
              </p>
            )}
          </div>
        </div>
      </section>

      <GainsPanel sessions={sessions} go={state.go} />
      <ActivityPanel activity={activity} />
      {!activity?.active && <ScanCard go={state.go} />}

      <div className="mt-12 flex items-end justify-between gap-6">
        <h2 className="section-title">{t("Your PC right now", "Tu PC ahora")}</h2>
        <button type="button" className="btn btn-ghost" onClick={() => state.go(`resources`)}>
          {t("More detail", "Más detalle")}
          <ChevronRightIcon aria-hidden={true} className="size-4" />
        </button>
      </div>
      <ul className="panel cut mt-4 grid grid-cols-5 divide-x divide-white/[0.06]">
        <LiveTile
          icon={CpuIcon}
          label={t("Processor", "Procesador")}
          value={now ? Math.round(now.cpu) : null}
          unit="%"
          max={100}
          values={live.map((s) => s.cpu)}
          hint={now?.cpu_name ?? t("Load across all cores", "Carga de todos los núcleos")}
        />
        <LiveTile
          icon={GpuIcon}
          label={t("Graphics", "Gráfica")}
          value={now?.gpu}
          unit="%"
          max={100}
          values={live.map((s) => s.gpu ?? 0)}
          hint={now?.gpu_name ?? t("No graphics data", "Sin datos de la gráfica")}
        />
        <LiveTile
          icon={MemoryStickIcon}
          label="RAM"
          value={pct(now)}
          unit="%"
          max={100}
          values={live.map(pct)}
          hint={
            now
              ? t(
                  `${(now.mem_used / 2 ** 30).toFixed(1)} of ${(now.mem_total / 2 ** 30).toFixed(1)} GB`,
                  `${(now.mem_used / 2 ** 30).toFixed(1)} de ${(now.mem_total / 2 ** 30).toFixed(1)} GB`,
                )
              : ""
          }
        />
        <LiveTile
          icon={WifiIcon}
          label="Ping"
          value={now?.ping}
          unit="ms"
          values={live.map((s) => s.ping ?? 0)}
          hint={now ? t(`to ${now.ping_host}`, `a ${now.ping_host}`) : ""}
        />
        <LiveTile
          icon={ActivityIcon}
          label={t("GPU temp.", "Temp. gráfica")}
          value={now?.gpu_temp}
          unit="°C"
          max={100}
          tone={now?.gpu_temp >= 80 ? "amber" : "paper"}
          values={live.map((s) => s.gpu_temp ?? 0)}
          hint={now?.gpu_temp >= 80 ? t("Hot", "Caliente") : t("Normal", "Normal")}
        />
      </ul>

      <p className="mt-8 flex items-center gap-2 text-xs text-ash">
        <Gamepad2Icon aria-hidden={true} className="size-4" />
        {t(
          "ZDGE never touches games with anti-cheat: it only sets everything else aside.",
          "ZDGE nunca toca juegos con anticheat: solo aparta lo demás.",
        )}
      </p>
    </div>
  );
}
