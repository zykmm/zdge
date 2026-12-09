// Gráficos SVG ligeros para ZDGE (sin dependencias): líneas, barras, barras horizontales y minigráficos.
import { useEffect, useMemo, useRef, useState } from "react";
import { dateFmt, dateTimeFmt, numberFmt } from "./i18n.js";

/** Ancho real del contenedor en píxeles: los gráficos se dibujan a escala 1:1 y el texto no se encoge. */
function useWidth(fallback = 800) {
  const ref = useRef(null);
  const [w, setW] = useState(fallback);
  useEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(([e]) => setW(Math.max(240, Math.round(e.contentRect.width))));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, w];
}

/** Números a la española: 21,4 en vez de 21.4. Con lang="en", formato en-US (21.4). */
export const fmtNum = (v, d = 0, lang = "es") => numberFmt(v, lang, d);

function niceStep(v) {
  if (!v || v <= 0) return 1;
  const p = Math.pow(10, Math.floor(Math.log10(v)));
  for (const m of [1, 2, 2.5, 5, 10]) if (m * p >= v) return m * p;
  return 10 * p;
}

/** Eje ajustado a los datos (no desde 0): así se ven las subidas y bajadas. Con un 4 % de aire arriba y abajo. */
export function niceDomain(values, ticks = 5) {
  const v = values.filter((x) => x != null && !Number.isNaN(x));
  if (!v.length) return { lo: 0, hi: 1, step: 0.25 };
  let min = Math.min(...v);
  let max = Math.max(...v);
  if (max - min < Math.max(1, max * 0.04)) {
    // casi plano: un margen mínimo para que una línea quieta no parezca un desastre ni ocupe todo el alto
    const c = (max + min) / 2;
    const half = Math.max(1, c * 0.05);
    min = c - half;
    max = c + half;
  }
  const air = (max - min) * 0.04;
  const step = niceStep((max - min + 2 * air) / ticks);
  const lo = Math.max(0, Math.floor((min - air) / step) * step);
  const hi = Math.ceil((max + air) / step) * step;
  return { lo, hi, step };
}

function niceMax(v) {
  if (!v || v <= 0) return 1;
  const p = Math.pow(10, Math.floor(Math.log10(v)));
  for (const m of [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10]) if (m * p >= v) return m * p;
  return 10 * p;
}

const TONES = {
  paper: { stroke: "#f5f5f2", fill: "#f5f5f2" },
  ash: { stroke: "#9b9b96", fill: "#9b9b96" },
  amber: { stroke: "#fbbf24", fill: "#fbbf24" },
  red: { stroke: "#f87171", fill: "#f87171" },
  dim: { stroke: "#6e6e69", fill: "#6e6e69" },
};

export const fmtDate = (t, lang = "es") => dateFmt(t, lang);
export const fmtDateTime = (t, lang = "es") => dateTimeFmt(t, lang);

function useHover(n, padL, padR, W) {
  const ref = useRef(null);
  const [i, setI] = useState(null);
  const onMove = (e) => {
    const r = ref.current.getBoundingClientRect();
    const x = ((e.clientX - r.left) / r.width) * W;
    const step = n > 1 ? (W - padL - padR) / (n - 1) : 0;
    setI(n > 1 ? Math.max(0, Math.min(n - 1, Math.round((x - padL) / step))) : 0);
  };
  return { ref, i, onMove, onLeave: () => setI(null) };
}

/** Qué etiquetas del eje X se escriben: una cada `every` puntos y la última, sin repetir texto (dos «2 min» seguidos
 * al redondear) ni pegar la última a la anterior. */
function xLabels(points, every) {
  const n = points.length, out = [];
  for (let i = 0; i < n; i++) {
    if (i % every !== 0 && i !== n - 1) continue;
    const prev = out.at(-1);
    if (prev != null && points[prev].label === points[i].label) {
      if (i === n - 1) out[out.length - 1] = i; // la última manda: dice hasta dónde llega
      continue;
    }
    if (i === n - 1 && prev != null && i - prev < every / 2) out.pop();
    out.push(i);
  }
  return out;
}

/** points: [{label, sub, values: {key: num}}], series: [{key, name, tone, dashed, area}]
 *  El eje vertical se ajusta a los datos (zero: forzar que empiece en 0). */
/** Tramos seguidos sin huecos (null) de una serie: cada uno se dibuja aparte. */
function runs(pts) {
  const out = [];
  let cur = [];
  for (const p of pts) {
    if (p) cur.push(p);
    else if (cur.length) {
      out.push(cur);
      cur = [];
    }
  }
  if (cur.length) out.push(cur);
  return out;
}

