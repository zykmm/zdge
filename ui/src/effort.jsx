// Lo que ZDGE hace, a la vista: el trabajo en directo durante la partida y la revisión del PC paso a paso.
import { useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { timeFmt, useL, useLang, useT } from "./i18n.js";
import {
  CircleCheckIcon,
  CircleExclamationPointIcon,
  CpuIcon,
  InfoIcon,
  LoaderCircleIcon,
  ScanSearchIcon,
  ShieldCheckIcon,
  SnowflakeIcon,
  TimerIcon,
  TriangleExclamationPointIcon,
  PauseIcon,
  ZapIcon,
} from "./icons.jsx";

export function useActivity() {
  const [a, setA] = useState(null);
  useEffect(() => {
    let alive = true;
    let id;
    const tick = () =>
      invoke("gm_activity")
        .then((r) => {
          if (!alive) return;
          setA(r);
          id = setTimeout(tick, r.active ? 1000 : 5000);
        })
        .catch(() => alive && (id = setTimeout(tick, 5000)));
    tick();
    return () => {
      alive = false;
      clearTimeout(id);
    };
  }, []);
  return a;
}

function Bar({ value, max, pulse }) {
  const pct = max ? Math.min(100, (value / max) * 100) : 0;
  return (
    <div className="gauge mt-4">
      <span className={pulse ? "pulse-dot" : ""} style={{ width: `${pulse && !pct ? 100 : pct}%` }} />
    </div>
  );
}

function Step({ icon: Icon, title, value, sub, children }) {
  return (
    <li className="min-w-0 px-6 first:pl-0 last:pr-0">
      <p className="flex items-center gap-2 text-sm text-ash">
        <Icon aria-hidden={true} className="size-4 shrink-0" strokeWidth={1.75} />
        {title}
      </p>
      <p className="num mt-3 text-3xl font-bold tracking-[-0.02em]">{value}</p>
      <p className="mt-1.5 min-h-5 truncate text-xs text-ash">{sub}</p>
      {children}
    </li>
  );
}

const TONE_ICON = { ok: CircleCheckIcon, done: ShieldCheckIcon, warn: TriangleExclamationPointIcon };

function Feed({ items }) {
  const lang = useLang();
  const L = useL();
  return (
    <ul className="mt-5 max-h-72 space-y-1 overflow-y-auto pr-1" aria-live="polite">
      {items.map((it, i) => {
        const Icon = TONE_ICON[it.tone] ?? CircleCheckIcon;
        return (
          <li
            key={`${it.t}-${it.kind}-${i}`}
            className={`feed-in flex items-center gap-3 rounded-xl px-3 py-2 text-sm ${i === 0 ? "bg-white/5" : ""}`}
          >
            <Icon
              aria-hidden={true}
              className={`size-4 shrink-0 ${it.tone === "warn" ? "text-amber-300" : "text-paper"}`}
              strokeWidth={2}
            />
            <span className="min-w-0 flex-1 truncate">{L(it.text)}</span>
            <span className="shrink-0 text-xs tabular-nums text-graphite">
              {timeFmt(it.t, lang)}
            </span>
          </li>
        );
      })}
    </ul>
  );
}

/** Panel "ZDGE está trabajando": barras de progreso y lista de lo que va haciendo. */
export function ActivityPanel({ activity: a }) {
  const t = useT();
  const L = useL();
  const [now, setNow] = useState(Date.now() / 1000);
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => clearInterval(id);
  }, []);
  if (!a || (!a.active && !a.items.length)) return null;
  const waiting = a.active && a.svc_done === 0 && a.svc_wait_until && a.svc_wait_until > now;
  const svcRunning = a.active && a.svc_total && a.svc_done < a.svc_total && !waiting;
  const minutes = a.since ? Math.max(0, Math.round((now - a.since) / 60)) : 0;
  return (
    <section className={`panel cut mt-6 p-8 ${a.active ? "panel-live" : ""}`}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="section-title flex items-center gap-3">
          {a.active ? (
            <span className="pulse-dot inline-flex size-2.5 rounded-full bg-volt" />
          ) : (
            <ShieldCheckIcon aria-hidden={true} className="size-5 text-volt" />
          )}
          {a.active
            ? t(`ZDGE is working for ${a.game}`, `ZDGE está trabajando para ${a.game}`)
            : t(
                `This is what ZDGE did in your last session${a.game ? ` (${a.game})` : ""}`,
                `Esto hizo ZDGE en tu última partida${a.game ? ` (${a.game})` : ""}`,
              )}
        </h2>
        {a.active && <span className="text-sm text-ash">{t(`${minutes} min of play`, `${minutes} min de partida`)}</span>}
      </div>

      <ul className="mt-6 grid grid-cols-3 divide-x divide-white/[0.07]">
        <Step
          icon={CpuIcon}
          title={t("Apps kept away from the game", "Apps apartadas del juego")}
          value={a.apps}
          sub={a.frozen ? t(`and ${a.frozen} paused`, `y ${a.frozen} en pausa`) : t("they move to the efficiency cores", "pasan a los núcleos de ahorro")}
        >
          <Bar value={a.apps} max={Math.max(a.apps, 1)} />
        </Step>
        <Step
          icon={PauseIcon}
          title={t("Services paused", "Servicios en pausa")}
          value={a.svc_total ? `${a.svc_stopped}` : a.svc_legacy ? t("Yes", "Sí") : "–"}
          sub={
            waiting
              ? t(
                  `They start in ${Math.ceil(a.svc_wait_until - now)} s (waiting for the anti-cheat)`,
                  `Empiezan en ${Math.ceil(a.svc_wait_until - now)} s (espera al anticheat)`,
                )
              : svcRunning
                ? t(
                    `Pausing ${L(a.svc_current) || "…"} (${a.svc_done}/${a.svc_total})`,
                    `Pausando ${L(a.svc_current) || "…"} (${a.svc_done}/${a.svc_total})`,
                  )
                : a.svc_total
                  ? t(`${a.svc_done} of ${a.svc_total} checked`, `${a.svc_done} revisados de ${a.svc_total}`)
                  : a.svc_legacy
                    ? t("They come back when you close the game", "Vuelven al cerrar el juego")
                    : a.active
                      ? t("None yet", "Aún ninguno")
                      : t("None in this session", "Ninguno en esta partida")
          }
        >
          <Bar value={a.svc_legacy ? 1 : a.svc_done} max={a.svc_legacy ? 1 : a.svc_total} pulse={waiting} />
        </Step>
        <Step
          icon={a.active ? TimerIcon : SnowflakeIcon}
          title={a.active ? t("Measuring your FPS", "Midiendo tus FPS") : t("When the game closes", "Al cerrar el juego")}
          value={a.active ? t("In progress", "En curso") : t("Restored", "Restaurado")}
          sub={
            a.active
              ? t("The result comes when you close the game", "El resultado sale al cerrar el juego")
              : t("Everything went back to how it was", "Todo volvió a como estaba")
          }
        >
          <Bar value={a.active ? 0 : 1} max={1} pulse={a.active} />
        </Step>
      </ul>

      {a.legacy ? (
        <p className="mt-5 flex items-center gap-2 text-sm text-ash">
          <InfoIcon aria-hidden={true} className="size-4 shrink-0" />
          {t(
            "The step-by-step list of what ZDGE does will appear when you restart Game Mode after this session.",
            "La lista paso a paso de lo que hace ZDGE aparecerá cuando reinicies Game Mode tras esta partida.",
          )}
        </p>
      ) : (
        <Feed items={a.items.slice(0, 40)} />
      )}
    </section>
  );
}

