"""Regresiones de la auditoría: la frontera administrador/usuario, la restauración y los números. Sin administrador y
sin tocar el sistema (todo lo que escribiría en el registro o el driver va simulado)."""
import testenv  # noqa: F401  (lo primero: con administrador, las pruebas tampoco tocan el sistema real)
import contextlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import bench
import paths


class PresentMonTrust(unittest.TestCase):
    """El motor elevado nunca ejecuta ni comprueba con PowerShell nada que venga con un nombre trampa."""

    def test_names_with_quotes_are_not_presentmon(self):
        self.assertTrue(bench.PM_NAME.fullmatch("PresentMon-2.6.1-x64.exe"))
        for bad in ("PresentMon-9';calc;'-x64.exe", "PresentMon-1 & x-x64.exe", "PresentMon--x64.exe"):
            self.assertIsNone(bench.PM_NAME.fullmatch(bad), bad)

    def test_signature_check_passes_the_path_outside_the_command(self):
        seen = {}

        def run(cmd, **kw):
            seen["cmd"], seen["env"] = cmd, kw.get("env") or {}
            return mock.Mock(stdout="Valid|O=Intel Corporation")
        with mock.patch.object(bench.subprocess, "run", side_effect=run):
            bench._signer(Path("C:/x/PresentMon-1';calc;'-x64.exe"))
        self.assertNotIn("calc", " ".join(seen["cmd"]))
        self.assertIn("calc", seen["env"]["ZDGE_SIG_PATH"])

    def test_newest_version_wins_by_number(self):
        with tempfile.TemporaryDirectory() as d:
            for v in ("2.6.1", "2.10.0", "2.9.9"):
                (Path(d) / f"PresentMon-{v}-x64.exe").write_bytes(b"x")
            (Path(d) / "PresentMon-9';x;'-x64.exe").write_bytes(b"x")
            self.assertEqual([p.name for p in bench._versions(Path(d))][0], "PresentMon-2.10.0-x64.exe")
            self.assertEqual(len(bench._versions(Path(d))), 3)

    def test_elevated_engine_never_looks_in_user_data(self):
        with mock.patch.object(paths, "HOME", Path("C:/Users/x/AppData/Local/ZDGE")), \
                mock.patch.object(paths, "APP", Path("C:/Program Files/ZDGE")):
            with mock.patch.object(paths, "elevated", return_value=True):
                self.assertEqual(paths.tool_dirs(), [Path("C:/Program Files/ZDGE/tools")])
            with mock.patch.object(paths, "elevated", return_value=False):
                self.assertEqual(len(paths.tool_dirs()), 2)

    def test_legacy_copy_is_verified_after_copying_not_before(self):
        """La copia de una versión anterior se verifica ya dentro de la carpeta protegida (sin ventana entre medias)."""
        with tempfile.TemporaryDirectory() as d:
            old, tools = Path(d) / "old", Path(d) / "tools"
            old.mkdir()
            (old / "PresentMon-2.6.1-x64.exe").write_bytes(b"pm")
            checked = []
            with mock.patch.object(bench, "_trusted", side_effect=lambda p: checked.append(p) or True):
                got = bench._adopt(old, tools)
            self.assertEqual(got, tools / "PresentMon-2.6.1-x64.exe")
            self.assertTrue(str(checked[0]).startswith(str(tools)))
            with mock.patch.object(bench, "_trusted", return_value=False):
                (tools / "PresentMon-2.6.1-x64.exe").unlink()
                self.assertIsNone(bench._adopt(old, tools))
            self.assertEqual([p.name for p in tools.glob("PresentMon-*")], [])

    def test_signature_is_checked_once_per_file(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "PresentMon-2.6.1-x64.exe"
            f.write_bytes(b"x")
            bench._TRUST.clear()
            with mock.patch.object(bench, "_signer", return_value=("Valid", "O=Intel Corporation")) as s:
                self.assertTrue(bench._trusted(f))
                self.assertTrue(bench._trusted(f))
            self.assertEqual(s.call_count, 1)


class FakeHklm:
    """HKLM\\SOFTWARE\\ZDGE\\State en memoria, con el motor «elevado»."""

    def __init__(self):
        self.reg: dict[str, str] = {}

    def __enter__(self):
        self.patches = [
            mock.patch.object(paths, "elevated", return_value=True),
            mock.patch.object(paths, "_state_get", side_effect=lambda p: self.reg.get(paths._state_name(p))),
            mock.patch.object(paths, "_state_set",
                              side_effect=lambda p, d, f: self.reg.__setitem__(paths._state_name(p), d)),
            mock.patch.object(paths, "_state_del", side_effect=lambda p: self.reg.pop(paths._state_name(p), None)),
        ]
        for x in self.patches:
            x.start()
        return self

    def __exit__(self, *a):
        for x in self.patches:
            x.stop()


class TrustedJournals(unittest.TestCase):
    """Con administrador, lo que se deshace sale de HKLM; un archivo de data/ reescrito por otro programa no manda."""

    def test_write_read_drop_roundtrip(self):
        with tempfile.TemporaryDirectory() as d, FakeHklm() as reg:
            f = Path(d) / "power_mode.json"
            paths.write_state(f, {"prev": "abc"})
            self.assertTrue(f.exists() and paths.state_exists(f))
            f.write_text('{"prev": "TRAMPA"}', encoding="utf-8")  # otro programa cambia la copia
            self.assertEqual(paths.read_state(f), {"prev": "abc"})
            paths.drop_state(f)
            self.assertFalse(f.exists() or reg.reg)

    def test_file_without_original_is_set_aside_and_never_obeyed(self):
        with tempfile.TemporaryDirectory() as d, FakeHklm():
            f = Path(d) / "hibernated_services.json"
            f.write_text('["WinDefend"]', encoding="utf-8")
            with self.assertRaises(paths.Untrusted):
                paths.read_state(f)
            self.assertFalse(f.exists())
            self.assertEqual(len(list(Path(d).glob("hibernated_services.untrusted-*.json"))), 1)

    def test_planted_service_list_starts_nothing(self):
        import audit
        with tempfile.TemporaryDirectory() as d, FakeHklm(), mock.patch.object(audit, "_run") as run:
            f = Path(d) / "hibernated_services.json"
            f.write_text('["AnyService"]', encoding="utf-8")
            self.assertEqual(audit.wake(f), [])
            run.assert_not_called()

    def test_wake_only_starts_valid_service_names(self):
        import audit
        with tempfile.TemporaryDirectory() as d, FakeHklm(), \
                mock.patch.object(audit, "_run", return_value=mock.Mock(returncode=0)) as run:
            f = Path(d) / "hibernated_services.json"
            paths.write_state(f, ["WSearch", "a b & c", "x" * 200])
            self.assertEqual(audit.wake(f), ["WSearch"])
            self.assertEqual(run.call_count, 1)

    def test_planted_session_state_opens_no_process(self):
        import gamemode
        with tempfile.TemporaryDirectory() as d, FakeHklm(), mock.patch.object(__import__("journal"), "restore_state") as rs:
            f = Path(d) / "session_state.json"
            f.write_text(json.dumps({str(os.getpid()): {"ctime": 0, "suspended": True}}), encoding="utf-8")
            gamemode.restore_file(f)
            rs.assert_not_called()

    def test_planted_overlay_undo_writes_no_registry(self):
        import overlayfix
        with tempfile.TemporaryDirectory() as d, FakeHklm(), mock.patch.object(overlayfix, "_reg_set") as rs, \
                mock.patch.object(overlayfix, "_reg_del") as rd:
            Path(d, "overlay_fixes.json").write_text(json.dumps({"game.exe": {"ops": [
                {"op": "fso", "where": "HKLM", "path": "C:/Windows/System32/x.exe", "old": "RUNASADMIN"}]}}))
            Path(d, "overlay_fixes.json").replace(Path(d, "overlay_fixes.json"))
            r = overlayfix.handle(Path(d), {"id": "1", "op": "undo", "exe": "game.exe"})
            self.assertTrue(r["ok"])
            rs.assert_not_called()
            rd.assert_not_called()

    def test_overlay_request_rejects_bad_names(self):
        import overlayfix
        with tempfile.TemporaryDirectory() as d:
            for exe in ("..\\..\\x.exe", "C:/x/game.exe", "a\x00.exe", "game.dll"):
                self.assertFalse(overlayfix.handle(Path(d), {"op": "undo", "exe": exe})["ok"], exe)

    def test_etl_journal_cannot_delete_outside_reports(self):
        import frametrace
        with tempfile.TemporaryDirectory() as d, FakeHklm(), mock.patch.object(frametrace, "stop_session"):
            victim = Path(d) / "victim.etl"
            victim.write_bytes(b"x")
            paths.write_state(Path(d) / "frames_trace.json", {"etl": str(victim)})
            frametrace.recover(Path(d) / "frames_trace.json")
            self.assertTrue(victim.exists())



class DataFolder(unittest.TestCase):
    def test_junctioned_data_folder_is_detected(self):
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            real, link = Path(d) / "real", Path(d) / "data"
            real.mkdir()
            subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(real)], capture_output=True,
                           creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertFalse(paths.redirected(real))
            if link.exists():
                self.assertTrue(paths.redirected(link))


