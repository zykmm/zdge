"""Interfaz gráfica de ZDGE: sirve ui/dist y traduce cada comando de la interfaz a ZDGE.

Ligero a propósito: solo librería estándar + psutil. Escucha en 127.0.0.1 y exige un token aleatorio en cada
petición (ninguna web abierta en el navegador puede mandarle órdenes). Abre la interfaz en una ventana de Edge en modo
app y se apaga solo cuando esa ventana se cierra. El servicio de juego (zdge.py service) es independiente: la interfaz
solo lo configura y lee lo que escribe en data/.
"""
import collections
import contextlib
import ctypes
import hashlib
import json
import os
import queue
import re
import secrets
import socket
import subprocess
import sys
import statistics
import threading
import time
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import paths  # noqa: E402
import rules  # noqa: E402
# lanzado como script (__main__): que `import ui_server` en sus partes (ui_stats, ui_apps...) sea ESTE módulo,
# no una segunda copia con sus propios hilos
sys.modules.setdefault("ui_server", sys.modules[__name__])

DATA = paths.DATA
DIST = ROOT / "ui" / "dist"
UI_SETTINGS = DATA / "ui_settings.json"
TOKEN = os.environ.get("ZDGE_UI_TOKEN") or secrets.token_urlsafe(24)  # ZDGE.exe pasa el suyo por esta variable
EVENTS: list[queue.Queue] = []
LAST_PING = [time.time()]

sys.path.insert(0, str(ROOT))
import appinfo  # noqa: E402
import autostart  # noqa: E402
import bench  # noqa: E402
import frames  # noqa: E402
import matchlog  # noqa: E402
import native  # noqa: E402
import updater  # noqa: E402

VERSION = updater.current_version(ROOT)  # un solo sitio: version.txt del instalador (o native/Cargo.toml)


def emit(event: str, payload) -> None:
    for q in list(EVENTS):
        q.put({"event": event, "payload": payload})


# ---------------------------------------------------------------- sensores baratos
class _Nvml:
    """Uso y temperatura de la GPU NVIDIA por NVML (la DLL del driver): microsegundos, sin lanzar nvidia-smi."""

    def __init__(self):
        self.h = None
        try:
            self.lib = ctypes.WinDLL(r"C:\Windows\System32\nvml.dll")
            if self.lib.nvmlInit_v2() == 0:
                h = ctypes.c_void_p()
                if self.lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(h)) == 0:
                    self.h = h
                    name = ctypes.create_string_buffer(96)
                    self.lib.nvmlDeviceGetName(h, name, 96)
                    self.name = name.value.decode(errors="replace")
        except OSError:
            pass

    def read(self) -> tuple[float | None, float | None]:
        if not self.h:
            return None, None

        class _Util(ctypes.Structure):
            _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]
        u, t = _Util(), ctypes.c_uint()
        util = u.gpu if self.lib.nvmlDeviceGetUtilizationRates(self.h, ctypes.byref(u)) == 0 else None
        temp = t.value if self.lib.nvmlDeviceGetTemperature(self.h, 0, ctypes.byref(t)) == 0 else None
        return util, temp


NVML = _Nvml()


def _cpu_name() -> str | None:
    import winreg
    with contextlib.suppress(OSError):
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
            return winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
    return None


CPU_NAME = _cpu_name()
PING = {"ms": None, "host": "1.1.1.1"}
# Si un servidor no contesta al ping (hay redes y operadores que bloquean el ICMP a 1.1.1.1), se prueba el siguiente; si
# ninguno contesta al ICMP, se mide el saludo TCP al puerto 443 (pasa por casi cualquier cortafuegos).
PING_HOSTS = ("1.1.1.1", "8.8.8.8", "9.9.9.9")


def _icmp():
    """IcmpSendEcho con los tipos declarados: sin argtypes, ctypes corta a 32 bits el HANDLE de IcmpCreateFile y en
    algunos PCs (según dónde caiga ese handle) el ping no funcionaba nunca."""
    ip = ctypes.WinDLL("iphlpapi")
    ip.IcmpCreateFile.restype = ctypes.c_void_p
    ip.IcmpCreateFile.argtypes = []
    ip.IcmpSendEcho.restype = ctypes.c_ulong
    ip.IcmpSendEcho.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ushort, ctypes.c_void_p,
                                ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong]
    h = ip.IcmpCreateFile()
    if not h or h == ctypes.c_void_p(-1).value:
        raise OSError("IcmpCreateFile")
    buf = ctypes.create_string_buffer(64)
    data = ctypes.create_string_buffer(b"zdge", 4)

    def send(host: str) -> int | None:
        addr = int.from_bytes(socket.inet_aton(host), "little")
        if not ip.IcmpSendEcho(h, addr, data, 4, None, buf, len(buf), 1000):
            return None
        status, rtt = int.from_bytes(buf.raw[4:8], "little"), int.from_bytes(buf.raw[8:12], "little")
        return rtt if status == 0 else None  # IP_SUCCESS; lo demás (destino inalcanzable, TTL...) no es un ping
    return send


def _tcp_ping(host: str, port: int = 443) -> int | None:
    t0 = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=1.5):
            return max(1, round((time.perf_counter() - t0) * 1000))
    except OSError:
        return None


