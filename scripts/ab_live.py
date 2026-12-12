"""A/B en partida real: ZDGE activado (ON) frente a desactivado (OFF), alternando en la MISMA partida.

    python -B scripts\\ab_live.py [juego.exe]  (PowerShell de Administrador, con el juego abierto)
    python -B scripts\\ab_live.py cs2.exe --passes 8   (por pasadas de un benchmark: ver más abajo)
    python -B scripts\\ab_live.py --restore  (solo si se cortó a la fuerza: devuelve todo a como estaba)

- Pide al motor instalado que suelte el juego (como "Parar para este juego"): desde ahí solo este script decide.
- Bloques de 60 s en orden ABBAABBA; los 10 primeros segundos de cada bloque no cuentan (se aplica/restaura todo).
- ON = la sesión completa de ZDGE de este repositorio (fondo apartado, congelados, servicios, energía), sin su
  propia captura de frames ni la de DPC. OFF = todo restaurado.
- Frames con frametrace (ETW a .etl y PresentMon sin conexión): nadie abre el juego.
- La unidad del experimento es el bloque, no el frame: IC 95 % de Welch sobre las medias de bloque.
Por pasadas (--passes N, orden ABBA...): para cada pasada se aplica la condición y suena un pitido; quien juega
lanza el benchmark, pulsa F9 (o la de --key) al empezar y otra vez al terminar. Cuentan solo los frames entre las
dos pulsaciones. La tecla se lee con GetAsyncKeyState (estado del teclado, sin tocar el juego).
Resultado en data\\reports\\ab-live.json. GPL-3.0-only."""
import json
import math
import os
import ctypes
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import audit  # noqa: E402
import bench  # noqa: E402
import frametrace  # noqa: E402
import gamemode  # noqa: E402
import native  # noqa: E402
import paths  # noqa: E402

STATE = ROOT / "data" / "ab"  # diario de la condición ON: aquí se restaura tras un cierre forzado
# el motor INSTALADO (el que corre siempre) guarda su estado en %LOCALAPPDATA%\ZDGE, no en esta carpeta
INSTALLED = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "ZDGE" / "data"
ORDER, BLOCK_S, SETTLE_S = "ABBAABBA", 60.0, 10.0  # A = ON, B = OFF


# Tecla de marca: F9 por defecto (todos los teclados la tienen y CS2 no la usa). --key F7, --key INSERT...
KEYS = {**{f"F{i}": 0x6F + i for i in range(1, 13)}, "INSERT": 0x2D, "HOME": 0x24, "END": 0x23,
        "PAGEUP": 0x21, "PAGEDOWN": 0x22, "SCROLL": 0x91, "PAUSE": 0x13}
KEY_NAME = (sys.argv[sys.argv.index("--key") + 1].upper() if "--key" in sys.argv[:-1] else "F9")
if KEY_NAME not in KEYS:
    sys.exit(f"Tecla desconocida: {KEY_NAME}. Opciones: {', '.join(KEYS)}")
MARK_KEYS = (KEYS[KEY_NAME],)


def _key_down() -> bool:
    return any(ctypes.windll.user32.GetAsyncKeyState(k) & 0x8000 for k in MARK_KEYS)


def wait_mark(poll: float = 0.05) -> float:
    """Espera una pulsación completa (bajar y soltar) de la tecla de marca; devuelve cuándo se pulsó."""
    while _key_down():  # una pulsación anterior aún mantenida no cuenta
        time.sleep(poll)
    while not _key_down():
        time.sleep(poll)
    t = time.perf_counter()
    while _key_down():
        time.sleep(poll)
    return t


def beep(n: int = 1) -> None:
    """Aviso por los altavoces (sonido del sistema). winsound.Beep usa el altavoz interno, que muchos PCs no
    tienen ("Failed to beep"). Un fallo del sonido nunca para la prueba."""
    import winsound
    for _ in range(n):
        try:
            winsound.MessageBeep(winsound.MB_OK)
        except RuntimeError:
            pass
        time.sleep(0.35)


def restore() -> None:
    if frametrace.stop_session() is not None:  # grabación ETW que quedó abierta
        print("Grabación ETW parada.")
    gamemode.restore_file(STATE / "session_state.json")
    gamemode.restore_power(STATE)
    if woke := audit.wake(STATE / "hibernated_services.json"):
        print("Servicios reanudados:", ", ".join(woke))


