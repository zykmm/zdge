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

import contextlib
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


# ---------------------------------------------------------------- diarios de confianza (motor con administrador)
# Los diarios con los que el motor elevado deshace cambios (procesos, servicios, energía, registro, driver) no pueden
# salir solo de data/: cualquier programa del usuario puede reescribir esa carpeta y el motor obedecería con
# administrador. Con administrador, el original va en HKLM\SOFTWARE\ZDGE\State (solo un administrador escribe ahí) y
# el archivo de data/ es una copia para que la interfaz lo enseñe. Sin administrador no hay frontera que proteger:
# el archivo es el diario, como siempre.
STATE_KEY = r"SOFTWARE\ZDGE\State"


class Untrusted(ValueError):
    """Hay un diario en data/ que no escribió el motor con administrador: no se obedece."""


def _state_name(path: Path) -> str:
    return str(Path(path).resolve()).lower()


def _state_key(write: bool):
    import winreg
    access = (winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE) if write else winreg.KEY_QUERY_VALUE
    access |= winreg.KEY_WOW64_64KEY
    if write:
        return winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, STATE_KEY, 0, access)
    return winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, STATE_KEY, 0, access)


def _state_get(path: Path) -> str | None:
    import winreg
    try:
        with _state_key(False) as k:
            return str(winreg.QueryValueEx(k, _state_name(path))[0])
    except FileNotFoundError:
        return None


def _state_set(path: Path, data: str, flush: bool) -> None:
    import winreg
    with _state_key(True) as k:
        winreg.SetValueEx(k, _state_name(path), 0, winreg.REG_SZ, data)
        if flush:
            winreg.FlushKey(k)


def _state_del(path: Path) -> None:
    import winreg
    try:
        with _state_key(True) as k:
            winreg.DeleteValue(k, _state_name(path))
    except FileNotFoundError:
        pass


def write_state(path: Path, value, flush: bool = False) -> None:
    """Guarda un diario ANTES del cambio que apunta. Con administrador, primero en HKLM (el que vale) y luego la copia.
    flush: lo que sobreviviría a un corte de luz (plan de energía, registro, red): se escribe al disco ya."""
    path = Path(path)
    if elevated():
        _state_set(path, json.dumps(value, ensure_ascii=False, allow_nan=False), flush)
    atomic_json(path, value)


def read_state(path: Path, default=None):
    """El diario de confianza, o default si no hay. Con administrador solo cuenta el de HKLM: un archivo en data/ sin
    su original es de otro programa (o de una versión sin esta protección) y se aparta sin obedecerlo."""
    path = Path(path)
    if elevated():
        data = _state_get(path)
        if data is None:
            if path.exists():
                set_aside_untrusted(path)
                raise Untrusted(f"{path.name}: no lo escribió el motor de ZDGE con administrador; apartado sin usarlo")
            return default
        return json.loads(data)
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8-sig"))


def state_exists(path: Path) -> bool:
    path = Path(path)
    if elevated():
        return _state_get(path) is not None
    return path.exists()


def drop_state(path: Path) -> None:
    path = Path(path)
    if elevated():
        _state_del(path)
    path.unlink(missing_ok=True)


def move_state(src: Path, dst: Path) -> None:
    """Renombra un diario (los respaldos que se apartan) conservando su original de HKLM."""
    src, dst = Path(src), Path(dst)
    if elevated() and (data := _state_get(src)) is not None:
        write_state(dst, json.loads(data))
        drop_state(src)
        return
    src.replace(dst)


def set_aside_untrusted(path: Path) -> None:
    import time
    with contextlib.suppress(OSError):
        Path(path).replace(Path(path).with_name(f"{Path(path).stem}.untrusted-{int(time.time())}.json"))


ENGINE_MUTEX = "ZDGE-engine"


