"""python -m unittest -v   (no requiere admin; solo toca un proceso hijo propio)"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import psutil

import audit
import bench
import dpc
import gamemode
import games
import native
import noise
import pacing


class Attribution(unittest.TestCase):
    """noise.attribute con un oráculo sintético: ruido = 0.3 base + contribución de cada culpable activo."""

    def _measure(self, contrib):
        calls = []

        def m(suspended):
            calls.append(len(suspended))
            return 0.3 + sum(v for k, v in contrib.items() if k not in suspended)
        return m, calls

    def test_finds_single_culprit_in_log_steps(self):
        items = list("abcdefghijklmnop")
        m, calls = self._measure({"k": 0.8})
        base, floor, culprits = noise.attribute(items, m, 0.1)
        self.assertEqual([c for c, _ in culprits], ["k"])
        self.assertAlmostEqual(culprits[0][1], 0.8)
        self.assertAlmostEqual(base - floor, 0.8)
        self.assertLessEqual(len(calls), 2 + 3 * 4)  # base + floor + (base pareada + 2 mitades) x log2(16)

    def test_finds_two_independent_culprits(self):
        m, _ = self._measure({"b": 0.5, "o": 0.4})
        self.assertEqual(sorted(c for c, _ in noise.attribute(list("abcdefghijklmnop"), m, 0.1)[2]), ["b", "o"])

    def test_small_contributors_below_relative_threshold_are_not_blamed(self):
        # 'k' explica casi todo; 'c' aporta un 5 % del total: por debajo de frac=25 % no se le culpa
        m, _ = self._measure({"k": 1.9, "c": 0.1})
        self.assertEqual([c for c, _ in noise.attribute(list("abcdefghijklmnop"), m, 0.05)[2]], ["k"])

    def test_negative_answer_when_software_is_not_the_cause(self):
        m, calls = self._measure({"x": 0.01})
        self.assertEqual(noise.attribute(list("abcdx"), m, 0.1)[2], [])
        self.assertEqual(len(calls), 2)  # solo base y floor: no se suspende de más

    def test_interaction_reported_as_group(self):
        # el ruido solo desaparece si se suspenden a la vez 'a' y 'h' (p. ej. un updater y su servicio vigilante)
        def m(s):
            return 0.3 + (0 if ("a" in s and "h" in s) else 0.6)
        self.assertEqual([c for c, _ in noise.attribute(list("abcdefgh"), m, 0.1)[2]], [tuple("abcdefgh")])

    def test_parent_effect_from_base_drift_is_not_blamed(self):
        # la 1.ª base sale alta por azar (2.0 en vez de 1.0): sin re-verificación se culparía a la mitad inocente
        seq = iter([2.0])

        def m(s):
            if not s:
                return next(seq, 1.0)
            return 1.0 - (0.9 if "a" in s else 0.0)
        self.assertEqual([c for c, _ in noise.attribute(list("abcd"), m, 0.1)[2]], ["a"])


class Hibernate(unittest.TestCase):
    def test_stops_only_running_and_wakes_after_crash(self):
        from unittest import mock

        class Svc:
            def __init__(self, st):
                self.st = st

            def status(self):
                return self.st

            def display_name(self):
                return ""

        calls = []
        fake_run = lambda *cmd: (calls.append(cmd[1:]), subprocess.CompletedProcess(cmd, 0))[1]
        svcs = {"WSearch": Svc("running"), "SysMain": Svc("stopped")}
        with tempfile.TemporaryDirectory() as d, mock.patch.object(audit, "_run", fake_run), \
                mock.patch.object(audit.psutil, "win_service_get", lambda n: svcs[n] if n in svcs else (_ for _ in ()).throw(psutil.NoSuchProcess(0))):
            path = Path(d) / "h.json"
            stopped, failed = audit.hibernate(["WSearch", "SysMain", "NoExiste"], path)
            self.assertEqual((stopped, failed), (["WSearch"], []))
            self.assertTrue(path.exists())  # la lista sobrevive a un cierre forzado
            self.assertEqual(audit.wake(path), ["WSearch"])
            self.assertEqual(calls, [("stop", "WSearch"), ("start", "WSearch")])
            self.assertFalse(path.exists())
            self.assertEqual(audit.wake(path), [])

    def test_never_stop_wins_over_config(self):
        for n in ("NlaSvc", "iphlpsvc", "bthserv", "BTAGService", "XboxGipSvc", "camsvc", "Audiosrv", "wlidsvc",
                  "WpnUserService_3f2a1", "vgc", "EasyAntiCheat_EOS"):
            self.assertFalse(audit.stoppable(n), n)
        self.assertFalse(audit.stoppable("FooSvc", "Riot Vanguard"))
        self.assertFalse(audit.stoppable("XYZ_AntiCheat"))
        for n in gamemode.HIBERNATE_SAFE + gamemode.HIBERNATE_AGGRESSIVE + gamemode.REACTIVE:
            self.assertTrue(audit.stoppable(n), n)
        self.assertEqual(audit._base_name("WpnUserService_3f2a1"), "wpnuserservice")
        self.assertEqual(audit._base_name("EasyAntiCheat_EOS"), "easyanticheat_eos")

    def test_skips_protected_dependents_and_installs(self):
        from unittest import mock

        class Svc:
            def __init__(self, st, disp=""):
                self.st, self.disp = st, disp

            def status(self):
                return self.st

            def display_name(self):
                return self.disp

        svcs = {"NlaSvc": Svc("running"), "BITS": Svc("running"), "Parent": Svc("running"), "Child": Svc("running"),
                "WSearch": Svc("running")}
        calls = []
        fake_run = lambda *cmd: (calls.append(cmd[1:]), subprocess.CompletedProcess(cmd, 0))[1]
        with tempfile.TemporaryDirectory() as d, mock.patch.object(audit, "_run", fake_run), \
                mock.patch.object(audit, "_dependents", lambda: {"parent": {"Child"}}), \
                mock.patch.object(audit, "installing", lambda: True), \
                mock.patch.object(audit.psutil, "win_service_get", lambda n: svcs[n]):
            skipped = {}
            stopped, _ = audit.hibernate(["NlaSvc", "BITS", "Parent", "WSearch"], Path(d) / "h.json", skipped)
        self.assertEqual(stopped, ["WSearch"])
        self.assertEqual(set(skipped), {"NlaSvc", "BITS", "Parent"})
        self.assertIn("Child", skipped["Parent"])
        self.assertEqual(calls, [("stop", "WSearch")])

    def test_real_dependents_map(self):
        deps = audit._dependents()
        self.assertIn("rpcss", deps)  # medio Windows depende de RPC

    def test_service_pids_maps_svchost_to_services(self):
        m = audit.service_pids()
        self.assertTrue(any(psutil.Process(pid).name().lower() == "svchost.exe" for pid in list(m)[:20]))


class LightMode(unittest.TestCase):
    """PCs modestos: Game Mode va más a fondo, siempre solo durante la partida."""

    def test_low_end_detection(self):
        strong = {"ram_gb": 15.8, "cores": 10, "hdd": False}
        self.assertEqual(native.low_end_reasons(strong), [])
        self.assertEqual(native.low_end_reasons({"ram_gb": 7.9, "cores": 2, "hdd": True}), ["ram", "cores", "hdd"])
        self.assertEqual(native.low_end_reasons({"ram_gb": 16, "cores": 4, "hdd": None}), ["cores"])
        self.assertEqual(gamemode.light_reasons({"light_mode": "off"}, {"ram_gb": 4, "cores": 2}), [])
        self.assertEqual(gamemode.light_reasons({"light_mode": "on"}, strong), ["all"])
        self.assertEqual(gamemode.light_reasons({}, strong), ["all"])  # la base, en todos los PCs
        self.assertEqual(gamemode.light_reasons({"light_mode": "auto"}, strong), [])  # auto: solo los modestos
        self.assertEqual(gamemode.light_reasons({}, {"ram_gb": 4, "cores": 8}), ["ram"])

    def test_real_hardware_reads(self):
        hw = native.hardware()
        self.assertGreater(hw["ram_gb"], 0)
        self.assertGreater(hw["cores"], 0)
        self.assertIn(hw["hdd"], (True, False, None))

    def test_service_dir(self):
        self.assertEqual(gamemode._service_dir('"C:\\Program Files\\X\\app\\resources\\svc.exe" --run'),
                         "c:\\program files\\x\\app\\")
        self.assertEqual(gamemode._service_dir("C:\\Tools\\up.exe /svc"), "c:\\tools\\")

    def test_light_services_keep_what_games_and_open_apps_need(self):
        def svc(path):
            return {"start": 2, "type": 0x10, "delayed": 0, "path": path}
        svcs = {"GoogleUpdater": svc('"C:\\Program Files (x86)\\Google\\GoogleUpdater\\updater.exe" --system'),
                "AdobeARMservice": svc('"C:\\Program Files (x86)\\Common Files\\Adobe\\ARM\\armsvc.exe"'),
                "Steam Client Service": svc('"C:\\Program Files (x86)\\Common Files\\Steam\\steamservice.exe" /RunAsService'),
                "LGHUBUpdaterService": svc('"C:\\Program Files\\LGHUB\\lghub_updater.exe" --run-as-service'),
                "LenovoVantageService": svc('"C:\\Program Files (x86)\\Lenovo\\VantageService\\svc.exe"'),
                "CloudSync": svc('"C:\\Program Files\\CloudSync\\bin\\helper.exe"'),
                "ClickToRunSvc": svc('"C:\\Program Files\\Common Files\\Microsoft Shared\\ClickToRun\\OfficeClickToRun.exe" /service'),
                "EasyAntiCheat_EOS": svc('"C:\\Program Files (x86)\\EasyAntiCheat_EOS\\EasyAntiCheat_EOS.exe"')}
        with mock.patch.object(audit, "read_services", lambda: svcs), \
                mock.patch.object(gamemode, "_open_app_paths", lambda: ["c:\\program files\\cloudsync\\cloudsync.exe"]):
            out = gamemode.light_services({"service_keep": []})
        self.assertEqual(sorted(out), ["AdobeARMservice", "GoogleUpdater"])

    def test_power_mode_is_restored_even_after_a_crash(self):
        calls = []
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(native, "power_mode", lambda: "balanced-guid"), \
                mock.patch.object(native, "on_ac_power", lambda: True), \
                mock.patch.object(native, "set_power_mode", lambda g: calls.append(g) or True):
            s = gamemode.Session.__new__(gamemode.Session)
            s.light, s.hw, s.data_dir = ["ram"], {"battery": False}, Path(d)
            s.activity_path = Path(d) / "activity.jsonl"
            s._power()
            self.assertEqual(calls, [native.BEST_PERFORMANCE])
            self.assertTrue((Path(d) / "power_mode.json").exists())  # escrito antes de tocar nada
            gamemode.restore_power(Path(d))  # lo que hace el motor al arrancar tras un cierre forzado
            self.assertEqual(calls, [native.BEST_PERFORMANCE, "balanced-guid"])
            self.assertFalse((Path(d) / "power_mode.json").exists())
            calls.clear()
            s.light = []  # PC potente de sobremesa: no se toca el modo de energía
            s._power()
            self.assertEqual(calls, [])

    def test_light_windows_tier_never_touches_protected_services(self):
        for n in gamemode.LIGHT_WINDOWS:
            self.assertTrue(audit.stoppable(n), n)

    def test_noise_pauses_updaters_but_not_stores_voice_or_the_game(self):
        class P:
            def __init__(self, exe, parents=()):
                self._exe, self._parents = exe, parents

            def exe(self):
                return self._exe

            def parents(self):
                return [mock.Mock(pid=x) for x in self._parents]

        s = gamemode.Session.__new__(gamemode.Session)
        s.game = mock.Mock(pid=4242)
        pf = "C:\\Program Files (x86)\\"
        self.assertTrue(s._noise(P(pf + "Google\\Update\\GoogleUpdate.exe"), "GoogleUpdate.exe"))
        self.assertTrue(s._noise(P(pf + "BraveSoftware\\Update\\BraveCrashHandler.exe"), "BraveCrashHandler.exe"))
        self.assertFalse(s._noise(P(pf + "Steam\\steamupdater.exe"), "steamupdater.exe"))
        self.assertFalse(s._noise(P("C:\\Users\\a\\AppData\\Local\\Discord\\Update.exe"), "Update.exe"))
        self.assertFalse(s._noise(P("D:\\Games\\X\\CrashReportClient.exe", parents=(4242,)), "CrashReportClient.exe"))
        self.assertFalse(s._noise(P(pf + "Brave\\brave.exe"), "brave.exe"))  # la app en sí, nunca

    def test_list_change_keeps_light_mode_pauses(self):
        s = gamemode.Session.__new__(gamemode.Session)
        s.suspend, s.touched = set(), {1: {"name": "GoogleUpdate.exe", "suspended": True, "auto": True, "ctime": 0}}
        with mock.patch.object(gamemode.psutil, "Process") as proc:
            self.assertEqual(s.set_suspend([]), (0, 0))  # quitar apps de tu lista no despierta los actualizadores
            proc.assert_not_called()

    def test_access_hotkeys_only_when_the_feature_is_not_in_use(self):
        state = {0x3A: 0x1FE, 0x32: 0x7E, 0x34: 0x3F}  # sticky: atajo on · filter: atajo on · toggle: en uso

        def spi(action, size, buf, ini):
            self.assertEqual(ini, 0)  # nunca se guarda en el perfil
            if action in state:
                buf[1] = state[action]
            else:
                state[action - 1] = buf[1]
            return 1
        with mock.patch.object(native._u32_spi, "SystemParametersInfoW", spi):
            changed = native.access_hotkeys_off()
            self.assertEqual(changed, ["sticky", "filter"])
            self.assertEqual((state[0x3A] & 4, state[0x32] & 4, state[0x34] & 4), (0, 0, 4))
            native.restore_access_hotkeys(changed)
            self.assertEqual((state[0x3A], state[0x32], state[0x34]), (0x1FE, 0x7E, 0x3F))

    def test_fast_gpu_preference_never_overrides_the_user(self):
        import winreg
        key = r"Software\\ZDGE-test-gpu"
        try:
            with mock.patch.object(native, "_GPU_PREFS", key):
                self.assertTrue(native.prefer_fast_gpu("C:\\Games\\a.exe"))
                self.assertFalse(native.prefer_fast_gpu("C:\\Games\\a.exe"))  # ya hay elección: manda
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
                    self.assertEqual(winreg.QueryValueEx(k, "C:\\Games\\a.exe")[0], "GpuPreference=2;")
                self.assertFalse(native.prefer_fast_gpu(""))
        finally:
            with mock.patch("sys.stderr"):
                try:
                    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
                except OSError:
                    pass

    def test_laptop_checks(self):
        s = gamemode.Session.__new__(gamemode.Session)
        s.game_exe, s.game_name, s.hw = "C:\\g.exe", "g.exe", {"battery": True}
        acts = []
        s._act = lambda kind, name="", **e: acts.append(kind)
        with mock.patch.object(native, "gpus", lambda: ["Intel(R) UHD Graphics", "NVIDIA GeForce RTX 3050 Laptop GPU"]), \
                mock.patch.object(native, "prefer_fast_gpu", lambda exe: True), \
                mock.patch.object(native, "on_ac_power", lambda: False):
            s._laptop()
        self.assertEqual(acts, ["gpu_pref", "battery"])
        acts.clear()
        s.hw = {"battery": False}
        with mock.patch.object(native, "gpus", lambda: ["NVIDIA GeForce RTX 5060"]):
            s._laptop()  # sobremesa con una sola GPU: nada que hacer
        self.assertEqual(acts, [])

    def test_real_gpu_and_windows_checks(self):
        self.assertIsInstance(native.gpus(), list)
        w = native.windows_gaming_checks()
        self.assertEqual(set(w), {"background_recording", "windows_game_mode", "pagefile_mb"})

    def test_high_qos_on_own_child(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(10)"],
                                 creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            self.assertTrue(native.set_high_qos(child.pid))
        finally:
            child.kill()
            child.wait()

    def test_trim_only_frees_big_background_apps(self):
        child = subprocess.Popen([sys.executable, "-c", "b = bytearray(80 * 2**20); import time; time.sleep(30)"],
                                 creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            time.sleep(1.5)
            s = gamemode.Session.__new__(gamemode.Session)
            s.trimmed_mb = s.trimmed_n = 0
            s._trim(psutil.Process(child.pid))
            self.assertEqual(s.trimmed_n, 1)
            self.assertGreater(s.trimmed_mb, 40)
        finally:
            child.kill()
            child.wait()


class TimerAndDpc(unittest.TestCase):
    def test_best_timer_needs_a_clear_win(self):
        rows = [{"ms": 0.5, "real": 0.4999, "error": 0.20, "jitter": 0.1},
                {"ms": 0.502, "real": 0.4999, "error": 0.22, "jitter": 0.1},
                {"ms": 0.51, "real": 0.5099, "error": 0.19, "jitter": 0.1},
                {"ms": 0.52, "real": 0.5199, "error": 0.08, "jitter": 0.05}]
        self.assertEqual(len(bench.timer_table(rows)), 3)  # 0,500 y 0,502 dan el mismo reloj
        best = bench.best_timer(rows)
        self.assertEqual((best["ms"], best["clear"]), (0.52, True))
        rows[-1]["error"] = 0.19  # todo dentro del ruido: la más fina
        self.assertEqual((bench.best_timer(rows)["real"], bench.best_timer(rows)["clear"]), (0.4999, False))

    def test_timer_resolution_is_requested_and_released(self):
        finest = native.timer_resolution_ms()[1]
        self.assertAlmostEqual(native.set_timer_resolution(finest), finest, delta=0.01)
        err, _ = bench.sleep_error(10)
        self.assertLess(err, 5)
        native.set_timer_resolution(None)

    def test_dpc_parse_and_attribute(self):
        head = ("  Event Name,       Type,     Event ID,    Version,    Channel,      Level,     Opcode,       Task,"
                "            Keyword,        PID,        TID,     Processor Number,  Instance ID,   Parent Instance ID,"
                "     Activity ID,     Related Activity ID,           Clock-Time, Kernel(ms),   User(ms), User Data")
        pre = "0,  2,  0,  0,  0,  0, 0x0,  0x0,  0x0,  0,  ,  , {0},  ,"
        lines = [head,
                 f"  EventTrace,  Header, {pre} 100, 0, 0, 65536, 1",
                 f"  PerfInfo,  DPC, {pre} 2000, 0, 0, 1000, 0xFFFFF80000001000",       # 100 µs, nvlddmkm
                 f"  PerfInfo,  ThreadDPC, {pre} 9000, 0, 0, 1000, 0xFFFFF80000001500",  # 800 µs, nvlddmkm
                 f"  PerfInfo,  ISR, {pre} 3500, 0, 0, 3000, 0xFFFFF80000020010, 1, 5, 0",  # 50 µs, ndis
                 f"  PerfInfo,  TimerDPC, {pre} 5000, 0, 0, 4000, 0x1234",              # fuera de todo driver
                 f"  Thread,  CSwitch, {pre} 6000, 0, 0, 1, 2"]
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "t.csv"
            p.write_text("\n".join(lines), encoding="utf-8")
            ev = dpc.parse(p)
        self.assertEqual([e[0] for e in ev], ["dpc", "dpc", "isr", "dpc"])
        mods = [(0xFFFFF80000000000, 0x10000, "nvlddmkm.sys"), (0xFFFFF80000020000, 0x1000, "ndis.sys")]
        rows = dpc.attribute(ev, mods, freq=10_000_000, seconds=1.0)
        self.assertEqual([r["driver"] for r in rows], ["nvlddmkm.sys", "desconocido", "ndis.sys"])
        nv = rows[0]
        self.assertEqual((nv["dpc"], nv["us"], nv["max_us"], nv["per_s"]), (2, 900, 800, 2))
        self.assertIn("puede causar tirones", dpc.render(rows))


class ForegroundOnly(unittest.TestCase):
    """Roblox abierto de fondo no activa Game Mode; Geometry Dash delante, sí (lo que pasó en el PC de un tester)."""

    def test_background_known_game_is_ignored_and_foreground_wins(self):
        class P:
            def __init__(self, pid, name, exe):
                self.pid, self.info, self._exe = pid, {"name": name}, exe

            def name(self):
                return self.info["name"]

            def exe(self):
                return self._exe

        roblox = P(10, "RobloxPlayerBeta.exe", r"C:\Users\a\AppData\Local\Roblox\Versions\v\RobloxPlayerBeta.exe")
        gd = P(20, "GeometryDash.exe", r"D:\SteamLibrary\steamapps\common\Geometry Dash\GeometryDash.exe")
        lib = mock.Mock(mode="any_fullscreen", targets=set(), java={})
        lib.by_name.return_value = {"robloxplayerbeta.exe"}
        lib.is_game.side_effect = lambda exe: "steamapps" in exe.lower()
        stable = games.Stable(need=1)
        with mock.patch.object(gamemode.psutil, "process_iter", lambda *a: [roblox, gd]), \
                mock.patch.object(gamemode.psutil, "Process", lambda pid: {10: roblox, 20: gd}.get(pid) or
                                  (_ for _ in ()).throw(psutil.NoSuchProcess(pid))):
            with mock.patch.object(native, "foreground_pid", lambda: 20):
                self.assertIs(gamemode.find_game(lib, stable), gd)
            with mock.patch.object(native, "foreground_pid", lambda: 99):  # el escritorio delante
                self.assertIsNone(gamemode.find_game(lib, stable))
            with mock.patch.object(native, "foreground_pid", lambda: 10):
                self.assertIs(gamemode.find_game(lib, stable), roblox)


class LaunchPriority(unittest.TestCase):
    def test_ifeo_priority_set_read_and_removed(self):
        import winreg
        saved = native.IFEO
        native.IFEO = r"Software\ZDGETestIfeo"
        try:
            hk = winreg.HKEY_CURRENT_USER
            self.assertIsNone(native.ifeo_get("game.exe", hk))
            self.assertTrue(native.ifeo_priority("game.exe", native.IFEO_ABOVE_NORMAL, hk))
            self.assertEqual(native.ifeo_get("game.exe", hk), 6)
            self.assertTrue(native.ifeo_priority("game.exe", None, hk))
            self.assertIsNone(native.ifeo_get("game.exe", hk))
        finally:
            native.IFEO = saved
            subprocess.run(["reg", "delete", r"HKCU\Software\ZDGETestIfeo", "/f"], capture_output=True)


class Calibrate(unittest.TestCase):
    CORE = {c: c // 2 for c in range(12)} | {c: 6 + (c - 12) for c in range(12, 16)}  # 12600K: SMT en P-cores

    def test_moves_noisy_physical_core_with_its_sibling(self):
        n = {c: 0.1 for c in range(16)} | {0: 9.7, 1: 1.2}  # lo medido en este equipo
        g, b = noise.calibrate(n, self.CORE, list(range(12)), [12, 13, 14, 15])
        self.assertEqual(g, list(range(2, 12)))
        self.assertEqual(b, [0, 1, 12, 13, 14, 15])

    def test_quiet_system_unchanged_and_cap_one_third(self):
        quiet = {c: 0.1 for c in range(16)}
        self.assertEqual(noise.calibrate(quiet, self.CORE, list(range(12)), [12])[0], list(range(12)))
        # CPU de 8 núcleos P con 3 ruidosos: el tope de 1/3 deja ceder solo 2 (los peores)
        loud = {c: 0.1 for c in range(16)} | {0: 9.0, 1: 9.0, 2: 8.0, 3: 8.0, 4: 7.0, 5: 7.0}
        g, _ = noise.calibrate(loud, {c: c // 2 for c in range(16)}, list(range(16)), [])
        self.assertEqual(g, list(range(4, 16)))


class Bench(unittest.TestCase):
    def test_metrics_definitions(self):
        ft = [4.0] * 990 + [20.0] * 10  # 1 % de frames a 20 ms
        m = bench.metrics(ft)
        self.assertEqual(m["avg_fps"], round(1000 * 1000 / sum(ft), 1))
        self.assertEqual(m["p1_low"], 50.0)
        self.assertGreater(m["stutter_per_min"], 0)

    def test_pauses_are_removed_in_every_game(self):
        # L4D2 real: 3.3 ms de partida + una pausa de 92 s (alt-tab). Antes: avg 203 y 1 % low (220) > avg.
        ft = [3.3] * 80_000 + [92_000.0] + [3.3] * 8_000
        m, total = bench.analyze(ft, "left4dead2.exe")
        self.assertAlmostEqual(m["avg_fps"], 303.0, delta=1)
        self.assertLessEqual(m["p1_low"], m["avg_fps"])
        self.assertEqual((m["pauses"], m["pause_s"]), (1, 92.0))
        self.assertLess(total["avg_fps"], 240)  # la sesión entera sí incluye la pausa

    def test_stutter_uses_local_median_and_absolute_floor(self):
        # Valorant: fase de compra a ~800 FPS y ronda a ~280 FPS. Ningún tirón real: la ronda no es un "tirón".
        buy, rnd = [1.25] * 24_000, [3.6] * 28_000  # 30 s y ~100 s
        ft = (buy + rnd) * 4
        self.assertEqual(bench.metrics(ft)["stutter_per_min"], 0)
        # a 400 FPS un frame de 4.6 ms (2x) no es visible; uno de 12 ms sí
        base = [2.3] * 50_000
        base[1000], base[2000] = 4.7, 12.0
        self.assertEqual(bench.stutters(base), 1)

    def test_short_session_is_not_valid(self):
        self.assertFalse(bench.metrics([6.9] * 7000)["valid"])  # ~48 s de carga de Fortnite
        self.assertTrue(bench.metrics([4.0] * 40_000)["valid"])

    def test_gameplay_drops_lobby_and_background_windows(self):
        lobby, match, alt_tab = [1000 / 120] * 2400, [3.5, 4.5] * 3000, [1000 / 30] * 600  # 20 s, 24 s, 20 s
        ft = bench.gameplay(lobby + match + alt_tab)
        self.assertGreaterEqual(len(ft), 4500)  # la partida menos 2 s de transición a cada lado
        self.assertEqual(sum(x > 5 for x in ft), 0)  # nada del lobby ni del alt-tab

    def test_gameplay_removes_short_alt_tabs_inside_the_match(self):
        # Fortnite 7-dic: alt-tabs de 3-16 s a 30 FPS en mitad de la partida; con ventanas de 10 s se colaban
        match = [3.6] * 2800  # ~10 s a 278 FPS
        ft = match + [1000 / 30] * 210 + match + [1000 / 30] * 90 + match  # alt-tab de 7 s y de 3 s
        played = bench.gameplay(ft)
        self.assertEqual(sum(x > 20 for x in played), 0)
        self.assertGreater(len(played), 0.7 * 3 * 2800)
        self.assertEqual(bench.gameplay(ft, caps=()), ft)  # otros juegos: no se filtra por caps

    def test_compare_detects_real_change_and_ignores_noise(self):
        import random
        rng = random.Random(1)
        a = [rng.gauss(4.0, 0.4) for _ in range(5000)]
        same = [rng.gauss(4.0, 0.4) for _ in range(5000)]
        faster = [rng.gauss(3.5, 0.4) for _ in range(5000)]
        self.assertEqual(bench.compare(a, same, iters=150)["avg_fps"]["verdict"], "sin diferencia demostrable")
        self.assertEqual(bench.compare(a, faster, iters=150)["avg_fps"]["verdict"], "MEJORA")

    def test_load_presentmon_csv_picks_main_swapchain_and_skips_na(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "pm.csv"
            rows = ["Application,ProcessID,SwapChainAddress,MsBetweenPresents"]
            rows += ["Fortnite.exe,1,0xA,4.0"] * 200 + ["Fortnite.exe,1,0xA,NA"] + ["Overlay.exe,2,0xB,16.6"] * 50
            p.write_text("\n".join(rows), encoding="utf-8")
            ft = bench.load_frametimes(p)
            self.assertEqual((len(ft), set(ft)), (200, {4.0}))

    def test_history_flags_regression_with_provenance_diff(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.jsonl"
            prov = {"game": "44.00", "auto_services": ["A"], "drivers": [], "run": []}
            bench.record(p, {"ts": "1", "minutes": 5, "metrics": {"avg_fps": 300, "p1_low": 200, "mv": bench.METRICS_VERSION}, "provenance": prov})
            bench.record(p, {"ts": "2", "minutes": 5, "metrics": {"avg_fps": 150, "p1_low": 90, "mv": bench.METRICS_VERSION},
                             "provenance": prov | {"game": "44.10", "auto_services": ["A", "Updater"]}})
            h = bench.history(p)
            self.assertIn("REGRESIÓN", h)
            self.assertIn("game: 44.00 -> 44.10", h)
            self.assertIn("auto_services: + Updater", h)

    def test_history_does_not_compare_different_games(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.jsonl"
            for ts, game, fps in (("1", "left4dead2.exe", 400), ("2", "Fortnite.exe", 200), ("3", "left4dead2.exe", 390)):
                bench.record(p, {"ts": ts, "game": game, "metrics": {"avg_fps": fps, "mv": bench.METRICS_VERSION}, "provenance": {}})
            self.assertNotIn("REGRESIÓN", bench.history(p))
            bench.record(p, {"ts": "4", "game": "left4dead2.exe", "metrics": {"avg_fps": 200, "mv": bench.METRICS_VERSION}, "provenance": {}})
            self.assertIn("REGRESIÓN 200 vs 400", bench.history(p))

    def test_lobby_splits_matches_but_alt_tab_does_not(self):
        lobby, game, alt = [1000 / 120] * 2400, [3.5] * 8600, [1000 / 30] * 150  # 20 s, ~30 s, 5 s
        ms = bench.matches(lobby + game + alt + game + lobby + game)
        self.assertEqual(len(ms), 2)  # partida 1 (con un alt-tab dentro) y partida 2
        self.assertTrue(all(x == 3.5 for m in ms for x in m))
        self.assertEqual(len(bench.matches(game + lobby + game, caps=())), 1)  # sin caps: la sesión es una sola

    def test_phases_restart_with_each_match(self):
        # dos partidas de 40 s: 300 FPS los primeros 10 s y 200 FPS después; fases de 10 s
        one = [1000 / 300] * 3000 + [5.0] * 6000
        ph = bench.phases([one, one, [3.0] * 5000], phase_s=10, min_s=1)  # la de 15 s es un hueco: no cuenta
        self.assertEqual([round(v) for v in ph], [300, 200, 200, 200])

    def test_history_compares_same_phases_not_totals(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.jsonl"
            g, v = "Fortnite.exe", bench.METRICS_VERSION
            # corta (casi todo inicio) vs larga con el mismo rendimiento fase a fase: la media total cae un 15 %
            bench.record(p, {"ts": "1", "game": g, "provenance": {},
                             "metrics": {"avg_fps": 292, "mv": v, "phases": [298, 264, 320, 216]}})
            bench.record(p, {"ts": "2", "game": g, "provenance": {},
                             "metrics": {"avg_fps": 248, "mv": v, "phases": [293, 260, 315, 210, 200, 205]}})
            h = bench.history(p)
            self.assertNotIn("REGRESIÓN", h)
            self.assertIn("sin regresión", h)
            # misma duración pero un 20 % peor en cada fase: regresión real
            bench.record(p, {"ts": "3", "game": g, "provenance": {"x": 1},
                             "metrics": {"avg_fps": 230, "mv": v, "phases": [238, 211, 256, 173]}})
            self.assertIn("REGRESIÓN -20% en las mismas fases que 1", bench.history(p))

    def test_history_ignores_invalid_and_v1_sessions_as_reference(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.jsonl"
            g = "Fortnite.exe"
            bench.record(p, {"ts": "1", "game": g, "metrics": {"avg_fps": 500, "mv": 1}, "provenance": {}})
            bench.record(p, {"ts": "2", "game": g, "metrics": {"avg_fps": 90, "mv": bench.METRICS_VERSION, "valid": False}, "provenance": {}})
            bench.record(p, {"ts": "3", "game": g, "metrics": {"avg_fps": 280, "mv": bench.METRICS_VERSION, "valid": True}, "provenance": {}})
            h = bench.history(p)
            self.assertNotIn("REGRESIÓN", h)
            self.assertIn("métricas v1: antiguas", h)
            self.assertIn("no comparable", h)

    def test_rebuild_recomputes_and_recovers_orphan_csv(self):
        with tempfile.TemporaryDirectory() as d:
            rep = Path(d) / "reports"
            rep.mkdir()
            head = "Application,ProcessID,SwapChainAddress,MsBetweenPresents\n"
            body = "left4dead2.exe,1,0xA,3.3\n" * 40_000 + "left4dead2.exe,1,0xA,92000\n"
            (rep / "frames-20261207-145835.csv").write_text(head + body, encoding="utf-8")
            (rep / "frames-20261207-141243.csv").write_text(head + body, encoding="utf-8")
            import os
            for f in rep.iterdir():  # capturas terminadas (las de menos de 2 min se dan por partida en curso)
                os.utime(f, (time.time() - 3600, time.time() - 3600))
            (rep / "frames-20261207-230000.csv").write_text(head + body, encoding="utf-8")  # en curso: se ignora
            p = Path(d) / "sessions.jsonl"
            bench.record(p, {"ts": "2026-12-07 15:06", "game": "left4dead2.exe", "csv": "frames-20261207-145835.csv",
                             "metrics": {"avg_fps": 1.0, "p1_low": 219.8}, "provenance": {}})
            bench.rebuild(p, rep)
            rows = [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines()]
            self.assertEqual([r["ts"] for r in rows], ["2026-12-07 14:12", "2026-12-07 15:06"])
            self.assertTrue(all(r["metrics"]["mv"] == bench.METRICS_VERSION for r in rows))
            self.assertAlmostEqual(rows[1]["metrics"]["avg_fps"], 303.0, delta=1)
            self.assertTrue(p.with_suffix(".jsonl.bak").exists())

    def test_kernel_attribution_by_driver(self):
        mods = [(0x1000, 0x1000, "ntoskrnl.exe"), (0x5000, 0x1000, "nvlddmkm.sys")]
        before = {1: (0, 10, 0x1100), 2: (0, 0, 0x5100)}
        after = {1: (10_000_000, 110, 0x1100), 2: (30_000_000, 500, 0x5100), 3: (5_000_000, 5, 0x9999)}
        by = native.kernel_cpu_by_driver(before, after, mods)
        self.assertEqual(by["nvlddmkm.sys"], (3.0, 500))
        self.assertEqual(by["ntoskrnl.exe"], (1.0, 100))
        self.assertEqual(by["desconocido"], (0.5, 5))
        hidden = {t: (c, s, 0) for t, (c, s, _) in after.items()}  # sin admin: direcciones a 0
        self.assertEqual(native.kernel_cpu_by_driver(before, hidden, mods), {})

    def test_l4d2_version_from_steam_inf(self):
        with tempfile.TemporaryDirectory() as d:
            exe = Path(d) / "left4dead2.exe"
            self.assertEqual(bench.game_version("left4dead2.exe", str(exe)), "L4D2 ?")
            (Path(d) / "left4dead2").mkdir()
            (Path(d) / "left4dead2/steam.inf").write_text("PatchVersion=2.2.4.3\nappID=550\n")
            self.assertEqual(bench.game_version("left4dead2.exe", str(exe)), "L4D2 2.2.4.3")


class Games(unittest.TestCase):
    def setUp(self):
        self.lib = games.Library({"targets": ["Mio.exe"]})

    def test_detects_games(self):
        for exe in (r"D:\SteamLibrary\steamapps\common\Hades\Hades.exe", r"C:\x\MIO.exe",
                    r"C:\Riot Games\VALORANT\live\ShooterGame\Binaries\Win64\VALORANT-Win64-Shipping.exe",
                    r"C:\Program Files\HoYoPlay\games\Genshin Impact game\GenshinImpact.exe",
                    r"C:\Program Files\Epic Games\RocketLeague\Binaries\Win64\RocketLeague.exe"):
            self.assertTrue(self.lib.is_game(exe), exe)

    def test_ignores_non_games(self):
        for exe in (r"C:\Steam\steamapps\common\wallpaper_engine\wallpaper64.exe", r"C:\Program Files (x86)\Steam\steam.exe",
                    r"C:\Riot Games\Riot Client\RiotClientServices.exe", r"C:\Steam\steamapps\common\G\CrashReporter.exe",
                    r"C:\Program Files\Epic Games\Launcher\Portal\Binaries\Win64\EpicGamesLauncher.exe",
                    r"C:\Program Files\Epic Games\Fortnite\FortniteGame\Binaries\Win64\FortniteClient-Win64-Shipping_EAC_EOS.exe",
                    r"C:\Program Files\Google\Chrome\Application\chrome.exe", r"C:\Program Files\Office\EXCEL.EXE"):
            self.assertFalse(self.lib.is_game(exe), exe)

    def test_second_game_and_its_anticheat_are_never_background(self):
        self.assertTrue(self.lib.owns(r"C:\Program Files\Epic Games\Fortnite\x\FortniteClient-Win64-Shipping_EAC_EOS.exe"))

    def test_minecraft_is_not_any_java(self):
        self.assertTrue(games.is_minecraft("javaw.exe", ["javaw", "net.minecraft.client.main.Main"]))
        self.assertFalse(games.is_minecraft("javaw.exe", ["javaw", "-jar", "sunat_pdt.jar"]))

    def test_minecraft_lunar_by_jre_path(self):
        exe = r"C:\Users\A\.lunarclient\jre\c45\zulu17\bin\javaw.exe"
        self.assertTrue(games.is_minecraft("javaw.exe", ["javaw", "-Xmx6G", "-cp", "x.jar", "Main"], exe))

    def test_minecraft_server_is_not_a_game(self):
        self.assertFalse(games.is_minecraft("java.exe", ["java", "-jar", "server.jar", "nogui"],
                                            r"C:\Users\A\AppData\Roaming\.minecraft\runtime\java.exe"))

    def test_new_known_games(self):
        for exe in (r"C:\x\r5apex.exe", r"C:\x\Overwatch.exe", r"C:\x\dota2.exe", r"C:\x\Minecraft.Windows.exe"):
            self.assertTrue(self.lib.is_game(exe), exe)

    def test_stable_needs_three_polls(self):
        s = games.Stable()
        self.assertEqual([s.see(k) for k in (7, 7, None, 7, 7, 7)], [False] * 5 + [True])

    def test_only_my_games_means_only_those(self):
        lib = games.Library({"targets": ["Mio.exe"], "trigger": "library"})
        self.assertTrue(lib.is_game(r"C:\x\mio.exe"))
        self.assertFalse(lib.is_game(r"C:\x\r5apex.exe"))  # conocido, pero no lo elegiste
        self.assertEqual(lib.by_name(), {"mio.exe"})

    def test_main_exe_is_the_game_not_its_launcher_or_anticheat(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "Fortnite"
            win = root / "FortniteGame" / "Binaries" / "Win64"
            win.mkdir(parents=True)
            for name, size in (("FortniteLauncher.exe", 9000), ("FortniteClient-Win64-Shipping_EAC_EOS.exe", 9000),
                               ("FortniteClient-Win64-Shipping.exe", 100), ("CrashReportClient.exe", 9000)):
                (win / name).write_bytes(b"x" * size)
            (root / "Engine" / "Extras" / "Redist").mkdir(parents=True)
            (root / "Engine" / "Extras" / "Redist" / "UEPrereqSetup_x64.exe").write_bytes(b"x" * 99999)
            self.assertEqual(Path(games._main_exe(root)).name, "FortniteClient-Win64-Shipping.exe")

    def test_any_fullscreen_3d_app_is_a_game_and_is_learned(self):
        with tempfile.TemporaryDirectory() as d:
            lib = games.Library({"targets": []}, Path(d) / "learned.json")
            me = psutil.Process()
            gpu = mock.Mock()
            gpu.read.return_value = {me.pid: 55.0}
            with mock.patch.object(gamemode.native, "foreground_pid", return_value=me.pid), \
                    mock.patch.object(gamemode.native, "fullscreen_pid", return_value=me.pid), \
                    mock.patch.object(gamemode.psutil, "process_iter", return_value=[]), \
                    mock.patch.object(games.Library, "looks_like_game", return_value=True), \
                    mock.patch.object(gamemode, "is_third_party", return_value=True), \
                    mock.patch.object(gamemode.psutil.Process, "exe", return_value=r"C:\Juegos\Indie\indie.exe"):
                stable = games.Stable()
                got = [gamemode.find_game(lib, stable, gpu) for _ in range(3)]
                self.assertEqual([g is not None for g in got], [False, False, True])
                self.assertIn("indie.exe", json.loads((Path(d) / "learned.json").read_text(encoding="utf-8")))
                gpu.read.return_value = {me.pid: 1.0}  # un vídeo a pantalla completa: casi nada de GPU 3D
                lib2 = games.Library({"targets": []})
                self.assertIsNone(gamemode.find_game(lib2, games.Stable(need=1), gpu))

    def test_browsers_and_players_are_never_generic_games(self):
        for n in ("chrome.exe", "vlc.exe", "obs64.exe", "EpicGamesLauncher.exe", "discord.exe", "wallpaper64.exe"):
            self.assertFalse(games.Library.looks_like_game(n), n)
        self.assertTrue(games.Library.looks_like_game("Hades.exe"))


class MatchLog(unittest.TestCase):
    """Partida o lobby según el log del juego (Unreal: Fortnite, Valorant)."""

    FORTNITE = """[2099.01.01-10.00.05:000][  0]LogInit: hola
