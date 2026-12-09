// Ajustes de Game Mode, pensados para entenderse de un vistazo: qué hace, qué apps pausa y cuándo se activa.
// Cada app se enseña como en Windows: su nombre de verdad y su icono original (256 px, nítido en 4K).
import { useEffect, useMemo, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { fmtNum } from "./charts.jsx";
import { useLang, useT } from "./i18n.js";
import {
  AppWindowIcon,
  ChartLineIcon,
  ChevronRightIcon,
  CpuIcon,
  Gamepad2Icon,
  MemoryStickIcon,
  MonitorIcon,
  PlusIcon,
  RefreshCwIcon,
  RocketIcon,
  SearchIcon,
  ShieldExclamationPointIcon,
  XIcon,
  ZapIcon,
} from "./icons.jsx";

const ANTICHEAT = /anticheat|_eac|^eac|battleye|^be(service|daisy)|^vg(c|tray|m)\.exe$|faceit|^ace-|riot vanguard/i;
const isExe = (s) => /^[^\\/:*?"<>|]+\.exe$/i.test(s.trim());

const mem = (b, lang = "es") => (b >= 2 ** 30 ? `${fmtNum(b / 2 ** 30, 1, lang)} GB` : `${Math.round(b / 2 ** 20)} MB`);

function Switch({ on, onChange, label }) {
  return <button type="button" role="switch" aria-checked={on} aria-label={label} onClick={() => onChange(!on)} className="switch" />;
}

/** Icono original de la app; si no tiene (o falla), un recuadro neutro. */
export function AppIcon({ meta, className = "size-10" }) {
  const [broken, setBroken] = useState(false);
  useEffect(() => setBroken(false), [meta?.icon]);
  if (meta?.icon && !broken)
    return (
      <img
        src={meta.icon}
        alt=""
        draggable={false}
        onError={() => setBroken(true)}
        className={`${className} shrink-0 object-contain`}
        style={{ imageRendering: "auto" }}
      />
    );
  return (
    <span className={`${className} tile grid shrink-0 place-items-center rounded-xl`}>
      <AppWindowIcon aria-hidden={true} className="size-1/2 text-ash" strokeWidth={1.75} />
    </span>
  );
}

function Feature({ icon: Icon, title, text, on, onChange, badge, children }) {
  return (
    <li className={`surface flex flex-col rounded-2xl p-6 transition-opacity ${on ? "" : "opacity-70"}`}>
      <div className="flex items-start gap-4">
        <span
          className={`grid size-12 shrink-0 place-items-center rounded-2xl transition-colors ${on ? "bg-paper text-ink" : "tile text-ash"}`}
        >
          <Icon aria-hidden={true} className="size-6" strokeWidth={1.75} />
        </span>
        <div className="min-w-0 flex-1">
          <p className="flex flex-wrap items-center gap-2">
            <span className="wide text-lg font-semibold">{title}</span>
            {badge && <span className="rounded-full bg-white/10 px-2 py-0.5 text-xs text-ash">{badge}</span>}
          </p>
          <p className="mt-1 text-sm leading-relaxed text-ash">{text}</p>
        </div>
        <Switch on={on} onChange={onChange} label={title} />
      </div>
      {children}
    </li>
  );
}

function AppCard({ meta, name, onRemove }) {
  const t = useT();
  return (
    <li className="group relative flex items-center gap-3 rounded-2xl bg-white/5 p-3 pr-10">
      <AppIcon meta={meta} className="size-10" />
      <span className="min-w-0">
        <span className="block truncate font-semibold">{meta?.title ?? name}</span>
        <span className="block truncate text-xs text-ash">{name}</span>
      </span>
      <button
        type="button"
        onClick={onRemove}
        aria-label={t(`Remove ${meta?.title ?? name}`, `Quitar ${meta?.title ?? name}`)}
        className="absolute top-1/2 right-2 grid size-7 -translate-y-1/2 cursor-pointer place-items-center rounded-full text-ash hover:bg-white/10 hover:text-paper"
      >
        <XIcon aria-hidden={true} className="size-4" />
      </button>
    </li>
  );
}

/** Tus apps abiertas, con su icono y nombre: un clic y se añaden. */
function Picker({ procs, exclude, onPick, onName, refreshing, onRefresh, onClose, hint }) {
  const t = useT();
  const lang = useLang();
  const [q, setQ] = useState("");
  const [all, setAll] = useState(false);
  const [err, setErr] = useState(null);
  const s = q.trim().toLowerCase();
  const list = (procs ?? []).filter(
    (p) =>
      !p.protected &&
      !exclude(p.name.toLowerCase()) &&
      (s ? `${p.title} ${p.name}`.toLowerCase().includes(s) : all || p.has_window),
  );
  const hidden = (procs ?? []).filter((p) => !p.protected && !p.has_window && !exclude(p.name.toLowerCase())).length;
  const submit = (e) => {
    e.preventDefault();
    if (!isExe(q))
      return setErr(t("Type the program name ending in .exe, for example chrome.exe", "Escribe el nombre del programa terminado en .exe, por ejemplo chrome.exe"));
    if (exclude(q.trim().toLowerCase())) return setErr(t("That app cannot be added here.", "Esa app no se puede añadir aquí."));
    onName(q.trim());
    setQ("");
    setErr(null);
  };
  return (
    <div className="mt-5 rounded-2xl border border-white/10 p-5">
      <div className="flex flex-wrap items-center gap-3">
        <form onSubmit={submit} className="relative min-w-64 flex-1">
          <SearchIcon aria-hidden={true} className="pointer-events-none absolute top-1/2 left-4 size-4 -translate-y-1/2 text-graphite" />
          <input
            autoFocus={true}
            className="field !mt-0 !py-2.5 !pl-11 text-sm"
            placeholder={t("Search an open app or type its .exe", "Busca una app abierta o escribe su .exe")}
            value={q}
            onChange={(e) => {
              setQ(e.target.value);
              setErr(null);
            }}
          />
        </form>
        <button type="button" className="btn btn-ghost !px-3 !py-2 text-sm" disabled={refreshing} onClick={onRefresh}>
          <RefreshCwIcon aria-hidden={true} className={`size-4 ${refreshing ? "animate-spin" : ""}`} />
          {t("Refresh", "Actualizar")}
        </button>
        <button type="button" className="btn btn-ghost !px-3 !py-2 text-sm" onClick={onClose}>
          {t("Done", "Listo")}
        </button>
      </div>
      {hint && <p className="mt-3 text-sm text-ash">{hint}</p>}
      {err && <p className="mt-3 text-sm text-amber-300">{err}</p>}
      <ul className="mt-4 grid max-h-[26rem] grid-cols-3 gap-2 overflow-y-auto pr-1">
        {list.map((p) => (
          <li key={p.name}>
            <button
              type="button"
              onClick={() => onPick(p)}
              className="lift flex w-full cursor-pointer items-center gap-3 rounded-2xl bg-white/5 p-3 text-left hover:bg-white/10"
            >
              <AppIcon meta={p} className="size-10" />
              <span className="min-w-0 flex-1">
                <span className="block truncate font-semibold">{p.title ?? p.name}</span>
                <span className="block truncate text-xs text-ash">
                  {p.name} · {mem(p.memory, lang)}
                </span>
              </span>
              <PlusIcon aria-hidden={true} className="size-4 shrink-0 text-ash" />
            </button>
          </li>
        ))}
        {!list.length && (
          <li className="col-span-3 py-4 text-sm text-ash">
            {s && isExe(q)
              ? t("It is not open. Press Enter to add it by name.", "No está abierta. Pulsa Intro para añadirla por su nombre.")
              : t("There is nothing else to add.", "No hay nada más que añadir.")}
          </li>
        )}
      </ul>
      {!s && hidden > 0 && (
        <button type="button" className="link-u mt-3 cursor-pointer text-sm text-ash" onClick={() => setAll((v) => !v)}>
          {all
            ? t("Show only apps with a window", "Ver solo apps con ventana")
            : t(`Also show ${hidden} processes without a window`, `Ver también ${hidden} procesos sin ventana`)}
        </button>
      )}
    </div>
  );
}

function Block({ title, lead, aside, children }) {
  return (
    <section className="mt-10">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h2 className="wide text-2xl font-semibold">{title}</h2>
          {lead && <p className="mt-1 max-w-3xl text-sm leading-relaxed text-ash">{lead}</p>}
        </div>
        {aside}
      </div>
      {children}
    </section>
  );
}

function Choice({ icon: Icon, title, text, badge, selected, onClick }) {
  return (
    <button
      type="button"
      role="radio"
      aria-checked={selected}
      onClick={onClick}
      style={selected ? { boxShadow: "inset 0 0 0 2px rgb(255 255 255 / 0.7)" } : undefined}
      className={`lift surface flex w-full cursor-pointer items-start gap-4 rounded-2xl p-6 text-left ${selected ? "" : "opacity-60 hover:opacity-90"}`}
    >
      <span className={`grid size-12 shrink-0 place-items-center rounded-2xl ${selected ? "bg-paper text-ink" : "tile text-ash"}`}>
        <Icon aria-hidden={true} className="size-6" strokeWidth={1.75} />
      </span>
      <span className="min-w-0 flex-1">
        <span className="flex flex-wrap items-center gap-2">
          <span className="wide text-lg font-semibold">{title}</span>
          {badge && <span className="rounded-full bg-white/10 px-2 py-0.5 text-xs text-ash">{badge}</span>}
        </span>
        <span className="mt-1 block text-sm leading-relaxed text-ash">{text}</span>
      </span>
      <span className={`mt-1 size-5 shrink-0 rounded-full border-2 ${selected ? "border-paper bg-paper" : "border-white/30"}`} />
    </button>
  );
}

export function GameModeSetup({ settings: c, onChange, hybrid, procs, refreshing, onRefresh, appMeta, onStats }) {
  const t = useT();
  const [extra, setExtra] = useState({});
  const [picking, setPicking] = useState(null); // "freeze" | "games" | null
  const [installed, setInstalled] = useState(null); // juegos instalados: Steam, Epic, Riot, Xbox, GOG y Windows
  const set = (patch) => onChange({ ...c, ...patch });
  useEffect(() => {
    invoke("games_installed")
      .then((r) => setInstalled(r ?? []))
      .catch(() => setInstalled([]));
  }, []);

  // nombre e icono de cada app: lo que está abierto, lo guardado y lo que se va añadiendo
  const meta = useMemo(() => {
    const m = { ...(appMeta ?? {}), ...extra };
    for (const p of procs ?? []) if (p.title) m[p.name.toLowerCase()] = { title: p.title, icon: p.icon };
    return m;
  }, [appMeta, extra, procs]);
  useEffect(() => {
    const missing = [...c.freeze_apps, ...c.games].filter((a) => !meta[a.name.toLowerCase()]);
    if (!missing.length) return;
    invoke("gm_app_meta", { apps: missing })
      .then((r) => r && setExtra((e) => ({ ...e, ...r })))
      .catch(() => {});
  }, [c.freeze_apps, c.games, meta]);

  const freezeKeys = new Set(c.freeze_apps.map((a) => a.name.toLowerCase()));
  const gameKeys = new Set(c.games.map((a) => a.name.toLowerCase()));
  const ram = c.standby?.mode ?? "off";
  const addFreeze = (a) => set({ freeze: true, freeze_apps: [...c.freeze_apps, { name: a.name, path: a.path ?? null }] });
  const addGame = (a) => set({ games: [...c.games, { name: a.name, path: a.path ?? null }] });

  return (
    <div className="mt-2">
      <Block
        title={t("What ZDGE does while you play", "Qué hace ZDGE cuando juegas")}
        lead={t(
          "Toggle each one with a click. When you close the game, everything goes back to how it was.",
          "Activa o apaga cada cosa con un toque. Al cerrar el juego, todo vuelve a como estaba.",
        )}
      >
        <ul className="mt-5 grid grid-cols-2 gap-4">
          {hybrid && (
            <Feature
              icon={CpuIcon}
              title={t("Fast cores for the game", "Núcleos rápidos para el juego")}
              badge={t("Helps the most", "Lo que más ayuda")}
              text={t(
                "Other apps move to the efficiency cores so they do not take power from the game.",
                "Las demás apps se van a los núcleos de ahorro, así no le quitan potencia al juego.",
              )}
              on={!!c.p_cores}
              onChange={(v) => set({ p_cores: v })}
            />
          )}
          <Feature
            icon={ZapIcon}
            title={t("Pause Windows services", "Pausar servicios de Windows")}
            text={t(
              "Search, Windows Update, telemetry and background downloads wait until you finish.",
              "Búsqueda, Windows Update, telemetría y descargas en segundo plano esperan a que acabes.",
            )}
            on={!!c.services_basic}
            onChange={(v) => set({ services_basic: v, ...(v ? {} : { services_aggressive: false }) })}
          >
            {c.services_basic && (
              <div className="mt-5 flex items-center gap-4 rounded-2xl bg-white/5 px-4 py-3">
                <span className="min-w-0 flex-1 text-sm">
                  <span className="font-semibold">{t("More thorough", "Más a fondo")}</span>
                  <span className="block text-ash">
                    {c.services_aggressive
                      ? t(
                          "Also the printer and updaters. You will not be able to print while you play.",
                          "También la impresora y los actualizadores. No podrás imprimir mientras juegas.",
                        )
                      : t(
                          "Also pauses the printer and the Edge and Google updaters.",
                          "Pausa también la impresora y los actualizadores de Edge y Google.",
                        )}
                  </span>
                </span>
                <Switch on={!!c.services_aggressive} onChange={(v) => set({ services_aggressive: v })} label={t("More thorough", "Más a fondo")} />
              </div>
            )}
          </Feature>
          <Feature
            icon={MemoryStickIcon}
            title={t("Free up RAM", "Liberar memoria RAM")}
            text={t(
              "If you are low on free RAM, ZDGE clears what Windows keeps \"just in case\" so there are no stutters.",
              "Si te queda poca RAM libre, ZDGE vacía la que Windows guarda «por si acaso» para que no haya tirones.",
            )}
            on={ram !== "off"}
            onChange={(v) => set({ standby: { ...c.standby, mode: v ? "gaming" : "off" } })}
          />
          <Feature
            icon={RocketIcon}
            title={t("High priority for the game", "Prioridad alta al juego")}
            text={t(
              "Windows serves your game first. Games with anti-cheat are never touched.",
              "Windows atiende antes a tu juego. Los juegos con anticheat no se tocan nunca.",
            )}
            on={!!c.priority}
            onChange={(v) => set({ priority: v })}
          />
        </ul>
      </Block>

      <Block
        title={t("Apps paused while you play", "Apps en pausa mientras juegas")}
        lead={t(
          "They stay still without closing and hand their memory to the game. They come back on their own when you close the game, or right away if you remove them here.",
          "Se quedan quietas sin cerrarse y le dejan su memoria al juego. Vuelven solas al cerrar el juego, o al momento si las quitas de aquí.",
        )}
        aside={<Switch on={!!c.freeze} onChange={(v) => set({ freeze: v })} label={t("Pause apps while you play", "Pausar apps mientras juegas")} />}
      >
        {c.freeze ? (
          <>
            <ul className="mt-5 grid grid-cols-4 gap-3">
              {c.freeze_apps.map((a) => (
                <AppCard
                  key={a.name.toLowerCase()}
                  name={a.name}
                  meta={meta[a.name.toLowerCase()]}
                  onRemove={() => set({ freeze_apps: c.freeze_apps.filter((x) => x.name.toLowerCase() !== a.name.toLowerCase()) })}
                />
              ))}
              {picking !== "freeze" && (
                <li>
                  <button
                    type="button"
                    onClick={() => setPicking("freeze")}
                    className="flex h-full min-h-16 w-full cursor-pointer items-center justify-center gap-2 rounded-2xl border border-dashed border-white/20 p-3 text-sm font-semibold text-ash hover:border-white/40 hover:text-paper"
                  >
                    <PlusIcon aria-hidden={true} className="size-4" />
                    {t("Add app", "Añadir app")}
                  </button>
                </li>
              )}
            </ul>
            {!c.freeze_apps.length && picking !== "freeze" && (
              <p className="mt-3 text-sm text-ash">
                {t(
                  "None yet. Try your browser or apps you do not use while you play.",
                  "Aún no hay ninguna. Prueba con el navegador o apps que no uses mientras juegas.",
                )}
              </p>
            )}
            {picking === "freeze" && (
              <Picker
                procs={procs}
                refreshing={refreshing}
                onRefresh={onRefresh}
                onClose={() => setPicking(null)}
                exclude={(n) => freezeKeys.has(n) || gameKeys.has(n) || ANTICHEAT.test(n)}
                onPick={addFreeze}
                onName={(n) => addFreeze({ name: n })}
                hint={t("Click an app to pause it while you play.", "Toca una app para pausarla mientras juegas.")}
              />
            )}
            <p className="mt-4 flex items-start gap-2 text-sm text-ash">
              <ShieldExclamationPointIcon aria-hidden={true} className="mt-0.5 size-4 shrink-0" strokeWidth={1.75} />
              {t(
                "Do not add the game launcher, the anti-cheat, Discord if you use voice chat, or mouse and keyboard software.",
                "No añadas el launcher del juego, el anticheat, Discord si hablas por voz ni los programas del ratón o el teclado.",
              )}
            </p>
          </>
        ) : (
          <p className="mt-4 text-sm text-ash">{t("Off: no apps are paused.", "Apagado: ninguna app se pausa.")}</p>
        )}
      </Block>

      <Block title={t("When does it turn on?", "¿Cuándo se activa?")}>
        <div role="radiogroup" aria-label={t("When Game Mode turns on", "Cuándo se activa Game Mode")} className="mt-5 grid grid-cols-2 gap-4">
          <Choice
            icon={MonitorIcon}
            title={t("Automatic", "Automático")}
            badge={t("Recommended", "Recomendado")}
            text={t(
              "With all your games and anything else in fullscreen. You do not have to do anything.",
              "Con todos tus juegos y con cualquier otro a pantalla completa. No tienes que hacer nada.",
            )}
            selected={c.trigger !== "library"}
            onClick={() => set({ trigger: "any_fullscreen" })}
          />
          <Choice
            icon={Gamepad2Icon}
            title={t("Only my games", "Solo con mis juegos")}
            text={t("You choose which games turn it on.", "Tú eliges qué juegos lo activan.")}
            selected={c.trigger === "library"}
            onClick={() => set({ trigger: "library" })}
          />
        </div>
        {c.trigger !== "library" && (
          <div className="mt-6">
            <p className="text-sm text-ash">
              {t(
                "Games ZDGE recognizes on your PC. Any other game you open in fullscreen counts too: it notices 3D graphics use and remembers it from then on.",
                "Juegos que ZDGE reconoce en tu PC. También cualquier otro que abras a pantalla completa: lo nota porque usa la tarjeta gráfica en 3D, y desde ese momento lo recuerda.",
              )}
            </p>
            <ul className="mt-4 grid grid-cols-4 gap-3">
              {(installed ?? []).map((g) => (
                <li key={g.name.toLowerCase()} className="flex items-center gap-3 rounded-2xl bg-white/5 p-3">
                  <AppIcon meta={g} className="size-10" />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate font-semibold">{g.title}</span>
                    <span className="block truncate text-xs text-ash">
                      {g.store === "Windows" ? t("Recognized by Windows", "Reconocido por Windows") : g.store}
                    </span>
                  </span>
                </li>
              ))}
              {installed && !installed.length && (
                <li className="col-span-4 text-sm text-ash">
                  {t(
                    "No games installed from Steam, Epic, Riot, Xbox or GOG yet.",
                    "Aún no hay juegos instalados en Steam, Epic, Riot, Xbox o GOG.",
                  )}
                </li>
              )}
            </ul>
          </div>
        )}
        {c.trigger === "library" && (
          <>
            <ul className="mt-5 grid grid-cols-4 gap-3">
              {c.games.map((a) => (
                <AppCard
                  key={a.name.toLowerCase()}
                  name={a.name}
                  meta={meta[a.name.toLowerCase()]}
                  onRemove={() => set({ games: c.games.filter((x) => x.name.toLowerCase() !== a.name.toLowerCase()) })}
                />
              ))}
              {picking !== "games" && (
                <li>
                  <button
                    type="button"
                    onClick={() => setPicking("games")}
                    className="flex h-full min-h-16 w-full cursor-pointer items-center justify-center gap-2 rounded-2xl border border-dashed border-white/20 p-3 text-sm font-semibold text-ash hover:border-white/40 hover:text-paper"
                  >
                    <PlusIcon aria-hidden={true} className="size-4" />
                    {t("Add game", "Añadir juego")}
                  </button>
                </li>
              )}
            </ul>
            {picking === "games" && (installed ?? []).some((g) => !gameKeys.has(g.name.toLowerCase())) && (
              <div className="mt-5">
                <p className="text-sm font-semibold">{t("Your installed games", "Tus juegos instalados")}</p>
                <ul className="mt-3 grid grid-cols-3 gap-2">
                  {installed
                    .filter((g) => !gameKeys.has(g.name.toLowerCase()))
                    .map((g) => (
                      <li key={g.name.toLowerCase()}>
                        <button
                          type="button"
                          onClick={() => {
                            setExtra((e) => ({ ...e, [g.name.toLowerCase()]: { title: g.title, icon: g.icon } }));
                            addGame(g);
                          }}
                          className="lift flex w-full cursor-pointer items-center gap-3 rounded-2xl bg-white/5 p-3 text-left hover:bg-white/10"
                        >
                          <AppIcon meta={g} className="size-10" />
                          <span className="min-w-0 flex-1">
                            <span className="block truncate font-semibold">{g.title}</span>
                            <span className="block truncate text-xs text-ash">
                              {g.store === "Windows" ? t("Recognized by Windows", "Reconocido por Windows") : g.store}
                            </span>
                          </span>
                          <PlusIcon aria-hidden={true} className="size-4 shrink-0 text-ash" />
                        </button>
                      </li>
                    ))}
                </ul>
              </div>
            )}
            {picking === "games" && (
              <Picker
                procs={procs}
                refreshing={refreshing}
                onRefresh={onRefresh}
                onClose={() => setPicking(null)}
                exclude={(n) => gameKeys.has(n) || freezeKeys.has(n) || ANTICHEAT.test(n)}
                onPick={addGame}
                onName={(n) => addGame({ name: n })}
                hint={t("Open the game and click it here, or type its .exe.", "Abre el juego y tócalo aquí, o escribe su .exe.")}
              />
            )}
          </>
        )}
      </Block>

      <button
        type="button"
        onClick={onStats}
        className="lift surface mt-10 flex w-full cursor-pointer items-center gap-4 rounded-2xl p-6 text-left"
      >
        <span className="tile grid size-12 shrink-0 place-items-center rounded-2xl">
          <ChartLineIcon aria-hidden={true} className="size-6" strokeWidth={1.75} />
        </span>
        <span className="min-w-0 flex-1">
          <span className="wide block text-lg font-semibold">{t("How did your sessions go?", "¿Cómo te fue en tus partidas?")}</span>
          <span className="mt-1 block text-sm text-ash">
            {t("FPS, stutters and smoothness for each session, in Stats.", "FPS, tirones y fluidez de cada partida, en Estadísticas.")}
          </span>
        </span>
        <ChevronRightIcon aria-hidden={true} className="size-5 shrink-0 text-ash" />
      </button>
    </div>
  );
}
