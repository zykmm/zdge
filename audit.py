"""Snapshot del sistema (servicios, drivers, autoarranque, tareas, procesos), diff contra la línea base
y reingeniería reversible de servicios de terceros (auto -> manual)."""
import csv
import io
import json
import os
import re
import subprocess
import time
import winreg

import psutil
import native
import paths

WINDIR = os.environ.get("SystemRoot", r"C:\Windows").lower()
START = {0: "boot", 1: "system", 2: "auto", 3: "manual", 4: "disabled"}
RUN_KEYS = [
    (winreg.HKEY_LOCAL_MACHINE, "HKLM", r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run"),
    (winreg.HKEY_LOCAL_MACHINE, "HKLM", r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Run"),
    (winreg.HKEY_CURRENT_USER, "HKCU", r"Software\Microsoft\Windows\CurrentVersion\Run"),
]


def is_third_party(path: str) -> bool:
    """True si el binario no vive dentro de %SystemRoot% (= algo que instalaste tú)."""
    p = os.path.expandvars(path).strip().strip('"').lower().removeprefix("\\??\\")
    # sin unidad = relativo a Windows (\SystemRoot\..., system32\...) o pseudo-proceso (Registry, System)
    if p[1:3] != ":\\" or p.startswith(WINDIR + "\\"):
        return False
    # partes de Windows que se instalan fuera de su carpeta (Defender se actualiza en ProgramData\Microsoft)
    return not any(m in p for m in ("\\programdata\\microsoft\\windows defender\\", "\\windows defender\\",
                                    "\\microsoft\\windows defender advanced threat protection\\"))


def _run(*cmd) -> subprocess.CompletedProcess:
    try:  # sc/schtasks pueden colgarse con el servicio ocupado: el motor no se queda esperando
        r = subprocess.run(cmd, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=30)
    except (OSError, subprocess.SubprocessError):
        r = subprocess.CompletedProcess(cmd, 1, b"", b"")
    for attr in ("stdout", "stderr"):  # schtasks/sc escriben UTF-8 u OEM según la consola
        raw = getattr(r, attr)
        try:
            setattr(r, attr, raw.decode("utf-8"))
        except UnicodeDecodeError:
            setattr(r, attr, raw.decode("oem", errors="replace"))
    return r


def _values(key) -> dict:
    out, i = {}, 0
    while True:
        try:
            name, data, _ = winreg.EnumValue(key, i)
        except OSError:
            return out
        out[name] = data
        i += 1


def read_services() -> dict:
    out = {}
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services") as root:
        for i in range(winreg.QueryInfoKey(root)[0]):
            name = winreg.EnumKey(root, i)
            try:
                with winreg.OpenKey(root, name) as k:
                    v = _values(k)
            except OSError:
                continue
            start, typ = v.get("Start"), v.get("Type")
            # 0x80 = instancia por usuario (sufijo aleatorio en cada inicio de sesión): solo ruido en el diff
            if isinstance(start, int) and isinstance(typ, int) and not typ & 0x80:
                out[name] = {"start": start, "type": typ, "delayed": v.get("DelayedAutostart", 0),
                             "path": str(v.get("ImagePath", ""))}
    return out


def read_run() -> dict:
    out = {}
    for hive, label, path in RUN_KEYS:
        try:
            with winreg.OpenKey(hive, path) as k:
                out.update({f"{label}\\{path}\\{n}": str(d) for n, d in _values(k).items()})
        except OSError:
            pass
    return out


def read_tasks() -> dict:
    r = _run("schtasks", "/query", "/fo", "csv", "/nh")
    return {row[0]: row[2] for row in csv.reader(io.StringIO(r.stdout)) if len(row) >= 3}


def read_processes() -> dict:
    out = {}
    for q in native.procs().values():  # sin abrir procesos (puede haber un juego con antitrampas abierto)
        if (exe := native.image_path(q.pid)) and is_third_party(exe):
            out[q.name] = exe
    return out


def snapshot() -> dict:
    return {"created": time.strftime("%Y-%m-%d %H:%M"), "services": read_services(), "run": read_run(),
            "tasks": read_tasks(), "processes": read_processes()}


def diff(base: dict, now: dict) -> dict:
    out = {}
    for cat in ("services", "run", "tasks", "processes"):
        b, n = base.get(cat, {}), now.get(cat, {})
        out[cat] = {"added": {k: n[k] for k in n.keys() - b.keys()},
                    "removed": sorted(b.keys() - n.keys()),
                    "changed": {k: (b[k], n[k]) for k in n.keys() & b.keys() if b[k] != n[k]}}
    return out


def render(base: dict, now: dict) -> str:
    d = diff(base, now)
    L = [f"AUDITORÍA DE ENTROPÍA · línea base {base['created']} -> ahora {now['created']}", ""]
    added = d["services"]["added"]
    L.append(f"[SERVICIOS/DRIVERS NUEVOS] {len(added)}")
    for n, s in sorted(added.items(), key=lambda kv: kv[1]["start"]):  # boot/system/auto primero: más impacto
        kind = "driver  " if s["type"] & 0x3 else "servicio"
        L.append(f"  {START.get(s['start'], '?'):8} {kind} {n}  {s['path']}")
    ch = {n: (a, b) for n, (a, b) in d["services"]["changed"].items() if a["start"] != b["start"]}
    L += ["", f"[SERVICIOS QUE CAMBIARON SU INICIO] {len(ch)}"]
    L += [f"  {n}: {START.get(a['start'])} -> {START.get(b['start'])}" for n, (a, b) in sorted(ch.items())]
    for cat, title in (("run", "AUTOARRANQUE (Run) NUEVO"), ("tasks", "TAREAS PROGRAMADAS NUEVAS"),
                       ("processes", "PROCESOS RESIDENTES DE TERCEROS NUEVOS")):
        a = d[cat]["added"]
        L += ["", f"[{title}] {len(a)}"] + [f"  {k}  {v}" for k, v in sorted(a.items())]
    return "\n".join(L)


def service_candidates(services: dict, keep: list[str]) -> list[str]:
    """Servicios Win32 de terceros en inicio automático (nunca drivers ni plantillas de usuario)."""
    keep = [k.lower() for k in keep]
    return sorted(n for n, s in services.items()
                  if s["start"] == 2 and s["type"] & 0x30 and not s["type"] & 0xC3
                  and is_third_party(s["path"]) and not any(k in f"{n} {s['path']}".lower() for k in keep))


def service_pids() -> dict[int, list[str]]:
    """{pid: [servicios]}: con el svchost dividido (Win10 1703+ con >3.5 GB RAM) casi cada servicio tiene su propio
    proceso, así que la telemetría por proceso ES telemetría por servicio de Windows."""
    out: dict[int, list[str]] = {}
    for s in psutil.win_service_iter():
        try:
            pid = s.pid()
        except (psutil.Error, OSError):
            continue
        if pid:
            out.setdefault(pid, []).append(s.name())
    return out


# Nunca se detienen, aunque alguien los ponga en config.json: red, audio/voz, mandos/Bluetooth, Xbox/Store,
# seguridad, núcleo del sistema y antitrampas. Ghost Tune 0.3.0 (la versión anterior de este trabajo) paraba varios
# (NlaSvc, iphlpsvc, bthserv, BTAGService, XboxGipSvc, wlidsvc...), lo que rompía mandos, micrófonos BT, el chat de
# grupo de Xbox o la Store. ZDGE corrige esa lista.
# Fuentes: reports/Servicios de Windows al jugar.md
NEVER_STOP = frozenset(s.lower() for s in (
    "RpcSs", "RpcEptMapper", "DcomLaunch", "LSM", "CoreMessagingRegistrar", "Winmgmt", "BrokerInfrastructure",
    "SystemEventsBroker", "TimeBroker", "Power", "EventLog", "Schedule", "ProfSvc", "UserManager", "PlugPlay",
    "Themes", "FontCache", "DusmSvc", "WaaSMedicSvc", "WpnService", "WpnUserService", "CryptSvc", "TrustedInstaller",
    "BFE", "mpssvc", "Dhcp", "Dnscache", "nsi", "NlaSvc", "netprofm", "Wcmsvc", "WinHttpAutoProxySvc", "iphlpsvc",
    "RasMan", "WlanSvc", "WinDefend", "wscsvc", "SecurityHealthService",
    "Audiosrv", "AudioEndpointBuilder", "MMCSS", "camsvc", "FrameServer", "PhoneSvc", "TextInputManagementService",
    "TabletInputService", "midisrv", "bthserv", "BTAGService", "BthAvctpSvc", "XboxGipSvc", "XboxNetApiSvc",
    "XblAuthManager", "XblGameSave", "GamingServices", "GamingServicesNet", "GameInputSvc", "wlidsvc", "TokenBroker",
    "ClipSVC", "LicenseManager", "vgc", "vgk", "EasyAntiCheat", "EasyAntiCheat_EOS", "BEService", "FACEITService",
    "FACEIT"))
NEVER_STOP_PATTERNS = ("anticheat", "anti-cheat", "battleye", "vanguard", "faceit", "javelin", "nvdisplay", "nvcontainer")
WU_STACK = frozenset({"wuauserv", "usosvc", "bits", "dosvc"})  # no se paran con una instalación en curso


def _base_name(name: str) -> str:
    """Servicios por usuario: 'WpnUserService_3f2a1' -> 'wpnuserservice'."""
    n = name.lower()
    head, _, tail = n.rpartition("_")
    return head if head and tail and all(c in "0123456789abcdef" for c in tail) else n


def stoppable(name: str, display: str = "") -> bool:
    n, d = _base_name(name), display.lower()
    return n not in NEVER_STOP and not any(p in n or p in d for p in NEVER_STOP_PATTERNS)


def _dependents() -> dict[str, set[str]]:
    """{servicio: {servicios que dependen de él}} desde DependOnService del registro."""
    out: dict[str, set[str]] = {}
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services") as root:
        for i in range(winreg.QueryInfoKey(root)[0]):
            name = winreg.EnumKey(root, i)
            try:
                with winreg.OpenKey(root, name) as k:
                    deps, _ = winreg.QueryValueEx(k, "DependOnService")
            except OSError:
                continue
            for d in deps if isinstance(deps, list) else []:
                out.setdefault(d.lower(), set()).add(name)
    return out


_DEPS: dict = {"at": None, "v": None}
DEPS_TTL = 600  # s: quién depende de quién solo cambia al instalar algo; leerlo son ~700 claves del registro


def dependents_cached() -> dict[str, set[str]]:
    """_dependents() una vez cada 10 min: antes se releía en cada parada de servicios, cada 30 s de partida."""
    now = time.monotonic()
    if _DEPS["v"] is None or now - _DEPS["at"] > DEPS_TTL:
        _DEPS["v"], _DEPS["at"] = _dependents(), now
    return _DEPS["v"]


def running_dependents(name: str, deps: dict[str, set[str]] | None = None) -> list[str]:
    out = []
    for d in sorted((deps if deps is not None else _dependents()).get(name.lower(), ())):
        try:
            if psutil.win_service_get(d).status() == "running":
                out.append(d)
        except (psutil.Error, OSError):
            pass
    return out


def installing() -> bool:
    """TrustedInstaller/TiWorker activos = Windows está instalando algo: cortar la pila de Update a medias es peor."""
    return any(q.name.lower() in ("trustedinstaller.exe", "tiworker.exe") for q in native.procs().values())


def hibernate(names: list[str], path, skipped: dict[str, str] | None = None) -> tuple[list[str], list[str]]:
    """Detiene los servicios de la lista que estén corriendo, SIN cambiar su tipo de inicio. Desactivar servicios
    no aguanta en Windows 11 (Windows Update Medic y las actualizaciones los reactivan); pararlos solo durante la
    partida no deja nada que 'reparar'. Guarda la lista antes de tocar nada para poder reanudarlos tras un cierre forzado.
    Nunca toca NEVER_STOP, ni servicios con dependientes en marcha, ni la pila de Update si hay una instalación.
    `skipped` recibe {servicio: motivo} de lo que no se paró a propósito."""
    skipped = {} if skipped is None else skipped
    running, deps, busy = [], None, None
    for n in names:
        try:
            svc = psutil.win_service_get(n)
            if svc.status() != "running":
                continue
            if not stoppable(n, svc.display_name()):
                skipped[n] = "protegido"
                continue
        except (psutil.Error, OSError):
            continue
        if n.lower() in WU_STACK:
            busy = installing() if busy is None else busy
            if busy:
                skipped[n] = "instalación de Windows en curso"
                continue
        deps = dependents_cached() if deps is None else deps
        if dep := running_dependents(n, deps):
            skipped[n] = "lo usan " + ", ".join(dep[:3])
            continue
        running.append(n)
    try:
        pending = list(paths.read_state(path, []))  # lo que wake() no pudo reanudar
    except paths.Untrusted:
        pending = []  # una lista que no escribió el motor elevado no decide qué servicios se arrancan luego
    want = sorted({*running, *pending})
    if want != sorted(pending):  # cada 30 s se vuelve a mirar: el diario solo se reescribe si cambia
        path.parent.mkdir(parents=True, exist_ok=True)
        paths.write_state(path, want, flush=True)
    stopped, failed = [], []
    for n in running:
        (stopped if _run("sc.exe", "stop", n).returncode == 0 else failed).append(n)
    return stopped, failed


def wake_one(path, name: str) -> bool:
    """Arranca uno solo de los servicios que hibernate() detuvo y lo quita del diario. False si no estaba parado
    por ZDGE o no arrancó (en ese caso sigue en el diario y wake() lo reintenta al acabar la partida)."""
    try:
        names = paths.read_state(path)
    except paths.Untrusted:
        return False
    if not names or name not in names:
        return False
    rc = _run("sc.exe", "start", name).returncode
    if rc not in (0, 1056, 1058, 1060):  # arrancado / ya corría / deshabilitado / no existe
        return False
    rest = [n for n in names if n != name]
    if rest:
        paths.write_state(path, rest)
    else:
        paths.drop_state(path)
    return rc in (0, 1056)


def wake(path) -> list[str]:
    """Arranca de nuevo lo que hibernate() detuvo (también tras un cierre forzado). Solo servicios que existen y que
    ZDGE puede tocar: el diario nunca sirve para arrancar cualquier cosa."""
    try:
        names = paths.read_state(path)
    except paths.Untrusted as e:
        print(f"[restore] {e}")
        return []
    if not names:
        return []
    ok, failed = [], []
    for n in names:
        if not isinstance(n, str) or not re.fullmatch(r"[\w.\-]{1,80}", n) or not stoppable(n):
            continue
        for attempt in range(5):  # tras una sesión corta el servicio aún puede estar en STOP_PENDING
            rc = _run("sc.exe", "start", n).returncode
            if rc in (0, 1056, 1058, 1060):  # arrancado / ya corría / deshabilitado / no existe
                break
            time.sleep(1)
        if rc in (0, 1056):
            ok.append(n)
        elif rc not in (1058, 1060):
            failed.append(n)
    if failed:  # se reintenta en el próximo arranque de ZDGE
        paths.write_state(path, failed)
        print(f"[!] No se pudieron reanudar ahora: {', '.join(failed)}")
    else:
        paths.drop_state(path)
    return ok


