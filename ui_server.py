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


def _ping_loop() -> None:
    """ICMP con IcmpSendEcho cada 5 s (lo que hace `ping`, sin abrir un proceso). El hilo no muere nunca: si falla una
    vez (red caída, Wi-Fi conectando), lo vuelve a intentar a la siguiente."""
    send = None
    with contextlib.suppress(OSError, AttributeError):
        send = _icmp()
    while True:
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


def system_stats(_a):
    vm, disk = psutil.virtual_memory(), psutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\")
    gpu, gpu_temp = NVML.read()
    return {"cpu": CPU["pct"], "mem_used": vm.total - vm.available, "mem_total": vm.total,
            "disk_name": os.environ.get("SystemDrive", "C:"), "disk_used": disk.used, "disk_total": disk.total,
            "processes": len(psutil.pids()), "cores": psutil.cpu_count(), "uptime": int(time.time() - psutil.boot_time()),
            "gpu": gpu, "gpu_temp": gpu_temp, "cpu_temp": None, "cpu_name": CPU_NAME,
            "gpu_name": getattr(NVML, "name", None), "ping": PING["ms"], "ping_host": PING["host"],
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
        # siempre activo; solo se apaga en Administrador de tareas › Aplicaciones de arranque › ZDGE
        "enabled": autostart.enabled(),
        "trigger": s.get("trigger", "any_fullscreen"),
        "games": s.get("games", games),
        "profiles": s.get("profiles", []),
        "freeze": s.get("freeze", bool(cfg.get("suspend"))),
        "freeze_apps": s.get("freeze_apps", [{"name": n, "path": ""} for n in cfg.get("suspend", [])]),
        "priority": s.get("priority", bool(cfg.get("touch_game"))),
        "p_cores": cfg.get("isolate", True),
        "services_basic": bool(cfg.get("hibernate_services", True)),
        # "Más a fondo" = modo ligero (encendido por defecto en todos los PCs)
        "services_aggressive": bool(cfg.get("aggressive_services")) or cfg.get("light_mode", "on") == "on",
        "standby": s.get("standby", {"mode": "gaming" if cfg.get("purge_standby") else "off", "list_mb": 1024,
                                     "free_below_mb": 2048, "interval_secs": 5}),
        "detection": {**DETECTION, **s.get("detection", {}), "check_ms": int(cfg.get("poll_seconds", 2) * 1000)},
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
    cfg["suspend"] = [a["name"] for a in s.get("freeze_apps", [])] if s.get("freeze") else []
    cfg["touch_game"] = sorted({*names, "javaw.exe", "java.exe"}) if s.get("priority") else []
    cfg["hibernate_services"] = SAFE if s.get("services_basic") else []
    cfg["aggressive_services"] = bool(s.get("services_aggressive"))
    cfg["light_mode"] = "on" if cfg["aggressive_services"] else "off"
    cfg["purge_standby"] = s.get("standby", {}).get("mode", "off") != "off"
    cfg["poll_seconds"] = max(0.5, s.get("detection", {}).get("check_ms", 2000) / 1000)
    _save_cfg(cfg)
    keep = {k: s[k] for k in ("trigger", "games", "profiles", "freeze", "freeze_apps", "priority",
                              "standby", "detection") if k in s}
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


def _runas(args: list[str]) -> bool:
    """Lanza `pythonw zdge.py ...` elevado (aviso de UAC, sin ninguna ventana). True si el usuario aceptó."""
    exe = Path(sys.executable).with_name("pythonw.exe")
    exe = exe if exe.exists() else Path(sys.executable)
    params = " ".join(f'"{a}"' for a in [str(ROOT / "zdge.py"), *args])
    r = ctypes.windll.shell32.ShellExecuteW(None, "runas", str(exe), params, str(ROOT), 0)
    return r > 32


def _keep_engine() -> None:
    """Lo que hace ZDGE.exe mientras está abierto: Game Mode instalado, al día y en marcha.
    - Primera vez (o versión vieja de la tarea): se instala; único aviso de UAC, y ya queda activo para siempre.
    - Al abrir la app, o al volver a habilitarlo en el Administrador de tareas: se arranca si no está en marcha.
      Si lo cierras con «Finalizar tarea» con la app abierta, no se vuelve a lanzar hasta que la abras de nuevo.
    - Deshabilitado y con una partida a medias sin restaurar: se lanza un momento para dejarlo todo como estaba."""
    app, asked, was_on, fixed = ROOT / "ZDGE.exe", False, None, False
    while True:
        with contextlib.suppress(Exception):
            if autostart.registered() is None:
                pass  # First installation is an explicit action in the original UI.
            elif not autostart.task_current():
                # instalado sin permiso para el Programador de tareas (PC con políticas): se lanza el motor directo
                if not autostart.task_xml() and autostart.enabled() and not _service_running() and app.exists() \
                        and was_on is None:
                    subprocess.Popen([str(app), "--engine"], cwd=ROOT, creationflags=subprocess.CREATE_NO_WINDOW)
                    was_on = True
            else:
                if app.exists():
                    autostart.register(app)  # corrige la ruta si moviste la carpeta; respeta «Deshabilitado»
                on, running = autostart.enabled(), _service_running()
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
        time.sleep(4)


def _leftovers() -> bool:
    return any((DATA / f).exists() for f in ("session_state.json", "hibernated_services.json"))


def gm_open_taskmgr(_a=None):
    """Administrador de tareas en «Aplicaciones de arranque», donde se habilita o deshabilita ZDGE."""
    ctypes.windll.shell32.ShellExecuteW(None, "open", "taskmgr.exe", "/0 /startup", None, 1)
    return True


def _service_running() -> bool:
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 47653))
        return False
    except OSError:
        return True
    finally:
        s.close()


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
    return {"installed": installed, "enabled": installed and autostart.enabled(), "running": running,
            "outdated": _engine_outdated(running, svc), "active": active,
            "game": st.get("game") if active else None, "phase": phase,
            "game_name": _pretty(st["game"]) if active else None,
            "processes": st.get("processes", 0) if active else 0, "frozen": st.get("frozen", 0) if active else 0,
            "applied": ["services"] if active and st.get("services") else [],
            "elevated": bool(svc.get("elevated")), "free_mb": vm.available // 2**20}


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
    """Guarda los ajustes. Encender/apagar no se hace desde aquí: Game Mode está siempre activo y solo se apaga en
    Administrador de tareas › Aplicaciones de arranque."""
    _apply_settings(a.get("settings") or {})
    return {"settings": _settings(), "status": gm_status(), "warning": None}


def gm_install(_a=None):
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


def net_status(_a=None):
    """Página Red: el tipo de conexión, lo que se puede mejorar, si ya hay cambios de ZDGE (con copia para deshacer)
    y el resultado de la última vez que se aplicó o deshizo."""
    import netopt
    d = netopt.scan()
    items = netopt.plan(d, netopt.played_games(DATA / "sessions.jsonl"))
    backup = DATA / "net_backup.json"
    try:
        applied = json.loads(backup.read_text(encoding="utf-8")) if backup.exists() else []
    except ValueError:
        applied = []
    return {"adapters": d["adapters"], "gateway": d.get("gateway") or None,
            "items": [_net_item(i) for i in items], "applied": [_net_item(i) for i in applied],
            "last": _read_json(DATA / "net_result.json"), "in_game": net_in_game()}


NET_SERVICES = ("wuauserv", "bits", "dosvc", "usosvc")  # lo que descarga (y sube) por tu conexión sin pedirlo


def net_in_game(path: Path | None = None) -> dict | None:
    """Lo que Game Mode hizo con tu conexión en la última partida: qué servicios de descargas pausó y cuánto tiempo.
    Es lo que más ancho de banda libera en Windows, y antes no se veía en ningún sitio."""
    events = []
    with contextlib.suppress(OSError):
        for raw in (path or DATA / "activity.jsonl").read_text(encoding="utf-8", errors="replace").splitlines()[-4000:]:
            with contextlib.suppress(ValueError):
                events.append(json.loads(raw))
    starts = [i for i, e in enumerate(events) if isinstance(e, dict) and e.get("kind") == "start"]
    if not starts:
        return None
    run = events[starts[-1]:]
    paused = [e for e in run if e.get("kind") == "svc" and e.get("result") == "stopped"
              and str(e.get("name", "")).lower() in NET_SERVICES]
    first = min((e["t"] for e in paused), default=None)
    end = next((e["t"] for e in run if e.get("kind") == "restore"), None)
    return {"game": _pretty(run[0].get("name", "")), "t": run[0].get("t"),
            "es": [_svc(e["name"]) for e in paused], "en": [_svc(e["name"], "en") for e in paused],
            "minutes": round((end - first) / 60) if first and end else None, "running": end is None}


def _net_item(i: dict) -> dict:
    """Los datos, sin frases: la ventana escribe el texto en el idioma elegido."""
    out = {k: i.get(k) for k in ("id", "kind", "adapter", "exe", "name", "title")}
    if i.get("exe"):
        out["game"] = _pretty(i["exe"])
    return out


def net_apply(_a=None):
    if not _runas(["net", "--apply"]):
        raise RuntimeError("Permission was not granted / No se concedió el permiso de Windows.")
    return {"requested": time.time()}


def net_undo(_a=None):
    if not _runas(["net", "--undo"]):
        raise RuntimeError("Permission was not granted / No se concedió el permiso de Windows.")
    return {"requested": time.time()}


def _probe(send, host: str, n: int = 20, gap: float = 0.1) -> dict:
    """n pings: media, variación entre pings seguidos (jitter), el peor y los perdidos."""
    got = []
    for _ in range(n):
        ms = None
        with contextlib.suppress(OSError):
            ms = send(host)
        got.append(ms)
        time.sleep(gap)
    ok = [x for x in got if x is not None]
    if not ok:
        return {"host": host, "avg": None, "jitter": None, "max": None, "loss": 100}
    jit = statistics.fmean(abs(a - b) for a, b in zip(ok, ok[1:])) if len(ok) > 1 else 0.0
    return {"host": host, "avg": round(statistics.fmean(ok), 1), "jitter": round(jit, 1), "max": max(ok),
            "loss": round(100 * (len(got) - len(ok)) / len(got))}


def net_test(_a=None):
    """Prueba de 4 s: ping al router (tu red de casa: cable o Wi-Fi) y a Internet (tu proveedor). Así se ve dónde
    está el problema, si lo hay."""
    import netopt
    try:
        sends = _icmp(), _icmp()  # uno por hilo: cada uno con su búfer de respuesta
    except (OSError, AttributeError):
        raise RuntimeError("ICMP is not available / El ping no está disponible en este PC.") from None
    gw = netopt.scan().get("gateway") or None
    res: dict = {}
    th = []
    if gw:
        th.append(threading.Thread(target=lambda: res.__setitem__("router", _probe(sends[0], gw))))
    th.append(threading.Thread(target=lambda: res.__setitem__("internet", _probe(sends[1], PING["host"]))))
    for t in th:
        t.start()
    for t in th:
        t.join()
    return res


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


def _gone(exe: str, svc: str | None) -> bool:
    """¿Ya no está en el PC? (p. ej. lo desinstalaste después de esa partida)."""
    if svc:
        try:
            psutil.win_service_get(svc)
            return False
        except psutil.Error:
            return True
    path = (_read_json(APP_PATHS) or {}).get(exe.lower(), "")
    return bool(path) and not Path(path).exists()


def _hogs_by_csv() -> dict[str, list[dict]]:
    """Lo que más CPU gastó en segundo plano en cada partida (del informe de la sesión, que cita su CSV de frames).
    Solo lo que pasó del 20 % de un núcleo: por debajo no explica una caída de FPS."""
    out: dict[str, list[dict]] = {}
    for rep in REPORTS.glob("session-*.txt") if REPORTS.is_dir() else []:
        with contextlib.suppress(OSError):
            text = rep.read_text(encoding="utf-8", errors="ignore")
            csv_name = re.search(r"(frames-\d{8}-\d{6}\.csv)", text)
            if not csv_name:
                continue
            lines = text.splitlines()
            game = lines[0].split("·")[1].strip().lower() if "·" in lines[0] else ""
            hogs = []
            for line in lines[1:]:
                if "KERNEL" in line or line.startswith("FRAMES"):
                    break
                if (m := _TELEMETRY.match(line)) and float(m.group(1)) >= 20:
                    exe, svc = m.group(2).strip(), m.group(3)
                    if exe.lower() in NOT_HOGS or exe.lower() == game:
                        continue
                    hogs.append({"name": _app_meta(exe, "")["title"], "exe": exe, "service": svc,
                                 "pct": round(float(m.group(1))),
                                 "paused_now": bool(svc) and svc in gamemode_reactive(), "gone": _gone(exe, svc)})
            out[csv_name.group(1)] = hogs
    return out


def gamemode_reactive() -> set[str]:
    with contextlib.suppress(Exception):
        import gamemode
        return set(gamemode.REACTIVE)
    return set()


def zdge_stats(_a=None):
    """Todas las partidas medidas, en orden, con lo justo para los gráficos de la pantalla Estadísticas.
    build/driver/hogs sirven para explicar por qué una partida fue peor que las anteriores."""
    out = []
    path = DATA / "sessions.jsonl"
    if not path.exists():
        return out
    hogs, limits = _hogs_by_csv(), {}
    for line in path.read_text(encoding="utf-8").splitlines():
        with contextlib.suppress(ValueError, KeyError, TypeError):
            r = json.loads(line)
            m = r.get("metrics") or {}
            if not m.get("avg_fps"):
                continue
            neck = (m.get("pacing") or {}).get("bottleneck") or {}
            prov = r.get("provenance") or {}
            out.append({
                "t": time.mktime(time.strptime(r["ts"], "%Y-%m-%d %H:%M")),
                "game": _pretty(r["game"]), "exe": r["game"], "minutes": round(r.get("minutes", 0), 1),
                "avg": round(m["avg_fps"]), "p1": round(m.get("p1_low") or 0), "p01": round(m.get("p01_low") or 0),
                "stutter": round(m.get("stutter_per_min") or 0, 1),
                "cpu_pct": round(100 - neck["gpu_bound_pct"]) if neck.get("gpu_bound_pct") is not None else None,
                "cpu_fps": round(neck["cpu_ceiling"]) if neck.get("cpu_ceiling") else None,
                "cap": (m.get("pacing") or {}).get("cap"),
                "culprits": [c["name"] for c in m.get("culprits") or []],
                "csv": r.get("csv"), "build": prov.get("game"), "driver": (prov.get("gpu_driver") or [None])[0],
                "hogs": hogs.get(r.get("csv") or "", []),
                "limit_now": limits.setdefault(r["game"], _game_limit_now(r["game"])),
            })
    return out


TIMELINES = DATA / "timeline"
COMMON_CAPS = (30, 60, 72, 75, 90, 100, 120, 144, 165, 170, 180, 200, 237, 240, 280, 300, 360)


def _detect_cap(per_second: list[int]) -> int | None:
    """Límite de FPS puesto en el juego o el driver: la partida se queda clavada en un valor típico (144, 240...).
    Sin límite, los FPS suben y bajan con la escena; con límite, el techo es una raya. Se ignoran menús y cargas."""
    play = sorted(f for f in per_second if f >= 40)
    if len(play) < 30:
        return None
    top = play[int(len(play) * 0.9)]
    near = sum(1 for f in play if abs(f - top) <= max(2, top * 0.03)) / len(play)
    cap = min(COMMON_CAPS, key=lambda c: abs(c - top))
    return cap if near >= 0.5 and abs(cap - top) <= max(2, cap * 0.03) else None


def _game_limit_now(exe: str) -> int | None:
    """El límite de FPS que tiene puesto ahora el juego en su configuración (0 = sin límite), si se sabe leer."""
    if "fortnite" not in exe.lower():
        return None
    ini = Path(os.environ.get("LOCALAPPDATA", "")) / "FortniteGame/Saved/Config/WindowsClient/GameUserSettings.ini"
    with contextlib.suppress(OSError, ValueError):
        if m := re.search(r"^FrameRateLimit=([\d.]+)", ini.read_text(encoding="utf-8", errors="ignore"), re.M):
            return round(float(m.group(1)))
    return None


def _phases(exe: str, csv_name: str, fps_s: list[int]) -> tuple[list[str], str, int]:
    """Estado de cada segundo (partida, lobby/menús, carga, segundo plano) y de dónde sale: "log" si el propio juego
    lo apunta (Unreal: Fortnite, Valorant...), "estimate" si se deduce de los FPS."""
    n = len(fps_s)
    ph, source = None, "estimate"
    start = bench.session_start(csv_name)
    if start:
        path = _installed_paths().get(exe.lower(), "") or (_read_json(APP_PATHS) or {}).get(exe.lower(), "")
        with contextlib.suppress(OSError, ValueError):
            if evs := matchlog.events(exe, path, start, start + n + 5):
                segs = matchlog.segments(evs, start, start + n + 5)
                if any(st == matchlog.MATCH for *_, st, _ in segs):
                    ph = [matchlog.state_at(segs, start + i + 0.5) or matchlog.LOADING for i in range(n)]
                    source = "log"
    if ph is None:
        ph = matchlog.estimate(fps_s)
    runs, cur = 0, 0
    for p in ph + [None]:  # partidas: tramos de partida de al menos 30 s (antes de marcar los ratos minimizados,
        if p == matchlog.MATCH:  # que no parten una partida en dos)
            cur += 1
        else:
            runs += cur >= 30
            cur = 0
    i = 0
    while i < n:  # el limitador de segundo plano (juego minimizado): 30 FPS clavados 5 s o más en plena partida.
        j = i     # En el lobby no: Fortnite baja a 30 si no tocas nada (ahorro de energía) y sigue siendo lobby.
        while j < n and 28 <= fps_s[j] <= 31 and ph[j] in (matchlog.MATCH, matchlog.BACKGROUND):
            j += 1
        if j - i >= 5:
            ph[i:j] = [matchlog.BACKGROUND] * (j - i)
        i = max(j, i + 1)
    return ph, source, runs


def zdge_timeline(a):
    """La partida segundo a segundo (del CSV de PresentMon): FPS de cada tramo y su segundo más lento, para ver las
    subidas y bajadas que una media por partida esconde. Se calcula una vez y se guarda en data/timeline/."""
    src = frames.resolve(REPORTS / Path(str(a.get("csv") or "")).name)  # .csv o ya comprimida (.zcsv)
    if not src.name.startswith("frames-") or not src.exists():
        return {"points": [], "seconds": 0}
    cache = TIMELINES / (src.with_suffix("").name + ".json")
    growing = src.suffix == ".csv" and time.time() - src.stat().st_mtime < 120  # la partida en curso
    if (old := _read_json(cache)) and old.get("v") == 5 and not growing:
        return old
    per: dict[str, dict[int, list]] = {}  # app -> segundo -> [frames, ms]
    clock: dict[str, float] = {}  # el tiempo sale de sumar los frames: la columna de tiempo cambia de unidad según
    first: dict[str, float] = {}  # con la marca de tiempo de cada frame (QPC en ms) el reloj es exacto aunque haya
    with frames.reader(src, ["Application", "MsBetweenPresents", "CPUStartQPCTimeInMs"]) as rows:  # huecos largos
        for row in rows:
            app = row.get("Application")
            try:
                ft = float(row["MsBetweenPresents"])
            except (KeyError, TypeError, ValueError):
                continue
            if not 0 < ft < 60_000:
                continue
            try:
                q = float(row["CPUStartQPCTimeInMs"])
                t = clock[app] = q - first.setdefault(app, q)
            except (KeyError, TypeError, ValueError):  # PresentMon 1.x: se suman los frames
                t = clock[app] = clock.get(app, 0.0) + ft
            sec = per.setdefault(app, {}).setdefault(int(t / 1000), [0, 0.0])
            sec[0] += 1
            sec[1] += ft
    if not per:
        return {"points": [], "seconds": 0}
    # el juego: la app que más frames presenta
    game_app, secs = max(per.items(), key=lambda kv: sum(v[0] for v in kv[1].values()))
    t0, t1 = min(secs), max(secs)
    n = t1 - t0 + 1
    fps_s = [secs[s][0] if s in secs else 0 for s in range(t0, t1 + 1)]
    ph, source, n_matches = _phases(str(game_app or ""), src.name, fps_s)
    step = max(1, -(-n // 360))  # como mucho ~360 puntos: se ve el detalle sin emborronar
    points = []
    for start in range(0, n, step):
        win = [(fps_s[i], ph[i]) for i in range(start, min(n, start + step)) if fps_s[i] > 0]
        if win:
            fps = [f for f, _ in win]
            states = [p for _, p in win]
            points.append({"s": start, "fps": round(sum(fps) / len(fps)), "low": min(fps),
                           "ph": max(set(states), key=states.count)})
    play = [f for f, p in zip(fps_s, ph) if p == matchlog.MATCH and f > 0]
    out = {"v": 5, "seconds": n, "step": step, "points": points, "source": source, "matches": n_matches,
           "phases": {k: ph.count(k) for k in (matchlog.MATCH, matchlog.MENU, matchlog.LOADING, matchlog.BACKGROUND)},
           "match_fps": round(sum(play) / len(play)) if play else None,
           "cap": _detect_cap(play if len(play) >= 30 else [v[0] for v in secs.values()])}
    with contextlib.suppress(OSError):
        TIMELINES.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(out), encoding="utf-8")
    return out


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


def _svc(name: str, lang: str = "es") -> str:
    es, en = SERVICE_NAMES.get(name.lower(), (name, name))
    return en if lang == "en" else es


def _svc_b(name: str) -> dict:
    return _b(_svc(name), _svc(name, "en"))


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
    g, ap, sv, sve = _pretty(n), _app(n), _svc(n), _svc(n, "en")
    text = {
        "start": _b(f"{g} detectado: empieza la optimización", f"{g} detected: optimization starts"),
        "ram": _b(f"Memoria liberada para el juego: {e.get('mb', 0)} MB", f"Memory freed for the game: {e.get('mb', 0)} MB"),
        "prio": _b(f"Prioridad alta para {g}", f"High priority for {g}"),
        "prio_next": _b(f"{g} tiene antitrampas: no se toca. La próxima vez que lo abras, Windows le dará prioridad alta",
                        f"{g} has anti-cheat: left alone. Next time you open it, Windows gives it high priority"),
        "prio_launch": _b(f"Prioridad alta para {g} (puesta por Windows al abrirlo)",
                          f"High priority for {g} (set by Windows at launch)"),
        "prio_denied": _b(f"Windows no dejó subir la prioridad de {g}", f"Windows refused to raise {g}'s priority"),
        "anticheat": _b("Juego con antitrampas: no se toca, solo se aparta lo demás",
                        "Anti-cheat game: left untouched, everything else is moved aside"),
        "measure": _b("Midiendo tus FPS en segundo plano", "Measuring your FPS in the background"),
        "frames_analyze": _b("Analizando los FPS de la partida", "Analysing the match's FPS"),
        "saved": _b(f"Partida de {g} guardada: ya aparece en tus sesiones", f"{g} match saved: it's in your sessions now"),
        "app": _b(f"{ap} → núcleos de ahorro", f"{ap} → efficiency cores"),
        "frozen": _b(f"{ap} en pausa mientras juegas", f"{ap} paused while you play"),
        "resumed": _b(f"{ap} vuelve a funcionar (lo quitaste de la lista)", f"{ap} resumed (you removed it from the list)"),
        "voice": _b(f"{ap} → núcleos de ahorro (sin tocar su audio)", f"{ap} → efficiency cores (audio untouched)"),
        "svc_wait": _b(f"Los servicios se pausan en {e.get('seconds', 0)} s, cuando el antitrampas ya arrancó",
                       f"Services pause in {e.get('seconds', 0)} s, once the anti-cheat is up"),
        "no_admin": _b("Sin permisos de administrador: los servicios no se pueden pausar",
                       "No administrator rights: services cannot be paused"),
        "svc_hot": _b(f"{sv} gastaba CPU en plena partida: pausado", f"{sve} was using CPU mid-match: paused"),
        "released": _b(f"Estás usando {ap}: va a toda velocidad hasta que vuelvas al juego",
                       f"You're using {ap}: full speed until you go back to the game"),
        "svc_back": _b(f"Abriste la app de {sv}: su servicio vuelve a funcionar",
                       f"You opened {sve}'s app: its service is running again"),
        "light": _b(f"PC modesto ({_light_why(e, 'es')}): modo ligero, Game Mode va más a fondo",
                    f"Modest PC ({_light_why(e, 'en')}): light mode, Game Mode goes further"),
        "trim": _b(f"{e.get('mb', 0)} MB de RAM de {e.get('n', 0)} apps de fondo pasan al juego",
                   f"{e.get('mb', 0)} MB of RAM from {e.get('n', 0)} background apps handed to the game"),
        "timer": _b(f"Reloj del sistema a {e.get('ms', 0)} ms (el más exacto en tu PC según zdge bench --timer)",
                    f"System clock at {e.get('ms', 0)} ms (the most precise on your PC per zdge bench --timer)"),
        "irq_next": _b(f"Interrupciones de la GPU: siguiente prueba ({_irq_where(e, 'es')}). Vale cuando reinicies",
                       f"GPU interrupts: next test ({_irq_where(e, 'en')}). Takes effect when you restart"),
        "irq_done": _b(f"Interrupciones de la GPU: elegido {_irq_where(e, 'es')} por tus partidas. Vale cuando reinicies",
                       f"GPU interrupts: {_irq_where(e, 'en')} chosen from your sessions. Takes effect when you restart"),
        "gpu_pref": _b(f"{g} usará la tarjeta gráfica rápida desde la próxima vez que lo abras",
                       f"{g} will use the fast graphics card from the next time you open it"),
        "battery": _b("Portátil sin cargador: en batería Windows limita la potencia. Enchúfalo para más FPS",
                      "Laptop on battery: Windows limits power. Plug it in for more FPS"),
        "power": _b("Modo de energía: máximo rendimiento hasta que cierres el juego",
                    "Power mode: best performance until you close the game"),
        "restore": _b(f"Juego cerrado: {e.get('processes', 0)} procesos que seguían abiertos y {e.get('services', 0)} servicios"
                      " devueltos a la normalidad",
                      f"Game closed: {e.get('processes', 0)} processes still open and {e.get('services', 0)} services back to normal"),
    }.get(k)
    if k == "svc":
        why = str(e.get("why") or "")
        text = {"stopped": _b(f"{sv}: pausado", f"{sve}: paused"),
                "failed": _b(f"{sv}: Windows no dejó pausarlo", f"{sve}: Windows refused to pause it"),
                "skipped": _b(f"{sv}: se deja en marcha ({why})", f"{sve}: left running ({why})"),
                "idle": _b(f"{sv}: ya estaba parado", f"{sve}: already stopped")}.get(e.get("result"))
    if not text:
        return None
    tone = "warn" if k in ("prio_denied", "no_admin", "battery") or e.get("result") == "failed" else         "done" if k in ("restore",) else "ok"
    return {"t": e["t"], "kind": k, "text": text, "tone": tone}


def gm_activity(_a=None):
    """Feed en directo de la sesión (o de la última) y los contadores de las barras de progreso."""
    path = DATA / "activity.jsonl"
    events = []
    with contextlib.suppress(OSError):
        for raw in path.read_text(encoding="utf-8").splitlines():
            with contextlib.suppress(ValueError):
                events.append(json.loads(raw))
    st = _read_json(DATA / "status.json")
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
        return {"active": True, "game": _pretty(st.get("game", "")), "since": st.get("started"), "finished": False,
                "apps": st.get("processes", 0), "frozen": st.get("frozen", 0), "svc_done": 0, "svc_total": 0,
                "svc_stopped": 0, "svc_current": None, "svc_wait_until": None, "svc_legacy": bool(st.get("services")),
                "ram_mb": 0, "items": [], "legacy": True}
    return {
        "active": active, "game": _pretty(start["name"]) if start else None, "since": start["t"] if start else None,
        "finished": any(e.get("kind") == "restore" for e in events),
        "apps": len(touched), "app_names": len({e.get("name", "").lower() for e in touched.values()}),
        "frozen": max(0, sum(e.get("kind") == "frozen" for e in events) - sum(e.get("kind") == "resumed" for e in events)),
        "svc_done": len(svc), "svc_total": total, "svc_stopped": sum(e.get("result") == "stopped" for e in svc),
        "svc_current": _svc_b(current) if current else None,
        "svc_wait_until": next((e["t"] + e.get("seconds", 0) for e in events if e.get("kind") == "svc_wait"), None),
        "ram_mb": sum(e.get("mb", 0) for e in events if e.get("kind") == "ram"),
        "items": _lines([e for e in events[-1500:] if isinstance(e, dict) and "t" in e])[::-1][:150],
    }


# ---------------------------------------------------------------- "Revisar mi PC": comprobaciones reales, una a una
SCAN = {"running": False, "steps": [], "done": False}
SCAN_STEPS = ["pc", "apps", "cores", "services", "ram", "clean", "games", "service"]


def _scan_step(key: str) -> dict:
    cfg = _cfg()
    if key == "apps":
        windir = os.environ.get("SystemRoot", r"C:\Windows").lower()
        # Sin abrir procesos (puede haber un juego con antitrampas abierto): tabla del sistema dos veces, 1 s aparte
        t0 = native.procs()
        procs = []
        for q in t0.values():
            exe = native.image_path(q.pid).lower()
            if exe and not exe.startswith(windir) and q.name.lower() not in PROTECTED:
                procs.append(q)
        time.sleep(1)
        t1 = native.procs()
        cpu = 0.0
        for q in procs:
            if (r := t1.get(q.pid)) is not None and abs(r.ctime - q.ctime) < 0.01:
                cpu += 100 * max(0.0, r.cpu - q.cpu)  # % de un núcleo en 1 s, como cpu_percent()
        cpu /= psutil.cpu_count()
        names = len({(p.info["name"] or "").lower() for p in procs})
        return {"title": _b("Apps en segundo plano", "Background apps"), "tone": "info",
                "text": _b(f"{names} apps abiertas usan ahora un {cpu:.0f} % de la CPU. Al jugar, ZDGE las aparta para "
                           "que no le quiten potencia al juego.",
                           f"{names} open apps are using {cpu:.0f}% of the CPU right now. While you play, ZDGE moves "
                           "them aside so they do not take power from the game.")}
    if key == "pc":
        import gamemode
        hw = native.hardware()
        why = gamemode.light_reasons(cfg, hw)
        title = _b("Tu PC", "Your PC")
        disk = {True: ("disco duro", "a hard drive"), False: ("SSD", "an SSD"), None: ("disco", "a disk")}[hw.get("hdd")]
        es = f"{hw['ram_gb']:.1f} GB de RAM, {hw['cores']} núcleos, Windows en {disk[0]}.".replace(".", ",", 1)
        en = f"{hw['ram_gb']:.1f} GB RAM, {hw['cores']} cores, Windows on {disk[1]}."
        win = native.windows_gaming_checks()
        warn_es, warn_en = [], []
        if win["background_recording"]:
            warn_es.append("La Xbox Game Bar graba en segundo plano: quítalo en Configuración › Juegos › Capturas "
                           "(cuesta FPS en PCs justos).")
            warn_en.append("Xbox Game Bar records in the background: turn it off in Settings › Gaming › Captures "
                           "(it costs FPS on tight PCs).")
        if not win["windows_game_mode"]:
            warn_es.append("El Modo de juego de Windows está apagado: actívalo en Configuración › Juegos.")
            warn_en.append("Windows Game Mode is off: turn it on in Settings › Gaming.")
        if win["pagefile_mb"] == 0 and hw["ram_gb"] <= 16:
            warn_es.append("No hay archivo de paginación: con poca RAM los juegos se cierran sin avisar. Déjalo en "
                           "\"Tamaño administrado por el sistema\".")
            warn_en.append("There is no page file: with little RAM games close without warning. Set it to "
                           "\"System managed size\".")
        if warn_es:
            return {"title": title, "tone": "warn", "text": _b(es + " " + " ".join(warn_es), en + " " + " ".join(warn_en))}
        full_es = ("al jugar, Game Mode pausa los servicios de terceros, los de diagnóstico y telemetría de Windows y "
                   "los actualizadores; pasa al juego la RAM de las apps de fondo y pone el modo de energía al máximo. "
                   "No cierra nada: todo vuelve a como estaba al cerrar el juego.")
        full_en = ("while you play, Game Mode pauses third-party services, Windows' diagnostics and telemetry services "
                   "and updaters; it hands background apps' RAM to the game and sets the power mode to best "
                   "performance. Nothing is closed: everything goes back when you close the game.")
        if why == ["all"]:
            return {"title": title, "tone": "ok",
                    "text": _b(es + " Tiene potencia de sobra y aun así, " + full_es,
                               en + " It has power to spare, and still, " + full_en)}
        if why:
            return {"title": title, "tone": "ok",
                    "text": _b(es + " Es un PC modesto: al jugar, Game Mode pausa también los servicios de terceros, "
                               "los de diagnóstico y telemetría de Windows y los actualizadores; pasa al juego la RAM de "
                               "las apps de fondo y pone el modo de energía al máximo. No cierra nada: todo vuelve a "
                               "como estaba al cerrar el juego.",
                               en + " This is a modest PC: while you play, Game Mode also pauses third-party services, "
                               "Windows' diagnostics and telemetry services and updaters; it hands background apps' RAM "
                               "to the game and sets the power mode to best performance. Nothing is closed: everything "
                               "goes back when you close the game.")}
        return {"title": title, "tone": "info",
                "text": _b(es + " El modo ligero está apagado (light_mode en config.json): Game Mode aparta lo justo.",
                           en + " Light mode is off (light_mode in config.json): Game Mode moves aside just enough.")}
    if key == "cores":
        try:
            topo = native.cpu_topology()
            top = max(e for e, _ in topo.values())
            fast = len({c for e, c in topo.values() if e == top})
            slow = len({c for e, c in topo.values() if e != top})
        except (OSError, ValueError):
            fast, slow = psutil.cpu_count(False), 0
        title = _b("Núcleos del procesador", "CPU cores")
        if slow:
            return {"title": title, "tone": "ok",
                    "text": _b(f"Tu CPU tiene {fast} núcleos rápidos y {slow} de ahorro. ZDGE deja los rápidos solo "
                               "para el juego.", f"Your CPU has {fast} performance cores and {slow} efficiency cores. "
                               "ZDGE keeps the fast ones for the game.")}
        return {"title": title, "tone": "info",
                "text": _b("Tu CPU no tiene núcleos de ahorro: ZDGE baja la prioridad del resto de apps en su lugar.",
                           "Your CPU has no efficiency cores: ZDGE lowers the priority of other apps instead.")}
    if key == "services":
        names = list(cfg.get("hibernate_services") or [])
        if cfg.get("aggressive_services") or cfg.get("light_mode", "on") == "on":
            names += ["SysMain", "CDPSvc", "PcaSvc", "edgeupdate", "gupdate", "Spooler"]
        running = []
        for n in names:
            with contextlib.suppress(psutil.Error, OSError):
                if psutil.win_service_get(n).status() == "running":
                    running.append(n)
        title = _b("Servicios de Windows", "Windows services")
        if not names:
            return {"title": title, "tone": "warn",
                    "text": _b("La pausa de servicios está apagada. Actívala en Game Mode para quitar carga mientras juegas.",
                               "Service pausing is off. Turn it on in Game Mode to cut background load while you play.")}
        if not running:
            return {"title": title, "tone": "info",
                    "text": _b("Ninguno de los servicios que molestan está activo ahora.",
                               "None of the services that get in the way is running right now.")}
        more = "…" if len(running) > 3 else ""
        return {"title": title, "tone": "ok",
                "text": _b(f"{len(running)} servicios activos ({', '.join(_svc(n) for n in running[:3])}{more}) se "
                           "pausarán mientras juegas.",
                           f"{len(running)} running services ({', '.join(_svc(n, 'en') for n in running[:3])}{more}) "
                           "will be paused while you play.")}
    if key == "ram":
        vm = psutil.virtual_memory()
        free, total = vm.available / 2**30, vm.total / 2**30
        low = free < 4
        es = f"{free:.1f} GB libres de {total:.1f} GB.".replace(".", ",", 2).replace("GB,", "GB.")
        return {"title": _b("Memoria RAM", "Memory"), "tone": "warn" if low else "ok",
                "text": _b(es + (" Va justa: cierra lo que no uses antes de jugar." if low else ""),
                           f"{free:.1f} GB free of {total:.1f} GB." + (" Tight: close what you do not need before playing."
                                                                       if low else ""))}
    if key == "clean":
        import cleanup
        items = cleanup.find()
        title = _b("Limpieza", "Cleanup")
        if not items:
            return {"title": title, "tone": "ok", "text": _b("No hay temporales ni volcados que limpiar ahora.",
                                                             "No temporary files or dumps to clean right now.")}
        total = cleanup.fmt_size(sum(i["bytes"] for i in items))
        return {"title": title, "tone": "info", "action": "clean",
                "text": _b(f"{total} de temporales y volcados que Windows regenera. Revísalos en Limpieza.",
                           f"{total} of temporary files and dumps Windows recreates. Review them in Cleanup.")}
    if key == "games":
        s = [x for x in zdge_stats() if x["minutes"] >= 5]
        title = _b("Tus partidas", "Your sessions")
        if not s:
            return {"title": title, "tone": "info", "text": _b("Aún no hay partidas medidas. Juega con Game Mode activado.",
                                                               "No measured sessions yet. Play with Game Mode on.")}
        last = s[-1]
        return {"title": title, "tone": "ok",
                "text": _b(f"{len(s)} partidas medidas. La última, {last['game']}: {last['avg']} FPS de media y "
                           f"{last['p1']} en los peores momentos.",
                           f"{len(s)} measured sessions. The last one, {last['game']}: {last['avg']} FPS on average "
                           f"and {last['p1']} in the worst moments.")}
    if key == "service":
        title = _b("Game Mode", "Game Mode")
        if _service_running():
            return {"title": title, "tone": "ok", "text": _b("Está activo y vigilando tus juegos.",
                                                             "It is running and watching for your games.")}
        if autostart.registered() is None:
            return {"title": title, "tone": "warn", "action": "install",
                    "text": _b("Aún no está activado en este PC. Actívalo en Inicio (un aviso de Windows).",
                               "Not activated on this PC yet. Activate it from Overview (one Windows prompt).")}
        return {"title": title, "tone": "warn",
                "text": _b("Está apagado en el Administrador de tareas › Aplicaciones de arranque.",
                           "It is turned off in Task Manager › Startup apps.")}
    return {"title": _b(key, key), "tone": "info", "text": _b("", "")}


def _scan_run() -> None:
    for key in SCAN_STEPS:
        SCAN["current"] = key
        t0 = time.time()
        try:
            res = _scan_step(key)
        except Exception as e:  # una comprobación rota no tumba el resto
            res = {"title": _b(key, key), "tone": "info",
                   "text": _b(f"No se pudo comprobar ({e}).", f"Could not check ({e}).")}
        time.sleep(max(0.0, 0.5 - (time.time() - t0)))  # que cada paso se vea, sin alargar los que ya tardan
        SCAN["steps"].append({"key": key, **res})
    SCAN.update(running=False, done=True, current=None)


def pc_scan_start(_a=None):
    if not SCAN["running"]:
        SCAN.update(running=True, done=False, steps=[], current=None, started=time.time())
        threading.Thread(target=_scan_run, daemon=True).start()
    return pc_scan_status()


def pc_scan_status(_a=None):
    return {"running": SCAN["running"], "done": SCAN["done"], "steps": SCAN["steps"], "total": len(SCAN_STEPS),
            "current": SCAN.get("current")}


def gm_read_log(_a=None):
    p = DATA / "zdge.log"
    return p.read_text(encoding="utf-8", errors="replace")[-20000:] if p.exists() else ""


PROTECTED = set(
    "system,registry,idle,secure system,memcompression,smss.exe,csrss.exe,wininit.exe,winlogon.exe,services.exe,"
    "lsass.exe,lsaiso.exe,svchost.exe,dwm.exe,fontdrvhost.exe,sihost.exe,ctfmon.exe,audiodg.exe,conhost.exe,"
    "taskmgr.exe,explorer.exe,msedgewebview2.exe,python.exe,pythonw.exe,zdge.exe".split(","))  # ZDGE no se pausa a sí mismo


def _window_pids() -> set[int]:
    pids: set[int] = set()
    user32 = ctypes.windll.user32

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            pids.add(pid.value)
        return True
    user32.EnumWindows(cb, 0)
    return pids


ICON_PATHS: dict[str, list[str]] = {}  # id del icono -> fuentes (solo rutas que la propia interfaz ha listado)
PRETTY_EXACT = {"osu!": "osu!", "javaw": "Minecraft", "robloxplayerbeta": "Roblox", "r5apex": "Apex Legends",
                "r5apex_dx12": "Apex Legends", "tslgame": "PUBG: Battlegrounds", "cs2": "Counter-Strike 2",
                "gta5": "Grand Theft Auto V", "gta5_enhanced": "Grand Theft Auto V", "rdr2": "Red Dead Redemption 2",
                "league of legends": "League of Legends", "fortniteclient-win64-shipping": "Fortnite",
                "valorant-win64-shipping": "Valorant"}


def _app_meta(name: str, path: str = "", icon_src: str = "", icon_alt: str = "") -> dict:
    """Nombre e icono originales de una app, para enseñarla como en Windows: 'Brave Browser' con su león.
    icon_src: un icono mejor que el del .exe (Riot guarda el de 256 px aparte; el del .exe es de 32).
    icon_alt: el de la tienda, solo si el .exe no trae (Steam, GOG)."""
    base = name.rsplit(".", 1)[0]
    known = PRETTY_EXACT.get(base.lower()) or PRETTY.get(
        base.replace("-Win64-Shipping", "").replace("_", " ").lower().replace(" ", ""))
    title = known or (appinfo.title(path, name) if path else appinfo.pretty_stem(base))
    inst = _installed_icons().get(name.lower(), ("", ""))
    sources = [icon_src or inst[0], path, icon_alt or inst[1]]
    icon = None
    if any(sources):
        iid = hashlib.sha1("|".join(sources).lower().encode()).hexdigest()[:16]
        ICON_PATHS[iid] = sources
        icon = f"/icon/{iid}.png?t={TOKEN}"
    return {"title": title, "icon": icon}


APP_PATHS = DATA / "app_paths.json"  # nombre del .exe -> ruta: dónde se vio abierta cada app o dónde está instalada


def _remember_paths(found: dict[str, str]) -> None:
    known = _read_json(APP_PATHS) or {}
    new = {k: v for k, v in found.items() if v and known.get(k) != v}
    if new:
        with contextlib.suppress(OSError):
            DATA.mkdir(parents=True, exist_ok=True)
            APP_PATHS.write_text(json.dumps({**known, **new}, indent=1), encoding="utf-8")


def _game_dirs() -> list[Path]:
    """Carpetas donde viven los juegos instalados: bibliotecas de Steam, instalaciones de Epic y Riot."""
    dirs: list[Path] = []
    for pf in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
        vdf = Path(pf or "") / "Steam" / "steamapps" / "libraryfolders.vdf"
        with contextlib.suppress(OSError):
            for m in re.finditer(r'"path"\s+"([^"]+)"', vdf.read_text(encoding="utf-8", errors="ignore")):
                dirs.append(Path(m.group(1).replace("\\\\", "\\")) / "steamapps" / "common")
        dirs.append(Path(pf or "") / "Riot Games")
    with contextlib.suppress(OSError):
        import games
        dirs += [Path(d) for d in games.epic_dirs()]
    dirs.append(Path(r"C:\Riot Games"))
    return [d for d in dict.fromkeys(dirs) if d.is_dir()]


def _find_installed(name: str, depth: int = 5) -> str:
    target = name.lower()
    for root in _game_dirs():
        top = len(root.parts)
        for cur, subdirs, files in os.walk(root):
            hit = next((f for f in files if f.lower() == target), None)
            if hit:
                return str(Path(cur) / hit)
            if len(Path(cur).parts) - top >= depth:
                subdirs.clear()
    return ""


_INSTALLED: list = [0.0, []]


def _installed() -> list[dict]:
    """Juegos instalados (Steam, Epic, Riot, Xbox, GOG y los que Windows reconoce), releídos cada 2 min como mucho."""
    import games
    if time.time() - _INSTALLED[0] > 120:
        with contextlib.suppress(OSError):
            _INSTALLED[:] = [time.time(), games.installed()]
    return _INSTALLED[1]


def _installed_icons() -> dict[str, tuple[str, str]]:
    return {g["exe"].lower(): (g.get("icon", ""), g.get("icon_alt", "")) for g in _INSTALLED[1]}  # sin forzar la búsqueda


def _installed_paths() -> dict[str, str]:
    return {g["exe"].lower(): g["path"] for g in _installed()}


def games_installed(_a=None):
    """Para "Añadir juego": tus juegos instalados con su nombre e icono originales, sin tener que abrirlos."""
    out = []
    for g in _installed():
        meta = _app_meta(g["exe"], g["path"], g.get("icon", ""), g.get("icon_alt", ""))
        out.append({"name": g["exe"], "path": g["path"], "store": g["store"],
                    "title": g["title"] if g["store"] not in ("Windows", "Riot Games") and g["title"] else meta["title"],
                    "icon": meta["icon"]})
    return out


def _apps_meta(names: list[dict]) -> dict:
    """Para las listas guardadas (juegos, apps en pausa): la ruta guardada, la de la app abierta, la última vez que se
    vio abierta, o la instalación del juego en Steam/Epic/Riot. Con la ruta salen su nombre y su icono originales."""
    running = {}
    for q in native.procs().values():  # sin abrir procesos: rutas leídas del sistema
        if q.name.lower() not in running and (exe := native.image_path(q.pid)):
            running[q.name.lower()] = exe
    known = _read_json(APP_PATHS) or {}
    inv = _installed_paths() if names else {}
    out, found = {}, {}
    for a in names:
        n = a.get("name", "")
        k = n.lower()
        path = a.get("path") or running.get(k) or inv.get(k) or known.get(k, "")
        if path and not Path(path).exists():
            path = ""
        if not path and k not in known:  # se busca una sola vez; "" = no está instalado en sitios conocidos
            path = found[k] = _find_installed(n)
            known[k] = path
        out[k] = _app_meta(n, path)
    if found:
        with contextlib.suppress(OSError):
            DATA.mkdir(parents=True, exist_ok=True)
            APP_PATHS.write_text(json.dumps(known, indent=1), encoding="utf-8")
    return out


def gm_list_processes(_a=None):
    win, by = _window_pids(), {}
    windir = os.environ.get("SystemRoot", r"C:\Windows").lower()
    for q in native.procs().values():  # sin abrir procesos: nombre, ruta y memoria salen de la tabla del sistema
        name = q.name
        if not name or q.pid in (0, 4):
            continue
        e = by.get(name.lower())
        if e is None:
            e = by[name.lower()] = {"name": name, "path": native.image_path(q.pid), "icon": None, "count": 0,
                                    "memory": 0, "has_window": False, "protected": False}
        e["count"] += 1
        e["memory"] += q.wset  # = rss de psutil (WorkingSetSize)
        e["has_window"] |= q.pid in win
        e["protected"] |= name.lower() in PROTECTED or (e["path"] or "").lower().startswith(windir)
    for e in by.values():
        e.update(_app_meta(e["name"], e["path"]))
    _remember_paths({k: e["path"] for k, e in by.items() if e["path"] and not e["protected"]})
    return sorted(by.values(), key=lambda e: -e["memory"])


# ---------------------------------------------------------------- historial: lo que ZDGE cambió y se puede deshacer

_CLEAN = {"at": 0.0, "items": []}  # último escaneo de Limpieza: «Limpiar» lo reutiliza en vez de volver a medir
_CLEAN_LOCK = threading.Lock()
CLEAN_FRESH_S = 15 * 60


def cleanup_preview(_a=None):
    import cleanup
    items = cleanup.find()
    _CLEAN.update(at=time.time(), items=items)
    return {"items": items, "min_age_hours": cleanup.MIN_AGE_HOURS}


def cleanup_apply(a=None):
    """Borra solo las categorías elegidas en la interfaz (todas si no se elige ninguna). Usa el escaneo que ya ve la
    interfaz si es reciente (medir todo otra vez tardaba un minuto con la barra parada en 0 %); si no, mide solo las
    categorías elegidas. Emite cleanup://progress mientras borra."""
    import cleanup
    if not _CLEAN_LOCK.acquire(blocking=False):
        raise RuntimeError("Ya hay una limpieza en marcha")
    try:
        return _cleanup_apply(cleanup, set((a or {}).get("ids") or []))
    finally:
        _CLEAN_LOCK.release()


def _cleanup_apply(cleanup, wanted: set[str]):
    if time.time() - _CLEAN["at"] < CLEAN_FRESH_S and _CLEAN["items"]:
        items = [i for i in _CLEAN["items"] if not wanted or i["id"] in wanted]
    else:
        emit("cleanup://progress", {"pct": 0, "bytes": 0, "total": 0, "measuring": True})
        items = cleanup.find(only=wanted or None)
    if not items:
        return {"files": 0, "bytes": 0, "errors": 0, "by_id": {}}
    total = sum(i.get("bytes", 0) for i in items) or 1
    # carpetas de Windows (Windows Update, C:\Windows\Temp...): esta interfaz corre sin administrador y ahí cada
    # archivo fallaría con «acceso denegado»; esa parte la hace un proceso elevado, con un solo aviso de UAC
    adm = [] if native.is_admin() else [i for i in items if i.get("admin")]
    # la barra se reparte: primero lo tuyo, luego (con permiso) lo de Windows. La primera parte nunca pasa de su
    # tramo: apply() termina diciendo «100 %» y eso dejaba la barra llena antes de empezar lo de Windows
    adm_bytes = sum(i.get("bytes", 0) for i in adm)
    first = total - adm_bytes

    def progress(done_bytes, _total, _pct):
        d = min(done_bytes, first)
        emit("cleanup://progress", {"pct": min(100, d * 100 // total), "bytes": d, "total": total})

    emit("cleanup://progress", {"pct": 0, "bytes": 0, "total": total})
    res = cleanup.apply(items, progress=progress, admin=False if adm else None)
    denied: list[str] = []
    if adm:
        res2 = _clean_elevated([i["id"] for i in adm], first, total)
        if res2 is None:
            denied = [i["id"] for i in adm]
            for i in adm:  # lo que no se borró por no aceptar el aviso cuenta como no borrado
                res.setdefault(i["id"], {"bytes": 0, "files": 0, "errors": 0})["errors"] += i.get("files", 0)
        else:
            for k, v in res2.items():
                r = res.setdefault(k, {"bytes": 0, "files": 0, "errors": 0})
                for f in ("bytes", "files", "errors"):
                    r[f] += v.get(f, 0)
    out = {"files": sum(v["files"] for v in res.values()), "bytes": sum(v["bytes"] for v in res.values()),
           "errors": sum(v["errors"] for v in res.values()), "by_id": res, "admin_denied": denied}
    # el escaneo guardado ya no vale para lo que se acaba de limpiar
    _CLEAN["items"] = [i for i in _CLEAN["items"] if i["id"] not in res or i["id"] in denied]
    emit("cleanup://progress", {"pct": 100, "bytes": total, "total": total, "done": True})
    return out


class _SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
                ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]


def _runas_process(args: list[str]):
    """Como _runas, pero devuelve el proceso elevado (handle) para seguirlo; None si no se aceptó el aviso."""
    exe = Path(sys.executable).with_name("pythonw.exe")
    exe = exe if exe.exists() else Path(sys.executable)
    params = " ".join(f'"{a}"' for a in [str(ROOT / "zdge.py"), *args])
    SEE_MASK_NOCLOSEPROCESS, SEE_MASK_NOASYNC = 0x40, 0x100
    info = _SHELLEXECUTEINFOW(cbSize=ctypes.sizeof(_SHELLEXECUTEINFOW), fMask=SEE_MASK_NOCLOSEPROCESS | SEE_MASK_NOASYNC,
                              lpVerb="runas", lpFile=str(exe), lpParameters=params, lpDirectory=str(ROOT), nShow=0)
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(info)) or not info.hProcess:
        return None
    return info.hProcess


def _clean_elevated(ids: list[str], done_before: int, total: int) -> dict | None:
    """Limpia las categorías que piden administrador en un proceso elevado y pasa su avance a la barra.
    None si el usuario no aceptó el aviso de Windows."""
    k32 = ctypes.windll.kernel32
    prog = DATA / f"cleanup-progress-{os.getpid()}.json"
    prog.unlink(missing_ok=True)
    emit("cleanup://progress", {"pct": min(100, done_before * 100 // total), "bytes": done_before, "total": total,
                                "admin_wait": True})
    h = _runas_process(["clean", "--admin-only", "--ids", ",".join(ids), "--progress", str(prog),
                        "--total", str(max(1, total - done_before))])
    if h:  # ya aceptado: el proceso elevado manda desde aquí
        emit("cleanup://progress", {"pct": min(100, done_before * 100 // total), "bytes": done_before, "total": total})
    if not h:
        return None
    last: dict = {}
    try:
        while True:
            exited = k32.WaitForSingleObject(h, 250) == 0
            with contextlib.suppress(OSError, ValueError):
                last = json.loads(prog.read_text(encoding="utf-8"))
            d = done_before + int(last.get("bytes", 0))
            emit("cleanup://progress", {"pct": min(100, d * 100 // total), "bytes": min(d, total), "total": total})
            if last.get("done") or exited:
                return last.get("by_id") or {}
    finally:
        k32.CloseHandle(h)
        prog.unlink(missing_ok=True)


# ---------------------------------------------------------------- apps instaladas: desinstalar por peso y quitar restos

def _icon_url(sources: list[str]) -> str | None:
    sources = [x for x in sources if x]
    if not sources:
        return None
    iid = hashlib.sha1("|".join(sources).lower().encode()).hexdigest()[:16]
    ICON_PATHS[iid] = sources
    return f"/icon/{iid}.png?t={TOKEN}"


def apps_list(_a=None):
    import apps
    r = apps.list_apps()
    for a in r["apps"]:
        a["icon"] = _icon_url(a.pop("icon_srcs", []))
    return r


def apps_uninstall(a):
    import apps
    return apps.uninstall(str((a or {}).get("id", "")))


def apps_status(a):
    import apps
    return apps.status(str((a or {}).get("id", "")))


ISOLATE = ("app", "voice", "frozen")


def _isolated(run: list[dict]) -> dict:
    """Una tanda de procesos apartados, en una línea: «148 procesos de 25 apps → núcleos de ahorro: chrome ×40…».
    Un navegador son decenas de procesos: una línea por proceso llenaba el historial de «git → núcleos de ahorro»."""
    by_pid = {e.get("pid", f"#{i}"): e for i, e in enumerate(run)}
    n = len(by_pid)
    counts = collections.Counter(_app(e.get("name", "")) for e in by_pid.values())
    frozen = sum(e.get("kind") == "frozen" for e in by_pid.values())
    top = [f"{a} ×{c}" if c > 1 else a for a, c in counts.most_common(3)]
    more = len(counts) - len(top)
    es_top = ", ".join(top) + (f" y {more} más" if more else "")
    en_top = ", ".join(top) + (f" and {more} more" if more else "")
    if len(counts) == 1:
        (only, _), = counts.items()
        text = _b(f"{n} procesos de {only} → núcleos de ahorro", f"{n} {only} processes → efficiency cores")
    else:
        text = _b(f"{n} procesos de {len(counts)} apps → núcleos de ahorro: {es_top}",
                  f"{n} processes from {len(counts)} apps → efficiency cores: {en_top}")
    if frozen:
        text = {k: v + (f" · {frozen} en pausa" if k == "es" else f" · {frozen} paused") for k, v in text.items()}
    return {"t": run[-1]["t"], "kind": "app", "text": text, "tone": "ok"}


def _services(run: list[dict]) -> dict:
    """La tanda de servicios en una línea: «5 servicios en pausa: Windows Update, BITS… · 9 ya estaban parados»."""
    def names(result: str, lang: str) -> list[str]:
        return list(dict.fromkeys(_svc(e.get("name", ""), lang) for e in run if e.get("result") == result))

    def listed(xs: list[str], more: str) -> str:
        return ", ".join(xs[:4]) + (f" {more} {len(xs) - 4}" if len(xs) > 4 else "")
    stopped = sum(e.get("result") == "stopped" for e in run)
    idle = len(run) - stopped
    if stopped:
        es = f"{stopped} servicios en pausa: {listed(names('stopped', 'es'), 'y')}" + (" más" if len(names('stopped', 'es')) > 4 else "")
        en = f"{stopped} services paused: {listed(names('stopped', 'en'), 'and')}" + (" more" if len(names('stopped', 'en')) > 4 else "")
        if idle:
            es, en = es + f" · {idle} ya estaban parados", en + f" · {idle} were already stopped"
    else:
        es = f"{idle} servicios ya estaban parados: {listed(names('idle', 'es'), 'y')}" + (" más" if len(names('idle', 'es')) > 4 else "")
        en = f"{idle} services were already stopped: {listed(names('idle', 'en'), 'and')}" + (" more" if len(names('idle', 'en')) > 4 else "")
    return {"t": run[-1]["t"], "kind": "svc", "text": _b(es, en), "tone": "ok"}


def _group(e: dict):
    """Qué líneas seguidas se juntan: los procesos apartados, y los servicios pausados o ya parados."""
    k = e.get("kind")
    if k in ISOLATE:
        return "isolate"
    if k == "svc" and e.get("result") in ("stopped", "idle"):
        return "svc"
    return None


def _lines(events: list[dict]) -> list[dict]:
    """Los pasos en palabras, en orden; lo que pasa en tanda (procesos, servicios) va junto en una línea."""
    out: list[dict] = []
    run: list[dict] = []

    def flush() -> None:
        if len(run) == 1:
            out.append(_line(run[0]))
        elif run:
            out.append(_isolated(run) if _group(run[0]) == "isolate" else _services(run))
        run.clear()
    for e in events:
        g = _group(e)
        if g is not None and (not run or _group(run[0]) == g):
            run.append(e)
            continue
        x = None
        if g is None:
            with contextlib.suppress(KeyError, TypeError):
                x = _line(e)
            if not x:
                continue  # lo que no se enseña (svc_try entre servicio y servicio) no corta la tanda
        flush()
        if g is not None:
            run.append(e)
        else:
            out.append(x)
    flush()
    return [x for x in out if x]


def apps_remove_leftovers(a):
    import apps
    a = a or {}
    return apps.remove_leftovers(str(a.get("id", "")), [str(i) for i in a.get("ids") or []])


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
