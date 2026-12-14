"""Limpieza: lo que Windows y tus apps recrean solos, más la papelera y los instaladores viejos de Descargas.

Reglas que no se saltan:
  · Solo carpetas de esta lista. Nada de Program Files, System32, juegos ni los datos de ZDGE.
  · Nunca Prefetch ni las cachés de shaders (DirectX, NVIDIA, AMD, Steam): borrarlas hace que el próximo arranque y
    las primeras partidas den tirones mientras se vuelven a compilar. Para un booster sería ir hacia atrás.
  · Solo archivos con más de MIN_AGE_HOURS horas: nada que una app esté usando o que acabes de descargar.
  · Nunca se borra la carpeta raíz (Temp, Cache...), solo su contenido; las subcarpetas solo si quedan vacías.
  · No se siguen enlaces ni uniones de directorio: no se puede salir de la carpeta elegida.
  · Lo que no es regenerable (instaladores de Descargas) va a la papelera, no se borra, y viene sin marcar.
"""
from __future__ import annotations

import contextlib
import ctypes
import os
import stat
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes
from pathlib import Path

import paths

MIN_AGE_HOURS = 24
INSTALLER_AGE_DAYS = 30


def _env(var: str, *rest: str) -> Path | None:
    base = os.environ.get(var)
    if not base or not os.path.isabs(base):
        return None
    return Path(base, *rest)


def _glob(base: Path | None, *patterns: str) -> list[Path]:
    """Carpetas reales que encajan con los patrones dentro de base (perfiles de navegador, etc.)."""
    if not base or not base.is_dir():
        return []
    out = []
    for pat in patterns:
        with contextlib.suppress(OSError):
            out += [p for p in base.glob(pat) if p.is_dir()]
    return out


CHROMIUM_CACHES = ("*/Cache/Cache_Data", "*/Code Cache", "*/GPUCache", "*/Service Worker/CacheStorage")


def _chromium(*parts: str) -> list[Path]:
    return _glob(_env("LOCALAPPDATA", *parts), *CHROMIUM_CACHES)


def _electron(*parts: str) -> list[Path]:
    return _glob(_env("APPDATA", *parts), "Cache/Cache_Data", "Code Cache", "GPUCache")


