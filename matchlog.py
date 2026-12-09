"""¿Partida, lobby o pantalla de carga? Lo dice el propio juego en su registro (log), con la hora exacta.

No se toca el juego ni su memoria: solo se lee el .log que el juego escribe en tu carpeta de usuario, igual que lo
abrirías con el Bloc de notas. Funciona con los juegos de Unreal Engine (Fortnite, Valorant, Palworld, Marvel Rivals,
The Finals...): todos apuntan cada cambio de mapa ("LoadMap") y el mapa del menú se llama Frontend, MainMenu, Lobby...

  Fortnite   %LOCALAPPDATA%\\FortniteGame\\Saved\\Logs\\FortniteGame.log   LoadMap: /Game/Maps/Frontend  -> lobby
                                                                         LoadMap: .../Athena/...      -> partida
  Valorant   %LOCALAPPDATA%\\VALORANT\\Saved\\Logs\\ShooterGame.log       [Map Name: MainMenuV2]      -> menú

Sin log (juegos de otros motores) se estima por los FPS: ver estimate().
"""
from __future__ import annotations

import calendar
import contextlib
import ntpath
import os
import re
import statistics
import time
from pathlib import Path

MATCH, MENU, LOADING, BACKGROUND = "m", "l", "c", "f"  # partida, lobby/menús, carga, segundo plano
MENU_MAP = re.compile(r"frontend|main_?menu|menu|lobby|^entry|title|startup|^init$|transition|^untitled|login|"
                      r"character_?select|hub_?menu", re.I)
_TS = re.compile(rb"^\[(\d{4})\.(\d\d)\.(\d\d)-(\d\d)\.(\d\d)\.(\d\d):(\d{3})\]")
_LOADMAP = re.compile(rb"LogLoad: LoadMap: (\S+)")
_LOADED = re.compile(rb"LogLoad: Took [\d.]+ seconds to LoadMap\(([^)]+)\)")
_VALO_MAP = re.compile(rb"LogMapLoadModel: Update: \[Map Name: ([^ |\]]+) \| Changed: TRUE\]")
_VALO_READY = re.compile(rb"\[Map Ready: TRUE \| Changed: TRUE\]")
_LEAVING = re.compile(rb"Match State Changed from \w+ to LeavingMap")
_KEYS = (b"LoadMap", b"LogMapLoadModel: Update", b"to LeavingMap")
KNOWN_DIRS = {  # .exe -> carpeta de %LOCALAPPDATA% cuando no se deduce de la ruta del juego
    "fortniteclient-win64-shipping.exe": "FortniteGame",
    "valorant-win64-shipping.exe": "VALORANT",
}


def map_name(url: str) -> str:
    """'15.228.26.32:9008/Game/Athena/Maps/Athena_Empty?Token=...' -> 'Athena_Empty'."""
    return url.split("?", 1)[0].rstrip("/").rsplit("/", 1)[-1].rsplit(".", 1)[-1]


def kind(map_: str) -> str:
    return MENU if MENU_MAP.search(map_) else MATCH


def log_dirs(exe_name: str, exe_path: str = "") -> list[Path]:
    """Dónde deja el juego su log. Unreal: ...\\<Proyecto>\\Binaries\\Win64\\<x>.exe -> %LOCALAPPDATA%\\<Proyecto>\\Saved\\
    Logs (o junto al juego, en <Proyecto>\\Saved\\Logs)."""
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    out = []
    if d := KNOWN_DIRS.get(exe_name.lower()):
        out.append(local / d / "Saved" / "Logs")
    parts = Path(exe_path).parts if exe_path else ()
    low = [p.lower() for p in parts]
    if "binaries" in low:
        i = low.index("binaries")
        if i >= 1:
            proj = parts[i - 1]
            out += [local / proj / "Saved" / "Logs", Path(*parts[:i]) / "Saved" / "Logs"]
    stem = ntpath.basename(exe_name).split("-Win64-")[0].split(".")[0]
    if stem:
        out.append(local / stem / "Saved" / "Logs")
    return [d for d in dict.fromkeys(out) if d.is_dir()]


def _ts(m: re.Match) -> float:
    y, mo, d, h, mi, s, ms = (int(x) for x in m.groups())
    return calendar.timegm((y, mo, d, h, mi, s)) + ms / 1000


def _tz_offset(path: Path, last_ts: float | None) -> float:
    """Unreal escribe la hora en UTC (por defecto) o en hora local (LogTimes=Local): se elige la que cuadra con la
    hora de modificación del archivo."""
    if last_ts is None:
        return 0.0
    with contextlib.suppress(OSError):
        mtime = path.stat().st_mtime
        local = -time.altzone if time.daylight and time.localtime(mtime).tm_isdst else -time.timezone
        return min((0.0, float(local)), key=lambda off: abs(mtime - (last_ts - off)))
    return 0.0