def ping_once(send, hosts=PING_HOSTS) -> tuple[int | None, str]:
    """(ms, servidor): el primero que contesta, empezando por el último que funcionó."""
    order = [PING["host"]] + [h for h in hosts if h != PING["host"]]
    if send is not None:
        for host in order:
            with contextlib.suppress(OSError):
                if (ms := send(host)) is not None:
                    return ms, host
    for host in order:
        if (ms := _tcp_ping(host)) is not None:
            return ms, f"{host}:443"
    return None, PING["host"]


PING_IDLE_S = 30  # sin nadie que enseñe el ping (Monitor, overlay, Red) durante esto, no se manda ningún ICMP


def want_ping() -> int | None:
    """El ping actual, y la señal de que alguien lo está enseñando: solo entonces se mide."""
    PING["want"] = time.monotonic()
    return PING["ms"]


def _ping_loop() -> None:
    """ICMP con IcmpSendEcho cada 5 s (lo que hace `ping`, sin abrir un proceso), pero solo mientras el Monitor, el
    overlay o la página Red lo enseñan (want_ping). Antes iba cada 5 s a un servidor de fuera para siempre, con la
    app en la bandeja. El hilo no muere nunca: si falla una vez (red caída, Wi-Fi conectando), lo reintenta."""
    send = None
    with contextlib.suppress(OSError, AttributeError):
        send = _icmp()
    while True:
        if time.monotonic() - PING.get("want", -1e9) > PING_IDLE_S:
            PING["ms"] = None  # nadie mira: ni se mide ni se enseña un valor viejo
            time.sleep(1)
            continue
        try:
            ms, host = ping_once(send)
            PING["ms"] = ms
            PING["host"] = host.split(":")[0] if ms is not None else PING["host"]
        except Exception:  # nada de lo que pase en la red debe dejar la app sin ping para siempre
            PING["ms"] = None
        time.sleep(5)


CPU = {"pct": 0.0}


def _cpu_loop() -> None:
    """Un solo medidor de CPU cada segundo. Antes cada pantalla pedía cpu_percent() por su cuenta y, al medir
    intervalos de milisegundos entre llamadas, salía 0 % casi siempre y de vez en cuando un pico."""
    psutil.cpu_percent(None)
    while True:
        time.sleep(1)
        CPU["pct"] = psutil.cpu_percent(None)


_MONITOR = None


def mon_sample(a=None):
    """Monitor: las muestras desde `since` (una por segundo; sensors.Monitor guarda 15 min y sigue grabando la
    partida aunque la ventana esté tapada por el juego)."""
    global _MONITOR
    import sensors
    if _MONITOR is None:
        _MONITOR = sensors.Monitor(DATA / "live.json", DATA / "live.want", ping=want_ping)
    # osd_on: el overlay puede encenderse o apagarse en partida con Ctrl+Mayús+O; el interruptor del monitor lo sigue
    out = dict(_MONITOR.latest(float((a or {}).get("since") or 0)), osd_on=sensors.osd_prefs()["on"])
    with paths.logged("ui_server.mon_sample"):  # ¿se ve el overlay encima del juego? (nunca tumba el monitor)
        out["overlay"] = _overlay_status()
    return out


def system_stats(_a):
    vm, disk = psutil.virtual_memory(), psutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\")
    gpu, gpu_temp = NVML.read()
    return {"cpu": CPU["pct"], "mem_used": vm.total - vm.available, "mem_total": vm.total,
            "disk_name": os.environ.get("SystemDrive", "C:"), "disk_used": disk.used, "disk_total": disk.total,
            "processes": len(psutil.pids()), "cores": psutil.cpu_count(), "uptime": int(time.time() - psutil.boot_time()),
            "gpu": gpu, "gpu_temp": gpu_temp, "cpu_temp": None, "cpu_name": CPU_NAME,
            "gpu_name": getattr(NVML, "name", None), "ping": want_ping(), "ping_host": PING["host"],
            "sensors": "ok"}


# ---------------------------------------------------------------- configuración de ZDGE <-> ajustes de la interfaz
DETECTION = {"check_ms": 1500, "start_delay_ms": 2500, "rescan_secs": 5, "freeze_after_ms": 1500,
             "unfreeze_after_ms": 800, "explorer_close_secs": 3, "explorer_restore_secs": 2}


def _cfg() -> dict:
    return json.loads(paths.ensure_config().read_text(encoding="utf-8-sig"))


def _save_cfg(cfg: dict) -> None:
    paths.ensure_config().write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")


def _settings() -> dict:
    cfg = _cfg()
    s = json.loads(UI_SETTINGS.read_text(encoding="utf-8")) if UI_SETTINGS.exists() else {}
    games = [{"name": n, "path": ""} for n in cfg.get("targets", [])]
    return {
        # el botón de encender/apagar de la app y de la bandeja (autostart.is_off)
        "enabled": not autostart.is_off(),
        "trigger": s.get("trigger", "any_fullscreen"),
        "games": s.get("games", games),
        "profiles": s.get("profiles", []),
        "freeze": s.get("freeze", bool(cfg.get("suspend"))),
        "freeze_apps": s.get("freeze_apps", [{"name": n, "path": ""} for n in cfg.get("suspend", [])]),
        "priority": s.get("priority", bool(cfg.get("touch_game"))),
        "p_cores": cfg.get("isolate", True),
        "compare": bool(cfg.get("compare")),
        "cpu_awake": bool(cfg.get("cpu_awake")),
        "rules": rules.clean(cfg.get("game_rules")),  # reglas por juego  # modo comparación: con y sin ZDGE, partida a partida
        "services_basic": bool(cfg.get("hibernate_services", True)),
        # "Más a fondo" = modo ligero en TODOS los PCs (light_mode "on"). Apagado = "auto": solo en los PCs modestos.
        "services_aggressive": bool(cfg.get("aggressive_services")) or cfg.get("light_mode", "auto") == "on",
        "detection": {**DETECTION, **s.get("detection", {}), "check_ms": _check_ms(cfg)},
    }