/** domain: {lo, hi, step} fijo (lo que se sale queda pegado al borde) · bands: [{from, to, label}] zonas sombreadas
 *  (índices de puntos), p. ej. el lobby y las cargas, para que se vean sin mandar sobre la escala. */
export function LineChart({ points, series, height = 260, unit = "", zero = false, domain = null, bands = [], lang = "es" }) {
  const [box, W] = useWidth();
  const H = height;
  const pad = { l: 48, r: 16, t: 14, b: 30 };
  const n = points.length;
  const { lo, hi, step } = useMemo(() => {
    if (domain) return domain;
    const vals = points.flatMap((p) => series.map((s) => p.values[s.key]));
    if (zero) {
      const m = niceMax(Math.max(1, ...vals.filter((v) => v != null)) * 1.08);
      return { lo: 0, hi: m, step: m / 4 };
    }
    return niceDomain(vals);
  }, [points, series, zero, domain]);
  const x = (i) => (n > 1 ? pad.l + (i * (W - pad.l - pad.r)) / (n - 1) : W / 2);
  const y = (v) => pad.t + (1 - (Math.min(hi, Math.max(lo, v)) - lo) / (hi - lo)) * (H - pad.t - pad.b);
  const hover = useHover(n, pad.l, pad.r, W);
  const ticks = [];
  for (let t = lo; t <= hi + step / 2; t += step) ticks.push(Math.round(t * 100) / 100);
  const every = Math.max(1, Math.ceil(n / Math.max(2, Math.floor((W - pad.l - pad.r) / 90))));
  return (
    <div ref={box} className="relative">
      <svg
        ref={hover.ref}
        viewBox={`0 0 ${W} ${H}`}
        className="w-full cursor-crosshair select-none"
        onMouseMove={hover.onMove}
        onMouseLeave={hover.onLeave}
        role="img"
      >
        <defs>
          {series.map((s) => (
            <linearGradient key={s.key} id={`g-${s.key}`} x1="0" x2="0" y1="0" y2="1">
              <stop offset="0%" stopColor={TONES[s.tone].fill} stopOpacity="0.22" />
              <stop offset="100%" stopColor={TONES[s.tone].fill} stopOpacity="0" />
            </linearGradient>
          ))}
        </defs>
        {bands.map((b, k) => {
          const half = n > 1 ? (W - pad.l - pad.r) / (n - 1) / 2 : 0;
          const a = Math.max(pad.l, x(b.from) - half);
          const z = Math.min(W - pad.r, x(b.to) + half);
          return (
            <g key={`b${k}`}>
              <rect x={a} y={pad.t} width={Math.max(1, z - a)} height={H - pad.t - pad.b} fill="#ffffff" fillOpacity="0.06" />
              {z - a > 54 && (
                <text x={(a + z) / 2} y={pad.t + 13} textAnchor="middle" fontSize="10.5" fill="#8a8a85">
                  {b.label}
                </text>
              )}
            </g>
          );
        })}
        {ticks.map((t) => (
          <g key={t}>
            <line x1={pad.l} x2={W - pad.r} y1={y(t)} y2={y(t)} stroke="#ffffff" strokeOpacity="0.07" />
            <text x={pad.l - 10} y={y(t) + 4} textAnchor="end" fontSize="11" fill="#8a8a85">
              {fmtNum(t, step < 1 ? 1 : 0, lang)}
            </text>
          </g>
        ))}
        {xLabels(points, every).map((i) => (
          <text key={i} x={x(i)} y={H - 8} textAnchor="middle" fontSize="11" fill="#8a8a85">
            {points[i].label}
          </text>
        ))}
        {series.map((s) => {
          const pts = points.map((p, i) => (p.values[s.key] == null ? null : [x(i), y(p.values[s.key])]));
          const segs = runs(pts);
          const line = (seg) => seg.map(([a, b], i) => `${i ? "L" : "M"}${a.toFixed(1)},${b.toFixed(1)}`).join("");
          const d = segs.map(line).join("");
          return (
            <g key={s.key}>
              {s.area &&
                segs.map((seg, k) =>
                  seg.length > 1 ? (
                    <path
                      key={k}
                      d={`${line(seg)}L${seg.at(-1)[0]},${y(lo)}L${seg[0][0]},${y(lo)}Z`}
                      fill={`url(#g-${s.key})`}
                    />
                  ) : null,
                )}
              <path
                d={d}
                fill="none"
                stroke={TONES[s.tone].stroke}
                strokeWidth={s.thin ? 1.5 : s.dashed ? 1.75 : 2.5}
                strokeDasharray={s.dashed ? "6 5" : undefined}
                strokeLinejoin="round"
                strokeLinecap="round"
              />
              {pts.map((pt, i) =>
                pt ? (
                <circle
                  key={i}
                  cx={pt[0]}
                  cy={pt[1]}
                  r={hover.i === i ? 5 : n > 24 ? 0 : 3}
                  fill="#0a0a0a"
                  stroke={TONES[s.tone].stroke}
                  strokeWidth="2"
                />
                ) : null,
              )}
            </g>
          );
        })}
        {hover.i != null && (
          <line x1={x(hover.i)} x2={x(hover.i)} y1={pad.t} y2={H - pad.b} stroke="#ffffff" strokeOpacity="0.25" />
        )}
      </svg>
      {hover.i != null && (
        <div
          className="popover pointer-events-none absolute top-2 z-10 min-w-44 rounded-xl px-4 py-3 text-sm"
          style={{
            left: `${(x(hover.i) / W) * 100}%`,
            transform: `translateX(${x(hover.i) > W * 0.7 ? "-105%" : "8%"})`,
          }}
        >
          <p className="font-semibold">{points[hover.i].sub ?? points[hover.i].label}</p>
          {series.filter((s) => points[hover.i].values[s.key] != null).map((s) => (
            <p key={s.key} className="mt-1 flex items-center justify-between gap-4 tabular-nums">
              <span className="flex items-center gap-2 text-ash">
                <span className="inline-block size-2 rounded-full" style={{ background: TONES[s.tone].fill }} />
                {s.name}
              </span>
              <span className="font-semibold">
                {points[hover.i].values[s.key] != null ? fmtNum(points[hover.i].values[s.key], 0, lang) : "–"}
                {unit && ` ${unit}`}
              </span>
            </p>
          ))}
        </div>
      )}
    </div>
  );
}

