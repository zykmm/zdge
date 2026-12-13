"""Game Mode encendido o apagado, y si ZDGE arranca con el PC.

- Encender/apagar es el botón de la app y del menú de la bandeja: apagado deja `data/off.flag`. El motor lo mira cada
  pocos segundos, deja todo como estaba y se cierra; encendido se borra y se arranca el motor al momento. Sobrevive
  a reinicios: apagado sigue apagado hasta que lo enciendas.
- Administrador de tareas › Aplicaciones de arranque solo decide si ZDGE arranca al iniciar sesión.

- La entrada «ZDGE» de HKCU\\...\\Run es lo que sale en esa lista. Ejecuta `ZDGE.exe --start`, que solo pide a Windows
  lanzar la tarea programada «ZDGE».
- La tarea programada no tiene disparadores propios: solo existe para arrancar el motor con permisos de administrador
  sin el aviso de UAC en cada inicio de sesión (se acepta una vez, al instalar).
- Si en el Administrador de tareas pones ZDGE en «Deshabilitado», Windows lo apunta en StartupApproved\\Run y no lo
  arranca al iniciar sesión. Lo que ya está en marcha sigue: se apaga con el botón.
"""
from __future__ import annotations

import subprocess
import winreg
from pathlib import Path

import paths

NAME = "ZDGE"  # nombre de la tarea programada y de la entrada de arranque
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
NO_WINDOW = subprocess.CREATE_NO_WINDOW


def run_command(app: Path) -> str:
    return f'"{app}" --start'


def registered() -> str | None:
    """El comando de la entrada de arranque, o None si no existe."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN) as k:
            return str(winreg.QueryValueEx(k, NAME)[0])
    except OSError:
        return None


def disabled_in_taskmgr() -> bool:
    """Windows guarda 02/06 = habilitado y 03/07 = deshabilitado en el primer byte (bit 0)."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, APPROVED) as k:
            v = winreg.QueryValueEx(k, NAME)[0]
        return bool(v) and bool(v[0] & 1)
    except OSError:
        return False


def enabled() -> bool:
    """Arranca con el PC: la entrada existe y no está deshabilitada en el Administrador de tareas."""
    return registered() is not None and not disabled_in_taskmgr()


def off_flag() -> Path:
    return paths.DATA / "off.flag"


def is_off() -> bool:
    """Game Mode apagado con el botón de la app o de la bandeja."""
    return off_flag().exists()


def set_off(off: bool) -> None:
    f = off_flag()
    if off:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("off", encoding="utf-8")
    else:
        f.unlink(missing_ok=True)


def register(app: Path, fresh: bool = False) -> None:
    """Crea (o corrige) la entrada de arranque. fresh: instalación nueva, así que se arranca habilitada aunque una
    instalación anterior se hubiera deshabilitado. Si no, se respeta lo que el usuario eligió en el Administrador."""
    cmd = run_command(app)
    if registered() != cmd:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN) as k:
            winreg.SetValueEx(k, NAME, 0, winreg.REG_SZ, cmd)
    if fresh:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, APPROVED) as k:
            winreg.SetValueEx(k, NAME, 0, winreg.REG_BINARY, bytes([2]) + bytes(11))


def unregister() -> None:
    for key in (RUN, APPROVED):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, NAME)
        except OSError:
            pass


def code_mtime(root: Path) -> float:
    """Última vez que cambió el código del motor (la interfaz, ui_server.py y appinfo.py, no cuenta)."""
    skip = {"test_zdge.py", "ui_server.py", "appinfo.py", "updater.py"}
    return max((p.stat().st_mtime for p in root.glob("*.py") if p.name not in skip), default=0.0)


def _schtasks(*args: str) -> subprocess.CompletedProcess:
    """El Programador de tareas puede quedarse sin responder (Windows Update, servicio ocupado): nunca se espera más
    de 30 s; si no contesta, cuenta como fallo y quien llama sigue."""
    try:
        return subprocess.run(["schtasks", *args], capture_output=True, creationflags=NO_WINDOW, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return subprocess.CompletedProcess(["schtasks", *args], 1, b"", b"")


def task_xml() -> str:
    r = _schtasks("/Query", "/TN", NAME, "/XML")
    if r.returncode:
        return ""
    raw = r.stdout
    for enc in ("utf-16", "utf-8", "mbcs"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return ""


def task_current() -> bool:
    """La tarea existe y es la de esta versión (arranca ZDGE.exe --engine, sin disparador de inicio de sesión)."""
    xml = task_xml()
    return "--engine" in xml and "LogonTrigger" not in xml


def start_task() -> bool:
    """Arranca el motor. No pide UAC: la tarea ya tiene los permisos. Si ya está en marcha, no hace nada."""
    return _schtasks("/Run", "/TN", NAME).returncode == 0


def end_task() -> bool:
    return _schtasks("/End", "/TN", NAME).returncode == 0
