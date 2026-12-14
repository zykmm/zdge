"""La sesión: análisis e informe al terminar la partida (mixin de gamemode.Session). GPL-3.0-only."""
import contextlib
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil

import audit
import bench
import culprit
import dpc
import frametrace
import irq
import native
import overlayfix
import pacing
import paths
import summary
from audit import is_third_party
from gm_consts import HOSTILE_CPU, HOSTILE_CTX, MAX_RESTOP, NORMAL
from journal import _open, _try


def _cpu_snapshot() -> dict:
    """{(pid, create_time): (nombre, cpu s, cambios de contexto)} de todo el sistema sin abrir ningún proceso."""
    return {(p.pid, p.ctime): (p.name, p.cpu, p.ctx) for p in native.procs().values() if p.pid}


def compress_later(reports: Path, files: list[Path] | None = None) -> None:
    """Comprime las capturas de PresentMon (~250 MB por hora de juego en CSV, ~6 veces menos comprimidas y sin perder
    ningún dato) en otro proceso con prioridad mínima y sin ventana: no compite con el juego ni retrasa al vigilante."""
    with contextlib.suppress(OSError):
        subprocess.Popen([sys.executable, str(Path(__file__).with_name("zdge.py")), "compress", "--dir", str(reports),
                          *map(str, files or [])],
                         cwd=Path(__file__).parent, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=subprocess.CREATE_NO_WINDOW | subprocess.IDLE_PRIORITY_CLASS)


def _analysis_boost():
    """El motor vive con prioridad baja, EcoQoS y en los núcleos de fondo para no molestar al juego. Al cerrarlo ya no
    hay a quién molestar: el análisis (y PresentMon/tracerpt, que heredan la afinidad) usa todo el PC. Devuelve la
    función que lo deja como estaba."""
    me = psutil.Process()
    with contextlib.suppress(psutil.Error, OSError):
        prev = me.cpu_affinity(), me.nice()
        _try(me.cpu_affinity, list(range(psutil.cpu_count())))
        _try(me.nice, NORMAL)
        native.set_eco_qos(me.pid, False)

        def undo() -> None:
            if undo in _BOOST:
                _BOOST.remove(undo)
                _try(me.cpu_affinity, prev[0])
                _try(me.nice, prev[1])
                native.set_eco_qos(me.pid, True)
        _BOOST.append(undo)
        return undo
    return lambda: None


_ANALYSIS = threading.Lock()


_BOOST: list = []  # el «a toda velocidad» del análisis en curso: se quita en cuanto empieza otro juego


def calm_down() -> None:
    """Empieza un juego con un análisis aún en marcha: el motor vuelve ya a sus núcleos de fondo y prioridad baja."""
    for undo in list(_BOOST):
        undo()


