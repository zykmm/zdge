"""ZDGE · Zero-Degradation Game Environment.

  ZDGE.bat  (doble clic) = python zdge.py auto: PresentMon + línea base + diagnóstico + modo juego
  ZDGE-instalar.bat      = python zdge.py install: siempre activo, sin ventana, desde que inicias sesión

  python zdge.py install | uninstall       siempre activo y sin ventanas (se apaga con el interruptor de
                                           la app o de la bandeja); lo hace solo ZDGE.exe la primera vez
  python zdge.py stop | start              para (y restaura todo) o vuelve a arrancar el ZDGE de segundo plano
  python zdge.py service                   lo que ejecuta la tarea: modo juego con registro en data/zdge.log

  python zdge.py baseline [--force]        guarda la línea base "golden" del sistema
  python zdge.py audit                     qué se instaló desde la línea base (servicios, drivers, Run, tareas, procesos)
  python zdge.py clean [--apply]           limpia temporales y volcados (vista previa por defecto)
  python zdge.py watch                     modo juego automático (requiere admin para efecto completo)
  python zdge.py restore                   revierte una sesión de juego interrumpida a la fuerza
  python zdge.py doctor                    causas de pérdida de FPS que no son "programas en segundo plano"
  python zdge.py noise [--seconds S]       osnoise para Windows: % de tiempo robado por CPU
  python zdge.py blame                     bisect del SO: qué programa mete ruido en los núcleos del juego
  python zdge.py bench A.csv [B.csv]       métricas de PresentMon; con 2 CSV, A/B con IC 95 % (block bootstrap)
  python zdge.py pacing [CSV..] [--game G]  ritmo de frames + límite de FPS estable simulado con TUS partidas
  python zdge.py ui                       interfaz gráfica (ventana; se cierra sola al cerrarla)
  python zdge.py irq [--cpu N|--undo]      interrupciones por dispositivo (USB/red/audio) fijadas a una CPU
  python zdge.py fix [--apply|--undo]      quita tweaks dañinos de otros optimizadores (con copia y vuelta atrás)
  python zdge.py history [--rebuild]      sesiones en el tiempo + qué cambió cuando cayeron los FPS
                                           (--rebuild recalcula todo desde los CSV con las métricas actuales)
"""
import argparse
import contextlib
import json
import subprocess
import sys
import time
import traceback
import os
from pathlib import Path

import psutil

import audit
import autostart
import bench
import doctor
import cleanup
import fixes
import frames
import irq
import dpc
import games
import gamemode
import native
import netopt
import noise
import pacing
import paths
# ejecutado como script: que `import zdge` en sus partes (persist) sea ESTE módulo, no una segunda copia
sys.modules.setdefault("zdge", sys.modules[__name__])

ROOT = Path(__file__).resolve().parent
DATA = paths.DATA
BASELINE = DATA / "baseline.json"


def load_cfg() -> dict:
    return json.loads(paths.ensure_config().read_text(encoding="utf-8-sig"))


def need_admin() -> None:
    if not native.is_admin():
        sys.exit("Esta acción requiere ejecutar la terminal como Administrador.")


def cmd_baseline(a) -> None:
    if BASELINE.exists() and not a.force:
        sys.exit(f"Ya existe una línea base ({BASELINE}). Usa --force para reemplazarla.")
    snap = audit.snapshot()
    DATA.mkdir(exist_ok=True)
    BASELINE.write_text(json.dumps(snap, indent=1), encoding="utf-8")
    print(f"Línea base guardada: {len(snap['services'])} servicios/drivers, {len(snap['run'])} Run, "
          f"{len(snap['tasks'])} tareas, {len(snap['processes'])} procesos de terceros.")


def cmd_audit(a) -> None:
    if not BASELINE.exists():
        sys.exit("Primero crea la línea base:  python zdge.py baseline")
    text = audit.render(json.loads(BASELINE.read_text(encoding="utf-8")), audit.snapshot())
    out = DATA / "reports" / time.strftime("audit-%Y%m%d-%H%M%S.txt")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(text + f"\n\nGuardado en {out}")


def _clean_report(path: str, data: dict) -> None:
    """Escribe el avance para la interfaz de una vez (tmp + replace): nunca se lee un JSON a medias."""
    tmp = f"{path}.{os.getpid()}.tmp"
    with contextlib.suppress(OSError):
        Path(tmp).write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, path)


def cmd_clean(a) -> None:
    if a.progress:  # modo de la interfaz: solo categorías conocidas (nunca rutas), con el avance en un archivo
        ids = {i for i in (a.ids or "").split(",") if i}
        items = cleanup.find(only=ids) if a.total <= 0 else [{"id": i, "bytes": 0} for i in ids]
        total = a.total or sum(i["bytes"] for i in items)
        for i in items:  # apply reparte la barra con los bytes de cada categoría: aquí basta el total
            i["bytes"] = 0
        if items:
            items[0]["bytes"] = total
        _clean_report(a.progress, {"pct": 0, "bytes": 0, "total": total})
        res: dict = {}
        try:
            res = cleanup.apply(items, admin=True if a.admin_only else None,
                                progress=lambda d, t, p: _clean_report(a.progress, {"pct": p, "bytes": d, "total": t}))
        finally:
            _clean_report(a.progress, {"pct": 100, "bytes": total, "total": total, "done": True, "by_id": res})
        return
    items = cleanup.find()
    if not items:
        print(f"No hay temporales ni volcados de más de {cleanup.MIN_AGE_HOURS} h que limpiar.")
        return
    for it in items:
        print(f"  {it['title']['es']:32} {cleanup.fmt_size(it['bytes']):>8}  {it['files']} archivos  {it['path']}")
    total = sum(i["bytes"] for i in items)
    if not a.apply:
        print(f"\nTotal: {cleanup.fmt_size(total)} (archivos de más de {cleanup.MIN_AGE_HOURS} h). "
              "Para borrar: python zdge.py clean --apply")
        return
    res = cleanup.apply(items)
    freed = sum(v["bytes"] for v in res.values())
    files = sum(v["files"] for v in res.values())
    errs = sum(v["errors"] for v in res.values())
    print(f"Listo: {cleanup.fmt_size(freed)} en {files} archivos." + (f" {errs} no se pudieron borrar." if errs else ""))


