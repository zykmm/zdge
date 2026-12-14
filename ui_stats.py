"""Estadísticas y línea de tiempo de las partidas. Parte de ui_server (que lo reexporta): lo compartido se usa como srv.X. GPL-3.0-only."""
import bench
import contextlib
import frames
import json
import matchlog
import os
import paths
import psutil
import re
import time
from pathlib import Path

class _Srv:
    """ui_server, al usarlo (no al importar): así no hay ciclo de importación y los parches de las pruebas a ui_server.X se ven."""

    def __getattr__(self, name):
        import ui_server
        return getattr(ui_server, name)


srv = _Srv()


TIMELINES = paths.DATA / "timeline"  # = ui_server.DATA


COMMON_CAPS = (30, 60, 72, 75, 90, 100, 120, 144, 165, 170, 180, 200, 237, 240, 280, 300, 360)


def _gone(exe: str, svc: str | None) -> bool:
    """¿Ya no está en el PC? (p. ej. lo desinstalaste después de esa partida)."""
    if svc:
        try:
            psutil.win_service_get(svc)
            return False
        except psutil.Error:
            return True
    path = (srv._read_json(srv.APP_PATHS) or {}).get(exe.lower(), "")
    return bool(path) and not Path(path).exists()


def _hogs_by_csv() -> dict[str, list[dict]]:
    """Lo que más CPU gastó en segundo plano en cada partida (del informe de la sesión, que cita su CSV de frames).
    Solo lo que pasó del 20 % de un núcleo: por debajo no explica una caída de FPS."""
    out: dict[str, list[dict]] = {}
    for rep in srv.REPORTS.glob("session-*.txt") if srv.REPORTS.is_dir() else []:
        with contextlib.suppress(OSError):
            text = rep.read_text(encoding="utf-8", errors="ignore")
            csv_name = re.search(r"(frames-\d{8}-\d{6}\.csv)", text)
            if not csv_name:
                continue
            lines = text.splitlines()
            game = lines[0].split("·")[1].strip().lower() if "·" in lines[0] else ""
            hogs = []
            for line in lines[1:]:
                if "KERNEL" in line or line.startswith("FRAMES"):
                    break
                if (m := srv._TELEMETRY.match(line)) and float(m.group(1)) >= 20:
                    exe, svc = m.group(2).strip(), m.group(3)
                    if exe.lower() in srv.NOT_HOGS or exe.lower() == game:
                        continue
                    hogs.append({"name": srv._app_meta(exe, "")["title"], "exe": exe, "service": svc,
                                 "pct": round(float(m.group(1))),
                                 "paused_now": bool(svc) and svc in srv.gamemode_reactive(), "gone": srv._gone(exe, svc)})
            out[csv_name.group(1)] = hogs
    return out


def gamemode_reactive() -> set[str]:
    with paths.logged("ui_server.gamemode_reactive"):
        import gamemode
        return set(gamemode.REACTIVE)
    return set()


