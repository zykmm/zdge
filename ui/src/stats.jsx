// Pantalla Estadísticas de ZDGE: cómo van tus juegos, explicado sin jerga.
import { useEffect, useMemo, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { BarChart, Legend, LineChart, Sparkline, fmtDate, fmtDateTime, fmtNum, niceDomain } from "./charts.jsx";
import { timeFmt, useLang, useT } from "./i18n.js";
import { ArrowDownIcon, ArrowUpIcon, ChartLineIcon, Gamepad2Icon, InfoIcon, LoaderCircleIcon, TimerIcon } from "./icons.jsx";
import { AppIcon } from "./gamemode-setup.jsx";

/** Media ponderada por minutos jugados: una partida de 3 h cuenta más que una de 8 min. */
const wavg = (rows, f) => {
  const m = rows.reduce((s, r) => s + r.minutes, 0);
  return m ? rows.reduce((s, r) => s + f(r) * r.minutes, 0) / m : 0;
};
const TREND_MIN = 4; // con menos partidas, "mejor/peor que antes" es casualidad
const STUTTER_OK = 15; // tirones/min a partir de los que se nota
const MIN_MINUTES = 5; // partidas más cortas son ruido (cargas, pruebas)

/** Fluidez 0-100: lo cerca que están los peores momentos del FPS medio (60 %) y lo pocos tirones que hay (40 %). */
export function fluidez(s) {
  const ratio = s.avg ? s.p1 / s.avg : 0;
  return Math.round(100 * (0.6 * Math.min(1, ratio / 0.7) + 0.4 * Math.max(0, 1 - s.stutter / 60)));
}

export function fluidezLabel(v, t = (_en, es) => es) {
  if (v >= 80) return { text: t("Very smooth", "Muy fluido"), tone: "paper" };
  if (v >= 60) return { text: t("Smooth", "Fluido"), tone: "paper" };
  if (v >= 40) return { text: t("A few stutters", "Con algún tirón"), tone: "amber" };
  return { text: t("Many stutters", "Con muchos tirones"), tone: "amber" };
}

/** Icono original de cada juego (por nombre bonito: "Fortnite" -> {title, icon}). */
export function useGameIcons(sessions) {
  const [map, setMap] = useState({});
  const key = [...new Set((sessions ?? []).map((s) => s.exe).filter(Boolean))].sort().join("|");
  useEffect(() => {
    if (!key) return;
    const exes = key.split("|");
    invoke("gm_app_meta", { apps: exes.map((name) => ({ name })) })
      .then((r) => {
        const m = {};
        for (const s of sessions ?? []) if (s.exe && r?.[s.exe.toLowerCase()]) m[s.game] = r[s.exe.toLowerCase()];
        setMap(m);
      })
      .catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  return map;
}

export function useSessions() {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    invoke("zdge_stats")
      .then(setData)
      .catch((e) => setError(String(e)));
  }, []);
  return { data, error };
}

/** Compara tus partidas recientes con las anteriores. points: la diferencia en puntos (fluidez) en vez de en %. */
function Trend({ rows, f, higherIsBetter = true, points = false }) {
  const t = useT();
  const need = TREND_MIN - rows.length;
  if (rows.length < TREND_MIN)
    return (
      <span className="text-xs text-ash">
        {t(
          `Play ${need} more ${need === 1 ? "session" : "sessions"} to compare`,
          `Juega ${need} partida${need === 1 ? "" : "s"} más para comparar`,
        )}
      </span>
    );
  const half = Math.floor(rows.length / 2);
  const before = wavg(rows.slice(0, half), f);
  const now = wavg(rows.slice(half), f);
  if (!before) return null;
  const diff = now - before;
  const pct = Math.round((diff / before) * 100);
  const size = points ? Math.round(Math.abs(diff)) : Math.abs(pct);
  if (size < (points ? 2 : 3)) return <span className="text-xs text-ash">{t("Same as before", "Igual que antes")}</span>;
  const good = higherIsBetter ? diff > 0 : diff < 0;
  const Icon = diff > 0 ? ArrowUpIcon : ArrowDownIcon;
  const how = !points && size >= 50;
  const verdict = good
    ? how
      ? t("Much better than before", "Mucho mejor que antes")
      : t("Better than before", "Mejor que antes")
    : how
      ? t("Much worse than before", "Mucho peor que antes")
      : t("Worse than before", "Peor que antes");
  return (
    <span className={`inline-flex items-center gap-1 text-xs font-semibold ${good ? "text-paper" : "text-amber-300"}`}>
      <Icon aria-hidden={true} className="size-3" strokeWidth={2.5} />
      {verdict}
      <span className="font-normal text-ash">
        (
        {points
          ? t(`${diff > 0 ? "+" : "−"}${size} points`, `${diff > 0 ? "+" : "−"}${size} puntos`)
          : t(`${size}%`, `${size} %`)}
        )
      </span>
    </span>
  );
}

function Kpi({ label, value, unit, hint, trend }) {
  return (
    <li className="surface rounded-2xl p-6">
      <p className="text-sm text-ash">{label}</p>
      <p className="mt-3 flex items-baseline gap-2">
        <span className="wide text-4xl font-semibold tabular-nums">{value}</span>
        {unit && <span className="text-sm text-ash">{unit}</span>}
      </p>
      <div className="mt-2 min-h-5">{trend}</div>
      {hint && <p className="mt-1 text-xs leading-relaxed text-ash">{hint}</p>}
    </li>
  );
}

function Card({ id, title, lead, aside, children, className = "" }) {
  return (
    <section id={id} className={`surface scroll-mt-6 rounded-2xl p-7 ${className}`}>
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h2 className="wide text-xl font-semibold">{title}</h2>
          {lead && <p className="mt-1 max-w-2xl text-sm leading-relaxed text-ash">{lead}</p>}
        </div>
        {aside}
      </div>
      <div className="mt-6">{children}</div>
    </section>
  );
}

function FluidezBadge({ value, big }) {
  const t = useT();
  const l = fluidezLabel(value, t);
  return (
    <span
      className={`inline-flex items-center gap-2 rounded-full font-semibold ${big ? "px-3 py-1.5 text-sm" : "px-2 py-1 text-xs"} ${
        l.tone === "amber" ? "bg-amber-300 text-ink" : "bg-paper text-ink"
      }`}
    >
      <span className="tabular-nums">{value}</span>
      <span className="font-normal">{l.text}</span>
    </span>
  );
}

const mmss = (s) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;

/** Una partida segundo a segundo: lo que la media de la partida esconde (bajones, cargas, momentos de tirones). */
function phaseLabel(ph, t) {
  return {
    m: t("Match", "Partida"),
    l: t("Lobby and menus", "Lobby y menús"),
    c: t("Loading screen", "Pantalla de carga"),
    f: t("Game minimized", "Juego minimizado"),
  }[ph];
}

const pct = (sorted, q) => sorted[Math.min(sorted.length - 1, Math.max(0, Math.floor(q * sorted.length)))];

function SessionTimeline({ session }) {
  const t = useT();
  const lang = useLang();
  const [data, setData] = useState(null);
  const csv = session?.csv;
  useEffect(() => {
    setData(null);
    if (!csv) return;
    let live = true;
    invoke("zdge_timeline", { csv })
      .then((d) => live && setData(d))
      .catch(() => live && setData({ points: [] }));
    return () => {
      live = false;
    };
  }, [csv]);
  const pts = data?.points ?? [];
  const step = data?.step ?? 1;
  const inMatch = (p) => (p.ph ?? "m") === "m";
  const play = pts.filter(inMatch);
  const fpsSorted = play.map((p) => p.fps).sort((a, b) => a - b);
  const med = pct(fpsSorted, 0.5) ?? 0;
  // la escala sale SOLO de la partida (sin el 0,5 % más extremo): los 1.000 FPS de un menú o una carga no aplastan
  // la línea de la partida; quedan en gris, pegados al borde de arriba
  const domain = useMemo(() => {
    if (play.length < 2) return null;
    const lows = play.map((p) => p.low).sort((a, b) => a - b);
    return niceDomain([pct(lows, 0.01), pct(fpsSorted, 0.995)]);
  }, [data]);
  const bands = [];
  for (let i = 0; i < pts.length; i++) {
    if (inMatch(pts[i])) continue;
    const last = bands.at(-1);
    if (last && last.to === i - 1 && last.ph === pts[i].ph) last.to = i;
    else bands.push({ from: i, to: i, ph: pts[i].ph, label: phaseLabel(pts[i].ph, t) });
  }
  const mins = (ph) => Math.round(((data?.phases?.[ph] ?? 0) / 60) * 10) / 10;
  // bajón: en plena partida, un momento que iba bien pero tuvo un segundo muy lento
  const dips = play.filter((p) => p.fps >= med * 0.5 && p.low < med * 0.75).length;
  const spikes = pts.filter((p) => !inMatch(p) && domain && p.fps > domain.hi);
  const spikeMax = Math.max(0, ...spikes.map((p) => p.fps));
  const fromLog = data?.source === "log";
  return (
    <Card
      id="timeline"
      className="mt-6"
      title={t("Your session, second by second", "Tu partida, segundo a segundo")}
      lead={
        session
          ? t(
              `${session.game} · ${fmtDateTime(session.t, lang)} · ${Math.round(session.minutes)} min. The white line is your FPS while playing; the dashed line is the slowest second in each stretch. The gray areas are the lobby, menus, loading screens or the game minimized: they show up, but they do not count. Click another session in the list below to see it.`,
              `${session.game} · ${fmtDateTime(session.t)} · ${Math.round(session.minutes)} min. La línea blanca son tus FPS jugando; la discontinua, el segundo más lento de cada momento. Las zonas grises son el lobby, los menús, las cargas o el juego minimizado: se ven, pero no cuentan. Toca otra partida en la lista de abajo para verla.`,
            )
          : ""
      }
      aside={
        <Legend
          series={[
            { key: "fps", name: t("FPS in match", "FPS en partida"), tone: "paper" },
            { key: "low", name: t("Slowest second", "Segundo más lento"), tone: "ash", dashed: true },
            { key: "out", name: t("Outside the match", "Fuera de partida"), tone: "dim" },
          ]}
        />
      }
    >
      {!csv ? (
        <p className="text-sm text-ash">
          {t("This session has no frame-by-frame measurement.", "Esta partida no tiene medición fotograma a fotograma.")}
        </p>
      ) : !data ? (
        <p className="flex h-[300px] items-center justify-center gap-2 text-sm text-ash">
          <LoaderCircleIcon aria-hidden={true} className="size-4 animate-spin" />{" "}
          {t("Analyzing the session frame by frame…", "Analizando la partida fotograma a fotograma…")}
        </p>
      ) : pts.length < 2 ? (
        <p className="text-sm text-ash">{t("Not enough data from this session.", "No hay datos suficientes de esta partida.")}</p>
      ) : (
        <>
          <LineChart
            height={300}
            unit="FPS"
            domain={domain}
            bands={bands}
            lang={lang}
            points={pts.map((p) => ({
              label: `${Math.round(p.s / 60)} min`,
              sub: `${t(`Minute ${mmss(p.s)}`, `Minuto ${mmss(p.s)}`)} · ${phaseLabel(p.ph ?? "m", t)}`,
              values: inMatch(p) ? { fps: p.fps, low: p.low, out: null } : { fps: null, low: null, out: p.fps },
            }))}
            series={[
              { key: "out", name: t("Outside the match", "Fuera de partida"), tone: "dim", thin: true },
              { key: "fps", name: "FPS", tone: "paper", area: true },
              { key: "low", name: t("Slowest second", "Segundo más lento"), tone: "ash", dashed: true },
            ]}
          />
          <ul className="mt-4 space-y-1 text-sm text-ash">
            <li>
              {fromLog ? (
                <>
                  <span className="font-semibold text-paper">
                    {t(
                      `${data.matches} ${data.matches === 1 ? "match" : "matches"} · ${fmtNum(mins("m"), 1, lang)} min playing`,
                      `${data.matches} partida${data.matches === 1 ? "" : "s"} · ${fmtNum(mins("m"), 1, lang)} min jugando`,
                    )}
                  </span>
                  {t(", according to the game itself", ", según el propio juego")}
                  {mins("l") > 0 &&
                    t(
                      ` · ${fmtNum(mins("l"), 1, lang)} min in lobby and menus`,
                      ` · ${fmtNum(mins("l"), 1, lang)} min en lobby y menús`,
                    )}
                  {mins("c") > 0 && t(` · ${fmtNum(mins("c"), 1, lang)} min loading`, ` · ${fmtNum(mins("c"), 1, lang)} min de cargas`)}
                  {mins("f") > 0 &&
                    t(` · ${fmtNum(mins("f"), 1, lang)} min minimized`, ` · ${fmtNum(mins("f"), 1, lang)} min minimizado`)}
                  {t(". Your stats count only play time.", ". Tus estadísticas cuentan solo el tiempo de partida.")}
                </>
              ) : (
                <>
                  <span className="font-semibold text-paper">
                    {t(`${fmtNum(mins("m"), 1, lang)} min playing`, `${fmtNum(mins("m"), 1, lang)} min jugando`)}
                  </span>
                  {mins("l") > 0 &&
                    t(
                      ` · ${fmtNum(mins("l"), 1, lang)} min in menus or loading`,
                      ` · ${fmtNum(mins("l"), 1, lang)} min de menús o cargas`,
                    )}
                  {mins("f") > 0 &&
                    t(` · ${fmtNum(mins("f"), 1, lang)} min minimized`, ` · ${fmtNum(mins("f"), 1, lang)} min minimizado`)}
                  {t(
                    ". This game does not log when the match starts: ZDGE infers it from the FPS (menus run much faster).",
                    ". Este juego no apunta cuándo empieza la partida: ZDGE lo deduce por los FPS (los menús van mucho más rápido).",
                  )}
                </>
              )}
            </li>
            {spikes.length > 0 && (
              <li>
                {t(
                  `Peaks of up to ${fmtNum(spikeMax, 0, lang)} FPS come from ${[...new Set(spikes.map((p) => phaseLabel(p.ph, t).toLowerCase()))].join(t(" and ", " y "))}: they stay gray and pinned to the top so they do not flatten your session line.`,
                  `Los picos de hasta ${fmtNum(spikeMax, 0, lang)} FPS son de ${[...new Set(spikes.map((p) => phaseLabel(p.ph, t).toLowerCase()))].join(" y ")}: quedan en gris arriba del todo para que no aplasten la línea de tu partida.`,
                )}
              </li>
            )}
            {data.cap && (
              <li>
                <span className="font-semibold text-paper">
                  {t(`Capped at ${data.cap} FPS`, `Limitado a ${data.cap} FPS`)}
                </span>
                {t(
                  " in the game settings: that is why the chart ceiling is a flat line.",
                  " en los ajustes del juego: por eso el techo de la gráfica es una línea recta.",
                )}
              </li>
            )}
            <li>
              {dips === 0
                ? t("No hard drops while you played: it was steady.", "Sin bajones fuertes mientras jugabas: fue estable.")
                : t(
                    `${dips} ${dips === 1 ? "moment" : "moments"} with a hard drop while you played. Hover over the chart to see the exact minute.`,
                    `${dips} momento${dips === 1 ? "" : "s"} con un bajón fuerte mientras jugabas. Pasa el ratón por la gráfica para ver el minuto exacto.`,
                  )}
            </li>
          </ul>
        </>
      )}
    </Card>
  );
}

/** Si la última partida fue claramente peor, qué cambió respecto a las anteriores (con datos, no suposiciones). */
function useTimelineCap(csv) {
  const [cap, setCap] = useState(undefined); // undefined: cargando · null: sin límite
  useEffect(() => {
    setCap(undefined);
    if (!csv) return setCap(null);
    let live = true;
    invoke("zdge_timeline", { csv })
      .then((d) => live && setCap(d?.cap ?? null))
      .catch(() => live && setCap(null));
    return () => {
      live = false;
    };
  }, [csv]);
  return cap;
}

function WhyWorse({ rows }) {
  const t = useT();
  const last = rows.at(-1);
  const prev = rows.slice(0, -1);
  const cap = useTimelineCap(last?.csv);
  if (rows.length < 3) return null;
  const before = wavg(prev, (r) => r.avg);
  if (!before || last.avg >= before * 0.88) return null;
  const reasons = [];
  // el límite explica la caída si antes jugabas claramente por encima de él
  if (cap && before > cap * 1.1)
    reasons.push({
      title: t(`${last.game} is capped at ${cap} FPS`, `${last.game} está limitado a ${cap} FPS`),
      text: t(
        `In this session the game did not go past ${cap} FPS because a frame limit is set. You used to reach about ${Math.round(before)}. ${
          last.limit_now === cap ? "It is still set right now. " : ""
        }ZDGE does not touch that setting: the game, another app or you changed it. Turn it off in ${
          /fortnite/i.test(last.exe) ? "Fortnite › Settings › Video › Frame Rate Limit › Unlimited" : "the game's video settings"
        }.`,
        `En esta partida el juego no pasó de ${cap} FPS porque tiene puesto un límite de fotogramas. Antes llegabas a unos ${Math.round(before)}. ${
          last.limit_now === cap ? "Sigue puesto ahora mismo. " : ""
        }ZDGE no toca ese ajuste: lo cambió el juego, otra app o se cambió a mano. Quítalo en ${
          /fortnite/i.test(last.exe) ? "Fortnite › Ajustes › Vídeo › Límite de fotogramas › Ilimitado" : "los ajustes de vídeo del juego"
        }.`,
      ),
    });
  const seen = new Set(prev.flatMap((r) => (r.hogs ?? []).map((h) => h.exe.toLowerCase())));
  for (const h of last.hogs ?? []) {
    if (seen.has(h.exe.toLowerCase())) continue;
    reasons.push({
      title: t(
        `${h.name} used ${h.pct}% of one core while you played`,
        `${h.name} usó el ${h.pct} % de un núcleo mientras jugabas`,
      ),
      text: t(
        `It did not show up in your earlier sessions and took CPU away from your game, which causes stutters. ${
          h.gone
            ? "It is no longer installed on your PC: this will not happen again."
            : h.paused_now
              ? "From now on ZDGE pauses it as soon as it starts using the CPU during play and puts it back when you finish."
              : "Close it before you play or add it to \"Apps paused while you play\"."
        }`,
        `No aparecía en tus partidas anteriores y le quitó procesador a tu juego, lo que provoca tirones. ${
          h.gone
            ? "Ya no está instalado en tu PC: no volverá a pasar."
            : h.paused_now
              ? "Desde ahora ZDGE lo pausa en cuanto empiece a gastar durante la partida y lo deja como estaba al terminar."
              : "Ciérralo antes de jugar o añádelo a «Apps en pausa mientras juegas»."
        }`,
      ),
    });
  }
  const prevBuild = [...prev].reverse().find((r) => r.build)?.build;
  if (last.build && prevBuild && last.build !== prevBuild)
    reasons.push({
      title: t(
        `${last.game} updated right before this session`,
        `${last.game} se actualizó justo antes de esta partida`,
      ),
      text: t(
        "A new game version can raise or lower FPS on its own. The next sessions will tell whether it is the game or your PC.",
        "Una versión nueva del juego puede subir o bajar los FPS por sí sola. Las próximas partidas dirán si es el juego o tu PC.",
      ),
    });
  const prevDriver = [...prev].reverse().find((r) => r.driver)?.driver;
  if (last.driver && prevDriver && last.driver !== prevDriver)
    reasons.push({
      title: t("The graphics driver changed", "Cambió el driver de la tarjeta gráfica"),
      text: t(`Now: ${last.driver}.`, `Ahora: ${last.driver}.`),
    });
  if (!cap && last.cpu_pct >= 90 && last.cpu_fps) // con límite, la espera del limitador cuenta como CPU: no vale
    reasons.push({
      title: t("The limit was the processor, not the graphics card", "El límite fue el procesador, no la gráfica"),
      text: t(
        `The graphics card had power to spare, but the processor only managed about ${last.cpu_fps} FPS. Everything that uses the CPU while you play shows up in your FPS.`,
        `La tarjeta gráfica iba sobrada, pero el procesador solo daba para unos ${last.cpu_fps} FPS. Todo lo que gaste CPU mientras juegas se nota en tus FPS.`,
      ),
    });
  if (!reasons.length)
    reasons.push({
      title: t("There is no clear change on your PC", "No hay ningún cambio claro en tu PC"),
      text: t(
        "It may be another map, game mode or a match with more players. Play a couple more to confirm.",
        "Puede ser otro mapa, modo de juego o una partida con más jugadores. Juega un par más para confirmarlo.",
      ),
    });
  const pct = Math.round((1 - last.avg / before) * 100);
  return (
    <Card
      className="mt-6 !bg-amber-300/[0.06]"
      title={t("Why your last session was worse", "Por qué tu última partida fue peor")}
      lead={t(
        `${last.avg} FPS on average versus ${Math.round(before)} in your earlier ${last.game} sessions (${pct}% less). Here is what changed:`,
        `${last.avg} FPS de media frente a ${Math.round(before)} en tus partidas anteriores de ${last.game} (${pct} % menos). Esto es lo que cambió:`,
      )}
    >
      <ul className="space-y-3">
        {reasons.map((r) => (
          <li key={r.title} className="rounded-2xl bg-white/5 px-5 py-4">
            <p className="font-semibold">{r.title}</p>
            <p className="mt-1 text-sm leading-relaxed text-ash">{r.text}</p>
          </li>
        ))}
      </ul>
    </Card>
  );
}

function GameCard({ name, rows, selected, onClick, meta }) {
  const t = useT();
  const lang = useLang();
  const f = Math.round(wavg(rows, fluidez));
  return (
    <li>
      <button
        type="button"
        onClick={onClick}
        aria-pressed={selected}
        className={`lift surface flex h-full w-full cursor-pointer flex-col rounded-2xl p-6 text-left ${
          selected ? "ring-2 ring-white/60" : ""
        }`}
      >
        <span className="flex w-full items-center justify-between gap-3">
          <span className="flex min-w-0 items-center gap-3">
            <AppIcon meta={meta} className="size-10" />
            <span className="wide truncate text-lg font-semibold">{name}</span>
          </span>
          <FluidezBadge value={f} />
        </span>
        <span className="mt-4 flex items-baseline gap-2">
          <span className="wide text-4xl font-semibold tabular-nums">{Math.round(wavg(rows, (s) => s.avg))}</span>
          <span className="text-sm text-ash">{t("Average FPS", "FPS de media")}</span>
        </span>
        <span className="mt-1 text-sm text-ash">
          {t(
            `${Math.round(wavg(rows, (s) => s.p1))} FPS in the worst moments`,
            `${Math.round(wavg(rows, (s) => s.p1))} FPS en los peores momentos`,
          )}
        </span>
        <span className="mt-4 block w-full">
          <Sparkline values={rows.slice(-15).map((s) => s.avg)} height={44} />
        </span>
        <span className="mt-3 flex w-full items-center justify-between gap-3 text-xs text-ash">
          <span>
            {t(
              `${rows.length} ${rows.length === 1 ? "session" : "sessions"} · ${fmtNum(rows.reduce((s, x) => s + x.minutes, 0) / 60, 1, lang)} h`,
              `${rows.length} partida${rows.length === 1 ? "" : "s"} · ${fmtNum(rows.reduce((s, x) => s + x.minutes, 0) / 60, 1, lang)} h`,
            )}
          </span>
          {rows.length >= TREND_MIN && <Trend rows={rows} f={fluidez} points />}
        </span>
      </button>
    </li>
  );
}

export function StatsPage({ state }) {
  const t = useT();
  const lang = useLang();
  const { data, error } = useSessions();
  const valid = useMemo(() => (data ?? []).filter((s) => s.minutes >= MIN_MINUTES), [data]);
  const icons = useGameIcons(valid);
  const games = useMemo(() => {
    const m = new Map();
    for (const s of valid) m.set(s.game, (m.get(s.game) ?? 0) + s.minutes);
    return [...m.entries()].sort((a, b) => b[1] - a[1]).map(([g]) => g);
  }, [valid]);
  const [game, setGame] = useState(null);
  const sel = game ?? valid.at(-1)?.game ?? "all"; // se abre en el juego de tu última partida
  const rows = useMemo(() => valid.filter((s) => sel === "all" || s.game === sel), [valid, sel]);
  const [pick, setPick] = useState(null); // partida elegida para verla segundo a segundo
  useEffect(() => setPick(null), [sel]);

  if (error) {
    return (
      <div className="page">
      <h1 className="display-x text-5xl"><span className="slant">{t("Sessions", "Sesiones")}</span></h1>
        <p className="mt-6 text-red-300">{t(`Could not read your sessions: ${error}`, `No se pudieron leer las partidas: ${error}`)}</p>
      </div>
    );
  }
  if (!data) {
    return (
      <div className="grid flex-1 place-items-center">
        <LoaderCircleIcon aria-label={t("Loading", "Cargando")} className="size-6 animate-spin text-ash" />
      </div>
    );
  }
  if (!valid.length) {
    return (
      <div className="page">
      <h1 className="display-x text-5xl"><span className="slant">{t("Sessions", "Sesiones")}</span></h1>
        <div className="surface mt-10 max-w-2xl rounded-2xl p-8">
          <ChartLineIcon aria-hidden={true} className="size-8 text-ash" />
          <h2 className="wide mt-4 text-xl font-semibold">{t("No measured sessions yet", "Aún no hay partidas medidas")}</h2>
          <p className="mt-2 text-sm leading-relaxed text-ash">
            {t(
              "Turn on Game Mode and play for at least 5 minutes. When you close the game you will see how it went here.",
              "Activa Game Mode y juega al menos 5 minutos. Al cerrar el juego verás aquí cómo te fue.",
            )}
          </p>
          <button type="button" className="btn btn-solid mt-6" onClick={() => state.go(`game-mode`)}>
            <Gamepad2Icon aria-hidden={true} className="size-4" />
            {t("Go to Game Mode", "Ir a Game Mode")}
          </button>
        </div>
      </div>
    );
  }

  const last = rows.slice(-30);
  const hours = rows.reduce((s, r) => s + r.minutes, 0) / 60;
  const flu = Math.round(wavg(rows, fluidez));
  // varias partidas el mismo día: la fecha sola no las distingue
  const perDay = new Map();
  for (const s of last) perDay.set(fmtDate(s.t, lang), (perDay.get(fmtDate(s.t, lang)) ?? 0) + 1);
  const label = (s) =>
    perDay.get(fmtDate(s.t, lang)) > 1
      ? `${fmtDate(s.t, lang)} ${timeFmt(s.t, lang, { hour: "2-digit", minute: "2-digit" })}`
      : fmtDate(s.t, lang);
  const culprits = new Map();
  for (const s of rows) for (const c of s.culprits) culprits.set(c, (culprits.get(c) ?? 0) + 1);
  const cpuRows = rows.filter((s) => s.cpu_pct != null);
  const one = sel !== "all";
  const shown = rows.find((s) => s.t === pick) ?? rows.at(-1);

  return (
    <div className="page">
      <h1 className="display-x text-5xl"><span className="slant">{t("Sessions", "Sesiones")}</span></h1>
      <p className="lead mt-4">
        {t("How your games run, session by session.", "Cómo van tus juegos, partida a partida.")}{" "}
        {t("The", "La")}{" "}
        <span className="font-semibold text-paper">{t("smoothness", "fluidez")}</span>{" "}
        {t(
          "(0 to 100) sums up how it feels: not just how many FPS, but whether there are drops and stutters.",
          "(0 a 100) resume lo suave que se siente: no solo cuántos FPS, sino si hay bajones y tirones.",
        )}
      </p>

      <ul className="mt-8 grid grid-cols-3 gap-4">
        {games.map((g) => (
          <GameCard
            key={g}
            name={g}
            rows={valid.filter((s) => s.game === g)}
            selected={sel === g}
            onClick={() => setGame(g)}
            meta={icons[g]}
          />
        ))}
      </ul>

      <div className="mt-10 flex flex-wrap items-center justify-between gap-4">
        <h2 className="wide text-2xl font-semibold">{one ? sel : t("All games", "Todos los juegos")}</h2>
        <div className="flex flex-wrap gap-2" role="tablist" aria-label={t("Game", "Juego")}>
          {[...games, "all"].map((g) => (
            <button
              key={g}
              type="button"
              role="tab"
              aria-selected={sel === g}
              onClick={() => setGame(g)}
              className={`rounded-full px-4 py-2 text-sm font-semibold transition-colors ${
                sel === g ? "bg-paper text-ink" : "bg-white/5 text-ash hover:bg-white/10 hover:text-paper"
              }`}
            >
              {g === "all" ? t("All", "Todos") : g}
            </button>
          ))}
        </div>
      </div>

      <ul className="mt-6 grid grid-cols-4 gap-4">
        <Kpi
          label={t("Smoothness", "Fluidez")}
          value={flu}
          unit="/ 100"
          hint={fluidezLabel(flu, t).text}
          trend={<Trend rows={rows} f={fluidez} points />}
        />
        <Kpi
          label={t("Average FPS", "FPS de media")}
          value={Math.round(wavg(rows, (r) => r.avg))}
          unit="FPS"
          trend={<Trend rows={rows} f={(r) => r.avg} />}
        />
        <Kpi
          label={t("FPS in the worst moments", "FPS en los peores momentos")}
          value={Math.round(wavg(rows, (r) => r.p1))}
          unit="FPS"
          hint={t("The closer to the average, the smoother.", "Cuanto más cerca de la media, más suave.")}
          trend={<Trend rows={rows} f={(r) => r.p1} />}
        />
        <Kpi
          label={t("Stutters per minute", "Tirones por minuto")}
          value={fmtNum(wavg(rows, (r) => r.stutter), 1, lang)}
          hint={t(
            `Lower is better · ${rows.length} ${rows.length === 1 ? "session" : "sessions"}, ${fmtNum(hours, hours >= 10 ? 0 : 1, lang)} h`,
            `Menos es mejor · ${rows.length} partida${rows.length === 1 ? "" : "s"}, ${fmtNum(hours, hours >= 10 ? 0 : 1, lang)} h`,
          )}
          trend={<Trend rows={rows} f={(r) => r.stutter} higherIsBetter={false} />}
        />
      </ul>

      {one && <WhyWorse rows={rows} />}

      <SessionTimeline session={shown} />

      {one ? (
        <Card
          className="mt-6"
          title={t("FPS in each session", "FPS en cada partida")}
          lead={t(
            "On top, your average FPS. Below, the worst moments. When the two lines are close together, the game runs smooth.",
            "Arriba, tus FPS de media. Abajo, los peores momentos. Si las dos líneas están cerca, el juego va suave.",
          )}
          aside={
            <Legend
              series={[
                { key: "avg", name: t("Average", "Media"), tone: "paper" },
                { key: "p1", name: t("Worst moments", "Peores momentos"), tone: "ash", dashed: true },
              ]}
            />
          }
        >
          <LineChart
            unit="FPS"
            lang={lang}
            points={last.map((s) => ({
              label: label(s),
              sub: `${fmtDateTime(s.t, lang)} · ${t("smoothness", "fluidez")} ${fluidez(s)}`,
              values: { avg: s.avg, p1: s.p1 },
            }))}
            series={[
              { key: "avg", name: t("Average", "Media"), tone: "paper", area: true },
              { key: "p1", name: t("Worst moments", "Peores momentos"), tone: "ash", dashed: true },
            ]}
          />
        </Card>
      ) : (
        <Card
          className="mt-6"
          title={t("Smoothness in each session", "Fluidez en cada partida")}
          lead={t(
            "Useful for comparing different games: 100 is perfectly smooth.",
            "Sirve para comparar juegos distintos: 100 es perfectamente suave.",
          )}
        >
          <BarChart
            unit="/ 100"
            threshold={60}
            lang={lang}
            data={last.map((s) => ({
              label: label(s),
              sub: `${s.game} · ${fmtDateTime(s.t, lang)}`,
              value: fluidez(s),
              tone: fluidez(s) < 60 ? "amber" : "paper",
            }))}
          />
        </Card>
      )}

      <div className="mt-6 grid grid-cols-2 gap-6">
        <Card
          title={t("Stutters per minute", "Tirones por minuto")}
          lead={t(
            `In amber, sessions with more than ${STUTTER_OK} per minute: that is where you feel them.`,
            `En ámbar, las partidas con más de ${STUTTER_OK} por minuto: ahí ya se notan.`,
          )}
        >
          <BarChart
            unit={t("stutters/min", "tirones/min")}
            threshold={STUTTER_OK}
            digits={0}
            lang={lang}
            data={last.map((s) => ({
              label: label(s),
              sub: `${s.game} · ${fmtDateTime(s.t, lang)}`,
              value: s.stutter,
              tone: s.stutter > STUTTER_OK ? "amber" : "paper",
            }))}
          />
        </Card>
        <Card
          title={t("What causes stutters", "Qué causa los tirones")}
          lead={t(
            "What ZDGE caught using the CPU right when the game hitched.",
            "Lo que ZDGE pilló usando la CPU justo cuando el juego se trabó.",
          )}
        >
          {culprits.size ? (
            <ul className="space-y-3">
              {[...culprits.entries()]
                .sort((a, b) => b[1] - a[1])
                .slice(0, 6)
                .map(([n, c]) => (
                  <li key={n} className="flex items-center justify-between gap-4 rounded-2xl bg-white/5 px-4 py-3 text-sm">
                    <span className="font-semibold">{n}</span>
                    <span className="text-ash">
                      {t(`in ${c} ${c === 1 ? "session" : "sessions"}`, `en ${c} partida${c === 1 ? "" : "s"}`)}
                    </span>
                  </li>
                ))}
            </ul>
          ) : (
            <p className="flex gap-3 text-sm leading-relaxed text-ash">
              <InfoIcon aria-hidden={true} className="mt-0.5 size-4 shrink-0" />
              {t(
                "Nothing yet. ZDGE started looking for them in this version: after your next session you will see here whether an app or driver is slowing your game.",
                "Aún nada. ZDGE empezó a buscarlos en esta versión: tras tu próxima partida verás aquí si alguna app o driver frena tu juego.",
              )}
            </p>
          )}
          {cpuRows.length > 0 && (
            <p className="mt-5 text-sm text-ash">
              {t("Your game was limited by the", "Tu juego estuvo limitado por la")}{" "}
              <span className="font-semibold text-paper">
                {wavg(cpuRows, (s) => s.cpu_pct) >= 50 ? "CPU" : t("graphics card", "tarjeta gráfica")}
              </span>{" "}
              {t("most of the time.", "la mayor parte del tiempo.")}
            </p>
          )}
        </Card>
      </div>

      <Card className="mt-6" title={t("Sessions", "Partidas")} lead={t("Most recent first.", "Las más recientes primero.")}>
        <ul className="divide-y divide-white/5">
          {[...rows]
            .reverse()
            .slice(0, 20)
            .map((s) => (
              <li
                key={s.t + s.game}
                role="button"
                tabIndex={0}
                aria-pressed={shown === s}
                onClick={() => {
                  setPick(s.t);
                  document.getElementById("timeline")?.scrollIntoView({ behavior: "smooth", block: "start" });
                }}
                onKeyDown={(e) => e.key === "Enter" && setPick(s.t)}
                className={`-mx-3 flex cursor-pointer items-center gap-6 rounded-2xl px-3 py-3 text-sm hover:bg-white/5 ${
                  shown === s ? "bg-white/[0.07]" : ""
                }`}
              >
                <AppIcon meta={icons[s.game]} className="size-8 -mr-3" />
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-semibold">{s.game}</span>
                  <span className="flex items-center gap-1 text-xs text-ash">
                    <TimerIcon aria-hidden={true} className="size-3" />
                    {fmtDateTime(s.t, lang)} · {Math.round(s.minutes)} min
                    {s.culprits.length ? t(` · culprit: ${s.culprits[0]}`, ` · culpable: ${s.culprits[0]}`) : ""}
                  </span>
                </span>
                <span className="w-28 shrink-0 text-right tabular-nums">
                  <span className="font-semibold">{s.avg}</span> <span className="text-ash">FPS</span>
                </span>
                <span className={`w-36 shrink-0 text-right tabular-nums ${s.stutter > STUTTER_OK ? "text-amber-300" : ""}`}>
                  <span className="font-semibold">{fmtNum(s.stutter, 1, lang)}</span>{" "}
                  <span className="text-ash">{t("stutters/min", "tirones/min")}</span>
                </span>
                <span className="w-44 shrink-0 text-right">
                  <FluidezBadge value={fluidez(s)} />
                </span>
              </li>
            ))}
        </ul>
      </Card>
    </div>
  );
}
