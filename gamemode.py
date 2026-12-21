"""Modo juego: el juego usa todos los núcleos; el software de terceros confinado en 4 dimensiones
(núcleos E, EcoQoS, prioridad de memoria y de E/S); procesos marcados congelados en RAM; telemetría
por proceso, throttling y frametimes. Todo se revierte al cerrar el juego."""
import contextlib
import glob
import json
import ntpath
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil

import audit
import bench
import compare
import rules
import culprit
import dpc
import frametrace
import games
import livefps
import migrate
import native
import overlayfix
import pacing
import retire
import sensors
import summary
import paths
from audit import is_third_party
from gm_consts import *  # noqa: F401,F403 (las constantes siguen en gamemode.X)
from gm_consts import _GENERIC  # noqa: F401
from journal import _STUCK, STUCK_TRIES, _open, _set_aside, _try, restore_file, restore_power, restore_state, unblock  # noqa: F401
from light import (_listening_pids, _open_app_paths, _service_dir, _third_party_service, allowed_services,  # noqa: F401
                   light_reasons, light_services)
from session_osd import OsdHotkey, OsdMixin
from session_report import (_ANALYSIS, _BOOST, ReportMixin, _analysis_boost, _cpu_snapshot, calm_down,  # noqa: F401
                            compress_later)
from session_services import ServicesMixin


def split_cpus(eff: dict[int, int]) -> tuple[list[int], list[int]]:
    """(cpus_juego, cpus_fondo) a partir de {cpu: EfficiencyClass}."""
    cpus, top = sorted(eff), max(eff.values())
    fast, slow = [c for c in cpus if eff[c] == top], [c for c in cpus if eff[c] != top]
    if slow:
        return fast, slow
    return cpus, cpus  # CPU no híbrida (incluye AMD X3D): nadie pierde núcleos; el fondo solo baja de prioridad


def resolve_cpus(cfg: dict) -> tuple[list[int], list[int]]:
    game, bg = cfg.get("game_cpus") or [], cfg.get("background_cpus") or []
    if game and bg and sorted(game + bg) == list(range(psutil.cpu_count())):  # calibrada en ESTA PC (no en otra)
        return game, bg
    return split_cpus(native.cpu_efficiency_classes())


def eligible(p, never: list[str], skip_pids: set[int], lib: games.Library, exe: str | None = None) -> bool:
    """Solo software de terceros (fuera de %SystemRoot%), nunca antitrampas/protegidos ni nosotros mismos.
    La ruta se lee del sistema (native.image_path), sin abrir el proceso."""
    if p.pid in skip_pids or p.pid == os.getpid():
        return False
    exe = exe if exe is not None else native.image_path(p.pid)
    if not exe:
        return False
    name = os.path.basename(exe).lower()
    return is_third_party(exe) and not lib.owns(exe) and not any(s in name for s in never)


def poll_seconds(cfg: dict) -> float:
    """Cada cuánto mira si hay juego: entre 0,5 s (más rápido gasta CPU sin detectar antes) y 30 s. Un config.json
    roto (texto, 0, negativo) no deja al motor en un bucle sin pausa ni lo tumba."""
    try:
        v = float(cfg.get("poll_seconds", 2))
    except (TypeError, ValueError):
        return 2.0
    return 2.0 if v != v else min(30.0, max(0.5, v))


def never_list(cfg: dict) -> list[str]:
    return [s.lower() for s in cfg["never_touch"] + games.PROTECT]


