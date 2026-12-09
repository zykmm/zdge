// Cabecera común de cada página: título, entradilla y acciones. Un solo ritmo para toda la app.
// Copyright (C) 2026 ZDGE contributors. GPL-3.0-only.

export function PageHead({ title, lead, actions }) {
  return (
    <header className="page-head flex flex-wrap items-end justify-between gap-x-8 gap-y-6">
      <div className="min-w-0">
        <h1 className="display-x">
          <span className="slant">{title}</span>
        </h1>
        {lead && <p className="lead">{lead}</p>}
      </div>
      {actions && <div className="flex shrink-0 items-center gap-3">{actions}</div>}
    </header>
  );
}
