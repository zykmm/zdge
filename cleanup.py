"""Limpieza de archivos que Windows puede recrear: temporales, volcados, caché de miniaturas.

Solo rutas que el sistema regenera. No toca juegos, controladores, el registro de servicios ni nada
que ZDGE haya cambiado en una partida: eso se restaura solo al cerrar el juego.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

# (id, etiqueta, carpeta o patrón). Nada bajo Program Files ni Windows\System32.
LOCATIONS = [
    ("user_temp", "Temporales de tu usuario", lambda: Path(os.environ.get("TEMP") or Path.home() / "AppData/Local/Temp")),
    ("windows_temp", "Temporales de Windows", lambda: Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Temp"),
    ("minidumps", "Volcados de error (minidump)", lambda: Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Minidump"),
    ("crashdumps", "Volcados de aplicaciones", lambda: Path(os.environ.get("LOCALAPPDATA", "")) / "CrashDumps"),
    ("thumbnails", "Caché de miniaturas", lambda: Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/Windows/Explorer"),
    ("prefetch_report", "Informes de Prefetch", lambda: Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Prefetch"),
    ("werr", "Informes de errores de Windows", lambda: Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/Windows/WER"),
]

SKIP_NAMES = {"zdge.log", "zdge", "session_state.json", "status.json", "service.json"}
SKIP_SUFFIX = {".log", ".json", ".db", ".lock"}  # datos vivíos de ZDGE u otros: solo basura suelta


def _size_of(root: Path, max_age_s: float | None) -> tuple[int, int]:
    """(bytes, archivos) de lo que se puede borrar. Omite lo que está en uso y lo más reciente si hay edad mínima."""
    import time

    total = files = 0
    if not root.is_dir():
        return 0, 0
    now = time.time()
    for dirpath, dirnames, filenames in os.walk(root):
        # no bajar a perfiles de otros usuarios ni a node_modules de nadie
        dirnames[:] = [d for d in dirnames if d.lower() not in {"node_modules", ".git", "packages"}]
        for name in filenames:
            if name.lower() in SKIP_NAMES:
                continue
            p = Path(dirpath) / name
            try:
                st = p.stat()
            except OSError:
                continue
            if max_age_s is not None and now - st.st_mtime < max_age_s:
                continue
            total += st.st_size
            files += 1
    return total, files


def find(min_age_hours: float = 0) -> list[dict]:
    """Qué se puede limpiar ahora. min_age_hours evita borrar algo que acabas de descargar."""
    max_age_s = min_age_hours * 3600 if min_age_hours else None
    out = []
    for key, label, loc in LOCATIONS:
        root = loc()
        if not str(root) or str(root) == ".":
            continue
        size, n = _size_of(root, max_age_s)
        if n:
            out.append({"id": key, "title": label, "path": str(root), "bytes": size, "files": n})
    return out


def apply(items: list[dict], min_age_hours: float = 0) -> dict:
    """Borra lo listado. Devuelve {id: (bytes, archivos, errores)}. No usa la papelera: son temporales."""
    max_age_s = min_age_hours * 3600 if min_age_hours else None
    import time

    now = time.time()
    out: dict[str, dict] = {}
    by_id = {k: loc for k, _lab, loc in LOCATIONS}
    for it in items:
        loc = by_id.get(it["id"])
        if not loc:
            out[it["id"]] = {"bytes": 0, "files": 0, "errors": 1}
            continue
        root = loc()
        freed = n = 0
        errors = 0
        if root.is_dir():
            for dirpath, dirnames, filenames in os.walk(root, topdown=False):
                dirnames[:] = [d for d in dirnames if d.lower() not in {"node_modules", ".git", "packages"}]
                for name in filenames:
                    if name.lower() in SKIP_NAMES:
                        continue
                    p = Path(dirpath) / name
                    try:
                        st = p.stat()
                        if max_age_s is not None and now - st.st_mtime < max_age_s:
                            continue
                        p.unlink()
                        freed += st.st_size
                        n += 1
                    except OSError:
                        errors += 1
                with __import__("contextlib").suppress(OSError):
                    Path(dirpath).rmdir()
        out[it["id"]] = {"bytes": freed, "files": n, "errors": errors}
    return out


def fmt_size(n: int) -> str:
    if n >= 2**30:
        return f"{n / 2**30:.1f} GB".replace(".", ",")
    if n >= 2**20:
        return f"{n / 2**20:.0f} MB"
    return f"{max(n // 2**10, 1)} KB"