"""Verifica la captura por .etl (frametrace) contra PresentMon en vivo, sobre la MISMA ventana y al mismo tiempo.
Ejecutar en una PowerShell de Administrador, con delante algo que se mueva y NO tenga antitrampas (un vídeo, el
navegador con una animación, un juego sin antitrampas):

    python -B scripts\\verify_etl.py [segundos]

Deja el resultado en data\\reports\\etl-verify.json y lo imprime. GPL-3.0-only."""
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import psutil  # noqa: E402

import bench  # noqa: E402
import frametrace  # noqa: E402
import native  # noqa: E402
import paths  # noqa: E402


def stats(csv: Path) -> dict:
    ft, _, _ = bench.load_frames(csv)
    ft = [x for x in ft if x > 0]
    if not ft:
        return {"frames": 0}
    s = sorted(ft)
    p99, p999 = s[min(len(s) - 1, int(0.99 * len(s)))], s[min(len(s) - 1, int(0.999 * len(s)))]
    return {"frames": len(ft), "avg_fps": round(1000 * len(ft) / sum(ft), 2), "p1_low": round(1000 / p99, 2),
            "p01_low": round(1000 / p999, 2)}


def main() -> None:
    if not native.is_admin():
        sys.exit("Hace falta una PowerShell de Administrador (ETW).")
    secs = float(sys.argv[1]) if len(sys.argv) > 1 else 30
    pm = bench.find_presentmon(paths.tool_dirs())
    if not pm:
        sys.exit("No encuentro PresentMon en tools/.")
    print("Pon delante la ventana que quieres medir (vídeo, animación, juego SIN antitrampas). 5 s...")
    time.sleep(5)
    pid = native.foreground_pid()
    name = native.procs().get(pid)
    print(f"Midiendo {name.name if name else pid} (pid {pid}) durante {secs:.0f} s con las dos capturas a la vez.")
    out = ROOT / "data" / "reports"
    out.mkdir(parents=True, exist_ok=True)
    etl, csv_etl, csv_live = out / "etl-verify.etl", out / "etl-verify-offline.csv", out / "etl-verify-live.csv"
    for f in (etl, csv_etl, csv_live):
        f.unlink(missing_ok=True)
    me = psutil.Process()
    cap = frametrace.Capture(etl)
    cpu0 = sum(me.cpu_times()[:2])
    if not cap.start():
        sys.exit("No se pudo iniciar la sesión ETW (¿otra herramienta la usa?).")
    live = subprocess.Popen([pm[-1], "--process_id", str(pid), "--output_file", str(csv_live), "--qpc_time_ms",
                             "--stop_existing_session", "--session_name", "zdge-verify", "--no_console_stats",
                             "--timed", str(int(secs)), "--terminate_after_timed"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    lp = psutil.Process(live.pid)
    live_cpu = 0.0
    t0 = time.perf_counter()
    while live.poll() is None and time.perf_counter() - t0 < secs + 20:
        try:
            live_cpu = sum(lp.cpu_times()[:2])
        except psutil.Error:
            pass
        time.sleep(0.5)
    counters = cap.stop()
    engine_cpu = sum(me.cpu_times()[:2]) - cpu0
    dur = time.perf_counter() - t0
    t1 = time.perf_counter()
    ok = frametrace.analyze(pm[-1], etl, pid, csv_etl)
    res = {
        "target": name.name if name else str(pid), "seconds": round(dur, 1),
        "etl_mb": round(etl.stat().st_size / 2**20, 2) if etl.exists() else None,
        "etl_mb_per_hour": round(etl.stat().st_size / 2**20 / dur * 3600) if etl.exists() else None,
        "etw": counters, "compressed": cap.compressed, "providers_failed": cap.failed, "offline_ok": ok,
        "offline_seconds": round(time.perf_counter() - t1, 1),
        "cpu_live_presentmon_s": round(live_cpu, 2), "cpu_etl_recorder_s": round(engine_cpu, 3),
        "live": stats(csv_live) if csv_live.exists() else None,
        "offline": stats(csv_etl) if ok else None,
    }
    (out / "etl-verify.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(json.dumps(res, indent=1))
    print(f"\nGuardado en {out / 'etl-verify.json'}")


if __name__ == "__main__":
    main()