class CleanupStaysInside(unittest.TestCase):
    def test_file_reached_through_a_junction_is_not_deleted(self):
        import subprocess
        import cleanup
        with tempfile.TemporaryDirectory() as d:
            root, outside = Path(d) / "temp", Path(d) / "outside"
            root.mkdir()
            outside.mkdir()
            victim = outside / "important.txt"
            victim.write_text("x")
            inner = root / "sub"
            inner.mkdir()
            own = inner / "old.tmp"
            own.write_text("x")
            base = cleanup.real_root(root)
            self.assertTrue(cleanup.safe_remove(str(own), base))
            self.assertFalse(own.exists())
            inner.rmdir()
            subprocess.run(["cmd", "/c", "mklink", "/J", str(inner), str(outside)], capture_output=True,
                           creationflags=subprocess.CREATE_NO_WINDOW)
            if inner.exists():  # la carpeta se cambió por una unión entre listar y borrar
                self.assertFalse(cleanup.safe_remove(str(inner / "important.txt"), base))
                self.assertTrue(victim.exists())


class EndOfMatch(unittest.TestCase):
    def test_services_come_back_before_the_analysis_and_the_engine_does_not_wait(self):
        import threading
        import time
        import gamemode
        import native
        import psutil
        order, gate = [], threading.Event()
        with tempfile.TemporaryDirectory() as d:
            cfg = {"never_touch": [], "targets": [], "suspend": []}
            s = gamemode.Session(native.Ref(os.getpid()), cfg, [psutil.cpu_count() - 1], Path(d))
            with mock.patch.object(gamemode.audit, "wake", side_effect=lambda p: order.append("wake") or []), \
                    mock.patch.object(s, "_finish", side_effect=lambda n, p: (gate.wait(5), order.append("finish"),
                                                                               "informe")[-1]):
                t0 = time.monotonic()
                th = s.stop(background=True)
                self.assertLess(time.monotonic() - t0, 2)  # no esperó al análisis
                self.assertEqual(order, ["wake"])  # los servicios ya volvieron
                gate.set()
                th.join(5)
            self.assertEqual(order, ["wake", "finish"])


class AntiCheatGrace(unittest.TestCase):
    def test_nothing_is_frozen_before_the_anticheat_grace_then_it_is(self):
        import subprocess
        import sys
        import time
        import gamemode
        import native
        import psutil
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"],
                                 creationflags=subprocess.CREATE_NO_WINDOW)
        self.addCleanup(child.kill)
        time.sleep(0.3)
        with tempfile.TemporaryDirectory() as d:
            cfg = {"never_touch": [], "targets": [], "suspend": [Path(sys.executable).name]}
            s = gamemode.Session(native.Ref(os.getpid()), cfg, [psutil.cpu_count() - 1], Path(d))
            s.ready_at = time.time() + 60
            s._isolate(psutil.Process(child.pid))
            self.assertFalse(s.touched[child.pid]["suspended"])  # apartado, pero no congelado
            self.assertIn(child.pid, s.later)
            s.ready_at = 0
            s._freeze_later()
            self.assertTrue(s.touched[child.pid]["suspended"])
            gamemode.restore_state(s.touched)


