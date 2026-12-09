// Páginas auxiliares: recursos del PC ahora mismo e historial de cambios de ZDGE.
// Copyright (C) 2026 ZDGE contributors. GPL-3.0-only.
import { useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { useT, useLang, numberFmt, dateTimeFmt } from "./i18n.js";
import { Sparkline } from "./charts.jsx";
import {
  ActivityIcon,
  CpuIcon,
  GpuIcon,
  LoaderCircleIcon,
  MemoryStickIcon,
  ScrollTextIcon,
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
    <div className="px-10 py-10">
      <h1 className="display text-5xl">{t("Your PC now", "Tu PC ahora")}</h1>
      <p className="mt-4 max-w-2xl leading-relaxed text-ash">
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
            <li key={tile.label} className="surface rounded-3xl p-5">
              <p className="flex items-center gap-2 text-sm text-ash">
                <tile.icon aria-hidden="true" className="size-4" strokeWidth={1.75} />
                {tile.label}
              </p>
              <p className="wide mt-3 flex items-baseline gap-1">
                <span className="text-3xl font-semibold tabular-nums">{tile.value ?? "–"}</span>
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

export function HistoryPage() {
  const t = useT();
  const lang = useLang();
  const [rows, setRows] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    invoke("history_list")
      .then(setRows)
      .catch((e) => setError(String(e)));
  }, []);

  return (
    <div className="px-10 py-10">
      <h1 className="display text-5xl">{t("Change history", "Historial de cambios")}</h1>
      <p className="mt-4 max-w-2xl leading-relaxed text-ash">
        {t(
          "What ZDGE changed in Windows, in order. Session changes are restored when the game closes; install registration stays until you uninstall.",
          "Lo que ZDGE cambió en Windows, en orden. Los cambios de sesión se restauran al cerrar el juego; el registro de instalación se mantiene hasta que desinstales.",
        )}
      </p>
      {error && (
        <p className="mt-8 text-sm text-amber-300" role="alert">
          {error}
        </p>
      )}
      {rows && !rows.length && (
        <div className="surface mt-10 max-w-2xl rounded-3xl p-8">
          <ScrollTextIcon aria-hidden="true" className="size-8 text-ash" />
          <h2 className="wide mt-4 text-xl font-semibold">{t("Nothing recorded yet", "Todavía no hay nada registrado")}</h2>
          <p className="mt-2 text-sm leading-relaxed text-ash">
            {t(
              "Play a session with Game Mode on. When you close the game, the restored snapshot appears here.",
              "Juega una partida con Game Mode activado. Al cerrar el juego, la foto restaurada aparecerá aquí.",
            )}
          </p>
        </div>
      )}
      {!!rows?.length && (
        <ul className="surface mt-8 divide-y divide-white/5 rounded-3xl">
          {rows.map((r, i) => (
            <li key={i} className="flex items-start gap-4 px-6 py-4 text-sm">
              <span className="w-36 shrink-0 text-ash tabular-nums">{r.t ? dateTimeFmt(r.t, lang) : ""}</span>
              <span className="min-w-0 flex-1 leading-relaxed">{r.text ?? r.summary ?? JSON.stringify(r)}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}