class Session(ServicesMixin, OsdMixin, ReportMixin):
    def __init__(self, game: native.Ref, cfg: dict, bg_cpus, data_dir: Path):
        if any(paths.state_exists(data_dir / name) for name in ("session_state.json", "power_mode.json")):
            raise RuntimeError("Restauración pendiente: no se sobrescribe el respaldo de otra sesión.")
        # El juego NUNCA se abre (OpenProcess) salvo que esté en touch_game: native.Ref lee nombre, ruta y hora de
        # creación del sistema. Así ni la detección ni la sesión tocan el proceso de un juego con antitrampas.
        self.game, self.game_name = game, game.name()
        self.game_exe = game.exe()  # ahora: al generar el informe el proceso ya no existe
        self.bg_cpus, self.lib = bg_cpus, games.Library(cfg, data_dir / "learned_games.json")
        # Con antitrampas no se toca el juego; solo los de esta lista, que no tienen
        self.touch = self.game_name.lower() in {t.lower() for t in cfg.get("touch_game", [])}
        # modo comparación, partida "sin ZDGE": solo se mide (compare.MEASURE_ONLY); nada del PC cambia
        self.measure_only, self.ab = bool(cfg.get("measure_only")), None
        self.hw = native.hardware()
        self.light = light_reasons(cfg, self.hw)
        # Ni se vacía la caché Standby ni se saca a las apps de la RAM (EmptyWorkingSet): las dos cosas obligan a
        # releer del disco en plena partida y Windows ya recorta solo cuando hay presión de memoria. Era un mito de
        # la época de ISLC (un fallo de Windows 10 1803), sin ninguna ganancia medida.
        self.game_nice = None
        # la traza DPC corre DENTRO de la partida: en el modo comparación contaminaría las dos condiciones
        self.cfg_dpc = cfg.get("dpc_trace", True) and not cfg.get("compare") and not cfg.get("measure_only")
        self.all_cpus = list(range(psutil.cpu_count()))
        self.never = never_list(cfg)
        self.suspend = {s.lower() for s in cfg["suspend"]}
        self.hibernate = allowed_services(cfg.get("hibernate_services", HIBERNATE_SAFE))
        if cfg.get("aggressive_services") or self.light:
            self.hibernate += [s for s in allowed_services(cfg.get("hibernate_aggressive", HIBERNATE_AGGRESSIVE))
                               if s not in self.hibernate]
        self.svc_dirs: dict[str, str] = {}  # servicio de terceros pausado -> carpeta de su app
        if self.light:
            self.hibernate += [s for s in LIGHT_WINDOWS + light_services(cfg, self.svc_dirs) if s not in self.hibernate]
        self.access_keys: list[str] = []
        # Primer plano: lo aislado vuelve a ir a toda velocidad mientras lo usas (Alt+Tab, abrir una app) y se aparta
        # otra vez al volver al juego. Lo que arranca mientras estás fuera del juego espera a que vuelvas.
        self.front: bool | None = None
        # tramos con el juego detrás (Alt+Tab, otra ventana encima), en ms desde que empezó la captura de frames: muchos
        # juegos se limitan solos a 30 FPS en segundo plano y eso no es cómo va el juego; el análisis los quita
        self.away: list[list] = []
        self.released: set[int] = set()
        self.deferred: dict[tuple[int, float], str] = {}
        self.reactive = [s for s in allowed_services(cfg.get("reactive_services", REACTIVE)) if s not in self.hibernate]
        self.react: dict[str, tuple[float, float, float]] = {}  # servicio -> (t, cpu, desde cuándo está caliente)
        self.reacted: list[str] = []
        self.react_alone: dict[tuple[str, int], bool] = {}
        self.svc_skipped: dict[str, str] = {}
        self.gave_up: list[str] = []
        self.hibernated = False
        self.ready_at = (game.create_time() or time.time()) + ANTICHEAT_GRACE_S
        self.later: dict[int, bool] = {}  # pid -> auto: apps que se congelarán al pasar ready_at
        self.svc_path = data_dir / "hibernated_services.json"
        self.confine = [c.lower() for c in cfg.get("confine", CONFINE)]
        self.win_bg = {n.lower() for n in cfg.get("windows_background", WINDOWS_BACKGROUND)}
        self.restopped: dict[str, int] = {}
        self.next_hibernate = time.time() + REHIBERNATE_S
        self.k0, self.kmods = {}, []
        self.data_dir = data_dir
        self.state_path, self.report_dir = data_dir / "session_state.json", data_dir / "reports"
        self.touched, self.seen = {}, set()
        self.t0 = time.time()
        self.cpu0 = {}
        self.pm, self.pm_csv = None, None
        self.etw, self.etw_stats = None, None  # captura de frames por .etl (juegos con antitrampas)
        self.trace_journal = data_dir / "frames_trace.json"
        self.live, self.live_retry = None, 0.0  # FPS en directo (livefps) mientras el monitor de la app lo pide
        self.osd, self.osd_proc, self.osd_cfg, self.osd_read = None, None, {"on": False}, 0.0  # overlay en el juego
        self.osd_hidden = False  # el juego va en pantalla completa exclusiva: el overlay no se lanza
        self.osd_lock, self.hotkey = threading.Lock(), None  # Ctrl+Mayús+O (OsdHotkey) llega desde su propio hilo
        # el modo de presentación medido (¿se ve el overlay encima?): en directo desde la cola del CSV de PresentMon
        self.osd_seen, self.present_hdr, self.present_next = False, None, 0.0
        self.perf, self.perf_min = None, 100.0
        self.culprit, self.pm_t0 = None, 0.0
        self.isolate = cfg.get("isolate", True)  # la interfaz puede apagar el aislamiento del fondo
        # data/activity.jsonl: lo que va haciendo la sesión, paso a paso, para que la interfaz lo enseñe en directo
        self.activity_path = data_dir / "activity.jsonl"
        with contextlib.suppress(OSError):
            self.activity_path.parent.mkdir(parents=True, exist_ok=True)
            self.activity_path.write_text("", encoding="utf-8")
        _ACTIVITY[str(self.activity_path)] = self  # el análisis de la partida anterior ya no escribe en este archivo
        self.game_cpus = [c for c in self.all_cpus if c not in bg_cpus] or self.all_cpus
        # CPU Sets en vez de afinidad dura (ThreadPilot, Game Optimizer): Windows no rompe a las apps que leen su
        # máscara y los hilos que eligen sus propios núcleos los conservan. Si falla, afinidad como antes.
        self.set_ids = None
        if cfg.get("cpu_sets", True) and list(bg_cpus) != self.all_cpus:
            with contextlib.suppress(OSError, KeyError):
                ids = native.cpu_set_ids()
                self.set_ids = [ids[c] for c in bg_cpus]

    def _act(self, kind: str, name: str = "", **extra) -> None:
        if _ACTIVITY.get(str(self.activity_path), self) is not self:
            return  # ya empezó otra partida: lo que queda de esta (su análisis) no se mezcla con la tarjeta nueva
        with contextlib.suppress(OSError):
            with open(self.activity_path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"t": time.time(), "kind": kind, "name": name, **extra}) + "\n")

    def _kind(self, p: native.Proc) -> str | None:
        """'isolate' (aislamiento completo), 'confine' (solo afinidad) o None (no se toca). Se decide solo con
        nombre y ruta leídos del sistema: lo que no se va a tocar (el juego, su antitrampas) nunca se abre."""
        if p.pid in (self.game.pid, os.getpid(), 0, 4) or not self.isolate:
            return None
        name = p.name.lower()
        if name in self.win_bg:
            return "isolate"
        if any(s in name for s in self.never):
            return None
        exe = native.image_path(p.pid)
        if self.confine and any(c in name for c in self.confine):
            return "confine" if exe and is_third_party(exe) and not self.lib.owns(exe) else None
        return "isolate" if eligible(p, self.never, {self.game.pid}, self.lib, exe) else None

    def _confine(self, p: psutil.Process) -> None:
        """Solo afinidad a las CPUs de fondo: prioridad, EcoQoS y memoria intactas (la voz no se entrecorta)."""
        self._apart([(p, "confine")])

    def _isolate(self, p: psutil.Process) -> None:
        self._apart([(p, "isolate")])

    def _apart(self, todo: list) -> None:
        """Aparta varios procesos con DOS escrituras del diario en total, no dos o tres por proceso: al arrancar un
        juego aparecen decenas a la vez y cada escritura es HKLM + JSON con fsync, justo mientras el juego carga.
        Primero se apunta el estado original de todos (y la intención de congelar) y se guarda una vez; solo después
        se tocan. Un corte de luz en medio deja apuntado todo lo que se llegó a cambiar."""
        plan, self._windows = [], None  # ventanas visibles: se leen solo si hace falta, una vez por tanda
        for p, kind in todo:
            rec = None
            with contextlib.suppress(psutil.Error, OSError):
                rec = self._record_confine(p) if kind == "confine" else self._record_isolate(p)
            if rec is not None:
                self.touched[p.pid] = rec
                plan.append((p, rec, kind))
        if not plan:
            return
        self._save()  # el diario, antes del primer cambio (EcoQoS incluido)
        for p, rec, kind in plan:
            with contextlib.suppress(psutil.Error, OSError):
                if kind == "confine":
                    self._place(p, rec)
                    self._act("voice", rec["name"], pid=p.pid)
                else:
                    self._apply_isolate(p, rec)
        self._save()  # lo que de verdad quedó (una congelación que Windows no dejó hacer, por ejemplo)

    def _cpusets_before(self, p: psutil.Process, rec: dict) -> None:
        if self.set_ids and self.bg_cpus != self.all_cpus:
            rec["cpusets"] = native.get_cpu_sets(p.pid)

    def _record_confine(self, p: psutil.Process) -> dict | None:
        if self.bg_cpus == self.all_cpus:
            return None  # CPU no híbrida: no hay núcleos "de fondo" a los que mandarlo
        try:
            rec = {"ctime": p.create_time(), "name": p.name(), "affinity": p.cpu_affinity(),
                   "nice": p.nice(), "suspended": False, "io": None, "mem": None, "eco": False, "confined": True}
        except psutil.Error:
            return None
        self._cpusets_before(p, rec)
        return rec

    def _record_isolate(self, p: psutil.Process) -> dict | None:
        try:
            name = p.name()
            rec = {"ctime": p.create_time(), "name": name, "affinity": p.cpu_affinity(),
                   "nice": p.nice(), "suspended": False,
                   "io": None, "mem": native.get_memory_priority(p.pid), "eco": False}
            with contextlib.suppress(psutil.Error):
                rec["io"] = p.ionice()
        except psutil.Error:
            return None
        rec["power_throttling"] = native.get_power_throttling(p.pid)
        rec["eco"] = rec["power_throttling"] is not None
        self._cpusets_before(p, rec)
        auto = bool(self.light) and self._noise(p, name)
        if (name.lower() in self.suspend or auto) and name.lower() not in NEVER_SUSPEND:
            if time.time() < self.ready_at:
                self.later[p.pid] = auto  # se congela cuando el antitrampas ya arrancó (ANTICHEAT_GRACE_S)
            else:
                rec["suspended"], rec["auto"] = True, auto  # intención de congelar, apuntada ANTES de hacerlo
        return rec

    def _apply_isolate(self, p: psutil.Process, rec: dict) -> None:
        if self.bg_cpus != self.all_cpus:
            self._place(p, rec)
        self._lower(p, rec)
        if rec["suspended"]:
            auto = bool(rec.get("auto"))
            rec["suspended"] = _try(p.suspend)  # NtSuspendProcess: 0 % CPU, 0 despertares, la RAM queda intacta
            rec["auto"] = auto and rec["suspended"]
        self._act("frozen" if rec["suspended"] else "app", rec["name"], pid=p.pid)

    def _place(self, p: psutil.Process, rec: dict) -> None:
        """Fondo a las CPUs de fondo: CPU Sets si se puede (con el valor previo ya en el diario), si no afinidad."""
        if self.set_ids:
            if "cpusets" not in rec:  # nadie lo apuntó antes (lo apartado de nuevo al volver al juego)
                prev = native.get_cpu_sets(p.pid)
                if prev is not None:
                    rec["cpusets"] = prev
                    self._save()
            if rec.get("cpusets") is not None and native.set_cpu_sets(p.pid, self.set_ids):
                return
        _try(p.cpu_affinity, self.bg_cpus)


    def _freeze(self, p: psutil.Process, rec: dict, auto: bool) -> None:
        rec["suspended"] = True  # record recovery intent BEFORE suspension
        rec["auto"] = auto
        self._save()
        rec["suspended"] = _try(p.suspend)  # NtSuspendProcess: 0 % CPU, 0 despertares, la RAM queda intacta
        rec["auto"] = auto and rec["suspended"]

    def _freeze_later(self) -> None:
        """Lo que espera a que el antitrampas lleve ANTICHEAT_GRACE_S arrancado: ahora sí se congela."""
        if not self.later or time.time() < self.ready_at:
            return
        later, self.later = self.later, {}
        table = native.procs()
        for pid, auto in later.items():
            rec = self.touched.get(pid)
            if not rec or rec["suspended"] or rec["name"].lower() not in self.suspend and not auto:
                continue
            with contextlib.suppress(psutil.Error, OSError):
                if (p := _open(pid, rec["ctime"], table)) is not None:
                    self._freeze(p, rec, auto)
                    if rec["suspended"]:
                        self._act("frozen", rec["name"], pid=pid)

    def _lower(self, p: psutil.Process, rec: dict) -> None:
        """Prioridad de CPU, EcoQoS, memoria y E/S de fondo (los valores originales ya están en rec)."""
        if rec["nice"] in (NORMAL, ABOVE):
            # las que van en ALTA no se bajan: casi siempre es audio en directo (Voicemeeter, Equalizer APO, un
            # reproductor de música) que se subió solo para no cortarse
            _try(p.nice, BELOW)
        if rec["eco"]:
            control, state = rec["power_throttling"]
            native.set_power_throttling(p.pid, [control | 1, state | 1])
        if rec["mem"] is not None:
            native.set_memory_priority(p.pid, native.MEMORY_PRIORITY_VERY_LOW)
        if rec["io"] is not None:
            _try(p.ionice, psutil.IOPRIO_LOW)

    def _reapply(self, p: psutil.Process, rec: dict) -> None:
        """Vuelve a apartar algo que se liberó al usarlo, sin releer su estado (rec guarda el original)."""
        if self.bg_cpus != self.all_cpus:
            if not (rec.get("cpusets") is not None and self.set_ids and native.set_cpu_sets(p.pid, self.set_ids)):
                _try(p.cpu_affinity, self.bg_cpus)
        if not rec.get("confined"):
            self._lower(p, rec)

    def _game_in_front(self, table: dict) -> bool:
        """¿Estás jugando? La ventana delante es del juego (o de un proceso suyo: mismo ejecutable o hijo). Sin
        ventana en primer plano (transición, bloqueo) se mantiene lo último que se vio."""
        fg = native.foreground_pid()
        if fg:
            q = table.get(fg)
            self.front = fg == self.game.pid or (q is not None and (
                q.ppid == self.game.pid or q.name.lower() == self.game_name.lower()))
            if getattr(self, "pm_t0", 0.0):
                now = (time.perf_counter() - self.pm_t0) * 1000
                if not self.front and (not self.away or self.away[-1][1] is not None):
                    self.away.append([now, None])
                elif self.front and self.away and self.away[-1][1] is None:
                    self.away[-1][1] = now
        return True if self.front is None else self.front

    def _release_front(self, table: dict) -> None:
        """La app que tienes delante (y sus procesos: mismo ejecutable o hijos) recupera su estado original."""
        fg = native.foreground_pid()
        q = table.get(fg)
        if not fg or q is None or fg == self.game.pid or q.name.lower() == self.game_name.lower():
            return
        group, name = {fg}, q.name.lower()
        kids: dict[int, list[int]] = {}
        for c in table.values():
            kids.setdefault(c.ppid, []).append(c.pid)
        todo = [fg]
        while todo:
            for c in kids.get(todo.pop(), []):
                if c not in group and c != self.game.pid:
                    group.add(c)
                    todo.append(c)
        freed = []
        for pid, rec in list(self.touched.items()):
            if pid in self.released or rec["suspended"] or (pid not in group and rec["name"].lower() != name):
                continue
            if restore_state({pid: {**rec, "suspended": False}}):
                self.released.add(pid)
                freed.append(rec["name"])
        if freed:
            self._act("released", q.name, n=len(freed))

    def _reisolate(self, table: dict) -> None:
        """De vuelta al juego: se aparta otra vez lo liberado y lo que arrancó mientras estabas fuera."""
        for pid in list(self.released):
            rec = self.touched.get(pid)
            with contextlib.suppress(psutil.Error, OSError):
                if rec and (p := _open(pid, rec["ctime"], table)) is not None:
                    self._reapply(p, rec)
        self.released.clear()
        deferred, self.deferred, todo = self.deferred, {}, []
        for (pid, ctime), kind in deferred.items():
            with contextlib.suppress(psutil.Error, OSError):
                if (p := _open(pid, ctime, table)) is not None:
                    todo.append((p, kind))
        self._apart(todo)


    def _wake_for(self, q, table: dict) -> None:
        """Abriste una app cuyo servicio se pausó (o se iba a pausar): el servicio vuelve y ya no se toca."""
        if not self.svc_dirs:
            return
        exe = native.image_path(q.pid).lower()
        if not exe:
            return
        parent = table.get(q.ppid)
        if parent is not None and parent.name.lower() == "services.exe":
            return  # es el propio servicio (Windows lo arrancó): no es que hayas abierto su app
        for name, folder in list(self.svc_dirs.items()):
            if exe.startswith(folder):
                del self.svc_dirs[name]
                if name in self.hibernate:
                    self.hibernate.remove(name)
                if audit.wake_one(self.svc_path, name):
                    self._act("svc_back", name)

    def _noise(self, p: psutil.Process, name: str) -> bool:
        """¿Actualizador, gestor de cierres o widget que se puede pausar sin que nada lo eche de menos?"""
        low = name.lower()
        if not any(k in low for k in LIGHT_SUSPEND):
            return False
        try:
            hay = p.exe().lower()
            for g in _GENERIC:
                hay = hay.replace(g, " ")
            if any(k in hay for k in LIGHT_KEEP):
                return False  # el actualizador de Steam, Epic, Riot, los drivers... se deja
            if getattr(self, "_windows", None) is None:
                self._windows = native.window_pids()  # una vez por vuelta, y solo si hay un candidato
            if p.pid in self._windows:
                return False  # tiene una ventana visible: congelado colgaría a quien le mande un mensaje
            table, pid, seen = native.procs(), p.pid, set()
            while (q := table.get(pid)) is not None and q.ppid and q.ppid not in seen:
                seen.add(q.ppid)  # el gestor de cierres del juego (o de su launcher) nunca; sin abrir a los padres
                if q.ppid == self.game.pid:
                    return False
                pid = q.ppid
        except psutil.Error:
            return False
        return True

    DPC_DELAY_S, DPC_SECONDS = 60, 20  # en plena partida (no en la carga) y lo justo para que el .etl sea pequeño


    def set_suspend(self, names) -> tuple[int, int]:
        """La lista de "Pausar mientras juegas" cambió en plena partida: reanuda lo quitado y pausa lo añadido."""
        if getattr(self, "measure_only", False) or getattr(self, "rule", {}).get("freeze") is False:
            return 0, 0  # partida «sin ZDGE» del modo comparación, o este juego tiene «Pausar apps» apagado  # partida "sin ZDGE" del modo comparación: no se congela nada
        self.suspend = {s.lower() for s in names}
        resumed = paused = 0
        attempted = False
        for pid, r in self.touched.items():
            want = (r["name"].lower() in self.suspend or r.get("auto")) and r["name"].lower() not in NEVER_SUSPEND
            if bool(r["suspended"]) == want:
                continue
            with contextlib.suppress(psutil.Error):
                p = _open(pid, r["ctime"])
                if p is None:  # el pid ya es de otro proceso
                    continue
                if want:
                    attempted = True
                    r["suspended"] = True
                    self._save()
                    r["suspended"] = _try(p.suspend)
                    if r["suspended"]:
                        paused += 1
                        self._act("frozen", r["name"], pid=pid)
                elif not want and _try(p.resume):
                    r["suspended"], resumed = False, resumed + 1
                    self._act("resumed", r["name"])
        if attempted or resumed:
            self._save()  # persist failed suspension attempts too
        return resumed, paused

    def unfreeze(self) -> int:
        """Botón "Descongelar ya" de la interfaz: reanuda lo congelado sin cerrar la sesión."""
        n = 0
        for pid, r in self.touched.items():
            if r["suspended"]:
                with contextlib.suppress(psutil.Error):
                    p = _open(pid, r["ctime"])
                    if p is not None and _try(p.resume):
                        n += 1
                        r["suspended"] = False
        self._save()
        return n

    def _save(self) -> None:
        paths.write_state(self.state_path, {str(k): v for k, v in self.touched.items()})
        self._status()

    def _status(self) -> None:
        """data/status.json: lo que lee la interfaz (ui_server.py) para mostrar la sesión en curso."""
        with contextlib.suppress(OSError):
            (self.data_dir / "status.json").write_text(json.dumps({
                "game": self.game_name, "pid": self.game.pid, "started": self.t0,
                "processes": len(self.touched), "frozen": sum(bool(r["suspended"]) for r in self.touched.values()),
                "services": self.hibernated, "ab": self.ab}), encoding="utf-8")

    def refresh(self) -> None:
        with paths.logged("gamemode.refresh"), self.osd_lock:  # el monitor nunca puede tumbar la partida
            self._osd_tick()
        with paths.logged("gamemode.refresh"):
            self._live_tick()
        table = native.procs()  # una llamada al sistema; antes, un OpenProcess por cada proceso nuevo (juego incluido)
        front = self._game_in_front(table)
        todo = []
        for q in table.values():
            key = (q.pid, q.ctime)
            if key in self.seen:
                continue
            self.seen.add(key)
            self._wake_for(q, table)
            kind = self._kind(q)
            if kind is None:
                continue
            if not front:
                self.deferred[key] = kind  # arrancó mientras usas otra cosa: se aparta al volver al juego
                continue
            with contextlib.suppress(psutil.Error, OSError):
                if (p := _open(q.pid, q.ctime, table)) is not None:
                    todo.append((p, kind))
        self._apart(todo)  # todos los nuevos de esta vuelta con un solo guardado del diario
        if front:
            if self.released or self.deferred:
                self._reisolate(table)
        else:
            self._release_front(table)
        self._freeze_later()
        if native.is_admin():
            self._services()
        if self.perf:
            self.perf_min = min(self.perf_min, self.perf.read().get(PERF_LIMIT, 100.0))


                                   # PresentMon abría una ventana negra en mitad de la partida

    def _remember_path(self) -> None:
        """data/app_paths.json: dónde está el .exe del juego, para que la interfaz enseñe su icono aunque esté cerrado."""
        path = self.data_dir / "app_paths.json"
        with contextlib.suppress(OSError, ValueError):
            exe = self.game_exe
            known = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
            if exe and known.get(self.game_name.lower()) != exe:
                known[self.game_name.lower()] = exe
                path.write_text(json.dumps(known, indent=1), encoding="utf-8")

    def start(self) -> None:
        self._act("start", self.game_name)
        self._card()
        if self.light and self.light != ["all"]:  # en un PC potente no hay nada que explicar
            self._act("light", reasons=self.light, ram_gb=self.hw.get("ram_gb"), cores=self.hw.get("cores"))
        self._remember_path()
        if self.ab:
            self._act("compare", self.game_name, condition=self.ab)
        if not self.measure_only:
            self._power()
            self.access_keys = native.access_hotkeys_off()
            self._laptop()
            self._timer()
        self._dpc_plan()
        prio = False
        if self.measure_only:
            pass  # sin ZDGE: ni prioridad del juego
        elif self.touch:
            with contextlib.suppress(psutil.Error):
                h = psutil.Process(self.game.pid)  # touch_game: juego sin antitrampas, se puede abrir
                if abs(h.create_time() - self.game.create_time()) > 0.01:
                    raise psutil.NoSuchProcess(self.game.pid)
                self.game_nice = h.nice()
                prio = _try(h.nice, ABOVE)
                native.set_high_qos(self.game.pid)  # que Windows no lo frene por ahorro de energía
            self._act("prio" if prio else "prio_denied", self.game_name)
        else:
            # Con antitrampas el juego no se toca. Antes se le ponía prioridad al abrirlo (IFEO PerfOptions) de forma
            # permanente: sin ninguna ganancia medida, contaminaba la partida «sin ZDGE» del modo comparación y los
            # antivirus vigilan esas escrituras (MITRE T1546.012). retire.py quita las que quedaron.
            self._act("anticheat", self.game_name)
        with contextlib.suppress(OSError):
            self.perf = native.PerfCounters(PERF_LIMIT)
        self._start_presentmon()
        if self.pm or self.etw:
            self._act("measure")
        # CPU no híbrida (AMD, Intel de 11.ª generación o anterior): el motor no tiene núcleos propios y compite con el
        # juego por los mismos, así que el muestreo de culpables va cada 2 s en vez de cada 0,5 s
        self.culprit = culprit.Sampler({self.game.pid} | ({self.pm.pid} if self.pm else set()),
                                       culprit.PERIOD_S if self.bg_cpus != self.all_cpus else culprit.PERIOD_SLOW_S)
        self.culprit.start()
        self.cpu0 = _cpu_snapshot()
        self._kernel_start()
        self.refresh()  # para los servicios ya, o cuando el antitrampas lleve ANTICHEAT_GRACE_S arrancado
        self._status()
        if native.is_admin() and not self.hibernated:
            self._act("svc_wait", seconds=max(0, round(self.ready_at - time.time())), n=len(self.hibernate))
        if not native.is_admin():
            self._act("no_admin")
        if native.is_admin() and not self.hibernated:
            print(f"[+] Servicios de Windows: se hibernan en {self.ready_at - time.time():.0f} s (cuando el antitrampas ya arrancó)")
        susp = sum(r["suspended"] for r in self.touched.values())
        conf = sum(bool(r.get("confined")) for r in self.touched.values())
        print(f"[+] {self.game_name} (pid {self.game.pid}) · "
              f"{('prioridad subida' if prio else 'prioridad DENEGADA') if self.touch else 'juego sin tocar (por si usa antitrampas)'}"
              f" · {len(self.touched) - conf} procesos -> CPUs {self.bg_cpus} + EcoQoS + memoria/E-S bajas, {susp} congelados"
              f" · {conf} de voz solo movidos a CPUs {self.bg_cpus}"
              f" · PresentMon {'capturando' if self.pm else 'grabando .etl (sin abrir el juego)' if self.etw else 'sin captura'}")
        if tip := games.TIPS.get(self.game_name.lower()):
            print(f"    Consejo: {tip}")


    def stop(self, background: bool = False):
        """Deja todo como estaba: procesos, energía, atajos, reloj y servicios, al momento. Después, el análisis y el
        informe; con background=True en un hilo aparte (devuelve el hilo) para que el motor siga vigilando mientras."""
        if self.hotkey is not None:
            with paths.logged("gamemode.stop"):
                self.hotkey.stop()
            self.hotkey = None
        if self.osd is not None:
            with paths.logged("gamemode.stop"):
                self.osd.stop()  # sin osd.json, el overlay se cierra solo
            self.osd = None
        if self.live is not None:
            with paths.logged("gamemode.stop"):
                self.live.stop()
            self.live = None
        if self.culprit:
            self.culprit.stop()
        if self.perf is not None:
            with paths.logged("gamemode.stop"):
                self.perf.close()
        (self.data_dir / "status.json").unlink(missing_ok=True)
        pending = {}
        n = restore_state(self.touched, pending)
        if pending:
            paths.write_state(self.state_path, pending)
        else:
            paths.drop_state(self.state_path)
        restore_power(self.data_dir)
        native.restore_access_hotkeys(self.access_keys)
        if getattr(self, "timer_ms", None):
            native.set_timer_resolution(None)
        try:  # los servicios vuelven ya, no cuando acabe el análisis (que puede tardar minutos)
            self.woke = audit.wake(self.svc_path)
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            self.woke = []
            print(f"[!] No se pudieron reanudar los servicios ahora ({e}); se reintenta al terminar el análisis")
        if background:
            t = threading.Thread(target=self._finish_quietly, args=(n, pending), name="zdge-analysis")
            t.start()
            return t
        return self._finish_boosted(n, pending)


