"""Benchmark con rigor estadístico + procedencia de cada sesión + detección/atribución de regresiones.

La pregunta "¿por qué bajé de 300 a 150?" no tiene respuesta sin datos de ANTES. Cada sesión de juego deja
un registro con sus métricas y el estado del sistema (versión del juego, driver, build de Windows, servicios,
drivers, autoarranque, resolución del timer). Cuando el rendimiento cae, `history` dice QUÉ cambió entre
la última sesión buena y la mala.
"""
import contextlib
import hashlib
import json
import math
import os
import random
import re
import statistics
import subprocess
import time
import urllib.request
import winreg
from pathlib import Path

import audit
import frames
import matchlog
import native

FT_COLUMNS = ("MsBetweenPresents", "msBetweenPresents")  # PresentMon 2.x / 1.x
GPU_CLASS = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"


# ---------- PresentMon ----------

PM_API = "https://api.github.com/repos/GameTechDev/PresentMon/releases/latest"


def _signer(path: Path) -> tuple[str, str]:
    """(estado Authenticode, firmante) vía Get-AuthenticodeSignature. La ruta va en una variable de entorno y nunca
    dentro del texto del comando: un nombre de archivo con comillas no puede inyectar órdenes (el motor corre con
    administrador)."""
    ps = ("$s=Get-AuthenticodeSignature -LiteralPath $env:ZDGE_SIG_PATH; "
          "\"$($s.Status)|$($s.SignerCertificate.Subject)\"")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True,
                             text=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=60,
                             env={**os.environ, "ZDGE_SIG_PATH": str(path)}).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        out = ""
    status, _, subject = out.partition("|")
    return status, subject


INTEL_SIGNER = "O=Intel Corporation"
PM_NAME = re.compile(r"PresentMon-\d+(?:\.\d+){1,3}-x64\.exe", re.I)  # solo nombres de versión: nada de comillas ni ;
_TRUST: dict[tuple[str, int, int], bool] = {}  # (ruta, tamaño, fecha) -> firma comprobada: PowerShell una vez, no cada partida


def _trusted(path: Path) -> bool:
    try:
        st = path.stat()
        key = (str(path).lower(), st.st_size, st.st_mtime_ns)
    except OSError:
        return False
    if key not in _TRUST:
        status, subject = _signer(path)
        _TRUST[key] = status == "Valid" and INTEL_SIGNER in subject
    return _TRUST[key]


def _versions(d: Path) -> list[Path]:
    """PresentMon-x.y.z-x64.exe de la carpeta, de la versión más nueva a la más vieja (por número, no por texto)."""
    try:
        found = [p for p in d.iterdir() if PM_NAME.fullmatch(p.name) and p.is_file()]
    except OSError:
        return []
    return sorted(found, key=lambda p: tuple(int(x) for x in re.findall(r"\d+", p.name)), reverse=True)


def find_presentmon(dirs: list[Path]) -> list[str]:
    """PresentMon listo para usar. El de la carpeta del programa (la primera) viene en el instalador y solo lo cambia
    un administrador; el de cualquier otra carpeta (solo sin administrador: paths.tool_dirs) se comprueba (firma de
    Intel) antes de usarlo."""
    for i, d in enumerate(dirs):
        for exe in _versions(d):
            if i == 0 or _trusted(exe):
                return [str(exe)]
    return []


def _adopt(src_dir: Path | None, tools: Path) -> Path | None:
    """PresentMon que bajó una versión anterior en la carpeta de datos: se COPIA a la carpeta protegida y se verifica la
    copia (que ya nadie sin administrador puede cambiar). Así no hay ventana entre comprobar y ejecutar."""
    if not src_dir or src_dir.resolve() == tools.resolve():
        return None
    for exe in _versions(src_dir):
        staging = tools / ".download"
        try:
            staging.mkdir(parents=True, exist_ok=True)
            tmp = staging / exe.name
            tmp.write_bytes(exe.read_bytes())
        except OSError:
            continue
        if _trusted(tmp):
            final = tools / exe.name
            tmp.replace(final)
            with contextlib.suppress(OSError):
                staging.rmdir()
            return final
        tmp.unlink(missing_ok=True)
    return None