def cmd_watch(a) -> None:
    if not native.is_admin():
        print("Aviso: sin Administrador solo se aíslan tus propios procesos y no se purga la Standby List.")
    gamemode.watch(load_cfg(), DATA, paths.ensure_config())


def cmd_restore(a) -> None:
    gamemode.restore_file(DATA / "session_state.json")
    gamemode.restore_file(DATA / "blame_state.json")
    gamemode.restore_power(DATA)
    if woke := audit.wake(DATA / "hibernated_services.json"):
        print(f"[restore] Servicios reanudados: {', '.join(woke)}")


def _scan_table(rows: list[dict], game_cpus: list[int]) -> str:
    L = ["  CPU  tipo  ruido %   eventos/s   p99 µs   máx µs"]
    for r in rows:
        L.append(f"  {r['cpu']:3}  {'P' if r['cpu'] in game_cpus else 'E'}    {r['noise_pct']:6.3f}   {r['events_s']:9.0f}"
                 f"   {r['p99_us']:6.0f}   {r['max_us']:6.0f}")
    return "\n".join(L)


def cmd_doctor(a) -> None:
    game_cpus, _ = gamemode.resolve_cpus(load_cfg())
    prober = noise.Prober(game_cpus)
    try:
        scan = prober.scan(1.5)
    finally:
        prober.close()
    print(doctor.render(doctor.checks(scan)))


