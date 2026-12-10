"""Atribución de DPC e ISR por driver con ETW (lo que hace LatencyMon, sin instalar nada).

Las DPC y las ISR son el trabajo urgente de los drivers: mientras corren, ese núcleo no ejecuta el juego. Una DPC de
500 µs del driver de red o de la GPU en el núcleo del juego es un tirón aunque la CPU vaya al 20 %.
Se graba con el registrador del kernel de Windows (logman, NT Kernel Logger con dpc,isr) y se decodifica con
tracerpt, los dos de serie en Windows. Cada evento trae Routine (la dirección de la función del driver) e InitialTime
(cuándo empezó): la duración es la marca de tiempo del evento menos InitialTime, igual que en WPA. La dirección se
asigna al driver con la lista de módulos del kernel (native.kernel_modules). Requiere Administrador.
GPL-3.0-only."""
import bisect
import contextlib
import csv
import ctypes
import os
import subprocess
from pathlib import Path

import native

SESSION = "NT Kernel Logger"
NO_WINDOW = subprocess.CREATE_NO_WINDOW
KINDS = {"dpc": "dpc", "threaddpc": "dpc", "timerdpc": "dpc", "isr": "isr"}
MAX_US = 100_000  # más de 100 ms no es una DPC: es una marca de tiempo mal emparejada


def _run(*cmd: str, timeout: float = 60) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, timeout=timeout,
                          creationflags=NO_WINDOW | subprocess.IDLE_PRIORITY_CLASS)


def qpc_frequency() -> int:
    f = ctypes.c_int64()
    ctypes.windll.kernel32.QueryPerformanceFrequency(ctypes.byref(f))
    return f.value


class Capture:
    """Graba DPC e ISR a un .etl. start() devuelve False si no se puede (sin admin, o el registrador del kernel ya lo
    usa otra herramienta: entonces no se le quita)."""

    def __init__(self, etl: Path):
        self.etl, self.running = etl, False

    def start(self) -> bool:
        self.etl.parent.mkdir(parents=True, exist_ok=True)
        self.etl.unlink(missing_ok=True)
        r = _run("logman", "start", SESSION, "-p", "Windows Kernel Trace", "(dpc,isr)", "-o", str(self.etl),
                 "-ct", "perf", "-bs", "1024", "-nb", "16", "64", "-ets")
        self.running = r.returncode == 0
        return self.running

    def stop(self) -> None:
        if self.running:
            _run("logman", "stop", SESSION, "-ets")
            self.running = False


def to_csv(etl: Path) -> Path | None:
    out = etl.with_suffix(".csv")
    r = _run("tracerpt", str(etl), "-o", str(out), "-of", "CSV", "-y", timeout=300)
    return out if r.returncode == 0 and out.exists() else None


def _int(v: str) -> int | None:
    v = v.strip()
    try:
        return int(v, 16) if v.lower().startswith("0x") else int(v)
    except ValueError:
        return None


def parse(path: Path) -> list[tuple[str, int, int, int]]:
    """[(dpc|isr, routine, clock, initial)] del CSV de tracerpt. tracerpt escribe una sola cabecera; los campos de
    cada evento van a partir de la columna "User Data", en el orden de su clase MOF: DPC/ThreadDPC/TimerDPC
    (InitialTime, Routine) e ISR (InitialTime, Routine, ReturnValue, Vector, Reserved)."""
    out, clock_col, base = [], None, None
    with open(path, encoding="utf-8-sig", errors="replace", newline="") as f:
        for row in csv.reader(f, skipinitialspace=True):
            cells = [c.strip() for c in row]
            if "Clock-Time" in cells and "User Data" in cells:
                clock_col, base = cells.index("Clock-Time"), cells.index("User Data")
                continue
            if clock_col is None or len(cells) < base + 2 or cells[0].lower() != "perfinfo":
                continue
            kind = KINDS.get(cells[1].replace(" ", "").lower())
            if not kind:
                continue
            clock, initial, routine = _int(cells[clock_col]), _int(cells[base]), _int(cells[base + 1])
            if clock is not None and initial is not None and routine:
                out.append((kind, routine, clock, initial))
    return out


def attribute(events, modules: list[tuple[int, int, str]], freq: int, seconds: float,
              game_cpus: list[int] | None = None) -> list[dict]:
    """Por driver: nº de DPC/ISR, tiempo total, la más larga y el % de un núcleo que se comen. Ordenado por tiempo."""
    mods = sorted((b, s, n) for b, s, n in modules if b)
    bases = [m[0] for m in mods]
    acc: dict[str, dict] = {}
    for kind, routine, clock, initial in events:
        us = (clock - initial) * 1e6 / freq
        if not 0 <= us <= MAX_US:
            continue
        i = bisect.bisect_right(bases, routine) - 1
        name = mods[i][2] if i >= 0 and routine < mods[i][0] + mods[i][1] else "desconocido"
        a = acc.setdefault(name, {"driver": name, "dpc": 0, "isr": 0, "us": 0.0, "max_us": 0.0})
        a[kind] += 1
        a["us"] += us
        a["max_us"] = max(a["max_us"], us)
    rows = sorted(acc.values(), key=lambda a: -a["us"])
    for a in rows:
        a["pct"] = round(100 * a["us"] / 1e6 / max(seconds, 0.001), 3)
        a["per_s"] = round((a["dpc"] + a["isr"]) / max(seconds, 0.001))
        a["us"], a["max_us"] = round(a["us"]), round(a["max_us"])
    return rows


def measure(etl: Path, seconds: float, sleep=None) -> list[dict] | None:
    """Graba `seconds` y devuelve la atribución (None si no se pudo grabar). Borra el .etl y el .csv al acabar."""
    import time
    cap = Capture(etl)
    if not cap.start():
        return None
    try:
        (sleep or time.sleep)(seconds)
    finally:
        cap.stop()
    return analyze(etl, seconds)


def analyze(etl: Path, seconds: float) -> list[dict] | None:
    try:
        out = to_csv(etl)
        if not out:
            return None
        try:
            native.enable_privilege("SeDebugPrivilege")  # sin él, las bases de los drivers salen a 0
            return attribute(parse(out), native.kernel_modules(), qpc_frequency(), seconds)
        finally:
            out.unlink(missing_ok=True)
    finally:
        with contextlib.suppress(OSError):
            etl.unlink(missing_ok=True)
            Path(os.fspath(etl) + ".summary").unlink(missing_ok=True)


def render(rows: list[dict], top: int = 6) -> str:
    """Una línea para el informe de la partida (estilo LatencyMon: lo que más tiempo roba y la DPC más larga)."""
    if not rows:
        return ""
    worst = max(rows, key=lambda r: r["max_us"])
    parts = [f"{r['driver']} {r['pct']:.2f} % ({r['per_s']}/s, máx {r['max_us']} µs)" for r in rows[:top]]
    flag = "  <- puede causar tirones" if worst["max_us"] >= 500 else ""
    return ("DPC/ISR por driver (ETW): " + " · ".join(parts) +
            f"\n    la más larga: {worst['driver']} {worst['max_us']} µs{flag}")
