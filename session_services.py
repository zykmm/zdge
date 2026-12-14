"""La sesión: servicios, energía, reloj, memoria y DPC (mixin de gamemode.Session). GPL-3.0-only."""
import contextlib
import json
import subprocess
import threading
import time

import psutil

import audit
import dpc
import native
import paths
from gm_consts import (MAX_RESTOP, REACTIVE_CPU, REACTIVE_HOT_S, REHIBERNATE_S,
                       TRIM_LOW_FRACTION, TRIM_LOW_MIN_MB, TRIM_MIN_MB)
from journal import _open


class ServicesMixin:
    def _purge_if_low(self) -> None:
        """Vacía la caché Standby solo cuando hace falta: con mucha caché (standby_list_mb) Y poca memoria libre de
        verdad (standby_free_below_mb). Vaciarla con RAM de sobra no da FPS: obliga a leer otra vez del disco lo que
        el juego tenía en caché. Como mucho una vez cada 30 s; mirarlo es una llamada al kernel."""
        if not self.purge or time.monotonic() - getattr(self, "_purged_at", -1e9) < 30:
            return
        lists = native.memory_lists()
        if lists is None:
            return
        free, standby = lists
        if free >= self.cfg_purge_free or standby < self.cfg_purge_list:
            return
        self._purged_at = time.monotonic()
        if native.purge_standby_list():
            after = native.memory_lists() or lists
            self._act("ram", mb=max(0, after[0] - free))

    def _trim_if_low(self) -> None:
        """Modo ligero: vacía la RAM de lo apartado solo cuando el juego la necesita."""
        if not self.to_trim:
            return
        vm = psutil.virtual_memory()
        if vm.available >= max(TRIM_LOW_MIN_MB * 2**20, vm.total * TRIM_LOW_FRACTION):
            return
        n0 = self.trimmed_n
        table = native.procs()
        for pid in sorted(self.to_trim):
            rec = self.touched.get(pid)
            with contextlib.suppress(psutil.Error, OSError):
                if rec and (p := _open(pid, rec["ctime"], table)) is not None:
                    self._trim(p)
        self.to_trim.clear()
        if self.trimmed_n > n0:
            self._act("trim", n=self.trimmed_n, mb=self.trimmed_mb)

    def _dpc_plan(self) -> None:
        """DPC/ISR por driver: 20 s de ETW al minuto de empezar. Solo con Administrador (el motor lo es)."""
        self.dpc_cap, self.dpc_t0, self.dpc_timers = None, 0.0, []
        if not native.is_admin() or not self.cfg_dpc:
            return
        self.dpc_cap = dpc.Capture(self.report_dir / "dpc.etl")
        t = threading.Timer(self.DPC_DELAY_S, self._dpc_start)
        t.daemon = True
        t.start()
        self.dpc_timers.append(t)

    def _dpc_start(self) -> None:
        if self.dpc_cap and self.dpc_cap.start():
            self.dpc_t0 = time.time()
            t = threading.Timer(self.DPC_SECONDS, self.dpc_cap.stop)
            t.daemon = True
            t.start()
            self.dpc_timers.append(t)

    def _dpc_finish(self) -> list[dict] | None:
        for t in getattr(self, "dpc_timers", []):
            t.cancel()
        if not getattr(self, "dpc_cap", None):
            return None
        self.dpc_cap.stop()
        if not self.dpc_t0:
            return None
        secs = min(self.DPC_SECONDS, max(0.5, time.time() - self.dpc_t0))
        with contextlib.suppress(OSError, ValueError, subprocess.SubprocessError):
            return dpc.analyze(self.dpc_cap.etl, secs)
        return None

    def _prio_at_launch(self) -> None:
        """Juegos que no se tocan (antitrampas): la prioridad alta la pone Windows al abrirlo la próxima vez
        (PerfOptions), sin abrir su proceso. Se apunta para quitarla al desinstalar."""
        if not native.is_admin():
            return
        exe = self.game_name.lower()
        log = self.data_dir / "ifeo.json"
        try:
            mine = set(paths.read_state(log, []))
        except (paths.Untrusted, OSError, ValueError):
            mine = set()
        if native.ifeo_get(exe) is not None:
            if exe in mine and self.game.base_priority() == 10:  # ABOVE_NORMAL, leída del sistema
                self._act("prio_launch", self.game_name)
            return  # ya estaba (nuestra o puesta por quien juega): no se cambia
        if native.ifeo_priority(exe, native.IFEO_ABOVE_NORMAL):
            paths.write_state(log, sorted(mine | {exe}), flush=True)
            self._act("prio_next", self.game_name)

    def _timer(self) -> None:
        """La resolución del reloj que eligió `zdge bench --timer --apply`, solo mientras dura la partida."""
        self.timer_ms = None
        with contextlib.suppress(OSError, ValueError, KeyError):
            ms = float(json.loads((self.data_dir / "timer.json").read_text(encoding="utf-8"))["ms"])
            self.timer_ms = native.set_timer_resolution(ms)
            self._act("timer", ms=round(self.timer_ms, 3), glob=bool(native.timer_global()))

    def _laptop(self) -> None:
        """Portátiles: lo que más FPS cuesta no es el software de fondo, es jugar con la GPU integrada o sin cargador."""
        if len(native.gpus()) >= 2 and self.game_exe:
            log = self.data_dir / "gpu_prefs.json"  # lo que ZDGE eligió, para quitarlo al desinstalar
            with contextlib.suppress(OSError, ValueError):
                mine = list(paths.read_state(log, []))
                if self.game_exe not in mine:
                    paths.write_state(log, mine + [self.game_exe])
            with contextlib.suppress(OSError):
                if native.prefer_fast_gpu(self.game_exe):
                    self._act("gpu_pref", self.game_name)  # vale desde la próxima vez que se abra el juego
        if self.hw.get("battery") and not native.on_ac_power():
            self._act("battery")

    def _trim(self, p: psutil.Process) -> None:
        """Modo ligero: la RAM de las apps apartadas pasa al juego (se les devuelve sola si la vuelven a usar)."""
        try:
            before = p.memory_info().rss
            if before < TRIM_MIN_MB * 2**20 or not native.trim_working_set(p.pid):
                return
            self.trimmed_mb += max(0, before - p.memory_info().rss) // 2**20
            self.trimmed_n += 1
        except (psutil.Error, OSError):
            pass

    def _power(self) -> None:
        """Modo ligero o portátil enchufado: "Máximo rendimiento" mientras dura la partida. En batería no: un portátil
        modesto en batería se calienta y se agota sin ganar nada (el cargador es lo que da la potencia)."""
        if not (self.light or self.hw.get("battery")) or not native.on_ac_power():
            return
        prev = native.power_mode()
        if prev is None or prev == native.BEST_PERFORMANCE:
            return
        path = self.data_dir / "power_mode.json"
        with contextlib.suppress(OSError):
            paths.write_state(path, {"prev": prev}, flush=True)  # un corte de luz no puede dejar el plan cambiado
            if native.set_power_mode(native.BEST_PERFORMANCE):
                self._act("power")
            else:
                paths.drop_state(path)

    def _hibernate_first(self) -> None:
        self.hibernated = True
        self.next_hibernate = time.time() + REHIBERNATE_S
        # uno a uno (hibernate() fusiona con lo ya parado) para que la interfaz vea avanzar la barra
        stopped, failed, n = [], [], len(self.hibernate)
        for i, name in enumerate(self.hibernate, 1):
            self._act("svc_try", name, i=i, n=n)
            s, f = audit.hibernate([name], self.svc_path, self.svc_skipped)
            stopped += s
            failed += f
            self._act("svc", name, i=i, n=n, result="stopped" if s else "failed" if f else
                      "skipped" if name in self.svc_skipped else "idle", why=self.svc_skipped.get(name))
        self._status()
        if stopped or failed:
            print(f"[+] Servicios de Windows hibernados: {', '.join(stopped) or '-'}"
                  f"{' · no se pudieron parar: ' + ', '.join(failed) if failed else ''}")
        if self.svc_skipped:
            print("    Sin tocar: " + " · ".join(f"{k} ({v})" for k, v in self.svc_skipped.items()))

    def _services(self) -> None:
        now = time.time()
        if not self.hibernated:
            if now >= self.ready_at:
                self._hibernate_first()
        elif now >= self.next_hibernate:
            self.next_hibernate = now + REHIBERNATE_S
            names = [n for n in self.hibernate if self.restopped.get(n, 0) < MAX_RESTOP]
            stopped, _ = audit.hibernate(names, self.svc_path)  # fusiona con los ya parados: wake() los arranca
            for n in stopped:
                self.restopped[n] = self.restopped.get(n, 0) + 1
                if self.restopped[n] >= MAX_RESTOP:
                    self.gave_up.append(n)
        self._reactive(now)

    def _reactive(self, now: float) -> None:
        """Para StorSvc/CDPSvc solo si gastan CPU de verdad. Si comparten svchost con otros, no se puede atribuir."""
        for name in self.reactive:
            if name in self.reacted:
                continue
            try:
                svc = psutil.win_service_get(name)
                pid = svc.pid()
                if not pid or svc.status() != "running":
                    self.react.pop(name, None)
                    continue
                if (name, pid) not in self.react_alone:  # enumerar servicios es caro: una vez por pid
                    self.react_alone[(name, pid)] = len(audit.service_pids().get(pid, [])) <= 1
                if not self.react_alone[(name, pid)]:
                    continue
                q = native.procs().get(pid)
                if q is None:
                    continue
                cpu = q.cpu
            except (psutil.Error, OSError):
                continue
            t0, cpu0, hot = self.react.get(name, (now, cpu, 0.0))
            busy = now > t0 and (cpu - cpu0) / (now - t0) > REACTIVE_CPU
            hot = (hot or t0) if busy else 0.0
            self.react[name] = (now, cpu, hot)
            if hot and now - hot >= REACTIVE_HOT_S:
                stopped, _ = audit.hibernate([name], self.svc_path, self.svc_skipped)
                if stopped:
                    self.reacted.append(name)
                    self._act("svc_hot", name)
                    print(f"[+] {name} gastaba CPU durante la partida: hibernado hasta que cierres el juego")