def _parse(path: Path) -> list[tuple[float, str, str]]:
    """[(hora unix, estado, mapa)] de un log. Solo mira las líneas con las palabras clave: un log de 30 MB, ~0.2 s."""
    raw: list[tuple[float, str, str]] = []
    last = None
    cur_map = ""
    with contextlib.suppress(OSError), open(path, "rb") as f:
        for line in f:
            m = _TS.match(line)
            if not m:
                continue
            t = None
            if any(k in line for k in _KEYS):
                t = _ts(m)
                if lm := _LOADMAP.search(line):
                    cur_map = map_name(lm.group(1).decode("utf-8", "replace"))
                    raw.append((t, LOADING, cur_map))
                elif ld := _LOADED.search(line):
                    cur_map = map_name(ld.group(1).decode("utf-8", "replace"))
                    raw.append((t, kind(cur_map), cur_map))
                elif vm := _VALO_MAP.search(line):
                    cur_map = vm.group(1).decode("utf-8", "replace")
                    raw.append((t, LOADING, cur_map))
                elif _LEAVING.search(line):
                    raw.append((t, LOADING, cur_map))
            if b"LogMapLoadModel" in line and _VALO_READY.search(line) and cur_map:
                raw.append((t or _ts(m), kind(cur_map), cur_map))
            last = m
    off = _tz_offset(path, _ts(last) if last else None)
    return [(t - off, st, mp) for t, st, mp in raw]


def events(exe_name: str, exe_path: str, t0: float, t1: float) -> list[tuple[float, str, str]] | None:
    """Cambios de estado entre t0 y t1 (hora unix), con el estado que había justo antes de t0 al principio.
    None si el juego no tiene log o no cubre ese rato."""
    evs: list[tuple[float, str, str]] = []
    for d in log_dirs(exe_name, exe_path):
        for f in d.glob("*.log"):
            with contextlib.suppress(OSError):
                if f.stat().st_mtime < t0 - 60:  # se cerró antes de esta sesión
                    continue
            evs += _parse(f)
    if not evs:
        return None
    evs.sort()
    before = [e for e in evs if e[0] <= t0]
    inside = [e for e in evs if t0 < e[0] <= t1]
    if not inside and not before:
        return None
    return ([(t0, before[-1][1], before[-1][2])] if before else []) + inside


def segments(evs: list[tuple[float, str, str]], t0: float, t1: float) -> list[tuple[float, float, str, str]]:
    """[(desde, hasta, estado, mapa)] seguidos de t0 a t1. Antes del primer evento: carga (el juego arrancando)."""
    out, cur, state, mp = [], t0, LOADING, ""
    for t, st, m in evs:
        t = max(t, t0)
        if t > cur:
            out.append((cur, t, state, mp))
        cur, state, mp = t, st, m
    if t1 > cur:
        out.append((cur, t1, state, mp))
    return out


def state_at(segs: list[tuple[float, float, str, str]], t: float) -> str | None:
    for a, b, st, _ in segs:
        if a <= t < b:
            return st
    return None


def current(exe_name: str, exe_path: str = "") -> dict | None:
    """Ahora mismo: {"state": "m"/"l"/"c", "map": ..., "since": hora unix}. Lee solo el final del log más reciente."""
    logs = [f for d in log_dirs(exe_name, exe_path) for f in d.glob("*.log")]
    if not logs:
        return None
    newest = max(logs, key=lambda f: f.stat().st_mtime)
    if time.time() - newest.stat().st_mtime > 6 * 3600:
        return None
    evs = _parse(newest)
    if not evs:
        return None
    t, st, mp = evs[-1]
    return {"state": st, "map": mp, "since": t}


def estimate(per_second: list[int]) -> list[str]:
    """Sin log: el estado de cada segundo por sus FPS. Los menús y las cargas van mucho más rápido que la partida
    (Valorant: menú a 900 FPS, partida a 300). Para que un segundo suelto no cuente, hacen falta 3 seguidos."""
    play = [f for f in per_second if f > 35]
    if not play:
        return [MATCH for _ in per_second]
    med = statistics.median(play)
    hi = max(2.2 * med, med + 200)
    raw = [MENU if f > hi else MATCH for f in per_second]  # el segundo plano (30 FPS) lo marca quien llama
    out = list(raw)
    i = 0
    while i < len(raw):  # tramos de menos de 3 s vuelven a partida
        j = i
        while j < len(raw) and raw[j] == raw[i]:
            j += 1
        if raw[i] != MATCH and j - i < 3:
            out[i:j] = [MATCH] * (j - i)
        i = j
    return out
