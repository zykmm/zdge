"""Limpieza de archivos que Windows y las apps recrean solos: temporales, volcados de error, caché de miniaturas.

Reglas que no se saltan:
  · Solo carpetas de esta lista, todas regenerables. Nada de Program Files, System32, juegos, Prefetch (acelera el
    arranque de tus apps: borrarlo las hace más lentas la próxima vez) ni los datos de ZDGE.
  · Solo archivos con más de MIN_AGE_HOURS horas: nada que una app esté usando o que acabes de descargar.
  · Nunca se borra la carpeta raíz (Temp, Minidump...), solo su contenido; las subcarpetas solo si quedan vacías.
  · No se siguen enlaces ni uniones de directorio: no se puede salir de la carpeta elegida.
"""
from __future__ import annotations

import contextlib
import os
import stat
import time
from pathlib import Path

import paths

MIN_AGE_HOURS = 24


def _env_dir(var: str, *rest: str) -> Path | None:
    base = os.environ.get(var)
    if not base or not os.path.isabs(base):
        return None
    return Path(base, *rest)


# (id, español, inglés, carpeta)
LOCATIONS = [
    ("user_temp", "Temporales de tu usuario", "Your temporary files", lambda: _env_dir("TEMP")),
    ("windows_temp", "Temporales de Windows", "Windows temporary files", lambda: _env_dir("SystemRoot", "Temp")),
    ("minidumps", "Volcados de error del sistema", "System crash dumps", lambda: _env_dir("SystemRoot", "Minidump")),
    ("crashdumps", "Volcados de apps", "App crash dumps", lambda: _env_dir("LOCALAPPDATA", "CrashDumps")),
    ("thumbnails", "Caché de miniaturas", "Thumbnail cache", lambda: _env_dir("LOCALAPPDATA", "Microsoft", "Windows",
                                                                           "Explorer")),
    ("wer", "Informes de errores de Windows", "Windows error reports", lambda: _env_dir("LOCALAPPDATA", "Microsoft",
                                                                                     "Windows", "WER")),
]
THUMB_PREFIXES = ("thumbcache_", "iconcache_")  # en Explorer solo las cachés, no el resto de su estado
SKIP_DIRS = {"node_modules", ".git"}
SKIP_SUFFIX = {".log", ".lock", ".db-wal", ".db-shm"}  # registros y bases vivas de otras apps: se dejan


def _forbidden(root: Path) -> bool:
    """Carpetas que nunca se limpian aunque una variable de entorno apunte a ellas."""
    r = str(root.resolve()).lower().rstrip("\\")
    bad = [paths.APP, paths.HOME, Path.home()]
    for v in ("ProgramFiles", "ProgramFiles(x86)", "SystemRoot", "SystemDrive"):
        if os.environ.get(v):
            bad.append(Path(os.environ[v] + ("\\" if v == "SystemDrive" else "")))
    if len(r) <= 3:  # C:\ entero
        return True
    return any(r == str(b.resolve()).lower().rstrip("\\") for b in bad)


def _is_link(p: Path) -> bool:
    try:
        st = p.lstat()
    except OSError:
        return True
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _candidates(key: str, root: Path, min_age_s: float):
    """(ruta, tamaño) de cada archivo borrable bajo root, sin seguir enlaces."""
    now = time.time()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [d for d in dirnames if d.lower() not in SKIP_DIRS and not _is_link(Path(dirpath, d))]
        for name in filenames:
            low = name.lower()
            if key == "thumbnails" and not low.startswith(THUMB_PREFIXES):
                continue
            if any(low.endswith(s) for s in SKIP_SUFFIX):
                continue
            p = Path(dirpath, name)
            try:
                st = p.lstat()
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode) or now - st.st_mtime < min_age_s:
                continue
            yield p, st.st_size


def _roots():
    for key, es, en, loc in LOCATIONS:
        root = loc()
        if root and root.is_dir() and not _is_link(root) and not _forbidden(root):
            yield key, es, en, root


def find(min_age_hours: float = MIN_AGE_HOURS) -> list[dict]:
    """Qué se puede limpiar ahora, por categoría."""
    out = []
    for key, es, en, root in _roots():
        size = n = 0
        for _p, sz in _candidates(key, root, min_age_hours * 3600):
            size += sz
            n += 1
        if n:
            out.append({"id": key, "title": {"es": es, "en": en}, "path": str(root), "bytes": size, "files": n})
    return out


def apply(items: list[dict], min_age_hours: float = MIN_AGE_HOURS) -> dict:
    """Borra las categorías indicadas. Devuelve {id: {bytes, files, errors}}. Sin papelera: son temporales."""
    wanted = {i["id"] for i in items}
    out: dict[str, dict] = {i: {"bytes": 0, "files": 0, "errors": 0} for i in wanted}
    for key, _es, _en, root in _roots():
        if key not in wanted:
            continue
        r = out[key]
        for p, sz in list(_candidates(key, root, min_age_hours * 3600)):
            try:
                p.unlink()
                r["bytes"] += sz
                r["files"] += 1
            except OSError:
                r["errors"] += 1
        # subcarpetas que hayan quedado vacías, de dentro afuera; la raíz nunca
        for dirpath, _d, _f in sorted(os.walk(root, followlinks=False), key=lambda w: -len(w[0])):
            d = Path(dirpath)
            if d != root and not _is_link(d):
                with contextlib.suppress(OSError):
                    d.rmdir()
    return out


def fmt_size(n: int) -> str:
    if n >= 2**30:
        return f"{n / 2**30:.1f} GB".replace(".", ",")
    if n >= 2**20:
        return f"{n / 2**20:.0f} MB"
    return f"{max(n // 2**10, 1)} KB"