/** data: [{label, sub, value, tone}] barras verticales */
export function BarChart({ data, height = 220, unit = "", threshold, digits = 0, lang = "es" }) {
  const [box, W] = useWidth();
  const H = height;
  const pad = { l: 40, r: 8, t: 26, b: 30 };
  const n = data.length;
  // una partida desastrosa no debe aplastar a las demás: si una barra triplica a la siguiente, se corta el eje
  const sorted = data.map((d) => d.value).sort((a, b) => b - a);
  const outlier = n >= 3 && sorted[1] > 0 && sorted[0] > 2.5 * sorted[1];
  const top = outlier ? Math.max(sorted[1] * 1.3, (threshold ?? 0) * 1.4) : Math.max(sorted[0] ?? 0, threshold ?? 0);
  const max = niceMax(Math.max(1, top) * 1.08);
  const slot = (W - pad.l - pad.r) / Math.max(1, n);
  const bw = Math.max(6, Math.min(40, slot * 0.6));
  const y = (v) => pad.t + (1 - Math.min(v, max) / max) * (H - pad.t - pad.b);
  const [hi, setHi] = useState(null);
  const every = Math.max(1, Math.ceil(n / Math.max(2, Math.floor((W - pad.l - pad.r) / 64))));
  const showValues = slot >= 30;
  return (
    <div ref={box} className="relative">
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full select-none" role="img" onMouseLeave={() => setHi(null)}>
        {[0, 0.5, 1].map((f) => (
          <g key={f}>
            <line x1={pad.l} x2={W - pad.r} y1={y(max * f)} y2={y(max * f)} stroke="#fff" strokeOpacity="0.07" />
            <text x={pad.l - 10} y={y(max * f) + 4} textAnchor="end" fontSize="11" fill="#8a8a85">
              {Math.round(max * f)}
            </text>
          </g>
        ))}
        {threshold != null && (
          <line
            x1={pad.l}
            x2={W - pad.r}
            y1={y(threshold)}
            y2={y(threshold)}
            stroke="#fbbf24"
            strokeOpacity="0.6"
            strokeDasharray="5 5"
          />
        )}
        {data.map((d, i) => {
          const cx = pad.l + slot * i + slot / 2;
          const tone = TONES[d.tone ?? "paper"];
          return (
            <g key={i} onMouseEnter={() => setHi(i)} className="cursor-pointer">
              <rect x={cx - slot / 2} y={pad.t} width={slot} height={H - pad.t - pad.b} fill="transparent" />
              <rect
                x={cx - bw / 2}
                y={y(d.value)}
                width={bw}
                height={Math.max(2, y(0) - y(d.value))}
                rx={Math.min(6, bw / 3)}
                fill={tone.fill}
                fillOpacity={hi == null || hi === i ? 0.9 : 0.35}
              />
              {d.value > max && (
                <path
                  d={`M${cx - bw / 2 - 2},${pad.t + 10}l${bw + 4},-6M${cx - bw / 2 - 2},${pad.t + 16}l${bw + 4},-6`}
                  stroke="#0a0a0a"
                  strokeWidth="3"
                />
              )}
              {showValues && (
                <text
                  x={cx}
                  y={y(d.value) - 7}
                  textAnchor="middle"
                  fontSize="11"
                  fontWeight="600"
                  fill={d.value > max || hi === i ? "#f5f5f2" : "#8a8a85"}
                >
                  {fmtNum(d.value, digits, lang)}
                </text>
              )}
              {(i % every === 0 || i === n - 1) && (
                <text x={cx} y={H - 8} textAnchor="middle" fontSize="11" fill="#8a8a85">
                  {d.label}
                </text>
              )}
            </g>
          );
        })}
      </svg>
      {hi != null && (
        <div
          className="popover pointer-events-none absolute top-2 z-10 rounded-xl px-4 py-3 text-sm"
          style={{ left: `${((pad.l + slot * hi + slot / 2) / W) * 100}%`, transform: "translateX(-50%)" }}
        >
          <p className="font-semibold">{data[hi].sub ?? data[hi].label}</p>
          <p className="mt-1 tabular-nums">
            {fmtNum(data[hi].value, digits, lang)} {unit}
          </p>
        </div>
      )}
    </div>
  );
}