class ReportMixin:
    def _card(self) -> None:
        """La tarjeta de unos segundos (ZDGE.exe --card): enseña lo que se va haciendo, leyendo activity.jsonl. Si ZDGE
        trabaja y no lo enseña, parece que no hace nada. No roba el foco al juego y se cierra sola."""
        app = Path(__file__).resolve().parent / "ZDGE.exe"
        if os.environ.get("ZDGE_NO_CARD") or not app.is_file():
            return
        with contextlib.suppress(OSError):
            # el pid del juego: la tarjeta se coloca arriba al centro de SU ventana (o de su monitor si se minimiza)
            subprocess.Popen([str(app), "--card", str(self.activity_path), f"{time.time() - 1:.3f}", str(self.game.pid)],
                             cwd=str(app.parent), close_fds=True, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _finish_boosted(self, n: int, pending: dict) -> str:
        with _ANALYSIS:  # una partida detrás de otra: los análisis van de uno en uno
            # sin juego abierto el análisis va a toda velocidad; luego, discreto otra vez (y antes si empieza otro juego)
            boost = (lambda: None) if self.game.is_running() else _analysis_boost()
            try:
                return self._finish(n, pending)
            finally:
                boost()

    def _finish_quietly(self, n: int, pending: dict) -> None:
        try:
            print(self._finish_boosted(n, pending))
        except Exception as e:  # el informe puede fallar; lo importante (restaurar) ya está hecho
            print(f"[!] El informe de la sesión falló: {e!r}")
        finally:
            if cb := getattr(self, "on_done", None):
                with paths.logged("gamemode._finish_quietly"):
                    cb()

    def _finish(self, n: int, pending: dict) -> str:
        """Lo que va tras restaurar: primero lo que hace aparecer la sesión (los FPS) y se guarda; después, lo lento
        (servicios, DPC con tracerpt, interrupciones de la GPU), que completa la sesión ya guardada."""
        if self.game_nice is not None and self.touch and self.game.is_running():  # Ctrl+C con el juego abierto
            with contextlib.suppress(OSError, ValueError, psutil.Error):
                if (h := _open(self.game.pid, self.game.create_time())) is not None:
                    _try(h.nice, self.game_nice)
                    native.set_eco_qos(self.game.pid, False)
        report, m = self._report(), None
        etw_ok = False
        if self.etw:
            self.etw_stats = self.etw.stop()
            etl = self.etw.etl
            self._act("frames_analyze")
            etw_ok = frametrace.analyze(self.pm_exe, etl, self.game.pid, self.pm_csv)
            if etw_ok or not etl.exists():
                etl.unlink(missing_ok=True)
                paths.drop_state(self.trace_journal)
            else:
                report += f"\nFRAMES · PresentMon no pudo leer {etl.name} (se conserva para revisarlo)"
            lost = (self.etw_stats or {}).get("events_lost", 0) + (self.etw_stats or {}).get("log_buffers_lost", 0)
            if lost:
                report += f"\nFRAMES · ETW perdió {lost} eventos/búferes: la captura puede tener huecos"
        if self.pm or etw_ok:
            if self.pm:
                with contextlib.suppress(subprocess.TimeoutExpired):
                    self.pm.wait(timeout=15)  # --terminate_on_proc_exit: tarda unos segundos en notar el cierre
                if self.pm.poll() is None:
                    self.pm.terminate()
                    with contextlib.suppress(subprocess.TimeoutExpired):
                        self.pm.wait(timeout=10)  # hasta que muere, el CSV sigue bloqueado
                # PresentMon muerto a la fuerza deja su sesión ETW abierta: sin pararla, las siguientes capturas
                # pierden todos sus eventos
                with paths.logged("gamemode._finish"):
                    if (left := frametrace.stop_orphans()) is not None:
                        print(f"[frames] sesión de PresentMon que quedó abierta, parada ({left['events_lost']} eventos perdidos)")
            try:
                pm_info: dict = {}
                ft, modes, busy = bench.load_frames(self.pm_csv, pm_info)
                neck = pacing.bottleneck(busy)
                segs = bench.match_segments(self.game_name, self.game_exe, self.pm_csv.name, ft)  # log del juego
                away = getattr(self, "away", [])  # ratos con el juego detrás (Alt+Tab): no cuentan
                m, total = bench.analyze(ft, self.game_name, segs, away)
                cut = bench.without_away(ft, segs, away)
                play = ([x for g in bench.by_segments(ft, cut) for x in g] if cut else ft)
                away_txt = f" · con el juego detrás (Alt+Tab), quitado: {m['away_s']} s" if m.get("away_s") else ""
                pace = pacing.analyze(play, native.refresh_rate(), self.game_name)
                m["pacing"] = {k: v for k, v in pace.items() if k != "where"} | {"bottleneck": neck}
                report += (f"\nFRAMES (partida{' según el log del juego' if segs else ''}, {m['seconds'] / 60:.1f} min) · avg {m['avg_fps']} FPS · 1 % low {m['p1_low']}"
                           f" · 0.1 % low {m['p01_low']} · stutter {m['stutter_per_min']}/min"
                           f"\n       {m['matches']} partida(s) · FPS por fase: {bench.fmt_phases(m['phases']) or '-'}"
                           f"\n       pausas/cargas quitadas: {m['pauses']} ({m['pause_s']} s)"
                           f"{away_txt}"
                           f"{'' if m['valid'] else ' · sesión demasiado corta: no se usa como referencia'}"
                           f"\n       (sesión entera con lobby y cargas: avg {total['avg_fps']} FPS) · {self.pm_csv.name}"
                           f"\n{pacing.render(pace, modes)}"
                           f"{chr(10) + pacing.render_bottleneck(neck) if neck else ''}")
                with paths.logged("gamemode._finish"):  # ¿se ve el overlay encima de este juego? (lo medido)
                    overlayfix.record(self.data_dir, self.game_name, self.game_exe, modes, pm_info.get("runtime"),
                                      self.osd_seen, m.get("avg_fps") if m.get("valid") else None)
                    if overlayfix.after_match(self.data_dir, self.game_name) == "failed":
                        report += "\nOVERLAY · el cambio para verlo encima no sirvió en este juego (sigue en exclusiva): deshecho"
                    paths.drop_state(self.data_dir / "present_live.json")
                if self.culprit:
                    spans = culprit.stutter_spans(bench.load_timeline(self.pm_csv, self.pm_t0))
                    res = culprit.analyze(self.culprit.samples, spans)
                    # no llamarlo `irq`: taparía el módulo irq y irq.tune_on_session() fallaba más abajo
                    irq_sum = culprit.irq_summary(self.culprit.irq_cpu, time.time() - self.t0, self.game_cpus)
                    m["culprits"], m["irq"] = res["culprits"], irq_sum
                    if txt := culprit.render(res, irq_sum, self.game_cpus, self.bg_cpus != self.all_cpus):
                        report += "\n" + txt
            except (OSError, ValueError) as e:
                report += f"\nFRAMES · sin datos ({e})"
        report += f"\nCPU · límite de rendimiento mínimo {self.perf_min:.0f} % {'<- THROTTLING' if self.perf_min < 100 else ''}"
        if self.restopped:
            report += "\nSERVICIOS que Windows volvió a arrancar durante la partida (parados otra vez): " + ", ".join(
                f"{k} x{v}" for k, v in sorted(self.restopped.items()))
        if self.gave_up:
            report += f"\n    rearrancados {MAX_RESTOP} veces, se dejaron en paz (algo los necesita): {', '.join(self.gave_up)}"
        if self.reacted:
            report += "\nSERVICIOS hibernados porque gastaban CPU durante la partida: " + ", ".join(self.reacted)
        if self.svc_skipped:
            report += "\nSERVICIOS sin tocar a propósito: " + " · ".join(f"{k} ({v})" for k, v in self.svc_skipped.items())
        entry = {
            "ts": bench.now(), "game": self.game_name, "minutes": round((time.time() - self.t0) / 60, 1),
            "metrics": m, "perf_limit_min": round(self.perf_min), "csv": self.pm_csv.name if self.pm_csv else None,
            "provenance": bench.provenance(bench.game_version(self.game_name, self.game_exe)),
            "dpc": [], "capture": "etl" if self.etw else "live" if self.pm else None,
            "etw": self.etw_stats}
        if getattr(self, "ab", None):  # modo comparación: con ZDGE ("on") o solo medido ("off")
            entry["ab"] = self.ab
        self.avg_fps = (m or {}).get("avg_fps")
        sessions = self.data_dir / "sessions.jsonl"
        bench.record(sessions, entry)  # desde aquí la partida ya sale en la interfaz
        self._act("saved", self.game_name)
        with paths.logged("gamemode._finish"):  # el resumen te llega solo: mientras juegas no abres ZDGE
            if getattr(self, "notify", True):
                summary.notify_session(entry, sessions, Path(__file__).resolve().parent)
        woke = list(getattr(self, "woke", []) or []) + audit.wake(self.svc_path)  # el reintento, si algo faltó
        self._act("restore", processes=n, services=len(woke), pending_processes=len(pending))
        report += (f"\n[-] Sistema restaurado: {n} procesos devueltos a su estado original"
                   f"{', servicios reanudados: ' + ', '.join(woke) if woke else ''}.")
        dpc_rows = self._dpc_finish()
        if dpc_rows:
            report += "\n" + dpc.render(dpc_rows)
            entry["dpc"] = dpc_rows[:8]
            with contextlib.suppress(OSError, ValueError):
                bench.update_session(sessions, entry)
        if native.is_admin():  # `zdge irq --tune-gpu`: esta partida cuenta como benchmark de la opción a prueba
            with contextlib.suppress(OSError, ValueError, KeyError):
                if msg := irq.tune_on_session(self.data_dir / "irq_tune.json", self.data_dir / "irq_backup.json",
                                              entry, psutil.boot_time(), time.time()):
                    kind, _, cpu = msg.partition(":")
                    self._act("irq_" + kind, cpu=cpu)
                    report += f"\nINTERRUPCIONES GPU · {'probando CPU ' + cpu + ' (reinicia)' if kind == 'next' else 'elegida: ' + cpu}"
        self.report_dir.mkdir(parents=True, exist_ok=True)
        (self.report_dir / time.strftime("session-%Y%m%d-%H%M%S.txt")).write_text(report, encoding="utf-8")
        if self.pm_csv and self.pm_csv.exists():
            compress_later(self.report_dir, [self.pm_csv])
        return report

    def _kernel_start(self) -> None:
        with contextlib.suppress(OSError):
            self.kmods, self.k0 = native.kernel_modules(), native.process_threads(4)

    def _kernel_lines(self, dur: float) -> list[str]:
        """System (pid 4) es kernel: ¿qué driver? Sus hilos por módulo de inicio. Sin admin Windows oculta las
        direcciones y no se atribuye nada (mejor eso que culpar a ntoskrnl de todo)."""
        if not self.k0:
            return []
        try:
            by = native.kernel_cpu_by_driver(self.k0, native.process_threads(4), self.kmods)
        except OSError:
            return []
        if not by:
            return ["  KERNEL (System) · sin atribución: Windows oculta las direcciones (ejecuta ZDGE como admin)"]
        top = sorted(by.items(), key=lambda kv: -kv[1][0])[:6]
        return ["  KERNEL (System, por driver): " + " · ".join(
            f"{n} {100 * cpu / dur:.1f} % ({cs / dur:.0f} ctx/s)" for n, (cpu, cs) in top if cpu > 0)]

    def _report(self) -> str:
        # shortcut: no mide procesos que murieron durante la partida; si hiciera falta, muestrear en refresh()
        dur = max(time.time() - self.t0, 1.0)
        svc = audit.service_pids()
        rows = []
        for (pid, ct), (name, cpu, ctx) in _cpu_snapshot().items():
            if pid not in (self.game.pid, self.pm.pid if self.pm else None, os.getpid()):  # ni el juego ni ZDGE
                _, cpu0, ctx0 = self.cpu0.get((pid, ct), (name, 0.0, 0))
                if pid in svc:  # "svchost.exe" no dice nada; "svchost.exe [WSearch]" sí
                    name = f"{name} [{','.join(svc[pid][:3])}]"
                # max(0): el total de un proceso baja si mueren hilos con muchos cambios de contexto
                rows.append(((cpu - cpu0) / dur, max(0.0, (ctx - ctx0) / dur), name, pid))
        rows.sort(reverse=True)
        L = [f"TELEMETRÍA · {self.game_name} · {dur / 60:.1f} min",
             "  CPU (% de 1 núcleo)    ctx/s   proceso"]
        for cpu, ctx, name, pid in rows[:20]:
            flag = ""
            if cpu > HOSTILE_CPU or ctx > HOSTILE_CTX:
                rec = self.touched.get(pid)
                if rec and rec.get("confined"):
                    flag = "  <- voz: movido a CPUs de fondo (no se congela)"
                elif name.lower() in self.win_bg:
                    flag = f"  <- mantenimiento de Windows: {'aislado' if rec else 'NO se pudo aislar (¿admin?)'}"
                elif pid in svc:
                    flag = "  <- candidato a 'hibernate_services'"
                else:  # solo lo que se puede congelar sin romper Windows (System, dwm, csrss: nunca)
                    if exe := native.image_path(pid):  # sin abrir el proceso
                        if is_third_party(exe):
                            base = os.path.basename(exe).lower()
                            flag = ("  <- protegido (launcher/voz/antitrampas)" if any(s in base for s in self.never)
                                    else "  <- hostil: candidato a 'suspend'")
            L.append(f"  {100 * cpu:8.2f} %   {ctx:10.0f}   {name} (pid {pid}){flag}")
        return "\n".join(L + self._kernel_lines(dur))
