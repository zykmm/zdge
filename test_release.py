"""Release/onboarding regressions. No administrator rights or system changes."""
import testenv  # noqa: F401  (lo primero: con administrador, las pruebas tampoco tocan el sistema real)
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import ui_server


class Onboarding(unittest.TestCase):
    def test_install_requires_desktop_binary(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(ui_server, 'ROOT', Path(folder)), mock.patch.object(ui_server, '_runas') as elevate:
            with self.assertRaisesRegex(RuntimeError, 'ZDGE.exe'):
                ui_server.gm_install()
            elevate.assert_not_called()

    def test_without_admin_password_installs_for_the_user(self):
        """PC del trabajo o de la escuela: se cancela el aviso de contraseña y ZDGE se instala igual, sin elevar."""
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(ui_server, 'ROOT', Path(folder)), \
                mock.patch.object(ui_server.native, 'is_admin', return_value=False), \
                mock.patch.object(ui_server, '_runas', return_value=False), \
                mock.patch.object(ui_server, '_run_zdge', return_value=0) as plain:
            (Path(folder) / 'ZDGE.exe').touch()
            self.assertEqual(ui_server.gm_install(), {'requested': True, 'limited': True})
            plain.assert_called_once_with(['install'])

    def test_limited_install_failure_is_reported(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(ui_server, 'ROOT', Path(folder)), \
                mock.patch.object(ui_server.native, 'is_admin', return_value=False), \
                mock.patch.object(ui_server, '_runas', return_value=False), \
                mock.patch.object(ui_server, '_run_zdge', return_value=1):
            (Path(folder) / 'ZDGE.exe').touch()
            with self.assertRaisesRegex(RuntimeError, 'Windows'):
                ui_server.gm_install()

    def test_install_requests_only_engine_registration(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(ui_server, 'ROOT', Path(folder)), \
                mock.patch.object(ui_server.native, 'is_admin', return_value=False), \
                mock.patch.object(ui_server, '_runas', return_value=True) as elevate:
            (Path(folder) / 'ZDGE.exe').touch()
            self.assertEqual(ui_server.gm_install(), {'requested': True})
            elevate.assert_called_once_with(['install'])

    def test_resume_creates_data_directory_on_fresh_install(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(ui_server, 'DATA', Path(folder) / 'new'), mock.patch.object(ui_server.time, 'sleep'), mock.patch.object(ui_server, 'gm_status', return_value={}):
            ui_server._flag('unfreeze.flag')
            self.assertEqual((Path(folder) / 'new/unfreeze.flag').read_text(), '1')

    def test_release_defaults_are_not_personal_configuration(self):
        cfg = json.loads(Path('config.default.json').read_text(encoding='utf-8-sig'))
        self.assertEqual(cfg['targets'], [])
        self.assertEqual(cfg['suspend'], [])
        self.assertEqual(cfg['touch_game'], [])
        self.assertFalse(cfg['aggressive_services'])

    def test_retired_account_endpoints_are_absent(self):
        self.assertNotIn('auth_restore', ui_server.COMMANDS)
        self.assertNotIn('license', ui_server.COMMANDS)


class Cleanup(unittest.TestCase):
    def _run(self, files: dict[str, float], ids=("user_temp",)):
        """Crea archivos con su antigüedad en horas y limpia una carpeta falsa; devuelve (carpeta, resultado)."""
        import cleanup
        d = tempfile.mkdtemp()
        root = Path(d)
        now = time.time()
        for rel, hours in files.items():
            f = root / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b"x" * 100)
            os.utime(f, (now - hours * 3600, now - hours * 3600))
        fake = {"user_temp": ("system", "t", "t", lambda: [root], True)}
        with mock.patch.object(cleanup, "LOCATIONS", fake), mock.patch.object(cleanup, "_recycle_bin", lambda: (0, 0)):
            res = cleanup.apply([{"id": i} for i in ids])
        return root, res

    def test_only_old_files_are_removed_and_root_survives(self):
        root, res = self._run({"old.tmp": 48, "new.tmp": 1, "sub/old.bin": 72})
        self.assertTrue(root.is_dir(), "la carpeta raíz nunca se borra")
        self.assertFalse((root / "old.tmp").exists())
        self.assertTrue((root / "new.tmp").exists(), "lo reciente (menos de 24 h) se respeta")
        self.assertFalse((root / "sub").exists(), "las subcarpetas vacías sí se quitan")
        self.assertEqual(res["user_temp"]["files"], 2)

    def test_logs_and_live_databases_are_kept(self):
        root, _ = self._run({"app.log": 99, "x.lock": 99, "db.db-wal": 99})
        self.assertEqual(sorted(p.name for p in root.iterdir()), ["app.log", "db.db-wal", "x.lock"])

    def test_empty_root_is_not_deleted(self):
        root, _ = self._run({"a.tmp": 48})
        self.assertTrue(root.is_dir())

    def test_unselected_categories_are_untouched(self):
        root, res = self._run({"a.tmp": 48}, ids=("wer",))
        self.assertTrue((root / "a.tmp").exists())

    def test_never_lists_prefetch_program_files_or_zdge_data(self):
        import cleanup
        roots = [str(r).lower() for (_g, _e, _n, loc, _d) in cleanup.LOCATIONS.values() for r in loc() if r]
        self.assertFalse(any("prefetch" in r for r in roots))
        self.assertFalse(any("program files" in r or "\\system32" in r for r in roots))
        # cachés de shaders: borrarlas da tirones en las próximas partidas
        self.assertFalse(any(x in r for r in roots for x in ("dxcache", "glcache", "d3dscache", "shadercache")))
        self.assertTrue(cleanup._forbidden(Path.home()))
        self.assertTrue(cleanup._forbidden(Path("C:\\")))

    def test_non_regenerable_things_are_opt_in_and_reversible(self):
        import cleanup
        self.assertFalse(cleanup.LOCATIONS["old_installers"][4], "los instaladores de Descargas vienen sin marcar")
        self.assertFalse(cleanup.SPECIAL["recycle_bin"][3], "vaciar la papelera viene sin marcar")
        d = Path(tempfile.mkdtemp())
        old, new = d / "old-setup.exe", d / "new-setup.exe"
        for f in (old, new):
            f.write_bytes(b"x")
        os.utime(old, (time.time() - 40 * 86400,) * 2)
        sent = []
        fake = {"old_installers": ("user", "i", "i", lambda: [d], False)}
        with mock.patch.object(cleanup, "LOCATIONS", fake), mock.patch.object(cleanup, "_recycle_bin", lambda: (0, 0)), \
                mock.patch.object(cleanup, "to_recycle_bin", lambda ps: sent.extend(ps) or True):
            cleanup.apply([{"id": "old_installers"}])
        self.assertEqual(sent, [old], "solo el viejo, y a la papelera (no se borra)")
        self.assertTrue(old.exists() and new.exists())

    def test_uninstall_leftovers_skip_apps_still_installed(self):
        import apps
        installed = {"apps": [{"name": "Python 3.13.0 (64-bit)", "location": ""}], "sizing": False}
        with mock.patch.object(apps, "list_apps", lambda: installed):
            self.assertEqual(apps.leftovers({"DisplayName": "Python 3.12.1 (64-bit)", "Publisher": "PSF"}), [],
                             "otra versión con el mismo nombre sigue instalada: su carpeta no es un resto")
        self.assertEqual(apps._norm("Discord 1.0.9 (x64)"), "discord")
        self.assertEqual(apps._msi_args("MsiExec.exe /I{12345678-1234-1234-1234-123456789012}"),
                         "/X{12345678-1234-1234-1234-123456789012}")

    def test_service_repair_commands_are_gone(self):
        import audit
        self.assertFalse(hasattr(audit, "set_manual"))
        self.assertFalse(hasattr(audit, "restore_services"))


class LocalServer(unittest.TestCase):
    """La API local: solo 127.0.0.1, con token, y sin entregar el token a otra web (DNS rebinding)."""

    @classmethod
    def setUpClass(cls):
        import threading
        from http.server import ThreadingHTTPServer
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), ui_server.Handler)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def _get(self, path, host=None, headers=None, method="GET"):
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        h = {"Host": host or f"127.0.0.1:{self.port}", **(headers or {})}
        c.request(method, path, body=b"{}" if method == "POST" else None, headers=h)
        r = c.getresponse()
        return r.status, r.read()

    def test_index_needs_token(self):
        if not (ui_server.DIST / "index.html").exists():
            self.skipTest("ui/dist sin compilar")
        self.assertEqual(self._get("/")[0], 403)
        code, body = self._get(f"/?t={ui_server.TOKEN}")
        self.assertEqual(code, 200)
        self.assertIn(ui_server.TOKEN.encode(), body)

    def test_foreign_host_is_rejected_even_with_token(self):
        self.assertEqual(self._get(f"/?t={ui_server.TOKEN}", host=f"evil.example:{self.port}")[0], 403)
        self.assertEqual(self._get("/invoke/app_version", host=f"evil.example:{self.port}", method="POST",
                                   headers={"X-ZDGE": ui_server.TOKEN})[0], 403)

    def test_commands_need_token_and_unknown_ones_fail(self):
        self.assertEqual(self._get("/invoke/app_version", method="POST")[0], 403)
        ok = self._get("/invoke/app_version", method="POST", headers={"X-ZDGE": ui_server.TOKEN})
        self.assertEqual(ok[0], 200)
        self.assertEqual(self._get("/invoke/debloat_list", method="POST", headers={"X-ZDGE": ui_server.TOKEN})[0], 404)

    def test_open_url_only_opens_project_links(self):
        with mock.patch.object(ui_server.os, "startfile", create=True) as start:
            ui_server.open_url({"url": "https://evil.example/"})
            ui_server.open_url({"url": "file:///C:/Windows/System32/calc.exe"})
            start.assert_not_called()
            ui_server.open_url({"url": "https://github.com/zykmm/zdge/issues"})
            start.assert_called_once()


class Paths(unittest.TestCase):
    def test_program_files_install_keeps_data_in_localappdata(self):
        import paths
        with mock.patch.dict(os.environ, {"ProgramFiles": "C:\\Program Files", "LOCALAPPDATA": "C:\\U\\Local"}), \
                mock.patch.object(paths, "APP", Path("C:\\Program Files\\ZDGE")):
            os.environ.pop("ZDGE_HOME", None)
            self.assertEqual(paths._home(), Path("C:\\U\\Local\\ZDGE"))

    def test_source_checkout_keeps_data_next_to_code(self):
        import paths
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ZDGE_HOME", None)
            with mock.patch.object(paths, "APP", Path("D:\\src\\zdge")):
                self.assertEqual(paths._home(), Path("D:\\src\\zdge"))


    def test_per_user_install_keeps_data_out_of_the_program_folder(self):
        # cada actualización vacía %LOCALAPPDATA%\Programs\ZDGE: las partidas no pueden vivir ahí
        import paths
        with mock.patch.dict(os.environ, {"ProgramFiles": "C:\\Program Files", "LOCALAPPDATA": "C:\\U\\Local"}), \
                mock.patch.object(paths, "APP", Path("C:\\U\\Local\\Programs\\ZDGE")):
            os.environ.pop("ZDGE_HOME", None)
            self.assertEqual(paths._home(), Path("C:\\U\\Local\\ZDGE"))


class History(unittest.TestCase):
    """migrate.py: las partidas de otra copia de ZDGE se juntan con las de la instalada, sin duplicar ni perder."""

    @staticmethod
    def _row(ts, game, csv=""):
        return json.dumps({"ts": ts, "game": game, "minutes": 10, "csv": csv, "metrics": {"avg_fps": 100}})

    def test_merge_adds_missing_sessions_in_date_order_without_duplicates(self):
        import migrate
        with tempfile.TemporaryDirectory() as d:
            src, dst = Path(d) / "old" / "sessions.jsonl", Path(d) / "new" / "sessions.jsonl"
            src.parent.mkdir(); dst.parent.mkdir()
            src.write_text("\n".join([self._row("2026-12-07 14:12", "a.exe", "f1.csv"),
                                      self._row("2026-12-09 18:21", "b.exe", "f2.csv"), "basura"]) + "\n", encoding="utf-8")
            dst.write_text(self._row("2026-12-09 18:21", "b.exe", "f2.csv") + "\n"
                           + self._row("2026-12-10 12:50", "c.exe") + "\n", encoding="utf-8")
            self.assertEqual(migrate.merge_sessions(src, dst), 1)
            ts = [json.loads(x)["ts"] for x in dst.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(ts, ["2026-12-07 14:12", "2026-12-09 18:21", "2026-12-10 12:50"])
            self.assertEqual(migrate.merge_sessions(src, dst), 0)  # otra vez: nada nuevo
            self.assertTrue(dst.with_name("sessions.jsonl.before-import").exists())
            self.assertTrue(src.exists())  # el origen nunca se toca

    def test_import_copies_captures_and_keeps_existing_ones(self):
        import migrate
        with tempfile.TemporaryDirectory() as d:
            src, dst = Path(d) / "old", Path(d) / "new"
            (src / "reports").mkdir(parents=True); (dst / "reports").mkdir(parents=True)
            (src / "sessions.jsonl").write_text(self._row("2026-12-07 14:12", "a.exe", "f1.csv") + "\n", encoding="utf-8")
            (src / "reports" / "f1.csv").write_text("old", encoding="utf-8")
            (src / "reports" / "same.csv").write_text("old", encoding="utf-8")
            (dst / "reports" / "same.csv").write_text("mine", encoding="utf-8")
            self.assertEqual(migrate.import_data(src, dst), 1)
            self.assertEqual((dst / "reports" / "f1.csv").read_text(encoding="utf-8"), "old")
            self.assertEqual((dst / "reports" / "same.csv").read_text(encoding="utf-8"), "mine")

    def test_installed_engine_collects_registered_homes_once(self):
        import migrate, paths
        with tempfile.TemporaryDirectory() as d:
            local, old = Path(d) / "Local", Path(d) / "src" / "data"
            data = local / "ZDGE" / "data"
            old.mkdir(parents=True); data.mkdir(parents=True)
            (old / "sessions.jsonl").write_text(self._row("2026-12-07 14:12", "a.exe") + "\n", encoding="utf-8")
            (local / "ZDGE" / "homes.json").write_text(json.dumps({"homes": [str(old)]}), encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if k != "ZDGE_HOME"}
            env["LOCALAPPDATA"] = str(local)
            with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(paths, "HOME", local / "ZDGE"), \
                    mock.patch.object(paths, "DATA", data), mock.patch.object(paths, "APP", local / "ZDGE"):
                self.assertEqual(migrate.run(data), 1)
                self.assertEqual(migrate.run(data), 0)  # recordado en imported.json
                self.assertEqual(migrate.run(Path(d) / "otra"), 0)  # solo la carpeta de datos real
            self.assertEqual(len((data / "sessions.jsonl").read_text(encoding="utf-8").splitlines()), 1)

    def test_tests_never_touch_real_history(self):
        import migrate
        with mock.patch.dict(os.environ, {"ZDGE_HOME": "X"}):
            self.assertEqual(migrate.run(Path("X") / "data"), 0)


class OverlayVisible(unittest.TestCase):
    """¿Se ve el overlay encima del juego? Lo medido por PresentMon decide; el arreglo es por juego y reversible."""

    def env(self, **k):
        return {"nvidia": False, "mpo_off": False, "fso": [], "windowed": True, **k}

    def test_exclusive_opengl_on_nvidia_offers_the_driver_setting(self):
        import overlayfix as o
        e = {"exe": "javaw.exe", "last": {"mode": "Hardware: Legacy Flip", "runtime": "Other", "t": 1}}
        self.assertEqual(o.diagnose(e, {}, self.env(nvidia=True))["fix"], "nv_dxgi")
        d = o.diagnose(e, {}, self.env())  # AMD/Intel: no hay ajuste del driver, solo el del juego
        self.assertEqual((d["state"], d["fix"]), ("hidden", None))

    def test_exclusive_directx_offers_fso_only_when_someone_removed_it(self):
        import overlayfix as o
        e = {"exe": "game.exe", "last": {"mode": "Hardware: Legacy Flip", "runtime": "DXGI", "t": 1}}
        self.assertEqual(o.diagnose(e, {}, self.env(fso=["HKCU"]))["fix"], "fso")
        self.assertIsNone(o.diagnose(e, {}, self.env())["fix"])

    def test_independent_flip_is_fine_and_composed_never_offers_to_turn_mpo_on(self):
        import overlayfix as o
        ok = {"exe": "valorant.exe", "last": {"mode": "Hardware Composed: Independent Flip", "runtime": "DXGI", "t": 1}}
        self.assertEqual(o.diagnose(ok, {}, self.env())["state"], "ok")
        comp = {"exe": "x.exe", "last": {"mode": "Composed: Flip", "runtime": "DXGI", "osd": True, "t": 1}}
        comp["with_osd"] = comp["last"]
        # MPO apagado (casi siempre a propósito, contra parpadeos): se dice, pero ya no se ofrece encenderlo
        d = o.diagnose(comp, {}, self.env(mpo_off=True))
        self.assertEqual((d["state"], d["fix"]), ("composed", None))
        self.assertEqual(o.diagnose(comp, {}, self.env())["state"], "composed")  # MPO encendido y aun así compuesto

    def test_whole_pc_overlay_changes_are_gone(self):
        """MPO y el FSE global cambiaban todo el PC solo para ver el overlay: ni se ofrecen ni se aceptan."""
        import overlayfix as o
        e = {"exe": "game.exe", "last": {"mode": "Hardware: Legacy Flip", "runtime": "DXGI", "t": 1}}
        self.assertIsNone(o.diagnose(e, {}, self.env(fso=["global"]))["fix"])
        self.assertEqual(o.diagnose(e, {}, self.env(fso=["global", "HKCU"]))["fix"], "fso")
        with tempfile.TemporaryDirectory() as d:
            self.assertFalse(o.handle(Path(d), {"id": "1", "op": "apply", "fix": "mpo", "exe": "game.exe"})["ok"])
            self.assertFalse(o.handle(Path(d), {"id": "2", "op": "apply", "fix": "mpo", "exe": ""})["ok"])

    def test_applied_fix_waits_for_the_next_match_then_is_verified(self):
        import overlayfix as o
        e = {"exe": "javaw.exe", "last": {"mode": "Hardware: Legacy Flip", "runtime": "Other", "t": 100}}
        fixes = {"javaw.exe": {"ops": [{"op": "nv"}], "t": 200}}
        self.assertEqual(o.diagnose(e, fixes, self.env(nvidia=True))["state"], "pending")
        e["last"] = {"mode": "Hardware Composed: Independent Flip", "runtime": "Other", "t": 300}
        d = o.diagnose(e, fixes, self.env(nvidia=True))
        self.assertEqual((d["state"], d["verified"]), ("ok", True))

    def test_fix_that_did_not_work_is_undone_by_itself(self):
        import overlayfix as o
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "overlay_fixes.json").write_text(json.dumps({"javaw.exe": {"exe": "javaw.exe", "ops": [], "t": 100}}))
            o.record(d, "javaw.exe", "C:/x/javaw.exe", {"Hardware: Legacy Flip": 90, "Composed: Flip": 10}, "Other", True)
            fixes = json.loads((d / "overlay_fixes.json").read_text())
            fixes["javaw.exe"]["ops"] = [{"op": "windowed", "path": "C:/x/javaw.exe", "old": None}]
            (d / "overlay_fixes.json").write_text(json.dumps(fixes))
            with mock.patch.object(o, "undo", wraps=lambda dd, exe: (o._write(dd / "overlay_fixes.json", {}), {"ok": True})[1]) as u:
                self.assertEqual(o.after_match(d, "javaw.exe"), "failed")
                u.assert_called_once()
            self.assertTrue(json.loads((d / "overlay_fixes.json").read_text())["javaw.exe"]["failed"])

    def test_record_keeps_the_main_mode_and_the_one_with_overlay(self):
        import overlayfix as o
        with tempfile.TemporaryDirectory() as d:
            e = o.record(Path(d), "Game.exe", "C:/g/Game.exe", {"Composed: Flip": 3, "Hardware: Independent Flip": 97}, "DXGI", True, 143.0)
            self.assertEqual((e["last"]["mode"], e["last"]["share"]), ("Hardware: Independent Flip", 97.0))
            self.assertEqual(e["with_osd"]["fps"], 143.0)
            self.assertEqual(o.entry(Path(d))["exe"], "Game.exe")  # sin juego en marcha: el último medido

    def test_live_mode_reads_only_the_tail_of_the_capture(self):
        import overlayfix as o
        with tempfile.TemporaryDirectory() as d:
            csv = Path(d) / "frames.csv"
            rows = ["Application,ProcessID,SwapChainAddress,Runtime,PresentMode,MsBetweenPresents"]
            rows += ["javaw.exe,42,0x1,Other,Hardware: Legacy Flip,2.5"] * 50 + ["dwm.exe,7,0x2,DXGI,Composed: Flip,16"] * 5
            csv.write_text("\n".join(rows) + "\n", encoding="utf-8")
            mode, rt, hdr = o.tail_mode(csv, 42)
            self.assertEqual((mode, rt), ("Hardware: Legacy Flip", "Other"))
            self.assertEqual(o.tail_mode(csv, 999, hdr)[0], None)

    def test_gpu_preference_is_kept_when_windowed_optimization_is_added(self):
        import overlayfix as o
        self.assertEqual(o._set_kv("GpuPreference=2;", "SwapEffectUpgradeEnable", "1"), "GpuPreference=2;SwapEffectUpgradeEnable=1;")
        self.assertEqual(o._set_kv("SwapEffectUpgradeEnable=0;", "SwapEffectUpgradeEnable", "1"), "SwapEffectUpgradeEnable=1;")

    def test_driver_structs_match_what_the_driver_accepts(self):
        import ctypes
        import overlayfix as o
        self.assertEqual(ctypes.sizeof(o._Setting), 12320)  # 12328 (alineado a 8) da -9 en el driver
        self.assertEqual(o._ver(o._Setting, 1), 0x13020)

    def test_report_text_matches_the_measured_mode(self):
        import pacing
        p = {"jitter_pct": 2, "p99_jump_ms": 1, "cap": None, "sim_ceiling": None}
        self.assertNotIn("compuesto", pacing.render(p, {"Hardware: Independent Flip": 895, "Composed: Flip": 105}))
        self.assertIn("exclusiva", pacing.render(p, {"Hardware: Legacy Flip": 100}))


class Monitor(unittest.TestCase):
    """Monitor y overlay: datos honestos (sin dato, sin número), historial que sobrevive a la partida, preferencias."""

    def test_frame_stats_use_the_worst_frames_and_never_invent_lows(self):
        import livefps
        s = livefps.stats([10.0] * 99 + [40.0])
        self.assertEqual(s["fps"], round(1000 * 100 / (99 * 10 + 40), 1))
        self.assertEqual(s["p1"], 25.0)  # el peor 1 % (1 fotograma de 40 ms) = 25 FPS
        self.assertIsNone(s["p01"])      # con 100 fotogramas no hay 0,1 % que medir
        self.assertIsNone(livefps.stats([])["fps"])

    def test_sample_marks_what_is_missing_instead_of_zero(self):
        import sensors
        sp = sensors.Sampler(None, lambda: None)
        sp.nv.h, sp.kmt.h = None, None  # un PC sin NVIDIA ni datos de la gráfica
        r = sp.sample()
        self.assertEqual(r["missing"]["cpu_temp"], "driver")
        self.assertEqual(r["missing"]["fps"], "no_game")
        self.assertIsNone(r["m"]["gpu_temp"])
        self.assertIsNotNone(r["m"]["ram"])

    def test_history_is_kept_and_returned_since_a_time(self):
        import sensors
        with tempfile.TemporaryDirectory() as d:
            mon = sensors.Monitor(Path(d) / "live.json", Path(d) / "live.want")
            mon.hist = [{"t": 1.0}, {"t": 2.0}, {"t": 3.0}]
            with mock.patch.object(mon, "_loop"):
                self.assertEqual([x["t"] for x in mon.latest(2.0)["samples"]], [3.0])
                self.assertEqual(len(mon.latest()["samples"]), 3)
            self.assertTrue((Path(d) / "live.want").exists())  # le pide al motor los FPS en directo

    def test_osd_is_off_unless_turned_on_and_bad_values_fall_back(self):
        import sensors
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "monitor.json"
            self.assertFalse(sensors.osd_prefs(f)["on"])
            f.write_text(json.dumps({"osd": {"on": True, "corner": "xx", "items": []}}), encoding="utf-8")
            p = sensors.osd_prefs(f)
            self.assertTrue(p["on"])
            self.assertEqual(p["corner"], "tl")
            self.assertEqual(p["items"], list(sensors.OSD_ITEMS))
            f.write_text("{roto", encoding="utf-8")
            self.assertFalse(sensors.osd_prefs(f)["on"])

    def test_hotkey_toggles_the_overlay_and_keeps_the_rest_of_the_prefs(self):
        import sensors
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "monitor.json"
            self.assertTrue(sensors.toggle_osd(f))  # sin archivo: lo enciende
            f.write_text(json.dumps({"sel": ["fps"], "range": 1, "osd": {"on": True, "corner": "br"}}), encoding="utf-8")
            self.assertFalse(sensors.toggle_osd(f))
            saved = json.loads(f.read_text(encoding="utf-8"))
            self.assertEqual((saved["sel"], saved["range"], saved["osd"]["corner"]), (["fps"], 1, "br"))
            self.assertFalse(sensors.osd_prefs(f)["on"])
            f.write_text("{roto", encoding="utf-8")
            self.assertTrue(sensors.toggle_osd(f))  # un archivo roto no deja el atajo muerto

    def test_hotkey_thread_starts_and_stops_cleanly(self):
        import gamemode
        hk = gamemode.OsdHotkey(lambda: None)
        ok = hk.start()
        hk.stop()
        self.assertFalse(hk.thread.is_alive())
        if ok:  # si otro programa tiene Ctrl+Mayús+O, start() lo dice y el overlay no enseña el atajo
            self.assertTrue(hk.tid)

    def test_feed_writes_the_overlay_file_and_removes_it_at_the_end(self):
        import sensors
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "osd.json"
            prefs = sensors.osd_prefs(Path(d) / "no.json")
            prefs["items"] = prefs["items"] + ["ft_graph"]  # con la gráfica encendida llegan los fotogramas
            feed = sensors.Feed(out, lambda: {"fps": 144.0, "span": [6.9, 7.0]}, lambda: prefs)
            with mock.patch.object(sensors, "Sampler") as S, mock.patch.object(sensors.time, "sleep", side_effect=lambda s: None):
                S.return_value.sample.return_value = {"m": {"gpu_util": 50.0}, "info": {}}
                feed.running = True
                th = __import__("threading").Thread(target=feed._loop, daemon=True)
                th.start()
                for _ in range(200):
                    if out.exists():
                        break
                    time.sleep(0.01)
                feed.running = False
                th.join(timeout=2)
            doc = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(doc["m"]["fps"], 144.0)
            self.assertEqual(doc["frames"], [6.9, 7.0])
            prefs["items"].remove("ft_graph")  # gráfica apagada: el motor no escribe ni un fotograma
            out.unlink()
            with mock.patch.object(sensors, "Sampler") as S, mock.patch.object(sensors.time, "sleep", side_effect=lambda s: None):
                S.return_value.sample.return_value = {"m": {}, "info": {}}
                feed.running = True
                th = __import__("threading").Thread(target=feed._loop, daemon=True)
                th.start()
                for _ in range(200):
                    if out.exists():
                        break
                    time.sleep(0.01)
                feed.running = False
                th.join(timeout=2)
            self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["frames"], [])
            feed.thread = None
            feed.stop()
            self.assertFalse(out.exists())  # sin archivo, el overlay se cierra solo