SAFE = ["WSearch", "DoSvc", "wuauserv", "UsoSvc", "BITS", "WerSvc", "DiagTrack", "MapsBroker", "InventorySvc"]


def _apply_settings(s: dict) -> None:
    """Ajustes de la interfaz -> config.json de ZDGE (el servicio lo vuelve a leer en cuanto cambia)."""
    cfg = _cfg()
    was_paused = list(cfg.get("suspend", []))
    names = [g["name"] for g in s.get("games", [])]
    cfg["targets"] = names
    cfg["trigger"] = "library" if s.get("trigger") == "library" else "any_fullscreen"  # el motor lo lee de aquí
    cfg["isolate"] = bool(s.get("p_cores", True))
    cfg["compare"] = bool(s.get("compare"))
    cfg["cpu_awake"] = bool(s.get("cpu_awake"))
    cfg["game_rules"] = rules.clean(s.get("rules"))
    cfg["suspend"] = [a["name"] for a in s.get("freeze_apps", [])] if s.get("freeze") else []
    cfg["touch_game"] = sorted({*names, "javaw.exe", "java.exe"}) if s.get("priority") else []
    cfg["hibernate_services"] = SAFE if s.get("services_basic") else []
    cfg["aggressive_services"] = bool(s.get("services_aggressive"))
    # apagado = "auto" (los PCs modestos lo siguen teniendo), no "off": apagarlo del todo solo editando config.json
    cfg["light_mode"] = "on" if cfg["aggressive_services"] else "auto"
    # «Liberar memoria RAM» (vaciar la lista Standby) se quitó: no hay medida que diga que ayuda y Windows la vuelve a
    # llenar enseguida; vaciarla obliga a releer del disco lo que ya estaba en memoria
    for k in ("purge_standby", "standby_list_mb", "standby_free_below_mb"):
        cfg.pop(k, None)
    with contextlib.suppress(TypeError, ValueError):
        cfg["poll_seconds"] = min(30.0, max(0.5, float(s.get("detection", {}).get("check_ms", 2000)) / 1000))
    _save_cfg(cfg)
    keep = {k: s[k] for k in ("trigger", "games", "profiles", "freeze", "freeze_apps", "priority",
                              "detection") if k in s}
    DATA.mkdir(parents=True, exist_ok=True)
    UI_SETTINGS.write_text(json.dumps(keep, indent=1), encoding="utf-8")
    _resume_removed(was_paused, cfg["suspend"])


def _resume_removed(old: list[str], new: list[str]) -> int:
    """Quitaste una app de "Pausar mientras juegas" en plena partida: vuelve a funcionar ya, sin esperar al motor.
    Solo se reanudan los procesos que la sesión dejó en pausa (session_state.json), comprobando que el pid sigue
    siendo el mismo proceso. El motor hace lo mismo al releer config.json; reanudar dos veces no hace nada."""
    gone = {n.lower() for n in old} - {n.lower() for n in new}
    state = _read_json(DATA / "session_state.json") if gone else None
    n, table = 0, native.procs() if state else {}
    for pid, r in (state or {}).items():
        if not r.get("suspended") or str(r.get("name", "")).lower() not in gone:
            continue
        with contextlib.suppress(psutil.Error, ValueError):
            q = table.get(int(pid))  # identidad comprobada sin abrir: un pid reutilizado (un juego) no se abre
            if q is None or abs(q.ctime - r.get("ctime", 0)) > 0.01:
                continue
            p = psutil.Process(int(pid))
            if abs(p.create_time() - r.get("ctime", 0)) <= 0.01:
                p.resume()
                n += 1
    return n


def _elevate_target(args: list[str]) -> tuple[str, str]:
    """Qué se eleva: ZDGE.exe --zdge ... (el aviso de UAC dice «ZDGE», con su icono) o, desde el código fuente sin
    ZDGE.exe, pythonw zdge.py ..."""
    app = ROOT / "ZDGE.exe"
    if app.is_file():
        return str(app), " ".join(f'"{a}"' for a in ["--zdge", *args])
    exe = Path(sys.executable).with_name("pythonw.exe")
    exe = exe if exe.exists() else Path(sys.executable)
    # list2cmdline: las reglas de CommandLineToArgvW (comillas y barras invertidas), no comillas a mano: un argumento
    # que acabe en \ o lleve " no se convierte en otros argumentos en el proceso con administrador
    return str(exe), subprocess.list2cmdline([str(ROOT / "zdge.py"), *map(str, args)])


def _check_ms(cfg: dict) -> int:
    """poll_seconds de config.json para la interfaz, con los mismos límites que el motor (gamemode.poll_seconds)."""
    try:
        v = float(cfg.get("poll_seconds", 2))
    except (TypeError, ValueError):
        v = 2.0
    return int((2.0 if v != v else min(30.0, max(0.5, v))) * 1000)