def _minecraft(p: native.Ref, lib: games.Library) -> bool:
    """Java de Minecraft (Lunar, launcher oficial, Prism, Forge/Fabric...), con o sin la ventana en primer plano.
    Única excepción a "no abrir el juego": la línea de comandos de un java.exe solo se lee abriéndolo, y Minecraft
    Java no lleva antitrampas de cliente (y la línea distingue un servidor, que no se prioriza)."""
    key = (p.pid, p.create_time())
    if key not in lib.java:
        exe, cmd = p.exe(), []
        with contextlib.suppress(psutil.Error, OSError):
            if (h := _open(p.pid, p.create_time())) is not None:
                cmd = h.cmdline()
        lib.java[key] = games.is_minecraft(p.name(), cmd, exe)
    return lib.java[key]


def find_game(lib: games.Library, stable: games.Stable, gpu: native.GpuUsage | None = None) -> native.Ref | None:
    """Por nombre (conocidos, elegidos, los que Windows reconoce y los aprendidos), Minecraft (Java), la ventana en
    primer plano si vive en una carpeta de juegos, o, en Automático, cualquier programa a pantalla completa que dibuja
    con la GPU en 3D (un juego que nadie conoce): ese se aprende y la próxima vez va por su nombre."""
    lib.refresh()
    names, java = lib.by_name(), []
    only_mine = lib.mode == "library"
    # Solo el juego que está delante. Un juego abierto de fondo (Roblox se queda abierto minimizado) no activa nada:
    # con él delante, Game Mode habría apartado al juego al que de verdad se está jugando.
    fg = native.foreground_pid()
    table = native.procs()  # sin OpenProcess: ni el juego ni su antitrampas se abren para reconocerlos
    # El contador de GPU por proceso (PDH con comodín: enumera todos los motores de la GPU) solo se lee si la ventana
    # de delante puede ser un juego (conocido, en una carpeta de juegos o a pantalla completa). Antes, cada 2 s en
    # reposo, todo el día. Da la media desde la lectura anterior.
    usage: dict | None = None

    def gpu_use() -> dict:
        nonlocal usage
        if usage is None:
            usage = gpu.read() if gpu and not only_mine else {}
        return usage

    if fg and (q := table.get(fg)) is not None:
        name = q.name.lower()
        # la lista de la Game Bar (GameConfigStore) también marca apps que no son juegos: con ella además tiene que
        # estar dibujando con la GPU, como en la detección por carpeta. Los conocidos, elegidos y aprendidos, no.
        sure = name in names and lib.needs_gpu(name) is not True
        if name in ("java.exe", "javaw.exe"):  # Java es Minecraft solo si su línea lo dice (no cualquier app Java)
            if not only_mine or name in lib.targets:
                java.append(native.Ref(fg, table))
        elif sure or name in names and (not gpu_use() or gpu_use().get(fg, 0.0) >= games.GPU_MIN):
            return native.Ref(fg, table) if stable.see(fg) else None
    for p in java:
        if _minecraft(p, lib):
            return p if stable.see(p.pid) else None
    if len(lib.java) > 64:  # que la caché no crezca con cada Java que se abre y se cierra
        alive = {p.pid for p in java}
        lib.java = {k: v for k, v in lib.java.items() if k[0] in alive}
    found, generic = None, False
    try:
        if (pid := fg) and pid in table:
            p = native.Ref(pid, table)
            name = p.name()
            if name.lower() not in ("java.exe", "javaw.exe"):
                exe = p.exe() or name
                # solo por su carpeta (steamapps, Epic...): además tiene que dibujar con la GPU, como un juego aunque
                # esté en un menú. Un launcher, un configurador o un informe de errores en esa carpeta, no.
                if lib.is_game(exe) and (name.lower() in names and lib.needs_gpu(name.lower()) is not True
                                         or not gpu_use() or gpu_use().get(pid, 0.0) >= games.GPU_MIN):
                    found = p
                elif (not only_mine and native.fullscreen_pid() == pid and lib.looks_like_game(name)
                      and (is_third_party(exe) or exe == name) and gpu_use().get(pid, 0.0) >= games.GPU_MIN):
                    found, generic = p, True
    except (ProcessLookupError, OSError):
        pass
    ok = stable.see(found.pid if found else None)
    if generic:  # un programa que nadie conoce: más tiempo delante, y se aprende solo tras una partida de verdad
        ok = ok and stable.n >= GENERIC_POLLS
        if ok:
            with contextlib.suppress(OSError):
                lib.pending = found.exe()
                print(f"[detección] {found.name()} parece un juego: pantalla completa y GPU en 3D")
    return found if ok else None


