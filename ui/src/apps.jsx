// Apps: lo instalado, de más a menos pesado. Se desinstala con el desinstalador oficial de cada app y luego se buscan
// sus restos (carpetas a la papelera, claves con copia .reg). Nada se borra sin que lo elijas.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { dateFmt, useLang, useT } from "./i18n.js";
import { PageHead } from "./page.jsx";
import { AppIcon } from "./gamemode-setup.jsx";
import {
  CircleCheckIcon,
  FolderIcon,
  LoaderCircleIcon,
  PackageXIcon,
  SearchIcon,
  TrashIcon,
  TriangleExclamationPointIcon,
  XIcon,
} from "./icons.jsx";

export function fmtBytes(b, lang = "es") {
  if (b == null) return "–";
  const f = (n, d) => n.toLocaleString(lang === "es" ? "es-ES" : "en-US", { maximumFractionDigits: d, minimumFractionDigits: d });
  if (b >= 2 ** 30) return `${f(b / 2 ** 30, 1)} GB`;
  if (b >= 2 ** 20) return `${f(b / 2 ** 20, 0)} MB`;
  return `${f(Math.max(b / 2 ** 10, 1), 0)} KB`;
}

const SORTS = [
  { id: "size", en: "Size", es: "Peso" },
  { id: "name", en: "Name", es: "Nombre" },
  { id: "date", en: "Date", es: "Fecha" },
];

// La lista de apps y los filtros se guardan a nivel de módulo para no re-medir los tamaños al cambiar de pestaña.
const appsCache = { data: null, query: "", sort: "size" };