def engine_lock():
    """Un solo motor a la vez (dos se deshacen el trabajo: el segundo «restauraría» la sesión viva del primero).
    Un mutex con nombre, no un puerto: ningún otro programa puede ocupar el sitio y dejar a ZDGE sin arrancar.
    Con administrador va en Global (crear ahí pide un privilegio que un programa sin elevar no tiene); sin él, en
    Local. Devuelve el handle (se suelta solo al salir) o None si ya hay un motor."""
    import ctypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = ctypes.c_void_p
    for scope in (("Global\\",) if elevated() else ()) + ("Local\\",):
        h = k32.CreateMutexW(None, False, scope + ENGINE_MUTEX)
        err = ctypes.get_last_error()
        if h and err == 183:  # ERROR_ALREADY_EXISTS
            k32.CloseHandle(ctypes.c_void_p(h))
            return None
        if h:
            if scope == "Global\\":  # y el de Local, para que un motor sin elevar no arranque a la vez
                h2 = k32.CreateMutexW(None, False, "Local\\" + ENGINE_MUTEX)
                if h2 and ctypes.get_last_error() == 183:
                    k32.CloseHandle(ctypes.c_void_p(h2))
                    k32.CloseHandle(ctypes.c_void_p(h))
                    return None
                return (h, h2)
            return (h,)
    return (None,)  # sin mutex (no debería pasar): mejor arrancar que quedarse sin motor


def engine_running() -> bool:
    """¿Hay un motor de ZDGE en marcha (con o sin administrador)? Abrir el mutex «sin permiso» también cuenta: existe."""
    import ctypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenMutexW.restype = ctypes.c_void_p
    for name in ("Global\\" + ENGINE_MUTEX, "Local\\" + ENGINE_MUTEX):
        h = k32.OpenMutexW(0x00100000, False, name)  # SYNCHRONIZE
        if h:
            k32.CloseHandle(ctypes.c_void_p(h))
            return True
        if ctypes.get_last_error() == 5:  # ERROR_ACCESS_DENIED: es del motor elevado
            return True
    return False


_LOGGED: dict = {}


@contextlib.contextmanager
def logged(where: str, every_s: float = 600):
    """Como contextlib.suppress(Exception) (lo que falle aquí no tumba la partida ni el motor), pero dejando una
    línea en el registro: qué falló y dónde. La misma clase de error en el mismo sitio, como mucho una vez cada
    10 min (un fallo que se repite cada 2 s no llena el disco)."""
    try:
        yield
    except Exception as e:  # noqa: BLE001 (justo lo que hace: registrar en vez de callar)
        import time
        import traceback
        key = (where, type(e).__name__)
        now = time.monotonic()
        if now - _LOGGED.get(key, -1e18) >= every_s:
            _LOGGED[key] = now
            tb = traceback.extract_tb(e.__traceback__)
            loc = f"{Path(tb[-1].filename).name}:{tb[-1].lineno}" if tb else "?"
            with contextlib.suppress(Exception):
                print(f"[!] {where}: {type(e).__name__}: {e} ({loc})", flush=True)


def redirected(folder: Path) -> bool:
    """¿La carpeta (o la de datos que la contiene) es un enlace o una unión de directorio? Con administrador, el motor
    no escribe en una carpeta de datos que otro programa haya redirigido a otra parte del disco."""
    import stat
    for f in (Path(folder), Path(folder).parent):
        try:
            st = f.lstat()
        except OSError:
            continue
        if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            return True
    return False


def forget_all_state() -> None:
    """Desinstalación: borra HKLM\\SOFTWARE\\ZDGE entera (solo con administrador)."""
    if not elevated():
        return
    import winreg
    for sub in (STATE_KEY, r"SOFTWARE\ZDGE"):
        with contextlib.suppress(OSError):
            winreg.DeleteKeyEx(winreg.HKEY_LOCAL_MACHINE, sub, winreg.KEY_WOW64_64KEY, 0)


def ensure_config() -> Path:
    """config.json del usuario; la primera vez se crea a partir de config.default.json (sin juegos ni extras)."""
    if not CONFIG.exists():
        CONFIG.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(DEFAULT_CONFIG, CONFIG)
    return CONFIG


def elevated() -> bool:
    """¿Este proceso tiene permisos de administrador? (sin importar native: paths es la base de todo)."""
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (OSError, AttributeError):
        return False


def tool_dirs() -> list[Path]:
    """Carpetas donde buscar PresentMon: la del programa primero (incluida en el instalador, protegida).
    Con administrador, solo esa: la carpeta de datos (%LOCALAPPDATA%\\ZDGE) la puede reescribir cualquier programa del
    usuario, y lo que el motor elevado ejecuta nunca puede salir de ahí (ensure_presentmon copia y verifica)."""
    dirs = [APP / "tools"]
    if HOME != APP and not elevated():
        dirs.append(HOME / "tools")
    return dirs


def legacy_tool_dir() -> Path | None:
    """La carpeta de herramientas de versiones anteriores (datos del usuario): solo para adoptar su PresentMon tras
    copiarlo a la carpeta protegida y verificar la copia."""
    return HOME / "tools" if HOME != APP else None