# id: (grupo, español, inglés, carpetas, marcado por defecto)
# grupo: system | browsers | apps | dev | user
LOCATIONS = {
    "user_temp": ("system", "Temporales de tu usuario", "Your temporary files", lambda: [_env("TEMP")], True),
    "windows_temp": ("system", "Temporales de Windows", "Windows temporary files",
                     lambda: [_env("SystemRoot", "Temp")], True),
    "minidumps": ("system", "Volcados de error del sistema", "System crash dumps",
                  lambda: [_env("SystemRoot", "Minidump"), _env("SystemRoot", "LiveKernelReports")], True),
    "crashdumps": ("system", "Volcados de apps", "App crash dumps", lambda: [_env("LOCALAPPDATA", "CrashDumps")], True),
    "wer": ("system", "Informes de errores de Windows", "Windows error reports",
            lambda: [_env("LOCALAPPDATA", "Microsoft", "Windows", "WER"), _env("ProgramData", "Microsoft", "Windows", "WER")],
            True),
    "thumbnails": ("system", "Caché de miniaturas", "Thumbnail cache",
                   lambda: [_env("LOCALAPPDATA", "Microsoft", "Windows", "Explorer")], True),
    "update_cache": ("system", "Descargas ya instaladas de Windows Update", "Installed Windows Update downloads",
                     lambda: [_env("SystemRoot", "SoftwareDistribution", "Download")], True),
    "inet_cache": ("system", "Caché web de Windows", "Windows web cache",
                   lambda: [_env("LOCALAPPDATA", "Microsoft", "Windows", "INetCache")], True),
    "chrome": ("browsers", "Caché de Chrome", "Chrome cache", lambda: _chromium("Google", "Chrome", "User Data"), True),
    "edge": ("browsers", "Caché de Edge", "Edge cache", lambda: _chromium("Microsoft", "Edge", "User Data"), True),
    "brave": ("browsers", "Caché de Brave", "Brave cache",
              lambda: _chromium("BraveSoftware", "Brave-Browser", "User Data"), True),
    "opera": ("browsers", "Caché de Opera", "Opera cache",
              lambda: _glob(_env("LOCALAPPDATA", "Opera Software"), "*/Cache/Cache_Data", "*/Code Cache", "*/GPUCache"),
              True),
    "firefox": ("browsers", "Caché de Firefox", "Firefox cache",
                lambda: _glob(_env("LOCALAPPDATA", "Mozilla", "Firefox", "Profiles"), "*/cache2"), True),
    "discord": ("apps", "Caché de Discord", "Discord cache", lambda: _electron("discord"), True),
    "spotify": ("apps", "Caché de Spotify", "Spotify cache",
                lambda: [_env("LOCALAPPDATA", "Spotify", "Data"), _env("LOCALAPPDATA", "Spotify", "Browser", "Cache")], True),
    "teams": ("apps", "Caché de Teams", "Teams cache",
              lambda: _electron("Microsoft", "Teams") + _glob(_env("LOCALAPPDATA", "Packages"),
                                                              "MSTeams_*/LocalCache/Microsoft/MSTeams/EBWebView/*/Cache"),
              True),
    "steam_web": ("apps", "Caché web de Steam", "Steam web cache",
                  lambda: [_env("LOCALAPPDATA", "Steam", "htmlcache", "Cache"), _env("LOCALAPPDATA", "Steam", "htmlcache",
                                                                                     "Code Cache")], True),
    "epic_web": ("apps", "Caché web de Epic Games", "Epic Games web cache",
                 lambda: _glob(_env("LOCALAPPDATA", "EpicGamesLauncher", "Saved"), "webcache*"), True),
    "dev_caches": ("dev", "Cachés de herramientas de programación", "Developer tool caches",
                   lambda: [_env("LOCALAPPDATA", "pip", "cache"), _env("LOCALAPPDATA", "npm-cache"),
                            _env("APPDATA", "npm-cache"), _env("LOCALAPPDATA", "Yarn", "Cache")], True),
    "old_installers": ("user", "Instaladores viejos en Descargas", "Old installers in Downloads",
                       lambda: [Path.home() / "Downloads"], False),
}
SPECIAL = {"recycle_bin": ("user", "Papelera de reciclaje", "Recycle Bin", False)}

THUMB_PREFIXES = ("thumbcache_", "iconcache_")  # en Explorer solo las cachés, no el resto de su estado
INSTALLER_SUFFIX = (".exe", ".msi", ".msix", ".msixbundle", ".appx")
SKIP_DIRS = {"node_modules", ".git"}
SKIP_SUFFIX = {".log", ".lock", ".db-wal", ".db-shm"}  # registros y bases vivas de otras apps: se dejan


def _forbidden(root: Path) -> bool:
    """Carpetas que nunca se limpian aunque una variable de entorno apunte a ellas."""
    with contextlib.suppress(OSError):
        r = str(root.resolve()).lower().rstrip("\\")
        bad = [paths.APP, paths.HOME, Path.home()]
        for v in ("ProgramFiles", "ProgramFiles(x86)", "SystemRoot", "SystemDrive", "LOCALAPPDATA", "APPDATA"):
            if os.environ.get(v):
                bad.append(Path(os.environ[v] + ("\\" if v == "SystemDrive" else "")))
        if len(r) <= 3:  # C:\ entero
            return True
        return any(r == str(b.resolve()).lower().rstrip("\\") for b in bad)
    return True


def needs_admin(root: Path) -> bool:
    """Carpetas de Windows (SystemRoot y ProgramData): solo un administrador puede borrar dentro. Sin permisos,
    cada archivo falla con «acceso denegado», así que ni se intenta: se pide permiso una vez (ver zdge.py clean)."""
    r = str(root).lower()
    for v in ("SystemRoot", "ProgramData"):
        base = os.environ.get(v)
        if base and (r == base.lower().rstrip("\\") or r.startswith(base.lower().rstrip("\\") + "\\")):
            return True
    return False