def ensure_presentmon(dirs: list[Path] | Path, adopt: Path | None = None) -> Path:
    """Devuelve PresentMon; si no está, adopta el de una versión anterior (adopt, copiado y verificado) o descarga la
    última versión de consola (Intel). Verifica el SHA-256 que publica GitHub y la firma Authenticode de Intel antes de
    dejarlo en la última carpeta; si algo no cuadra, no lo instala."""
    dirs = [dirs] if isinstance(dirs, Path) else list(dirs)
    if have := find_presentmon(dirs):
        return Path(have[0])
    tools = dirs[-1]
    if got := _adopt(adopt, tools):
        return got
    req = urllib.request.Request(PM_API, headers={"Accept": "application/vnd.github+json", "User-Agent": "zdge"})
    with urllib.request.urlopen(req, timeout=30) as r:
        rel = json.load(r)
    asset = next((a for a in rel["assets"] if PM_NAME.fullmatch(a["name"])), None)
    if not asset:
        raise RuntimeError(f"la release {rel.get('tag_name')} no trae PresentMon-x.y.z-x64.exe")
    digest = asset.get("digest") or ""
    if not digest.startswith("sha256:"):
        raise RuntimeError("GitHub no publica el SHA-256 de esta descarga: no se instala")
    with urllib.request.urlopen(urllib.request.Request(asset["browser_download_url"], headers={"User-Agent": "zdge"}),
                                timeout=120) as r:
        data = r.read()
    if hashlib.sha256(data).hexdigest() != digest[7:]:
        raise RuntimeError("el SHA-256 descargado no coincide con el publicado por GitHub")
    staging = tools / ".download"
    staging.mkdir(parents=True, exist_ok=True)
    tmp = staging / asset["name"]
    tmp.write_bytes(data)
    if not _trusted(tmp):
        tmp.unlink()
        raise RuntimeError("firma de Intel no válida: descarga descartada")
    final = tools / asset["name"]
    tmp.replace(final)
    staging.rmdir()
    return final


# ---------- métricas ----------

def load_frametimes(path: Path) -> list[float]:
    """Frametimes (ms) de la swapchain con más frames (ignora overlays y ventanas secundarias)."""
    return load_frames(path)[0]


def load_frames(path: Path, info: dict | None = None) -> tuple[list[float], dict[str, int], dict[str, list[float]]]:
    """(frametimes, {PresentMode: frames}, {"cpu": MsCPUBusy, "gpu": MsGPUBusy}) de la swapchain con más frames.
    Las listas de ocupación solo traen los frames con ambos valores (PresentMon 2.x).
    info (opcional) recibe "runtime": la API de esa swapchain según PresentMon (DXGI, D3D9 u Other = OpenGL/Vulkan)."""
    runtimes: dict[str, dict[str, int]] = {}
    by_chain: dict[str, list[float]] = {}
    modes: dict[str, dict[str, int]] = {}
    busy: dict[str, dict[str, list[float]]] = {}
    with frames.reader(path, [*FT_COLUMNS, "ProcessID", "SwapChainAddress", "PresentMode", "MsCPUBusy",
                              "MsGPUBusy", "Runtime"]) as reader:  # .csv de PresentMon o la misma captura comprimida (.zcsv)
        col = next((c for c in FT_COLUMNS if c in (reader.fieldnames or [])), None)
        if not col:
            raise ValueError(f"{path}: no hay columna MsBetweenPresents (¿es un CSV de PresentMon?)")
        for row in reader:
            try:
                ft = float(row[col])
            except (TypeError, ValueError):  # "NA"
                continue
            if math.isfinite(ft) and ft > 0:
                key = f"{row.get('ProcessID')}/{row.get('SwapChainAddress')}"
                by_chain.setdefault(key, []).append(ft)
                m = modes.setdefault(key, {})
                mode = row.get("PresentMode") or "?"
                m[mode] = m.get(mode, 0) + 1
                if info is not None and (rt := row.get("Runtime")):
                    rr = runtimes.setdefault(key, {})
                    rr[rt] = rr.get(rt, 0) + 1
                try:
                    c, g = float(row["MsCPUBusy"]), float(row["MsGPUBusy"])
                except (KeyError, TypeError, ValueError):
                    continue
                if not all(math.isfinite(v) and v >= 0 for v in (c, g)):
                    continue
                b = busy.setdefault(key, {"cpu": [], "gpu": []})
                b["cpu"].append(c)
                b["gpu"].append(g)
    if not by_chain:
        return [], {}, {"cpu": [], "gpu": []}
    key = max(by_chain, key=lambda k: len(by_chain[k]))
    if info is not None and runtimes.get(key):
        info["runtime"] = max(runtimes[key], key=runtimes[key].get)
    return by_chain[key], modes[key], busy.get(key, {"cpu": [], "gpu": []})


def load_timeline(path: Path, offset_s: float = 0.0) -> list[tuple[float, float]]:
    """[(inicio del frame en segundos de time.perf_counter(), frametime ms)] de la swapchain principal.
    Con --qpc_time_ms / --qpc_time la hora es el reloj QPC, el mismo de perf_counter(); con la columna relativa
    (CPUStartTimeInMs) se suma `offset_s`, el perf_counter() de cuando arrancó PresentMon (desfase < 1 s)."""
    freq = None
    rows: dict[str, list[tuple[float, float]]] = {}
    with frames.reader(path, [*FT_COLUMNS, "ProcessID", "SwapChainAddress", "CPUStartQPC", "CPUStartTime",
                              "CPUStartTimeInMs", "CPUStartQPCTime", "CPUStartQPCTimeInMs"]) as reader:
        fields = reader.fieldnames or []
        col = next((c for c in FT_COLUMNS if c in fields), None)
        tcol = next((c for c in fields if c.startswith("CPUStart")), None)
        if not col or not tcol:
            return []
        if "QPC" in tcol and "Ms" not in tcol:  # ticks crudos
            import ctypes
            f_ = ctypes.c_int64()
            ctypes.windll.kernel32.QueryPerformanceFrequency(ctypes.byref(f_))
            freq = f_.value
        for row in reader:
            try:
                ft, t = float(row[col]), float(row[tcol])
            except (TypeError, ValueError, KeyError):
                continue
            if not math.isfinite(ft) or not math.isfinite(t) or ft <= 0:
                continue
            s = t / freq if freq else (t / 1000 if "QPC" in tcol else offset_s + t / 1000)
            rows.setdefault(f"{row.get('ProcessID')}/{row.get('SwapChainAddress')}", []).append((s, ft))
    return max(rows.values(), key=len) if rows else []


