// Marca de ZDGE: tres carriles, como los núcleos del procesador. El del juego (lima) cruza en diagonal y lo demás
// queda apartado en gris; la Z sale de esa idea. `live` hace que lo apartado se separe mientras ZDGE trabaja.
// Copyright (C) 2026 ZDGE contributors. GPL-3.0-only.

export const MARK_PATHS = {
  top: "M8 8H44L36 20H8Z",
  topParked: "M48 8H56V20H40Z",
  lane: "M16 26H56L48 38H8Z",
  bottomParked: "M8 44H24L16 56H8Z",
  bottom: "M28 44H56V56H20Z",
};

export function Mark({ className = "size-9", live = false, intro = true, title }) {
  return (
    <svg
      viewBox="0 0 64 64"
      className={`mark ${live ? "mark-live" : ""} ${intro ? "mark-intro" : ""} ${className}`}
      role={title ? "img" : undefined}
      aria-label={title}
      aria-hidden={title ? undefined : true}
    >
      <path className="mark-top" d={MARK_PATHS.top} fill="currentColor" />
      <path className="mark-parked mark-parked-a" d={MARK_PATHS.topParked} fill="currentColor" />
      <path className="mark-lane" d={MARK_PATHS.lane} fill="var(--volt)" />
      <path className="mark-parked mark-parked-b" d={MARK_PATHS.bottomParked} fill="currentColor" />
      <path className="mark-bottom" d={MARK_PATHS.bottom} fill="currentColor" />
    </svg>
  );
}

/** El rotor del instalador. mode: active (gira rápido), ready (lento), off (quieto), warn (rojo, lento). */
export function Rotor({ mode = "ready", className = "size-44", children }) {
  return (
    <div className={`rotor ${className}`} data-mode={mode} aria-hidden="true">
      <svg className="rings" viewBox="0 0 360 360">
        <defs>
          <linearGradient id="rotor-arc" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0" stopColor="#d4ff3d" stopOpacity="0" />
            <stop offset="1" stopColor="#d4ff3d" />
          </linearGradient>
        </defs>
        <g className="r-rev">
          <circle cx="180" cy="180" r="172" fill="none" stroke="rgb(255 255 255 / .1)" strokeWidth="1" strokeDasharray="2 9" />
        </g>
        <g className="r-spin">
          <circle cx="180" cy="180" r="150" fill="none" stroke="rgb(255 255 255 / .06)" strokeWidth="14" />
          <circle className="accent arc" cx="180" cy="180" r="150" fill="none" stroke="url(#rotor-arc)" strokeWidth="3" strokeLinecap="round" strokeDasharray="300 642" />
          <circle className="accent-dot" cx="180" cy="30" r="4" fill="#d4ff3d" />
        </g>
        <g className="r-fast">
          <circle cx="180" cy="180" r="118" fill="none" stroke="rgb(255 255 255 / .14)" strokeWidth="10" strokeDasharray="1.5 6" />
        </g>
        <g className="r-rev">
          <circle className="accent" cx="180" cy="180" r="98" fill="none" stroke="#d4ff3d" strokeOpacity=".5" strokeWidth="1.5" strokeDasharray="40 30 8 30" />
        </g>
      </svg>
      <div className="core">{children}</div>
    </div>
  );
}