def _is_link(p: Path) -> bool:
    try:
        st = p.lstat()
    except OSError:
        return True
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _candidates(key: str, root: Path, min_age_s: float):
    """(ruta, tamaño) de cada archivo borrable bajo root, sin seguir enlaces."""
    now = time.time()
    if key == "old_installers":  # solo el primer nivel de Descargas, solo instaladores, solo de hace más de un mes
        with contextlib.suppress(OSError):
            for p in root.iterdir():
                if p.suffix.lower() in INSTALLER_SUFFIX and not _is_link(p):
                    with contextlib.suppress(OSError):
                        st = p.stat()
                        if p.is_file() and now - st.st_mtime > INSTALLER_AGE_DAYS * 86400:
                            yield p, st.st_size
        return
    stack = [str(root)]
    while stack:
        files, subdirs = _scan_dir(key, stack.pop(), now, min_age_s)
        stack.extend(subdirs)
        yield from ((Path(f), sz) for f, sz in files)


def _scan_dir(key: str, d: str, now: float, min_age_s: float) -> tuple[list[tuple[str, int]], list[str]]:
    """Una carpeta, sin bajar: ([(archivo borrable, tamaño)], [subcarpetas a recorrer]). Con os.scandir, que en Windows
    ya trae tamaño, fecha y si es un enlace del propio listado: sin abrir cada archivo (antes, un lstat por archivo)."""
    files: list[tuple[str, int]] = []
    subdirs: list[str] = []
    try:
        it = os.scandir(d)
    except OSError:
        return files, subdirs
    with it:
        for e in it:
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                continue  # enlaces y uniones: nunca se siguen ni se borran
            low = e.name.lower()
            if stat.S_ISDIR(st.st_mode):
                if low not in SKIP_DIRS:
                    subdirs.append(e.path)
                continue
            if key == "thumbnails" and not low.startswith(THUMB_PREFIXES):
                continue
            if any(low.endswith(x) for x in SKIP_SUFFIX) or now - st.st_mtime < min_age_s:
                continue
            files.append((e.path, st.st_size))
    return files, subdirs


# ---------------------------------------------------------------- borrar sin salir nunca de la carpeta elegida
# Borrar por ruta tiene una carrera: entre listar y borrar, otro programa puede cambiar una subcarpeta por una unión de
# directorio y el borrado (con administrador en C:\Windows\Temp) acabaría en otra parte del disco. Así que cada archivo
# se abre sin seguir enlaces, se comprueba dónde está DE VERDAD (la ruta final del handle abierto) y se borra por su
# handle: lo que se borra es exactamente lo que se comprobó.
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.CreateFileW.restype = wintypes.HANDLE
_k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                             wintypes.DWORD, wintypes.HANDLE]
_k32.GetFinalPathNameByHandleW.restype = wintypes.DWORD
_k32.GetFinalPathNameByHandleW.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
_k32.SetFileInformationByHandle.restype = wintypes.BOOL
_k32.SetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_INVALID = wintypes.HANDLE(-1).value
_DELETE, _READ_ATTR, _SHARE_ALL, _OPEN_EXISTING = 0x00010000, 0x80, 0x7, 3
_NO_FOLLOW = 0x00200000 | 0x02000000  # FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS (también carpetas)


def _open(path: str, access: int) -> int | None:
    h = _k32.CreateFileW(path, access, _SHARE_ALL, None, _OPEN_EXISTING, _NO_FOLLOW, None)
    return None if not h or h == _INVALID else h


def _final(h: int) -> str:
    buf = ctypes.create_unicode_buffer(1024)
    n = _k32.GetFinalPathNameByHandleW(h, buf, 1024, 0)
    return buf.value.lower() if 0 < n < 1024 else ""


def real_root(root: Path) -> str:
    r"""Ruta final de la carpeta raíz (con \\?\ delante, como la devuelve Windows), o "" si no se puede abrir."""
    h = _open(str(root), _READ_ATTR)
    if h is None:
        return ""
    try:
        return _final(h)
    finally:
        _k32.CloseHandle(h)


def safe_remove(path: str, root_final: str) -> bool:
    """Borra un archivo (o una carpeta vacía) solo si su handle abierto está dentro de root_final."""
    if not root_final:
        return False
    h = _open(path, _DELETE | _READ_ATTR)
    if h is None:
        return False
    try:
        if not _final(h).startswith(root_final.rstrip("\\") + "\\"):
            return False  # lo abierto ya no está dentro de la carpeta elegida: no se toca
        flags = wintypes.DWORD(0x1 | 0x2 | 0x10)  # DELETE | POSIX_SEMANTICS | IGNORE_READONLY_ATTRIBUTE
        if _k32.SetFileInformationByHandle(h, 21, ctypes.byref(flags), 4):  # FileDispositionInfoEx (Win10 1809+)
            return True
        legacy = ctypes.c_ubyte(1)  # FILE_DISPOSITION_INFO.DeleteFile
        return bool(_k32.SetFileInformationByHandle(h, 4, ctypes.byref(legacy), 1))
    finally:
        _k32.CloseHandle(h)