GENERIC_POLLS = 8  # sondeos seguidos (~16 s) a pantalla completa y con GPU para tratar como juego algo desconocido
LEARN_MINUTES = 3.0  # y solo se recuerda como juego si la partida duró esto y se midieron sus FPS


def _start(game: native.Ref, lib: games.Library, cfg: dict, bg_cpus, data_dir: Path) -> "Session | None":
    session, ab = None, None
    cfg, rule = rules.apply(cfg, game.name(), HIBERNATE_SAFE)  # reglas de este juego (pantalla «Reglas por juego»)
    if rule:
        print(f"[reglas] {game.name()}: " + ", ".join(f"{k} {'sí' if v else 'no'}" for k, v in rule.items()))
    if cfg.get("compare"):  # modo comparación: esta partida, con ZDGE o solo medida (compare.py)
        with contextlib.suppress(OSError, psutil.Error, ProcessLookupError):
            ab = compare.next_condition(data_dir / "sessions.jsonl", game.name())
            if ab == "off":
                cfg = compare.measure_only_cfg(cfg)
            print(f"[comparar] {game.name()}: partida {'CON' if ab == 'on' else 'SIN'} ZDGE")
    with contextlib.suppress(psutil.Error, ProcessLookupError):  # murió al instante
        session = Session(game, cfg, bg_cpus, data_dir)
        session.ab, session.rule = ab, rule
    pending, lib.pending = getattr(lib, "pending", None), None
    if session:
        calm_down()
        with contextlib.suppress(OSError):
            session.learn = pending if pending and ntpath.basename(pending).lower() == game.name().lower() else None
        session.start()
    return session


