"""Modo juego: el juego usa todos los núcleos; el software de terceros confinado en 4 dimensiones
(núcleos E, EcoQoS, prioridad de memoria y de E/S); procesos marcados congelados en RAM; telemetría
por proceso, throttling y frametimes. Todo se revierte al cerrar el juego."""
import contextlib
import errno
import glob
import json
import ntpath
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil

import audit
import bench
import culprit
import dpc
import frametrace
import games
import irq
import livefps
import migrate
import native
import pacing
import sensors
import summary
import paths
from audit import is_third_party

NORMAL, BELOW, ABOVE = psutil.NORMAL_PRIORITY_CLASS, psutil.BELOW_NORMAL_PRIORITY_CLASS, psutil.ABOVE_NORMAL_PRIORITY_CLASS
HOSTILE_CPU, HOSTILE_CTX = 0.01, 500  # >1 % de un núcleo o >500 cambios de contexto/s durante la partida
PERF_LIMIT = r"\Processor Information(_Total)\% Performance Limit"
# Voz/overlay: no se congelan ni se les baja prioridad (cortaría el audio), pero sí se sacan de los núcleos del juego.
# Discord gastaba 11-23 % de un núcleo P en cada partida sin que ZDGE lo tocara (estaba en games.PROTECT).
CONFINE = ["discord"]
# Mantenimiento de Windows: viven en System32 (no son "de terceros") pero no deben competir con el juego. En una
# partida de Fortnite wuaucltcore.exe (Windows Update) usaba un núcleo entero y TiWorker instalaba a la vez.
WINDOWS_BACKGROUND = ["wuaucltcore.exe", "tiworker.exe", "mousocoreworker.exe", "compattelrunner.exe",
                      "searchindexer.exe", "searchprotocolhost.exe", "searchfilterhost.exe", "dismhost.exe",
                      "sihclient.exe", "musnotificationux.exe", "usoclient.exe"]
REHIBERNATE_S = 30  # Windows Update (UsoSvc, wuauserv) se vuelve a arrancar solo a mitad de partida
MAX_RESTOP = 3  # si Windows lo rearranca más veces, algo lo necesita: se deja en paz (pelear solo genera E/S y eventos)
ANTICHEAT_GRACE_S = 45  # los servicios se paran cuando el antitrampas ya arrancó (FACEIT/Vanguard miran Update y seguridad)
# Por defecto: servicios que despiertan con trabajo pesado y se restauran sin efectos visibles (reports/Servicios de
# Windows al jugar.md). InventorySvc: traza ETW con un núcleo saturado varios minutos cada 6 h.
HIBERNATE_SAFE = ["WSearch", "DoSvc", "wuauserv", "UsoSvc", "BITS", "WerSvc", "DiagTrack", "MapsBroker", "InventorySvc"]
# Opt-in ("aggressive_services": true): sin beneficio medido o cuestan alguna función (Phone Link, impresora...).
HIBERNATE_AGGRESSIVE = ["SysMain", "CDPSvc", "PcaSvc", "edgeupdate", "edgeupdatem", "gupdate", "gupdatem", "Spooler"]
# Solo si consumen: StorSvc gastó un 8 % de un núcleo en una partida y nada en las demás.
# GhostTuneSensors (el servicio de sensores de Ghost Tune, la app anterior del mismo autor): en reposo no gasta nada, pero al detectar un juego
# lee los sensores con un driver de kernel (PawnIO) y llegó al 68 % de un núcleo; con él instalado, Fortnite pasó de
# 3,5 a 6,8 ms de CPU por fotograma (de ~250 a ~142 FPS). Pausarlo no rompe nada: Ghost Tune solo deja de ver sensores hasta que acaba la partida.
REACTIVE = ["StorSvc", "CDPSvc", "GhostTuneSensors"]
REACTIVE_CPU, REACTIVE_HOT_S = 0.03, 20  # >3 % de un núcleo durante 20 s seguidos
# Modo ligero: lo que Game Mode hace por defecto en todos los PCs (antes, solo en los modestos: ≤ 8 GB de RAM,
# ≤ 4 núcleos o Windows en disco duro). En un PC potente apenas se nota; en uno de 4 GB con disco duro, SysMain, el
# indexador o el actualizador de Google se comen la RAM y el disco que el juego necesita. Siempre solo durante la
# partida y restaurando al salir:
# también el nivel agresivo de servicios y los servicios de terceros en inicio automático (actualizadores, ayudantes
# de apps), vacía de la RAM las apps de fondo y pone el modo de energía en "Máximo rendimiento".
# Nunca se paran los servicios de terceros que controlan algo que se usa al jugar: drivers, audio, periféricos,
# ventiladores y modos de energía del fabricante del portátil, VPN, antitrampas y las tiendas de juegos (Steam y Epic
# los necesitan VAC y Easy Anti-Cheat).
LIGHT_KEEP = ["nvidia", "amd", "radeon", "intel", "realtek", "audio", "sound", "nahimic", "dolby", "waves", "sonic",
              "logitech", "lghub", "logioptions", "razer", "corsair", "steelseries", "hyperx", "roccat", "wooting",
              "asus", "armoury", "msi", "lenovo", "vantage", "legion", "dell", "alienware", "hpsvc", "omen", "acer",
              "predator", "nitro", "gigabyte", "aorus", "synaptics", "elan", "touchpad", "fan", "thermal", "battery",
              "power", "killer", "vpn", "wireguard", "openvpn", "tailscale", "zerotier", "hamachi", "nord", "proton",
              "steam", "epic", "battle.net", "blizzard", "ubisoft", "uplay", "eabackground", "origin", "rockstar",
              "riot", "vgc", "vgk", "anticheat", "battleye", "faceit", "parsec", "anydesk", "teamviewer", "rustdesk",
              "sunshine", "bluetooth", "defender", "security", "antivirus", "kaspersky", "eset", "avast", "avg",
              "bitdefender", "norton", "mcafee", "malwarebytes", "printer", "clicktorun", "office", "discord",
              "obs", "streamlabs", "spotify", "teams", "zoom", "slack", "whatsapp", "telegram", "zdge"]
# carpetas genéricas que no dicen de quién es el servicio (y en las que "rog", "ea"... aparecerían por casualidad)
_GENERIC = ("program files (x86)", "program files", "common files", "programdata", "windowsapps", "appdata")
# Más servicios de Windows que el modo ligero pausa: diagnóstico, telemetría, sincronización de correo y calendario,
# ubicación, el seguimiento de accesos directos, la salud de Update y la IA de Windows 11 (WSAIFabricSvc). Ninguno
# está en el camino de un juego, de la red, del audio ni de los mandos (reports/Servicios de Windows al jugar.md);
# los que no están en marcha no se tocan. Advanced SystemCare y Razer Cortex paran listas parecidas.
LIGHT_WINDOWS = ["DPS", "WdiServiceHost", "WdiSystemHost", "diagsvc", "TrkWks", "dmwappushservice", "lfsvc",
                 "WMPNetworkSvc", "uhssvc", "OneSyncSvc", "MessagingService", "WSAIFabricSvc", "SEMgrSvc", "wisvc",
                 "RetailDemo", "RemoteRegistry", "Fax", "MicrosoftEdgeElevationService"]
# Procesos que el modo ligero pausa solos (además de los que elijas): actualizadores, gestores de cierres y los
# widgets y Enlace Móvil de Windows. Esperan sin hacer nada útil durante la partida y despiertan a descargar o
# indexar; pausados no gastan CPU, disco ni red, y al cerrar el juego siguen donde estaban. Nada se cierra: no se
# pierde trabajo. Nunca los de las tiendas de juegos ni los que cuelgan del propio juego.
LIGHT_SUSPEND = ("update", "updater", "crashhandler", "crashpad", "crashreport", "widgets.exe", "widgetservice.exe",
                 "phoneexperiencehost.exe", "yourphone", "adobearm", "jusched", "reporter.exe")
TRIM_MIN_MB = 30  # apps de fondo con menos RAM no compensan el trabajo de vaciarlas
# Se vacían cuando el juego necesita la RAM (memoria disponible por debajo de esto), no nada más empezar: vaciar
# sin necesidad obliga a releer del disco toda la app al volver a ella o al cerrar el juego, y eso se nota.
TRIM_LOW_FRACTION, TRIM_LOW_MIN_MB = 0.15, 2048


def _try(fn, *args) -> bool:
    try:
        return fn(*args) is not False
    except psutil.Error:
        return False


def split_cpus(eff: dict[int, int]) -> tuple[list[int], list[int]]:
    """(cpus_juego, cpus_fondo) a partir de {cpu: EfficiencyClass}."""
    cpus, top = sorted(eff), max(eff.values())
    fast, slow = [c for c in cpus if eff[c] == top], [c for c in cpus if eff[c] != top]
    if slow:
        return fast, slow
    return cpus, cpus  # CPU no híbrida (incluye AMD X3D): nadie pierde núcleos; el fondo solo baja de prioridad


def resolve_cpus(cfg: dict) -> tuple[list[int], list[int]]:
    game, bg = cfg.get("game_cpus") or [], cfg.get("background_cpus") or []
    if game and bg and sorted(game + bg) == list(range(psutil.cpu_count())):  # calibrada en ESTA PC (no en otra)
        return game, bg
    return split_cpus(native.cpu_efficiency_classes())


def eligible(p, never: list[str], skip_pids: set[int], lib: games.Library, exe: str | None = None) -> bool:
    """Solo software de terceros (fuera de %SystemRoot%), nunca antitrampas/protegidos ni nosotros mismos.
    La ruta se lee del sistema (native.image_path), sin abrir el proceso."""
    if p.pid in skip_pids or p.pid == os.getpid():
        return False
    exe = exe if exe is not None else native.image_path(p.pid)
    if not exe:
        return False
    name = os.path.basename(exe).lower()
    return is_third_party(exe) and not lib.owns(exe) and not any(s in name for s in never)