const SCAN_ICON = { ok: CircleCheckIcon, warn: CircleExclamationPointIcon, info: InfoIcon };
function scanLabel(key, t) {
  return (
    {
      apps: t("Counting background apps", "Contando apps en segundo plano"),
      cores: t("Looking at CPU cores", "Mirando los núcleos del procesador"),
      services: t("Checking Windows services", "Revisando servicios de Windows"),
      ram: t("Checking memory", "Comprobando la memoria"),
      clean: t("Checking temporary files", "Revisando temporales"),
      games: t("Reading your games", "Leyendo tus partidas"),
      service: t("Checking Game Mode", "Comprobando Game Mode"),
    }[key] ?? t("Preparing", "Preparando")
  );
}

/** "Revisar mi PC": comprobaciones reales, una detrás de otra, con barra de progreso. */
export function ScanCard({ go }) {
  const t = useT();
  const L = useL();
  const [s, setS] = useState(null);
  useEffect(() => {
    invoke("pc_scan_status").then((r) => r.steps.length && setS(r)).catch(() => {});
  }, []);
  useEffect(() => {
    if (!s?.running) return;
    const id = setTimeout(() => invoke("pc_scan_status").then(setS).catch(() => {}), 250);
    return () => clearTimeout(id);
  }, [s]);
  const start = () => invoke("pc_scan_start").then(setS).catch(() => {});
  const warns = s?.steps.filter((x) => x.tone === "warn").length ?? 0;
  const pct = s ? Math.round(((s.steps.length + (s.running ? 0.5 : 0)) / s.total) * 100) : 0;

  return (
    <section className="panel cut mt-6 p-8">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="wide flex items-center gap-3 text-xl font-semibold">
            <ScanSearchIcon aria-hidden={true} className="size-5" />
            {!s
              ? t("Check my PC", "Revisar mi PC")
              : s.running
                ? t("Checking your PC…", "Revisando tu PC…")
                : warns
                  ? t(
                      `${warns} ${warns === 1 ? "thing" : "things"} to improve`,
                      `${warns} cosa${warns > 1 ? "s" : ""} que mejorar`,
                    )
                  : t("Your PC is ready to play", "Tu PC está listo para jugar")}
          </h2>
          <p className="mt-1 text-sm text-ash">
            {!s
              ? t("Check in seconds what is slowing your games.", "Comprueba en unos segundos qué está frenando a tus juegos.")
              : s.running
                ? `${scanLabel(s.current, t)}…`
                : t("Check finished. You can run it again any time.", "Revisión terminada. Puedes repetirla cuando quieras.")}
          </p>
        </div>
        <button type="button" className="btn btn-solid" disabled={s?.running} onClick={start}>
          {s?.running ? (
            <LoaderCircleIcon aria-hidden={true} className="size-4 animate-spin" />
          ) : (
            <ScanSearchIcon aria-hidden={true} className="size-4" />
          )}
          {s?.running ? t(`${pct}%`, `${pct} %`) : s ? t("Check again", "Revisar otra vez") : t("Check now", "Revisar ahora")}
        </button>
      </div>
      {s && (
        <>
          <div className="mt-5 h-2 overflow-hidden rounded-full bg-white/10">
            <div className="h-full rounded-full bg-paper" style={{ width: `${pct}%`, transition: "width 400ms ease" }} />
          </div>
          <ul className="mt-5 grid grid-cols-2 gap-3">
            {s.steps.map((x) => {
              const Icon = SCAN_ICON[x.tone] ?? InfoIcon;
              return (
                <li key={x.key} className="feed-in flex gap-3 rounded-2xl bg-white/5 p-4">
                  <Icon
                    aria-hidden={true}
                    className={`mt-0.5 size-5 shrink-0 ${x.tone === "warn" ? "text-amber-300" : x.tone === "ok" ? "text-paper" : "text-ash"}`}
                    strokeWidth={2}
                  />
                  <span className="min-w-0">
                    <span className="block font-semibold">{L(x.title)}</span>
                    <span className="mt-1 block text-sm leading-relaxed text-ash">{L(x.text)}</span>
                    {x.action === "clean" && go && (
                      <button type="button" className="link-u mt-2 text-sm font-semibold text-paper" onClick={() => go("clean")}>
                        {t("Open Cleanup", "Abrir Limpieza")} →
                      </button>
                    )}
                  </span>
                </li>
              );
            })}
            {s.running && (
              <li className="flex items-center gap-3 rounded-2xl border border-white/10 p-4 text-sm text-ash">
                <LoaderCircleIcon aria-hidden={true} className="size-5 animate-spin" />
                {scanLabel(s.current, t)}…
              </li>
            )}
          </ul>
        </>
      )}
    </section>
  );
}
