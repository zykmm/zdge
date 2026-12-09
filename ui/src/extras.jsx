// Páginas auxiliares: recursos del PC ahora mismo e historial de cambios de ZDGE.
// Copyright (C) 2026 ZDGE contributors. GPL-3.0-only.
import { useCallback, useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { useL, useT, useLang, numberFmt, dateTimeFmt } from "./i18n.js";
import { Sparkline, fmtNum } from "./charts.jsx";
import { PageHead } from "./page.jsx";
import { fmtBytes } from "./apps.jsx";
import {
  ActivityIcon,
  BrushIcon,
  CircleCheckIcon,
  CpuIcon,
  GpuIcon,
  LoaderCircleIcon,
  MemoryStickIcon,
  ScrollTextIcon,
  ShieldCheckIcon,
  TriangleExclamationPointIcon,
  WifiIcon,
} from "./icons.jsx";

export function ResourcesPage() {
  const t = useT();
  const lang = useLang();
  const [live, setLive] = useState([]);
  useEffect(() => {
    let alive = true;
    const tick = () =>
      invoke("system_stats")
        .then((s) => alive && setLive((h) => [...h.slice(-40), s]))
        .catch(() => {});
    tick();
    const id = setInterval(tick, 2000);
    return () => {
      alive = false;
      clearInterval(id);
    };
  }, []);
  const now = live.at(-1);
  const pct = (s) => (s ? Math.round((s.mem_used / s.mem_total) * 100) : null);

  return (
    <div className="page">
      <h1 className="display-x text-5xl">
        <span className="slant">{t("Monitor", "Monitor")}</span>
      </h1>
      <p className="lead mt-4">
        {t(
          "Live load from this machine. ZDGE reads these numbers while it isolates background work.",
          "Carga en directo de esta máquina. ZDGE lee estos datos mientras aparta el trabajo de fondo.",
        )}
      </p>
      {!now ? (
        <p className="mt-10 flex items-center gap-2 text-ash" role="status">
          <LoaderCircleIcon aria-hidden="true" className="size-4 animate-spin" />
          {t("Reading sensors…", "Leyendo sensores…")}
        </p>
      ) : (
        <ul className="mt-8 grid grid-cols-2 gap-4 lg:grid-cols-3">
          {[
            {
              icon: CpuIcon,
              label: t("Processor", "Procesador"),
              value: Math.round(now.cpu),
              unit: "%",
              values: live.map((s) => s.cpu),
              hint: now.cpu_name ?? t("All cores", "Todos los núcleos"),
            },
            {
              icon: GpuIcon,
              label: t("Graphics", "Gráfica"),
              value: now.gpu,
              unit: "%",
              values: live.map((s) => s.gpu ?? 0),
              hint: now.gpu_name ?? t("No GPU data", "Sin datos de la gráfica"),
            },
            {
              icon: MemoryStickIcon,
              label: "RAM",
              value: pct(now),
              unit: "%",
              values: live.map(pct),
              hint: `${numberFmt(now.mem_used / 2 ** 30, lang, 1)} / ${numberFmt(now.mem_total / 2 ** 30, lang, 1)} GB`,
            },
            {
              icon: WifiIcon,
              label: t("Ping", "Ping"),
              value: now.ping,
              unit: "ms",
              values: live.map((s) => s.ping ?? 0),
              hint: now.ping_host ? `→ ${now.ping_host}` : "",
            },
            {
              icon: ActivityIcon,
              label: t("GPU temp", "Temp. gráfica"),
              value: now.gpu_temp,
              unit: "°C",
              values: live.map((s) => s.gpu_temp ?? 0),
              hint: now.gpu_temp >= 80 ? t("Hot", "Caliente") : t("Normal", "Normal"),
            },
          ].map((tile) => (
            <li key={tile.label} className="panel cut cut-sm flex flex-col p-5">
              <p className="flex items-center gap-2 text-sm text-ash">
                <tile.icon aria-hidden="true" className="size-4" strokeWidth={1.75} />
                {tile.label}
              </p>
              <p className="wide mt-3 flex items-baseline gap-1">
                <span className="display-x text-4xl tabular-nums">{tile.value ?? "–"}</span>
                <span className="text-sm text-ash">{tile.unit}</span>
              </p>
              <p className="mt-1 truncate text-xs text-ash">{tile.hint}</p>
              <div className="mt-auto pt-4">
                <Sparkline values={tile.values} height={40} />
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

const HISTORY_ICON = { done: ShieldCheckIcon, warn: TriangleExclamationPointIcon };

export function HistoryPage() {
  const t = useT();
  const L = useL();
  const lang = useLang();
  const [rows, setRows] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    invoke("history_list")
      .then(setRows)
      .catch((e) => setError(String(e)));
  }, []);

  return (
    <div className="page">
      <h1 className="display-x text-5xl">
        <span className="slant">{t("History", "Historial")}</span>
      </h1>
      <p className="lead mt-4">
        {t(
          "Every move ZDGE made in your last sessions, newest first. Each change is undone when the game closes: the green shield marks the restore.",
          "Cada paso que dio ZDGE en tus últimas partidas, lo más reciente primero. Cada cambio se deshace al cerrar el juego: el escudo marca la restauración.",
        )}
      </p>
      {error && (
        <p className="mt-8 text-sm text-amber-300" role="alert">
          {error}
        </p>
      )}
      {!rows && !error && (
        <p className="mt-10 flex items-center gap-2 text-ash" role="status">
          <LoaderCircleIcon aria-hidden="true" className="size-4 animate-spin" />
          {t("Loading…", "Cargando…")}
        </p>
      )}
      {rows && !rows.length && (
        <div className="panel cut mt-10 max-w-2xl p-8">
          <ScrollTextIcon aria-hidden="true" className="size-8 text-ash" />
          <h2 className="wide mt-4 text-xl font-semibold">{t("Nothing recorded yet", "Todavía no hay nada registrado")}</h2>
          <p className="mt-2 text-sm leading-relaxed text-ash">
            {t(
              "Play a session with Game Mode on. What ZDGE does, and its restore, will show up here.",
              "Juega una partida con Game Mode activo. Aquí aparecerá lo que hizo ZDGE y su restauración.",
            )}
          </p>
        </div>
      )}
      {!!rows?.length && (
        <ul className="panel cut mt-8 divide-y divide-white/5">
          {rows.map((r, i) => {
            const Icon = HISTORY_ICON[r.tone] ?? CircleCheckIcon;
            return (
              <li key={`${r.t}-${i}`} className="flex items-center gap-4 px-6 py-3 text-sm">
                <Icon
                  aria-hidden="true"
                  className={`size-4 shrink-0 ${r.tone === "done" ? "text-volt" : r.tone === "warn" ? "text-amber-300" : "text-ash"}`}
                />
                <span className={`min-w-0 flex-1 leading-relaxed ${r.tone === "done" ? "font-semibold" : ""}`}>{L(r.text)}</span>
                <span className="shrink-0 text-xs text-graphite tabular-nums">{dateTimeFmt(r.t, lang)}</span>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

const GROUP_NOTE = {
  browsers: (t) => t("Browser cache", "Caché del navegador"),
  apps: (t) => t("App cache", "Caché de app"),
};

export function CleanupPage() {
  const t = useT();
  const L = useL();
  const lang = useLang();
  const [data, setData] = useState(null);
  const [picked, setPicked] = useState(new Set());
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [done, setDone] = useState(null);

  const load = useCallback(() => {
    setError(null);
    setData(null);
    invoke("cleanup_preview")
      .then((r) => {
        setData(r);
        setPicked(new Set((r?.items ?? []).filter((i) => i.default).map((i) => i.id)));
      })
      .catch((e) => setError(String(e)));
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const items = data?.items ?? [];
  const chosen = items.filter((i) => picked.has(i.id));
  const total = chosen.reduce((s, i) => s + (i.bytes || 0), 0);
  const toggle = (id) =>
    setPicked((p) => {
      const n = new Set(p);
      n.has(id) ? n.delete(id) : n.add(id);
      return n;
    });

  const run = async () => {
    setConfirm(false);
    setBusy(true);
    setDone(null);
    try {
      setDone(await invoke("cleanup_apply", { ids: [...picked] }));
      load();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="page">
      <PageHead
        title={t("Cleanup", "Limpieza")}
        lead={t(
          `Temporary files, crash dumps, browser and app caches, Windows Update leftovers and more: things Windows and your apps rebuild on their own. Only files older than ${data?.min_age_hours ?? 24} hours. Shader caches and Prefetch stay on purpose: deleting them causes stutter in your next sessions.`,
          `Temporales, volcados de error, cachés de navegadores y apps, restos de Windows Update y más: cosas que Windows y tus apps reconstruyen solos. Solo archivos de más de ${data?.min_age_hours ?? 24} horas. Las cachés de shaders y Prefetch se quedan a propósito: borrarlas provoca tirones en tus próximas partidas.`,
        )}
      />
      {error && (
        <p className="mt-6 text-sm text-amber-300" role="alert">
          {error}
        </p>
      )}
      {done && (
        <p className="panel cut cut-sm mt-6 flex items-center gap-3 px-5 py-4 text-sm" role="status">
          <CircleCheckIcon aria-hidden="true" className="size-5 text-volt" />
          <span>
            {t(`Freed ${fmtBytes(done.bytes ?? 0, lang)} in ${fmtNum(done.files ?? 0, 0, lang)} files.`, `Liberados ${fmtBytes(done.bytes ?? 0, lang)} en ${fmtNum(done.files ?? 0, 0, lang)} archivos.`)}
            {done.errors ? ` ${t(`${fmtNum(done.errors, 0, lang)} were in use or need administrator rights and stayed.`, `${fmtNum(done.errors, 0, lang)} estaban en uso o necesitan permisos de administrador y se quedaron.`)}` : ""}
          </span>
        </p>
      )}
      {!data && !error && (
        <p className="mt-10 flex items-center gap-2 text-ash" role="status">
          <LoaderCircleIcon aria-hidden="true" className="size-4 animate-spin" />
          {t("Scanning caches, this can take up to a minute…", "Revisando cachés, puede tardar hasta un minuto…")}
        </p>
      )}
      {data && !items.length && (
        <div className="panel cut mt-10 max-w-2xl p-8">
          <CircleCheckIcon aria-hidden="true" className="size-8 text-volt" />
          <h2 className="wide mt-4 text-xl font-semibold">{t("Already clean", "Ya está limpio")}</h2>
          <p className="mt-2 text-sm leading-relaxed text-ash">
            {t("Nothing old enough to remove right now.", "Ahora mismo no hay nada con antigüedad suficiente para borrar.")}
          </p>
        </div>
      )}
      {!!items.length && (
        <>
          <ul className="panel cut stagger mt-10 divide-y divide-white/[0.06]">
            {items.map((it) => (
              <li key={it.id}>
                <label className="flex cursor-pointer items-center gap-4 px-6 py-4 text-sm hover:bg-white/[0.03]">
                  <input
                    type="checkbox"
                    className="check"
                    checked={picked.has(it.id)}
                    onChange={() => toggle(it.id)}
                  />
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center gap-2 font-semibold">
                      {L(it.title)}
                      {it.recycle && <span className="tag tag-dim">{t("to Recycle Bin", "a la papelera")}</span>}
                      {it.id === "recycle_bin" && <span className="tag tag-heat">{t("permanent", "definitivo")}</span>}
                    </span>
                    <span className="mt-1 block truncate text-xs text-ash">{it.path || GROUP_NOTE[it.group]?.(t)}</span>
                  </span>
                  <span className="num w-28 shrink-0 text-right font-bold">{fmtBytes(it.bytes || 0, lang)}</span>
                  <span className="w-28 shrink-0 text-right text-xs text-ash tabular-nums">
                    {fmtNum(it.files || 0, 0, lang)} {t("files", "archivos")}
                  </span>
                </label>
              </li>
            ))}
          </ul>
          <div className="mt-8 flex flex-wrap items-center gap-4">
            {!confirm ? (
              <button type="button" className="btn-boost px-7 py-3.5" disabled={busy || !chosen.length} onClick={() => setConfirm(true)}>
                {busy ? <LoaderCircleIcon aria-hidden="true" className="size-5 animate-spin" /> : <BrushIcon aria-hidden="true" className="size-5" />}
                {busy ? t("Cleaning…", "Limpiando…") : t(`Clean ${fmtBytes(total, lang)}`, `Limpiar ${fmtBytes(total, lang)}`)}
              </button>
            ) : (
              <div className="panel cut cut-sm flex flex-wrap items-center gap-4 px-5 py-3" role="alertdialog" aria-label={t("Confirm cleanup", "Confirmar limpieza")}>
                <span className="text-sm">
                  {t(
                    `Delete ${fmtNum(chosen.filter((i) => !i.recycle).reduce((s, i) => s + i.files, 0), 0, lang)} files for good?${chosen.some((i) => i.recycle) ? " Old installers go to the Recycle Bin." : ""}`,
                    `¿Borrar ${fmtNum(chosen.filter((i) => !i.recycle).reduce((s, i) => s + i.files, 0), 0, lang)} archivos para siempre?${chosen.some((i) => i.recycle) ? " Los instaladores viejos van a la papelera." : ""}`,
                  )}
                </span>
                <button type="button" className="btn-boost px-5 py-2" onClick={run}>
                  {t("Delete", "Borrar")}
                </button>
                <button type="button" className="btn btn-ghost px-4 py-2" onClick={() => setConfirm(false)}>
                  {t("Cancel", "Cancelar")}
                </button>
              </div>
            )}
            <button type="button" className="btn btn-ghost px-4 py-2 text-sm" onClick={load} disabled={busy}>
              {t("Scan again", "Revisar otra vez")}
            </button>
          </div>
        </>
      )}
    </div>
  );
}
