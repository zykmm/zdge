"""La tarjeta de actividad: qué hizo Game Mode en la partida, en frases. Parte de ui_server (que lo reexporta): lo compartido se usa como srv.X. GPL-3.0-only."""
import contextlib
import json
import psutil

class _Srv:
    """ui_server, al usarlo (no al importar): así no hay ciclo de importación y los parches de las pruebas a ui_server.X se ven."""

    def __getattr__(self, name):
        import ui_server
        return getattr(ui_server, name)


srv = _Srv()


def _svc(name: str, lang: str = "es") -> str:
    es, en = srv.SERVICE_NAMES.get(name.lower(), (name, name))
    return en if lang == "en" else es


def _svc_b(name: str) -> dict:
    return srv._b(srv._svc(name), srv._svc(name, "en"))


def _app(name: str) -> str:
    return name.rsplit(".", 1)[0] if name.lower().endswith(".exe") else name


def _irq_where(e: dict, lang: str) -> str:
    cpu = str(e.get("cpu", ""))
    if cpu == "default":
        return "como estaba" if lang == "es" else "as it was"
    return f"CPU {cpu}"


def _light_why(e: dict, lang: str) -> str:
    gb = str(e.get("ram_gb", "?"))
    es, en = {"ram": (f"{gb.replace('.', ',')} GB de RAM", f"{gb} GB RAM"),
              "cores": (f"{e.get('cores', '?')} núcleos", f"{e.get('cores', '?')} cores"),
              "hdd": ("disco duro", "hard drive")}, lang == "en"
    return ", ".join(es[r][en] for r in e.get("reasons", []) if r in es)


def _line(e: dict) -> dict | None:
    k, n = e.get("kind"), e.get("name", "")
    g, ap, sv, sve = srv._pretty(n), srv._app(n), srv._svc(n), srv._svc(n, "en")
    text = {
        "start": srv._b(f"{g} detectado: empieza la optimización", f"{g} detected: optimization starts"),
        "ram": srv._b(f"Memoria liberada para el juego: {e.get('mb', 0)} MB", f"Memory freed for the game: {e.get('mb', 0)} MB"),
        "prio": srv._b(f"Prioridad alta para {g}", f"High priority for {g}"),
        "prio_next": srv._b(f"{g} tiene antitrampas: no se toca. La próxima vez que lo abras, Windows le dará prioridad alta",
                        f"{g} has anti-cheat: left alone. Next time you open it, Windows gives it high priority"),
        "prio_launch": srv._b(f"Prioridad alta para {g} (puesta por Windows al abrirlo)",
                          f"High priority for {g} (set by Windows at launch)"),
        "prio_denied": srv._b(f"Windows no dejó subir la prioridad de {g}", f"Windows refused to raise {g}'s priority"),
        "anticheat": srv._b("Juego con antitrampas: no se toca, solo se aparta lo demás",
                        "Anti-cheat game: left untouched, everything else is moved aside"),
        "measure": srv._b("Midiendo tus FPS en segundo plano", "Measuring your FPS in the background"),
        "frames_analyze": srv._b("Analizando los FPS de la partida", "Analysing the match's FPS"),
        "saved": srv._b(f"Partida de {g} guardada: ya aparece en tus sesiones", f"{g} match saved: it's in your sessions now"),
        "app": srv._b(f"{ap} → núcleos de ahorro", f"{ap} → efficiency cores"),
        "frozen": srv._b(f"{ap} en pausa mientras juegas", f"{ap} paused while you play"),
        "resumed": srv._b(f"{ap} vuelve a funcionar (lo quitaste de la lista)", f"{ap} resumed (you removed it from the list)"),
        "voice": srv._b(f"{ap} → núcleos de ahorro (sin tocar su audio)", f"{ap} → efficiency cores (audio untouched)"),
        "svc_wait": srv._b(f"Los servicios se pausan en {e.get('seconds', 0)} s, cuando el antitrampas ya arrancó",
                       f"Services pause in {e.get('seconds', 0)} s, once the anti-cheat is up"),
        "no_admin": srv._b("Sin permisos de administrador: los servicios no se pueden pausar",
                       "No administrator rights: services cannot be paused"),
        "svc_hot": srv._b(f"{sv} gastaba CPU en plena partida: pausado", f"{sve} was using CPU mid-match: paused"),
        "released": srv._b(f"Estás usando {ap}: va a toda velocidad hasta que vuelvas al juego",
                       f"You're using {ap}: full speed until you go back to the game"),
        "svc_back": srv._b(f"Abriste la app de {sv}: su servicio vuelve a funcionar",
                       f"You opened {sve}'s app: its service is running again"),
        "light": srv._b(f"PC modesto ({srv._light_why(e, 'es')}): modo ligero, Game Mode va más a fondo",
                    f"Modest PC ({srv._light_why(e, 'en')}): light mode, Game Mode goes further"),
        "trim": srv._b(f"{e.get('mb', 0)} MB de RAM de {e.get('n', 0)} apps de fondo pasan al juego",
                   f"{e.get('mb', 0)} MB of RAM from {e.get('n', 0)} background apps handed to the game"),
        "timer": srv._b(f"Reloj del sistema a {e.get('ms', 0)} ms (el más exacto en tu PC según zdge bench --timer)",
                    f"System clock at {e.get('ms', 0)} ms (the most precise on your PC per zdge bench --timer)"),
        "irq_next": srv._b(f"Interrupciones de la GPU: siguiente prueba ({srv._irq_where(e, 'es')}). Vale cuando reinicies",
                       f"GPU interrupts: next test ({srv._irq_where(e, 'en')}). Takes effect when you restart"),
        "irq_done": srv._b(f"Interrupciones de la GPU: elegido {srv._irq_where(e, 'es')} por tus partidas. Vale cuando reinicies",
                       f"GPU interrupts: {srv._irq_where(e, 'en')} chosen from your sessions. Takes effect when you restart"),
        "gpu_pref": srv._b(f"{g} usará la tarjeta gráfica rápida desde la próxima vez que lo abras",
                       f"{g} will use the fast graphics card from the next time you open it"),
        "battery": srv._b("Portátil sin cargador: en batería Windows limita la potencia. Enchúfalo para más FPS",
                      "Laptop on battery: Windows limits power. Plug it in for more FPS"),
        "power": srv._b("Modo de energía: máximo rendimiento hasta que cierres el juego",
                    "Power mode: best performance until you close the game"),
        "cpu_awake": srv._b("CPU siempre despierta: los núcleos no duermen hasta que cierres el juego",
                        "CPU kept awake: cores don't sleep until you close the game"),
        "cpu_awake_laptop": srv._b("CPU siempre despierta: en portátiles no se activa, el calor le quitaría velocidad",
                               "CPU kept awake: not used on laptops, the heat would slow it down"),
        "restore": srv._b(f"Juego cerrado: {e.get('processes', 0)} procesos que seguían abiertos y {e.get('services', 0)} servicios"
                      " devueltos a la normalidad",
                      f"Game closed: {e.get('processes', 0)} processes still open and {e.get('services', 0)} services back to normal"),
    }.get(k)
    if k == "svc":
        why = str(e.get("why") or "")
        text = {"stopped": srv._b(f"{sv}: pausado", f"{sve}: paused"),
                "failed": srv._b(f"{sv}: Windows no dejó pausarlo", f"{sve}: Windows refused to pause it"),
                "skipped": srv._b(f"{sv}: se deja en marcha ({why})", f"{sve}: left running ({why})"),
                "idle": srv._b(f"{sv}: ya estaba parado", f"{sve}: already stopped")}.get(e.get("result"))
    if not text:
        return None
    tone = "warn" if k in ("prio_denied", "no_admin", "battery") or e.get("result") == "failed" else         "done" if k in ("restore",) else "ok"
    return {"t": e["t"], "kind": k, "text": text, "tone": tone}