class Icons(unittest.TestCase):
    def test_store_asset_prefers_largest_unplated(self):
        import appinfo
        with tempfile.TemporaryDirectory() as d:
            a = Path(d) / "Assets"
            a.mkdir()
            for n in ("AppList.png", "AppList.targetsize-48.png", "AppList.targetsize-256.png",
                      "AppList.targetsize-256_altform-unplated.png", "AppList.targetsize-256_altform-lightunplated.png"):
                (a / n).write_bytes(b"")
            self.assertEqual(appinfo._best_asset(Path(d), "Assets\\AppList.png").name,
                             "AppList.targetsize-256_altform-unplated.png")

    def test_package_logo_found_from_manifest(self):
        import appinfo
        from PIL import Image
        with tempfile.TemporaryDirectory() as d:
            pkg = Path(d)
            (pkg / "Assets").mkdir()
            Image.new("RGBA", (64, 64), (0, 200, 0, 255)).save(pkg / "Assets" / "Logo.scale-200.png")
            (pkg / "bin").mkdir()
            exe = pkg / "bin" / "app.exe"
            exe.write_bytes(b"")
            (pkg / "AppxManifest.xml").write_text('<Package><Applications><Application Executable="bin\\app.exe">'
                                                  '<uap:VisualElements Square44x44Logo="Assets\\Logo.png"/>'
                                                  '</Application></Applications></Package>')
            self.assertEqual(appinfo.package_logo(str(exe)).name, "Logo.scale-200.png")
            self.assertTrue(appinfo.icon_png(str(exe), generic=False).startswith(b"\x89PNG"))