def block_stats(ft: list[float]) -> dict:
    s = sorted(ft)
    q = lambda p: s[min(len(s) - 1, int(p * len(s)))]  # noqa: E731
    return {"frames": len(ft), "avg_fps": 1000 * len(ft) / sum(ft), "p1_low": 1000 / q(0.99),
            "p01_low": 1000 / q(0.999), "ft_sd_ms": statistics.pstdev(ft)}


def welch(a: list[float], b: list[float]) -> tuple[float, float, float]:
    """Diferencia de medias (a - b) e IC 95 % de Welch. t crítico por tabla (gl pequeños)."""
    ma, mb = statistics.mean(a), statistics.mean(b)
    va, vb = statistics.variance(a) / len(a), statistics.variance(b) / len(b)
    se = math.sqrt(va + vb) or 1e-12
    df = (va + vb) ** 2 / ((va ** 2 / (len(a) - 1)) + (vb ** 2 / (len(b) - 1))) if va + vb else 99
    table = {1: 12.71, 2: 4.30, 3: 3.18, 4: 2.78, 5: 2.57, 6: 2.45, 7: 2.36, 8: 2.31, 10: 2.23, 15: 2.13, 30: 2.04}
    t = next((v for k, v in sorted(table.items()) if df <= k), 1.96)
    d = ma - mb
    return d, d - t * se, d + t * se