def _median_scan(cpus, prio, seconds, repeats) -> dict[int, float]:
    prober = noise.Prober(cpus, prio)
    try:
        prober.scan(0.3)  # calentamiento: que el arranque de los workers no cuente como ruido
        runs = [prober.scan(seconds) for _ in range(repeats)]
    finally:
        prober.close()
    return {c: sorted(r[i]["noise_pct"] for r in runs)[repeats // 2] for i, c in enumerate(cpus)}


def cmd_noise(a) -> None:
    cfg = load_cfg()
    game_cpus, bg_cpus = gamemode.split_cpus(native.cpu_efficiency_classes())  # topología, no la config
    cpus = sorted({*game_cpus, *bg_cpus})
    print(f"Midiendo {a.repeats}x{a.seconds}s con prioridad normal y {a.repeats}x{a.seconds}s con prioridad alta...")
    normal = _median_scan(cpus, psutil.NORMAL_PRIORITY_CLASS, a.seconds, a.repeats)
    high = _median_scan(cpus, psutil.HIGH_PRIORITY_CLASS, a.seconds, a.repeats)
    # A prioridad alta ningún hilo normal puede expulsar a la sonda: lo que queda es kernel (ISR/DPC) e hilos de
    # prioridad alta/tiempo real. La diferencia es ruido de procesos normales: atribución sin trazas de kernel.
    print("\n  CPU  tipo   total %   kernel/drivers %   procesos %")
    for c in cpus:
        print(f"  {c:3}  {'P' if c in game_cpus else 'E'}    {normal[c]:7.3f}   {high[c]:16.3f}   {max(0, normal[c] - high[c]):10.3f}")
    g = [normal[c] for c in game_cpus]
    print(f"\nRuido medio en núcleos P: {sum(g) / len(g):.3f} %  (cada 1 % = 1 ms robado por cada 100 ms)")
    # se calibra con el ruido de kernel: el de procesos ya lo quita `watch` moviéndolos; el de drivers no se mueve
    new_game, new_bg = noise.calibrate(high, {c: core for c, (_, core) in native.cpu_topology().items()},
                                       game_cpus, bg_cpus)
    if new_game == game_cpus:
        print("Calibración: ningún núcleo P destaca; el juego puede usar todos.")
        return
    print(f"Calibración: juego -> {new_game} · fondo -> {new_bg}  (núcleos físicos ruidosos cedidos al fondo)")
    if a.calibrate:
        cfg["game_cpus"], cfg["background_cpus"] = new_game, new_bg
        paths.CONFIG.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
        print("Guardado en config.json (pon ambos a null para volver a la detección automática).")
    else:
        print("Aplícalo con --calibrate y compáralo con `zdge bench`.")


def cmd_blame(a) -> None:
    cfg = load_cfg()
    state = DATA / "blame_state.json"
    gamemode.restore_file(state)
    game_cpus, _ = gamemode.resolve_cpus(cfg)
    never, lib = gamemode.never_list(cfg), games.Library(cfg)
    if any(q.name.lower() in lib.names for q in native.procs().values()):  # sin abrir el juego
        sys.exit("Hay un juego abierto: `blame` congela programas y no debe usarse con un antitrampas activo.")
    ancestors = {pp.pid for pp in psutil.Process().parents()}  # nunca congelar la terminal que nos ejecuta
    apps = noise.noisy_apps(lambda p: gamemode.eligible(p, never, ancestors, lib), top=a.top)
    if not apps:
        sys.exit("No hay procesos de terceros con actividad: el ruido (si lo hay) viene de Windows o drivers.")
    print("Candidatos (despertares/s, por aplicación):")
    for name, rate, ps in apps:
        print(f"  {rate:7}  {name} ({len(ps)} procesos)")
    procs_of = {name: ps for name, _, ps in apps}
    prober = noise.Prober(game_cpus)

    def measure(subset):
        with noise.suspended([p for n in subset for p in procs_of[n]], state):
            v = prober.noise(a.seconds, a.repeats)
        print(f"  · {', '.join(subset) or 'nada suspendido':60.60} -> ruido {v:.3f} %")
        return v

    print(f"\nMidiendo ruido en CPUs del juego {game_cpus} ({a.repeats}x{a.seconds}s por paso)...")
    prober.scan(0.3)  # calentamiento
    try:
        base, floor, culprits = noise.attribute(list(procs_of), measure, a.min_effect)
    finally:
        prober.close()
    print(f"\nRuido con todo activo: {base:.3f} % · con todos los candidatos suspendidos: {floor:.3f} %")
    if not culprits:
        print("VEREDICTO: tus programas instalados NO explican el ruido en los núcleos del juego. Busca en drivers/"
              "DPC (`zdge noise`: columna kernel/drivers) o en el timer global.")
    for c, effect in culprits:
        names = ", ".join(c) if isinstance(c, tuple) else c
        print(f"CULPABLE: {names}  (-{effect:.2f} puntos de ruido al congelarlo) -> 'suspend' en config.json o desinstalar")


def _frames(path: str) -> list[float]:
    """Captura íntegra: el benchmark no elimina tirones ni adivina menús por FPS."""
    p = Path(path)
    return bench.load_frametimes(p)


TIMER_FILE = DATA / "timer.json"


def cmd_timer(a) -> None:
    """zdge bench --timer: la resolución del reloj con la que Sleep(1) despierta más exacto en ESTE PC."""
    if a.undo:
        if TIMER_FILE.exists():
            prev = json.loads(TIMER_FILE.read_text(encoding="utf-8")).get("global_prev")
            if native.timer_global() != prev:
                need_admin()
                native.set_timer_global(prev)
            TIMER_FILE.unlink()
            print("Ajuste del temporizador quitado. Reinicia si se cambió GlobalTimerResolutionRequests.")
        else:
            print("No hay ajuste del temporizador que quitar.")
        return
    worst, finest, cur = native.timer_resolution_ms()
    print(f"Reloj: {cur:.3f} ms ahora · admite de {finest:.3f} a {worst:.3f} ms")
    base_err, base_jit = bench.sleep_error(80)
    print(f"Sin pedir nada, Sleep(1) llega {base_err:.3f} ms tarde de media (±{base_jit:.3f})")
    rows = bench.timer_sweep(progress=lambda i, n: print(f"\r  midiendo {i}/{n}", end="", flush=True))
    table, best = bench.timer_table(rows), bench.best_timer(rows)
    print("\n  pedir    real     error Sleep(1)   variación")
    for r in table:
        mark = "  <- mejor" if r["real"] == best["real"] else ""
        print(f"  {r['ms']:.3f}   {r['real']:.4f}   {r['error']:.3f} ms       {r['jitter']:.3f}{mark}")
    if best["clear"]:
        print(f"\nGanador claro: {best['ms']:.3f} ms ({best['error']:.3f} ms de error frente a "
              f"{table[0]['error']:.3f} con {table[0]['real']:.3f}).")
    else:
        print(f"\nNinguna resolución gana con claridad a {table[0]['real']:.3f} ms en este PC: las diferencias son "
              "ruido. Se queda la más fina.")
    if not a.apply:
        print("Para que Game Mode la pida mientras juegas:  python zdge.py bench --timer --apply   (deshacer: --undo)")
        return
    glob = native.timer_global()
    TIMER_FILE.parent.mkdir(parents=True, exist_ok=True)
    TIMER_FILE.write_text(json.dumps({"ms": best["ms"], "real": best["real"], "global_prev": glob}), encoding="utf-8")
    print(f"[+] Game Mode pedirá {best['ms']:.3f} ms durante cada partida.")
    if not glob:
        if native.is_admin():
            native.set_timer_global(True)
            print("[+] GlobalTimerResolutionRequests=1: en Windows 11 la petición vale para el juego. Reinicia.")
        else:
            print("    En Windows 11 solo vale para el juego con GlobalTimerResolutionRequests=1: repite como "
                  "Administrador para ponerlo.")


def cmd_bench(a) -> None:
    if a.timer:
        return cmd_timer(a)
    if not a.a:
        sys.exit("Indica una captura (o usa --timer).")
    fa = _frames(a.a)
    print(f"A {a.a}: {bench.metrics(fa)}")
    if a.b:
        fb = _frames(a.b)
        print(f"B {a.b}: {bench.metrics(fb)}")
        for k, v in bench.compare(fa, fb).items():
            print(f"  Δ {k} (solo entre ESTAS dos capturas; repite con varias): {v['delta']:+} (IC95 {v['ci95'][0]:+} .. {v['ci95'][1]:+})  -> {v['verdict']}")


def cmd_compress(a) -> None:
    """Comprime sin pérdida las capturas de PresentMon (las dadas, o todas las de partidas ya terminadas)."""
    reports = Path(a.dir) if a.dir else DATA / "reports"
    if a.files:
        done = []
        for f in map(Path, a.files):
            if f.suffix == ".csv" and f.exists():
                before = f.stat().st_size
                with contextlib.suppress(OSError, ValueError):
                    done.append((f.name, before, frames.compress(f).stat().st_size))
    else:
        done = frames.compress_pending(reports)
    for name, before, after in done:
        print(f"{name}: {before / 2**20:.1f} MB -> {after / 2**20:.1f} MB")


def cmd_history(a) -> None:
    if a.rebuild:
        print("Recalculando desde los CSV de PresentMon (puede tardar ~1 min con sesiones largas)...")
        print(bench.rebuild(DATA / "sessions.jsonl", DATA / "reports"))
        print("Copia del historial anterior: data/sessions.jsonl.bak\n")
    print(bench.history(DATA / "sessions.jsonl"))


def _recent_csvs(game_filter: str, per_game: int) -> dict[str, list[Path]]:
    """{juego: CSV de sus últimas sesiones válidas}, del historial."""
    out: dict[str, list[Path]] = {}
    hist = DATA / "sessions.jsonl"
    lines = hist.read_text(encoding="utf-8").splitlines() if hist.exists() else []
    for line in reversed(lines):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        game, csv_name = e.get("game") or "", e.get("csv")
        path = frames.resolve(DATA / "reports" / csv_name) if csv_name else None
        if (not path or not path.exists() or not (e.get("metrics") or {}).get("valid")
                or game_filter.lower() not in game.lower()):
            continue
        lst = out.setdefault(game, [])
        if len(lst) < per_game:
            lst.append(path)
    return out


def cmd_pacing(a) -> None:
    hz = a.hz or native.refresh_rate()
    print(f"Monitor: {hz or '?'} Hz{f' · techo VRR {pacing.vrr_ceiling(hz)} FPS' if hz else ''}")
    groups = ({bench.csv_app(Path(p)): [Path(p)] for p in a.csv} if a.csv
              else _recent_csvs(a.game or "", a.sessions))
    if not groups:
        sys.exit("No hay sesiones válidas con CSV de PresentMon. Juega una partida con ZDGE activo.")
    for game, files in groups.items():
        ft, modes, busy = [], {}, {"cpu": [], "gpu": []}
        for p in files:
            f, m, b = bench.load_frames(p)
            ft += f  # no inferir menús ni eliminar tirones por duración/FPS
            for k, v in m.items():
                modes[k] = modes.get(k, 0) + v
            busy["cpu"] += b["cpu"]
            busy["gpu"] += b["gpu"]
        if len(ft) < 1000:
            continue
        p = pacing.analyze(ft, hz, game)
        print(f"\n{game} · {len(files)} sesión(es), {sum(ft) / 60000:.0f} min de partida · "
              f"avg {1000 * len(ft) / sum(ft):.0f} FPS")
        print(pacing.render(p, modes))
        if neck := pacing.render_bottleneck(pacing.bottleneck(busy)):
            print(neck)
        print("  límite      fallan   variación   FPS medios")
        for cap in sorted({c for c in (60, 90, 120, 144, 165, 180, 200, 225, 240, p.get("cap"), p.get("ceiling")) if c}):
            if hz and cap > hz:
                continue
            s = pacing.simulate(ft, cap)
            print(f"  {cap:6}   {s['miss_pct']:6.2f} %   {s['jitter_pct']:6.1f} %   {s['avg_fps']:8.1f}"
                  f"{'   <- estable' if cap == p.get('cap') else ''}{'   <- techo VRR' if cap == p.get('ceiling') else ''}")


FIX_BACKUP = DATA / "fixes_backup.json"
NET_BACKUP, NET_RESULT = DATA / "net_backup.json", DATA / "net_result.json"


def cmd_ui(a) -> None:
    app = Path(__file__).resolve().parent / "ZDGE.exe"
    if app.exists() and not a.no_window and not a.port:  # la app nativa (Rust/Tauri) si está compilada
        os.startfile(app)
        return
    import ui_server
    ui_server.main(open_window=not a.no_window, port=a.port)


IRQ_BACKUP = DATA / "irq_backup.json"


IRQ_TUNE = DATA / "irq_tune.json"


def cmd_irq_tune(a) -> None:
    if a.tune_stop:
        need_admin()
        gpus = {d["path"] for d in irq.devices() if d["kind"] == "gpu"}
        back = irq.restore_devices(IRQ_BACKUP, gpus)
        IRQ_TUNE.unlink(missing_ok=True)
        print("Prueba parada; GPU como estaba" + (f" ({', '.join(back)}). Reinicia." if back else "."))
        return
    if a.tune_status:
        if not IRQ_TUNE.exists():
            print("No hay ninguna prueba en marcha. Empieza con: python zdge.py irq --tune-gpu")
            return
        st = json.loads(IRQ_TUNE.read_text(encoding="utf-8"))
        names = ["como estaba" if c is None else f"CPU {c}" for c in st["candidates"]]
        print(f"Juego de referencia: {st['game'] or '(la próxima partida)'}")
        for c, n in zip(st["candidates"], names):
            v = st["results"].get("default" if c is None else str(c), [])
            print(f"  {n:<12} {len(v)}/{irq.SESSIONS} partidas · 1 % low {', '.join(f'{x:.0f}' for x in v) or '-'}")
        if st["done"]:
            print(f"Terminada. Elegida: {'como estaba' if st['winner'] == 'default' else 'CPU ' + st['winner']}.")
        else:
            waiting = psutil.boot_time() < st["applied_at"]
            print(f"Probando: {names[st['i']]}{' · reinicia para que surta efecto' if waiting else ''}")
        return
    need_admin()
    if IRQ_TUNE.exists() and not json.loads(IRQ_TUNE.read_text(encoding="utf-8"))["done"]:
        sys.exit("Ya hay una prueba en marcha: python zdge.py irq --tune-status  (o --tune-stop)")
    if not [d for d in irq.devices() if d["kind"] == "gpu"]:
        sys.exit("No encuentro la GPU en los dispositivos PCI.")
    game_cpus, bg_cpus = gamemode.resolve_cpus(load_cfg())
    cands = irq.gpu_candidates(game_cpus, bg_cpus)
    irq.tune_start(IRQ_TUNE, cands)
    print("Prueba de las interrupciones de la GPU en marcha. Opciones: " +
          ", ".join("como estaba" if c is None else f"CPU {c}" for c in cands) +
          f".\nJuega con normalidad: cada opción se mide con {irq.SESSIONS} partidas del mismo juego. Cuando toque la "
          "siguiente, ZDGE la aplica y te avisa para reiniciar. Al final se queda la de mejor 1 % low (o como estaba).")


def cmd_irq(a) -> None:
    if a.tune_gpu or a.tune_status or a.tune_stop:
        return cmd_irq_tune(a)
    if a.undo:
        need_admin()
        back = irq.undo(IRQ_BACKUP)
        print("Restaurado (reinicia):\n  " + "\n  ".join(back) if back else "No hay nada que deshacer.")
        return
    devs = irq.devices()
    print(irq.render(devs))
    if a.cpu is None:
        print("\nLas sesiones de juego miden cuánta CPU de interrupciones cae en los núcleos del juego (línea"
              " INTERRUPCIONES del informe). Si es alta, fija USB/red/audio a una CPU:"
              "\n  python zdge.py irq --cpu N [--devices usb,net,audio]   · deshacer: python zdge.py irq --undo"
              "\nReinicia después y compara con `zdge bench`. Cambia el registro de los dispositivos.")
        return
    kinds = set(a.devices.split(","))
    pick = [d for d in devs if d["kind"] in kinds]
    if not pick:
        sys.exit(f"Ningún dispositivo de tipo {a.devices}.")
    need_admin()
    for line in irq.apply(pick, a.cpu, IRQ_BACKUP):
        print(f"[+] {line}")
    print(f"Copia en {IRQ_BACKUP}. Reinicia Windows para que surta efecto.")


def cmd_dpc(a) -> None:
    """zdge dpc: qué driver roba más CPU con DPC e ISR ahora mismo (ETW, como LatencyMon)."""
    need_admin()
    print(f"Grabando DPC e ISR {a.seconds:.0f} s (juega o usa el PC con normalidad)...")
    rows = dpc.measure(DATA / "reports" / "dpc-manual.etl", a.seconds)
    if rows is None:
        sys.exit("No se pudo grabar: el registrador del kernel lo está usando otra herramienta (LatencyMon, WPR...).")
    if not rows:
        print("Ninguna DPC ni ISR en la grabación.")
        return
    print("  driver                        % núcleo   DPC/s+ISR/s   máx µs")
    for r in rows[:15]:
        print(f"  {r['driver']:<28}  {r['pct']:8.3f}   {r['per_s']:11}   {r['max_us']:6}")
    print("\n" + dpc.render(rows).splitlines()[-1].strip())


def cmd_fix(a) -> None:
    if a.undo:
        need_admin()
        back = fixes.undo(FIX_BACKUP)
        print("Restaurado:\n  " + "\n  ".join(back) if back else "No hay nada que deshacer.")
        return
    items = fixes.find()
    if not items:
        print("No hay tweaks dañinos de otros optimizadores.")
        return
    print("Tweaks dañinos encontrados:\n  " + "\n  ".join(i["desc"] for i in items))
    if not a.apply:
        print("\nQuitarlos (con copia de seguridad): python zdge.py fix --apply  · deshacer: python zdge.py fix --undo"
              "\nReinicia después y compara una partida con `zdge bench` antes/después.")
        return
    need_admin()
    for d in fixes.apply(items, FIX_BACKUP):
        print(f"[-] quitado: {d}")
    print(f"Copia en {FIX_BACKUP}. Reinicia Windows para que surta efecto en todos los procesos.")


def cmd_overlay(_a) -> None:
    """La petición de la app «Ver el overlay en este juego» (data/overlay.request) cuando el motor no está en marcha
    para hacerla él: la interfaz lanza esto elevado y lee data/overlay.result."""
    need_admin()
    import overlayfix
    overlayfix.serve(DATA)


def cmd_net(a) -> None:
    """Red: ver lo que se puede mejorar, aplicarlo (con copia) o dejarlo todo como estaba. La interfaz lo lanza
    elevado y lee el resultado de data/net_result.json."""
    if a.undo:
        need_admin()
        res = {"action": "undo", **netopt.undo(NET_BACKUP)}
    elif a.apply:
        need_admin()
        items = netopt.plan(netopt.scan(), netopt.played_games(DATA / "sessions.jsonl"))
        res = {"action": "apply", **(netopt.apply(items, NET_BACKUP) if items else
                                     {"ok": True, "reverted": False, "done": [], "errors": []})}
    else:
        items = netopt.plan(netopt.scan(), netopt.played_games(DATA / "sessions.jsonl"))
        print("Nada que mejorar en la red de este PC." if not items else
              "Se puede mejorar:\n  " + "\n  ".join(f"{i['title']}: {i['why']}" for i in items) +
              "\n\nAplicar (con copia): python zdge.py net --apply  · deshacer: python zdge.py net --undo")
        return
    res["ts"] = time.time()
    paths.atomic_json(NET_RESULT, res)
    print(json.dumps(res, ensure_ascii=False, indent=1))


def cmd_auto(a) -> None:
    """Un clic: prepara todo lo que falte, diagnostica, y deja el modo juego esperando cualquier juego."""
    if not native.is_admin():
        print("Aviso: sin Administrador no hay purga de memoria, hibernación de servicios ni captura de FPS. "
              "Usa ZDGE.bat (se eleva solo).")
    print("\n=== 1/4 PresentMon (captura de FPS)")
    try:
        print(f"OK: {bench.ensure_presentmon(paths.tool_dirs(), paths.legacy_tool_dir()).name} (firma de Intel verificada)")
    except Exception as e:  # sin red o sin GitHub: el resto funciona igual, solo sin FPS en el historial
        print(f"No disponible ({e}). Se seguirá sin medir FPS.")
    print("\n=== 2/4 Línea base del sistema")
    if not BASELINE.exists():
        cmd_baseline(argparse.Namespace(force=False))
    else:
        d = audit.diff(json.loads(BASELINE.read_text(encoding="utf-8")), audit.snapshot())
        print("Desde la línea base: " + " · ".join(f"{len(d[c]['added'])} {t}" for c, t in (
            ("services", "servicios/drivers nuevos"), ("run", "autoarranques"), ("tasks", "tareas"),
            ("processes", "procesos residentes"))) + "   (detalle: python zdge.py audit)")
    print("\n=== 3/4 Diagnóstico")
    cmd_doctor(a)
    print("\n=== 4/4 Modo juego")
    gamemode.watch(load_cfg(), DATA, paths.ensure_config())


TASK = "ZDGE"
LOG = DATA / "zdge.log"


def _ps(script: str, timeout: float = 60) -> int:
    """PowerShell sin ventana. El módulo de tareas usa WMI, que a veces no contesta: tras `timeout` s cuenta como
    fallo (cmd_install pasa entonces a schtasks.exe)."""
    try:
        return subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
                               script], creationflags=subprocess.CREATE_NO_WINDOW, timeout=timeout).returncode
    except (OSError, subprocess.SubprocessError):
        return 1