def gm_activity(_a=None):
    """Feed en directo de la sesión (o de la última) y los contadores de las barras de progreso."""
    path = srv.DATA / "activity.jsonl"
    events = []
    with contextlib.suppress(OSError):
        for raw in path.read_text(encoding="utf-8").splitlines():
            with contextlib.suppress(ValueError):
                events.append(json.loads(raw))
    st = srv._read_json(srv.DATA / "status.json")
    active = bool(st) and psutil.pid_exists(st.get("pid", -1))
    svc = [e for e in events if e.get("kind") == "svc"]
    svc_try = [e for e in events if e.get("kind") == "svc_try"]
    total = (svc_try[-1].get("n") if svc_try else None) or next(
        (e.get("n") for e in events if e.get("kind") == "svc_wait"), 0)
    start = next((e for e in events if e.get("kind") == "start"), None)
    current = svc_try[-1]["name"] if svc_try and len(svc_try) > len(svc) else None
    # cada proceso apartado una vez (por pid): el que se pausa después no cuenta doble; sin pid (motor anterior), por línea
    touched = {e.get("pid", f"#{i}"): e for i, e in enumerate(events) if e.get("kind") in ("app", "voice", "frozen")}
    if active and (not start or start["t"] < st.get("started", 0) - 60):
        # motor de una versión anterior: no deja el detalle paso a paso, pero status.json dice lo esencial
        return {"active": True, "game": srv._pretty(st.get("game", "")), "since": st.get("started"), "finished": False,
                "apps": st.get("processes", 0), "frozen": st.get("frozen", 0), "svc_done": 0, "svc_total": 0,
                "svc_stopped": 0, "svc_current": None, "svc_wait_until": None, "svc_legacy": bool(st.get("services")),
                "ram_mb": 0, "items": [], "legacy": True}
    return {
        "active": active, "game": srv._pretty(start["name"]) if start else None, "since": start["t"] if start else None,
        "finished": any(e.get("kind") == "restore" for e in events),
        "apps": len(touched), "app_names": len({e.get("name", "").lower() for e in touched.values()}),
        "frozen": max(0, sum(e.get("kind") == "frozen" for e in events) - sum(e.get("kind") == "resumed" for e in events)),
        "svc_done": len(svc), "svc_total": total, "svc_stopped": sum(e.get("result") == "stopped" for e in svc),
        "svc_current": srv._svc_b(current) if current else None,
        "svc_wait_until": next((e["t"] + e.get("seconds", 0) for e in events if e.get("kind") == "svc_wait"), None),
        "ram_mb": sum(e.get("mb", 0) for e in events if e.get("kind") == "ram"),
        "items": srv._lines([e for e in events[-1500:] if isinstance(e, dict) and "t" in e])[::-1][:150],
    }