def _end(session: "Session", lib: games.Library, background: bool = True) -> None:
    """Fin de la partida: todo restaurado al momento; el análisis sigue en otro hilo (el motor no se queda esperando)."""
    def learn() -> None:
        exe = getattr(session, "learn", None)
        if exe and (time.time() - session.t0) / 60 >= LEARN_MINUTES and getattr(session, "avg_fps", None):
            lib.learn(exe)
            print(f"[detección] {ntpath.basename(exe)} recordado como juego")
    if background:
        session.on_done = learn
        try:
            session.stop(background=True)
        except Exception as e:
            print(f"[!] La restauración de la sesión falló: {e!r}")
        return
    _close(session)
    learn()


_ACTIVITY: dict = {}  # activity.jsonl -> la sesión que escribe en él


def _close(session: Session) -> None:
    try:
        print(session.stop())
    except Exception as e:  # el informe puede fallar; la restauración va primero y el vigilante debe seguir vivo
        print(f"[!] El informe de la sesión falló: {e!r}")


_LOCK = None  # el mutex del motor, de este proceso hasta que se cierre


def _single_instance():
    """Dos ZDGE a la vez se deshacen el trabajo: el segundo 'restauraría' la sesión viva del primero.
    El mutex se guarda para todo el proceso: si watch() falla (una restauración pendiente) y `zdge.py service` lo
    reintenta, el reintento no puede tomarse a sí mismo por «otro motor». Antes se quedaba así para siempre y nunca
    llegaba a apartar el respaldo atascado (20-12, al actualizar de 1.3.3 con una máquina virtual protegida tocada)."""
    global _LOCK
    if _LOCK is None:
        _LOCK = paths.engine_lock()
        if _LOCK is None:
            sys.exit("ZDGE ya está abierto en otra ventana.")
    return _LOCK


