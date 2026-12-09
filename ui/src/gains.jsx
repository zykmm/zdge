// Tu evolución: cada juego comparado con su primera partida medida. Datos de PresentMon, sin promesas: el cambio
// también depende del juego, los drivers y tus ajustes, y se dice así.
import { useMemo } from "react";
import { fmtNum } from "./charts.jsx";
import { useGameIcons } from "./stats.jsx";
import { AppIcon } from "./gamemode-setup.jsx";
import { useLang, useT } from "./i18n.js";
import { ArrowDownIcon, ArrowUpIcon, EqualIcon } from "./icons.jsx";

const median = (xs) => {
  const s = [...xs].sort((a, b) => a - b);
  const m = Math.floor(s.length / 2);
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
};

/** Por juego: primera partida frente a la mediana de las últimas tres (sin contar la primera). */
export function computeGains(sessions) {
  const by = new Map();
  for (const s of sessions ?? []) {
    if (s.minutes < 5 || !s.avg) continue;
    if (!by.has(s.game)) by.set(s.game, []);
    by.get(s.game).push(s);
  }
  const rows = [];
  for (const [game, list] of by) {
    if (list.length < 2) continue;
    const first = list[0];
    const recent = list.slice(1).slice(-3);
    const avg = median(recent.map((s) => s.avg));
    const p1 = median(recent.map((s) => s.p1 || 0));
    const stutter = median(recent.map((s) => s.stutter || 0));
    rows.push({
      game,
      exe: first.exe,
      sessions: list.length,
      first,
      avg,
      p1,
      stutter,
      dAvg: avg - first.avg,
      dP1: first.p1 ? p1 - first.p1 : null,
      dStutter: stutter - (first.stutter || 0),
      pct: first.avg ? ((avg - first.avg) / first.avg) * 100 : 0,
    });
  }
  rows.sort((a, b) => b.sessions - a.sessions);
  const minutes = (sessions ?? []).reduce((s, x) => s + (x.minutes || 0), 0);
  return { rows, minutes, count: (sessions ?? []).filter((s) => s.avg).length, games: by.size };
}

function Delta({ value, unit = "", invert = false, digits = 0 }) {
  const lang = useLang();
  if (value == null) return <span className="text-ash">–</span>;
  const flat = Math.abs(value) < (digits ? 0.5 : 1);
  const good = invert ? value < 0 : value > 0;
  const Icon = flat ? EqualIcon : value > 0 ? ArrowUpIcon : ArrowDownIcon;
  return (
    <span className={`num inline-flex items-center gap-1 font-bold ${flat ? "text-ash" : good ? "text-volt" : "text-[#ff8a70]"}`}>
      <Icon aria-hidden="true" className="size-3.5" strokeWidth={2.5} />
      {value > 0 && !flat ? "+" : ""}
      {fmtNum(value, digits, lang)}
      {unit}
    </span>
  );
}

export function GainsPanel({ sessions, go }) {
  const t = useT();
  const lang = useLang();
  const g = useMemo(() => computeGains(sessions), [sessions]);
  const icons = useGameIcons(g.rows.map((r) => r.first));
  if (!g.count) return null;

  return (
    <section className="panel cut mt-6 p-8">
      <div className="flex flex-wrap items-end justify-between gap-x-8 gap-y-4">
        <div>
          <h2 className="section-title">{t("Your progress", "Tu evolución")}</h2>
          <p className="mt-2 max-w-[62ch] text-sm text-ash">
            {t(
              "Each game against its first measured session. Real frames from PresentMon; drivers, patches and settings count too.",
              "Cada juego frente a su primera partida medida. Fotogramas reales de PresentMon; drivers, parches y ajustes también cuentan.",
            )}
          </p>
        </div>
        <dl className="flex gap-10">
          {[
            [t("Hours measured", "Horas medidas"), fmtNum(g.minutes / 60, 1, lang)],
            [t("Sessions", "Partidas"), fmtNum(g.count, 0, lang)],
            [t("Games", "Juegos"), fmtNum(g.games, 0, lang)],
          ].map(([k, v]) => (
            <div key={k}>
              <dt className="text-xs text-ash">{k}</dt>
              <dd className="num mt-1 text-2xl font-bold">{v}</dd>
            </div>
          ))}
        </dl>
      </div>

      {g.rows.length ? (
        <div className="mt-6 overflow-hidden rounded-xl bg-black/20">
          <div className="gains-row text-xs text-ash">
            <span>{t("Game", "Juego")}</span>
            <span className="text-right">{t("Average FPS", "FPS medio")}</span>
            <span className="text-right">{t("Change", "Cambio")}</span>
            <span className="text-right">{t("1% low", "1 % bajo")}</span>
            <span className="text-right">{t("Stutters/min", "Tirones/min")}</span>
          </div>
          <ul className="stagger divide-y divide-white/[0.05]">
            {g.rows.map((r) => (
              <li key={r.game} className="gains-row">
                <span className="flex min-w-0 items-center gap-3">
                  <AppIcon meta={icons[r.game]} className="size-7" />
                  <span className="min-w-0">
                    <span className="block truncate font-semibold">{r.game}</span>
                    <span className="block text-xs text-ash">{t(`${r.sessions} sessions`, `${r.sessions} partidas`)}</span>
                  </span>
                </span>
                <span className="num text-right">
                  <span className="text-ash">{fmtNum(r.first.avg, 0, lang)} → </span>
                  <span className="font-bold">{fmtNum(r.avg, 0, lang)}</span>
                </span>
                <span className="text-right">
                  <Delta value={r.dAvg} />
                  <span className="num ml-2 text-xs text-ash">
                    {r.pct > 0 ? "+" : ""}
                    {fmtNum(r.pct, 0, lang)} %
                  </span>
                </span>
                <span className="text-right">
                  <Delta value={r.dP1} />
                </span>
                <span className="text-right">
                  <Delta value={r.dStutter} invert digits={1} />
                </span>
              </li>
            ))}
          </ul>
        </div>
      ) : (
        <p className="lead mt-6">
          {t(
            "Play the same game twice with Game Mode on and its before/after shows up here.",
            "Juega dos veces al mismo juego con Game Mode activo y aquí verás su antes y después.",
          )}
        </p>
      )}
      <button type="button" className="btn btn-ghost mt-6" onClick={() => go("stats")}>
        {t("Session details", "Detalle de partidas")}
      </button>
    </section>
  );
}
