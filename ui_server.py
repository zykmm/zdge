"""Interfaz gráfica de ZDGE: sirve ui/dist y traduce cada comando de la interfaz a ZDGE.

Ligero a propósito: solo librería estándar + psutil. Escucha en 127.0.0.1 y exige un token aleatorio en cada
petición (ninguna web abierta en el navegador puede mandarle órdenes). Abre la interfaz en una ventana de Edge en modo
app y se apaga solo cuando esa ventana se cierra. El servicio de juego (zdge.py service) es independiente: la interfaz
solo lo configura y lee lo que escribe en data/.
"""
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
import threading
import time
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
DIST = ROOT / "ui" / "dist"
UI_SETTINGS = DATA / "ui_settings.json"
VERSION = "1.0.0"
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


def _ping_loop() -> None:
    """ICMP con IcmpSendEcho cada 5 s (lo que hace `ping`, sin abrir un proceso)."""
    try:
        ip = ctypes.WinDLL("iphlpapi")
        h = ip.IcmpCreateFile()
        addr = int.from_bytes(socket.inet_aton(PING["host"]), "little")
        buf = ctypes.create_string_buffer(64)
        while True:
            n = ip.IcmpSendEcho(h, addr, b"zdge", 4, None, buf, 64, 1000)
            PING["ms"] = int.from_bytes(buf.raw[8:12], "little") if n else None
            time.sleep(5)
    except OSError:
        pass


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
    return json.loads((ROOT / "config.json").read_text(encoding="utf-8"))