# la ventana de ZDGE y su motor: pausarlos dejaría la app congelada en plena partida
NEVER_SUSPEND = {"zdge.exe", "pythonw.exe", "msedgewebview2.exe"}


def light_reasons(cfg: dict, hw: dict | None = None) -> list[str]:
    """Por qué va el modo ligero: 'ram', 'cores', 'hdd' (PC modesto) o 'all' (PC potente: va igual, es la base).
    Vacío = apagado. config light_mode: on (por defecto, todos los PCs) / auto (solo los modestos) / off."""
    mode = cfg.get("light_mode", "on")
    if mode == "off":
        return []
    reasons = native.low_end_reasons(hw if hw is not None else native.hardware())
    return reasons or (["all"] if mode != "auto" else [])


def light_services(cfg: dict, dirs: dict[str, str] | None = None) -> list[str]:
    """Servicios de terceros en inicio automático que el modo ligero pausa (sin los que controlan algo del juego).
    dirs, si se da, recibe {servicio: carpeta de su app}: si abres esa app en plena partida, su servicio vuelve."""
    try:
        svcs = audit.read_services()
    except OSError:
        return []
    out, open_apps = [], None
    for n in audit.service_candidates(svcs, list(cfg.get("service_keep", []))):
        hay = f"{n} {svcs[n]['path']}".lower()
        for g in _GENERIC:
            hay = hay.replace(g, " ")
        if any(k in hay for k in LIGHT_KEEP) or not audit.stoppable(n):
            continue
        folder = _service_dir(svcs[n]["path"])
        if open_apps is None:
            open_apps = _open_app_paths()
        if folder and any(a.startswith(folder) for a in open_apps):
            continue  # el ayudante de una app que tienes abierta (Codex, un cliente de nube...): pararlo la rompería
        out.append(n)
        if dirs is not None and folder:
            dirs[n] = folder
    return out


def _service_dir(image_path: str) -> str:
    """Carpeta del ejecutable de un servicio ("C:\\X\\app\\resources\\svc.exe" /args -> c:\\x\\app\\)."""
    raw = image_path.strip()
    exe = raw[1:raw.find('"', 1)] if raw.startswith('"') else raw.split(" /")[0].split(" -")[0]
    folder = os.path.dirname(exe).lower()
    if os.path.basename(folder) in ("resources", "bin", "service", "services", "x64", "x86"):
        folder = os.path.dirname(folder)
    return folder + "\\" if folder else ""


def _open_app_paths() -> list[str]:
    """Ejecutables abiertos que no son servicios ni actualizadores/gestores de cierres (esos no son "una app abierta")."""
    svc_pids = set(audit.service_pids())
    out = []
    for pid in native.procs():  # rutas leídas del sistema: ningún proceso (ni un juego abierto) se abre
        exe = native.image_path(pid).lower()
        if exe and pid not in svc_pids and not any(w in os.path.basename(exe) for w in ("update", "crash", "report")):
            out.append(exe)
    return out


def restore_power(data_dir: Path) -> None:
    """Devuelve el modo de energía que había antes de la partida (también tras un cierre forzado)."""
    path = data_dir / "power_mode.json"
    if not path.exists():
        return
    try:
        prev = json.loads(path.read_text(encoding="utf-8"))["prev"]
    except (OSError, ValueError, KeyError, TypeError):
        _set_aside(path, "ilegible")  # un archivo roto no puede bloquear el motor para siempre
        return
    # Never discard the only recovery record on failure.
    if native.set_power_mode(prev):
        path.unlink(missing_ok=True)


_STUCK: dict[str, int] = {}  # intentos seguidos de restaurar sin conseguirlo, por archivo
STUCK_TRIES = 6  # el servicio reintenta cada 10 s: ~1 minuto


def _set_aside(path: Path, why: str) -> None:
    """Aparta un respaldo que no se puede terminar de restaurar (un proceso protegido, de otro usuario o que ya no
    deja tocarse): se conserva con otro nombre y se sigue reintentando, pero ya no impide nuevas partidas."""
    dest = path.with_name(f"{path.stem}.pending-{int(time.time())}.json")
    with contextlib.suppress(OSError):
        path.replace(dest)
        print(f"[restore] {path.name} apartado ({why}): {dest.name}; ZDGE sigue funcionando.")


def unblock(data_dir: Path) -> None:
    """Restauraciones pendientes que no avanzan: tras unos intentos se apartan, y las apartadas se reintentan."""
    for old in sorted(data_dir.glob("session_state.pending-*.json")):
        with contextlib.suppress(OSError, ValueError):
            pending: dict = {}
            restore_state(json.loads(old.read_text(encoding="utf-8")), pending)
            if pending:
                paths.atomic_json(old, pending)
            else:
                old.unlink()
    for name in ("session_state.json", "power_mode.json"):
        path = data_dir / name
        if not path.exists():
            _STUCK.pop(name, None)
            continue
        _STUCK[name] = _STUCK.get(name, 0) + 1
        if _STUCK[name] >= STUCK_TRIES:
            _STUCK.pop(name)
            _set_aside(path, f"{STUCK_TRIES} intentos sin poder restaurarlo")


def never_list(cfg: dict) -> list[str]:
    return [s.lower() for s in cfg["never_touch"] + games.PROTECT]


def _cpu_snapshot() -> dict:
    """{(pid, create_time): (nombre, cpu s, cambios de contexto)} de todo el sistema sin abrir ningún proceso."""
    return {(p.pid, p.ctime): (p.name, p.cpu, p.ctx) for p in native.procs().values() if p.pid}


def _open(pid, ctime: float, table: dict | None = None) -> psutil.Process | None:
    """psutil.Process(pid) solo si ese pid sigue siendo el mismo proceso que se tocó. La identidad se comprueba
    ANTES de abrirlo: si el pid se reutilizó (por ejemplo, por un juego con antitrampas), no se abre nunca."""
    q = (table if table is not None else native.procs()).get(int(pid))
    if q is None or abs(q.ctime - ctime) > 0.01:
        return None
    p = psutil.Process(int(pid))
    return p if abs(p.create_time() - ctime) <= 0.01 else None


def restore_state(touched: dict, pending: dict | None = None) -> int:
    """Restore independently; report success only when every requested write succeeds."""
    pending = {} if pending is None else pending
    n, table = 0, native.procs()
    for pid, r in touched.items():
        remaining = dict(r)
        try:
            p = _open(pid, r["ctime"], table)
            if p is None:  # ya no existe o el PID es de otro proceso: no hay nada que restaurar
                continue
        except psutil.NoSuchProcess:
            continue
        except (OSError, ValueError, psutil.Error):
            pending[pid] = remaining
            continue
        ok = True

        def attempt(fn, *args):
            nonlocal ok
            try:
                success = fn(*args) is not False
            except (OSError, ValueError, psutil.Error):
                success = False
            ok = ok and success
            return success

        if r["suspended"] and attempt(p.resume):
            remaining["suspended"] = False
        if r.get("cpusets") is not None:
            attempt(native.set_cpu_sets, p.pid, r["cpusets"])
        attempt(p.cpu_affinity, r["affinity"])
        if not r.get("confined"):
            attempt(p.nice, r["nice"])
        if r.get("io") is not None:
            attempt(p.ionice, r["io"])
        if r.get("mem") is not None:
            attempt(native.set_memory_priority, p.pid, r["mem"])
        if r.get("eco"):
            if r.get("power_throttling") is not None:
                attempt(native.set_power_throttling, p.pid, r["power_throttling"])
            else:  # Legacy records never saved the masks; best-effort compatibility only.
                attempt(native.set_eco_qos, p.pid, False)
        if ok:
            n += 1
        else:
            pending[pid] = remaining
    return n


def restore_file(path: Path) -> None:
    if path.exists():
        pending = {}
        n = restore_state(json.loads(path.read_text(encoding="utf-8")), pending)
        if pending:
            paths.atomic_json(path, pending)
        else:
            path.unlink()
        print(f"[restore] {n} procesos restaurados; {len(pending)} pendientes.")


class OsdHotkey:
    """Ctrl+Mayús+O mientras dura la partida: enciende o apaga el overlay sin salir del juego. RegisterHotKey es un
    atajo de Windows: sin hooks de teclado ni nada dentro del juego (vale con antitrampas). Fuera de la partida no se
    registra, así no le quita el atajo a otras apps."""

    def __init__(self, on_press):
        self.on_press, self.ok, self.tid, self.thread = on_press, False, None, None

    def start(self) -> bool:
        ready = threading.Event()

        def run():
            import ctypes
            from ctypes import wintypes
            u = ctypes.WinDLL("user32")
            self.tid = ctypes.windll.kernel32.GetCurrentThreadId()
            self.ok = bool(u.RegisterHotKey(None, 1, 0x0002 | 0x0004 | 0x4000, 0x4F))  # Ctrl+Mayús+O, sin repetición
            ready.set()
            if not self.ok:
                return  # otro programa ya lo usa
            msg = wintypes.MSG()
            while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == 0x0312:  # WM_HOTKEY
                    with contextlib.suppress(Exception):
                        self.on_press()
            u.UnregisterHotKey(None, 1)

        self.thread = threading.Thread(target=run, name="zdge-osd-hotkey", daemon=True)
        self.thread.start()
        ready.wait(2)
        return self.ok

    def stop(self) -> None:
        if self.ok and self.tid:
            import ctypes
            ctypes.windll.user32.PostThreadMessageW(self.tid, 0x0012, 0, 0)  # WM_QUIT
        if self.thread:
            self.thread.join(timeout=2)