class UninstallLeavesNothing(unittest.TestCase):
    def test_gpu_preference_and_overlay_fixes_are_undone(self):
        import native
        import overlayfix
        import zdge
        with tempfile.TemporaryDirectory() as d:
            data = Path(d)
            paths.write_state(data / "gpu_prefs.json", ["C:\\Games\\a.exe"])
            paths.write_state(data / "overlay_fixes.json", {"a.exe": {"ops": []}})
            with mock.patch.object(zdge, "DATA", data), mock.patch.object(native, "is_admin", return_value=False), \
                    mock.patch.object(native, "unprefer_gpu") as unp, mock.patch.object(overlayfix, "undo") as und:
                out = zdge.undo_persistent()
            unp.assert_called_once_with("C:\\Games\\a.exe")
            und.assert_called_once_with(data, "a.exe")
            self.assertFalse((data / "gpu_prefs.json").exists() or (data / "overlay_fixes.json").exists())
            self.assertEqual(len(out), 2)

    def test_unprefer_only_removes_zdge_value(self):
        import winreg
        import native
        key = r"Software\ZDGE-test-gpu"
        with mock.patch.object(native, "_GPU_PREFS", key):
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as k:
                winreg.SetValueEx(k, "mine.exe", 0, winreg.REG_SZ, "GpuPreference=2;")
                winreg.SetValueEx(k, "user.exe", 0, winreg.REG_SZ, "GpuPreference=1;")
            try:
                native.unprefer_gpu("mine.exe")
                native.unprefer_gpu("user.exe")  # el usuario lo cambió: se respeta
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
                    self.assertEqual(winreg.QueryValueEx(k, "user.exe")[0], "GpuPreference=1;")
                    with self.assertRaises(FileNotFoundError):
                        winreg.QueryValueEx(k, "mine.exe")
            finally:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)


class ConfigLimits(unittest.TestCase):
    def test_poll_seconds_is_clamped(self):
        import gamemode
        import ui_server
        for raw, want in ((0, 0.5), (-3, 0.5), ("x", 2.0), (None, 2.0), (float("nan"), 2.0), (999, 30.0), (1.5, 1.5)):
            self.assertEqual(gamemode.poll_seconds({"poll_seconds": raw}), want, raw)
            self.assertEqual(ui_server._check_ms({"poll_seconds": raw}), int(want * 1000))

    def test_config_cannot_name_arbitrary_windows_services(self):
        import gamemode
        with mock.patch.object(__import__("light"), "_third_party_service", return_value=False):
            got = gamemode.allowed_services(["WSearch", "WinDefend", "EventLog", "bad name;x", 5, "WSearch"])
        self.assertEqual(got, ["WSearch"])

    def test_protected_services_never_pass_even_if_they_look_third_party(self):
        """En el CI de GitHub el .exe de Defender vive en ProgramData y contaba como «de terceros»."""
        import audit
        import gamemode
        import light
        with mock.patch.object(light, "_third_party_service", return_value=True):
            # S3: config.json (lo puede escribir cualquier programa) ya no decide parar ningún servicio de terceros
            self.assertEqual(gamemode.allowed_services(["WinDefend", "vgc", "Audiosrv", "SomeVendorUpdater"]), [])
            # arrancar uno que pausó una versión anterior sí: solo lo devuelve a lo normal (y nunca los protegidos)
            self.assertEqual(light.wakeable_services(["WinDefend", "vgc", "Audiosrv", "SomeVendorUpdater"]),
                             ["SomeVendorUpdater"])
        self.assertFalse(audit.is_third_party(r"C:\ProgramData\Microsoft\Windows Defender\Platform\4.18\MsMpEng.exe"))
        self.assertTrue(audit.is_third_party(r"C:\Program Files\Vendor\svc.exe"))


class UpdaterRunsOnlyWhatItChecked(unittest.TestCase):
    def _downloaded(self, d):
        import hashlib
        import updater
        exe = Path(d) / "ZDGE-9.9.9-setup.exe"
        exe.write_bytes(b"MZ installer")
        updater._VERIFIED[str(exe).lower()] = hashlib.sha256(b"MZ installer").hexdigest()
        return exe

    def test_file_swapped_after_download_is_not_run(self):
        import updater
        with tempfile.TemporaryDirectory() as d, mock.patch("ctypes.windll.shell32.ShellExecuteW") as run:
            exe = self._downloaded(d)
            exe.write_bytes(b"MZ something else")
            with self.assertRaises(ValueError):
                updater.run_setup(exe)
            run.assert_not_called()

    def test_unknown_file_is_not_run(self):
        import updater
        with tempfile.TemporaryDirectory() as d, mock.patch("ctypes.windll.shell32.ShellExecuteW") as run:
            exe = Path(d) / "ZDGE-1.0.0-setup.exe"
            exe.write_bytes(b"x")
            with self.assertRaises(ValueError):
                updater.run_setup(exe)
            run.assert_not_called()

    def test_locked_file_cannot_be_replaced_and_broken_signature_is_refused(self):
        import updater
        with tempfile.TemporaryDirectory() as d:
            exe = self._downloaded(d)
            h = updater._lock(exe)
            try:
                with self.assertRaises(OSError):
                    exe.write_bytes(b"evil")
                with self.assertRaises(OSError):
                    exe.unlink()
            finally:
                updater._unlock(h)
            with mock.patch.object(updater, "signature", return_value="HashMismatch"), \
                    mock.patch("ctypes.windll.shell32.ShellExecuteW") as run:
                with self.assertRaises(ValueError):
                    updater.run_setup(exe)
                run.assert_not_called()
            with mock.patch.object(updater, "signature", return_value="NotSigned"), \
                    mock.patch("ctypes.windll.shell32.ShellExecuteW", return_value=42) as run:
                self.assertTrue(updater.run_setup(exe))
                run.assert_called_once()