/** rows: [{label, value, sub}] barras horizontales */
export function HBars({ rows, unit = "", max }) {
  const top = max ?? Math.max(1, ...rows.map((r) => r.value));
  return (
    <ul className="space-y-4">
      {rows.map((r) => (
        <li key={r.label}>
          <div className="flex items-baseline justify-between gap-4 text-sm">
            <span className="truncate font-semibold">{r.label}</span>
            <span className="shrink-0 tabular-nums text-ash">
              <span className="font-semibold text-paper">{r.value}</span>
              {unit && ` ${unit}`}
              {r.sub && ` · ${r.sub}`}
            </span>
          </div>
          <div className="mt-2 h-2 overflow-hidden rounded-full bg-white/10">
            <div
              className="h-full rounded-full bg-paper transition-all duration-700"
              style={{ width: `${Math.max(2, (r.value / top) * 100)}%` }}
            />
          </div>
        </li>
      ))}
    </ul>
  );
}

/** Minigráfico con el eje ajustado a sus valores: una caída de 250 a 140 FPS se ve como caída, no como una raya. */
export function Sparkline({ values, max, tone = "paper", height = 40 }) {
  const n = values.length;
  if (n < 2) return <div style={{ height }} />;
  // max: escala fija 0..max (porcentajes en directo, donde un 2 % no debe parecer un pico)
  const { lo, hi } = max ? { lo: 0, hi: max } : niceDomain(values, 2);
  const w = 200;
  const pts = values.map((v, i) => [(i / (n - 1)) * w, height - 3 - ((v - lo) / (hi - lo)) * (height - 6)]);
  const d = pts.map(([a, b], i) => `${i ? "L" : "M"}${a.toFixed(1)},${b.toFixed(1)}`).join("");
  const id = `sp-${tone}-${height}`;
  return (
    <svg viewBox={`0 0 ${w} ${height}`} preserveAspectRatio="none" className="block w-full" style={{ height }}>
      <defs>
        <linearGradient id={id} x1="0" x2="0" y1="0" y2="1">
          <stop offset="0%" stopColor={TONES[tone].fill} stopOpacity="0.28" />
          <stop offset="100%" stopColor={TONES[tone].fill} stopOpacity="0" />
        </linearGradient>
      </defs>
      <path d={`${d}L${w},${height}L0,${height}Z`} fill={`url(#${id})`} />
      <path d={d} fill="none" stroke={TONES[tone].stroke} strokeWidth="2" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

export function Legend({ series }) {
  return (
    <div className="flex flex-wrap items-center gap-x-5 gap-y-2 text-sm text-ash">
      {series.map((s) => (
        <span key={s.key} className="flex items-center gap-2">
          <span
            className="inline-block h-0.5 w-5 rounded-full"
            style={{
              background: s.dashed
                ? `repeating-linear-gradient(90deg, ${TONES[s.tone].fill} 0 5px, transparent 5px 9px)`
                : TONES[s.tone].fill,
            }}
          />
          {s.name}
        </span>
      ))}
    </div>
  );
}