class Session:
    def __init__(self, game: native.Ref, cfg: dict, bg_cpus, data_dir: Path):
        if any((data_dir / name).exists() for name in ("session_state.json", "power_mode.json")):
            raise RuntimeError("Restauración pendiente: no se sobrescribe el respaldo de otra sesión.")
        # El juego NUNCA se abre (OpenProcess) salvo que esté en touch_game: native.Ref lee nombre, ruta y hora de
        # creación del sistema. Así ni la detección ni la sesión tocan el proceso de un juego con antitrampas.
        self.game, self.game_name = game, game.name()
        self.game_exe = game.exe()  # ahora: al generar el informe el proceso ya no existe
        self.bg_cpus, self.lib = bg_cpus, games.Library(cfg, data_dir / "learned_games.json")
        # Con antitrampas no se toca el juego; solo los de esta lista, que no tienen
        self.touch = self.game_name.lower() in {t.lower() for t in cfg.get("touch_game", [])}
        self.hw = native.hardware()
        self.light = light_reasons(cfg, self.hw)
        # con disco duro, vaciar la caché Standby obliga a releer del disco lo que el juego ya tenía en RAM
        self.purge, self.game_nice = cfg.get("purge_standby", False) and not self.hw.get("hdd"), None
        self.cfg_dpc = cfg.get("dpc_trace", True)
        self.all_cpus = list(range(psutil.cpu_count()))
        self.never = never_list(cfg)
        self.suspend = {s.lower() for s in cfg["suspend"]}
        self.hibernate = list(cfg.get("hibernate_services", HIBERNATE_SAFE))
        if cfg.get("aggressive_services") or self.light:
            self.hibernate += [s for s in cfg.get("hibernate_aggressive", HIBERNATE_AGGRESSIVE) if s not in self.hibernate]
        self.svc_dirs: dict[str, str] = {}  # servicio de terceros pausado -> carpeta de su app
        if self.light:
            self.hibernate += [s for s in LIGHT_WINDOWS + light_services(cfg, self.svc_dirs) if s not in self.hibernate]
        self.access_keys: list[str] = []
        self.trimmed_mb, self.trimmed_n = 0, 0
        self.to_trim: set[int] = set()  # apartadas que se vaciarán si el juego se queda sin RAM
        # Primer plano: lo aislado vuelve a ir a toda velocidad mientras lo usas (Alt+Tab, abrir una app) y se aparta
        # otra vez al volver al juego. Lo que arranca mientras estás fuera del juego espera a que vuelvas.
        self.front: bool | None = None
        self.released: set[int] = set()
        self.deferred: dict[tuple[int, float], str] = {}
        self.reactive = [s for s in cfg.get("reactive_services", REACTIVE) if s not in self.hibernate]
        self.react: dict[str, tuple[float, float, float]] = {}  # servicio -> (t, cpu, desde cuándo está caliente)
        self.reacted: list[str] = []
        self.react_alone: dict[tuple[str, int], bool] = {}
        self.svc_skipped: dict[str, str] = {}
        self.gave_up: list[str] = []
        self.hibernated = False
        self.ready_at = (game.create_time() or time.time()) + ANTICHEAT_GRACE_S
        self.svc_path = data_dir / "hibernated_services.json"
        self.confine = [c.lower() for c in cfg.get("confine", CONFINE)]
        self.win_bg = {n.lower() for n in cfg.get("windows_background", WINDOWS_BACKGROUND)}
        self.restopped: dict[str, int] = {}
        self.next_hibernate = time.time() + REHIBERNATE_S
        self.k0, self.kmods = {}, []
        self.data_dir = data_dir
        self.state_path, self.report_dir = data_dir / "session_state.json", data_dir / "reports"
        self.touched, self.seen = {}, set()
        self.t0 = time.time()
        self.cpu0 = {}
        self.pm, self.pm_csv = None, None
        self.etw, self.etw_stats = None, None  # captura de frames por .etl (juegos con antitrampas)
        self.trace_journal = data_dir / "frames_trace.json"
        self.live, self.live_retry = None, 0.0  # FPS en directo (livefps) mientras el monitor de la app lo pide
        self.osd, self.osd_proc, self.osd_cfg, self.osd_read = None, None, {"on": False}, 0.0  # overlay en el juego
        self.osd_lock, self.hotkey = threading.Lock(), None  # Ctrl+Mayús+O (OsdHotkey) llega desde su propio hilo
        self.perf, self.perf_min = None, 100.0
        self.culprit, self.pm_t0 = None, 0.0
        self.isolate = cfg.get("isolate", True)  # la interfaz puede apagar el aislamiento del fondo
        # data/activity.jsonl: lo que va haciendo la sesión, paso a paso, para que la interfaz lo enseñe en directo
        self.activity_path = data_dir / "activity.jsonl"
        with contextlib.suppress(OSError):
            self.activity_path.parent.mkdir(parents=True, exist_ok=True)
            self.activity_path.write_text("", encoding="utf-8")
        self.game_cpus = [c for c in self.all_cpus if c not in bg_cpus] or self.all_cpus
        # CPU Sets en vez de afinidad dura (ThreadPilot, Game Optimizer): Windows no rompe a las apps que leen su
        # máscara y los hilos que eligen sus propios núcleos los conservan. Si falla, afinidad como antes.
        self.set_ids = None
        if cfg.get("cpu_sets", True) and list(bg_cpus) != self.all_cpus:
            with contextlib.suppress(OSError, KeyError):
                ids = native.cpu_set_ids()
                self.set_ids = [ids[c] for c in bg_cpus]

    def _act(self, kind: str, name: str = "", **extra) -> None:
        with contextlib.suppress(OSError):
            with open(self.activity_path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"t": time.time(), "kind": kind, "name": name, **extra}) + "\n")

    def _kind(self, p: native.Proc) -> str | None:
        """'isolate' (aislamiento completo), 'confine' (solo afinidad) o None (no se toca). Se decide solo con
        nombre y ruta leídos del sistema: lo que no se va a tocar (el juego, su antitrampas) nunca se abre."""
        if p.pid in (self.game.pid, os.getpid(), 0, 4) or not self.isolate:
            return None
        name = p.name.lower()
        if name in self.win_bg:
            return "isolate"
        if any(s in name for s in self.never):
            return None
        exe = native.image_path(p.pid)
        if self.confine and any(c in name for c in self.confine):
            return "confine" if exe and is_third_party(exe) and not self.lib.owns(exe) else None
        return "isolate" if eligible(p, self.never, {self.game.pid}, self.lib, exe) else None

    def _confine(self, p: psutil.Process) -> None:
        """Solo afinidad a las CPUs de fondo: prioridad, EcoQoS y memoria intactas (la voz no se entrecorta)."""
        if self.bg_cpus == self.all_cpus:
            return  # CPU no híbrida: no hay núcleos "de fondo" a los que mandarlo
        try:
            ctime, name = p.create_time(), p.name()
            rec = {"ctime": ctime, "name": name, "affinity": p.cpu_affinity(),
                   "nice": p.nice(), "suspended": False, "io": None, "mem": None, "eco": False, "confined": True}
        except psutil.Error:
            return
        self.touched[p.pid] = rec
        self._save()
        self._place(p, rec)
        self._act("voice", name, pid=p.pid)

    def _place(self, p: psutil.Process, rec: dict) -> None:
        """Fondo a las CPUs de fondo: CPU Sets si se puede (se guarda el valor previo), si no afinidad."""
        if self.set_ids:
            prev = native.get_cpu_sets(p.pid)
            if prev is not None:
                rec["cpusets"] = prev
                self._save()
                if native.set_cpu_sets(p.pid, self.set_ids):
                    return
        _try(p.cpu_affinity, self.bg_cpus)

    def _isolate(self, p: psutil.Process) -> None:
        try:
            ctime, name = p.create_time(), p.name()
            rec = {"ctime": ctime, "name": name, "affinity": p.cpu_affinity(),
                   "nice": p.nice(), "suspended": False,
                   "io": None, "mem": native.get_memory_priority(p.pid), "eco": False}
            with contextlib.suppress(psutil.Error):
                rec["io"] = p.ionice()
        except psutil.Error:
            return
        rec["power_throttling"] = native.get_power_throttling(p.pid)
        rec["eco"] = rec["power_throttling"] is not None
        self.touched[p.pid] = rec
        self._save()  # durable intent before the first mutation, including EcoQoS
        if self.bg_cpus != self.all_cpus:
            self._place(p, rec)
        self._lower(p, rec)
        auto = self.light and self._noise(p, name)
        if (name.lower() in self.suspend or auto) and name.lower() not in NEVER_SUSPEND:
            rec["suspended"] = True  # record recovery intent BEFORE suspension
            rec["auto"] = bool(auto)
            self._save()
            rec["suspended"] = _try(p.suspend)  # NtSuspendProcess: 0 % CPU, 0 despertares, la RAM queda intacta
            rec["auto"] = auto and rec["suspended"]
        if self.light:
            self.to_trim.add(p.pid)
        self._act("frozen" if rec["suspended"] else "app", name, pid=p.pid)

    def _lower(self, p: psutil.Process, rec: dict) -> None:
        """Prioridad de CPU, EcoQoS, memoria y E/S de fondo (los valores originales ya están en rec)."""
        if rec["nice"] in (NORMAL, ABOVE, psutil.HIGH_PRIORITY_CLASS):
            _try(p.nice, BELOW)  # también las que se suben solas: nada de fondo por encima del juego
        if rec["eco"]:
            control, state = rec["power_throttling"]
            native.set_power_throttling(p.pid, [control | 1, state | 1])
        if rec["mem"] is not None:
            native.set_memory_priority(p.pid, native.MEMORY_PRIORITY_VERY_LOW)
        if rec["io"] is not None:
            _try(p.ionice, psutil.IOPRIO_LOW)

    def _reapply(self, p: psutil.Process, rec: dict) -> None:
        """Vuelve a apartar algo que se liberó al usarlo, sin releer su estado (rec guarda el original)."""
        if self.bg_cpus != self.all_cpus:
            if not (rec.get("cpusets") is not None and self.set_ids and native.set_cpu_sets(p.pid, self.set_ids)):
                _try(p.cpu_affinity, self.bg_cpus)
        if not rec.get("confined"):
            self._lower(p, rec)

    def _game_in_front(self, table: dict) -> bool:
        """¿Estás jugando? La ventana delante es del juego (o de un proceso suyo: mismo ejecutable o hijo). Sin
        ventana en primer plano (transición, bloqueo) se mantiene lo último que se vio."""
        fg = native.foreground_pid()
        if fg:
            q = table.get(fg)
            self.front = fg == self.game.pid or (q is not None and (
                q.ppid == self.game.pid or q.name.lower() == self.game_name.lower()))
        return True if self.front is None else self.front

    def _release_front(self, table: dict) -> None:
        """La app que tienes delante (y sus procesos: mismo ejecutable o hijos) recupera su estado original."""
        fg = native.foreground_pid()
        q = table.get(fg)
        if not fg or q is None or fg == self.game.pid or q.name.lower() == self.game_name.lower():
            return
        group, name = {fg}, q.name.lower()
        kids: dict[int, list[int]] = {}
        for c in table.values():
            kids.setdefault(c.ppid, []).append(c.pid)
        todo = [fg]
        while todo:
            for c in kids.get(todo.pop(), []):
                if c not in group and c != self.game.pid:
                    group.add(c)
                    todo.append(c)
        freed = []
        for pid, rec in list(self.touched.items()):
            if pid in self.released or rec["suspended"] or (pid not in group and rec["name"].lower() != name):
                continue
            if restore_state({pid: {**rec, "suspended": False}}):
                self.released.add(pid)
                self.to_trim.discard(pid)
                freed.append(rec["name"])
        if freed:
            self._act("released", q.name, n=len(freed))

    def _reisolate(self, table: dict) -> None:
        """De vuelta al juego: se aparta otra vez lo liberado y lo que arrancó mientras estabas fuera."""
        for pid in list(self.released):
            rec = self.touched.get(pid)
            with contextlib.suppress(psutil.Error, OSError):
                if rec and (p := _open(pid, rec["ctime"], table)) is not None:
                    self._reapply(p, rec)
                    if self.light and not rec.get("confined"):
                        self.to_trim.add(pid)
        self.released.clear()
        deferred, self.deferred = self.deferred, {}
        for (pid, ctime), kind in deferred.items():
            with contextlib.suppress(psutil.Error, OSError):
                if (p := _open(pid, ctime, table)) is not None:
                    self._isolate(p) if kind == "isolate" else self._confine(p)

    def _trim_if_low(self) -> None:
        """Modo ligero: vacía la RAM de lo apartado solo cuando el juego la necesita."""
        if not self.to_trim:
            return
        vm = psutil.virtual_memory()
        if vm.available >= max(TRIM_LOW_MIN_MB * 2**20, vm.total * TRIM_LOW_FRACTION):
            return
        n0 = self.trimmed_n
        table = native.procs()
        for pid in sorted(self.to_trim):
            rec = self.touched.get(pid)
            with contextlib.suppress(psutil.Error, OSError):
                if rec and (p := _open(pid, rec["ctime"], table)) is not None:
                    self._trim(p)
        self.to_trim.clear()
        if self.trimmed_n > n0:
            self._act("trim", n=self.trimmed_n, mb=self.trimmed_mb)

    def _wake_for(self, q, table: dict) -> None:
        """Abriste una app cuyo servicio se pausó (o se iba a pausar): el servicio vuelve y ya no se toca."""
        if not self.svc_dirs:
            return
        exe = native.image_path(q.pid).lower()
        if not exe:
            return
        parent = table.get(q.ppid)
        if parent is not None and parent.name.lower() == "services.exe":
            return  # es el propio servicio (Windows lo arrancó): no es que hayas abierto su app
        for name, folder in list(self.svc_dirs.items()):
            if exe.startswith(folder):
                del self.svc_dirs[name]
                if name in self.hibernate:
                    self.hibernate.remove(name)
                if audit.wake_one(self.svc_path, name):
                    self._act("svc_back", name)

    def _noise(self, p: psutil.Process, name: str) -> bool:
        """¿Actualizador, gestor de cierres o widget que se puede pausar sin que nada lo eche de menos?"""
        low = name.lower()
        if not any(k in low for k in LIGHT_SUSPEND):
            return False
        try:
            hay = p.exe().lower()
            for g in _GENERIC:
                hay = hay.replace(g, " ")
            if any(k in hay for k in LIGHT_KEEP):
                return False  # el actualizador de Steam, Epic, Riot, los drivers... se deja
            table, pid, seen = native.procs(), p.pid, set()
            while (q := table.get(pid)) is not None and q.ppid and q.ppid not in seen:
                seen.add(q.ppid)  # el gestor de cierres del juego (o de su launcher) nunca; sin abrir a los padres
                if q.ppid == self.game.pid:
                    return False
                pid = q.ppid
        except psutil.Error:
            return False
        return True

    DPC_DELAY_S, DPC_SECONDS = 60, 20  # en plena partida (no en la carga) y lo justo para que el .etl sea pequeño

    def _dpc_plan(self) -> None:
        """DPC/ISR por driver: 20 s de ETW al minuto de empezar. Solo con Administrador (el motor lo es)."""
        self.dpc_cap, self.dpc_t0, self.dpc_timers = None, 0.0, []
        if not native.is_admin() or not self.cfg_dpc:
            return
        self.dpc_cap = dpc.Capture(self.report_dir / "dpc.etl")
        t = threading.Timer(self.DPC_DELAY_S, self._dpc_start)
        t.daemon = True
        t.start()
        self.dpc_timers.append(t)

    def _dpc_start(self) -> None:
        if self.dpc_cap and self.dpc_cap.start():
            self.dpc_t0 = time.time()
            t = threading.Timer(self.DPC_SECONDS, self.dpc_cap.stop)
            t.daemon = True
            t.start()
            self.dpc_timers.append(t)

    def _dpc_finish(self) -> list[dict] | None:
        for t in getattr(self, "dpc_timers", []):
            t.cancel()
        if not getattr(self, "dpc_cap", None):
            return None
        self.dpc_cap.stop()
        if not self.dpc_t0:
            return None
        secs = min(self.DPC_SECONDS, max(0.5, time.time() - self.dpc_t0))
        with contextlib.suppress(OSError, ValueError, subprocess.SubprocessError):
            return dpc.analyze(self.dpc_cap.etl, secs)
        return None

    def _prio_at_launch(self) -> None:
        """Juegos que no se tocan (antitrampas): la prioridad alta la pone Windows al abrirlo la próxima vez
        (PerfOptions), sin abrir su proceso. Se apunta para quitarla al desinstalar."""
        if not native.is_admin():
            return
        exe = self.game_name.lower()
        log = self.data_dir / "ifeo.json"
        mine = set(json.loads(log.read_text(encoding="utf-8"))) if log.exists() else set()
        if native.ifeo_get(exe) is not None:
            if exe in mine and self.game.base_priority() == 10:  # ABOVE_NORMAL, leída del sistema
                self._act("prio_launch", self.game_name)
            return  # ya estaba (nuestra o puesta por quien juega): no se cambia
        if native.ifeo_priority(exe, native.IFEO_ABOVE_NORMAL):
            log.write_text(json.dumps(sorted(mine | {exe})), encoding="utf-8")
            self._act("prio_next", self.game_name)

    def _timer(self) -> None:
        """La resolución del reloj que eligió `zdge bench --timer --apply`, solo mientras dura la partida."""
        self.timer_ms = None
        with contextlib.suppress(OSError, ValueError, KeyError):
            ms = float(json.loads((self.data_dir / "timer.json").read_text(encoding="utf-8"))["ms"])
            self.timer_ms = native.set_timer_resolution(ms)
            self._act("timer", ms=round(self.timer_ms, 3), glob=bool(native.timer_global()))

    def _laptop(self) -> None:
        """Portátiles: lo que más FPS cuesta no es el software de fondo, es jugar con la GPU integrada o sin cargador."""
        if len(native.gpus()) >= 2 and native.prefer_fast_gpu(self.game_exe):
            self._act("gpu_pref", self.game_name)  # vale desde la próxima vez que se abra el juego
        if self.hw.get("battery") and not native.on_ac_power():
            self._act("battery")

    def _trim(self, p: psutil.Process) -> None:
        """Modo ligero: la RAM de las apps apartadas pasa al juego (se les devuelve sola si la vuelven a usar)."""
        try:
            before = p.memory_info().rss
            if before < TRIM_MIN_MB * 2**20 or not native.trim_working_set(p.pid):
                return
            self.trimmed_mb += max(0, before - p.memory_info().rss) // 2**20
            self.trimmed_n += 1
        except (psutil.Error, OSError):
            pass

    def _power(self) -> None:
        """Modo ligero o portátil enchufado: "Máximo rendimiento" mientras dura la partida. En batería no: un portátil
        modesto en batería se calienta y se agota sin ganar nada (el cargador es lo que da la potencia)."""
        if not (self.light or self.hw.get("battery")) or not native.on_ac_power():
            return
        prev = native.power_mode()
        if prev is None or prev == native.BEST_PERFORMANCE:
            return
        path = self.data_dir / "power_mode.json"
        with contextlib.suppress(OSError):
            paths.atomic_json(path, {"prev": prev})
            if native.set_power_mode(native.BEST_PERFORMANCE):
                self._act("power")
            else:
                path.unlink(missing_ok=True)

    def set_suspend(self, names) -> tuple[int, int]:
        """La lista de "Pausar mientras juegas" cambió en plena partida: reanuda lo quitado y pausa lo añadido."""
        self.suspend = {s.lower() for s in names}
        resumed = paused = 0
        attempted = False
        for pid, r in self.touched.items():
            want = (r["name"].lower() in self.suspend or r.get("auto")) and r["name"].lower() not in NEVER_SUSPEND
            if bool(r["suspended"]) == want:
                continue
            with contextlib.suppress(psutil.Error):
                p = _open(pid, r["ctime"])
                if p is None:  # el pid ya es de otro proceso
                    continue
                if want:
                    attempted = True
                    r["suspended"] = True
                    self._save()
                    r["suspended"] = _try(p.suspend)
                    if r["suspended"]:
                        paused += 1
                        self._act("frozen", r["name"], pid=pid)
                elif not want and _try(p.resume):
                    r["suspended"], resumed = False, resumed + 1
                    self._act("resumed", r["name"])
        if attempted or resumed:
            self._save()  # persist failed suspension attempts too
        return resumed, paused

    def unfreeze(self) -> int:
        """Botón "Descongelar ya" de la interfaz: reanuda lo congelado sin cerrar la sesión."""
        n = 0
        for pid, r in self.touched.items():
            if r["suspended"]:
                with contextlib.suppress(psutil.Error):
                    p = _open(pid, r["ctime"])
                    if p is not None and _try(p.resume):
                        n += 1
                        r["suspended"] = False
        self._save()
        return n

    def _save(self) -> None:
        paths.atomic_json(self.state_path, {str(k): v for k, v in self.touched.items()})
        self._status()

    def _status(self) -> None:
        """data/status.json: lo que lee la interfaz (ui_server.py) para mostrar la sesión en curso."""
        with contextlib.suppress(OSError):
            (self.data_dir / "status.json").write_text(json.dumps({
                "game": self.game_name, "pid": self.game.pid, "started": self.t0,
                "processes": len(self.touched), "frozen": sum(bool(r["suspended"]) for r in self.touched.values()),
                "services": self.hibernated}), encoding="utf-8")

    def refresh(self) -> None:
        with contextlib.suppress(Exception), self.osd_lock:  # el monitor nunca puede tumbar la partida
            self._osd_tick()
        with contextlib.suppress(Exception):
            self._live_tick()
        before = len(self.touched)
        table = native.procs()  # una llamada al sistema; antes, un OpenProcess por cada proceso nuevo (juego incluido)
        front = self._game_in_front(table)
        for q in table.values():
            key = (q.pid, q.ctime)
            if key in self.seen:
                continue
            self.seen.add(key)
            self._wake_for(q, table)
            kind = self._kind(q)
            if kind is None:
                continue
            if not front:
                self.deferred[key] = kind  # arrancó mientras usas otra cosa: se aparta al volver al juego
                continue
            with contextlib.suppress(psutil.Error, OSError):
                if (p := _open(q.pid, q.ctime, table)) is None:
                    continue
                if kind == "isolate":
                    self._isolate(p)
                else:
                    self._confine(p)
        if front:
            if self.released or self.deferred:
                self._reisolate(table)
        else:
            self._release_front(table)
        if self.light:
            self._trim_if_low()
        if len(self.touched) != before:
            self._save()
        if native.is_admin():
            self._services()
        if self.perf:
            self.perf_min = min(self.perf_min, self.perf.read().get(PERF_LIMIT, 100.0))

    def _hibernate_first(self) -> None:
        self.hibernated = True
        self.next_hibernate = time.time() + REHIBERNATE_S
        # uno a uno (hibernate() fusiona con lo ya parado) para que la interfaz vea avanzar la barra
        stopped, failed, n = [], [], len(self.hibernate)
        for i, name in enumerate(self.hibernate, 1):
            self._act("svc_try", name, i=i, n=n)
            s, f = audit.hibernate([name], self.svc_path, self.svc_skipped)
            stopped += s
            failed += f
            self._act("svc", name, i=i, n=n, result="stopped" if s else "failed" if f else
                      "skipped" if name in self.svc_skipped else "idle", why=self.svc_skipped.get(name))
        self._status()
        if stopped or failed:
            print(f"[+] Servicios de Windows hibernados: {', '.join(stopped) or '-'}"
                  f"{' · no se pudieron parar: ' + ', '.join(failed) if failed else ''}")
        if self.svc_skipped:
            print("    Sin tocar: " + " · ".join(f"{k} ({v})" for k, v in self.svc_skipped.items()))

    def _services(self) -> None:
        now = time.time()
        if not self.hibernated:
            if now >= self.ready_at:
                self._hibernate_first()
        elif now >= self.next_hibernate:
            self.next_hibernate = now + REHIBERNATE_S
            names = [n for n in self.hibernate if self.restopped.get(n, 0) < MAX_RESTOP]
            stopped, _ = audit.hibernate(names, self.svc_path)  # fusiona con los ya parados: wake() los arranca
            for n in stopped:
                self.restopped[n] = self.restopped.get(n, 0) + 1
                if self.restopped[n] >= MAX_RESTOP:
                    self.gave_up.append(n)
        self._reactive(now)

    def _reactive(self, now: float) -> None:
        """Para StorSvc/CDPSvc solo si gastan CPU de verdad. Si comparten svchost con otros, no se puede atribuir."""
        for name in self.reactive:
            if name in self.reacted:
                continue
            try:
                svc = psutil.win_service_get(name)
                pid = svc.pid()
                if not pid or svc.status() != "running":
                    self.react.pop(name, None)
                    continue
                if (name, pid) not in self.react_alone:  # enumerar servicios es caro: una vez por pid
                    self.react_alone[(name, pid)] = len(audit.service_pids().get(pid, [])) <= 1
                if not self.react_alone[(name, pid)]:
                    continue
                q = native.procs().get(pid)
                if q is None:
                    continue
                cpu = q.cpu
            except (psutil.Error, OSError):
                continue
            t0, cpu0, hot = self.react.get(name, (now, cpu, 0.0))
            busy = now > t0 and (cpu - cpu0) / (now - t0) > REACTIVE_CPU
            hot = (hot or t0) if busy else 0.0
            self.react[name] = (now, cpu, hot)
            if hot and now - hot >= REACTIVE_HOT_S:
                stopped, _ = audit.hibernate([name], self.svc_path, self.svc_skipped)
                if stopped:
                    self.reacted.append(name)
                    self._act("svc_hot", name)
                    print(f"[+] {name} gastaba CPU durante la partida: hibernado hasta que cierres el juego")

    def _start_presentmon(self) -> None:
        exe = bench.find_presentmon(paths.tool_dirs())
        if not exe:
            return
        self.pm_exe = exe[-1]
        self.pm_csv = self.report_dir / time.strftime("frames-%Y%m%d-%H%M%S.csv")
        self.pm_csv.parent.mkdir(parents=True, exist_ok=True)
        self.pm_t0 = time.perf_counter()
        if not self.touch:
            # Con antitrampas, PresentMon en vivo no: abre cada proceso que presenta para saber su nombre. Se graba un
            # .etl (ETW, nadie abre el juego) y PresentMon lo lee sin conexión al terminar la partida.
            etl = self.pm_csv.with_suffix(".etl")
            with contextlib.suppress(OSError):
                paths.atomic_json(self.trace_journal, {"etl": str(etl), "pid": self.game.pid})  # antes de grabar
                cap = frametrace.Capture(etl)
                if cap.start():
                    self.etw = cap
                    return
            self.trace_journal.unlink(missing_ok=True)
            self.pm_csv = None
            return
        self.pm = subprocess.Popen([exe[-1], "--process_id", str(self.game.pid), "--output_file", str(self.pm_csv),
                                    "--qpc_time_ms", "--terminate_on_proc_exit", "--stop_existing_session", "--session_name", "zdge",
                                    "--no_console_stats"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   creationflags=subprocess.CREATE_NO_WINDOW)  # el motor no tiene consola: sin esto
                                   # PresentMon abría una ventana negra en mitad de la partida

    def _remember_path(self) -> None:
        """data/app_paths.json: dónde está el .exe del juego, para que la interfaz enseñe su icono aunque esté cerrado."""
        path = self.data_dir / "app_paths.json"
        with contextlib.suppress(OSError, ValueError):
            exe = self.game_exe
            known = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
            if exe and known.get(self.game_name.lower()) != exe:
                known[self.game_name.lower()] = exe
                path.write_text(json.dumps(known, indent=1), encoding="utf-8")

    def start(self) -> None:
        self._act("start", self.game_name)
        self._card()
        if self.light and self.light != ["all"]:  # en un PC potente no hay nada que explicar
            self._act("light", reasons=self.light, ram_gb=self.hw.get("ram_gb"), cores=self.hw.get("cores"))
        self._remember_path()
        self._power()
        self.access_keys = native.access_hotkeys_off()
        self._laptop()
        self._timer()
        self._dpc_plan()
        if self.purge:
            free0 = psutil.virtual_memory().available
            if native.purge_standby_list():
                self._act("ram", mb=max(0, (psutil.virtual_memory().available - free0) // 2**20))
        prio = False
        if self.touch:
            with contextlib.suppress(psutil.Error):
                h = psutil.Process(self.game.pid)  # touch_game: juego sin antitrampas, se puede abrir
                if abs(h.create_time() - self.game.create_time()) > 0.01:
                    raise psutil.NoSuchProcess(self.game.pid)
                self.game_nice = h.nice()
                prio = _try(h.nice, ABOVE)
                native.set_high_qos(self.game.pid)  # que Windows no lo frene por ahorro de energía
            self._act("prio" if prio else "prio_denied", self.game_name)
        else:
            self._act("anticheat", self.game_name)
            self._prio_at_launch()
        with contextlib.suppress(OSError):
            self.perf = native.PerfCounters(PERF_LIMIT)
        self._start_presentmon()
        if self.pm or self.etw:
            self._act("measure")
        self.culprit = culprit.Sampler({self.game.pid} | ({self.pm.pid} if self.pm else set()))
        self.culprit.start()
        self.cpu0 = _cpu_snapshot()
        self._kernel_start()
        self.refresh()  # para los servicios ya, o cuando el antitrampas lleve ANTICHEAT_GRACE_S arrancado
        self._status()
        if native.is_admin() and not self.hibernated:
            self._act("svc_wait", seconds=max(0, round(self.ready_at - time.time())), n=len(self.hibernate))
        if not native.is_admin():
            self._act("no_admin")
        if native.is_admin() and not self.hibernated:
            print(f"[+] Servicios de Windows: se hibernan en {self.ready_at - time.time():.0f} s (cuando el antitrampas ya arrancó)")
        susp = sum(r["suspended"] for r in self.touched.values())
        conf = sum(bool(r.get("confined")) for r in self.touched.values())
        print(f"[+] {self.game_name} (pid {self.game.pid}) · "
              f"{('prioridad subida' if prio else 'prioridad DENEGADA') if self.touch else 'juego sin tocar (por si usa antitrampas)'}"
              f" · {len(self.touched) - conf} procesos -> CPUs {self.bg_cpus} + EcoQoS + memoria/E-S bajas, {susp} congelados"
              f" · {conf} de voz solo movidos a CPUs {self.bg_cpus}"
              f" · PresentMon {'capturando' if self.pm else 'grabando .etl (sin abrir el juego)' if self.etw else 'sin captura'}")
        if tip := games.TIPS.get(self.game_name.lower()):
            print(f"    Consejo: {tip}")

    def _card(self) -> None:
        """La tarjeta de unos segundos (ZDGE.exe --card): enseña lo que se va haciendo, leyendo activity.jsonl. Si ZDGE
        trabaja y no lo enseña, parece que no hace nada. No roba el foco al juego y se cierra sola."""
        app = Path(__file__).resolve().parent / "ZDGE.exe"
        if os.environ.get("ZDGE_NO_CARD") or not app.is_file():
            return
        with contextlib.suppress(OSError):
            # el pid del juego: la tarjeta se coloca arriba al centro de SU ventana (o de su monitor si se minimiza)
            subprocess.Popen([str(app), "--card", str(self.activity_path), f"{time.time() - 1:.3f}", str(self.game.pid)],
                             cwd=str(app.parent), close_fds=True, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _live_tick(self) -> None:
        """FPS en directo solo mientras el monitor de la app los pide (data/live.want, renovado cada pocos segundos):
        sin nadie mirando, ninguna sesión ETW ni coste. ETW no abre el juego: vale también con antitrampas."""
        fresh = False
        with contextlib.suppress(OSError):
            fresh = time.time() - (self.data_dir / "live.want").stat().st_mtime < 15
        fresh = fresh or self.osd_cfg.get("on", False)
        if fresh and self.live is None and time.monotonic() >= self.live_retry and native.is_admin():
            lv = livefps.Live(self.game.pid, self.data_dir / "live.json")
            if lv.start():
                self.live = lv
            else:
                self.live_retry = time.monotonic() + 30  # otra herramienta con 64 sesiones, un Windows sin ETW…
        elif not fresh and self.live is not None:
            self.live.stop()
            self.live = None

    def _osd_tick(self) -> None:
        """El overlay (ZDGE.exe --osd) mientras lo tengas encendido en el monitor de la app: una ventana encima del
        juego que no recibe clics ni se activa, como la tarjeta. Ctrl+Mayús+O lo esconde y lo vuelve a enseñar."""
        if self.hotkey is None:
            self.hotkey = OsdHotkey(self._osd_flip)
            self.hotkey.start()
        if time.monotonic() - self.osd_read >= 3:
            self.osd_read = time.monotonic()
            self.osd_cfg = dict(sensors.osd_prefs(), hotkey=self.hotkey.ok)
        on = self.osd_cfg.get("on", False)
        if on and self.osd is None:
            self.osd = sensors.Feed(self.data_dir / "osd.json", lambda: self.live.snapshot() if self.live else None,
                                    lambda: self.osd_cfg, lambda: None if native.is_admin() else "admin")
            self.osd.start()
        elif not on and self.osd is not None:
            self.osd.stop()
            self.osd = None
        app = Path(__file__).resolve().parent / "ZDGE.exe"
        if on and app.is_file() and not os.environ.get("ZDGE_NO_CARD") and (self.osd_proc is None or self.osd_proc.poll() is not None):
            with contextlib.suppress(OSError):
                self.osd_proc = subprocess.Popen([str(app), "--osd", str(self.data_dir), str(self.game.pid)],
                                                 cwd=str(app.parent), close_fds=True, stdin=subprocess.DEVNULL,
                                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _osd_flip(self) -> None:
        """Ctrl+Mayús+O: el overlay se enciende o se apaga al momento (y queda así para las próximas partidas)."""
        sensors.toggle_osd()
        with self.osd_lock:
            self.osd_read = 0.0
            self._osd_tick()

    def stop(self) -> str:
        if self.hotkey is not None:
            with contextlib.suppress(Exception):
                self.hotkey.stop()
            self.hotkey = None
        if self.osd is not None:
            with contextlib.suppress(Exception):
                self.osd.stop()  # sin osd.json, el overlay se cierra solo
            self.osd = None
        if self.live is not None:
            with contextlib.suppress(Exception):
                self.live.stop()
            self.live = None
        if self.culprit:
            self.culprit.stop()
        (self.data_dir / "status.json").unlink(missing_ok=True)
        pending = {}
        n = restore_state(self.touched, pending)
        if pending:
            paths.atomic_json(self.state_path, pending)
        else:
            self.state_path.unlink(missing_ok=True)
        restore_power(self.data_dir)
        native.restore_access_hotkeys(self.access_keys)
        if getattr(self, "timer_ms", None):
            native.set_timer_resolution(None)
        # sin juego abierto el análisis va a toda velocidad; luego, discreto otra vez
        boost = (lambda: None) if self.game.is_running() else _analysis_boost()
        try:
            return self._finish(n, pending)
        finally:
            boost()

    def _finish(self, n: int, pending: dict) -> str:
        """Lo que va tras restaurar: primero lo que hace aparecer la sesión (los FPS) y se guarda; después, lo lento
        (servicios, DPC con tracerpt, interrupciones de la GPU), que completa la sesión ya guardada."""
        if self.game_nice is not None and self.touch and self.game.is_running():  # Ctrl+C con el juego abierto
            with contextlib.suppress(OSError, ValueError, psutil.Error):
                if (h := _open(self.game.pid, self.game.create_time())) is not None:
                    _try(h.nice, self.game_nice)
                    native.set_eco_qos(self.game.pid, False)
        report, m = self._report(), None
        etw_ok = False
        if self.etw:
            self.etw_stats = self.etw.stop()
            etl = self.etw.etl
            self._act("frames_analyze")
            etw_ok = frametrace.analyze(self.pm_exe, etl, self.game.pid, self.pm_csv)
            if etw_ok or not etl.exists():
                etl.unlink(missing_ok=True)
                self.trace_journal.unlink(missing_ok=True)
            else:
                report += f"\nFRAMES · PresentMon no pudo leer {etl.name} (se conserva para revisarlo)"
            lost = (self.etw_stats or {}).get("events_lost", 0) + (self.etw_stats or {}).get("log_buffers_lost", 0)
            if lost:
                report += f"\nFRAMES · ETW perdió {lost} eventos/búferes: la captura puede tener huecos"
        if self.pm or etw_ok:
            if self.pm:
                with contextlib.suppress(subprocess.TimeoutExpired):
                    self.pm.wait(timeout=15)  # --terminate_on_proc_exit: tarda unos segundos en notar el cierre
                if self.pm.poll() is None:
                    self.pm.terminate()
                    with contextlib.suppress(subprocess.TimeoutExpired):
                        self.pm.wait(timeout=10)  # hasta que muere, el CSV sigue bloqueado
                # PresentMon muerto a la fuerza deja su sesión ETW abierta: sin pararla, las siguientes capturas
                # pierden todos sus eventos
                with contextlib.suppress(Exception):
                    if (left := frametrace.stop_orphans()) is not None:
                        print(f"[frames] sesión de PresentMon que quedó abierta, parada ({left['events_lost']} eventos perdidos)")
            try:
                ft, modes, busy = bench.load_frames(self.pm_csv)
                neck = pacing.bottleneck(busy)
                segs = bench.match_segments(self.game_name, self.game_exe, self.pm_csv.name, ft)  # log del juego
                m, total = bench.analyze(ft, self.game_name, segs)
                play = ([x for g in bench.by_segments(ft, segs) for x in g] if segs else ft)
                pace = pacing.analyze(play, native.refresh_rate(), self.game_name)
                m["pacing"] = {k: v for k, v in pace.items() if k != "where"} | {"bottleneck": neck}
                report += (f"\nFRAMES (partida{' según el log del juego' if segs else ''}, {m['seconds'] / 60:.1f} min) · avg {m['avg_fps']} FPS · 1 % low {m['p1_low']}"
                           f" · 0.1 % low {m['p01_low']} · stutter {m['stutter_per_min']}/min"
                           f"\n       {m['matches']} partida(s) · FPS por fase: {bench.fmt_phases(m['phases']) or '-'}"
                           f"\n       pausas/cargas quitadas: {m['pauses']} ({m['pause_s']} s)"
                           f"{'' if m['valid'] else ' · sesión demasiado corta: no se usa como referencia'}"
                           f"\n       (sesión entera con lobby y cargas: avg {total['avg_fps']} FPS) · {self.pm_csv.name}"
                           f"\n{pacing.render(pace, modes)}"
                           f"{chr(10) + pacing.render_bottleneck(neck) if neck else ''}")
                if self.culprit:
                    spans = culprit.stutter_spans(bench.load_timeline(self.pm_csv, self.pm_t0))
                    res = culprit.analyze(self.culprit.samples, spans)
                    # no llamarlo `irq`: taparía el módulo irq y irq.tune_on_session() fallaba más abajo
                    irq_sum = culprit.irq_summary(self.culprit.irq_cpu, time.time() - self.t0, self.game_cpus)
                    m["culprits"], m["irq"] = res["culprits"], irq_sum
                    if txt := culprit.render(res, irq_sum, self.game_cpus, self.bg_cpus != self.all_cpus):
                        report += "\n" + txt
            except (OSError, ValueError) as e:
                report += f"\nFRAMES · sin datos ({e})"
        report += f"\nCPU · límite de rendimiento mínimo {self.perf_min:.0f} % {'<- THROTTLING' if self.perf_min < 100 else ''}"
        if self.restopped:
            report += "\nSERVICIOS que Windows volvió a arrancar durante la partida (parados otra vez): " + ", ".join(
                f"{k} x{v}" for k, v in sorted(self.restopped.items()))
        if self.gave_up:
            report += f"\n    rearrancados {MAX_RESTOP} veces, se dejaron en paz (algo los necesita): {', '.join(self.gave_up)}"
        if self.reacted:
            report += "\nSERVICIOS hibernados porque gastaban CPU durante la partida: " + ", ".join(self.reacted)
        if self.svc_skipped:
            report += "\nSERVICIOS sin tocar a propósito: " + " · ".join(f"{k} ({v})" for k, v in self.svc_skipped.items())
        entry = {
            "ts": bench.now(), "game": self.game_name, "minutes": round((time.time() - self.t0) / 60, 1),
            "metrics": m, "perf_limit_min": round(self.perf_min), "csv": self.pm_csv.name if self.pm_csv else None,
            "provenance": bench.provenance(bench.game_version(self.game_name, self.game_exe)),
            "dpc": [], "capture": "etl" if self.etw else "live" if self.pm else None,
            "etw": self.etw_stats}
        self.avg_fps = (m or {}).get("avg_fps")
        sessions = self.data_dir / "sessions.jsonl"
        bench.record(sessions, entry)  # desde aquí la partida ya sale en la interfaz
        self._act("saved", self.game_name)
        with contextlib.suppress(Exception):  # el resumen te llega solo: mientras juegas no abres ZDGE
            if getattr(self, "notify", True):
                summary.notify_session(entry, sessions, Path(__file__).resolve().parent)
        woke = audit.wake(self.svc_path)
        self._act("restore", processes=n, services=len(woke), pending_processes=len(pending))
        report += (f"\n[-] Sistema restaurado: {n} procesos devueltos a su estado original"
                   f"{', servicios reanudados: ' + ', '.join(woke) if woke else ''}.")
        dpc_rows = self._dpc_finish()
        if dpc_rows:
            report += "\n" + dpc.render(dpc_rows)
            entry["dpc"] = dpc_rows[:8]
            with contextlib.suppress(OSError, ValueError):
                bench.update_session(sessions, entry)
        if native.is_admin():  # `zdge irq --tune-gpu`: esta partida cuenta como benchmark de la opción a prueba
            with contextlib.suppress(OSError, ValueError, KeyError):
                if msg := irq.tune_on_session(self.data_dir / "irq_tune.json", self.data_dir / "irq_backup.json",
                                              entry, psutil.boot_time(), time.time()):
                    kind, _, cpu = msg.partition(":")
                    self._act("irq_" + kind, cpu=cpu)
                    report += f"\nINTERRUPCIONES GPU · {'probando CPU ' + cpu + ' (reinicia)' if kind == 'next' else 'elegida: ' + cpu}"
        self.report_dir.mkdir(parents=True, exist_ok=True)
        (self.report_dir / time.strftime("session-%Y%m%d-%H%M%S.txt")).write_text(report, encoding="utf-8")
        if self.pm_csv and self.pm_csv.exists():
            compress_later(self.report_dir, [self.pm_csv])
        return report

    def _kernel_start(self) -> None:
        with contextlib.suppress(OSError):
            self.kmods, self.k0 = native.kernel_modules(), native.process_threads(4)

    def _kernel_lines(self, dur: float) -> list[str]:
        """System (pid 4) es kernel: ¿qué driver? Sus hilos por módulo de inicio. Sin admin Windows oculta las
        direcciones y no se atribuye nada (mejor eso que culpar a ntoskrnl de todo)."""
        if not self.k0:
            return []
        try:
            by = native.kernel_cpu_by_driver(self.k0, native.process_threads(4), self.kmods)
        except OSError:
            return []
        if not by:
            return ["  KERNEL (System) · sin atribución: Windows oculta las direcciones (ejecuta ZDGE como admin)"]
        top = sorted(by.items(), key=lambda kv: -kv[1][0])[:6]
        return ["  KERNEL (System, por driver): " + " · ".join(
            f"{n} {100 * cpu / dur:.1f} % ({cs / dur:.0f} ctx/s)" for n, (cpu, cs) in top if cpu > 0)]

    def _report(self) -> str:
        # shortcut: no mide procesos que murieron durante la partida; si hiciera falta, muestrear en refresh()
        dur = max(time.time() - self.t0, 1.0)
        svc = audit.service_pids()
        rows = []
        for (pid, ct), (name, cpu, ctx) in _cpu_snapshot().items():
            if pid not in (self.game.pid, self.pm.pid if self.pm else None, os.getpid()):  # ni el juego ni ZDGE
                _, cpu0, ctx0 = self.cpu0.get((pid, ct), (name, 0.0, 0))
                if pid in svc:  # "svchost.exe" no dice nada; "svchost.exe [WSearch]" sí
                    name = f"{name} [{','.join(svc[pid][:3])}]"
                # max(0): el total de un proceso baja si mueren hilos con muchos cambios de contexto
                rows.append(((cpu - cpu0) / dur, max(0.0, (ctx - ctx0) / dur), name, pid))
        rows.sort(reverse=True)
        L = [f"TELEMETRÍA · {self.game_name} · {dur / 60:.1f} min",
             "  CPU (% de 1 núcleo)    ctx/s   proceso"]
        for cpu, ctx, name, pid in rows[:20]:
            flag = ""
            if cpu > HOSTILE_CPU or ctx > HOSTILE_CTX:
                rec = self.touched.get(pid)
                if rec and rec.get("confined"):
                    flag = "  <- voz: movido a CPUs de fondo (no se congela)"
                elif name.lower() in self.win_bg:
                    flag = f"  <- mantenimiento de Windows: {'aislado' if rec else 'NO se pudo aislar (¿admin?)'}"
                elif pid in svc:
                    flag = "  <- candidato a 'hibernate_services'"
                else:  # solo lo que se puede congelar sin romper Windows (System, dwm, csrss: nunca)
                    if exe := native.image_path(pid):  # sin abrir el proceso
                        if is_third_party(exe):
                            base = os.path.basename(exe).lower()
                            flag = ("  <- protegido (launcher/voz/antitrampas)" if any(s in base for s in self.never)
                                    else "  <- hostil: candidato a 'suspend'")
            L.append(f"  {100 * cpu:8.2f} %   {ctx:10.0f}   {name} (pid {pid}){flag}")
        return "\n".join(L + self._kernel_lines(dur))


def _minecraft(p: native.Ref, lib: games.Library) -> bool:
    """Java de Minecraft (Lunar, launcher oficial, Prism, Forge/Fabric...), con o sin la ventana en primer plano.
    Única excepción a "no abrir el juego": la línea de comandos de un java.exe solo se lee abriéndolo, y Minecraft
    Java no lleva antitrampas de cliente (y la línea distingue un servidor, que no se prioriza)."""
    key = (p.pid, p.create_time())
    if key not in lib.java:
        exe, cmd = p.exe(), []
        with contextlib.suppress(psutil.Error, OSError):
            if (h := _open(p.pid, p.create_time())) is not None:
                cmd = h.cmdline()
        lib.java[key] = games.is_minecraft(p.name(), cmd, exe)
    return lib.java[key]


def find_game(lib: games.Library, stable: games.Stable, gpu: native.GpuUsage | None = None) -> native.Ref | None:
    """Por nombre (conocidos, elegidos, los que Windows reconoce y los aprendidos), Minecraft (Java), la ventana en
    primer plano si vive en una carpeta de juegos, o, en Automático, cualquier programa a pantalla completa que dibuja
    con la GPU en 3D (un juego que nadie conoce): ese se aprende y la próxima vez va por su nombre."""
    lib.refresh()
    names, java = lib.by_name(), []
    only_mine = lib.mode == "library"
    # Solo el juego que está delante. Un juego abierto de fondo (Roblox se queda abierto minimizado) no activa nada:
    # con él delante, Game Mode habría apartado al juego al que de verdad se está jugando.
    fg = native.foreground_pid()
    table = native.procs()  # sin OpenProcess: ni el juego ni su antitrampas se abren para reconocerlos
    if fg and (q := table.get(fg)) is not None:
        name = q.name.lower()
        if name in ("java.exe", "javaw.exe"):  # Java es Minecraft solo si su línea lo dice (no cualquier app Java)
            if not only_mine or name in lib.targets:
                java.append(native.Ref(fg, table))
        elif name in names:
            return native.Ref(fg, table) if stable.see(fg) else None
    for p in java:
        if _minecraft(p, lib):
            return p if stable.see(p.pid) else None
    if len(lib.java) > 64:  # que la caché no crezca con cada Java que se abre y se cierra
        alive = {p.pid for p in java}
        lib.java = {k: v for k, v in lib.java.items() if k[0] in alive}
    found, generic = None, False
    usage = gpu.read() if gpu and not only_mine else {}  # media desde el sondeo anterior (~2 s)
    try:
        if (pid := fg) and pid in table:
            p = native.Ref(pid, table)
            name = p.name()
            if name.lower() not in ("java.exe", "javaw.exe"):
                exe = p.exe() or name
                # solo por su carpeta (steamapps, Epic...): además tiene que dibujar con la GPU, como un juego aunque
                # esté en un menú. Un launcher, un configurador o un informe de errores en esa carpeta, no.
                if lib.is_game(exe) and (name.lower() in names or not usage or usage.get(pid, 0.0) >= games.GPU_MIN):
                    found = p
                elif (not only_mine and usage.get(pid, 0.0) >= games.GPU_MIN and native.fullscreen_pid() == pid
                      and lib.looks_like_game(name) and (is_third_party(exe) or exe == name)):
                    found, generic = p, True
    except (ProcessLookupError, OSError):
        pass
    ok = stable.see(found.pid if found else None)
    if generic:  # un programa que nadie conoce: más tiempo delante, y se aprende solo tras una partida de verdad
        ok = ok and stable.n >= GENERIC_POLLS
        if ok:
            with contextlib.suppress(OSError):
                lib.pending = found.exe()
                print(f"[detección] {found.name()} parece un juego: pantalla completa y GPU en 3D")
    return found if ok else None


GENERIC_POLLS = 8  # sondeos seguidos (~16 s) a pantalla completa y con GPU para tratar como juego algo desconocido
LEARN_MINUTES = 3.0  # y solo se recuerda como juego si la partida duró esto y se midieron sus FPS


def _start(game: native.Ref, lib: games.Library, cfg: dict, bg_cpus, data_dir: Path) -> "Session | None":
    session = None
    with contextlib.suppress(psutil.Error, ProcessLookupError):  # murió al instante
        session = Session(game, cfg, bg_cpus, data_dir)
    pending, lib.pending = getattr(lib, "pending", None), None
    if session:
        with contextlib.suppress(OSError):
            session.learn = pending if pending and ntpath.basename(pending).lower() == game.name().lower() else None
        session.start()
    return session


def _end(session: "Session", lib: games.Library) -> None:
    _close(session)
    exe = getattr(session, "learn", None)
    if exe and (time.time() - session.t0) / 60 >= LEARN_MINUTES and getattr(session, "avg_fps", None):
        lib.learn(exe)
        print(f"[detección] {ntpath.basename(exe)} recordado como juego")


def _analysis_boost():
    """El motor vive con prioridad baja, EcoQoS y en los núcleos de fondo para no molestar al juego. Al cerrarlo ya no
    hay a quién molestar: el análisis (y PresentMon/tracerpt, que heredan la afinidad) usa todo el PC. Devuelve la
    función que lo deja como estaba."""
    me = psutil.Process()
    with contextlib.suppress(psutil.Error, OSError):
        prev = me.cpu_affinity(), me.nice()
        _try(me.cpu_affinity, list(range(psutil.cpu_count())))
        _try(me.nice, NORMAL)
        native.set_eco_qos(me.pid, False)

        def undo() -> None:
            _try(me.cpu_affinity, prev[0])
            _try(me.nice, prev[1])
            native.set_eco_qos(me.pid, True)
        return undo
    return lambda: None


def _close(session: Session) -> None:
    try:
        print(session.stop())
    except Exception as e:  # el informe puede fallar; la restauración va primero y el vigilante debe seguir vivo
        print(f"[!] El informe de la sesión falló: {e!r}")


def _single_instance() -> socket.socket:
    """Dos ZDGE a la vez se deshacen el trabajo: el segundo 'restauraría' la sesión viva del primero."""
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 47653))
    except OSError as e:
        if e.errno == errno.EADDRINUSE:
            sys.exit("ZDGE ya está abierto en otra ventana.")
    return s


def _reload_cfg(path: Path | None, mtime: float) -> tuple[dict | None, float]:
    """config.json cambió (la interfaz guarda ahí sus ajustes): el contenido nuevo, o None si no cambió."""
    if path is None:
        return None, mtime
    try:
        m = path.stat().st_mtime
        if m == mtime:
            return None, mtime
        return json.loads(path.read_text(encoding="utf-8-sig")), m
    except (OSError, ValueError):  # a medio escribir: se reintenta en la próxima vuelta
        return None, mtime


def compress_later(reports: Path, files: list[Path] | None = None) -> None:
    """Comprime las capturas de PresentMon (~250 MB por hora de juego en CSV, ~6 veces menos comprimidas y sin perder
    ningún dato) en otro proceso con prioridad mínima y sin ventana: no compite con el juego ni retrasa al vigilante."""
    with contextlib.suppress(OSError):
        subprocess.Popen([sys.executable, str(Path(__file__).with_name("zdge.py")), "compress", "--dir", str(reports),
                          *map(str, files or [])],
                         cwd=Path(__file__).parent, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=subprocess.CREATE_NO_WINDOW | subprocess.IDLE_PRIORITY_CLASS)


def watch(cfg: dict, data_dir: Path, cfg_path: Path | None = None, stop_when=None) -> str | None:
    """cfg_path: si se da, los cambios de config.json se aplican sin reiniciar (también en plena partida).
    stop_when(en_partida) -> motivo o None: se consulta cada pocos segundos; con un motivo, se deja todo como estaba
    (también la partida en curso) y se devuelve ese motivo."""
    lock = _single_instance()
    cfg_mtime = 0.0
    with contextlib.suppress(OSError):
        cfg_mtime = cfg_path.stat().st_mtime if cfg_path else 0.0
    with contextlib.suppress(OSError, ValueError):  # un respaldo ilegible lo aparta unblock(): nunca un bucle de errores
        restore_file(data_dir / "session_state.json")  # si la sesión anterior se cerró a la fuerza
    restore_power(data_dir)
    unblock(data_dir)
    frametrace.recover(data_dir / "frames_trace.json")  # una grabación .etl que quedó abierta al morir el motor
    with contextlib.suppress(Exception):
        frametrace.stop_orphans()  # la de PresentMon si murió a la fuerza: si no, ninguna captura recibe eventos
        livefps.stop_session()  # la sesión de FPS en directo de un motor que murió
        (data_dir / "live.json").unlink(missing_ok=True)
    if (data_dir / "session_state.json").exists() or (data_dir / "power_mode.json").exists():
        raise RuntimeError("Restauración pendiente: se conserva el respaldo y no se inicia otra sesión.")
    if woke := audit.wake(data_dir / "hibernated_services.json"):
        print(f"[restore] Servicios reanudados de una sesión interrumpida: {', '.join(woke)}")
    if native.is_admin():  # para aislar el mantenimiento de Windows (procesos de SYSTEM) y ver los hilos del kernel
        native.enable_privilege("SeDebugPrivilege")
    _, bg_cpus = resolve_cpus(cfg)
    me = psutil.Process()
    _try(me.cpu_affinity, bg_cpus)  # el vigilante no puede ser ruido: se aísla a sí mismo
    _try(me.nice, BELOW)
    native.set_eco_qos(me.pid, True)
    lib, stable = games.Library(cfg, data_dir / "learned_games.json"), games.Stable()
    gpu = native.GpuUsage()
    svc = data_dir / "service.json"  # la interfaz sabe así que el vigilante está vivo y con qué permisos
    with contextlib.suppress(OSError):
        data_dir.mkdir(parents=True, exist_ok=True)
        svc.write_text(json.dumps({"pid": os.getpid(), "elevated": native.is_admin(), "since": time.time()}),
                       encoding="utf-8")
    print(f"Esperando cualquier juego (Steam, Epic, Riot, HoYo, Xbox, GOG, EA, Ubisoft, Minecraft) · fondo: CPUs {bg_cpus}"
          "\nPara salir usa Ctrl+C: cerrar con la X puede dejar servicios en pausa hasta que vuelvas a abrir ZDGE.")
    with contextlib.suppress(Exception):  # partidas de otra copia de ZDGE (código fuente, portátil, instalación antigua)
        if added := migrate.run(data_dir):
            print(f"[historial] {added} partidas traídas de otra carpeta de ZDGE")
    compress_later(data_dir / "reports")  # capturas que quedaron sin comprimir (ZDGE cerrado a la fuerza, versiones anteriores)
    session, skip_pid, why, next_check = None, None, None, 0.0
    stop_flag, unfreeze_flag = data_dir / "stop.flag", data_dir / "unfreeze.flag"
    try:
        while True:
            if stop_when and time.monotonic() >= next_check:
                next_check = time.monotonic() + 3
                if why := stop_when(session is not None):
                    break
            new_cfg, cfg_mtime = _reload_cfg(cfg_path, cfg_mtime)
            if new_cfg:
                cfg = new_cfg  # la próxima partida usa todo lo nuevo; la actual, la lista de apps en pausa
                lib.set_cfg(cfg)
                if session:
                    resumed, paused = session.set_suspend(cfg.get("suspend", []))
                    if resumed or paused:
                        print(f"[config] Apps en pausa actualizadas: {resumed} reanudadas, {paused} pausadas")
            if stop_flag.exists():  # "Parar para este juego" en la interfaz: hasta que ese juego se cierre
                stop_flag.unlink(missing_ok=True)
                if session:
                    skip_pid = session.game.pid
                    _end(session, lib)
                    session = None
            if unfreeze_flag.exists():
                unfreeze_flag.unlink(missing_ok=True)
                if session:
                    session.unfreeze()
            if skip_pid and skip_pid not in native.procs():  # pid_exists() abriría el juego
                skip_pid = None
            if session is None:
                if (game := find_game(lib, stable, gpu)) and game.pid == skip_pid:
                    game = None
                if game:
                    session = _start(game, lib, cfg, bg_cpus, data_dir)
            elif not session.game.is_running():
                _end(session, lib)
                session = None
            elif (fg := native.foreground_pid()) and fg != session.game.pid and \
                    (other := find_game(lib, stable, gpu)) and other.pid != session.game.pid:
                # otro juego lleva unos segundos delante (de Roblox a Geometry Dash): Game Mode se pasa a ese
                print(f"[detección] Cambio de juego: {session.game_name} -> {other.name()}")
                _end(session, lib)
                session = _start(other, lib, cfg, bg_cpus, data_dir)
            else:
                session.refresh()
            time.sleep(cfg["poll_seconds"])
    except KeyboardInterrupt:
        pass
    finally:
        if session:
            _end(session, lib)
        svc.unlink(missing_ok=True)
        lock.close()
    return why