METRICS_VERSION = 6  # v6: no se descartan tirones por duración; sin log se conserva la sesión completa
#                     v5: partida/lobby según el log del juego (Unreal) cuando lo hay
PHASE_S = 300.0  # fases de 5 min desde el inicio de cada partida
MIN_MATCH_S = 30.0
MIN_COMMON_PHASES = 2  # para comparar dos sesiones hacen falta al menos 10 min de partida en las mismas fases
LOBBY_CAPS = (120.0,)
PAUSE_MS = 250.0  # un frame así no es un tirón de la partida: alt-tab, menú de pausa, pantalla de carga
STUTTER_LOCAL_MS = 5_000  # ventana de la mediana local: las fases (compra/ronda, lobby/partida) no se mezclan
STUTTER_MIN_MS = 5.0  # además de 2x la mediana: a 400 FPS (2.3 ms) un frame de 4.6 ms no es un tirón visible
MIN_VALID_S = 120.0  # menos de 2 min de partida no es una sesión comparable (carga, lobby, cierre)
FORTNITE_CAPS = (120.0, 30.0)  # FrontendFrameRateLimit del lobby y limitador en segundo plano
BACKGROUND_CAPS = (30.0,)  # limitador de juego minimizado (Fortnite, Valorant y muchos más)


def caps_for(game: str) -> tuple[float, ...]:
    return FORTNITE_CAPS if is_fortnite(game) else ()


def _chunks(ft: list[float], window_ms: float):
    win, acc = [], 0.0
    for x in ft:
        win.append(x)
        acc += x
        if acc >= window_ms:
            yield win
            win, acc = [], 0.0
    if win:
        yield win


def matches(ft: list[float], caps: tuple[float, ...] = FORTNITE_CAPS, lobby: tuple[float, ...] = LOBBY_CAPS,
            window_ms: float = 1_000, tol: float = 0.03, pause_ms: float = PAUSE_MS, guard: int = 2) -> list[list[float]]:
    """La partida, troceada en partidas sueltas. En todos los juegos quita las pausas (frames > 250 ms: alt-tab,
    menús, cargas; un solo frame de 92 s en L4D2 bajaba la media de 298 a 203 FPS y dejaba el 1 % low por encima de la
    media). Con `caps`, además quita los segundos fijados a un limitador (lobby de Fortnite a 120, juego minimizado a
    30) y `guard` segundos a cada lado: ahí está la transición (menú -> partida, alt-tab), que no es ni una cosa ni la
    otra. Cada paso por el lobby (`lobby`) cierra una partida; un alt-tab no.
    Ventanas de 1 s, no de 10: un alt-tab de 7 s dentro de una ventana de 10 s no la fijaba al cap y se colaba entero
    (Fortnite 7-dic: 1 % low 66 con la partida limpia en 124-186)."""
    ft = [x for x in ft if x <= pause_ms]
    if not caps:
        return [ft] if ft else []
    wins = list(_chunks(ft, window_ms))
    drop, split = set(), set()
    for i, win in enumerate(wins):
        fps = 1000 / statistics.median(win)
        hit = [c for c in caps if abs(fps - c) <= tol * c]
        if hit:
            drop.update(range(i - guard, i + guard + 1))
            if any(c in lobby for c in hit):
                split.add(i)
    out, cur = [], []
    for i, win in enumerate(wins):
        if i in split and cur:
            out.append(cur)
            cur = []
        if i not in drop:
            cur.extend(win)
    if cur:
        out.append(cur)
    return out


def session_start(csv_name: str) -> float | None:
    """Hora unix de inicio de la captura, del nombre frames-AAAAMMDD-HHMMSS (hora local)."""
    m = re.search(r"frames-(\d{8}-\d{6})", csv_name)
    if not m:
        return None
    try:
        return time.mktime(time.strptime(m.group(1), "%Y%m%d-%H%M%S"))
    except (ValueError, OverflowError):
        return None


def match_segments(game: str, exe_path: str, csv_name: str, ft: list[float]) -> list[tuple[float, float, str]] | None:
    """[(desde ms, hasta ms, estado)] contados desde el primer frame, del log del propio juego (ver matchlog).
    None si el juego no deja log o el log no tiene ninguna partida en ese rato."""
    t0 = session_start(csv_name)
    if t0 is None or not ft:
        return None
    t1 = t0 + sum(ft) / 1000 + 5
    with contextlib.suppress(OSError, ValueError):
        evs = matchlog.events(os.path.basename(game), exe_path, t0, t1)
        if evs:
            segs = matchlog.segments(evs, t0, t1)
            if any(st == matchlog.MATCH for *_, st, _ in segs):
                return [((a - t0) * 1000, (b - t0) * 1000, st) for a, b, st, _ in segs]
    return None