def _runas(args: list[str]) -> bool:
    """Lanza `zdge.py ...` elevado (aviso de UAC, sin ninguna ventana). True si el usuario aceptó."""
    exe, params = _elevate_target(args)
    r = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, str(ROOT), 0)
    return r > 32


_TASK = {"at": None, "xml": ""}  # la tarea programada leída con schtasks, guardada un rato
TASK_TTL = 600  # s: la tarea solo cambia al instalar o actualizar, y eso borra esta copia


def _task_xml_cached() -> str:
    """La tarea «ZDGE» con un solo schtasks.exe cada 10 min. Antes eran dos cada 4 s (unos 900 procesos por hora) con
    la app en la bandeja, también en plena partida: cada proceso nuevo despierta a Defender y al antitrampas."""
    now = time.monotonic()
    if _TASK["at"] is None or now - _TASK["at"] > TASK_TTL:
        _TASK["xml"], _TASK["at"] = autostart.task_xml(), now
    return _TASK["xml"]


def _task_forget() -> None:
    _TASK["at"] = None


def _task_ok() -> bool:
    """Como autostart.task_current(), sin lanzar schtasks.exe en cada vuelta."""
    xml = _task_xml_cached()
    return "--engine" in xml and "LogonTrigger" not in xml


KEEP_ENGINE_SECS = 30  # encender con el botón arranca el motor al momento (gm_power): esto solo vigila


def _keep_engine() -> None:
    """Lo que hace ZDGE.exe mientras está abierto: Game Mode instalado, al día y en marcha.
    - Primera vez (o versión vieja de la tarea): se instala; único aviso de UAC, y ya queda activo para siempre.
    - Al abrir la app, o al encenderlo con el botón: se arranca si no está en marcha. Apagado con el botón, no.
      Si lo cierras con «Finalizar tarea» con la app abierta, no se vuelve a lanzar hasta que la abras de nuevo.
    - Deshabilitado y con una partida a medias sin restaurar: se lanza un momento para dejarlo todo como estaba."""
    app, asked, was_on, fixed = ROOT / "ZDGE.exe", False, None, False
    while True:
        with paths.logged("ui_server._keep_engine"):
            if autostart.registered() is None:
                pass  # First installation is an explicit action in the original UI.
            elif not _task_ok():
                # instalado sin permiso para el Programador de tareas (PC con políticas): se lanza el motor directo
                if not _task_xml_cached() and not autostart.is_off() and not _service_running() and app.exists() \
                        and was_on is None:
                    subprocess.Popen([str(app), "--engine"], cwd=ROOT, creationflags=subprocess.CREATE_NO_WINDOW)
                    was_on = True
            else:
                if app.exists():
                    autostart.register(app)  # corrige la ruta si moviste la carpeta; respeta «Deshabilitado»
                on, running = not autostart.is_off(), _service_running()
                if not running and (on and was_on is not True or not on and was_on is None and _leftovers()):
                    autostart.start_task()
                elif on and running and not fixed:
                    fixed = True  # un motor de antes de esta versión no sabe reiniciarse solo al actualizar ZDGE
                    st = gm_status()
                    if st["outdated"] and not st["active"]:
                        autostart.end_task()
                        time.sleep(1)
                        autostart.start_task()
                was_on = on
        time.sleep(KEEP_ENGINE_SECS)


def _leftovers() -> bool:
    return any((DATA / f).exists() for f in ("session_state.json", "hibernated_services.json"))


def gm_open_taskmgr(_a=None):
    """Administrador de tareas en «Aplicaciones de arranque», donde se habilita o deshabilita ZDGE."""
    ctypes.windll.shell32.ShellExecuteW(None, "open", "taskmgr.exe", "/0 /startup", None, 1)
    return True


def _service_running() -> bool:
    return paths.engine_running()


def _read_json(p: Path):
    with contextlib.suppress(OSError, ValueError):
        return json.loads(p.read_text(encoding="utf-8-sig"))
    return None


def _engine_outdated(running: bool, svc: dict) -> bool:
    """El Game Mode en marcha arrancó antes de la última actualización de ZDGE: sigue con el código viejo y no cuenta
    a la interfaz lo que hace. Las versiones viejas no escriben service.json, así que su ausencia también lo delata."""
    if not running:
        return False
    since = svc.get("since")
    if not since or not psutil.pid_exists(svc.get("pid", -1)):
        return True
    with contextlib.suppress(psutil.Error):  # el código se carga al arrancar el proceso, no al empezar a vigilar
        since = min(since, psutil.Process(svc["pid"]).create_time())
    with contextlib.suppress(OSError, ValueError):
        return since < autostart.code_mtime(ROOT)
    return False