def _q(s) -> str:
    """Comillas simples de PowerShell."""
    return "'" + str(s).replace("'", "''") + "'"


def cmd_service(a) -> None:
    """Lo que ejecuta la tarea programada: modo juego sin ventana, con registro en data/zdge.log."""
    DATA.mkdir(parents=True, exist_ok=True)
    if LOG.exists() and LOG.stat().st_size > 5 * 2**20:
        LOG.replace(LOG.with_suffix(".log.1"))
    sys.stdout = sys.stderr = open(LOG, "a", encoding="utf-8", buffering=1)
    print(f"\n=== ZDGE en segundo plano · {time.strftime('%Y-%m-%d %H:%M:%S')} · admin={native.is_admin()}")
    try:
        bench.ensure_presentmon(paths.tool_dirs(), paths.legacy_tool_dir())
    except Exception as e:
        print(f"PresentMon no disponible ({e}). Se seguirá sin medir FPS.")
    started, parent = time.time(), None
    with contextlib.suppress(psutil.Error):
        pp = psutil.Process().parent()
        if pp and pp.name().lower() == "zdge.exe":  # ZDGE.exe --engine: lo que se ve en el Administrador de tareas
            parent = (pp.pid, pp.create_time())

    def stop_when(in_game: bool) -> str | None:
        if autostart.is_off():
            return "off"  # apagado con el botón de la app o de la bandeja: se deja todo como estaba y se sale ya
        if parent and not _alive(*parent):
            return "off"  # «Finalizar tarea» sobre ZDGE en el Administrador de tareas
        if not in_game and autostart.code_mtime(ROOT) > started:
            return UPDATED  # ZDGE se actualizó: se reinicia con el código nuevo, nunca en plena partida
        return None

    while True:
        try:
            why = gamemode.watch(load_cfg(), DATA, paths.ensure_config(), stop_when)
            print(f"{time.strftime('%H:%M:%S')} Fin: {why or 'normal'}")
            if why == UPDATED:
                if parent:
                    sys.exit(EXIT_UPDATED)  # ZDGE.exe --engine lo vuelve a lanzar
                # solo CREATE_NO_WINDOW: junto a DETACHED_PROCESS Windows lo ignora y lo que lance sin consola abre una
                subprocess.Popen([sys.executable, str(ROOT / "zdge.py"), "service"], cwd=ROOT,
                                 creationflags=subprocess.CREATE_NO_WINDOW)
            return
        except SystemExit as e:
            if e.code == EXIT_UPDATED:
                raise
            # "ya está abierto": hay otro motor; se toma el relevo cuando se cierre
            print(f"{time.strftime('%H:%M:%S')} {e} Reintento en 30 s.")
            time.sleep(30)
        except Exception:
            traceback.print_exc()
            time.sleep(10)