def zdge_stats(_a=None):
    """Todas las partidas medidas, en orden, con lo justo para los gráficos de la pantalla Estadísticas.
    build/driver/hogs sirven para explicar por qué una partida fue peor que las anteriores."""
    out = []
    path = srv.DATA / "sessions.jsonl"
    if not path.exists():
        return out
    hogs, limits = srv._hogs_by_csv(), {}
    for line in path.read_text(encoding="utf-8").splitlines():
        with contextlib.suppress(ValueError, KeyError, TypeError):
            r = json.loads(line)
            m = r.get("metrics") or {}
            if not m.get("avg_fps"):
                continue
            neck = (m.get("pacing") or {}).get("bottleneck") or {}
            prov = r.get("provenance") or {}
            out.append({
                "t": time.mktime(time.strptime(r["ts"], "%Y-%m-%d %H:%M")),
                "game": srv._pretty(r["game"]), "exe": r["game"], "minutes": round(r.get("minutes", 0), 1),
                "avg": round(m["avg_fps"]), "p1": round(m.get("p1_low") or 0), "p01": round(m.get("p01_low") or 0),
                "stutter": round(m.get("stutter_per_min") or 0, 1),
                "cpu_pct": round(100 - neck["gpu_bound_pct"]) if neck.get("gpu_bound_pct") is not None else None,
                "cpu_fps": round(neck["cpu_ceiling"]) if neck.get("cpu_ceiling") else None,
                "cap": (m.get("pacing") or {}).get("cap"),
                "culprits": [c["name"] for c in m.get("culprits") or []],
                # qué parte de los tirones coincidió con el primero (Inicio: «7z.exe causó el 94 % de los tirones»)
                "culprit_share": round((m.get("culprits") or [{}])[0].get("share") or 0),
                "culprit_shares": [round(c.get("share") or 0) for c in m.get("culprits") or []],
                "csv": r.get("csv"), "build": prov.get("game"), "driver": (prov.get("gpu_driver") or [None])[0],
                "hogs": hogs.get(r.get("csv") or "", []),
                "limit_now": limits.setdefault(r["game"], srv._game_limit_now(r["game"])),
                "ab": r.get("ab") if r.get("ab") in ("on", "off") else None,  # modo comparación
            })
    return out


def _detect_cap(per_second: list[int]) -> int | None:
    """Límite de FPS puesto en el juego o el driver: la partida se queda clavada en un valor típico (144, 240...).
    Sin límite, los FPS suben y bajan con la escena; con límite, el techo es una raya. Se ignoran menús y cargas."""
    play = sorted(f for f in per_second if f >= 40)
    if len(play) < 30:
        return None
    top = play[int(len(play) * 0.9)]
    near = sum(1 for f in play if abs(f - top) <= max(2, top * 0.03)) / len(play)
    cap = min(srv.COMMON_CAPS, key=lambda c: abs(c - top))
    return cap if near >= 0.5 and abs(cap - top) <= max(2, cap * 0.03) else None


def _game_limit_now(exe: str) -> int | None:
    """El límite de FPS que tiene puesto ahora el juego en su configuración (0 = sin límite), si se sabe leer."""
    if "fortnite" not in exe.lower():
        return None
    ini = Path(os.environ.get("LOCALAPPDATA", "")) / "FortniteGame/Saved/Config/WindowsClient/GameUserSettings.ini"
    with contextlib.suppress(OSError, ValueError):
        if m := re.search(r"^FrameRateLimit=([\d.]+)", ini.read_text(encoding="utf-8", errors="ignore"), re.M):
            return round(float(m.group(1)))
    return None


def _phases(exe: str, csv_name: str, fps_s: list[int]) -> tuple[list[str], str, int]:
    """Estado de cada segundo (partida, lobby/menús, carga, segundo plano) y de dónde sale: "log" si el propio juego
    lo apunta (Unreal: Fortnite, Valorant...), "estimate" si se deduce de los FPS."""
    n = len(fps_s)
    ph, source = None, "estimate"
    start = bench.session_start(csv_name)
    if start:
        path = srv._installed_paths().get(exe.lower(), "") or (srv._read_json(srv.APP_PATHS) or {}).get(exe.lower(), "")
        with contextlib.suppress(OSError, ValueError):
            if evs := matchlog.events(exe, path, start, start + n + 5):
                segs = matchlog.segments(evs, start, start + n + 5)
                if any(st == matchlog.MATCH for *_, st, _ in segs):
                    ph = [matchlog.state_at(segs, start + i + 0.5) or matchlog.LOADING for i in range(n)]
                    source = "log"
    if ph is None:
        ph = matchlog.estimate(fps_s)
    runs, cur = 0, 0
    for p in ph + [None]:  # partidas: tramos de partida de al menos 30 s (antes de marcar los ratos minimizados,
        if p == matchlog.MATCH:  # que no parten una partida en dos)
            cur += 1
        else:
            runs += cur >= 30
            cur = 0
    i = 0
    while i < n:  # el limitador de segundo plano (juego minimizado): 30 FPS clavados 5 s o más en plena partida.
        j = i     # En el lobby no: Fortnite baja a 30 si no tocas nada (ahorro de energía) y sigue siendo lobby.
        while j < n and 28 <= fps_s[j] <= 31 and ph[j] in (matchlog.MATCH, matchlog.BACKGROUND):
            j += 1
        if j - i >= 5:
            ph[i:j] = [matchlog.BACKGROUND] * (j - i)
        i = max(j, i + 1)
    return ph, source, runs