def gm_status(_a=None):
    st, svc = _read_json(DATA / "status.json"), _read_json(DATA / "service.json") or {}
    active = bool(st) and psutil.pid_exists(st.get("pid", -1))
    vm = psutil.virtual_memory()
    running = _service_running()
    phase = None
    if active and st.get("game"):  # partida, lobby o carga: lo dice el log del juego (Fortnite, Valorant...)
        with contextlib.suppress(OSError, ValueError):
            now = matchlog.current(st["game"], _installed_paths().get(st["game"].lower(), ""))
            if now and now["since"] >= st.get("started", 0) - 60:  # del log de ESTA sesión
                phase = now["state"]
    installed = autostart.registered() is not None
    return {"installed": installed, "enabled": installed and not autostart.is_off(), "running": running,
            "autostart": autostart.enabled(),
            "outdated": _engine_outdated(running, svc), "active": active,
            "game": st.get("game") if active else None, "phase": phase,
            "game_name": _pretty(st["game"]) if active else None,
            "processes": st.get("processes", 0) if active else 0, "frozen": st.get("frozen", 0) if active else 0,
            "applied": ["services"] if active and st.get("services") else [],
            "elevated": bool(svc.get("elevated")), "free_mb": vm.available // 2**20, "crash": _engine_crash(running),
            "retired": _retired()}


CRASH_SHOW_S = 6 * 3600


def _retired() -> dict | None:
    """El motor deshizo ajustes permanentes de una versión anterior (retire.py): si alguno pide reiniciar, se dice
    hasta que Windows arranque de nuevo."""
    r = _read_json(DATA / "retired.json")
    with contextlib.suppress(TypeError, ValueError, AttributeError):
        if r and r.get("reboot") and float(r["t"]) > psutil.boot_time():
            return {"t": float(r["t"]), "done": [str(x) for x in r.get("done") or []]}
    return None


def _engine_crash(running: bool) -> dict | None:
    """El motor se cerró por un fallo (ZDGE.exe lo restauró y lo volvió a lanzar, o se rindió tras varios): la app lo
    dice en vez de quedarse callada. Se enseña unas horas; si el motor vuelve a estar en marcha, solo el aviso suave."""
    c = _read_json(DATA / "engine_crash.json")
    if not isinstance(c, dict):
        return None
    with contextlib.suppress(TypeError, ValueError):
        if time.time() - float(c.get("t") or 0) <= CRASH_SHOW_S:
            return {"t": float(c["t"]), "n": int(c.get("n") or 1), "gave_up": bool(c.get("gave_up")) and not running}
    return None


def gm_state(_a=None):
    try:
        hybrid = len(set(native.cpu_efficiency_classes().values())) > 1
    except OSError:
        hybrid = False
    s = _settings()
    return {"settings": s, "status": gm_status(),
            "apps": _apps_meta(s.get("games", []) + s.get("freeze_apps", [])),
            "autostart": autostart.registered() is not None, "hybrid": hybrid,
            "total_ram_mb": psutil.virtual_memory().total // 2**20}


def gm_apply(a):
    """Guarda los ajustes. Encender/apagar va aparte: gm_power (interruptor de la app y de la bandeja)."""
    _apply_settings(a.get("settings") or {})
    return {"settings": _settings(), "status": gm_status(), "warning": None}


def gm_power(a=None):
    """El botón de encender/apagar Game Mode (app y bandeja). Apagado: el motor lo deja todo como estaba y se cierra
    en unos segundos (zdge.py stop_when). Encendido: se arranca ya, sin esperar a _keep_engine."""
    on = bool((a or {}).get("on"))
    autostart.set_off(not on)
    if on:
        if autostart.registered() is None:
            return gm_install()
        if not _service_running():
            app = ROOT / "ZDGE.exe"
            _task_forget()  # el usuario lo pide ahora: se lee la tarea de verdad
            if _task_ok() or _task_xml_cached():
                autostart.start_task()
            elif app.exists():  # instalado sin el Programador de tareas (PC con políticas): el motor directo
                subprocess.Popen([str(app), "--engine"], cwd=ROOT, creationflags=subprocess.CREATE_NO_WINDOW)
    return gm_status()


def gm_install(_a=None):
    _task_forget()  # la instalación crea o cambia la tarea programada
    if not (ROOT / "ZDGE.exe").is_file():
        raise RuntimeError("ZDGE.exe is missing / Falta ZDGE.exe. Install a release or build the desktop app.")
    if native.is_admin() or _runas(["install"]):
        if native.is_admin():
            _run_zdge(["install"])
        return {"requested": True}
    # sin la contraseña de administrador (PC del trabajo o de la escuela): ZDGE se instala igual, con los permisos del
    # usuario; el motor se salta solo lo que necesita administrador
    if _run_zdge(["install"]) != 0:
        raise RuntimeError("Windows did not allow it / Windows no lo permitió.")
    return {"requested": True, "limited": True}


def _run_zdge(args: list[str]) -> int:
    """`zdge.py ...` con los permisos de esta interfaz, sin ventanas."""
    r = subprocess.run([sys.executable, "-B", str(ROOT / "zdge.py"), *args], cwd=ROOT, capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW, timeout=120)
    return r.returncode


NET_SERVICES = ("wuauserv", "bits", "dosvc", "usosvc")  # lo que descarga (y sube) por tu conexión sin pedirlo


def _flag(name: str):
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / name).write_text("1", encoding="utf-8")
    time.sleep(1.5)
    return gm_status()


PRETTY = {"fortniteclient": "Fortnite", "valorant": "Valorant", "left4dead2": "Left 4 Dead 2", "javaw": "Minecraft",
          "cs2": "Counter-Strike 2", "r5apex": "Apex Legends", "overwatch": "Overwatch 2", "rocketleague": "Rocket League"}


def _pretty(exe: str) -> str:
    base = exe.rsplit(".", 1)[0].replace("-Win64-Shipping", "").replace("_", " ")
    return PRETTY.get(base.lower().replace(" ", ""), base)