export function AppsPage() {
  const t = useT();
  const lang = useLang();
  const [data, setData] = useState(appsCache.data);
  const [error, setError] = useState(null);
  const [query, setQuery] = useState(appsCache.query);
  const [sort, setSort] = useState(appsCache.sort);
  const [confirm, setConfirm] = useState(null);
  const [job, setJob] = useState(null); // {id, name, state, leftovers, removed}
  const [picked, setPicked] = useState(new Set());
  const [removing, setRemoving] = useState(false);
  const [result, setResult] = useState(null);
  const timer = useRef(null);

  const load = useCallback(() => {
    invoke("apps_list")
      .then((r) => {
        setData(r);
        clearTimeout(timer.current);
        if (r?.sizing) timer.current = setTimeout(load, 2500); // tamaños medidos en segundo plano
      })
      .catch((e) => setError(String(e)));
  }, []);
  useEffect(() => {
    appsCache.data = data;
    appsCache.query = query;
    appsCache.sort = sort;
  }, [data, query, sort]);

  useEffect(() => {
    if (appsCache.data == null || appsCache.data.sizing) load(); // sigue midiendo tamaños si quedaron a medias
    return () => clearTimeout(timer.current);
  }, [load]);

  // mientras corre un desinstalador, se consulta su estado
  useEffect(() => {
    if (job?.state !== "running") return;
    const id = setInterval(async () => {
      const s = await invoke("apps_status", { id: job.id }).catch(() => null);
      if (s && s.state !== "running") {
        setJob((j) => ({ ...j, ...s }));
        setPicked(new Set((s.leftovers ?? []).map((l) => l.id)));
        load();
      }
    }, 1500);
    return () => clearInterval(id);
  }, [job?.state, job?.id, load]);

  const apps = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = (data?.apps ?? []).filter((a) => !q || `${a.name} ${a.publisher}`.toLowerCase().includes(q));
    const by = {
      size: (a, b) => (b.bytes ?? -1) - (a.bytes ?? -1),
      name: (a, b) => a.name.localeCompare(b.name, lang),
      date: (a, b) => (b.installed ?? 0) - (a.installed ?? 0),
    }[sort];
    return [...list].sort(by);
  }, [data, query, sort, lang]);

  const total = (data?.apps ?? []).reduce((s, a) => s + (a.bytes || 0), 0);
  const max = Math.max(...(data?.apps ?? []).map((a) => a.bytes || 0), 1);

  const start = async (a) => {
    setConfirm(null);
    setResult(null);
    setJob({ id: a.id, name: a.name, state: "running", leftovers: [] });
    try {
      const r = await invoke("apps_uninstall", { id: a.id });
      if (!r?.ok) setJob((j) => ({ ...j, state: "failed" }));
    } catch (e) {
      setJob((j) => ({ ...j, state: "failed", error: String(e) }));
    }
  };

  const clean = async () => {
    setRemoving(true);
    try {
      const r = await invoke("apps_remove_leftovers", { id: job.id, ids: [...picked] });
      setResult(r);
      setJob((j) => ({ ...j, leftovers: (j.leftovers ?? []).filter((l) => !r.done.includes(l.id)) }));
    } catch (e) {
      setError(String(e));
    } finally {
      setRemoving(false);
    }
  };

  return (
    <div className="page">
      <PageHead
        title={t("Apps", "Apps")}
        lead={t(
          "Everything installed, heaviest first. Each app is removed with its own uninstaller; then ZDGE looks for what it left behind. Folders go to the Recycle Bin and registry keys are backed up first.",
          "Todo lo instalado, de más a menos pesado. Cada app se quita con su propio desinstalador y después ZDGE busca lo que dejó atrás. Las carpetas van a la papelera y las claves del registro se copian antes.",
        )}
      />

      {error && (
        <p className="mt-6 text-sm text-amber-300" role="alert">
          {error}
        </p>
      )}

      {job && <JobPanel job={job} picked={picked} setPicked={setPicked} removing={removing} result={result} onClean={clean} onClose={() => setJob(null)} />}

      <div className="mt-10 flex flex-wrap items-center gap-4">
        <label className="field-search">
          <SearchIcon aria-hidden="true" className="size-4 shrink-0 text-ash" />
          <input type="search" placeholder={t("Search apps", "Buscar apps")} value={query} onChange={(e) => setQuery(e.target.value)} />
        </label>
        <div className="lang-toggle" role="group" aria-label={t("Sort by", "Ordenar por")}>
          {SORTS.map((s) => (
            <button key={s.id} type="button" aria-pressed={sort === s.id} onClick={() => setSort(s.id)}>
              {t(s.en, s.es)}
            </button>
          ))}
        </div>
        <p className="ml-auto text-sm text-ash">
          {data ? (
            <>
              <span className="num font-bold text-paper">{data.apps.length}</span> {t("apps", "apps")} ·{" "}
              <span className="num font-bold text-paper">{fmtBytes(total, lang)}</span>
              {data.sizing && (
                <span className="ml-3 inline-flex items-center gap-1.5">
                  <LoaderCircleIcon aria-hidden="true" className="size-3.5 animate-spin" />
                  {t("measuring", "midiendo")}
                </span>
              )}
            </>
          ) : (
            <span className="inline-flex items-center gap-2">
              <LoaderCircleIcon aria-hidden="true" className="size-4 animate-spin" />
              {t("Reading installed apps…", "Leyendo apps instaladas…")}
            </span>
          )}
        </p>
      </div>

      {!!apps.length && (
        <ul className="panel cut stagger mt-4 divide-y divide-white/[0.06]">
          {apps.map((a) => (
            <li key={a.id} className="app-row">
              <AppIcon meta={{ icon: a.icon }} className="size-9" />
              <div className="min-w-0 flex-1">
                <p className="flex items-center gap-2 truncate font-semibold">
                  <span className="truncate">{a.name}</span>
                  {a.risk === "critical" && <span className="tag tag-heat shrink-0">{t("ZDGE needs it", "ZDGE lo necesita")}</span>}
                  {a.risk === "shared" && <span className="tag tag-dim shrink-0">{t("Shared", "Compartido")}</span>}
                  {a.broken && <span className="tag tag-dim shrink-0">{t("Uninstaller missing", "Sin desinstalador")}</span>}
                </p>
                <p className="mt-1 truncate text-xs text-ash">
                  {[a.publisher, a.version, a.installed ? dateFmt(a.installed, lang, { day: "numeric", month: "short", year: "numeric" }) : null]
                    .filter(Boolean)
                    .join(" · ")}
                </p>
              </div>
              <div className="hidden w-40 shrink-0 lg:block">
                <div className="gauge">
                  <span style={{ width: `${a.bytes ? Math.max(2, (a.bytes / max) * 100) : 0}%` }} />
                </div>
              </div>
              <p className="num w-24 shrink-0 text-right font-bold">
                {a.bytes == null && a.measured ? <LoaderCircleIcon aria-label={t("measuring", "midiendo")} className="ml-auto size-4 animate-spin text-ash" /> : fmtBytes(a.bytes, lang)}
              </p>
              <div className="flex w-56 shrink-0 justify-end">
                {confirm === a.id ? (
                  <span className="flex items-center gap-2">
                    <button type="button" className="btn-danger" onClick={() => start(a)}>
                      {t("Uninstall", "Desinstalar")}
                    </button>
                    <button type="button" className="btn btn-ghost px-3 py-2" aria-label={t("Cancel", "Cancelar")} onClick={() => setConfirm(null)}>
                      <XIcon aria-hidden="true" className="size-4" />
                    </button>
                  </span>
                ) : (
                  <button
                    type="button"
                    className="btn btn-ghost px-4 py-2 text-sm"
                    disabled={job?.state === "running" || a.broken}
                    onClick={() => setConfirm(a.id)}
                  >
                    <TrashIcon aria-hidden="true" className="size-4" />
                    {t("Uninstall", "Desinstalar")}
                  </button>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
      {data && !apps.length && <p className="mt-8 text-ash">{t("No apps match.", "Ninguna app coincide.")}</p>}
    </div>
  );
}

function JobPanel({ job, picked, setPicked, removing, result, onClean, onClose }) {
  const t = useT();
  const lang = useLang();
  const left = job.leftovers ?? [];
  const toggle = (id) =>
    setPicked((p) => {
      const n = new Set(p);
      n.has(id) ? n.delete(id) : n.add(id);
      return n;
    });
  const size = left.filter((l) => picked.has(l.id)).reduce((s, l) => s + (l.bytes || 0), 0);

  return (
    <section className={`panel cut mt-8 p-8 ${job.state === "running" ? "panel-live" : ""}`} aria-live="polite">
      <div className="flex items-start justify-between gap-6">
        <div className="min-w-0">
          <h2 className="section-title flex items-center gap-3">
            {job.state === "running" && <LoaderCircleIcon aria-hidden="true" className="size-5 animate-spin text-volt" />}
            {job.state === "done" && job.removed && <CircleCheckIcon aria-hidden="true" className="size-5 text-volt" />}
            {(job.state === "failed" || (job.state === "done" && !job.removed)) && (
              <TriangleExclamationPointIcon aria-hidden="true" className="size-5 text-amber-300" />
            )}
            <span className="truncate">
              {job.state === "running"
                ? t(`Uninstalling ${job.name}`, `Desinstalando ${job.name}`)
                : job.state === "failed"
                  ? t(`Couldn't start the uninstaller of ${job.name}`, `No se pudo abrir el desinstalador de ${job.name}`)
                  : job.removed
                    ? t(`${job.name} is gone`, `${job.name} desinstalado`)
                    : t(`${job.name} is still installed`, `${job.name} sigue instalado`)}
            </span>
          </h2>
          <p className="lead mt-2">
            {job.state === "running"
              ? t(
                  "Follow the app's own uninstaller window. When it finishes, ZDGE looks for leftovers.",
                  "Sigue la ventana del desinstalador de la app. Cuando termine, ZDGE buscará sus restos.",
                )
              : job.state === "done" && !job.removed
                ? t("The uninstaller was closed before finishing. Nothing else was touched.", "El desinstalador se cerró antes de terminar. No se tocó nada más.")
                : job.state === "done" && !left.length
                  ? t("No leftovers found.", "No quedaron restos.")
                  : job.state === "done"
                    ? t("These still carry its name. Pick what to remove.", "Esto sigue llevando su nombre. Elige qué quitar.")
                    : ""}
          </p>
        </div>
        {job.state !== "running" && (
          <button type="button" className="btn btn-ghost px-3 py-2" aria-label={t("Close", "Cerrar")} onClick={onClose}>
            <XIcon aria-hidden="true" className="size-4" />
          </button>
        )}
      </div>

      {!!left.length && (
        <>
          <ul className="mt-6 divide-y divide-white/[0.06] rounded-xl bg-black/20">
            {left.map((l) => (
              <li key={l.id}>
                <label className="flex cursor-pointer items-center gap-4 px-5 py-3 text-sm hover:bg-white/[0.03]">
                  <input type="checkbox" className="check" checked={picked.has(l.id)} onChange={() => toggle(l.id)} />
                  {l.kind === "folder" ? (
                    <FolderIcon aria-hidden="true" className="size-4 shrink-0 text-ash" />
                  ) : (
                    <PackageXIcon aria-hidden="true" className="size-4 shrink-0 text-ash" />
                  )}
                  <span className="min-w-0 flex-1 truncate font-mono text-xs">{l.path}</span>
                  <span className="num w-20 shrink-0 text-right text-xs text-ash">{l.kind === "folder" ? fmtBytes(l.bytes, lang) : t("key", "clave")}</span>
                </label>
              </li>
            ))}
          </ul>
          <div className="mt-6 flex flex-wrap items-center gap-4">
            <button type="button" className="btn-boost px-6 py-3" disabled={removing || !picked.size} onClick={onClean}>
              {removing ? t("Removing…", "Quitando…") : t(`Remove leftovers · ${fmtBytes(size, lang)}`, `Quitar restos · ${fmtBytes(size, lang)}`)}
              {removing ? <LoaderCircleIcon aria-hidden="true" className="size-5 animate-spin" /> : <TrashIcon aria-hidden="true" className="size-5" />}
            </button>
            <p className="text-xs text-ash">{t("Folders → Recycle Bin · keys → .reg backup", "Carpetas → papelera · claves → copia .reg")}</p>
          </div>
        </>
      )}
      {result && (
        <p className="mt-4 text-sm text-ash" role="status">
          {t(`Removed ${result.done.length}.`, `Quitados ${result.done.length}.`)}
          {result.failed.length ? ` ${t(`${result.failed.length} need administrator rights or are in use.`, `${result.failed.length} necesitan permisos de administrador o están en uso.`)}` : ""}
        </p>
      )}
    </section>
  );
}