def _delete_tree(key: str, root: Path, min_age_s: float, on_batch, threads: int = 12) -> None:
    """Borra lo borrable bajo root repartiendo por carpetas: cada tarea lista una carpeta, borra sus archivos y encola
    sus subcarpetas. Unas 2,5 veces más rápido que una tarea por archivo con un solo hilo recorriendo (medido con
    60.000 archivos). on_batch(borrados, bytes, errores, bytes_procesados) se llama cada pocos archivos."""
    now = time.time()
    base = real_root(root)
    if not base:
        return
    lock = threading.Lock()
    left = [1]
    finished = threading.Event()
    ex = ThreadPoolExecutor(max_workers=threads)

    def task(d: str) -> None:
        try:
            files, subdirs = _scan_dir(key, d, now, min_age_s)
            with lock:
                left[0] += len(subdirs)
            for sd in subdirs:
                ex.submit(task, sd)
            n = b = er = seen = 0
            for i, (f, sz) in enumerate(files, 1):
                if safe_remove(f, base):
                    n += 1
                    b += sz
                else:
                    er += 1
                seen += sz
                if i % 64 == 0:
                    on_batch(n, b, er, seen)
                    n = b = er = seen = 0
            if n or er or seen:
                on_batch(n, b, er, seen)
        finally:
            with lock:
                left[0] -= 1
                if left[0] == 0:
                    finished.set()

    ex.submit(task, str(root))
    finished.wait()
    ex.shutdown()


def _roots():
    """(id, grupo, es, en, por defecto, [carpetas]) de cada categoría con al menos una carpeta real."""
    seen: set[str] = set()
    for key, (group, es, en, loc, default) in LOCATIONS.items():
        roots = []
        for root in loc() or []:
            if not root or not root.is_dir() or _is_link(root) or _forbidden(root):
                continue
            k = str(root).lower()
            if k not in seen:
                seen.add(k)
                roots.append(root)
        if roots:
            yield key, group, es, en, default, roots


# ---------------------------------------------------------------- papelera (API de Windows)

class _SHQUERYRBINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("i64Size", ctypes.c_longlong), ("i64NumItems", ctypes.c_longlong)]


def _recycle_bin() -> tuple[int, int]:
    info = _SHQUERYRBINFO(cbSize=ctypes.sizeof(_SHQUERYRBINFO))
    with contextlib.suppress(OSError, AttributeError):
        if ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info)) == 0:
            return int(info.i64Size), int(info.i64NumItems)
    return 0, 0


def _empty_recycle_bin() -> bool:
    SHERB_NOCONFIRMATION, SHERB_NOPROGRESSUI, SHERB_NOSOUND = 1, 2, 4
    with contextlib.suppress(OSError, AttributeError):
        return ctypes.windll.shell32.SHEmptyRecycleBinW(None, None,
                                                         SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND) == 0
    return False


class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]


def to_recycle_bin(targets: list[Path]) -> bool:
    """Manda archivos o carpetas a la papelera, sin diálogos. Se pueden recuperar desde ahí."""
    if not targets:
        return True
    FO_DELETE, FOF_SILENT, FOF_NOCONFIRMATION, FOF_ALLOWUNDO, FOF_NOERRORUI = 3, 0x4, 0x10, 0x40, 0x400
    buf = "\0".join(str(t) for t in targets) + "\0\0"
    op = _SHFILEOPSTRUCTW(wFunc=FO_DELETE, pFrom=buf,
                          fFlags=FOF_SILENT | FOF_NOCONFIRMATION | FOF_ALLOWUNDO | FOF_NOERRORUI)
    with contextlib.suppress(OSError, AttributeError):
        return ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) == 0 and not op.fAnyOperationsAborted
    return False


# ---------------------------------------------------------------- API