def by_segments(ft: list[float], segs: list[tuple[float, float, str]], guard_ms: float = 2_000,
                pause_ms: float | None = None) -> list[list[float]]:
    """Las partidas según el log: solo los frames dentro de un tramo de partida (sin los `guard_ms` de cada borde,
    que son la transición) y sin pausas. Una lista por partida."""
    wins = [(a + guard_ms, b - guard_ms) for a, b, st in segs if st == matchlog.MATCH and b - a > 2 * guard_ms]
    out: list[list[float]] = []
    cur: list[float] = []
    t, i = 0.0, 0
    for x in ft:
        while i < len(wins) and t >= wins[i][1]:
            i += 1
            if cur:
                out.append(cur)
                cur = []
        if i < len(wins) and wins[i][0] <= t and (pause_ms is None or x <= pause_ms):
            cur.append(x)
        t += x
    if cur:
        out.append(cur)
    return out


def gameplay(ft: list[float], caps: tuple[float, ...] = FORTNITE_CAPS, **kw) -> list[float]:
    """Solo la partida, todas seguidas (ver matches())."""
    return [x for m in matches(ft, caps, **kw) for x in m]


def phases(ms: list[list[float]], phase_s: float = PHASE_S, min_s: float = 60.0) -> list[float | None]:
    """FPS medios por fase de partida: minutos 0-5, 5-10, ... contados desde el inicio de CADA partida y sumando todas
    las partidas de la sesión. None si una fase tiene menos de `min_s` de juego. Así se compara lo mismo con lo mismo:
    en Fortnite el final cuesta un 50 % más de CPU por frame (4.5 ms frente a 2.9 ms) en todas las sesiones, y una
    sesión que llega más al final tiene peor media sin que el PC rinda menos."""
    acc: dict[int, list] = {}
    for m in ms:
        if sum(m) < MIN_MATCH_S * 1000:  # un hueco entre dos lobbies no es una partida
            continue
        t = 0.0
        for x in m:
            a = acc.setdefault(int(t // (phase_s * 1000)), [0, 0.0])
            a[0] += 1
            a[1] += x
            t += x
    n = max(acc) + 1 if acc else 0
    return [round(1000 * acc[b][0] / acc[b][1], 1) if b in acc and acc[b][1] >= min_s * 1000 else None
            for b in range(n)]


def pauses(ft: list[float], pause_ms: float = PAUSE_MS) -> dict:
    p = [x for x in ft if x > pause_ms]
    return {"pauses": len(p), "pause_s": round(sum(p) / 1000, 1)}


def stutters(ft: list[float], window_ms: float = STUTTER_LOCAL_MS, min_ms: float = STUTTER_MIN_MS) -> int:
    """Frames > 2x la mediana LOCAL (5 s) y > mediana + 5 ms. La mediana global no sirve: en Valorant mezcla la fase
    de compra (800 FPS) con la ronda (280 FPS) y contaba 963 "tirones"/min que eran solo la ronda (17 reales)."""
    n = 0
    for win in _chunks(ft, window_ms):
        med = statistics.median(win)
        th = max(2 * med, med + min_ms)
        n += sum(x > th for x in win)
    return n


def _pct(sorted_ft: list[float], q: float) -> float:
    return sorted_ft[min(len(sorted_ft) - 1, int(q * len(sorted_ft)))]


def _core(ft: list[float]) -> dict:
    s = sorted(ft)
    return {"avg_fps": round(1000 * len(ft) / sum(ft), 1), "p1_low": round(1000 / _pct(s, 0.99), 1),
            "p01_low": round(1000 / _pct(s, 0.999), 1)}


def metrics(ft: list[float]) -> dict:
    """avg FPS = frames/tiempo (no la media de FPS instantáneos, que sesga hacia arriba).
    1 %/0.1 % low = inverso del percentil 99/99.9, no media del peor 1 %.
    Se conservan los tirones; solo evidencia externa justifica excluir intervalos.
    `valid` indica duración suficiente, no validez de un experimento A/B."""
    if len(ft) < 100:
        raise ValueError("menos de 100 frames: captura demasiado corta")
    if any(not math.isfinite(x) or x <= 0 for x in ft):
        raise ValueError("frametimes deben ser finitos y positivos")
    secs = sum(ft) / 1000
    return {"frames": len(ft), "seconds": round(secs, 1), **_core(ft),
            "stutter_per_min": round(stutters(ft) / (secs / 60), 2),
            "ft_stdev_ms": round(statistics.pstdev(ft), 3),
            "ft_variance_ms2": statistics.pvariance(ft), "valid": secs >= MIN_VALID_S, "mv": METRICS_VERSION}


AWAY = "away"


def without_away(ft: list[float], segs: list[tuple[float, float, str]] | None,
                 away: list | None) -> list[tuple[float, float, str]] | None:
    """Los tramos de partida sin los ratos con el juego detrás ([desde ms, hasta ms], hasta None = hasta el final):
    by_segments ya quita 2 s en cada borde (la transición). Sin log, la partida es toda la captura."""
    spans = sorted((float(a), float(b) if b is not None else float("inf")) for a, b in (away or []) if b is None or b > a)
    if not spans:
        return segs
    total = sum(ft) + 1
    out: list[tuple[float, float, str]] = []
    for a, b, st in (segs or [(0.0, total, matchlog.MATCH)]):
        if st != matchlog.MATCH:
            out.append((a, b, st))
            continue
        cur = a
        for x, y in spans:
            if y <= cur or x >= b:
                continue
            if x > cur:
                out.append((cur, x, st))
            out.append((max(cur, x), min(b, y), AWAY))
            cur = min(b, y)
        if cur < b:
            out.append((cur, b, st))
    return out


def analyze(ft: list[float], game: str, segs: list[tuple[float, float, str]] | None = None,
            away: list | None = None) -> tuple[dict, dict]:
    """(selección, sesión entera). Solo un log permite excluir menús/cargas.

    Sin log se conserva todo y la segmentación queda sin verificar. Un frame
    largo o una meseta de FPS no demuestran que el jugador estuviera en un menú.
    away: los ratos con el juego en segundo plano (no cuentan: muchos juegos se limitan solos a 30 FPS ahí).
    """
    logged = bool(segs)
    whole = by_segments(ft, segs) if segs else [ft]  # las partidas tal cual (para contarlas: un Alt+Tab no es otra)
    segs = without_away(ft, segs, away)
    ms = by_segments(ft, segs) if segs else [ft]
    long = pauses(ft)
    m = metrics([x for g in ms for x in g]) | {
        "pauses": 0, "pause_s": 0.0,
        "long_frames": long["pauses"], "long_frames_s": long["pause_s"],
        "phases": phases(ms), "matches": sum(sum(g) >= MIN_MATCH_S * 1000 for g in whole),
        "split": "log" if logged else "unverified"}
    if logged:
        m["lobby_s"] = round(sum(b - a for a, b, st in segs if st not in (matchlog.MATCH, AWAY)) / 1000)
    if away_ms := sum(b - a for a, b, st in segs or [] if st == AWAY):
        m["away_s"] = round(away_ms / 1000)
    return m, metrics(ft)


def phase_delta(cur: list | None, ref: list | None) -> tuple[float, int] | None:
    """(cambio relativo mediano en las fases que ambas sesiones jugaron, nº de fases). None si no hay bastantes."""
    common = [(c, r) for c, r in zip(cur or [], ref or []) if c and r]
    if len(common) < MIN_COMMON_PHASES:
        return None
    return statistics.median(c / r for c, r in common) - 1, len(common)


def fmt_phases(ph: list | None) -> str:
    step = PHASE_S / 60
    return " · ".join(f"{step * i:.0f}-{step * (i + 1):.0f}m {v:.0f}" for i, v in enumerate(ph or []) if v)


def _block_resample(ft: list[float], block: int, rng: random.Random) -> list[float]:
    # Circular moving blocks preserve sample length and allow the tail to be sampled.
    n = len(ft)
    if not n or block <= 0:
        raise ValueError("captura vacía o bloque inválido")
    block = min(block, n)
    out = []
    while len(out) < n:
        start = rng.randrange(n)
        count = min(block, n - len(out))
        out.extend(ft[(start + i) % n] for i in range(count))
    return out


def _estimates(ft: list[float]) -> dict:
    s = sorted(ft)
    return {"p1_low": 1000 / _pct(s, 0.99), "p01_low": 1000 / _pct(s, 0.999),
            "ft_variance_ms2": statistics.pvariance(ft), "avg_fps": 1000 * len(ft) / sum(ft)}


def compare(a: list[float], b: list[float], iters: int = 400, block: int = 100, seed: int = 0) -> dict:
    """IC95 de estas DOS capturas; no sustituye repeticiones independientes.

    No certifica ausencia de regresión: un IC que cruza cero es inconcluso.
    Latencia de entrada requiere muestras separadas; no se infiere del frametime.
    """
    for ft in (a, b):
        if len(ft) < 100 or any(not math.isfinite(x) or x <= 0 for x in ft):
            raise ValueError("cada captura requiere al menos 100 frametimes finitos y positivos")
    if iters < 100 or block < 1:
        raise ValueError("se requieren al menos 100 iteraciones y un bloque positivo")
    rng = random.Random(seed)
    ea, eb = _estimates(a), _estimates(b)
    samples = {key: [] for key in ea}
    for _ in range(iters):
        ra, rb = _estimates(_block_resample(a, block, rng)), _estimates(_block_resample(b, block, rng))
        for key in samples:
            samples[key].append(rb[key] - ra[key])
    out = {}
    for key, values in samples.items():
        deltas = sorted(values)
        lo, hi = _pct(deltas, 0.025), _pct(deltas, 0.975)
        lower = key == "ft_variance_ms2"
        better, worse = (hi < 0, lo > 0) if lower else (lo > 0, hi < 0)
        verdict = "MEJORA" if better else "EMPEORA" if worse else "sin diferencia demostrable"
        out[key] = {"delta": eb[key] - ea[key], "ci95": (lo, hi), "verdict": verdict,
                    "lower_is_better": lower}
    return out


# ---------- procedencia ----------

def fortnite_version() -> str:
    log = Path(os.environ.get("LOCALAPPDATA", "")) / "FortniteGame/Saved/Logs/FortniteGame.log"
    try:
        with open(log, encoding="utf-8", errors="replace") as f:
            for _, line in zip(range(3000), f):
                if m := re.search(r"Build: \+\+Fortnite\+Release-([\w.\-]+)", line):
                    return m.group(1)
    except OSError:
        pass
    return "?"


def l4d2_version(exe: str) -> str:
    try:
        inf = (Path(exe).parent / "left4dead2/steam.inf").read_text(encoding="utf-8", errors="replace")
    except OSError:
        inf = ""
    m = re.search(r"^PatchVersion=([\w.]+)", inf, re.M)
    return f"L4D2 {m.group(1) if m else '?'}"


def is_fortnite(name: str) -> bool:
    return name.lower().startswith("fortnite")


def game_version(name: str, exe: str) -> str:
    if is_fortnite(name):
        return fortnite_version()
    if name.lower() == "left4dead2.exe":
        return l4d2_version(exe)
    return "Minecraft" if name.lower() in ("java.exe", "javaw.exe") else name.removesuffix(".exe")


def gpu_drivers() -> list[str]:
    out = []
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, GPU_CLASS) as root:
        for i in range(winreg.QueryInfoKey(root)[0]):
            try:
                with winreg.OpenKey(root, winreg.EnumKey(root, i)) as k:
                    out.append(f"{winreg.QueryValueEx(k, 'DriverDesc')[0]} {winreg.QueryValueEx(k, 'DriverVersion')[0]}")
            except OSError:
                pass
    return sorted(set(out))


def os_build() -> str:
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as k:
        return f"{winreg.QueryValueEx(k, 'CurrentBuild')[0]}.{winreg.QueryValueEx(k, 'UBR')[0]}"


def provenance(game: str) -> dict:
    svcs = audit.read_services()
    return {"game": game, "gpu_driver": gpu_drivers(), "os": os_build(),
            "timer_ms": native.timer_resolution_ms()[2],
            "auto_services": sorted(n for n, s in svcs.items() if s["start"] <= 2 and audit.is_third_party(s["path"])
                                    and not s["type"] & 0x3),
            "drivers": sorted(n for n, s in svcs.items() if s["type"] & 0x3 and s["start"] <= 2),
            "run": sorted(audit.read_run())}


def prov_diff(a: dict, b: dict) -> list[str]:
    out = []
    for k in b:
        va, vb = a.get(k), b[k]
        if va == vb:
            continue
        if isinstance(vb, list) and isinstance(va, list):
            out += [f"{k}: + {x}" for x in sorted(set(vb) - set(va))] + [f"{k}: - {x}" for x in sorted(set(va) - set(vb))]
        else:
            out.append(f"{k}: {va} -> {vb}")
    return out


# ---------- historial ----------

def record(path: Path, entry: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def update_session(path: Path, entry: dict) -> bool:
    """Reescribe la última línea de esa partida (misma hora, juego y captura) con los datos que llegaron después."""
    lines = path.read_text(encoding="utf-8").splitlines()
    key = (entry.get("ts"), entry.get("game"), entry.get("csv"))
    for i in range(len(lines) - 1, -1, -1):
        try:
            r = json.loads(lines[i])
        except ValueError:
            continue
        if (r.get("ts"), r.get("game"), r.get("csv")) == key:
            lines[i] = json.dumps(entry, ensure_ascii=False)
            tmp = path.with_suffix(path.suffix + ".tmp")
            tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
            os.replace(tmp, path)
            return True
    return False


def history(path: Path, drop: float = 0.10) -> str:
    """Tabla de sesiones; donde los FPS caen > `drop` respecto a la mejor sesión previa del mismo juego EN LAS MISMAS
    FASES de partida (mediana de las fases que ambas jugaron), lista los cambios de procedencia entre ambas:
    candidatos a causa de la regresión. Comparar medias totales daba falsas regresiones: una sesión corta, casi todo
    inicio de partida, salía 15 % "mejor" que una larga con el mismo rendimiento fase a fase."""
    if not path.exists():
        return "Sin sesiones todavía: juega con `zdge watch` y PresentMon en tools/."
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    L = ["fecha             juego        min   avgFPS  1%low  0.1%low  stutter/min  pausas  throttle  ruido-P%"]
    bests: dict[str, dict] = {}  # la mejor sesión de CADA juego: L4D2 y Fortnite no son comparables
    prior: dict[str, list] = {}  # sesiones válidas con fases, por juego
    old = 0
    for r in rows:
        key = r.get("game", "").lower()
        best = bests.get(key)
        m, prov = r.get("metrics") or {}, r.get("provenance", {})
        name = prov.get("game") or r.get("game", "?").removesuffix(".exe")
        note = ""
        if m and m.get("mv", 1) < METRICS_VERSION:
            old += 1
            note = f"  (métricas v{m.get('mv', 1)}: antiguas)"
        elif m and not m.get("valid", True):
            note = f"  (no comparable: < {MIN_VALID_S / 60:.0f} min de partida)"
        L.append(f"{r['ts']:17} {name[:12]:12} {r.get('minutes', 0):5.1f} "
                 f"{m.get('avg_fps', '-'):>7} {m.get('p1_low', '-'):>6} {m.get('p01_low', '-'):>8} "
                 f"{m.get('stutter_per_min', '-'):>12} {m.get('pauses', '-'):>7} {r.get('perf_limit_min', '-'):>9}"
                 f" {r.get('noise_pct', '-'):>9}{note}")
        if not m or note:  # una sesión de carga o medida con v1 no puede ser la referencia ni una "regresión"
            continue
        if "phases" in m:  # misma fase contra misma fase: la media total depende de cuánto duró cada partida
            if ph := m.get("phases"):
                L.append(f"   fases (FPS): {fmt_phases(ph)}")
            cmp = [(d, r2) for r2 in prior.get(key, []) if (d := phase_delta(m.get("phases"), r2["metrics"].get("phases")))]
            if cmp:
                (delta, n), ref = min(cmp, key=lambda c: c[0][0])  # contra la que mejor rindió en esas mismas fases
                if delta < -drop:
                    L.append(f"   ^ REGRESIÓN {delta:+.0%} en las mismas fases que {ref['ts']} ({n} fases de "
                             f"{PHASE_S / 60:.0f} min). Qué cambió:")
                    if not prov or not ref.get("provenance"):
                        L.append("       (una de las dos sesiones no tiene datos del sistema: recuperada del CSV)")
                    else:
                        L += [f"       {d}" for d in prov_diff(ref["provenance"], prov)] or [
                            "       (nada en el sistema: mira temperatura, parche del juego o mapa)"]
                else:
                    L.append(f"   = {delta:+.0%} en las mismas fases que la mejor previa ({ref['ts']}, {n} fases): "
                             f"{'sin regresión' if delta < drop else 'MEJORA'}")
            elif prior.get(key):
                L.append("   (sin sesión previa con al menos "
                         f"{MIN_COMMON_PHASES * PHASE_S / 60:.0f} min en las mismas fases: no se compara)")
            prior.setdefault(key, []).append(r)
            continue
        if best and m["avg_fps"] < best["metrics"]["avg_fps"] * (1 - drop):  # sesiones sin fases (registros viejos)
            L.append(f"   ^ REGRESIÓN {m['avg_fps']} vs {best['metrics']['avg_fps']} ({best['ts']}). Qué cambió:")
            L += [f"       {d}" for d in prov_diff(best.get("provenance", {}), prov)] or ["       (nada en el sistema: "
                                                                                       "mira escena/partida o temperatura)"]
        if not best or m["avg_fps"] > best["metrics"]["avg_fps"]:
            bests[key] = r
    if old:
        L.append(f"\n{old} sesiones con métricas antiguas no se comparan: recalcúlalas con `zdge history --rebuild`.")
    return "\n".join(L)


def csv_app(path: Path) -> str:
    with frames.reader(path, ["Application"]) as r:
        return next(iter(r), {}).get("Application") or "?"


def rebuild(path: Path, reports: Path) -> str:
    """Recalcula las métricas de cada sesión desde su CSV de PresentMon con la definición actual, y añade las capturas
    que no llegaron al historial (p. ej. ZDGE cerrado a la fuerza). Guarda una copia del historial anterior en .bak."""
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()] if path.exists() else []
    known = {r.get("csv") for r in rows}
    for f in sorted([*reports.glob("frames-*.csv"), *reports.glob("frames-*" + frames.EXT)]):
        if time.time() - f.stat().st_mtime < 120:  # PresentMon sigue escribiendo: es la partida en curso
            continue
        name = f.with_suffix(".csv").name  # el historial guarda el nombre .csv aunque la captura esté comprimida
        if name not in known and (m := re.fullmatch(r"frames-(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)\d\d\.csv", name)):
            rows.append({"ts": f"{m[1]}-{m[2]}-{m[3]} {m[4]}:{m[5]}", "game": csv_app(f), "csv": name,
                         "note": "recuperada del CSV (sin procedencia)", "provenance": {}})
    L = []
    import games
    paths = {g["exe"].lower(): g["path"] for g in games.installed()}  # para encontrar el log de cada juego
    for r in rows:
        f = frames.resolve(reports / (r.get("csv") or ""))
        if not r.get("csv") or not f.exists():
            L.append(f"  {r['ts']} {r.get('game', '?')}: sin CSV, se deja igual")
            continue
        ft = load_frametimes(f)
        segs = match_segments(r["game"], paths.get(os.path.basename(r["game"]).lower(), ""), f.name, ft)
        try:
            r["metrics"], total = analyze(ft, r["game"], segs)
        except ValueError as e:
            r["metrics"] = None
            L.append(f"  {r['ts']} {r['game']}: {e}")
            continue
        r.setdefault("minutes", round(total["seconds"] / 60, 1))
        m = r["metrics"]
        L.append(f"  {r['ts']} {r['game'][:30]:30} avg {m['avg_fps']:>6} · 1 % low {m['p1_low']:>6} · "
                 f"stutter {m['stutter_per_min']:>6}/min · pausas {m['pauses']} ({m['pause_s']} s)"
                 f"{'' if m['valid'] else ' · NO comparable'}"
                 f"\n      {m['matches']} partida(s) · fases: {fmt_phases(m['phases']) or '-'}")
    if path.exists():  # una partida pudo terminar mientras se recalculaba: no perder su línea
        seen = {(r["ts"], r.get("csv")) for r in rows}
        rows += [r for r in (json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip())
                 if (r["ts"], r.get("csv")) not in seen]
    by_csv: dict = {}  # una captura = una sesión; la registrada por ZDGE gana a la recuperada del CSV
    for r in rows:
        k = r.get("csv") or id(r)
        if k not in by_csv or "note" in by_csv[k]:
            by_csv[k] = r
    rows = sorted(by_csv.values(), key=lambda r: r["ts"])
    if path.exists():
        path.replace(path.with_suffix(".jsonl.bak"))
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    return "\n".join(L)


def now() -> str:
    return time.strftime("%Y-%m-%d %H:%M")


# ---------------------------------------------------------------- ajuste fino de la resolución del temporizador
def sleep_error(samples: int = 40) -> tuple[float, float]:
    """(error medio, desviación) de Sleep(1) en ms con la resolución actual de este proceso. Un juego que limita los
    FPS con Sleep(1) llega tarde a cada frame exactamente ese error."""
    import native
    errs = []
    for _ in range(samples):
        t0 = time.perf_counter_ns()
        native.sleep_1ms()
        errs.append((time.perf_counter_ns() - t0) / 1e6 - 1.0)
    errs.sort()
    errs = errs[: max(1, len(errs) * 9 // 10)]  # sin el 10 % peor: una interrupción suelta no decide el ganador
    mean = sum(abs(e) for e in errs) / len(errs)
    return mean, statistics.pstdev(errs)


def timer_sweep(lo: float | None = None, hi: float = 1.0, step: float = 0.002, samples: int = 50,
                passes: int = 2, progress=None) -> list[dict]:
    """Prueba resoluciones de `lo` (la mejor que admite el PC, normalmente 0,5 ms) a `hi` y mide el error de Sleep(1)
    con cada una (la idea de MeasureSleep). 0,500 ms no siempre es la mejor: en muchos PCs 0,502-0,508 duerme más
    exacto. Devuelve [{ms, real, error, jitter}] y deja la resolución como estaba."""
    import native
    lo = lo if lo is not None else native.timer_resolution_ms()[1]
    rows, n = [], int(round((hi - lo) / step)) + 1
    try:
        for k in range(passes):  # varias pasadas intercaladas: el ruido del sistema no cae siempre en el mismo valor
            for i in range(n):
                want = round(lo + i * step, 4)
                real = native.set_timer_resolution(want)
                if abs(real - want) > 0.005:
                    continue  # otro proceso movió el reloj justo ahora: esta medida no es de `want`
                err, jit = sleep_error(samples)
                rows.append({"ms": want, "real": round(real, 4), "error": round(err, 4), "jitter": round(jit, 4)})
                if progress:
                    progress(k * n + i + 1, passes * n)
    finally:
        native.set_timer_resolution(None)
    return rows


def timer_table(rows: list[dict]) -> list[dict]:
    """Agrupa por la resolución que da de verdad el kernel (pedir 0,500 o 0,502 suele acabar en lo mismo):
    [{ms (la menor petición que la da), real, error, jitter, n}], ordenado por real."""
    groups: dict[float, list[dict]] = {}
    for r in rows:
        groups.setdefault(r["real"], []).append(r)
    out = []
    for real, g in sorted(groups.items()):
        out.append({"ms": min(r["ms"] for r in g), "real": real, "n": len(g),
                    "error": round(statistics.median(r["error"] for r in g), 4),
                    "jitter": round(statistics.median(r["jitter"] for r in g), 4)})
    return out


def best_timer(rows: list[dict]) -> dict:
    """La de menor error (mediana de sus medidas); entre casi iguales (±0,01 ms), la más alta: despierta menos a la
    CPU y gasta menos batería."""
    table = timer_table(rows)
    base = table[0]  # la más fina que admite el PC (0,5 ms casi siempre): lo que pediría cualquier juego
    top = min(r["error"] for r in table)
    best = max((r for r in table if r["error"] <= top + 0.01), key=lambda r: r["real"])
    # sin una mejora clara sobre la base, la diferencia es ruido del sistema y no se recomienda nada raro
    if base["error"] - best["error"] < max(0.02, 0.25 * base["error"]):
        return base | {"clear": False}
    return best | {"clear": True}