[2099.01.01-10.00.10:000][  1]LogLoad: LoadMap: /Game/Maps/Frontend?Name=Player
[2099.01.01-10.00.11:000][  1]LogLoad: Took 0.15 seconds to LoadMap(/Game/Maps/Frontend)
[2099.01.01-10.02.00:000][  9]LogGameState: Match State Changed from InProgress to LeavingMap
[2099.01.01-10.02.01:000][  9]LogLoad: LoadMap: 1.2.3.4:9000/Game/Athena/Maps/Athena_Empty?Token=x
[2099.01.01-10.02.05:000][  9]LogLoad: Took 0.67 seconds to LoadMap(/Game/Athena/Maps/Athena_Empty)
[2099.01.01-10.12.05:000][  9]LogLoad: LoadMap: /Game/Maps/Frontend?closed
[2099.01.01-10.12.07:000][  9]LogLoad: Took 2.4 seconds to LoadMap(/Game/Maps/Frontend)
"""
    VALORANT = """[2099.01.01-10.00.01:000][  0]LogMapLoadModel: Update: [Map Name: MainMenuV2 | Changed: TRUE] [Local World: FALSE | Changed: FALSE] [Map Ready: FALSE | Changed: FALSE]
[2099.01.01-10.00.02:000][  0]LogMapLoadModel: Update: [Map Name: MainMenuV2 | Changed: FALSE] [Local World: FALSE | Changed: FALSE] [Map Ready: TRUE | Changed: TRUE]
[2099.01.01-10.03.00:000][  0]LogMapLoadModel: Update: [Map Name: Ascent | Changed: TRUE] [Local World: FALSE | Changed: FALSE] [Map Ready: FALSE | Changed: FALSE]
[2099.01.01-10.03.20:000][  0]LogMapLoadModel: Update: [Map Name: Ascent | Changed: FALSE] [Local World: TRUE | Changed: FALSE] [Map Ready: TRUE | Changed: TRUE]
"""

    def _log(self, d: Path, text: str, name: str) -> Path:
        import calendar
        f = d / name
        f.write_text(text, encoding="utf-8")
        last = calendar.timegm((2099, 1, 1, 10, 12, 7))  # escrito en UTC: el archivo se cerró a esa hora
        os.utime(f, (last, last))
        return f

    def test_fortnite_lobby_and_match_from_its_log(self):
        import calendar
        import matchlog
        with tempfile.TemporaryDirectory() as d:
            f = self._log(Path(d), self.FORTNITE, "FortniteGame.log")
            with mock.patch.object(matchlog, "log_dirs", return_value=[Path(d)]):
                t0 = calendar.timegm((2099, 1, 1, 10, 0, 0))
                segs = matchlog.segments(matchlog.events("FortniteClient-Win64-Shipping.exe", "", t0, t0 + 900),
                                         t0, t0 + 900)
            st = lambda m, s: matchlog.state_at(segs, t0 + 60 * m + s)  # noqa: E731
            self.assertEqual(st(0, 30), matchlog.MENU)       # lobby
            self.assertEqual(st(2, 3), matchlog.LOADING)     # cargando la partida
            self.assertEqual(st(7, 0), matchlog.MATCH)       # jugando
            self.assertEqual(st(13, 0), matchlog.MENU)       # de vuelta al lobby
            self.assertTrue(f.exists())

    def test_valorant_menu_and_match(self):
        import calendar
        import matchlog
        with tempfile.TemporaryDirectory() as d:
            self._log(Path(d), self.VALORANT, "ShooterGame.log")
            with mock.patch.object(matchlog, "log_dirs", return_value=[Path(d)]):
                t0 = calendar.timegm((2099, 1, 1, 10, 0, 0))
                segs = matchlog.segments(matchlog.events("VALORANT-Win64-Shipping.exe", "", t0, t0 + 600), t0, t0 + 600)
            self.assertEqual(matchlog.state_at(segs, t0 + 60), matchlog.MENU)
            self.assertEqual(matchlog.state_at(segs, t0 + 190), matchlog.LOADING)
            self.assertEqual(matchlog.state_at(segs, t0 + 300), matchlog.MATCH)

    def test_stats_count_only_the_match(self):
        lobby, match = [1.0] * 60_000, [4.0] * 75_000  # 60 s de lobby a 1000 FPS y 300 s de partida a 250
        ft = lobby + match + lobby
        segs = [(0, 60_000, "l"), (60_000, 360_000, "m"), (360_000, 420_000, "l")]
        m, total = bench.analyze(ft, "Juego.exe", segs)
        self.assertAlmostEqual(m["avg_fps"], 250, delta=1)
        self.assertEqual(m["split"], "log")
        self.assertEqual(m["matches"], 1)
        self.assertGreater(total["avg_fps"], 400)  # la sesión entera, con el lobby, saldría inflada

    def test_without_log_menus_are_estimated_by_fps(self):
        import matchlog
        fps = [300] * 120 + [950] * 30 + [290] * 120 + [960, 300, 300]
        ph = matchlog.estimate(fps)
        self.assertEqual(ph[130], matchlog.MENU)
        self.assertEqual(ph[10], matchlog.MATCH)
        self.assertEqual(ph[270], matchlog.MATCH)  # un segundo suelto no es un menú

    def test_map_names(self):
        import matchlog
        self.assertEqual(matchlog.map_name("15.2.3.4:9046/Game/Athena/Maps/Athena_Empty?Token=a"), "Athena_Empty")
        self.assertEqual(matchlog.kind("Frontend"), matchlog.MENU)
        self.assertEqual(matchlog.kind("MainMenuV2"), matchlog.MENU)
        self.assertEqual(matchlog.kind("CharacterSelectPersistentLevel"), matchlog.MENU)
        self.assertEqual(matchlog.kind("Athena_Empty"), matchlog.MATCH)
        self.assertEqual(matchlog.kind("Ascent"), matchlog.MATCH)


class Pacing(unittest.TestCase):
    def test_vrr_ceiling_matches_reflex(self):
        self.assertEqual((pacing.vrr_ceiling(240), pacing.vrr_ceiling(144), pacing.vrr_ceiling(60)), (225, 138, 59))

    def test_jitter_sees_what_fps_hides(self):
        flat, alt = [8.0] * 100, [6.0, 10.0] * 50  # misma media (125 FPS)
        self.assertEqual(pacing.jitter_pct(flat), 0.0)
        self.assertGreater(pacing.jitter_pct(alt), 40)

    def test_cap_flattens_and_counts_misses(self):
        ft = [4.0, 6.0] * 495 + [20.0] * 10  # 1 % de frames lentos
        s = pacing.simulate(ft, 125)  # 8 ms: todos esperan salvo los de 20 ms
        self.assertEqual(s["miss_pct"], 1.0)
        self.assertLess(s["jitter_pct"], pacing.jitter_pct(ft))

    def test_stable_cap_highest_kept_99pct(self):
        ft = [5.0] * 980 + [7.0] * 15 + [12.0] * 5  # p99 = 7 ms
        cap = pacing.stable_cap(ft)
        self.assertEqual(cap, 145)  # 1000/145*1.02 = 7.03 ms >= 7 ms; 146 dejaría fallar el 2 %
        self.assertEqual(pacing.stable_cap(ft, hz=144), 138)  # nunca por encima del techo VRR
        self.assertEqual(pacing.stable_cap(ft, steps=(60, 120, 144, 165)), 144)  # solo valores del menú

    def test_render_flags_composed_presentation(self):
        p = pacing.analyze([5.0, 6.0] * 600, 240, "FortniteClient-Win64-Shipping.exe")
        txt = pacing.render(p, {"Composed: Flip": 900, "Hardware: Independent Flip": 300})
        self.assertIn("DWM", txt)
        self.assertIn("Límite de FPS", txt)


class Bottleneck(unittest.TestCase):
    def test_cpu_bound_with_gpu_headroom(self):
        b = pacing.bottleneck({"cpu": [4.0] * 200, "gpu": [1.0] * 200})
        self.assertEqual((b["gpu_bound_pct"], b["cpu_ceiling"], b["gpu_ceiling"]), (0.0, 250, 1000))
        self.assertIn("GPU va sobrada", pacing.render_bottleneck(b))

    def test_gpu_bound(self):
        b = pacing.bottleneck({"cpu": [2.0] * 200, "gpu": [6.0] * 200})
        self.assertEqual(b["gpu_bound_pct"], 100.0)
        self.assertIn("CPU va sobrada", pacing.render_bottleneck(b))

    def test_no_data(self):
        self.assertIsNone(pacing.bottleneck({"cpu": [], "gpu": []}))


class Culprit(unittest.TestCase):
    def _samples(self, n=200, burst_at=()):
        out = []
        for i in range(n):
            w = {"chrome.exe": 3.0}  # actividad constante: no es culpable
            if i in burst_at:
                w["Overwolf.exe"] = 40.0
            out.append((i * 0.5, w))
        return out

    def test_burst_matching_stutters_is_blamed(self):
        import culprit
        bursts = {20, 50, 90, 130, 170}
        spans = [(i * 0.5 - 0.3, i * 0.5 - 0.25) for i in bursts]
        res = culprit.analyze(self._samples(burst_at=bursts), spans)
        self.assertEqual([c["name"] for c in res["culprits"]], ["Overwolf.exe"])
        self.assertEqual(res["culprits"][0]["hits"], 5)

    def test_unrelated_bursts_are_not_blamed(self):
        import culprit
        spans = [(i * 0.5 - 0.3, i * 0.5 - 0.25) for i in (20, 50, 90, 130, 170)]
        res = culprit.analyze(self._samples(burst_at=set(range(1, 200, 7))), spans)
        self.assertEqual(res["culprits"], [])

    def test_stutter_spans(self):
        import culprit
        tl = [(i * 0.004, 4.0) for i in range(3000)]
        tl[1500] = (tl[1500][0], 30.0)
        tl[2000] = (tl[2000][0], 400.0)  # pausa: no es tirón
        self.assertEqual(len(culprit.stutter_spans(tl)), 1)

    def test_irq_summary(self):
        import culprit
        s = culprit.irq_summary([600.0, 0, 300.0, 0] + [0] * 8 + [100.0, 0, 0, 0], 60.0, list(range(12)))
        self.assertEqual(s["game_share"], 90.0)
        self.assertEqual(s["top"][0], (0, 1.0))

    def test_sampler_runs(self):
        import culprit
        s = culprit.Sampler(set(), period=0.05)
        s.start()
        sum(i * i for i in range(3_000_000))
        time.sleep(0.3)
        s.stop()
        self.assertGreaterEqual(len(s.samples), 3)
        self.assertEqual(len(s.irq_cpu), psutil.cpu_count())


class CpuSets(unittest.TestCase):
    def test_set_and_clear_own_process(self):
        ids = native.cpu_set_ids()
        me = os.getpid()
        self.assertTrue(native.set_cpu_sets(me, [ids[max(ids)]]))
        self.assertEqual(native.get_cpu_sets(me), [ids[max(ids)]])
        self.assertTrue(native.set_cpu_sets(me, []))
        self.assertEqual(native.get_cpu_sets(me), [])


class Irq(unittest.TestCase):
    """En HKCU\\Software\\ZDGETestIrq."""

    def setUp(self):
        import winreg
        import irq
        self.w, self.i = winreg, irq
        self.saved = (irq.HIVE, irq.ENUM)
        irq.HIVE, irq.ENUM = winreg.HKEY_CURRENT_USER, r"Software\ZDGETestIrq\PCI"
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, r"Software\ZDGETestIrq\PCI\VEN_1\inst") as k:
            winreg.SetValueEx(k, "Class", 0, winreg.REG_SZ, "USB")
            winreg.SetValueEx(k, "DeviceDesc", 0, winreg.REG_SZ, "@usb.inf;Controlador xHCI")
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, r"Software\ZDGETestIrq\PCI\VEN_2\inst") as k:
            winreg.SetValueEx(k, "Class", 0, winreg.REG_SZ, "System")

    def tearDown(self):
        import subprocess
        subprocess.run(["reg", "delete", r"HKCU\Software\ZDGETestIrq", "/f"], capture_output=True)
        self.i.HIVE, self.i.ENUM = self.saved

    def test_apply_and_undo(self):
        devs = self.i.devices()
        self.assertEqual([(d["kind"], d["name"], d["policy"]) for d in devs], [("usb", "Controlador xHCI", 0)])
        with tempfile.TemporaryDirectory() as d:
            b = Path(d) / "irq.json"
            self.i.apply(devs, 3, b)
            now = self.i.devices()[0]
            self.assertEqual((now["policy"], now["cpus"]), (4, [3]))
            self.i.undo(b)
            back = self.i.devices()[0]
            self.assertEqual((back["policy"], back["cpus"]), (0, []))


    def _gpu(self):
        with self.w.CreateKeyEx(self.w.HKEY_CURRENT_USER, r"Software\ZDGETestIrq\PCI\VEN_10DE\inst") as k:
            self.w.SetValueEx(k, "Class", 0, self.w.REG_SZ, "Display")
            self.w.SetValueEx(k, "DeviceDesc", 0, self.w.REG_SZ, "NVIDIA GeForce")

    def test_gpu_candidates(self):
        self.assertEqual(self.i.gpu_candidates(list(range(12)), list(range(12, 16))), [None, 11, 12])
        self.assertEqual(self.i.gpu_candidates(list(range(8)), list(range(8))), [None, 7, 4])  # sin E-cores
        self.assertNotIn(0, self.i.gpu_candidates([0, 1], [0, 1]))

    def test_gpu_tune_picks_by_one_percent_low_and_waits_for_reboot(self):
        self._gpu()
        rec = lambda game, p1: {"game": game, "metrics": {"valid": True, "p1_low": p1}}
        with tempfile.TemporaryDirectory() as d:
            st, back = Path(d) / "tune.json", Path(d) / "irq.json"
            self.i.tune_start(st, [None, 5, 9])
            on = lambda r, boot, now: self.i.tune_on_session(st, back, r, boot, now)
            gpu = lambda: next(x for x in self.i.devices() if x["kind"] == "gpu")
            self.assertIsNone(on(rec("A.exe", 100), 0, 10))
            self.assertIsNone(on(rec("B.exe", 50), 0, 11))  # otro juego: no cuenta
            self.assertEqual(on(rec("A.exe", 104), 0, 12), "next:5")
            self.assertEqual((gpu()["policy"], gpu()["cpus"]), (4, [5]))
            self.assertIsNone(on(rec("A.exe", 200), 5, 13))  # arrancó antes de aplicar: aún no vale
            self.assertIsNone(on(rec("A.exe", 120), 20, 21))
            self.assertEqual(on(rec("A.exe", 118), 20, 22), "next:9")
            self.assertIsNone(on(rec("A.exe", 101), 30, 31))
            self.assertEqual(on(rec("A.exe", 99), 30, 32), "done:5")  # 119 > 102 * 1,03
            self.assertEqual(gpu()["cpus"], [5])
            self.i.tune_start(st, [None, 5])
            on(rec("A.exe", 100), 0, 40); on(rec("A.exe", 100), 0, 41)
            on(rec("A.exe", 101), 50, 51)
            self.assertEqual(on(rec("A.exe", 102), 50, 52), "done:default")  # +1,5 %: ruido, como estaba
            self.assertEqual(gpu()["policy"], 0)
            self.assertFalse(back.exists())

class Fixes(unittest.TestCase):
    """En HKCU\\Software\\ZDGETest: no toca el registro del sistema ni necesita admin."""

    def setUp(self):
        import winreg
        import fixes
        self.w, self.f = winreg, fixes
        self.saved = (fixes.HIVE, fixes.IFEO, fixes.PT_KEY)
        fixes.HIVE, fixes.IFEO, fixes.PT_KEY = winreg.HKEY_CURRENT_USER, r"Software\ZDGETest\IFEO", r"Software\ZDGETest\PT"
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, r"Software\ZDGETest\IFEO\svchost.exe\PerfOptions") as k:
            winreg.SetValueEx(k, "CpuPriorityClass", 0, winreg.REG_DWORD, 1)
            winreg.SetValueEx(k, "IoPriority", 0, winreg.REG_DWORD, 1)
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, r"Software\ZDGETest\PT") as k:
            winreg.SetValueEx(k, "PowerThrottlingOff", 0, winreg.REG_DWORD, 1)

    def tearDown(self):
        w = self.w
        for p in (r"Software\ZDGETest\IFEO\svchost.exe\PerfOptions", r"Software\ZDGETest\IFEO\svchost.exe",
                  r"Software\ZDGETest\IFEO", r"Software\ZDGETest\PT", r"Software\ZDGETest"):
            try:
                w.DeleteKey(w.HKEY_CURRENT_USER, p)
            except OSError:
                pass
        self.f.HIVE, self.f.IFEO, self.f.PT_KEY = self.saved

    def test_apply_then_undo_restores_exactly(self):
        with tempfile.TemporaryDirectory() as d:
            backup = Path(d) / "b.json"
            items = self.f.find()
            self.assertEqual({i["id"] for i in items}, {"ifeo:svchost.exe", "powerthrottlingoff"})
            self.f.apply(items, backup)
            self.assertEqual(self.f.find(), [])
            self.f.undo(backup)
            again = {i["id"]: i["values"] for i in self.f.find()}
            self.assertEqual(again["ifeo:svchost.exe"]["CpuPriorityClass"][0], 1)
            self.assertEqual(again["powerthrottlingoff"]["PowerThrottlingOff"][0], 1)
            self.assertFalse(backup.exists())


class Pure(unittest.TestCase):
    def test_calibration_from_another_pc_is_ignored(self):
        n = psutil.cpu_count()
        mine = {"game_cpus": list(range(1, n)), "background_cpus": [0]}
        other = {"game_cpus": list(range(1, n + 8)), "background_cpus": [0]}  # PC con más núcleos
        self.assertEqual(gamemode.resolve_cpus(mine), (mine["game_cpus"], [0]))
        self.assertNotEqual(gamemode.resolve_cpus(other)[0], other["game_cpus"])

    def test_split_hybrid_12600k(self):
        eff = {i: 1 for i in range(12)} | {i: 0 for i in range(12, 16)}
        self.assertEqual(gamemode.split_cpus(eff), (list(range(12)), [12, 13, 14, 15]))

    def test_split_uniform(self):
        self.assertEqual(gamemode.split_cpus({i: 0 for i in range(8)}), (list(range(8)), list(range(8))))

    def test_third_party(self):
        w = audit.WINDIR
        self.assertFalse(audit.is_third_party(w + r"\system32\svchost.exe -k netsvcs"))
        self.assertFalse(audit.is_third_party(r"\SystemRoot\System32\drivers\x.sys"))
        self.assertFalse(audit.is_third_party(r"System32\drivers\x.sys"))
        self.assertFalse(audit.is_third_party(r"%SystemRoot%\system32\x.exe"))
        self.assertFalse(audit.is_third_party(""))
        self.assertFalse(audit.is_third_party("Registry"))
        self.assertTrue(audit.is_third_party(r"\??\C:\Program Files\Riot Vanguard\vgk.sys"))
        self.assertTrue(audit.is_third_party(r'"C:\Program Files\Foo\foo.exe" --svc'))

    def test_diff(self):
        b = {"services": {"a": {"start": 2}, "b": {"start": 3}}, "run": {}, "tasks": {}, "processes": {}}
        n = {"services": {"a": {"start": 4}, "c": {"start": 2}}, "run": {"x": "y"}, "tasks": {}, "processes": {}}
        d = audit.diff(b, n)
        self.assertEqual(d["services"]["added"], {"c": {"start": 2}})
        self.assertEqual(d["services"]["removed"], ["b"])
        self.assertEqual(list(d["services"]["changed"]), ["a"])
        self.assertEqual(d["run"]["added"], {"x": "y"})

    def test_candidates(self):
        s = {"Foo": {"start": 2, "type": 0x10, "path": r"C:\Program Files\Foo\f.exe"},
             "NvX": {"start": 2, "type": 0x10, "path": r"C:\Program Files\NVIDIA Corporation\n.exe"},
             "Drv": {"start": 2, "type": 0x1, "path": r"C:\Program Files\D\d.sys"},
             "Man": {"start": 3, "type": 0x10, "path": r"C:\Program Files\M\m.exe"},
             "Tpl": {"start": 2, "type": 0x50, "path": r"C:\Program Files\T\t.exe"},
             "Win": {"start": 2, "type": 0x20, "path": r"%SystemRoot%\system32\svchost.exe"}}
        self.assertEqual(audit.service_candidates(s, ["nvidia"]), ["Foo"])


class Live(unittest.TestCase):
    def test_topology_covers_all_cpus(self):
        eff = native.cpu_efficiency_classes()
        self.assertEqual(sorted(eff), list(range(psutil.cpu_count())))

    def test_noise_probe_sees_time(self):
        r = noise.probe((0, 0.3, psutil.NORMAL_PRIORITY_CLASS))
        self.assertGreaterEqual(r["noise_pct"], 0)
        self.assertLess(r["noise_pct"], 100)

    def test_suspended_context_always_resumes(self):
        child = subprocess.Popen([sys.executable, "-c", "while True: pass"])
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        p = psutil.Process(child.pid)
        time.sleep(0.3)
        with tempfile.TemporaryDirectory() as d:
            state = Path(d) / "st.json"
            with self.assertRaises(RuntimeError):
                with noise.suspended([p], state):
                    self.assertTrue(self._frozen(p))
                    self.assertTrue(state.exists())
                    raise RuntimeError("fallo a mitad de la medición")
            self.assertFalse(self._frozen(p))
            self.assertFalse(state.exists())

    def test_snapshot_reads_system(self):
        s = audit.snapshot()
        self.assertGreater(len(s["services"]), 100)
        self.assertGreater(len(s["tasks"]), 10)

    def _frozen(self, p) -> bool:
        """Suspendido = no consume CPU. (psutil 'stopped' falla: el worker factory del kernel puede crear hilos
        de thread pool en un proceso suspendido.)"""
        t0 = sum(p.cpu_times()[:2])
        time.sleep(0.3)
        return sum(p.cpu_times()[:2]) - t0 < 0.03

    def _session_with_child(self, d):
        child = subprocess.Popen([sys.executable, "-c", "while True: pass"])
        time.sleep(0.3)
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)  # LIFO: kill y luego wait
        p = psutil.Process(child.pid)
        cfg = {"never_touch": [], "targets": [], "suspend": [Path(sys.executable).name]}
        s = gamemode.Session(psutil.Process(), cfg, [psutil.cpu_count() - 1], Path(d))
        orig = self._state(p)
        s._isolate(p)
        self.assertTrue(self._on_last_cpu(p))
        self.assertEqual(p.nice(), psutil.BELOW_NORMAL_PRIORITY_CLASS)
        self.assertEqual(p.ionice(), psutil.IOPRIO_LOW)
        self.assertEqual(native.get_memory_priority(p.pid), native.MEMORY_PRIORITY_VERY_LOW)
        self.assertTrue(s.touched[p.pid]["eco"])
        self.assertTrue(self._frozen(p))
        return s, p, orig

    def _state(self, p):
        return (p.cpu_affinity(), native.get_cpu_sets(p.pid), p.nice(), p.ionice(), native.get_memory_priority(p.pid))

    def _on_last_cpu(self, p) -> bool:
        """En la última CPU por CPU Sets (lo normal ahora) o por afinidad (si los CPU Sets fallan)."""
        last = psutil.cpu_count() - 1
        return native.get_cpu_sets(p.pid) == [native.cpu_set_ids()[last]] or p.cpu_affinity() == [last]

    def test_isolate_and_stop_restores(self):
        with tempfile.TemporaryDirectory() as d:
            s, p, orig = self._session_with_child(d)
            self.assertIn("TELEMETRÍA", s.stop())
            self.assertEqual(self._state(p), orig)
            self.assertTrue((Path(d) / "sessions.jsonl").exists())
            self.assertFalse(self._frozen(p))

    def test_voice_app_is_only_moved_to_background_cpus(self):
        if psutil.cpu_count() < 2:
            self.skipTest("hace falta más de una CPU")
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        time.sleep(0.3)
        p = psutil.Process(child.pid)
        with tempfile.TemporaryDirectory() as d:
            cfg = {"never_touch": [], "targets": [], "suspend": [], "confine": [Path(sys.executable).stem.lower()]}
            s = gamemode.Session(psutil.Process(), cfg, [psutil.cpu_count() - 1], Path(d))
            orig = self._state(p)
            self.assertEqual(s._kind(p), "confine")
            s._confine(p)
            self.assertTrue(self._on_last_cpu(p))
            self.assertEqual(self._state(p)[2:], orig[2:])  # prioridad, E/S y memoria intactas: la voz no se corta
            gamemode.restore_state(s.touched)
            self.assertEqual(self._state(p), orig)

    def test_pause_list_change_mid_game(self):
        """Quitar una app de "Pausar mientras juegas" en plena partida la reanuda; volver a ponerla la pausa."""
        with tempfile.TemporaryDirectory() as d:
            s, p, orig = self._session_with_child(d)
            self.assertEqual(s.set_suspend([]), (1, 0))
            self.assertFalse(self._frozen(p))
            self.assertEqual(s.set_suspend([Path(sys.executable).name]), (0, 1))
            self.assertTrue(self._frozen(p))
            s.stop()
            self.assertEqual(self._state(p), orig)

    def test_ui_resumes_removed_app_at_once(self):
        """La interfaz no espera al motor: reanuda lo quitado leyendo session_state.json."""
        import ui_server
        with tempfile.TemporaryDirectory() as d:
            s, p, orig = self._session_with_child(d)
            s._save()
            old = ui_server.DATA
            ui_server.DATA = Path(d)
            self.addCleanup(setattr, ui_server, "DATA", old)
            self.assertEqual(ui_server._resume_removed(["Otra.exe"], ["Otra.exe"]), 0)
            self.assertTrue(self._frozen(p))
            self.assertEqual(ui_server._resume_removed([Path(sys.executable).name, "Otra.exe"], ["Otra.exe"]), 1)
            self.assertFalse(self._frozen(p))
            gamemode.restore_file(s.state_path)
            self.assertEqual(self._state(p), orig)

    def test_crash_recovery_from_state_file(self):
        with tempfile.TemporaryDirectory() as d:
            s, p, orig = self._session_with_child(d)
            s._save()
            gamemode.restore_file(s.state_path)  # como si el agente hubiera muerto a mitad de partida
            self.assertEqual(self._state(p), orig)
            self.assertFalse(self._frozen(p))
            self.assertFalse(s.state_path.exists())


class AppInfo(unittest.TestCase):
    def test_pretty_names(self):
        import appinfo
        self.assertEqual(appinfo.pretty_stem("EpicGamesLauncher"), "Epic Games Launcher")
        self.assertEqual(appinfo.pretty_stem("claude"), "Claude")
        self.assertEqual(appinfo.pretty_stem("GhostTune.Sensors"), "Ghost Tune Sensors")
        self.assertEqual(appinfo.title("", "Discord.exe"), "Discord")

    def test_real_name_and_4k_icon_from_exe(self):
        import io as _io

        import appinfo
        from PIL import Image
        name = appinfo.title(sys.executable, Path(sys.executable).name)
        self.assertIn("python", name.lower())
        self.assertFalse(name.lower().endswith(".exe"))
        with tempfile.TemporaryDirectory() as d:
            png = appinfo.icon_png(sys.executable, Path(d))
            self.assertTrue(png and png.startswith(b"\x89PNG"))
            img = Image.open(_io.BytesIO(png))
            self.assertEqual(img.size, (appinfo.ICON_SIZE, appinfo.ICON_SIZE))
            self.assertEqual(img.mode, "RGBA")
            self.assertEqual(appinfo.icon_png(sys.executable, Path(d)), png)  # segunda vez, de la caché
        self.assertIsNone(appinfo.icon_png(r"C:\no\existe.exe"))


class ConfigReload(unittest.TestCase):
    def test_reload_only_when_changed_and_valid(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "config.json"
            path.write_text('﻿{"suspend": ["a.exe"]}', encoding="utf-8")  # con BOM, como lo deja PowerShell
            cfg, m = gamemode._reload_cfg(path, 0.0)
            self.assertEqual(cfg, {"suspend": ["a.exe"]})
            self.assertEqual(gamemode._reload_cfg(path, m), (None, m))
            path.write_text('{"suspend": [', encoding="utf-8")  # a medio escribir
            os.utime(path, (m + 5, m + 5))
            self.assertEqual(gamemode._reload_cfg(path, m), (None, m))
            self.assertEqual(gamemode._reload_cfg(None, 1.0), (None, 1.0))


class Timeline(unittest.TestCase):
    """La partida segundo a segundo y la detección de un límite de FPS (lo que explicó la caída a 142 FPS)."""

    def _csv(self, d: Path, frame_ms) -> str:
        name = "frames-20990101-000000.csv"
        rows = ["Application,ProcessID,TimeInSeconds,MsBetweenPresents"]
        t = 0.0
        for ft in frame_ms:
            t += ft
            rows.append(f"Game.exe,1,{t:.3f},{ft:.4f}")  # TimeInSeconds en ms: así lo deja --qpc_time_ms
        rows.append("Game")  # última línea cortada, como cuando se cierra el juego
        (d / "reports").mkdir(exist_ok=True)
        (d / "reports" / name).write_text("﻿" + "\n".join(rows), encoding="utf-8")
        return name

    def test_capped_game_is_detected_and_uncapped_is_not(self):
        import random

        import ui_server
        rnd = random.Random(1)
        capped = [1000 / 144] * 144 * 60
        free = [1000 / rnd.uniform(200, 320) for _ in range(250 * 60)]
        for frames, cap in ((capped, 144), (free, None)):
            with tempfile.TemporaryDirectory() as d, mock.patch.object(ui_server, "REPORTS", Path(d) / "reports"), \
                    mock.patch.object(ui_server, "TIMELINES", Path(d) / "timeline"):
                d = Path(d)
                name = self._csv(d, frames)
                r = ui_server.zdge_timeline({"csv": name})
                self.assertEqual(r["cap"], cap)
                self.assertAlmostEqual(r["seconds"], 60, delta=2)
                self.assertTrue(all(p["low"] <= p["fps"] for p in r["points"]))
                if cap:
                    self.assertTrue(all(abs(p["fps"] - 144) <= 2 for p in r["points"][1:-1]))
                self.assertEqual(ui_server.zdge_timeline({"csv": name}), r)  # de la caché
        self.assertEqual(ui_server.zdge_timeline({"csv": "..\\..\\config.json"})["points"], [])

    def test_compressed_capture_keeps_every_value(self):
        import bench
        import frames
        import ui_server
        rows = ["Application,ProcessID,SwapChainAddress,PresentMode,MsBetweenPresents,MsCPUBusy,MsGPUBusy,"
                "CPUStartQPCTimeInMs,Delta"]
        t = 1_000_000.0
        for i in range(3000):
            ft = 4.0 + (i % 7) * 0.13579
            t += ft
            busy = "NA" if i % 50 == 0 else f"{ft * 0.8:.14f}"
            rows.append(f"Game.exe,77,0x00000123ABC,Hardware: Independent Flip,{ft:.14f},{busy},{ft * 0.6:.5f},"
                        f"{t:.4f},{-(i % 3) * 1.5}")
        rows.insert(1500, "Overlay.exe,88,0x0000999,Composed: Flip,16.6,NA,NA,1.0,0")
        rows.append("Game.exe,77,0x000")  # cortada al cerrar el juego
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ui_server, "REPORTS", Path(d)), \
                mock.patch.object(ui_server, "TIMELINES", Path(d) / "timeline"):
            src = Path(d) / "frames-20990101-000000.csv"
            src.write_text("﻿" + "\n".join(rows) + "\n", encoding="utf-8")
            before = (bench.load_frames(src), bench.load_timeline(src), bench.csv_app(src))
            tl = ui_server.zdge_timeline({"csv": src.name})
            (Path(d) / "timeline" / (src.stem + ".json")).unlink()
            z = frames.compress(src, level=3)
            self.assertFalse(src.exists())
            self.assertLess(z.stat().st_size, sum(map(len, rows)) / 3)
            self.assertEqual(frames.resolve(src), z)  # el historial sigue citando el .csv
            self.assertEqual((bench.load_frames(src), bench.load_timeline(src), bench.csv_app(src)), before)
            self.assertEqual(ui_server.zdge_timeline({"csv": src.name}), tl)
            with frames.reader(z) as r:
                got = list(r)
            self.assertEqual(len(got), len(rows) - 1)
            self.assertEqual(got[1499]["Application"], "Overlay.exe")
            self.assertEqual(got[-1], {"Application": "Game.exe", "ProcessID": "77", "SwapChainAddress": "0x000"}
                             | {c: None for c in rows[0].split(",")[3:]})
            self.assertEqual(got[0]["MsCPUBusy"], "NA")
            self.assertEqual(got[1]["Delta"], -1.5)
            self.assertEqual(got[1]["SwapChainAddress"], "0x00000123ABC")
            back = Path(d) / "vuelta.csv"
            frames.export_csv(z, back)
            self.assertEqual(len(back.read_text(encoding="utf-8").splitlines()), len(rows))

    def test_ghost_tune_sensors_is_paused_when_it_burns_cpu(self):
        self.assertIn("GhostTuneSensors", gamemode.REACTIVE)


class AlwaysOn(unittest.TestCase):
    """Siempre activo; se apaga solo en Administrador de tareas › Aplicaciones de arranque."""

    def setUp(self):
        import autostart
        self.a = autostart
        self.saved = autostart.NAME
        autostart.NAME = f"ZDGETest{os.getpid()}"  # una entrada propia: no toca la de verdad
        self.addCleanup(setattr, autostart, "NAME", self.saved)
        self.addCleanup(autostart.unregister)

    def _set_taskmgr(self, disabled: bool):
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, self.a.APPROVED) as k:  # lo que escribe el Administrador
            winreg.SetValueEx(k, self.a.NAME, 0, winreg.REG_BINARY, bytes([3 if disabled else 2]) + bytes(11))

    def test_taskmgr_switch_is_the_only_off_switch(self):
        app = Path(r"C:\ZDGE\ZDGE.exe")
        self.assertFalse(self.a.enabled())
        self.a.register(app, fresh=True)
        self.assertEqual(self.a.registered(), f'"{app}" --start')
        self.assertTrue(self.a.enabled())
        self._set_taskmgr(disabled=True)
        self.assertFalse(self.a.enabled())
        self.a.register(app)  # abrir la app no deshace lo que elegiste en el Administrador
        self.assertFalse(self.a.enabled())
        self._set_taskmgr(disabled=False)
        self.assertTrue(self.a.enabled())
        self._set_taskmgr(disabled=True)
        self.a.register(app, fresh=True)  # reinstalar sí lo deja activo
        self.assertTrue(self.a.enabled())
        self.a.unregister()
        self.assertIsNone(self.a.registered())
        self.assertFalse(self.a.enabled())

    def test_engine_stops_and_cleans_up_when_told(self):
        from unittest import mock
        asked = []

        def stop_when(in_game):
            asked.append(in_game)
            return "off"

        # Config propia: sin juegos ni aislamiento, para que watch() no toque procesos reales.
        cfg = {
            "targets": [], "suspend": [], "isolate": False, "trigger": "library",
            "hibernate_services": [], "never_touch": [], "touch_game": [],
            "game_cpus": [], "background_cpus": list(range(psutil.cpu_count())),
        }
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(gamemode, "_single_instance", return_value=mock.Mock()), \
                mock.patch.object(gamemode, "_try"), mock.patch.object(gamemode.native, "set_eco_qos"), \
                mock.patch.object(gamemode, "compress_later") as comp, \
                mock.patch.object(gamemode, "resolve_cpus", return_value=(list(range(psutil.cpu_count())), [])):
            why = gamemode.watch(cfg, Path(d), None, stop_when)
            self.assertEqual(why, "off")
            self.assertEqual(asked, [False])
            self.assertFalse((Path(d) / "service.json").exists())
            comp.assert_called_once_with(Path(d) / "reports")  # lo que quedó sin comprimir, en otro proceso



class Cleanup(unittest.TestCase):
    """Limpieza: las carpetas de Windows se piden con permiso y la barra nunca se queda parada."""

    def _tree(self, d: Path, n: int) -> Path:
        old = time.time() - 3 * 86400
        for i in range(n):
            f = d / f"s{i % 5}" / f"f{i}.bin"
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b"x" * 100)
            os.utime(f, (old, old))
        return d

    def test_windows_folders_need_admin(self):
        import cleanup
        win = os.environ["SystemRoot"]
        self.assertTrue(cleanup.needs_admin(Path(win, "SoftwareDistribution", "Download")))
        self.assertTrue(cleanup.needs_admin(Path(os.environ["ProgramData"], "Microsoft", "Windows", "WER")))
        self.assertFalse(cleanup.needs_admin(Path(os.environ["TEMP"])))
        self.assertFalse(cleanup.needs_admin(Path(win + "Apps")))  # mismo prefijo, otra carpeta

    def test_without_admin_only_the_user_part_is_touched(self):
        import cleanup
        with tempfile.TemporaryDirectory() as d:
            user, win = self._tree(Path(d, "user"), 50), self._tree(Path(d, "win"), 50)
            roots = [("user_temp", "system", "u", "u", True, [user]), ("update_cache", "system", "w", "w", True, [win])]
            with mock.patch.object(cleanup, "_roots", lambda: iter(roots)),                     mock.patch.object(cleanup, "needs_admin", lambda r: Path(r) == win):
                res = cleanup.apply([{"id": "user_temp", "bytes": 5000}, {"id": "update_cache", "bytes": 5000}], admin=False)
            self.assertEqual(res["user_temp"]["files"], 50)
            self.assertEqual(sum(1 for _ in win.rglob("*.bin")), 50)

    def test_progress_moves_even_when_files_cannot_be_deleted(self):
        import cleanup
        with tempfile.TemporaryDirectory() as d:
            root = self._tree(Path(d, "x"), 40)
            seen = []
            with mock.patch.object(cleanup, "_roots", lambda: iter([("user_temp", "system", "u", "u", True, [root])])),                     mock.patch.object(os, "unlink", side_effect=PermissionError("acceso denegado")):
                res = cleanup.apply([{"id": "user_temp", "bytes": 4000}], progress=lambda b, t, p: seen.append(p))
            self.assertEqual(res["user_temp"]["errors"], 40)
            self.assertGreaterEqual(max(seen), 99)  # antes se quedaba en 0 % hasta el final

    def test_bar_is_not_full_before_the_windows_part(self):
        """1.1.4: apply() acababa en «100 %», la barra se llenaba antes del aviso de UAC y al proceso elevado se le
        decía que quedaba 1 byte (y la barra se quedaba en 100 % mientras borraba 5 GB)."""
        import cleanup
        import ui_server
        items = [{"id": "user_temp", "bytes": 1000, "files": 1, "admin": False},
                 {"id": "update_cache", "bytes": 9000, "files": 9, "admin": True}]
        ev, calls = [], []

        def elevated(ids, done_before, total):
            calls.append((ids, done_before, total, [e["pct"] for e in ev]))
            return {"update_cache": {"bytes": 9000, "files": 9, "errors": 0}}

        with mock.patch.object(ui_server, "emit", lambda e, p: ev.append(p)),                 mock.patch.object(ui_server.native, "is_admin", lambda: False),                 mock.patch.object(ui_server, "_clean_elevated", elevated),                 mock.patch.object(cleanup, "apply", lambda items, progress=None, admin=None: (
                    progress(1000, 10000, 10), progress(10000, 10000, 100),
                    {"user_temp": {"bytes": 1000, "files": 1, "errors": 0}})[-1]),                 mock.patch.dict(ui_server._CLEAN, {"at": time.time(), "items": items}):
            res = ui_server._cleanup_apply(cleanup, {"user_temp", "update_cache"})
        (ids, done_before, total, before), = calls
        self.assertEqual((ids, done_before, total), (["update_cache"], 1000, 10000))
        self.assertLessEqual(max(before), 10)  # la parte de Windows aún no empezó: la barra no puede estar llena
        self.assertEqual(ev[-1]["pct"], 100)
        self.assertEqual(res["files"], 10)


if __name__ == "__main__":
    unittest.main()
