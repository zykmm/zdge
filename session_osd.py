"""La sesión: FPS en directo, PresentMon y el overlay en el juego (mixin de gamemode.Session). GPL-3.0-only."""
import contextlib
import os
import subprocess
import threading
import time
from pathlib import Path

import bench
import frametrace
import livefps
import native
import overlayfix
import paths
import sensors


class OsdHotkey:
    """Ctrl+Mayús+O mientras dura la partida: enciende o apaga el overlay sin salir del juego. RegisterHotKey es un
    atajo de Windows: sin hooks de teclado ni nada dentro del juego (vale con antitrampas). Fuera de la partida no se
    registra, así no le quita el atajo a otras apps."""

    def __init__(self, on_press):
        self.on_press, self.ok, self.tid, self.thread = on_press, False, None, None

    def start(self) -> bool:
        ready = threading.Event()

        def run():
            import ctypes
            from ctypes import wintypes
            u = ctypes.WinDLL("user32")
            self.tid = ctypes.windll.kernel32.GetCurrentThreadId()
            self.ok = bool(u.RegisterHotKey(None, 1, 0x0002 | 0x0004 | 0x4000, 0x4F))  # Ctrl+Mayús+O, sin repetición
            ready.set()
            if not self.ok:
                return  # otro programa ya lo usa
            msg = wintypes.MSG()
            while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == 0x0312:  # WM_HOTKEY
                    with paths.logged("gamemode.run"):
                        self.on_press()
            u.UnregisterHotKey(None, 1)

        self.thread = threading.Thread(target=run, name="zdge-osd-hotkey", daemon=True)
        self.thread.start()
        ready.wait(2)
        return self.ok

    def stop(self) -> None:
        if self.ok and self.tid:
            import ctypes
            ctypes.windll.user32.PostThreadMessageW(self.tid, 0x0012, 0, 0)  # WM_QUIT
        if self.thread:
            self.thread.join(timeout=2)


class OsdMixin:
    def _start_presentmon(self) -> None:
        exe = bench.find_presentmon(paths.tool_dirs())
        if not exe:
            return
        self.pm_exe = exe[-1]
        self.pm_csv = self.report_dir / time.strftime("frames-%Y%m%d-%H%M%S.csv")
        self.pm_csv.parent.mkdir(parents=True, exist_ok=True)
        self.pm_t0 = time.perf_counter()
        if not self.touch:
            # Con antitrampas, PresentMon en vivo no: abre cada proceso que presenta para saber su nombre. Se graba un
            # .etl (ETW, nadie abre el juego) y PresentMon lo lee sin conexión al terminar la partida.
            etl = self.pm_csv.with_suffix(".etl")
            with contextlib.suppress(OSError):
                paths.write_state(self.trace_journal, {"etl": str(etl), "pid": self.game.pid})  # antes de grabar
                cap = frametrace.Capture(etl)
                if cap.start():
                    self.etw = cap
                    return
            paths.drop_state(self.trace_journal)
            self.pm_csv = None
            return
        self.pm = subprocess.Popen([exe[-1], "--process_id", str(self.game.pid), "--output_file", str(self.pm_csv),
                                    "--qpc_time_ms", "--terminate_on_proc_exit", "--stop_existing_session", "--session_name", "zdge",
                                    "--no_console_stats"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   creationflags=subprocess.CREATE_NO_WINDOW)  # el motor no tiene consola: sin esto

    def _live_tick(self) -> None:
        """FPS en directo solo mientras el monitor de la app los pide (data/live.want, renovado cada pocos segundos):
        sin nadie mirando, ninguna sesión ETW ni coste. ETW no abre el juego: vale también con antitrampas."""
        fresh = False
        with contextlib.suppress(OSError):
            fresh = time.time() - (self.data_dir / "live.want").stat().st_mtime < 15
        fresh = fresh or self.osd_cfg.get("on", False)
        if self.live is not None and not self.live.alive():
            # su sesión ETW se paró: sin esto el overlay se quedaba con el último número para siempre
            self.live.stop()
            self.live, self.live_retry = None, time.monotonic() + 5
        if fresh and self.live is None and time.monotonic() >= self.live_retry and native.is_admin():
            lv = livefps.Live(self.game.pid, self.data_dir / "live.json")
            if lv.start():
                self.live = lv
            else:
                self.live_retry = time.monotonic() + 30  # otra herramienta con 64 sesiones, un Windows sin ETW…
        elif not fresh and self.live is not None:
            self.live.stop()
            self.live = None

    def _osd_tick(self) -> None:
        """El overlay (ZDGE.exe --osd) mientras lo tengas encendido en el monitor de la app: una ventana encima del
        juego que no recibe clics ni se activa, como la tarjeta. Ctrl+Mayús+O lo esconde y lo vuelve a enseñar."""
        if time.monotonic() - self.osd_read >= 3:
            self.osd_read = time.monotonic()
            prefs = sensors.osd_prefs()
            # el atajo solo si lo quieres (el interruptor del monitor): si choca con uno del juego, se apaga ahí
            if prefs.get("hotkey_on", True) and self.hotkey is None:
                self.hotkey = OsdHotkey(self._osd_flip)
                self.hotkey.start()
            elif not prefs.get("hotkey_on", True) and self.hotkey is not None:
                with paths.logged("gamemode._osd_tick"):
                    self.hotkey.stop()
                self.hotkey = None
            self.osd_cfg = dict(prefs, hotkey=bool(self.hotkey and self.hotkey.ok))
        on = self.osd_cfg.get("on", False)
        self.osd_seen = self.osd_seen or on
        if on and time.monotonic() >= self.present_next and self.pm_csv and self.pm_csv.suffix == ".csv":
            self.present_next = time.monotonic() + 10
            mode, rt, self.present_hdr = overlayfix.tail_mode(self.pm_csv, self.game.pid, self.present_hdr)
            if mode:
                overlayfix.live_mode(self.data_dir, self.game_name, mode, rt)
                # pantalla completa exclusiva: el overlay no se ve encima. Ni su ventana ni la lectura de sensores
                # (CPU para nada); vuelve solo si el juego pasa a ventana sin bordes (se sigue midiendo cada 10 s)
                self.osd_hidden = overlayfix.kind(mode) == "exclusive"
        if self.osd_hidden:
            on = False
        if on and self.osd is None:
            self.osd = sensors.Feed(self.data_dir / "osd.json", lambda: self.live.snapshot() if self.live else None,
                                    lambda: self.osd_cfg, lambda: None if native.is_admin() else "admin")
            self.osd.start()
        elif not on and self.osd is not None:
            self.osd.stop()
            self.osd = None
        app = Path(__file__).resolve().parent / "ZDGE.exe"
        if on and app.is_file() and not os.environ.get("ZDGE_NO_CARD") and (self.osd_proc is None or self.osd_proc.poll() is not None):
            with contextlib.suppress(OSError):
                self.osd_proc = subprocess.Popen([str(app), "--osd", str(self.data_dir), str(self.game.pid)],
                                                 cwd=str(app.parent), close_fds=True, stdin=subprocess.DEVNULL,
                                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _osd_flip(self) -> None:
        """Ctrl+Mayús+O: el overlay se enciende o se apaga al momento (y queda así para las próximas partidas)."""
        sensors.toggle_osd()
        with self.osd_lock:
            self.osd_read = 0.0
            self._osd_tick()