UPDATED, EXIT_UPDATED = "update", 75


def _alive(pid: int, ctime: float) -> bool:
    with contextlib.suppress(psutil.Error):
        return abs(psutil.Process(pid).create_time() - ctime) < 0.01
    return False


def cmd_install(a) -> None:
    """Deja ZDGE activo ya y en cada inicio de sesión, sin ventanas. Lo único que se ve es el aviso de UAC de quien
    lo instala. Se apaga con el interruptor de la app o de la bandeja (autostart.set_off).
    Sin administrador (un PC del trabajo o de la escuela, sin la contraseña) también: la tarea corre con los permisos
    del usuario y el motor se salta solo lo que necesita administrador."""
    level = "Highest" if native.is_admin() else "Limited"
    app = ROOT / "ZDGE.exe"
    pyw = Path(sys.executable).with_name("pythonw.exe")
    pyw = pyw if pyw.exists() else Path(sys.executable)
    if app.exists():  # el motor aparece como «ZDGE» en el Administrador de tareas, con su icono
        exe, arg = app, f'--engine "{pyw}"'
    else:
        exe, arg = pyw, f'"{ROOT / "zdge.py"}" service --engine'
    rc = _ps(f"""$ErrorActionPreference = 'Stop'
$u = "$env:USERDOMAIN\\$env:USERNAME"
Stop-ScheduledTask -TaskName {_q(TASK)} -ErrorAction SilentlyContinue
$a = New-ScheduledTaskAction -Execute {_q(exe)} -Argument {_q(arg)} -WorkingDirectory {_q(ROOT)}
$p = New-ScheduledTaskPrincipal -UserId $u -LogonType Interactive -RunLevel {level}
$s = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
     -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -Priority 4
Register-ScheduledTask -TaskName {_q(TASK)} -Action $a -Principal $p -Settings $s -Force | Out-Null""")
    if rc and _schtasks_create(exe, arg, native.is_admin()) != 0:
        if native.is_admin():
            sys.exit("No se pudo registrar la tarea programada.")
        # sin permisos para el Programador de tareas (política del equipo): ZDGE.exe --start lanza el motor él mismo
        print("Sin tarea programada: el motor arrancará desde la entrada de inicio.", file=sys.stderr)
    for name in adopt_legacy_journals():  # lo que dejó la versión anterior, para poder deshacerlo
        print(f"Diario de la versión anterior conservado: {name}")
    autostart.register(app, fresh=True)
    time.sleep(1)  # el motor anterior (si lo había) acaba de cerrarse; el nuevo deja todo en orden al arrancar
    autostart.start_task()
    print(f"Instalado y activo: ZDGE arranca con Windows sin ninguna ventana.\nRegistro: {LOG}\n"
          f"Apagar: el interruptor de la app o clic derecho en el icono de ZDGE junto al reloj.")


