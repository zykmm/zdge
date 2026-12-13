"""Dónde vive cada cosa de ZDGE.

APP  = la carpeta del programa (código, runtime, ui/dist, tools/PresentMon incluido).
HOME = la carpeta de datos del usuario: config.json y data/ (sesiones, estado de la partida, iconos).

Instalado (Archivos de programa, o %LOCALAPPDATA%\\Programs sin administrador), HOME es %LOCALAPPDATA%\\ZDGE: cada
actualización vacía la carpeta del programa y las partidas no pueden vivir ahí.
Así el motor, que corre con permisos de administrador, nunca ejecuta código que otro programa del usuario pueda
reescribir. Desde el código fuente o la versión portátil, APP y HOME son la misma carpeta, como siempre.
ZDGE_HOME fuerza otra carpeta de datos (tests, varias instalaciones).
"""
from __future__ import annotations

import os
import json
import shutil
import tempfile
from pathlib import Path

APP = Path(__file__).resolve().parent


def _protected(folder: Path) -> bool:
    """True si la carpeta está bajo Archivos de programa (instalación de sistema, solo administradores)."""
    low = str(folder).lower()
    roots = [os.environ.get(v) for v in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432")]
    return any(r and low.startswith(r.lower().rstrip("\\") + "\\") for r in roots)


def _installed(folder: Path) -> bool:
    """True si el instalador puso aquí ZDGE: Archivos de programa, o %LOCALAPPDATA%\\Programs sin administrador.
    Cada actualización vacía esa carpeta, así que los datos no pueden vivir dentro."""
    if _protected(folder):
        return True
    local = os.environ.get("LOCALAPPDATA")
    return bool(local) and str(folder).lower().startswith(str(Path(local) / "Programs").lower() + "\\")


def _home() -> Path:
    if os.environ.get("ZDGE_HOME"):
        return Path(os.environ["ZDGE_HOME"])
    if _installed(APP):
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "ZDGE"
    return APP


HOME = _home()
DATA = HOME / "data"
CONFIG = HOME / "config.json"
DEFAULT_CONFIG = APP / "config.default.json"


def atomic_json(path: Path, value) -> None:
    """Publish a complete journal only after its contents have been flushed.

    A failed write/replace leaves the previous journal intact. Call before the
    system change; errors must propagate so an unrecorded change cannot proceed.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def ensure_config() -> Path:
    """config.json del usuario; la primera vez se crea a partir de config.default.json (sin juegos ni extras)."""
    if not CONFIG.exists():
        CONFIG.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(DEFAULT_CONFIG, CONFIG)
    return CONFIG


def tool_dirs() -> list[Path]:
    """Carpetas donde buscar PresentMon: la del programa primero (incluida en el instalador, protegida)."""
    dirs = [APP / "tools"]
    if HOME != APP:
        dirs.append(HOME / "tools")
    return dirs