REPORTS = DATA / "reports"
NOT_HOGS = {"system", "dwm.exe", "audiodg.exe", "csrss.exe", "idle", "registry", "secure system"}
_TELEMETRY = re.compile(r"^\s+([\d.]+) %\s+\d+\s+(\S.*?\.exe)(?: \[([^\]]+)\])?")


# ---------------------------------------------------------------- lo que ZDGE va haciendo, en palabras sencillas
SERVICE_NAMES = {  # nombre del servicio -> (español, inglés)
    "wsearch": ("Búsqueda de Windows", "Windows Search"), "dosvc": ("Optimización de distribución", "Delivery Optimization"),
    "wuauserv": ("Windows Update", "Windows Update"), "usosvc": ("Orquestador de actualizaciones", "Update Orchestrator"),
    "bits": ("Descargas en segundo plano (BITS)", "Background downloads (BITS)"),
    "wersvc": ("Informes de errores", "Error Reporting"), "diagtrack": ("Telemetría de Microsoft", "Microsoft telemetry"),
    "mapsbroker": ("Mapas sin conexión", "Offline Maps"), "inventorysvc": ("Inventario de apps", "App Inventory"),
    "sysmain": ("SysMain (precarga de apps)", "SysMain (app prefetch)"),
    "cdpsvc": ("Dispositivos conectados", "Connected Devices"), "pcasvc": ("Asistente de compatibilidad", "Compatibility Assistant"),
    "edgeupdate": ("Actualizador de Edge", "Edge updater"), "edgeupdatem": ("Actualizador de Edge", "Edge updater"),
    "gupdate": ("Actualizador de Google", "Google updater"), "gupdatem": ("Actualizador de Google", "Google updater"),
    "spooler": ("Cola de impresión", "Print Spooler"), "storsvc": ("Servicio de almacenamiento", "Storage Service"),
}


def _b(es: str, en: str) -> dict:
    """Texto en los dos idiomas: la interfaz elige el suyo (español o inglés)."""
    return {"es": es, "en": en}


# ---------------------------------------------------------------- "Revisar mi PC": comprobaciones reales, una a una
SCAN = {"running": False, "steps": [], "done": False}
SCAN_STEPS = ["pc", "apps", "cores", "services", "ram", "clean", "games", "service"]


def gm_read_log(_a=None):
    p = DATA / "zdge.log"
    return p.read_text(encoding="utf-8", errors="replace")[-20000:] if p.exists() else ""


PROTECTED = set(
    "system,registry,idle,secure system,memcompression,smss.exe,csrss.exe,wininit.exe,winlogon.exe,services.exe,"
    "lsass.exe,lsaiso.exe,svchost.exe,dwm.exe,fontdrvhost.exe,sihost.exe,ctfmon.exe,audiodg.exe,conhost.exe,"
    "taskmgr.exe,explorer.exe,msedgewebview2.exe,python.exe,pythonw.exe,zdge.exe".split(","))  # ZDGE no se pausa a sí mismo


ICON_PATHS: dict[str, list[str]] = {}  # id del icono -> fuentes (solo rutas que la propia interfaz ha listado)
PRETTY_EXACT = {"osu!": "osu!", "javaw": "Minecraft", "robloxplayerbeta": "Roblox", "r5apex": "Apex Legends",
                "r5apex_dx12": "Apex Legends", "tslgame": "PUBG: Battlegrounds", "cs2": "Counter-Strike 2",
                "gta5": "Grand Theft Auto V", "gta5_enhanced": "Grand Theft Auto V", "rdr2": "Red Dead Redemption 2",
                "league of legends": "League of Legends", "fortniteclient-win64-shipping": "Fortnite",
                "valorant-win64-shipping": "Valorant"}


APP_PATHS = DATA / "app_paths.json"  # nombre del .exe -> ruta: dónde se vio abierta cada app o dónde está instalada


_INSTALLED: list = [0.0, []]


# ---------------------------------------------------------------- historial: lo que ZDGE cambió y se puede deshacer

_CLEAN = {"at": 0.0, "items": []}  # último escaneo de Limpieza: «Limpiar» lo reutiliza en vez de volver a medir
_CLEAN_LOCK = threading.Lock()
CLEAN_FRESH_S = 15 * 60


# ---------------------------------------------------------------- apps instaladas: desinstalar por peso y quitar restos


ISOLATE = ("app", "voice", "frozen")


def history_list(_a=None):
    """Lo que ZDGE hizo en las últimas sesiones de juego, en palabras: cada cambio y su restauración al cerrar el juego.
    No hay 'arreglos' permanentes que deshacer: todo se deshace solo."""
    out = []
    path = DATA / "activity.jsonl"
    if path.exists():
        events = []
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines()[-4000:]:
            with contextlib.suppress(ValueError):
                events.append(json.loads(line))
        out = [x for x in _lines([e for e in events if isinstance(e, dict) and "t" in e]) if x["kind"] != "measure"]
    return out[::-1][:150]


OPEN_HOSTS = ("https://github.com/zykmm/zdge",)


def open_url(a):
    """Solo abre enlaces del propio proyecto: nadie puede usar la interfaz para lanzar otras URL."""
    url = str(a.get("url", ""))
    if url.startswith(OPEN_HOSTS):
        os.startfile(url)


# ---------------------------------------------------------------- actualizaciones (updater.py)