def _reload_cfg(path: Path | None, mtime: float) -> tuple[dict | None, float]:
    """config.json cambió (la interfaz guarda ahí sus ajustes): el contenido nuevo, o None si no cambió."""
    if path is None:
        return None, mtime
    try:
        m = path.stat().st_mtime
        if m == mtime:
            return None, mtime
        return json.loads(path.read_text(encoding="utf-8-sig")), m
    except (OSError, ValueError):  # a medio escribir: se reintenta en la próxima vuelta
        return None, mtime


def watch(cfg: dict, data_dir: Path, cfg_path: Path | None = None, stop_when=None) -> str | None:
    """cfg_path: si se da, los cambios de config.json se aplican sin reiniciar (también en plena partida).
    stop_when(en_partida) -> motivo o None: se consulta cada pocos segundos; con un motivo, se deja todo como estaba
    (también la partida en curso) y se devuelve ese motivo."""
    if native.is_admin() and paths.redirected(data_dir):
        sys.exit(f"{data_dir} apunta a otra carpeta (enlace o unión): con administrador ZDGE no escribe ahí.")
    lock = _single_instance()
    cfg_mtime = 0.0
    with contextlib.suppress(OSError):
        cfg_mtime = cfg_path.stat().st_mtime if cfg_path else 0.0
    with contextlib.suppress(OSError, ValueError):  # un respaldo ilegible lo aparta unblock(): nunca un bucle de errores
        restore_file(data_dir / "session_state.json")  # si la sesión anterior se cerró a la fuerza
    restore_power(data_dir)
    unblock(data_dir)
    frametrace.recover(data_dir / "frames_trace.json")  # una grabación .etl que quedó abierta al morir el motor
    with paths.logged("gamemode.watch"):
        frametrace.stop_orphans()  # la de PresentMon si murió a la fuerza: si no, ninguna captura recibe eventos
        livefps.stop_session()  # la sesión de FPS en directo de un motor que murió
        (data_dir / "live.json").unlink(missing_ok=True)
    if paths.state_exists(data_dir / "session_state.json") or paths.state_exists(data_dir / "power_mode.json"):
        raise RuntimeError("Restauración pendiente: se conserva el respaldo y no se inicia otra sesión.")
    if woke := audit.wake(data_dir / "hibernated_services.json"):
        print(f"[restore] Servicios reanudados de una sesión interrumpida: {', '.join(woke)}")
    with paths.logged("gamemode.watch"):  # lo que dejaron las funciones quitadas en la auditoría (retire.py)
        retire.upgrade_config(cfg_path)  # cambia la fecha del archivo: el bucle lo vuelve a leer en la primera vuelta
        retire.run(data_dir)
    if native.is_admin():  # para aislar el mantenimiento de Windows (procesos de SYSTEM) y ver los hilos del kernel
        native.enable_privilege("SeDebugPrivilege")
    _, bg_cpus = resolve_cpus(cfg)
    me = psutil.Process()
    _try(me.cpu_affinity, bg_cpus)  # el vigilante no puede ser ruido: se aísla a sí mismo
    _try(me.nice, BELOW)
    native.set_eco_qos(me.pid, True)
    lib, stable = games.Library(cfg, data_dir / "learned_games.json"), games.Stable()
    gpu = native.GpuUsage()
    svc = data_dir / "service.json"  # la interfaz sabe así que el vigilante está vivo y con qué permisos
    with contextlib.suppress(OSError):
        data_dir.mkdir(parents=True, exist_ok=True)
        svc.write_text(json.dumps({"pid": os.getpid(), "elevated": native.is_admin(), "since": time.time()}),
                       encoding="utf-8")
    print(f"Esperando cualquier juego (Steam, Epic, Riot, HoYo, Xbox, GOG, EA, Ubisoft, Minecraft) · fondo: CPUs {bg_cpus}"
          "\nPara salir usa Ctrl+C: cerrar con la X puede dejar servicios en pausa hasta que vuelvas a abrir ZDGE.")
    with paths.logged("gamemode.watch"):  # partidas de otra copia de ZDGE (código fuente, portátil, instalación antigua)
        if added := migrate.run(data_dir):
            print(f"[historial] {added} partidas traídas de otra carpeta de ZDGE")
    compress_later(data_dir / "reports")  # capturas que quedaron sin comprimir (ZDGE cerrado a la fuerza, versiones anteriores)
    session, skip_pid, why, next_check = None, None, None, 0.0
    stop_flag, unfreeze_flag = data_dir / "stop.flag", data_dir / "unfreeze.flag"
    try:
        while True:
            if stop_when and time.monotonic() >= next_check:
                next_check = time.monotonic() + 3
                if why := stop_when(session is not None):
                    break
            new_cfg, cfg_mtime = _reload_cfg(cfg_path, cfg_mtime)
            if new_cfg:
                cfg = new_cfg  # la próxima partida usa todo lo nuevo; la actual, la lista de apps en pausa
                lib.set_cfg(cfg)
                if session:
                    resumed, paused = session.set_suspend(cfg.get("suspend", []))
                    if resumed or paused:
                        print(f"[config] Apps en pausa actualizadas: {resumed} reanudadas, {paused} pausadas")
            if stop_flag.exists():  # "Parar para este juego" en la interfaz: hasta que ese juego se cierre
                stop_flag.unlink(missing_ok=True)
                if session:
                    skip_pid = session.game.pid
                    _end(session, lib)
                    session = None
            if unfreeze_flag.exists():
                unfreeze_flag.unlink(missing_ok=True)
                if session:
                    session.unfreeze()
            if skip_pid and skip_pid not in native.procs():  # pid_exists() abriría el juego
                skip_pid = None
            if session is None:
                if (game := find_game(lib, stable, gpu)) and game.pid == skip_pid:
                    game = None
                if game:
                    session = _start(game, lib, cfg, bg_cpus, data_dir)
            elif not session.game.is_running():
                _end(session, lib)
                session = None
            elif (fg := native.foreground_pid()) and fg != session.game.pid and \
                    (other := find_game(lib, stable, gpu)) and other.pid != session.game.pid:
                # otro juego lleva unos segundos delante (de Roblox a Geometry Dash): Game Mode se pasa a ese
                print(f"[detección] Cambio de juego: {session.game_name} -> {other.name()}")
                _end(session, lib)
                session = _start(other, lib, cfg, bg_cpus, data_dir)
            else:
                session.refresh()
            if native.is_admin():  # «Hacerlo visible» de la app: cambios que piden administrador (sin él, zdge.py overlay)
                with paths.logged("gamemode.watch"):
                    overlayfix.serve(data_dir)
            time.sleep(poll_seconds(cfg))
    except KeyboardInterrupt:
        pass
    finally:
        if session:
            _end(session, lib)
        svc.unlink(missing_ok=True)
        lock.close()
    return why