if __name__ == '__main__':
    unittest.main()


class Updater(unittest.TestCase):
    """Actualizaciones desde GitHub (updater.py), sin red: las respuestas de GitHub se simulan."""

    REL = {"tag_name": "v9.9.9", "body": "notas", "html_url": "https://github.com/zykmm/zdge/releases/tag/v9.9.9",
           "assets": [{"name": "ZDGE-9.9.9-setup.exe", "size": 3,
                       "browser_download_url": "https://github.com/zykmm/zdge/releases/download/v9.9.9/ZDGE-9.9.9-setup.exe"},
                      {"name": "SHA256SUMS.txt",
                       "browser_download_url": "https://github.com/zykmm/zdge/releases/download/v9.9.9/SHA256SUMS.txt"},
                      {"name": "SHA256SUMS.txt.sig",
                       "browser_download_url": "https://github.com/zykmm/zdge/releases/download/v9.9.9/SHA256SUMS.txt.sig"}]}
    SEED = bytes(range(32))  # clave de prueba: la de verdad no está en el repositorio

    def _signed(self, sums: bytes, seed=None):
        """_get simulado: la lista de huellas y su firma (con la clave de prueba, o con otra)."""
        import zsign
        sig = zsign.sign(seed or self.SEED, sums).hex().encode()
        return lambda url, timeout=0: sig if url.endswith(".sig") else sums

    def test_versions_compare_as_numbers(self):
        import updater
        self.assertTrue(updater.newer("1.2.10", "1.2.9"))
        self.assertTrue(updater.newer("v2.0.0", "1.9.9"))
        self.assertFalse(updater.newer("1.2.4", "1.2.4"))
        self.assertFalse(updater.newer("1.2.3", "1.2.4"))  # nunca «actualiza» a una versión vieja

    def test_interface_version_is_the_program_version(self):
        import re
        import updater
        cargo = re.search(r'^version = "(.+)"', Path('native/Cargo.toml').read_text(encoding='utf-8'), re.M).group(1)
        self.assertEqual(ui_server.VERSION, cargo)
        self.assertEqual(updater.current_version(Path('.')), cargo)
        self.assertIn("version.txt", Path('scripts/build-release.ps1').read_text(encoding='utf-8'))

    def test_new_release_is_offered_and_cached(self):
        import updater
        with tempfile.TemporaryDirectory() as d, mock.patch.object(updater, '_get', return_value=json.dumps(self.REL).encode()) as get:
            info = updater.check(Path('.'), Path(d))
            self.assertTrue(info["available"])
            self.assertEqual(info["latest"], "9.9.9")
            updater.check(Path('.'), Path(d))  # dentro de las 6 h: sin volver a preguntar a GitHub
            self.assertEqual(get.call_count, 1)

    def test_offline_is_not_an_error(self):
        import updater
        with tempfile.TemporaryDirectory() as d, mock.patch.object(updater, '_get', side_effect=OSError("sin red")):
            info = updater.check(Path('.'), Path(d), force=True)
            self.assertFalse(info["available"])
            self.assertIn("sin red", info["error"])

    def test_draft_or_prerelease_is_ignored(self):
        import updater
        rel = dict(self.REL, prerelease=True)
        with tempfile.TemporaryDirectory() as d, mock.patch.object(updater, '_get', return_value=json.dumps(rel).encode()):
            self.assertFalse(updater.check(Path('.'), Path(d), force=True)["available"])

    def test_tampered_installer_is_never_run(self):
        import hashlib
        import io
        import updater

        class Resp(io.BytesIO):
            headers = {"Content-Length": "3"}
            def __enter__(self): return self
            def __exit__(self, *a): self.close()

        import zsign
        info = updater._release(self.REL, "1.0.0")
        sums = f"{hashlib.sha256(b'abc').hexdigest()}  ZDGE-9.9.9-setup.exe\n".encode()
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(updater, "PUBLIC_KEY", zsign.public_key(self.SEED)):
            with mock.patch.object(updater, '_get', self._signed(sums)), \
                    mock.patch.object(updater.urllib.request, 'urlopen', return_value=Resp(b"xyz")):
                with self.assertRaisesRegex(ValueError, "SHA256"):
                    updater.download(info, Path(d))
                self.assertEqual(list(Path(d).glob("*")), [])
            with mock.patch.object(updater, '_get', self._signed(sums)), \
                    mock.patch.object(updater.urllib.request, 'urlopen', return_value=Resp(b"abc")):
                self.assertEqual(updater.download(info, Path(d)).name, "ZDGE-9.9.9-setup.exe")

    def test_unsigned_or_wrongly_signed_release_is_never_downloaded(self):
        """S2: quien entre en la cuenta de GitHub puede cambiar el instalador Y su huella; sin la clave privada de
        ZDGE no puede firmar la lista, y la app no descarga nada."""
        import hashlib
        import updater
        import zsign
        sums = f"{hashlib.sha256(b'abc').hexdigest()}  ZDGE-9.9.9-setup.exe\n".encode()
        info = updater._release(self.REL, "1.0.0")
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(updater, "PUBLIC_KEY", zsign.public_key(self.SEED)), \
                mock.patch.object(updater.urllib.request, 'urlopen') as fetch:
            with mock.patch.object(updater, '_get', self._signed(sums, seed=bytes(32))):  # otra clave
                with self.assertRaisesRegex(ValueError, "firmada"):
                    updater.download(info, Path(d))
            good_sig = zsign.sign(self.SEED, sums).hex().encode()
            swapped = lambda url, timeout=0: good_sig if url.endswith(".sig") else sums + b"x"  # cambiada tras firmar
            with mock.patch.object(updater, '_get', swapped):
                with self.assertRaisesRegex(ValueError, "firmada"):
                    updater.download(info, Path(d))
            with self.assertRaisesRegex(ValueError, "firmada"):
                updater.download(dict(info, sig=None), Path(d))
            fetch.assert_not_called()
            self.assertEqual(list(Path(d).glob("*")), [])
        unsigned = dict(self.REL, assets=self.REL["assets"][:2])
        self.assertFalse(updater._release(unsigned, "1.0.0")["available"])

    def test_release_public_key_matches_the_rfc_8032_vectors_code(self):
        import updater
        import zsign
        sk = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
        pk = bytes.fromhex("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
        sig = bytes.fromhex("e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b4"
                            "6bd25bf5f0595bbe24655141438e7a100b")
        self.assertEqual(zsign.public_key(sk), pk)
        self.assertEqual(zsign.sign(sk, b""), sig)
        self.assertTrue(zsign.verify(pk, b"", sig))
        self.assertFalse(zsign.verify(pk, b"x", sig))
        self.assertEqual(len(updater.PUBLIC_KEY), 32)

    def test_download_only_from_github(self):
        import updater
        info = dict(updater._release(self.REL, "1.0.0"), setup="https://example.com/x.exe")
        with tempfile.TemporaryDirectory() as d, self.assertRaisesRegex(ValueError, "GitHub"):
            updater.download(info, Path(d))


class PcScan(unittest.TestCase):
    def test_every_check_gives_a_short_line_and_never_a_python_error(self):
        """«Revisar mi PC»: cada comprobación da una línea corta; nunca un error interno en pantalla."""
        for key in ui_server.SCAN_STEPS:
            r = ui_server._scan_step(key)
            for lang in ("es", "en"):
                text = r["text"][lang]
                self.assertTrue(text, key)
                self.assertLess(len(text), 95, f"{key}: demasiado largo para una línea: {text}")
                self.assertNotIn("object has no attribute", text)
                self.assertNotIn("Traceback", text)