class RetiredTweaksAreUndone(unittest.TestCase):
    """Lo que la auditoría quitó (IFEO, timer global, IRQ, PnP en portátiles, MPO/FSE global) se deshace una vez al
    arrancar el motor con administrador, solo desde sus diarios de confianza."""

    def test_nothing_without_admin(self):
        import retire
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(retire.run(Path(d)), [])

    def test_each_leftover_is_undone_once_and_only_what_zdge_wrote(self):
        import irq
        import netopt
        import native
        import overlayfix
        import paths
        import retire
        with tempfile.TemporaryDirectory() as d, mock.patch.object(native, "is_admin", return_value=True), \
                mock.patch.object(paths, "elevated", return_value=True):
            data = Path(d)
            paths.write_state(data / "ifeo.json", ["game.exe", "mine.exe"])
            (data / "timer.json").write_text(json.dumps({"ms": 0.5, "real": 0.5, "global_prev": None}), encoding="utf-8")
            paths.write_state(data / "irq_backup.json", [{"path": "x", "name": "USB", "values": {}}])
            paths.write_state(data / "net_backup.json", [{"id": "pm:W", "kind": "pm", "prev": None, "title": "pm"}])
            paths.write_state(data / "overlay_fixes.json", {"_mpo": {"old": 5, "t": 1}})
            prio = {"game.exe": native.IFEO_ABOVE_NORMAL, "mine.exe": 3}  # mine.exe: la cambió quien juega
            removed, timer = [], []
            with mock.patch.object(native, "ifeo_get", lambda exe: prio.get(exe)), \
                    mock.patch.object(native, "ifeo_priority", lambda exe, cls: removed.append((exe, cls)) or True), \
                    mock.patch.object(native, "timer_global", return_value=True), \
                    mock.patch.object(native, "set_timer_global", lambda v: timer.append(v)), \
                    mock.patch.object(irq, "undo", lambda b: (paths.drop_state(b), ["USB"])[1]), \
                    mock.patch.object(native, "hardware", return_value={"battery": True}), \
                    mock.patch.object(netopt, "undo_kind", return_value=["pm"]), \
                    mock.patch.object(overlayfix, "undo_global", return_value=["MPO"]):
                done = retire.run(data)
                self.assertEqual(done, ["ifeo", "timer", "irq", "pnp", "overlay"])
                self.assertEqual(removed, [("game.exe", None)])
                self.assertEqual(timer, [None])  # sin poner antes de ZDGE: se borra
                self.assertEqual(json.loads((data / "timer.json").read_text(encoding="utf-8")), {"ms": 0.5, "real": 0.5})
                self.assertTrue(json.loads((data / "retired.json").read_text(encoding="utf-8"))["reboot"])
                again = retire.run(data)  # la segunda vez, los diarios ya no están (pnp/overlay van con simulacros)
                self.assertFalse({"ifeo", "timer", "irq"} & set(again))

    def test_config_upgrade_runs_once_and_keeps_the_rest(self):
        import retire
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "config.json"
            f.write_text(json.dumps({"light_mode": "on", "aggressive_services": True, "purge_standby": True,
                                     "standby_list_mb": 1024, "hibernate_aggressive": ["SysMain", "CDPSvc"],
                                     "targets": ["a.exe"]}), encoding="utf-8")
            self.assertTrue(retire.upgrade_config(f))
            c = json.loads(f.read_text(encoding="utf-8"))
            self.assertEqual((c["light_mode"], c["aggressive_services"], c["hibernate_aggressive"], c["targets"]),
                             ("auto", False, ["CDPSvc"], ["a.exe"]))
            self.assertFalse({"purge_standby", "standby_list_mb"} & set(c))
            c["light_mode"] = "on"  # quien lo vuelve a encender después lo conserva
            f.write_text(json.dumps(c), encoding="utf-8")
            self.assertFalse(retire.upgrade_config(f))
            self.assertEqual(json.loads(f.read_text(encoding="utf-8"))["light_mode"], "on")
            self.assertFalse(retire.upgrade_config(None))

    def test_user_set_global_timer_is_left_alone(self):
        import native
        import retire
        with tempfile.TemporaryDirectory() as d, mock.patch.object(native, "is_admin", return_value=True):
            (Path(d) / "timer.json").write_text(json.dumps({"ms": 0.5, "global_prev": True}), encoding="utf-8")
            with mock.patch.object(native, "timer_global", return_value=True), \
                    mock.patch.object(native, "set_timer_global") as setter:
                self.assertFalse(retire._timer(Path(d)))
            setter.assert_not_called()


class StandbyNeverPurged(unittest.TestCase):
    """Vaciar la lista Standby era un mito (ISLC, fallo de Windows 10 1803): obliga a releer del disco lo que el juego
    ya tenía en caché. El motor ya no lo hace nunca."""

    def test_session_has_no_standby_purge(self):
        import gamemode
        import native
        self.assertFalse(hasattr(gamemode.Session, "_purge_if_low"))
        self.assertFalse(hasattr(native, "purge_standby_list"))

    def test_real_memory_lists(self):
        import native
        free, standby = native.memory_lists()
        self.assertGreaterEqual(free, 0)
        self.assertGreaterEqual(standby, 0)


class OverlayRequestHandshake(unittest.TestCase):
    def test_engine_claims_acks_and_answers_once(self):
        import overlayfix
        with tempfile.TemporaryDirectory() as d, mock.patch.object(overlayfix, "handle",
                                                                   return_value={"id": "abc", "ok": True}) as h:
            data = Path(d)
            paths.atomic_json(data / "overlay.request", {"id": "abc", "op": "undo", "exe": "g.exe"})
            self.assertTrue(overlayfix.serve(data))
            self.assertFalse(overlayfix.serve(data))  # ya no queda petición: el ayudante con UAC no la repite
            h.assert_called_once()
            self.assertEqual(json.loads((data / "overlay.ack").read_text())["id"], "abc")
            self.assertTrue(json.loads((data / "overlay.result").read_text())["ok"])
            self.assertFalse(list(data.glob("overlay.taken-*")))


class OverlayFixVerdict(unittest.TestCase):
    def test_each_fix_is_judged_by_what_it_was_for(self):
        import overlayfix
        nv, win = {"ops": [{"op": "nv"}]}, {"ops": [{"op": "windowed"}]}
        self.assertFalse(overlayfix.worked(nv, "exclusive"))
        self.assertTrue(overlayfix.worked(nv, "iflip"))
        self.assertTrue(overlayfix.worked(nv, "blt"))       # salió de exclusiva: el overlay ya se ve
        self.assertFalse(overlayfix.worked(win, "blt"))     # antes daba «ok» aunque siguiera copiando
        self.assertTrue(overlayfix.worked(win, "iflip"))
        self.assertTrue(overlayfix.worked(win, "unknown"))


