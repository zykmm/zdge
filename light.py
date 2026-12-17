"""Modo ligero: qué servicios de terceros y de Windows se pausan durante la partida. GPL-3.0-only."""
import contextlib
import os

import psutil

import audit
import native
from audit import is_third_party
from gm_consts import HIBERNATE_AGGRESSIVE, HIBERNATE_SAFE, LIGHT_THIRD_PARTY, LIGHT_WINDOWS, REACTIVE


def light_reasons(cfg: dict, hw: dict | None = None) -> list[str]:
    """Por qué va el modo ligero: 'ram', 'cores', 'hdd' (PC modesto) o 'all' (PC potente con «Más a fondo»).
    Vacío = apagado. config light_mode: auto (por defecto, solo los modestos) / on (todos los PCs) / off."""
    mode = cfg.get("light_mode", "auto")
    if mode == "off":
        return []
    reasons = native.low_end_reasons(hw if hw is not None else native.hardware())
    return reasons or (["all"] if mode != "auto" else [])


def light_services(cfg: dict, dirs: dict[str, str] | None = None) -> list[str]:
    """Servicios de otras empresas que el modo ligero pausa: solo los de LIGHT_THIRD_PARTY que estén instalados (una
    lista de permitidos, no de excluidos: lo que ZDGE no conoce no se para). config.json no añade ninguno: lo puede
    reescribir cualquier programa del usuario y el motor corre con administrador.
    dirs, si se da, recibe {servicio: carpeta de su app}: si abres esa app en plena partida, su servicio vuelve."""
    try:
        svcs = audit.read_services()
    except OSError:
        return []
    allow = {n.lower() for n in LIGHT_THIRD_PARTY}
    out, open_apps, serving = [], None, None
    for n in sorted(svcs):
        if n.lower() not in allow or not audit.stoppable(n):
            continue
        if serving is None:
            serving = _listening_pids()
        with contextlib.suppress(psutil.Error, OSError):
            if psutil.win_service_get(n).pid() in serving:
                continue  # escucha en la red: un servidor (multimedia, base de datos, acceso remoto) que alguien usa
        folder = _service_dir(svcs[n]["path"])
        if open_apps is None:
            open_apps = _open_app_paths()
        if folder and any(a.startswith(folder) for a in open_apps):
            continue  # el ayudante de una app que tienes abierta (Codex, un cliente de nube...): pararlo la rompería
        out.append(n)
        if dirs is not None and folder:
            dirs[n] = folder
    return out


def _listening_pids() -> set[int]:
    """Procesos que esperan conexiones (TCP en LISTEN). Una vez por partida; con administrador ve todos."""
    try:
        return {c.pid for c in psutil.net_connections(kind="tcp") if c.status == psutil.CONN_LISTEN and c.pid}
    except (psutil.Error, OSError):
        return set()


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


def allowed_services(names) -> list[str]:
    """Los servicios de config.json que el motor (con administrador) puede parar: solo los de las listas de ZDGE.
    config.json lo puede reescribir cualquier programa del usuario: antes también aceptaba cualquier servicio «de
    terceros», y así un programa sin permisos podía hacer que el motor elevado parara un antivirus que no estuviera en
    la lista de protegidos. audit.stoppable sigue protegiendo red, audio, seguridad y antitrampas."""
    return _filter_services(names, third_party=False)


def wakeable_services(names) -> list[str]:
    """Los que se pueden volver a ARRANCAR desde un diario de una versión anterior (que también pausaba servicios de
    terceros): arrancar uno de esos solo lo devuelve a lo normal."""
    return _filter_services(names, third_party=True)


def _filter_services(names, third_party: bool) -> list[str]:
    import re
    known = {n.lower() for n in HIBERNATE_SAFE + HIBERNATE_AGGRESSIVE + LIGHT_WINDOWS + REACTIVE + LIGHT_THIRD_PARTY}
    if third_party:
        known.add("sysmain")  # lo paraban las versiones anteriores: un diario viejo puede tenerlo pendiente
    out = []
    for n in names or []:
        if not isinstance(n, str) or not re.fullmatch(r"[\w.\-]{1,80}", n) or n in out:
            continue
        # lo que nunca se para (Defender, red, audio, antitrampas…) queda fuera aunque su .exe viva fuera de Windows:
        # el de Defender está en ProgramData y contaba como «de terceros»
        if not audit.stoppable(n):
            continue
        if n.lower() in known or third_party and _third_party_service(n):
            out.append(n)
    return out


def _third_party_service(name: str) -> bool:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"SYSTEM\CurrentControlSet\Services\{name}") as k:
            image = os.path.expandvars(str(winreg.QueryValueEx(k, "ImagePath")[0]))
    except OSError:
        return False
    exe = image[1:image.find('"', 1)] if image.startswith('"') else image.split(" ")[0]
    return bool(exe) and is_third_party(exe)