UPDATE = {"state": "", "pct": 0, "error": ""}  # "" | downloading | starting | error
_UPDATE_LOCK = threading.Lock()


def update_check(a=None):
    info = updater.check(ROOT, DATA, force=bool((a or {}).get("force")))
    return {**info, **UPDATE}


def update_install(_a=None):
    """Descarga y verifica en segundo plano (puede tardar más que una petición); avisa por update://progress."""
    if not _UPDATE_LOCK.acquire(blocking=False):
        return dict(UPDATE)
    info = updater.check(ROOT, DATA)
    if not info.get("available"):
        _UPDATE_LOCK.release()
        raise RuntimeError("No update available / No hay ninguna actualización.")

    def work():
        def set_(**kw):
            UPDATE.update(kw)
            emit("update://progress", dict(UPDATE))
        try:
            set_(state="downloading", pct=0, error="")
            exe = updater.download(info, DATA / "update",
                                   lambda got, total: set_(pct=round(100 * got / total) if total else 0))
            set_(state="starting", pct=100)
            if not updater.run_setup(exe):
                set_(state="error", error="cancelled")
        except Exception as e:
            set_(state="error", error=str(e))
        finally:
            _UPDATE_LOCK.release()
    threading.Thread(target=work, daemon=True).start()
    return {"state": "downloading", "pct": 0, "error": ""}


# partes de ui_server en sus propios módulos (usan lo compartido como ui_server.X)
from ui_overlay import _OVERLAY, ENV_EVERY, _mtime, _overlay_status, _overlay_view, overlay_fix  # noqa: E402,F401
from ui_stats import TIMELINES, COMMON_CAPS, _gone, _hogs_by_csv, gamemode_reactive, zdge_stats, _detect_cap, _game_limit_now, _phases, zdge_timeline  # noqa: E402,F401
from ui_activity import _svc, _svc_b, _app, _irq_where, _light_why, _line, gm_activity  # noqa: E402,F401
from ui_scan import _scan_step, _scan_run, pc_scan_start, pc_scan_status  # noqa: E402,F401
from ui_apps import _window_pids, _app_meta, _remember_paths, _game_dirs, _find_installed, _installed, _installed_icons, _installed_paths, games_installed, game_play, _apps_meta, gm_list_processes, cleanup_preview, cleanup_apply, _cleanup_apply, _SHELLEXECUTEINFOW, _runas_process, _clean_elevated, _icon_url, apps_list, apps_uninstall, apps_status, _isolated, _services, _group, _lines, apps_remove_leftovers  # noqa: E402,F401
from ui_net import net_status, net_in_game, _net_item, net_apply, net_undo, _probe, net_test  # noqa: E402,F401


COMMANDS = {
    "update_check": update_check,
    "update_install": update_install,
    "system_stats": system_stats,
    "app_version": lambda a: VERSION,
    "open_url": open_url,
    "gm_get_state": gm_state,
    "gm_get_status": gm_status,
    "gm_apply": gm_apply,
    "gm_install": gm_install,
    "gm_power": gm_power,
    "mon_sample": mon_sample,
    "overlay_fix": overlay_fix,
    "net_status": net_status,
    "net_apply": net_apply,
    "net_undo": net_undo,
    "net_test": net_test,
    "gm_open_taskmgr": gm_open_taskmgr,
    "gm_stop_now": lambda a: _flag("stop.flag"),
    "gm_unfreeze_now": lambda a: _flag("unfreeze.flag"),
    "zdge_stats": zdge_stats,
    "zdge_timeline": zdge_timeline,
    "gm_activity": gm_activity,
    "pc_scan_start": pc_scan_start,
    "pc_scan_status": pc_scan_status,
    "gm_read_log": gm_read_log,
    "gm_list_processes": gm_list_processes,
    "gm_app_meta": lambda a: _apps_meta(a.get("apps") or []),
    "games_installed": games_installed,
    "game_play": game_play,
    "history_list": history_list,
    "cleanup_preview": cleanup_preview,
    "cleanup_apply": cleanup_apply,
    "apps_list": apps_list,
    "apps_uninstall": apps_uninstall,
    "apps_status": apps_status,
    "apps_remove_leftovers": apps_remove_leftovers,
}


LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # silencioso: nada de consola
        pass

    def _local_host(self) -> bool:
        """Contra DNS rebinding: una web maliciosa que apunte su dominio a 127.0.0.1 manda su propio Host."""
        host = (self.headers.get("Host") or "").lower()
        port = self.server.server_address[1]
        return any(host == f"{h}:{port}" for h in LOCAL_HOSTS)

    def _token(self) -> str:
        if t := self.headers.get("X-ZDGE"):
            return t
        q = self.path.partition("?")[2]
        return next((v for k, _, v in (p.partition("=") for p in q.split("&")) if k == "t"), "")

    def _ok(self) -> bool:
        if self._local_host() and secrets.compare_digest(self._token(), TOKEN):
            return True
        self.send_error(403)
        return False

    def _json(self, code: int, obj) -> None:
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if not self._ok():
            return
        LAST_PING[0] = time.time()
        if self.path == "/ping":
            return self._json(200, {"result": True})
        if not self.path.startswith("/invoke/"):
            return self.send_error(404)
        cmd = self.path[len("/invoke/"):]
        size = int(self.headers.get("Content-Length") or 0)
        if size > 1 << 20:
            return self.send_error(413)
        try:
            args = json.loads(self.rfile.read(size) or b"{}")
        except ValueError:
            return self.send_error(400)
        fn = COMMANDS.get(cmd)
        if fn is None or not isinstance(args, dict):
            return self._json(404, {"error": f"unknown command: {cmd}"})
        try:
            self._json(200, {"result": fn(args)})
        except Exception as e:  # el error llega a la interfaz como texto, igual que con Tauri
            self._json(500, {"error": str(e) or type(e).__name__})

    def do_GET(self):
        path = self.path.split("?")[0]
        if path.startswith("/icon/"):
            if not self._ok():
                return
            sources = ICON_PATHS.get(path[len("/icon/"):].removesuffix(".png"))
            png = appinfo.best_icon(sources, DATA / "icons") if sources else None
            if not png:
                return self.send_error(404)
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(png)))
            self.send_header("Cache-Control", "max-age=86400")
            self.end_headers()
            self.wfile.write(png)
            return
        if path == "/events":
            if not self._ok():
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            q: queue.Queue = queue.Queue()
            EVENTS.append(q)
            try:
                while True:
                    try:
                        msg = q.get(timeout=15)
                        self.wfile.write(f"data: {json.dumps(msg)}\n\n".encode())
                    except queue.Empty:
                        self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
            except OSError:
                pass
            finally:
                EVENTS.remove(q)
            return
        if not self._local_host():
            return self.send_error(403)
        f = (DIST / path.lstrip("/")).resolve()
        if path == "/" or not f.is_file() or DIST.resolve() not in f.parents:
            f = DIST / "index.html"
            if not self._ok():  # la página lleva el token dentro: solo se entrega a quien ya lo tiene
                return
        body = f.read_bytes()
        if f.name == "index.html":
            body = body.replace(b"<head>", f"<head><script>window.__ZDGE_TOKEN='{TOKEN}'</script>".encode(), 1)
        ctype = {".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css",
                 ".svg": "image/svg+xml", ".png": "image/png", ".webp": "image/webp", ".jpg": "image/jpeg",
                 ".woff2": "font/woff2", ".woff": "font/woff", ".ttf": "font/ttf"}.get(f.suffix, "application/octet-stream")
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store" if f.name == "index.html" else "max-age=31536000")
        self.end_headers()
        self.wfile.write(body)


def _edge() -> str | None:
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
        p = Path(base or "") / "Microsoft" / "Edge" / "Application" / "msedge.exe"
        if p.exists():
            return str(p)
    return None


def main(open_window: bool = True, port: int = 0, watchdog: bool = False, api_only: bool = False) -> None:
    """api_only: solo datos (/invoke, /events, /icon) para la ventana nativa de ZDGE; no hace falta ui/dist."""
    if not api_only and not (DIST / "index.html").exists():
        sys.exit("Falta ui/dist: compila la interfaz con `npm run build` dentro de ui/.")
    # la interfaz no debe competir con un juego: núcleos de fondo, prioridad baja y EcoQoS
    me = psutil.Process()
    with contextlib.suppress(psutil.Error, OSError):
        eff = native.cpu_efficiency_classes()
        slow = [c for c, e in eff.items() if e != max(eff.values())]
        if slow:
            me.cpu_affinity(slow)
        me.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
        native.set_eco_qos(me.pid, True)
    threading.Thread(target=_cpu_loop, daemon=True).start()
    threading.Thread(target=_ping_loop, daemon=True).start()
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.daemon_threads = True
    url = f"http://127.0.0.1:{srv.server_address[1]}/?t={TOKEN}"
    if sys.stdout:  # con pythonw (lanzado por ZDGE.exe) no hay consola
        print(url, flush=True)
    if open_window:
        edge = _edge()
        profile = DATA / "ui-profile"  # perfil propio: no mezcla cookies ni extensiones con tu Edge
        args = [f"--app={url}", f"--user-data-dir={profile}", "--window-size=1440,900", "--no-first-run",
                "--disable-extensions", "--disable-background-networking"]
        if edge:
            subprocess.Popen([edge, *args])
        else:
            os.startfile(url)
    if watchdog:  # abierto desde ZDGE.exe (la app de verdad, no una prueba)
        threading.Thread(target=_keep_engine, daemon=True).start()
    if open_window or watchdog:

        # Desde ZDGE.exe, la señal es que ZDGE.exe siga vivo: con la ventana escondida la página está dormida (no
        # gasta CPU) y no manda /ping, y eso no significa que se haya cerrado. En el navegador, el /ping de la página.
        parent = None
        if watchdog:
            with contextlib.suppress(psutil.Error, AttributeError):
                parent = psutil.Process().parent()
                if parent is None or not parent.name().lower().startswith("zdge"):
                    parent = None

        def _watchdog():
            while True:
                time.sleep(5)
                if parent is not None:
                    if not parent.is_running():  # comprueba también la hora de creación: no confunde un PID reusado
                        os._exit(0)
                elif time.time() - LAST_PING[0] > 20:  # ventana cerrada
                    os._exit(0)
        threading.Thread(target=_watchdog, daemon=True).start()
    srv.serve_forever()


if __name__ == "__main__":
    main(open_window="--no-window" not in sys.argv, watchdog="--watchdog" in sys.argv, api_only="--api-only" in sys.argv,
         port=int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 0)
