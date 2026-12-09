// Inicio de ZDGE: lo principal (Game Mode) arriba y claro, la última partida y el PC en directo.
import { useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { Sparkline, fmtDateTime, fmtNum } from "./charts.jsx";
import { useLang, useT } from "./i18n.js";
import { fluidez, fluidezLabel, useGameIcons, useSessions } from "./stats.jsx";
import { AppIcon } from "./gamemode-setup.jsx";
import { ActivityPanel, ScanCard, useActivity } from "./effort.jsx";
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
  ZapIcon,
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
    <li className="surface flex flex-col rounded-3xl p-5">
      <p className="flex items-center gap-2 text-sm text-ash">
        <Icon aria-hidden={true} className="size-4" strokeWidth={1.75} />
        {label}
      </p>
      <p className="mt-3 flex items-baseline gap-1">
        <span className="wide text-3xl font-semibold tabular-nums">{value ?? "–"}</span>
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
        className="lift surface flex h-full w-full cursor-pointer items-start gap-4 rounded-3xl p-6 text-left"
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

function Stat({ label, value, unit, warn }) {
  return (
    <div>
      <p className="text-xs text-graphite">{label}</p>
      <p className={`mt-1 flex items-baseline gap-1 ${warn ? "text-amber-700" : ""}`}>
        <span className="wide text-3xl font-semibold tabular-nums">{value}</span>
        <span className="text-xs text-graphite">{unit}</span>
      </p>
    </div>
  );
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
  const on = !!state.gameMode;
  const now = live[live.length - 1];
  const lastSession = sessions?.filter((s) => s.minutes >= 5).at(-1);
  const gameIcons = useGameIcons(lastSession ? [lastSession] : []);
  // solo el mismo juego: mezclar Valorant (400 FPS) con Fortnite (250) dibuja subidas y bajadas que no significan nada
  const trend = (sessions ?? []).filter((s) => s.minutes >= 5 && s.game === lastSession?.game).slice(-12);
  const mounted = useRef(true);
  useEffect(() => () => (mounted.current = false), []);

  // Siempre activo: no hay botón de apagar. Se desactiva en Administrador de tareas › Aplicaciones de arranque.
  const openTaskmgr = async () => {
    setBusy(true);
    try {
      await invoke("gm_open_taskmgr");
    } catch (e) {
      mounted.current && setNote(String(e));
    } finally {
      mounted.current && setBusy(false);
    }
  };

  const active = st?.active;
  const headline = active
    ? t(`Optimizing ${st.game_name ?? st.game}`, `Optimizando ${st.game_name ?? st.game}`)
    : on
      ? t("Ready. Open a game.", "Listo. Abre un juego.")
      : t("Game Mode is off.", "Game Mode está desactivado.");
  const lead = active
    ? t(
        "Your game gets all the power. When you close it, everything goes back to how it was.",
        "Tu juego tiene toda la potencia. Al cerrarlo, todo vuelve a como estaba.",
      )
    : on
      ? t(
          "Open any game and ZDGE gets to work on its own. You will see everything it does here.",
          "Abre cualquier juego y ZDGE se pone a trabajar solo. Aquí verás todo lo que hace.",
        )
      : t(
          "You turned it off in Task Manager. To turn it back on: Startup apps › ZDGE › Enable.",
          "Lo desactivaste en el Administrador de tareas. Para volver a activarlo: Aplicaciones de arranque › ZDGE › Habilitar.",
        );

  const pct = (s) => (s ? Math.round((s.mem_used / s.mem_total) * 100) : null);

  return (
    <div className="px-10 py-10">
      <section className={`overflow-hidden rounded-3xl ${on ? "surface-light on-paper text-ink" : "surface"}`}>
        <div className="hero-grid">
          <div className="p-10">
            <p
              className={`inline-flex items-center gap-2 rounded-full px-3 py-1 text-xs font-semibold ${
                on ? "bg-ink text-paper" : "bg-white/10 text-ash"
              }`}
            >
              <span className={`size-2 rounded-full ${active ? "animate-pulse bg-emerald-400" : on ? "bg-paper" : "bg-graphite"}`} />
              {active
                ? {
                    m: t("In match", "En partida"),
                    l: t("In the lobby", "En el lobby"),
                    c: t("Loading", "Cargando"),
                    f: t("Game minimized", "Juego minimizado"),
                  }[st.phase] ?? t("Playing", "Jugando")
                : on
                  ? t("Game Mode on", "Game Mode activado")
                  : t("Game Mode off", "Game Mode desactivado")}
            </p>
            <h1 className="display mt-6 text-5xl">{headline}</h1>
            <p className={`mt-4 max-w-xl leading-relaxed ${on ? "text-graphite" : "text-ash"}`}>{lead}</p>

            {active && (
              <ul className="mt-6 flex flex-wrap gap-2 text-sm">
                <li className="flex items-center gap-2 rounded-full bg-ink px-3 py-1.5 text-paper">
                  <CpuIcon aria-hidden={true} className="size-4" /> {t(`${st.processes} apps set aside`, `${st.processes} apps apartadas`)}
                </li>
                {st.frozen > 0 && (
                  <li className="flex items-center gap-2 rounded-full bg-ink px-3 py-1.5 text-paper">
                    <SnowflakeIcon aria-hidden={true} className="size-4" /> {t(`${st.frozen} paused`, `${st.frozen} en pausa`)}
                  </li>
                )}
                {st.applied?.includes("services") && (
                  <li className="flex items-center gap-2 rounded-full bg-ink px-3 py-1.5 text-paper">
                    <ZapIcon aria-hidden={true} className="size-4" /> {t("services paused", "servicios en pausa")}
                  </li>
                )}
              </ul>
            )}

            <div className="mt-8 flex flex-wrap items-center gap-3">
              {!on && (
                <button type="button" disabled={busy} onClick={openTaskmgr} className="btn btn-solid px-6 py-3 text-base">
                  {busy ? (
                    <LoaderCircleIcon aria-hidden={true} className="size-5 animate-spin" />
                  ) : (
                    <PowerIcon aria-hidden={true} className="size-5" />
                  )}
                  {t("Open Task Manager", "Abrir Administrador de tareas")}
                </button>
              )}
              <button
                type="button"
                onClick={() => state.go(`game-mode`)}
                className={`btn ${on ? "bg-ink px-6 py-3 text-base text-paper" : "btn-ghost"}`}
              >
                <SlidersHorizontalIcon aria-hidden={true} className="size-4" />
                {t("Game Mode settings", "Ajustes de Game Mode")}
              </button>
            </div>
            {on && st && !st.running && (
              <p className="mt-5 flex items-center gap-2 text-sm text-graphite">
                <LoaderCircleIcon aria-hidden={true} className="size-4 shrink-0 animate-spin" />
                {t("Starting Game Mode…", "Arrancando Game Mode…")}
              </p>
            )}
            {on && st?.running && st.outdated && active && (
              <p className="mt-5 max-w-xl text-sm text-graphite">
                {t(
                  "ZDGE was updated. The new version takes effect as soon as you finish this match.",
                  "ZDGE se actualizó. Lo nuevo empezará a funcionar en cuanto termines esta partida.",
                )}
              </p>
            )}
            {note && <p className={`mt-5 text-sm ${on ? "text-graphite" : "text-ash"}`}>{note}</p>}
          </div>

          <div className={`flex flex-col p-10 ${on ? "bg-black/5" : "bg-white/[0.03]"}`}>
            <p className={`text-sm font-semibold ${on ? "text-graphite" : "text-ash"}`}>{t("Your last session", "Tu última partida")}</p>
            {lastSession ? (
              <>
                <p className="wide mt-2 flex items-center gap-3 text-2xl font-semibold">
                  <AppIcon meta={gameIcons[lastSession.game]} className="size-9" />
                  {lastSession.game}
                </p>
                <p className="mt-1 text-sm font-semibold">
                  {t("Smoothness", "Fluidez")} {fluidez(lastSession)}/100 · {fluidezLabel(fluidez(lastSession), t).text}
                </p>
                <p className={`text-xs ${on ? "text-graphite" : "text-ash"}`}>
                  {fmtDateTime(lastSession.t, lang)} · {Math.round(lastSession.minutes)} min
                </p>
                <div className="mt-6 flex flex-wrap gap-x-8 gap-y-4">
                  <Stat label={t("Average FPS", "FPS medio")} value={lastSession.avg} unit="FPS" />
                  <Stat label={t("At its worst", "En lo peor")} value={lastSession.p1} unit="FPS" />
                  <Stat
                    label={t("Stutters", "Tirones")}
                    value={fmtNum(lastSession.stutter, 1, lang)}
                    unit="/min"
                    warn={lastSession.stutter > 15}
                  />
                </div>
                <div className="mt-6">
                  <p className={`mb-2 text-xs ${on ? "text-graphite" : "text-ash"}`}>
                    {t(`FPS in your recent ${lastSession.game} sessions`, `FPS en tus últimas partidas de ${lastSession.game}`)}
                  </p>
                  <div className={on ? "rounded-xl bg-ink p-3" : ""}>
                    <Sparkline values={trend.map((s) => s.avg)} height={56} />
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => state.go(`stats`)}
                  className={`btn mt-auto self-start ${on ? "mt-6 text-ink hover:bg-black/5" : "btn-ghost mt-6"}`}
                >
                  <ChartLineIcon aria-hidden={true} className="size-4" />
                  {t("See all stats", "Ver todas las estadísticas")}
                </button>
              </>
            ) : (
              <p className={`mt-3 text-sm leading-relaxed ${on ? "text-graphite" : "text-ash"}`}>
                {t(
                  "Play with Game Mode on and you will see how it went here.",
                  "Cuando juegues con Game Mode activado, aquí verás cómo te fue.",
                )}
              </p>
            )}
          </div>
        </div>
      </section>

      <ActivityPanel activity={activity} />
      {!activity?.active && <ScanCard />}

      <div className="mt-10 flex items-end justify-between">
        <h2 className="wide text-2xl font-semibold">{t("Your PC right now", "Tu PC ahora")}</h2>
        <button type="button" className="btn btn-ghost" onClick={() => state.go(`resources`)}>
          {t("More detail", "Más detalle")}
          <ChevronRightIcon aria-hidden={true} className="size-4" />
        </button>
      </div>
      <ul className="mt-4 grid grid-cols-5 gap-4">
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

      <h2 className="wide mt-10 text-2xl font-semibold">{t("What else is here", "Qué más hay")}</h2>
      <ul className="mt-4 grid grid-cols-3 gap-4">
        <Shortcut
          icon={ChartLineIcon}
          title={t("Stats", "Estadísticas")}
          lead={t("How your games run, session by session.", "Cómo van tus juegos, partida a partida.")}
          onClick={() => state.go(`stats`)}
        />
        <Shortcut
          icon={ActivityIcon}
          title={t("Resources", "Recursos")}
          lead={t("Which apps are using your PC right now.", "Qué apps están usando tu PC ahora mismo.")}
          onClick={() => state.go(`resources`)}
        />
        <Shortcut
          icon={ScrollTextIcon}
          title={t("Change history", "Historial de cambios")}
          lead={t("What ZDGE changed in Windows, so you can undo it.", "Lo que ZDGE cambió en Windows, para deshacerlo.")}
          onClick={() => state.go(`history`)}
        />
        <Shortcut
          icon={SnowflakeIcon}
          title={t("Cleanup", "Limpieza")}
          lead={t("Temp files and dumps Windows can recreate.", "Temporales y volcados que Windows puede regenerar.")}
          onClick={() => state.go(`clean`)}
        />
      </ul>
      <p className="mt-10 flex items-center gap-2 text-xs text-graphite">
        <Gamepad2Icon aria-hidden={true} className="size-4" />
        {t(
          "ZDGE never touches games with anti-cheat: it only sets everything else aside.",
          "ZDGE nunca toca juegos con anticheat: solo aparta lo demás.",
        )}
      </p>
    </div>
  );
}