def find(min_age_hours: float = MIN_AGE_HOURS, only: set[str] | None = None) -> list[dict]:
    """Qué se puede limpiar ahora, por categoría, de mayor a menor. `only`: medir solo esas categorías."""
    out = []
    for key, group, es, en, default, roots in _roots():
        if only is not None and key not in only:
            continue
        size = n = 0
        for root in roots:
            for _p, sz in _candidates(key, root, min_age_hours * 3600):
                size += sz
                n += 1
        if n:
            out.append({"id": key, "group": group, "title": {"es": es, "en": en}, "admin": any(map(needs_admin, roots)),
                        "path": str(roots[0]) + (f"  (+{len(roots) - 1})" if len(roots) > 1 else ""),
                        "bytes": size, "files": n, "default": default, "recycle": key == "old_installers"})
    size, n = _recycle_bin() if only is None or "recycle_bin" in only else (0, 0)
    if n:
        group, es, en, default = SPECIAL["recycle_bin"]
        out.append({"id": "recycle_bin", "group": group, "title": {"es": es, "en": en}, "path": "", "admin": False,
                    "bytes": size, "files": n, "default": default, "recycle": False})
    out.sort(key=lambda i: -i["bytes"])
    return out


def apply(items: list[dict], min_age_hours: float = MIN_AGE_HOURS, progress=None, admin: bool | None = None) -> dict:
    """Limpia las categorías indicadas. Devuelve {id: {bytes, files, errors}}.
    Regenerables: borrado directo en paralelo. Instaladores de Descargas: a la papelera. Papelera: se vacía.
    progress(bytes_hechos, bytes_totales, pct) se llama cuando el porcentaje avanza, para la barra de la interfaz; cuenta
    también lo que no se pudo borrar (en uso), para que la barra nunca se quede parada.
    admin: None = todas las carpetas; True = solo las que piden administrador; False = solo las demás."""
    wanted = {i["id"] for i in items}
    out: dict[str, dict] = {i: {"bytes": 0, "files": 0, "errors": 0} for i in wanted}
    total = sum(i.get("bytes", 0) for i in items) or 1
    lock = threading.Lock()
    done = 0
    last_pct = -1

    def report() -> None:
        nonlocal last_pct
        if not progress:
            return
        pct = min(100, int(done * 100 / total))
        if pct != last_pct:
            last_pct = pct
            progress(min(done, total), total, pct)

    report()  # 0 %
    for key, _g, _es, _en, _d, roots in _roots():
        if key not in wanted:
            continue
        r = out[key]
        for root in roots:
            if admin is not None and needs_admin(root) != admin:
                continue
            if key == "old_installers":
                found = list(_candidates(key, root, min_age_hours * 3600))
                if to_recycle_bin([p for p, _ in found]):
                    r["files"] += len(found)
                    b = sum(sz for _, sz in found)
                    r["bytes"] += b
                    with lock:
                        done += b
                        report()
                else:
                    r["errors"] += len(found)
                    with lock:
                        done += sum(sz for _, sz in found)
                        report()
                continue

            def batch(n, b, er, seen):  # noqa: B023  (r es de esta iteración; _delete_tree termina antes de la siguiente)
                nonlocal done
                with lock:
                    r["files"] += n
                    r["bytes"] += b
                    r["errors"] += er
                    done += seen  # también lo que no se pudo borrar (en uso), para que la barra nunca se pare
                    report()

            _delete_tree(key, root, min_age_hours * 3600, batch)
            # subcarpetas que hayan quedado vacías, de dentro afuera; la raíz nunca
            base = real_root(root)
            for dirpath, _d2, _f in sorted(os.walk(root, followlinks=False), key=lambda w: -len(w[0])):
                d = Path(dirpath)
                if d != root and not _is_link(d):
                    safe_remove(str(d), base)  # solo se borra si está vacía (y dentro de la raíz de verdad)
    if "recycle_bin" in wanted and admin is not True:
        size, n = _recycle_bin()
        if _empty_recycle_bin():
            out["recycle_bin"] = {"bytes": size, "files": n, "errors": 0}
            with lock:
                done += size
                report()
        else:
            out["recycle_bin"] = {"bytes": 0, "files": 0, "errors": n}
    if progress:
        progress(total, total, 100)
    return out


def fmt_size(n: int) -> str:
    if n >= 2**30:
        return f"{n / 2**30:.1f} GB".replace(".", ",")
    if n >= 2**20:
        return f"{n / 2**20:.0f} MB"
    return f"{max(n // 2**10, 1)} KB"