def _save_cfg(cfg: dict) -> None:
    (ROOT / "config.json").write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")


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
        "services_aggressive": bool(cfg.get("aggressive_services")),
        "io_priority": False, "gpu_preference": False, "no_core0": False, "kill_explorer": False,
        "remove_temp": False, "power_plan": False,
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
    n = 0
    for pid, r in (state or {}).items():
        if not r.get("suspended") or str(r.get("name", "")).lower() not in gone:
            continue
        with contextlib.suppress(psutil.Error, ValueError):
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
            if autostart.registered() is None or not autostart.task_current():
                pass  # First installation is an explicit action in the original UI.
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
    return {"running": running, "outdated": _engine_outdated(running, svc), "active": active,
            "game": st.get("game") if active else None, "phase": phase,
            "game_name": _pretty(st["game"]) if active else None,
            "profile": "", "processes": st.get("processes", 0) if active else 0,
            "frozen": st.get("frozen", 0) if active else 0, "ram_freed_mb": 0,
            "applied": ["services"] if active and st.get("services") else [], "failed": [], "freeze_failed": 0,
            "explorer_closed": False, "elevated": bool(svc.get("elevated")), "standby_mb": 0,
            "free_mb": vm.available // 2**20, "standby_cleans": 0}


def gm_state(_a=None):
    try:
        hybrid = len(set(native.cpu_efficiency_classes().values())) > 1
    except OSError:
        hybrid = False
    s = _settings()
    return {"settings": s, "status": gm_status(), "icons": {},
            "apps": _apps_meta(s.get("games", []) + s.get("freeze_apps", [])), "helper_found": True,
            "autostart": autostart.registered() is not None, "hybrid": hybrid, "power_plan": None,
            "total_ram_mb": psutil.virtual_memory().total // 2**20}


def gm_apply(a):
    """Guarda los ajustes. Encender/apagar no se hace desde aquí: Game Mode está siempre activo y solo se apaga en
    Administrador de tareas › Aplicaciones de arranque."""
    _apply_settings(a.get("settings") or {})
    return {"settings": _settings(), "status": gm_status(), "warning": None}


def gm_set_enabled(_a=None):
    return {"settings": _settings(), "status": gm_status(), "warning": None}


def gm_install(_a=None):
    if not (ROOT / "ZDGE.exe").is_file():
        raise RuntimeError("ZDGE.exe is missing / Falta ZDGE.exe. Install a release or build the desktop app.")
    if not _runas(["install"]):
        raise RuntimeError("Permission was not granted / No se concedió el permiso de Windows.")
    return {"requested": True}


def _flag(name: str):
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / name).write_text("1", encoding="utf-8")
    time.sleep(1.5)
    return gm_status()


def gm_sessions(_a=None):
    out = []
    path = DATA / "sessions.jsonl"
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines()[-30:]:
        with contextlib.suppress(ValueError, KeyError, TypeError):
            r = json.loads(line)
            m = r.get("metrics") or {}
            started = time.mktime(time.strptime(r["ts"], "%Y-%m-%d %H:%M"))
            tags = []
            if m.get("avg_fps"):
                tags += [f"{m['avg_fps']:.0f} FPS", f"1 % low {m.get('p1_low', 0):.0f}"]
            if m.get("stutter_per_min") is not None:
                tags.append(f"{m['stutter_per_min']} tirones/min")
            neck = (m.get("pacing") or {}).get("bottleneck") or {}
            if neck.get("cpu_ceiling"):
                cpu = round(100 - neck["gpu_bound_pct"], 1)
                tags.append(f"limita la {'CPU' if cpu >= 50 else 'GPU'} ({max(cpu, 100 - cpu):.0f} %)")
            cap = (m.get("pacing") or {}).get("cap")
            if cap:
                tags.append(f"límite estable {cap} FPS")
            failed = [f"culpable: {c['name']}" for c in m.get("culprits") or []]
            out.append({"game": r["game"], "profile": "", "started": started, "ended": started + 60 * r["minutes"],
                        "frozen_processes": 0, "ram_freed": 0, "applied": tags, "failed": failed})
    return out[::-1]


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
SERVICE_NAMES = {
    "wsearch": "Búsqueda de Windows", "dosvc": "Optimización de distribución", "wuauserv": "Windows Update",
    "usosvc": "Orquestador de actualizaciones", "bits": "Descargas en segundo plano (BITS)",
    "wersvc": "Informes de errores", "diagtrack": "Telemetría de Microsoft", "mapsbroker": "Mapas sin conexión",
    "inventorysvc": "Inventario de apps", "sysmain": "SysMain (precarga de apps)",
    "cdpsvc": "Dispositivos conectados", "pcasvc": "Asistente de compatibilidad", "edgeupdate": "Actualizador de Edge",
    "edgeupdatem": "Actualizador de Edge", "gupdate": "Actualizador de Google", "gupdatem": "Actualizador de Google",
    "spooler": "Cola de impresión", "storsvc": "Servicio de almacenamiento",
}


def _svc(name: str) -> str:
    return SERVICE_NAMES.get(name.lower(), name)


def _app(name: str) -> str:
    return name.rsplit(".", 1)[0] if name.lower().endswith(".exe") else name


def _line(e: dict) -> dict | None:
    k, n = e.get("kind"), e.get("name", "")
    text = {
        "start": f"{_pretty(n)} detectado: empieza la optimización",
        "ram": f"Memoria liberada para el juego: {e.get('mb', 0)} MB",
        "prio": f"Prioridad alta para {_pretty(n)}",
        "prio_denied": f"Windows no dejó subir la prioridad de {_pretty(n)}",
        "anticheat": "Juego con anticheat: no se toca, solo se aparta lo demás",
        "measure": "Midiendo tus FPS en segundo plano",
        "app": f"{_app(n)} → núcleos de ahorro",
        "frozen": f"{_app(n)} en pausa mientras juegas",
        "resumed": f"{_app(n)} vuelve a funcionar (lo quitaste de la lista)",
        "voice": f"{_app(n)} → núcleos de ahorro (sin tocar su audio)",
        "svc_wait": f"Los servicios se pausan en {e.get('seconds', 0)} s, cuando el anticheat ya arrancó",
        "no_admin": "Sin permisos de administrador: los servicios no se pueden pausar",
        "svc_hot": f"{_svc(n)} gastaba CPU en plena partida: pausado",
        "restore": f"Juego cerrado: {e.get('processes', 0)} apps y {e.get('services', 0)} servicios devueltos a la normalidad",
    }.get(k)
    if k == "svc":
        text = {"stopped": f"{_svc(n)}: pausado", "failed": f"{_svc(n)}: Windows no dejó pausarlo",
                "skipped": f"{_svc(n)}: se deja en marcha ({e.get('why')})",
                "idle": f"{_svc(n)}: ya estaba parado"}.get(e.get("result"))
    if not text:
        return None
    tone = "warn" if k in ("prio_denied", "no_admin") or e.get("result") == "failed" else \
        "done" if k in ("restore",) else "ok"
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
    if active and (not start or start["t"] < st.get("started", 0) - 60):
        # motor de una versión anterior: no deja el detalle paso a paso, pero status.json dice lo esencial
        return {"active": True, "game": _pretty(st.get("game", "")), "since": st.get("started"), "finished": False,
                "apps": st.get("processes", 0), "frozen": st.get("frozen", 0), "svc_done": 0, "svc_total": 0,
                "svc_stopped": 0, "svc_current": None, "svc_wait_until": None, "svc_legacy": bool(st.get("services")),
                "ram_mb": 0, "items": [], "legacy": True}
    return {
        "active": active, "game": _pretty(start["name"]) if start else None, "since": start["t"] if start else None,
        "finished": any(e.get("kind") == "restore" for e in events),
        "apps": sum(e.get("kind") in ("app", "voice") for e in events),
        "frozen": max(0, sum(e.get("kind") == "frozen" for e in events) - sum(e.get("kind") == "resumed" for e in events)),
        "svc_done": len(svc), "svc_total": total, "svc_stopped": sum(e.get("result") == "stopped" for e in svc),
        "svc_current": _svc(current) if current else None,
        "svc_wait_until": next((e["t"] + e.get("seconds", 0) for e in events if e.get("kind") == "svc_wait"), None),
        "ram_mb": sum(e.get("mb", 0) for e in events if e.get("kind") == "ram"),
        "items": [x for x in map(_line, events[-150:]) if x][::-1],
    }


# ---------------------------------------------------------------- "Revisar mi PC": comprobaciones reales, una a una
SCAN = {"running": False, "steps": [], "done": False}
SCAN_STEPS = ["apps", "cores", "services", "ram", "tweaks", "irq", "games", "service"]


def _scan_step(key: str) -> dict:
    cfg = _cfg()
    if key == "apps":
        windir = os.environ.get("SystemRoot", r"C:\Windows").lower()
        procs = []
        for p in psutil.process_iter(["name", "exe"]):
            exe = (p.info["exe"] or "").lower()
            if exe and not exe.startswith(windir) and (p.info["name"] or "").lower() not in PROTECTED:
                procs.append(p)
        for p in procs:
            with contextlib.suppress(psutil.Error):
                p.cpu_percent(None)
        time.sleep(1)
        cpu = 0.0
        for p in procs:
            with contextlib.suppress(psutil.Error):
                cpu += p.cpu_percent(None)
        cpu /= psutil.cpu_count()
        names = len({(p.info["name"] or "").lower() for p in procs})
        return {"title": "Apps en segundo plano", "tone": "info",
                "text": f"{names} apps abiertas usan ahora un {cpu:.0f} % de la CPU. Al jugar, ZDGE las aparta para que no "
                        "le quiten potencia al juego."}
    if key == "cores":
        try:
            topo = native.cpu_topology()
            top = max(e for e, _ in topo.values())
            fast = len({c for e, c in topo.values() if e == top})
            slow = len({c for e, c in topo.values() if e != top})
        except (OSError, ValueError):
            fast, slow = psutil.cpu_count(False), 0
        if slow:
            return {"title": "Núcleos del procesador", "tone": "ok",
                    "text": f"Tu CPU tiene {fast} núcleos rápidos y {slow} de ahorro. ZDGE deja los rápidos solo para el juego."}
        return {"title": "Núcleos del procesador", "tone": "info",
                "text": "Tu CPU no tiene núcleos de ahorro: ZDGE baja la prioridad del resto de apps en su lugar."}
    if key == "services":
        names = list(cfg.get("hibernate_services") or [])
        if cfg.get("aggressive_services"):
            names += ["SysMain", "CDPSvc", "PcaSvc", "edgeupdate", "gupdate", "Spooler"]
        running = []
        for n in names:
            with contextlib.suppress(psutil.Error, OSError):
                if psutil.win_service_get(n).status() == "running":
                    running.append(_svc(n))
        if not names:
            return {"title": "Servicios de Windows", "tone": "warn",
                    "text": "La pausa de servicios está apagada. Actívala en Game Mode para quitar carga mientras juegas."}
        return {"title": "Servicios de Windows", "tone": "ok" if running else "info",
                "text": (f"{len(running)} servicios activos ({', '.join(running[:3])}{'…' if len(running) > 3 else ''}) "
                         "se pausarán mientras juegas.") if running else "Ninguno de los servicios que molestan está activo ahora."}
    if key == "ram":
        vm = psutil.virtual_memory()
        free, total = vm.available / 2**30, vm.total / 2**30
        return {"title": "Memoria RAM", "tone": "ok" if free >= 4 else "warn",
                "text": f"{free:.1f} GB libres de {total:.1f} GB.".replace(".", ",", 2).replace("GB,", "GB.")
                        + ("" if free >= 4 else " Va justa: cierra lo que no uses antes de jugar.")}
    if key == "tweaks":
        import fixes
        try:
            bad = fixes.find()
        except OSError:
            bad = []
        if bad:
            return {"title": "Ajustes de otros optimizadores", "tone": "warn",
                    "text": f"Hay {len(bad)} ajuste{'s' if len(bad) > 1 else ''} de otros programas que frena{'n' if len(bad) > 1 else ''} "
                            "tu CPU. Para quitarlos: abre una terminal como administrador y ejecuta  python zdge.py fix --apply"}
        return {"title": "Ajustes de otros optimizadores", "tone": "ok",
                "text": "No hay ajustes dañinos de otros optimizadores."}
    if key == "irq":
        import irq
        try:
            devs = [d for d in irq.devices() if d["kind"] in ("usb", "net", "audio")]
        except OSError:
            devs = []
        moved = [d for d in devs if d["policy"] == 4]
        return {"title": "Ratón, red y audio", "tone": "ok" if moved else "info",
                "text": (f"{len(moved)} de {len(devs)} dispositivos ya atienden sus interrupciones lejos del juego.")
                if moved else f"{len(devs)} dispositivos (USB, red, audio) usan el reparto de Windows. Si notas tirones con "
                              "el ratón, ZDGE puede apartarlos del juego (python zdge.py irq)."}
    if key == "games":
        s = [x for x in zdge_stats() if x["minutes"] >= 5]
        if not s:
            return {"title": "Tus partidas", "tone": "info", "text": "Aún no hay partidas medidas. Juega con Game Mode activado."}
        last = s[-1]
        return {"title": "Tus partidas", "tone": "ok",
                "text": f"{len(s)} partidas medidas. La última, {last['game']}: {last['avg']} FPS de media y "
                        f"{last['p1']} en los peores momentos."}
    if key == "service":
        if _service_running():
            return {"title": "Game Mode", "tone": "ok", "text": "Está activo y vigilando tus juegos."}
        return {"title": "Game Mode", "tone": "warn",
                "text": "Está apagado: actívalo en Inicio para que ZDGE optimice cada juego al abrirlo."}
    return {"title": key, "tone": "info", "text": ""}


def _scan_run() -> None:
    for key in SCAN_STEPS:
        SCAN["current"] = key
        t0 = time.time()
        try:
            res = _scan_step(key)
        except Exception as e:  # una comprobación rota no tumba el resto
            res = {"title": key, "tone": "info", "text": f"No se pudo comprobar ({e})."}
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


ICON_PATHS: dict[str, str] = {}  # id del icono -> .exe (solo rutas que la propia interfaz ha listado)


def _app_meta(name: str, path: str = "", icon_src: str = "") -> dict:
    """Nombre e icono originales de una app, para enseñarla como en Windows: 'Brave Browser' con su león.
    icon_src: un icono mejor que el del .exe (Riot guarda el de 256 px aparte; el del .exe es de 32)."""
    base = name.rsplit(".", 1)[0]
    known = PRETTY.get(base.replace("-Win64-Shipping", "").replace("_", " ").lower().replace(" ", ""))
    title = known or (appinfo.title(path, name) if path else appinfo.pretty_stem(base))
    icon_src = icon_src or _installed_icons().get(name.lower(), "")
    icon = None
    if path or icon_src:
        src = icon_src or path
        iid = hashlib.sha1(src.lower().encode()).hexdigest()[:16]
        ICON_PATHS[iid] = src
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


def _installed_icons() -> dict[str, str]:
    return {g["exe"].lower(): g["icon"] for g in _INSTALLED[1] if g.get("icon")}  # sin forzar la búsqueda


def _installed_paths() -> dict[str, str]:
    return {g["exe"].lower(): g["path"] for g in _installed()}


def games_installed(_a=None):
    """Para "Añadir juego": tus juegos instalados con su nombre e icono originales, sin tener que abrirlos."""
    out = []
    for g in _installed():
        meta = _app_meta(g["exe"], g["path"], g.get("icon", ""))
        out.append({"name": g["exe"], "path": g["path"], "store": g["store"],
                    "title": g["title"] if g["store"] != "Windows" and g["title"] else meta["title"],
                    "icon": meta["icon"]})
    return out


def _apps_meta(names: list[dict]) -> dict:
    """Para las listas guardadas (juegos, apps en pausa): la ruta guardada, la de la app abierta, la última vez que se
    vio abierta, o la instalación del juego en Steam/Epic/Riot. Con la ruta salen su nombre y su icono originales."""
    running = {}
    for p in psutil.process_iter(["name", "exe"]):
        if p.info["name"] and p.info["exe"]:
            running.setdefault(p.info["name"].lower(), p.info["exe"])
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
    for p in psutil.process_iter(["name", "exe", "memory_info"]):
        name = p.info["name"] or ""
        if not name or p.pid in (0, 4):
            continue
        e = by.setdefault(name.lower(), {"name": name, "path": p.info["exe"] or "", "icon": None, "count": 0,
                                         "memory": 0, "has_window": False, "protected": False})
        e["count"] += 1
        e["memory"] += p.info["memory_info"].rss if p.info["memory_info"] else 0
        e["has_window"] |= p.pid in win
        e["protected"] |= name.lower() in PROTECTED or (e["path"] or "").lower().startswith(windir)
    for e in by.values():
        e.update(_app_meta(e["name"], e["path"]))
    _remember_paths({k: e["path"] for k, e in by.items() if e["path"] and not e["protected"]})
    return sorted(by.values(), key=lambda e: -e["memory"])


# ---------------------------------------------------------------- historial: lo que ZDGE cambió y se puede deshacer
def history_list(_a=None):
    out = []
    for name, kind in (("fixes_backup.json", "fix"), ("irq_backup.json", "irq")):
        for i, it in enumerate(_read_json(DATA / name) or []):
            out.append({"id": f"{kind}:{i}", "kind": kind, "title": it.get("desc") or it.get("name"),
                        "at": (DATA / name).stat().st_mtime, "undone": False})
    return out


def open_url(a):
    url = str(a.get("url", ""))
    if url.startswith(("https://", "http://")):
        os.startfile(url)


COMMANDS = {
    "system_stats": system_stats,
    "app_version": lambda a: VERSION,
    "open_url": open_url,
    "set_language": lambda a: None,
    "gm_get_state": gm_state,
    "gm_get_status": gm_status,
    "gm_apply": gm_apply,
    "gm_set_enabled": gm_set_enabled,
    "gm_install": gm_install,
    "gm_open_taskmgr": gm_open_taskmgr,
    "gm_stop_now": lambda a: _flag("stop.flag"),
    "gm_unfreeze_now": lambda a: _flag("unfreeze.flag"),
    "gm_sessions": gm_sessions,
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
    "update_supported": lambda a: False,
    "update_check": lambda a: {"kind": "none"},
}


def _default(cmd: str):
    """Comandos de pantallas que ZDGE no tiene: una respuesta vacía con la forma esperada, para que nada se rompa."""
    if cmd in ("network_list", "cpu_list", "gpu_list", "opts_list", "sec_list"):
        return {"tweaks": [], "recommended": [], "vendor": None, "brand": None}
    if cmd.endswith(("_list", "_backups", "_sessions", "_installs", "_profiles", "_users", "_leftovers",
                     "_largest", "_children", "_drives", "_caches")) or cmd in ("tweaks_status", "games_detect",
                                                                                "exe_icons", "bench_list"):
        return []
    if cmd.endswith(("_exists", "_is_running", "_has_backup")):
        return False
    return None


UNKNOWN: set[str] = set()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # silencioso: nada de consola
        pass

    def _ok(self) -> bool:
        if self.headers.get("X-ZDGE") == TOKEN or f"t={TOKEN}" in self.path:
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
        args = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        fn = COMMANDS.get(cmd)
        if fn is None:
            if cmd not in UNKNOWN:
                UNKNOWN.add(cmd)
                with contextlib.suppress(OSError):
                    with open(DATA / "ui_unknown.log", "a", encoding="utf-8") as f:
                        f.write(cmd + "\n")
            return self._json(200, {"result": _default(cmd)})
        try:
            self._json(200, {"result": fn(args)})
        except Exception as e:  # el error llega a la interfaz como texto, igual que con Tauri
            self._json(500, {"error": str(e) or type(e).__name__})

    def do_GET(self):
        path = self.path.split("?")[0]
        if path.startswith("/icon/"):
            if not self._ok():
                return
            exe = ICON_PATHS.get(path[len("/icon/"):].removesuffix(".png"))
            png = appinfo.icon_png(exe, DATA / "icons") if exe else None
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
        f = (DIST / path.lstrip("/")).resolve()
        if path == "/" or not f.is_file() or DIST.resolve() not in f.parents:
            f = DIST / "index.html"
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


def main(open_window: bool = True, port: int = 0, watchdog: bool = False) -> None:
    if not (DIST / "index.html").exists():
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

        def _watchdog():
            while True:
                time.sleep(5)
                if time.time() - LAST_PING[0] > 20:  # ventana cerrada
                    os._exit(0)
        threading.Thread(target=_watchdog, daemon=True).start()
    srv.serve_forever()


if __name__ == "__main__":
    main(open_window="--no-window" not in sys.argv, watchdog="--watchdog" in sys.argv,
         port=int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 0)