class OverlayApplyUndo(unittest.TestCase):
    """Aplicar y deshacer de verdad, sobre claves de prueba en HKCU (nunca las del juego ni las de Windows)."""
    BASE = r"Software\ZDGE-test-overlay"

    def setUp(self):
        import winreg
        import overlayfix
        self.ov, self.winreg = overlayfix, winreg
        self.patches = [mock.patch.object(overlayfix, "LAYERS", self.BASE + r"\Layers"),
                        mock.patch.object(overlayfix, "GPU_PREFS", self.BASE + r"\Gpu"),
                        mock.patch.object(overlayfix, "GAME_CFG", self.BASE + r"\GameCfg")]
        for x in self.patches:
            x.start()
        self.tmp = tempfile.TemporaryDirectory()
        self.data, self.game = Path(self.tmp.name), r"C:\Games\G\g.exe"
        paths.write_state(self.data / "present.json", {"g.exe": {"exe": "g.exe", "path": self.game,
                                                                 "last": {"t": 1, "fps": 100}}})

    def tearDown(self):
        for x in self.patches:
            x.stop()
        self.tmp.cleanup()
        import subprocess
        subprocess.run(["reg", "delete", "HKCU\\" + self.BASE, "/f"], capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)

    def _get(self, key):
        return self.ov._reg_get(self.winreg.HKEY_CURRENT_USER, key, self.game)

    def test_fso_is_restored_exactly(self):
        hkcu = self.winreg.HKEY_CURRENT_USER
        self.ov._reg_set(hkcu, self.ov.LAYERS, self.game, "~ DISABLEDXMAXIMIZEDWINDOWEDMODE HIGHDPIAWARE")
        self.assertTrue(self.ov.apply(self.data, "g.exe", "fso")["ok"])
        self.assertEqual(self._get(self.ov.LAYERS), "~ HIGHDPIAWARE")
        self.ov.undo(self.data, "g.exe")
        self.assertEqual(self._get(self.ov.LAYERS), "~ DISABLEDXMAXIMIZEDWINDOWEDMODE HIGHDPIAWARE")
        self.assertNotIn("g.exe", paths.read_state(self.data / "overlay_fixes.json", {}))

    def test_windowed_value_is_removed_when_there_was_none(self):
        self.ov.apply(self.data, "g.exe", "windowed")
        self.assertIn("SwapEffectUpgradeEnable=1", self._get(self.ov.GPU_PREFS))
        self.ov.undo(self.data, "g.exe")
        self.assertIsNone(self._get(self.ov.GPU_PREFS))

    def test_unmeasured_game_is_refused(self):
        with self.assertRaises(ValueError):
            self.ov.apply(self.data, "other.exe", "windowed")


class SingleEngine(unittest.TestCase):
    def test_second_engine_is_refused_and_a_busy_port_does_not_matter(self):
        import socket
        import subprocess
        import sys
        squat = socket.socket()
        with contextlib.suppress(OSError):
            squat.bind(("127.0.0.1", 47653))  # el puerto de antes, ocupado por «otro programa»
        self.addCleanup(squat.close)
        # nombre propio de la prueba: con el motor de verdad en marcha (el instalado) el de siempre ya está cogido
        code = (f"import paths,sys; paths.ENGINE_MUTEX += '-prueba-{os.getpid()}'; l=paths.engine_lock();"
                " print(int(l is not None), int(paths.engine_running()));"
                "sys.stdout.flush(); sys.stdin.read()")
        first = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                 creationflags=subprocess.CREATE_NO_WINDOW, cwd=Path(__file__).parent)
        self.addCleanup(first.kill)
        self.assertEqual(first.stdout.readline().split(), ["1", "1"])  # el puerto ocupado no lo impide
        second = subprocess.run([sys.executable, "-c", code], input="", capture_output=True, text=True,
                                creationflags=subprocess.CREATE_NO_WINDOW, cwd=Path(__file__).parent)
        self.assertEqual(second.stdout.split(), ["0", "1"])

    def test_a_retry_in_the_same_engine_keeps_its_own_lock(self):
        """zdge.py service reintenta watch() en el mismo proceso: no puede tomarse a sí mismo por otro motor (20-12)."""
        import subprocess
        import sys
        code = (f"import gamemode,paths,sys; paths.ENGINE_MUTEX += '-reintento-{os.getpid()}';"
                " a=gamemode._single_instance(); b=gamemode._single_instance(); print(int(a is b));"
                "sys.stdout.flush(); sys.stdin.read()")
        first = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                 creationflags=subprocess.CREATE_NO_WINDOW, cwd=Path(__file__).parent)
        self.addCleanup(first.kill)
        self.assertEqual(first.stdout.readline().strip(), "1")
        other = subprocess.run([sys.executable, "-c", code], input="", capture_output=True, text=True,
                               creationflags=subprocess.CREATE_NO_WINDOW, cwd=Path(__file__).parent)
        self.assertIn("ya está abierto", other.stderr)  # otro proceso sigue sin poder


class GameBarListNeedsGpu(unittest.TestCase):
    def test_app_in_game_bar_list_counts_only_while_drawing_3d(self):
        import games
        import gamemode
        import native
        with tempfile.TemporaryDirectory() as d, mock.patch.object(games, "windows_games",
                                                                   return_value={"python.exe": "C:/x/python.exe"}):
            lib = games.Library({"targets": []}, Path(d) / "learned.json")
            self.assertTrue(lib.needs_gpu("python.exe"))
            self.assertFalse(lib.needs_gpu("cs2.exe"))
            gpu = mock.Mock()
            with mock.patch.object(native, "foreground_pid", return_value=os.getpid()):
                gpu.read.return_value = {os.getpid(): 0.0}  # la ventana delante, sin dibujar: una app
                stable = games.Stable()
                self.assertIsNone(gamemode.find_game(lib, stable, gpu))
                gpu.read.return_value = {os.getpid(): 60.0}  # dibujando en 3D: un juego
                found = None
                for _ in range(6):
                    found = gamemode.find_game(lib, stable, gpu) or found
                self.assertIsNotNone(found)


class RestoreOpensOnlyOurs(unittest.TestCase):
    def _table(self, name):
        import native
        me = native.procs()[os.getpid()]
        return {os.getpid(): mock.Mock(name=name, ctime=me.ctime, pid=os.getpid())}, me.ctime

    def test_wrong_name_or_protected_process_is_never_opened(self):
        import gamemode
        import psutil
        table, ct = self._table("x")
        table[os.getpid()].name = "python.exe"
        with mock.patch.object(psutil, "Process") as op:
            self.assertIsNone(gamemode._open(os.getpid(), ct, table, "notepad.exe"))
            table[os.getpid()].name = "EasyAntiCheat_launcher.exe"
            self.assertIsNone(gamemode._open(os.getpid(), ct, table, "EasyAntiCheat_launcher.exe"))
            op.assert_not_called()

    def test_confined_discord_is_still_restored(self):
        import gamemode
        table, ct = self._table("x")
        table[os.getpid()].name = "Discord.exe"
        with mock.patch.object(gamemode.psutil, "Process") as op:
            op.return_value.create_time.return_value = ct
            self.assertIsNotNone(gamemode._open(os.getpid(), ct, table, "Discord.exe", confined=True))


