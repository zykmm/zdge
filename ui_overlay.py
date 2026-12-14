"""El aviso del overlay del Monitor y sus arreglos de un clic. Parte de ui_server (que lo reexporta): lo compartido se usa como srv.X. GPL-3.0-only."""
import ctypes
import os
import paths
import secrets
import time
from pathlib import Path

class _Srv:
    """ui_server, al usarlo (no al importar): así no hay ciclo de importación y los parches de las pruebas a ui_server.X se ven."""

    def __getattr__(self, name):
        import ui_server
        return getattr(ui_server, name)


srv = _Srv()


_OVERLAY: dict = {"t": 0.0, "v": None, "env": None, "env_key": None, "env_t": 0.0}


ENV_EVERY = 120  # la comprobación de NVIDIA/MPO/FSO (unos 130 ms de CPU): solo si algo cambió o cada 2 min


def _mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def _overlay_status() -> dict:
    """Lo que el monitor dice del overlay en el juego actual (o el último medido): si se ve encima, si suma latencia y
    qué se puede hacer con un clic. Medido por PresentMon en las partidas, nunca supuesto. Se recalcula cada 5 s."""
    import overlayfix
    now = time.monotonic()
    if srv._OVERLAY["v"] is not None and now - srv._OVERLAY["t"] < 5:
        return srv._OVERLAY["v"]
    e = overlayfix.entry(srv.DATA)
    fixes = overlayfix._read(srv.DATA / "overlay_fixes.json")
    # el entorno (perfil del driver de NVIDIA, MPO, FSO) solo cambia al aplicar o deshacer un arreglo, al medir otra
    # partida o si lo tocas a mano: no se vuelve a leer cada 5 s mientras el monitor está abierto en plena partida
    key = ((e or {}).get("exe"), (e or {}).get("path"), *(srv._mtime(srv.DATA / n) for n in
                                                          ("overlay_fixes.json", "present.json", "present_live.json")))
    if srv._OVERLAY["env"] is None or key != srv._OVERLAY["env_key"] or now - srv._OVERLAY["env_t"] > srv.ENV_EVERY:
        srv._OVERLAY.update(env=overlayfix.env_for(e), env_key=key, env_t=now)
    env = srv._OVERLAY["env"]
    v = srv._overlay_view(overlayfix.diagnose(e, fixes, env), fixes, env, e)
    srv._OVERLAY.update(t=now, v=v)
    return v


def _overlay_view(dg: dict, fixes: dict, env: dict, e: dict | None) -> dict:
    """Texto, tono y botones del aviso del overlay (en los dos idiomas)."""
    g = srv._pretty(dg.get("exe") or "") if dg.get("exe") else ""
    exe = dg.get("exe") or ""
    mpo = fixes.get("_mpo")
    if mpo and env.get("mpo_off"):
        return {"tone": "info", "exe": "_mpo", "fix": "", "action": None, "undo": srv._b("Deshacer", "Undo"),
                "text": srv._b("MPO encendido: reinicia el PC para que se aplique.", "MPO turned on: restart the PC to apply it.")}
    st = dg.get("state")
    hidden = srv._b(f"En {g} el overlay no se ve: el juego usa pantalla completa exclusiva.",
                f"The overlay can't show in {g}: the game uses exclusive fullscreen.")
    if st == "none":
        return {"tone": "info", "exe": "", "fix": "", "action": None, "undo": None,
                "text": srv._b("Juega una partida: ZDGE medirá si el overlay se ve encima del juego.",
                           "Play a match: ZDGE will measure whether the overlay shows over the game.")}
    if st == "hidden" and dg.get("fix"):
        return {"tone": "warn", "exe": exe, "fix": dg["fix"], "undo": None, "text": hidden,
                "action": srv._b("Hacerlo visible", "Make it visible")}
    if st == "hidden":
        return {"tone": "warn", "exe": exe, "fix": "", "action": None, "undo": None,
                "text": srv._b(f"En {g} el overlay no se ve (pantalla completa exclusiva). En los ajustes de vídeo del juego, "
                           "elige «Sin bordes» o «Ventana sin bordes».",
                           f"The overlay can't show in {g} (exclusive fullscreen). In the game's video settings, pick "
                           "“Borderless” or “Borderless window”.")}
    if st == "pending":
        return {"tone": "info", "exe": exe, "fix": "", "action": None, "undo": srv._b("Quitar", "Remove"),
                "text": srv._b(f"Listo para {g}: ciérralo y ábrelo otra vez. En la próxima partida ZDGE comprueba que se ve "
                           "y que va directo a la pantalla.",
                           f"Ready for {g}: close it and open it again. In the next match ZDGE checks that it shows and "
                           "goes straight to the screen.")}
    if st == "failed":
        return {"tone": "warn", "exe": exe, "fix": "", "action": None, "undo": srv._b("Olvidar", "Forget"),
                "text": srv._b(f"En {g} no se puede sin tocar el juego: ZDGE lo dejó como estaba. En los ajustes de vídeo "
                           "del juego, elige «Sin bordes».",
                           f"{g} can't do it without touching the game: ZDGE left it as it was. In the game's video "
                           "settings, pick “Borderless”.")}
    if st == "latency" and dg.get("fix") == "mpo":
        return {"tone": "warn", "exe": exe, "fix": "mpo", "undo": None, "action": srv._b("Encender MPO", "Turn MPO on"),
                "text": srv._b(f"En {g} el overlay se ve, pero con MPO apagado Windows compone la imagen y suma unos ms de "
                           "latencia. Con MPO encendido no. Hay que reiniciar el PC.",
                           f"The overlay shows in {g}, but with MPO off Windows composes the image and adds a few ms of "
                           "latency. With MPO on it doesn't. Needs a PC restart.")}
    if st == "latency" and dg.get("fix") == "windowed":
        return {"tone": "warn", "exe": exe, "fix": "windowed", "undo": None, "action": srv._b("Activar", "Turn on"),
                "text": srv._b(f"{g} usa el modo de ventana antiguo de DirectX, con más latencia. Las optimizaciones para "
                           "juegos en ventana de Windows lo pasan al moderno.",
                           f"{g} uses DirectX's old windowed mode, with more latency. Windows' optimizations for "
                           "windowed games switch it to the modern one.")}
    if st == "composed":
        return {"tone": "info", "exe": exe, "fix": "", "action": None, "undo": None,
                "text": srv._b(f"En {g} el overlay se ve, pero la gráfica no le da un plano propio al juego y suma unos ms. "
                           "En competitivo, quítalo con Ctrl+Mayús+O.",
                           f"The overlay shows in {g}, but the GPU doesn't give the game its own plane, so it adds a few "
                           "ms. For competitive play, hide it with Ctrl+Shift+O.")}
    fx = fixes.get(exe.lower()) or {}
    last = (e or {}).get("last") or {}
    if dg.get("applied") and dg.get("verified"):
        before, now_fps = fx.get("fps_before"), last.get("fps")
        if before and now_fps and now_fps < before * 0.93:
            return {"tone": "warn", "exe": exe, "fix": "", "action": None, "undo": srv._b("Quitar", "Remove"),
                    "text": srv._b(f"En {g} el overlay ya se ve, pero la última partida dio menos FPS ({before:.0f} → {now_fps:.0f}). "
                               "Si se repite, quítalo.",
                               f"The overlay now shows in {g}, but the last match had fewer FPS ({before:.0f} → {now_fps:.0f}). "
                               "If it happens again, remove it.")}
        return {"tone": "ok", "exe": exe, "fix": "", "action": None, "undo": srv._b("Quitar", "Remove"),
                "text": srv._b(f"En {g} el overlay se ve encima y el juego va directo a la pantalla: sin latencia extra.",
                           f"The overlay shows over {g} and the game goes straight to the screen: no extra latency.")}
    return {"tone": "ok", "exe": exe, "fix": "", "action": None, "undo": None,
            "text": srv._b(f"En {g} el overlay se ve encima.", f"The overlay shows over {g}.")}


