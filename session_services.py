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
from gm_consts import MAX_RESTOP, REACTIVE_CPU, REACTIVE_HOT_S, REHIBERNATE_S


class ServicesMixin:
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

    def _power(self) -> None:
        """Enchufado: "Máximo rendimiento" mientras dura la partida, en cualquier PC (antes dependía del modo ligero,
        que ya no va por defecto en los PCs potentes). Es un modo de energía de Windows, no un plan instalado: se
        apunta antes y se devuelve al acabar, también tras un corte de luz. En batería no: un portátil en batería se
        calienta y se agota sin ganar nada (el cargador es lo que da la potencia)."""
        if not native.on_ac_power():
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

    def _cpu_awake(self) -> None:
        """«CPU siempre despierta» (opcional): los núcleos no duermen mientras dura la partida. Despertar uno cuesta
        unos 22 µs; sin reposo, 2. Medido en un i5-12600KF con un banco sintético (ZDGE Forge, 12-2026, n = 6, repetido):
        los FPS medios no cambian, 1 % bajo +3 a 4 % y 0,1 % bajo +11 a 12 %. A cambio, +13 W jugando y +38 W en el
        escritorio: por eso solo durante la partida. En portátiles no: ese calor le quita frecuencia al procesador."""
        if not self.cpu_awake:
            return
        if self.hw.get("battery"):
            self._act("cpu_awake_laptop")
            return
        plan = native.active_plan()
        prev = native.idle_disabled(plan) if plan else None
        if prev is None or prev == 1:
            return  # este Windows no tiene el ajuste, o ya lo tenías puesto tú: no es nuestro
        path = self.data_dir / "cpu_awake.json"
        with contextlib.suppress(OSError):
            paths.write_state(path, {"plan": plan, "prev": prev}, flush=True)  # antes del cambio: vale tras un corte de luz
            if native.set_idle_disabled(plan, 1):
                self._act("cpu_awake")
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