def task_xml(exe, arg: str, user: str, admin: bool = True) -> str:
    """La misma tarea que registra cmd_install, en el XML del Programador de tareas."""
    from xml.sax.saxutils import escape as e
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.3" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Principals><Principal id="Author"><UserId>{e(user)}</UserId><LogonType>InteractiveToken</LogonType>
    <RunLevel>{"HighestAvailable" if admin else "LeastPrivilege"}</RunLevel></Principal></Principals>
  <Settings><MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries><StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit><Priority>4</Priority></Settings>
  <Actions Context="Author"><Exec><Command>{e(str(exe))}</Command><Arguments>{e(arg)}</Arguments>
    <WorkingDirectory>{e(str(ROOT))}</WorkingDirectory></Exec></Actions>
</Task>
"""


def _schtasks_create(exe, arg: str, admin: bool = True) -> int:
    """Plan B de cmd_install: en algunos PCs el módulo ScheduledTasks de PowerShell falla (WMI/CIM dañado o
    bloqueado) aunque el Programador de tareas funciona. schtasks.exe no depende de él."""
    import tempfile
    user = f"{os.environ.get('USERDOMAIN', '')}\\{os.environ.get('USERNAME', '')}".lstrip("\\")
    with tempfile.TemporaryDirectory() as d:
        xml = Path(d) / "zdge-task.xml"
        xml.write_text(task_xml(exe, arg, user, admin), encoding="utf-16")
        try:
            rc = subprocess.run(["schtasks", "/Create", "/TN", TASK, "/XML", str(xml), "/F"], capture_output=True,
                                creationflags=subprocess.CREATE_NO_WINDOW, timeout=60).returncode
        except (OSError, subprocess.SubprocessError):
            rc = 1
    print(f"schtasks /Create: {rc}", file=sys.stderr)
    return rc


def cmd_start(a) -> None:
    sys.exit(_ps(f"Start-ScheduledTask -TaskName {_q(TASK)}"))


def _engine_processes() -> list[psutil.Process]:
    """El motor de esta carpeta (runtime\\pythonw.exe zdge.py service): parar la tarea solo cierra a su supervisor
    (ZDGE.exe --engine) y el motor seguía vivo, con su sesión y el candado de «un solo motor»."""
    out = []
    for p in psutil.process_iter(["pid", "exe", "cmdline"]):
        with contextlib.suppress(psutil.Error, TypeError, ValueError):
            exe, cmd = p.info["exe"] or "", [c.lower() for c in p.info["cmdline"] or []]
            if (p.info["pid"] != os.getpid() and Path(exe).resolve().is_relative_to(ROOT)
                    and any(c.endswith("zdge.py") for c in cmd) and "service" in cmd):
                out.append(p)
    return out


def cmd_stop(a) -> None:
    _ps(f"Stop-ScheduledTask -TaskName {_q(TASK)} -ErrorAction SilentlyContinue")
    time.sleep(1)
    engines = _engine_processes()
    for p in engines:
        with contextlib.suppress(psutil.Error):
            p.terminate()
    psutil.wait_procs(engines, timeout=10)
    cmd_restore(a)  # la tarea muere sin limpiar: se devuelven procesos y servicios a su estado
    print("ZDGE parado hasta el próximo inicio de sesión (o python zdge.py start).")


# partes de zdge en sus propios módulos (usan lo compartido como zdge.X)
from persist import _legacy_validators, adopt_legacy_journals, undo_persistent  # noqa: E402,F401


def cmd_compare(a) -> None:
    """Modo comparación: con ZDGE frente a solo medido, juego a juego (compare.py)."""
    import compare
    sessions = DATA / "sessions.jsonl"
    names = [a.game] if a.game else sorted({json.loads(x).get("game") for x in sessions.read_text(encoding="utf-8").splitlines()
                                            if x.strip() and '"ab"' in x})
    if not names:
        print("Aún no hay partidas del modo comparación. Enciende «Comparar con y sin ZDGE» en Game Mode y juega.")
    for g in names:
        print(compare.render(compare.results(sessions, g)))


def cmd_uninstall(a) -> None:
    _ps(f"Stop-ScheduledTask -TaskName {_q(TASK)} -ErrorAction SilentlyContinue; "
        f"Unregister-ScheduledTask -TaskName {_q(TASK)} -Confirm:$false -ErrorAction SilentlyContinue")
    autostart.unregister()
    time.sleep(1)
    cmd_restore(a)
    for line in undo_persistent():
        print(line)
    if native.is_admin():  # prioridad al abrir los juegos con antitrampas: solo la que apuntó ZDGE elevado (HKLM)
        ifeo = DATA / "ifeo.json"
        with contextlib.suppress(paths.Untrusted, OSError, ValueError):
            for exe in paths.read_state(ifeo, []):
                if isinstance(exe, str) and exe.lower().endswith(".exe") and "\\" not in exe and "/" not in exe:
                    native.ifeo_priority(exe, None)
        paths.drop_state(ifeo)
        if not any(paths.state_exists(DATA / n) for n in ("session_state.json", "hibernated_services.json",
                                                            "power_mode.json", "net_backup.json", "fixes_backup.json",
                                                            "irq_backup.json", "overlay_fixes.json")):
            paths.forget_all_state()  # nada pendiente de deshacer: HKLM\SOFTWARE\ZDGE se va entera
    print("Desinstalado: ZDGE ya no arranca solo.")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("baseline").add_argument("--force", action="store_true")
    sub.add_parser("audit")
    sub.add_parser("compare").add_argument("game", nargs="?")
    cl = sub.add_parser("clean")
    cl.add_argument("--apply", action="store_true")
    # lo que lanza la interfaz con el aviso de UAC para las carpetas de Windows (ui_server._clean_elevated)
    cl.add_argument("--ids", help=argparse.SUPPRESS)
    cl.add_argument("--admin-only", action="store_true", help=argparse.SUPPRESS)
    cl.add_argument("--progress", help=argparse.SUPPRESS)
    cl.add_argument("--total", type=int, default=0, help=argparse.SUPPRESS)
    sub.add_parser("watch")
    sub.add_parser("restore")
    sub.add_parser("doctor")
    np_ = sub.add_parser("noise")
    np_.add_argument("--seconds", type=float, default=2.0)
    np_.add_argument("--repeats", type=int, default=3)
    np_.add_argument("--calibrate", action="store_true", help="escribe en config.json los núcleos calibrados")
    bp = sub.add_parser("blame")
    bp.add_argument("--top", type=int, default=16)
    bp.add_argument("--seconds", type=float, default=2.0)
    bp.add_argument("--repeats", type=int, default=3)
    bp.add_argument("--min-effect", type=float, default=0.1, help="puntos de %% de ruido para considerar un efecto")
    bp = sub.add_parser("bench")
    bp.add_argument("a", nargs="?")
    bp.add_argument("b", nargs="?")
    bp.add_argument("--timer", action="store_true", help="ajuste fino de la resolución del temporizador")
    bp.add_argument("--apply", action="store_true")
    bp.add_argument("--undo", action="store_true")
    sub.add_parser("history").add_argument("--rebuild", action="store_true")
    cp = sub.add_parser("compress")
    cp.add_argument("files", nargs="*")
    cp.add_argument("--dir", help=argparse.SUPPRESS)
    sub.add_parser("auto")
    pp = sub.add_parser("pacing")
    pp.add_argument("csv", nargs="*", help="CSV de PresentMon (por defecto: las últimas sesiones de cada juego)")
    pp.add_argument("--game", help="solo los juegos cuyo nombre contenga esto")
    pp.add_argument("--sessions", type=int, default=3)
    pp.add_argument("--hz", type=int, help="Hz del monitor (por defecto, los de Windows)")
    up = sub.add_parser("ui")
    up.add_argument("--no-window", action="store_true")
    up.add_argument("--port", type=int, default=0)
    ip = sub.add_parser("irq")
    ip.add_argument("--cpu", type=int)
    ip.add_argument("--devices", default="usb,net,audio")
    ip.add_argument("--undo", action="store_true")
    ip.add_argument("--tune-gpu", action="store_true", help="elegir la CPU de las interrupciones de la GPU con tus partidas")
    ip.add_argument("--tune-status", action="store_true")
    ip.add_argument("--tune-stop", action="store_true")
    sub.add_parser("dpc").add_argument("--seconds", type=float, default=10)
    np2 = sub.add_parser("net")
    np2.add_argument("--apply", action="store_true")
    np2.add_argument("--undo", action="store_true")
    sub.add_parser("overlay")
    fp = sub.add_parser("fix")
    fp.add_argument("--apply", action="store_true")
    fp.add_argument("--undo", action="store_true")
    sub.add_parser("service").add_argument("--engine", action="store_true", help=argparse.SUPPRESS)
    for c in ("install", "uninstall", "start", "stop"):
        sub.add_parser(c)
    a = ap.parse_args()
    {"baseline": cmd_baseline, "audit": cmd_audit, "clean": cmd_clean, "watch": cmd_watch,
     "restore": cmd_restore, "doctor": cmd_doctor, "noise": cmd_noise, "blame": cmd_blame,
     "bench": cmd_bench, "history": cmd_history, "compress": cmd_compress, "auto": cmd_auto, "pacing": cmd_pacing, "fix": cmd_fix, "net": cmd_net, "overlay": cmd_overlay, "irq": cmd_irq, "dpc": cmd_dpc, "ui": cmd_ui, "service": cmd_service,
     "install": cmd_install, "compare": cmd_compare, "uninstall": cmd_uninstall, "start": cmd_start, "stop": cmd_stop}[a.cmd](a)


if __name__ == "__main__":
    main()