def overlay_fix(a=None):
    """«Hacerlo visible», «Encender MPO», «Quitar»…: lo hace el motor (ya tiene administrador, sin aviso) o, si no
    está en marcha, zdge.py overlay elevado (un aviso de UAC). Nada cambia con el juego abierto: vale al reabrirlo."""
    a = a or {}
    req = {"id": secrets.token_hex(8), "op": a.get("op"), "fix": a.get("fix") or "", "exe": a.get("exe") or ""}
    req_f, res_f, ack_f = srv.DATA / "overlay.request", srv.DATA / "overlay.result", srv.DATA / "overlay.ack"
    res_f.unlink(missing_ok=True)
    ack_f.unlink(missing_ok=True)
    paths.atomic_json(req_f, req)

    def result():
        r = srv._read_json(res_f)
        return r if isinstance(r, dict) and r.get("id") == req["id"] else None

    def acked() -> bool:
        a2 = srv._read_json(ack_f)
        return isinstance(a2, dict) and a2.get("id") == req["id"]

    svc = srv._read_json(srv.DATA / "service.json") or {}
    r = None
    if svc.get("elevated") and srv._service_running():
        # el motor mira cada vuelta (≤ 2 s); si la recoge, avisa (overlay.ack) y se espera a su resultado aunque tarde
        end, got = time.monotonic() + 6, False
        while time.monotonic() < end and (r := result()) is None:
            if not got and acked():
                got, end = True, time.monotonic() + 60
            time.sleep(0.2)
        if r is None and not got:
            # no la recogió: se retira la petición antes de pedirla con UAC (si el motor la cogió justo ahora, el
            # retirarla falla y se espera a su respuesta en vez de hacerla dos veces)
            try:
                os.replace(req_f, req_f.with_suffix(".mine"))
                paths.atomic_json(req_f, req)
                req_f.with_suffix(".mine").unlink(missing_ok=True)
            except OSError:
                end = time.monotonic() + 60
                while time.monotonic() < end and (r := result()) is None:
                    time.sleep(0.2)
    if r is None:
        h = srv._runas_process(["overlay"])
        if not h:
            req_f.unlink(missing_ok=True)
            return {"ok": False, "error": "uac"}
        try:
            ctypes.windll.kernel32.WaitForSingleObject(h, 60000)
        finally:
            ctypes.windll.kernel32.CloseHandle(h)
        r = result() or {"ok": False, "error": "sin respuesta"}
    res_f.unlink(missing_ok=True)
    ack_f.unlink(missing_ok=True)
    srv._OVERLAY.update(v=None, env=None)  # el arreglo cambió el entorno: se vuelve a leer
    return r