def zdge_timeline(a):
    """La partida segundo a segundo (del CSV de PresentMon): FPS de cada tramo y su segundo más lento, para ver las
    subidas y bajadas que una media por partida esconde. Se calcula una vez y se guarda en data/timeline/."""
    src = frames.resolve(srv.REPORTS / Path(str(a.get("csv") or "")).name)  # .csv o ya comprimida (.zcsv)
    if not src.name.startswith("frames-") or not src.exists():
        return {"points": [], "seconds": 0}
    cache = srv.TIMELINES / (src.with_suffix("").name + ".json")
    growing = src.suffix == ".csv" and time.time() - src.stat().st_mtime < 120  # la partida en curso
    if (old := srv._read_json(cache)) and old.get("v") == 5 and not growing:
        return old
    per: dict[str, dict[int, list]] = {}  # app -> segundo -> [frames, ms]
    clock: dict[str, float] = {}  # el tiempo sale de sumar los frames: la columna de tiempo cambia de unidad según
    first: dict[str, float] = {}  # con la marca de tiempo de cada frame (QPC en ms) el reloj es exacto aunque haya
    with frames.reader(src, ["Application", "MsBetweenPresents", "CPUStartQPCTimeInMs"]) as rows:  # huecos largos
        for row in rows:
            app = row.get("Application")
            try:
                ft = float(row["MsBetweenPresents"])
            except (KeyError, TypeError, ValueError):
                continue
            if not 0 < ft < 60_000:
                continue
            try:
                q = float(row["CPUStartQPCTimeInMs"])
                t = clock[app] = q - first.setdefault(app, q)
            except (KeyError, TypeError, ValueError):  # PresentMon 1.x: se suman los frames
                t = clock[app] = clock.get(app, 0.0) + ft
            sec = per.setdefault(app, {}).setdefault(int(t / 1000), [0, 0.0])
            sec[0] += 1
            sec[1] += ft
    if not per:
        return {"points": [], "seconds": 0}
    # el juego: la app que más frames presenta
    game_app, secs = max(per.items(), key=lambda kv: sum(v[0] for v in kv[1].values()))
    t0, t1 = min(secs), max(secs)
    n = t1 - t0 + 1
    fps_s = [secs[s][0] if s in secs else 0 for s in range(t0, t1 + 1)]
    ph, source, n_matches = srv._phases(str(game_app or ""), src.name, fps_s)
    step = max(1, -(-n // 360))  # como mucho ~360 puntos: se ve el detalle sin emborronar
    points = []
    for start in range(0, n, step):
        win = [(fps_s[i], ph[i]) for i in range(start, min(n, start + step)) if fps_s[i] > 0]
        if win:
            fps = [f for f, _ in win]
            states = [p for _, p in win]
            points.append({"s": start, "fps": round(sum(fps) / len(fps)), "low": min(fps),
                           "ph": max(set(states), key=states.count)})
    play = [f for f, p in zip(fps_s, ph) if p == matchlog.MATCH and f > 0]
    out = {"v": 5, "seconds": n, "step": step, "points": points, "source": source, "matches": n_matches,
           "phases": {k: ph.count(k) for k in (matchlog.MATCH, matchlog.MENU, matchlog.LOADING, matchlog.BACKGROUND)},
           "match_fps": round(sum(play) / len(play)) if play else None,
           "cap": srv._detect_cap(play if len(play) >= 30 else [v[0] for v in secs.values()])}
    with contextlib.suppress(OSError):
        srv.TIMELINES.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(out), encoding="utf-8")
    return out
