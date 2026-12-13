"""Partidas guardadas en otra carpeta de ZDGE: se juntan con las de esta.

ZDGE ha guardado sus datos en sitios distintos según cómo se ejecutaba: la carpeta del código o de la versión
portátil (data/ junto al programa), la carpeta de una instalación sin administrador (versiones anteriores a la
1.2.9) y %LOCALAPPDATA%\\ZDGE (instalado). Al pasar de una a otra, el historial se quedaba atrás y parecía perdido.

- Una copia que no está instalada apunta su carpeta de datos en %LOCALAPPDATA%\\ZDGE\\homes.json.
- El instalador, antes de vaciar una carpeta de programa que tenía datos dentro, los copia a
  %LOCALAPPDATA%\\ZDGE\\import\\<algo>.
- Al arrancar, el motor junta en su historial todo lo que encuentre ahí. Nunca borra nada de la carpeta de origen.

Juntar es idempotente: una partida ya presente (misma hora, juego y captura) no se duplica. imported.json recuerda
el tamaño del historial de cada origen para no repasarlo en cada arranque; si ese historial crece (se siguió
jugando con la otra copia), se vuelve a juntar.
"""
from __future__ import annotations

import contextlib
import json
import os
import shutil
from pathlib import Path

import paths

COPY_DIRS = ("reports", "timeline")  # capturas y detalle segundo a segundo que las partidas citan por nombre


def _local() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "ZDGE"


def _read(path: Path) -> dict:
    with contextlib.suppress(OSError, ValueError):
        v = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(v, dict):
            return v
    return {}


def _key(line: str):
    """Identidad de una partida. None si la línea no es una partida válida."""
    try:
        r = json.loads(line)
    except ValueError:
        return None
    if not isinstance(r, dict) or not r.get("ts") or not r.get("game"):
        return None
    return r["ts"], r["game"], r.get("csv") or ""


def merge_sessions(src: Path, dst: Path) -> int:
    """Añade a dst las partidas de src que no tenga, en orden de fecha. Devuelve cuántas añadió."""
    try:
        theirs = src.read_text(encoding="utf-8").splitlines()
    except OSError:
        return 0
    mine = dst.read_text(encoding="utf-8").splitlines() if dst.exists() else []
    seen = {k for k in map(_key, mine) if k}
    new = []
    for line in theirs:
        k = _key(line)
        if k and k not in seen:
            seen.add(k)
            new.append(line.strip())
    if not new:
        return 0
    rows = [ln.strip() for ln in mine if ln.strip()] + new
    rows.sort(key=lambda ln: (_key(ln) or ("",))[0])  # «AAAA-MM-DD HH:MM» se ordena como texto; las malas, primero
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        shutil.copyfile(dst, dst.with_name(dst.name + ".before-import"))  # por si acaso: el historial de antes
    tmp = dst.with_name(dst.name + ".tmp")
    tmp.write_text("\n".join(rows) + "\n", encoding="utf-8")
    os.replace(tmp, dst)
    return len(new)


def import_data(src: Path, dst: Path) -> int:
    """Junta una carpeta data/ de otra copia de ZDGE con la de esta. Devuelve las partidas añadidas."""
    added = merge_sessions(src / "sessions.jsonl", dst / "sessions.jsonl")
    for name in COPY_DIRS:
        folder = src / name
        if not folder.is_dir():
            continue
        for f in folder.iterdir():
            target = dst / name / f.name
            if f.is_file() and not target.exists():
                with contextlib.suppress(OSError):
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(f, target)
    return added


def remember_home() -> None:
    """Desde el código fuente o la versión portátil: apunta dónde guarda esta copia sus partidas, para que la versión
    instalada las encuentre."""
    if os.environ.get("ZDGE_HOME") or paths.HOME == _local():
        return
    book = _local() / "homes.json"
    homes = _read(book)
    here = str(paths.DATA)
    if here in homes.get("homes", []):
        return
    homes["homes"] = [*homes.get("homes", []), here]
    with contextlib.suppress(OSError, ValueError):
        paths.atomic_json(book, homes)


def sources(data: Path) -> list[Path]:
    """Carpetas data/ de otras copias de ZDGE que pueden tener partidas."""
    local = _local()
    out = [Path(h) for h in _read(local / "homes.json").get("homes", []) if isinstance(h, str)]
    with contextlib.suppress(OSError):
        for d in sorted((local / "import").iterdir()):
            if d.is_dir():
                out.append(d / "data" if (d / "data").is_dir() else d)
    if paths.APP != paths.HOME:
        out.append(paths.APP / "data")  # una instalación antigua que guardaba dentro del programa
    try:
        me = data.resolve()
    except OSError:
        me = data
    seen, res = set(), []
    for p in out:
        with contextlib.suppress(OSError):
            r = p.resolve()
            if r != me and r not in seen and (r / "sessions.jsonl").is_file():
                seen.add(r)
                res.append(r)
    return res


def run(data: Path) -> int:
    """Al arrancar: junta las partidas de otras copias de ZDGE. Devuelve cuántas añadió en total."""
    if os.environ.get("ZDGE_HOME") or data != paths.DATA:
        return 0  # tests y carpetas forzadas: nunca mezclar con las partidas reales del usuario
    if paths.HOME != _local():
        remember_home()
        return 0  # solo la versión instalada recoge; la del código fuente no se llena de partidas ajenas
    book = data / "imported.json"
    done = _read(book)
    total = 0
    for src in sources(data):
        try:
            size = (src / "sessions.jsonl").stat().st_size
        except OSError:
            continue
        if done.get(str(src)) == size:
            continue
        try:
            total += import_data(src, data)
        except OSError:
            continue
        done[str(src)] = size
    if done:
        with contextlib.suppress(OSError, ValueError):
            paths.atomic_json(book, done)
    return total