def main() -> None:
    if "--restore" in sys.argv:
        restore()
        return
    if not native.is_admin():
        sys.exit("Hace falta una PowerShell de Administrador.")
    if (STATE / "session_state.json").exists():
        sys.exit("Hay una prueba anterior sin restaurar: ejecuta primero con --restore.")
    pm = bench.find_presentmon(paths.tool_dirs())
    if not pm:
        sys.exit("No encuentro PresentMon en tools/.")
    status = INSTALLED / "status.json"
    try:
        gpid = json.loads(status.read_text(encoding="utf-8"))["pid"]
    except (OSError, ValueError, KeyError):
        gpid = 0
    named = [a.lower() for a in sys.argv[1:] if a.lower().endswith(".exe")]
    if named:  # ab_live.py deadlock.exe: por nombre, leído del sistema (sin abrir el juego)
        gpid = next((p.pid for p in native.procs().values() if p.name.lower() == named[0]), 0)
    if not gpid:
        print("Vuelve al juego (a pantalla completa): 10 s...")
        time.sleep(10)
        gpid = native.fullscreen_pid()
    if not gpid or native.procs().get(gpid) is None:
        sys.exit("No hay ningún juego a pantalla completa delante.")
    game = native.Ref(gpid)
    if game.name().lower() in ("powershell.exe", "pwsh.exe", "windowsterminal.exe", "conhost.exe", "explorer.exe"):
        sys.exit(f"Lo que hay delante es {game.name()}, no un juego.")
    print(f"Juego: {game.name()} (pid {gpid}). Mantente en una escena parecida todo el rato "
          f"(práctica/sandbox o la misma actividad): {len(ORDER)} bloques de {BLOCK_S:.0f} s, ~{len(ORDER) * 1.2:.0f} min."
          if "--passes" not in sys.argv else f"Juego: {game.name()} (pid {gpid}). Modo por pasadas.")
    if status.exists():  # el motor instalado suelta el juego y lo restaura todo
        (INSTALLED / "stop.flag").write_text("", encoding="utf-8")
        for _ in range(60):
            if not status.exists():
                break
            time.sleep(0.5)
        else:
            sys.exit("El motor instalado no soltó el juego en 30 s: no se sigue (dos motores a la vez se pisan).")
        print("El motor instalado soltó el juego (lo retomará la próxima vez que lo abras).")
    user_cfg = INSTALLED.parent / "config.json"  # los ajustes que usa el motor instalado
    cfg = json.loads(user_cfg.read_text(encoding="utf-8-sig")) if user_cfg.exists() \
        else json.loads((ROOT / "config.default.json").read_text(encoding="utf-8"))
    cfg["dpc_trace"] = False
    _, bg_cpus = gamemode.resolve_cpus(cfg)
    STATE.mkdir(parents=True, exist_ok=True)
    out = ROOT / "data" / "reports"
    out.mkdir(parents=True, exist_ok=True)
    etl, csv = out / "ab-live.etl", out / "ab-live.csv"
    cap = frametrace.Capture(etl)
    if not cap.start():
        sys.exit("No se pudo iniciar la captura ETW.")
    passes = int(sys.argv[sys.argv.index("--passes") + 1]) if "--passes" in sys.argv else 0
    order = ("ABBA" * 8)[:passes] if passes else ORDER
    blocks, session, counters = [], None, None
    try:
        for i, cond in enumerate(order):
            if not game.is_running():
                print("El juego se cerró: se analiza lo que hay.")
                break
            if cond == "A" and session is None:  # ABBA: dos ON seguidos siguen con la misma sesión
                session = gamemode.Session(game, cfg, bg_cpus, STATE)
                session._start_presentmon = lambda: None
                session.start()
            elif cond == "B" and session:
                session.stop()
                session = None
            label = "ON " if cond == "A" else "OFF"
            if passes:
                print(f"[{i + 1}/{len(order)}] ZDGE {label} listo (1 pitido). Lanza el benchmark y pulsa {KEY_NAME}"
                      " al empezar y otra vez al terminar.")
                beep(1)
                t0 = wait_mark()
                beep(2)  # marcado el inicio
                t1 = wait_mark()
                beep(3)  # marcado el final
                print(f"    pasada de {t1 - t0:.0f} s registrada")
                blocks.append({"cond": "on" if cond == "A" else "off", "t0": t0, "t1": t1})
                continue
            t0 = time.perf_counter()
            print(f"[{i + 1}/{len(order)}] ZDGE {label} · {BLOCK_S:.0f} s")
            time.sleep(BLOCK_S)
            blocks.append({"cond": "on" if cond == "A" else "off", "t0": t0 + SETTLE_S, "t1": t0 + BLOCK_S})
    finally:  # cada paso por separado: que un fallo en uno no deje sin hacer los demás
        try:
            if session:
                session.stop()
        finally:
            try:
                counters = cap.stop()  # primero: sus contadores (eventos perdidos) solo se leen al pararla
            finally:
                restore()
    print("Analizando frames (PresentMon sin conexión)...")
    if not frametrace.analyze(pm[-1], etl, gpid, csv):
        sys.exit(f"PresentMon no pudo leer {etl}")
    rows = bench.load_timeline(csv, 0.0)  # [(segundos QPC = perf_counter(), frametime ms)]
    for b in blocks:
        ft = [f for t, f in rows if b["t0"] <= t < b["t1"] and f > 0]
        b.update(block_stats(ft) if len(ft) > 100 else {"frames": len(ft)})
    good = [b for b in blocks if b["frames"] > 100]
    res = {"game": game.name(), "order": order, "mode": "passes" if passes else "blocks", "block_s": BLOCK_S, "settle_s": SETTLE_S, "etw": counters,
           "blocks": good, "compare": {}}
    for k, better in (("p1_low", "up"), ("p01_low", "up"), ("ft_sd_ms", "down"), ("avg_fps", "up")):
        on = [b[k] for b in good if b["cond"] == "on"]
        off = [b[k] for b in good if b["cond"] == "off"]
        if len(on) >= 2 and len(off) >= 2:
            d, lo, hi = welch(on, off)
            sig = lo > 0 or hi < 0
            verdict = ("MEJORA" if (d > 0) == (better == "up") else "EMPEORA") if sig else "inconcluso"
            res["compare"][k] = {"on": statistics.mean(on), "off": statistics.mean(off), "diff": d,
                                 "ci95": [lo, hi], "verdict": verdict}
    (out / "ab-live.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    etl.unlink(missing_ok=True)
    print(f"\n{'bloque':8}{'ZDGE':6}{'FPS':>8}{'1% low':>9}{'0,1% low':>10}{'sd ms':>8}")
    for i, b in enumerate(good, 1):
        print(f"{i:<8}{b['cond']:6}{b['avg_fps']:8.1f}{b['p1_low']:9.1f}{b['p01_low']:10.1f}{b['ft_sd_ms']:8.2f}")
    print("\nON - OFF (IC 95 %, unidad = bloque):")
    for k, c in res["compare"].items():
        print(f"  {k:9} {c['diff']:+8.2f}  [{c['ci95'][0]:+.2f}, {c['ci95'][1]:+.2f}]  {c['verdict']}")
    print(f"\nGuardado en {out / 'ab-live.json'}")


if __name__ == "__main__":
    main()