class PresentMonTail(unittest.TestCase):
    def test_quoted_commas_do_not_shift_columns_and_partial_line_is_ignored(self):
        import overlayfix
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "pm.csv"
            rows = ["Application,ProcessID,Runtime,PresentMode"]
            rows += ['"My, Game.exe",42,DXGI,Hardware: Independent Flip'] * 5
            rows += ['other.exe,7,DXGI,Composed: Flip']
            f.write_text("\n".join(rows) + "\n" + '"My, Game.exe",42,DXGI,Hardware: Legacy Fl', encoding="utf-8")
            mode, rt, hdr = overlayfix.tail_mode(f, 42)
            self.assertEqual((mode, rt), ("Hardware: Independent Flip", "DXGI"))
            self.assertEqual(overlayfix.tail_mode(f, 42, hdr)[0], "Hardware: Independent Flip")


class LoggedErrors(unittest.TestCase):
    def test_errors_are_logged_once_per_window_and_never_raised(self):
        import io
        paths._LOGGED.clear()
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            for _ in range(5):
                with paths.logged("prueba.sitio"):
                    raise KeyError("x")
        self.assertEqual(out.getvalue().count("prueba.sitio: KeyError"), 1)


class LegacyJournalsAdopted(unittest.TestCase):
    def test_old_journals_are_adopted_filtered_once(self):
        import native
        import zdge
        with tempfile.TemporaryDirectory() as d, FakeHklm() as reg, mock.patch.object(zdge, "DATA", Path(d)), \
                mock.patch.object(native, "is_admin", return_value=True):
            data = Path(d)
            import fixes as fx
            (data / "fixes_backup.json").write_text(json.dumps([
                {"path": fx.IFEO + "\\game.exe\\PerfOptions", "values": {}, "desc": "ok"},
                {"path": r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run", "values": {"x": ["evil", 1]}, "desc": "no"}]))
            (data / "ifeo.json").write_text(json.dumps(["game.exe", "..\\x.exe", 5]))
            (data / "net_backup.json").write_text(json.dumps([{"kind": "pm", "key": r"SOFTWARE\Run", "prev": 0}]))
            self.assertEqual(sorted(zdge.adopt_legacy_journals()), ["fixes_backup.json", "ifeo.json"])
            self.assertEqual([i["desc"] for i in paths.read_state(data / "fixes_backup.json")], ["ok"])
            self.assertEqual(paths.read_state(data / "ifeo.json"), ["game.exe"])
            self.assertFalse((data / "net_backup.json").exists())  # nada válido: apartado
            n = len(reg.reg)
            self.assertEqual(zdge.adopt_legacy_journals(), [])  # una sola vez
            self.assertEqual(len(reg.reg), n)

    def test_match_journals_left_by_the_old_engine_are_adopted_on_update(self):
        """Al actualizar en plena partida, el motor anterior pudo dejar un servicio sin reanudar: el nuevo lo sigue
        intentando (solo servicios que ZDGE puede pausar) en vez de olvidarlo."""
        import native
        import zdge
        with tempfile.TemporaryDirectory() as d, FakeHklm(), mock.patch.object(zdge, "DATA", Path(d)), \
                mock.patch.object(native, "is_admin", return_value=True):
            data = Path(d)
            (data / "hibernated_services.json").write_text(json.dumps(["WdiSystemHost", "WinDefend", "../x"]))
            (data / "power_mode.json").write_text(json.dumps({"prev": "00000000-0000-0000-0000-000000000000", "x": 1}))
            self.assertEqual(sorted(zdge.adopt_legacy_journals()), ["hibernated_services.json", "power_mode.json"])
            self.assertEqual(paths.read_state(data / "hibernated_services.json"), ["WdiSystemHost"])
            self.assertEqual(paths.read_state(data / "power_mode.json"), {"prev": "00000000-0000-0000-0000-000000000000"})

    def test_untrusted_frame_trace_journal_still_stops_zdge_session(self):
        import frametrace
        with tempfile.TemporaryDirectory() as d, mock.patch.object(frametrace, "stop_session") as stop, \
                mock.patch.object(paths, "elevated", return_value=True):
            etl = Path(d) / "reports" / "f.etl"
            etl.parent.mkdir()
            etl.write_bytes(b"x")
            (Path(d) / "frames_trace.json").write_text(json.dumps({"etl": str(etl)}), encoding="utf-8")
            frametrace.recover(Path(d) / "frames_trace.json")
            stop.assert_called_once()  # la sesión de nombre fijo se para: no seguiría grabando mientras juegas
            self.assertTrue(etl.exists())  # pero un diario no fiable no decide qué archivo se borra


class CompareMode(unittest.TestCase):
    def _write(self, f, rows):
        f.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    def _row(self, ab, fps, minutes=20, p1=100.0, st=10.0, game="Fortnite.exe"):
        return {"game": game, "ab": ab, "minutes": minutes, "metrics": {"avg_fps": fps, "p1_low": p1, "stutter_per_min": st}}

    def test_alternates_and_repeats_a_match_that_did_not_count(self):
        import compare
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "sessions.jsonl"
            self.assertEqual(compare.next_condition(f, "Fortnite.exe"), "off")
            self._write(f, [self._row("off", 150)])
            self.assertEqual(compare.next_condition(f, "fortnite.exe"), "on")
            self._write(f, [self._row("off", 150), self._row("on", 160, minutes=2)])  # corta: se repite
            self.assertEqual(compare.next_condition(f, "Fortnite.exe"), "on")
            self._write(f, [self._row("off", 150), self._row("on", 160, game="cs2.exe")])  # otro juego no cuenta
            self.assertEqual(compare.next_condition(f, "Fortnite.exe"), "on")

    def test_results_and_confidence_interval(self):
        import compare
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "sessions.jsonl"
            rows = [self._row("off", x) for x in (150, 152, 148, 151)] + [self._row("on", x) for x in (160, 162, 158, 161)]
            self._write(f, rows)
            r = compare.results(f, "Fortnite.exe")
            self.assertEqual((r["n_on"], r["n_off"]), (4, 4))
            self.assertAlmostEqual(r["diff"]["avg"]["abs"], 10.0)
            self.assertTrue(r["diff"]["avg"]["sure"])
            self.assertIn("mejor con ZDGE", compare.render(r))
            self._write(f, rows[:1] + rows[4:5])
            r = compare.results(f, "Fortnite.exe")
            self.assertIsNone(r["diff"]["avg"]["ci"])  # 1 y 1: sin intervalo, y se dice

    def test_measure_only_session_changes_nothing(self):
        import gamemode
        import native
        import psutil
        import compare
        with tempfile.TemporaryDirectory() as d:
            cfg = compare.measure_only_cfg({"never_touch": [], "targets": [], "suspend": ["python.exe"],
                                            "hibernate_services": ["WSearch"]})
            s = gamemode.Session(native.Ref(os.getpid()), cfg, [psutil.cpu_count() - 1], Path(d))
            self.assertTrue(s.measure_only)
            self.assertEqual((s.isolate, s.suspend, s.hibernate, s.light, s.cfg_dpc), (False, set(), [], [], False))
            self.assertEqual(s.set_suspend(["python.exe"]), (0, 0))
            # Fase 4: el brazo «off» del A/B no toca energía, reloj, teclas de accesibilidad, portátil ni prioridad,
            # y no lanza la traza DPC (correría dentro de la partida y la contaminaría)
            m = mock.MagicMock()
            with mock.patch.multiple(s, _card=m.card, _act=m.act, _remember_path=m.path, _start_presentmon=m.pm,
                                     _kernel_start=m.kernel, refresh=m.refresh, _status=m.status, _power=m.power,
                                     _timer=m.timer, _laptop=m.laptop), \
                    mock.patch.object(native, "access_hotkeys_off", m.keys), \
                    mock.patch.object(native, "is_admin", return_value=True), \
                    mock.patch.object(gamemode.culprit, "Sampler"), \
                    mock.patch.object(gamemode, "_cpu_snapshot"), \
                    mock.patch.object(gamemode.dpc, "Capture") as capture, \
                    mock.patch.object(psutil.Process, "nice") as nice:
                s.start()
            for name in ("power", "timer", "laptop", "keys"):
                getattr(m, name).assert_not_called()
            capture.assert_not_called()
            self.assertFalse([c for c in nice.call_args_list if c.args or c.kwargs])  # ni subir la prioridad del juego
            with contextlib.suppress(Exception):
                s.perf and s.perf.close()


class FriendlyNames(unittest.TestCase):
    """Inicio y Partidas enseñan nombres que la gente reconoce, no el del .exe."""

    def test_unreal_shipping_suffix_is_not_part_of_the_name(self):
        import appinfo
        self.assertEqual(appinfo.pretty_stem("SilverPalaceClient-Win64-Shipping"), "Silver Palace Client")
        self.assertEqual(appinfo.pretty_stem("EpicGamesLauncher"), "Epic Games Launcher")

    def test_well_known_culprit_takes_the_icon_of_its_main_program(self):
        import ui_apps
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "7-Zip").mkdir()
            (Path(d) / "7-Zip" / "7zFM.exe").write_bytes(b"")
            with mock.patch.dict(os.environ, {"ProgramFiles": d, "ProgramFiles(x86)": d}):
                self.assertEqual(ui_apps._well_known("7z.exe"), str(Path(d) / "7-Zip" / "7zFM.exe"))
                self.assertEqual(ui_apps._well_known("unknown.exe"), "")


class TimerRequest(unittest.TestCase):
    def test_timer_request_turns_off_ecoqos_and_puts_it_back(self):
        import native
        me = os.getpid()
        before = native.get_power_throttling(me)
        if before is None:
            self.skipTest("Power throttling no disponible")
        native.set_eco_qos(me, True)
        try:
            native.set_timer_resolution(1.0)
            ctl, state = native.get_power_throttling(me)
            self.assertEqual(ctl & 0x5, 0x5)
            self.assertEqual(state & 0x5, 0)
            native.set_timer_resolution(None)
            self.assertEqual(native.get_power_throttling(me), [1, 1])
        finally:
            native.set_timer_resolution(None)
            native.set_power_throttling(me, before)


class GameRules(unittest.TestCase):
    def test_only_what_the_rule_names_changes(self):
        import rules
        cfg = {"isolate": True, "suspend": ["discord.exe"], "hibernate_services": ["WSearch"], "touch_game": [],
               "aggressive_services": True, "light_mode": "on",
               "game_rules": {"Fortnite.exe": {"services": False, "freeze": False, "bogus": True}, "x.txt": {"p_cores": False}}}
        c, rule = rules.apply(cfg, "fortnite.exe", ["WSearch"])
        self.assertEqual(rule, {"services": False, "freeze": False})
        self.assertEqual((c["isolate"], c["suspend"], c["hibernate_services"], c["light_mode"]), (True, [], [], "off"))
        self.assertEqual(cfg["suspend"], ["discord.exe"])  # la config general queda igual
        self.assertEqual(rules.apply(cfg, "cs2.exe", [])[0], cfg)  # sin regla: lo general
        c, _ = rules.apply({"touch_game": [], "game_rules": {"a.exe": {"priority": True, "p_cores": False}}}, "A.exe", [])
        self.assertEqual((c["touch_game"], c["isolate"]), (["A.exe"], False))
        self.assertEqual(rules.clean({"x.txt": {"p_cores": False}, "b.exe": {"p_cores": "no"}}), {})

    def test_game_mode_off_for_one_game_only_measures(self):
        import compare
        import rules
        cfg = {"isolate": True, "suspend": ["discord.exe"], "touch_game": ["l4d2.exe"],
               "game_rules": {"FortniteClient-Win64-Shipping.exe": {"off": True}}}
        c, rule = rules.apply(cfg, "fortniteclient-win64-shipping.exe", [])
        self.assertEqual(rule, {"off": True})
        self.assertTrue(c["measure_only"])
        self.assertEqual({k: c[k] for k in compare.MEASURE_ONLY}, compare.MEASURE_ONLY)
        self.assertEqual(rules.apply(cfg, "l4d2.exe", [])[0], cfg)  # los demás juegos, como siempre

    def test_rule_without_freeze_keeps_apps_running_mid_match(self):
        import gamemode
        s = gamemode.Session.__new__(gamemode.Session)
        s.rule, s.suspend, s.touched = {"freeze": False}, set(), {}
        self.assertEqual(s.set_suspend(["discord.exe"]), (0, 0))
        self.assertEqual(s.suspend, set())


class OverlayGraph(unittest.TestCase):
    def test_graph_points_keep_spikes_and_stay_small(self):
        import sensors
        f = [7.0] * 1500
        f[999] = 45.0
        g = sensors.graph_points(f)
        self.assertEqual(len(g), sensors.GRAPH_POINTS)
        self.assertIn(45.0, g)  # el tirón no se pierde al reducir
        self.assertEqual(sensors.graph_points([5.0, 6.0]), [5.0, 6.0])


class GameInBackground(unittest.TestCase):
    """Con Alt+Tab muchos juegos se limitan solos a 30 FPS: esos ratos no son cómo va el juego y no cuentan."""

    def test_background_stretches_are_left_out_of_the_metrics(self):
        import bench
        ft = [5.0] * 12000 + [33.3] * 900 + [5.0] * 12000  # 60 s a 200 FPS, 30 s detrás a 30 FPS, 60 s a 200 FPS
        away = [[60_000, 90_000]]
        m_all, _ = bench.analyze(ft, "x.exe")
        m, _ = bench.analyze(ft, "x.exe", None, away)
        self.assertLess(m_all["p1_low"], 31)
        self.assertGreater(m["p1_low"], 190)
        self.assertEqual(m["away_s"], 30)
        self.assertEqual(m["matches"], m_all["matches"])  # un Alt+Tab no es otra partida
        self.assertEqual(m["split"], "unverified")  # sin log del juego sigue sin verificar

    def test_open_background_span_lasts_until_the_end_and_log_states_are_kept(self):
        import bench
        import matchlog
        segs = [(0.0, 10_000.0, "lobby"), (10_000.0, 100_000.0, matchlog.MATCH)]
        out = bench.without_away([5.0] * 20000, segs, [[50_000, None]])
        self.assertEqual(out, [(0.0, 10_000.0, "lobby"), (10_000.0, 50_000.0, matchlog.MATCH),
                               (50_000.0, 100_000.0, bench.AWAY)])
        self.assertIs(bench.without_away([5.0], segs, []), segs)

    def test_session_records_when_the_game_goes_behind(self):
        import gamemode
        import native
        s = gamemode.Session.__new__(gamemode.Session)
        s.game, s.game_name, s.front, s.away, s.pm_t0 = mock.Mock(pid=10), "g.exe", None, [], 1.0
        table = {20: mock.Mock(ppid=1, name="discord.exe")}
        table[20].name = "discord.exe"
        with mock.patch.object(native, "foreground_pid", side_effect=[10, 20, 20, 10]), \
                mock.patch.object(gamemode.time, "perf_counter", side_effect=[2.0, 3.0, 4.0, 5.0]):
            for _ in range(4):
                s._game_in_front(table)
        self.assertEqual(s.away, [[2000.0, 4000.0]])  # se fue a los 2 s, volvió a los 4 s (desde la captura)


class LiveFpsDoesNotStick(unittest.TestCase):
    """Los FPS en directo eran la media desde el principio (las horas de ETW venían en otro reloj): se «pegaban»,
    seguían enseñando el último número sin fotogramas y la lista crecía sin fin."""

    def _live(self, now):
        import livefps
        lv = livefps.Live.__new__(livefps.Live)
        lv.pid, lv.out, lv.freq = 1, None, 10_000_000
        lv.lock = __import__("threading").Lock()
        lv.frames = {k: livefps.deque(maxlen=livefps.MAX_FRAMES) for k in ("dxgi", "d3d9", "dxgk")}
        lv._now = lambda: now[0]
        return lv

    def test_fps_come_from_the_last_second_whatever_clock_etw_uses(self):
        now = [5_000 * 10_000_000]  # QPC de ZDGE
        lv = self._live(now)
        ts = 134_000_000_000_000_000  # hora del sistema (FILETIME): otro reloj, mucho mayor
        for _ in range(20 * 60):  # 20 s a 60 FPS (16,67 ms)...
            ts += 166_667
            lv.frames["dxgi"].append((ts, 16.6667))
        for _ in range(200):  # ...y luego 1 s a 200 FPS
            ts += 50_000
            lv.frames["dxgi"].append((ts, 5.0))
        lv.arrived = now[0]
        snap = lv.snapshot()
        self.assertAlmostEqual(snap["fps"], 200.0, delta=3)  # el último segundo, no la media desde el principio
        now[0] += 4 * 10_000_000  # 4 s sin fotogramas nuevos (captura parada)
        snap = lv.snapshot()
        self.assertIsNone(snap["fps"])  # «sin datos», no el último número para siempre
        self.assertEqual(snap["frames"], [])

    def test_frame_list_is_bounded_and_trimmed_to_the_window(self):
        import livefps
        now = [1]
        lv = self._live(now)
        for i in range(livefps.MAX_FRAMES + 10):
            lv.frames["dxgi"].append((i * 10_000, 1.0))  # 1 ms cada uno
        self.assertEqual(len(lv.frames["dxgi"]), livefps.MAX_FRAMES)
        lv.arrived = now[0]
        lv.snapshot()
        q = lv.frames["dxgi"]
        self.assertLessEqual((q[-1][0] - q[0][0]) / lv.freq, livefps.WINDOW_S)

    def test_engine_restarts_a_dead_capture(self):
        import gamemode
        s = gamemode.Session.__new__(gamemode.Session)
        dead = mock.Mock()
        dead.alive.return_value = False
        s.live, s.live_retry, s.osd_cfg, s.data_dir = dead, 0.0, {"on": False}, Path(tempfile.gettempdir()) / "nada"
        s._live_tick()
        dead.stop.assert_called_once()
        self.assertIsNone(s.live)


class StopReallyStopsTheEngine(unittest.TestCase):
    def test_only_the_engine_of_this_folder_is_found(self):
        import zdge
        root = zdge.ROOT
        procs = [
            mock.Mock(info={"pid": 10, "exe": str(root / "runtime" / "pythonw.exe"),
                            "cmdline": ["pythonw.exe", str(root / "zdge.py"), "service", "--engine"]}),
            mock.Mock(info={"pid": 11, "exe": str(root / "runtime" / "pythonw.exe"),
                            "cmdline": ["pythonw.exe", str(root / "ui_server.py"), "--api-only"]}),
            mock.Mock(info={"pid": 12, "exe": r"C:\\Otra\\pythonw.exe", "cmdline": ["pythonw.exe", r"C:\\Otra\\zdge.py", "service"]}),
            mock.Mock(info={"pid": 13, "exe": str(root / "runtime" / "pythonw.exe"),
                            "cmdline": ["pythonw.exe", str(root / "zdge.py"), "compress", "--dir", "x"]}),
        ]
        with mock.patch.object(zdge.psutil, "process_iter", return_value=procs):
            self.assertEqual([p.info["pid"] for p in zdge._engine_processes()], [10])


if __name__ == "__main__":
    unittest.main()
