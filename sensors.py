"""Monitor: todo lo que pasa en el PC mientras juegas, leído de la fuente más fiable de cada PC, sin drivers propios.

- Gráfica NVIDIA: NVML (la DLL del driver, la misma que usa nvidia-smi): uso, temperatura, relojes, VRAM, ventilador,
  consumo, límite de potencia y por qué baja el reloj (potencia o temperatura). Microsegundos por lectura.
- Gráfica AMD/Intel (o NVIDIA sin NVML): D3DKMT, lo que lee el Administrador de tareas (temperatura, ventilador,
  consumo, relojes) + los contadores de Windows (uso del motor 3D y VRAM).
- Procesador: uso total y por hilo (psutil), núcleo más cargado y reloj efectivo real (% Processor Performance ×
  frecuencia base, lo que enseña el Administrador de tareas: incluye el turbo).
  La temperatura del procesador NO: Windows solo la da con un driver de bajo nivel (WinRing0 y similares), que
  Defender marca como vulnerable y los antitrampas bloquean. ZDGE no instala drivers: se dice, no se inventa.
- Memoria, disco y red: psutil y el ping que la app ya mide.
- Juego: FPS, tiempo de fotograma y bajos, del motor (livefps.py, ETW en directo) mientras el monitor lo pide.

Un dato que un PC no tiene sale como None con su motivo en "missing": la interfaz lo explica en vez de enseñar 0.
GPL-3.0-only."""
from __future__ import annotations

import contextlib
import ctypes
import json
import os
import threading
import time
from ctypes import wintypes
from pathlib import Path

import psutil

# ---------------------------------------------------------------- NVIDIA (NVML)
THROTTLE_POWER = 0x4 | 0x80          # SW power cap, HW power brake
THROTTLE_THERMAL = 0x20 | 0x40 | 0x8  # SW thermal, HW thermal, HW slowdown


class _Mem(ctypes.Structure):
    _fields_ = [("total", ctypes.c_ulonglong), ("free", ctypes.c_ulonglong), ("used", ctypes.c_ulonglong)]


class _Util(ctypes.Structure):
    _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]


class Nvml:
    def __init__(self):
        self.h, self.name = None, None
        try:
            self.lib = ctypes.WinDLL(os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvml.dll"))
            if self.lib.nvmlInit_v2() != 0:
                return
            h = ctypes.c_void_p()
            if self.lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(h)) != 0:
                return
            self.h = h
            buf = ctypes.create_string_buffer(96)
            if self.lib.nvmlDeviceGetName(h, buf, 96) == 0:
                self.name = buf.value.decode(errors="replace")
        except (OSError, AttributeError):
            self.h = None

    def _u(self, fn: str, *args) -> int | None:
        v = ctypes.c_uint()
        f = getattr(self.lib, fn, None)
        if f is None or f(self.h, *args, ctypes.byref(v)) != 0:
            return None
        return v.value

    def read(self) -> dict:
        if not self.h:
            return {}
        out = {}
        u = _Util()
        if self.lib.nvmlDeviceGetUtilizationRates(self.h, ctypes.byref(u)) == 0:
            out["gpu_util"] = float(u.gpu)
        if (t := self._u("nvmlDeviceGetTemperature", 0)) is not None:
            out["gpu_temp"] = float(t)
        if (c := self._u("nvmlDeviceGetClockInfo", 0)) is not None:
            out["gpu_clock"] = float(c)
        if (c := self._u("nvmlDeviceGetClockInfo", 2)) is not None:
            out["gpu_mem_clock"] = float(c)
        m = _Mem()
        if self.lib.nvmlDeviceGetMemoryInfo(self.h, ctypes.byref(m)) == 0 and m.total:
            out["vram"] = m.used / 2**20
            out["vram_total"] = m.total / 2**20
        if (f := self._u("nvmlDeviceGetFanSpeed")) is not None:
            out["gpu_fan"] = float(f)
        power, limit = self._u("nvmlDeviceGetPowerUsage"), self._u("nvmlDeviceGetEnforcedPowerLimit")
        if power is not None:
            out["gpu_power"] = power / 1000.0
            if limit:
                out["gpu_power_pct"] = 100.0 * power / limit
        r = ctypes.c_ulonglong()
        fn = getattr(self.lib, "nvmlDeviceGetCurrentClocksEventReasons", None) or \
            getattr(self.lib, "nvmlDeviceGetCurrentClocksThrottleReasons", None)
        if fn is not None and fn(self.h, ctypes.byref(r)) == 0:
            out["limit"] = "thermal" if r.value & THROTTLE_THERMAL else "power" if r.value & THROTTLE_POWER else None
        return out


# ---------------------------------------------------------------- cualquier gráfica (D3DKMT, el Administrador de tareas)
class _LUID(ctypes.Structure):
    _fields_ = [("Low", wintypes.DWORD), ("High", wintypes.LONG)]


class _ADAPTERINFO(ctypes.Structure):
    _fields_ = [("hAdapter", ctypes.c_uint), ("AdapterLuid", _LUID), ("NumOfSources", wintypes.ULONG),
                ("bPrecise", wintypes.BOOL)]


class _ENUM2(ctypes.Structure):
    _fields_ = [("NumAdapters", wintypes.ULONG), ("pAdapters", ctypes.POINTER(_ADAPTERINFO))]


class _QAI(ctypes.Structure):
    _fields_ = [("hAdapter", ctypes.c_uint), ("Type", ctypes.c_int), ("pData", ctypes.c_void_p), ("Size", ctypes.c_uint)]


class _PERF(ctypes.Structure):  # D3DKMT_ADAPTER_PERFDATA (WDDM 2.4+)
    _fields_ = [("PhysicalAdapterIndex", ctypes.c_uint32), ("MemoryFrequency", ctypes.c_uint64),
                ("MaxMemoryFrequency", ctypes.c_uint64), ("MaxMemoryFrequencyOC", ctypes.c_uint64),
                ("MemoryBandwidth", ctypes.c_uint64), ("PCIEBandwidth", ctypes.c_uint64), ("FanRPM", ctypes.c_ulong),
                ("Power", ctypes.c_ulong), ("Temperature", ctypes.c_ulong), ("PowerStateOverride", ctypes.c_ubyte)]


class _NODE(ctypes.Structure):  # D3DKMT_NODE_PERFDATA
    _fields_ = [("NodeOrdinal", ctypes.c_uint32), ("PhysicalAdapterIndex", ctypes.c_uint32),
                ("Frequency", ctypes.c_uint64), ("MaxFrequency", ctypes.c_uint64), ("MaxFrequencyOC", ctypes.c_uint64),
                ("Voltage", ctypes.c_ulong), ("VoltageMax", ctypes.c_ulong), ("VoltageMaxOC", ctypes.c_ulong),
                ("MaxTransitionLatency", ctypes.c_uint64)]


KMT_NODEPERF, KMT_ADAPTERPERF = 61, 62


class Kmt:
    """La gráfica con datos de rendimiento (la dedicada: la integrada y los adaptadores de software no los dan)."""

    def __init__(self):
        self.h = None
        with contextlib.suppress(OSError, AttributeError):
            self.gdi = ctypes.WinDLL("gdi32")
            e = _ENUM2(0, None)
            if self.gdi.D3DKMTEnumAdapters2(ctypes.byref(e)) != 0 or not e.NumAdapters:
                return
            arr = (_ADAPTERINFO * e.NumAdapters)()
            e.pAdapters = arr
            if self.gdi.D3DKMTEnumAdapters2(ctypes.byref(e)) != 0:
                return
            for a in arr[:e.NumAdapters]:
                p = self._perf(a.hAdapter)
                if p and (p.Temperature or p.FanRPM or p.MemoryFrequency):
                    self.h = a.hAdapter
                    break

    def _query(self, h: int, typ: int, obj) -> bool:
        q = _QAI(h, typ, ctypes.cast(ctypes.byref(obj), ctypes.c_void_p), ctypes.sizeof(obj))
        return self.gdi.D3DKMTQueryAdapterInfo(ctypes.byref(q)) == 0

    def _perf(self, h: int):
        p = _PERF()
        return p if self._query(h, KMT_ADAPTERPERF, p) else None

    def read(self) -> dict:
        if self.h is None:
            return {}
        out = {}
        p = self._perf(self.h)
        if p:
            if 50 <= p.Temperature <= 1250:  # décimas de grado: 5-125 °C (fuera de eso, el driver no lo da)
                out["gpu_temp"] = p.Temperature / 10.0
            if p.FanRPM:
                out["gpu_fan_rpm"] = float(p.FanRPM)
            if 0 < p.Power <= 1500:  # tanto por mil del consumo máximo
                out["gpu_power_pct"] = p.Power / 10.0
            if p.MemoryFrequency:
                out["gpu_mem_clock"] = p.MemoryFrequency / 1e6
        n = _NODE()
        if self._query(self.h, KMT_NODEPERF, n) and 0 < n.Frequency < 10**11:
            out["gpu_clock"] = n.Frequency / 1e6
        return out


# ---------------------------------------------------------------- contadores de Windows (PDH), también en arrays
class _PDH_VALUE(ctypes.Structure):
    _fields_ = [("CStatus", wintypes.DWORD), ("doubleValue", ctypes.c_double)]


class _PDH_ITEM(ctypes.Structure):
    _fields_ = [("szName", wintypes.LPWSTR), ("FmtValue", _PDH_VALUE)]


_pdh = ctypes.WinDLL("pdh")
_pdh.PdhOpenQueryW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
_pdh.PdhAddEnglishCounterW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
_pdh.PdhCollectQueryData.argtypes = [ctypes.c_void_p]
_pdh.PdhGetFormattedCounterValue.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(_PDH_VALUE)]
_pdh.PdhGetFormattedCounterArrayW.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                              ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
_pdh.PdhCloseQuery.argtypes = [ctypes.c_void_p]
PDH_FMT_DOUBLE, PDH_MORE_DATA = 0x200, 0x800007D2


class Pdh:
    def __init__(self, paths: dict[str, str]):
        self.q, self.c = ctypes.c_void_p(), {}
        if _pdh.PdhOpenQueryW(None, None, ctypes.byref(self.q)) != 0:
            self.q = None
            return
        for key, path in paths.items():
            h = ctypes.c_void_p()
            if _pdh.PdhAddEnglishCounterW(self.q, path, None, ctypes.byref(h)) == 0:
                self.c[key] = h
        _pdh.PdhCollectQueryData(self.q)

    def collect(self) -> None:
        if self.q:
            _pdh.PdhCollectQueryData(self.q)

    def value(self, key: str) -> float | None:
        h = self.c.get(key)
        v = _PDH_VALUE()
        if h is None or _pdh.PdhGetFormattedCounterValue(h, PDH_FMT_DOUBLE, None, ctypes.byref(v)) != 0 or v.CStatus > 1:
            return None
        return v.doubleValue

    def array(self, key: str) -> dict[str, float]:
        h = self.c.get(key)
        if h is None:
            return {}
        size, count = wintypes.DWORD(0), wintypes.DWORD(0)
        rc = _pdh.PdhGetFormattedCounterArrayW(h, PDH_FMT_DOUBLE, ctypes.byref(size), ctypes.byref(count), None)
        if rc != PDH_MORE_DATA or not size.value:
            return {}
        buf = ctypes.create_string_buffer(size.value)
        if _pdh.PdhGetFormattedCounterArrayW(h, PDH_FMT_DOUBLE, ctypes.byref(size), ctypes.byref(count), buf) != 0:
            return {}
        items = ctypes.cast(buf, ctypes.POINTER(_PDH_ITEM))
        return {items[i].szName: items[i].FmtValue.doubleValue for i in range(count.value)
                if items[i].FmtValue.CStatus <= 1}


# ---------------------------------------------------------------- el muestreador
ALL = ("fps", "ft", "p1", "p01", "gpu_util", "gpu_temp", "gpu_clock", "gpu_mem_clock", "vram", "gpu_fan",
       "gpu_fan_rpm", "gpu_power", "gpu_power_pct", "cpu_util", "cpu_core_max", "cpu_clock", "cpu_temp", "ram",
       "commit", "disk_read", "disk_write", "net_down", "net_up", "ping")
GAME = ("fps", "ft", "p1", "p01")


class Sampler:
    def __init__(self, live_path: Path | None = None, ping=None):
        self.live_path, self.ping = live_path, ping
        self.nv = Nvml()
        self.kmt = Kmt()
        self.pdh = Pdh({"perf": r"\Processor Information(_Total)\% Processor Performance",
                        "base": r"\Processor Information(_Total)\Processor Frequency",
                        "eng": r"\GPU Engine(*engtype_3D)\Utilization Percentage",
                        "ded": r"\GPU Adapter Memory(*)\Dedicated Usage",
                        "commit": r"\Memory\Committed Bytes"})
        psutil.cpu_percent(None, percpu=True)
        self.prev_io = (time.monotonic(), psutil.disk_io_counters(), psutil.net_io_counters())
        self.gpu_name = self.nv.name

    def _game(self) -> dict | None:
        if not self.live_path:
            return None
        with contextlib.suppress(OSError, ValueError):
            d = json.loads(self.live_path.read_text(encoding="utf-8"))
            if time.time() - float(d.get("t", 0)) <= 3.0:
                return d
        return None

    def sample(self) -> dict:
        m: dict[str, float | None] = {k: None for k in ALL}
        missing: dict[str, str] = {}
        info: dict = {"gpu": self.gpu_name}
        # gráfica: NVML primero; D3DKMT y PDH rellenan lo que falte (o todo, en AMD/Intel)
        gpu = self.nv.read()
        for k, v in self.kmt.read().items():
            gpu.setdefault(k, v)
        self.pdh.collect()
        if "gpu_util" not in gpu and (eng := self.pdh.array("eng")):
            # por adaptador (luid_…): el que más usa el motor 3D; dentro, la suma de sus procesos
            per: dict[str, float] = {}
            for name, v in eng.items():
                luid = name.split("_phys")[0] if "_phys" in name else name[:40]
                per[luid] = per.get(luid, 0.0) + v
            gpu["gpu_util"] = min(100.0, max(per.values()))
        if "vram" not in gpu and (ded := self.pdh.array("ded")):
            gpu["vram"] = max(ded.values()) / 2**20
        info["limit"] = gpu.pop("limit", None)
        info["vram_total"] = gpu.pop("vram_total", None)
        m.update({k: v for k, v in gpu.items() if k in m})
        # procesador
        cores = psutil.cpu_percent(None, percpu=True)
        if cores:
            m["cpu_util"] = sum(cores) / len(cores)
            m["cpu_core_max"] = max(cores)
        perf, base = self.pdh.value("perf"), self.pdh.value("base")
        if perf and base:
            m["cpu_clock"] = perf / 100.0 * base
        missing["cpu_temp"] = "driver"
        # memoria
        vm = psutil.virtual_memory()
        m["ram"] = (vm.total - vm.available) / 2**30
        info["ram_total"] = vm.total / 2**30
        if (c := self.pdh.value("commit")) is not None:
            m["commit"] = c / 2**30  # memoria comprometida: la RAM más lo que Windows promete en el archivo de paginación
        # disco y red: bytes desde la muestra anterior
        now, dio, nio = time.monotonic(), psutil.disk_io_counters(), psutil.net_io_counters()
        t0, d0, n0 = self.prev_io
        dt = max(0.2, now - t0)
        if dio and d0:
            m["disk_read"] = max(0.0, (dio.read_bytes - d0.read_bytes) / dt / 2**20)
            m["disk_write"] = max(0.0, (dio.write_bytes - d0.write_bytes) / dt / 2**20)
        if nio and n0:
            m["net_down"] = max(0.0, (nio.bytes_recv - n0.bytes_recv) * 8 / dt / 1e6)
            m["net_up"] = max(0.0, (nio.bytes_sent - n0.bytes_sent) * 8 / dt / 1e6)
        self.prev_io = (now, dio, nio)
        if self.ping:
            m["ping"] = self.ping()
        # juego
        game = self._game()
        if game:
            for k in GAME:
                m[k] = game.get(k)
        # lo que falta y por qué (la interfaz lo explica)
        for k in ALL:
            if m[k] is None and k not in missing:
                if k in GAME:
                    missing[k] = "no_game"
                elif k.startswith("gpu") or k == "vram":
                    missing[k] = "gpu"
                else:
                    missing[k] = "na"
        info["cores"] = len(cores or [])
        return {"t": time.time(), "m": {k: (round(v, 2) if isinstance(v, float) else v) for k, v in m.items()},
                "missing": missing, "info": info, "cores": [round(c, 1) for c in cores or []],
                "frames": (game or {}).get("frames", []), "api": (game or {}).get("api"),
                "game_pid": (game or {}).get("pid")}


class Monitor:
    """Muestrea una vez por segundo solo mientras hace falta y guarda los últimos 15 min:
    - mientras la app pide datos (latest), y 20 s más;
    - y, si el monitor se abrió, durante toda la partida que haya en marcha aunque la ventana esté tapada por el juego
      (al volver a la app se ve la partida entera). Sin partida y sin nadie mirando, el hilo se para y olvida.
    `want` le dice al motor que encienda los FPS en directo (livefps); se renueva cada pocos segundos."""

    IDLE_S, KEEP = 20.0, 900

    def __init__(self, live_path: Path, want_path: Path, ping=None):
        self.live_path, self.want_path, self.ping = live_path, want_path, ping
        self.lock = threading.Lock()
        self.hist: list[dict] = []
        self.asked = 0.0
        self.thread = None
        self.sampler = None
        self.touched = 0.0

    def latest(self, since: float = 0.0) -> dict:
        """Las muestras posteriores a `since` (todas las guardadas si es 0) y la última."""
        now = time.monotonic()
        with self.lock:
            self.asked = now
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._loop, name="zdge-monitor", daemon=True)
                self.thread.start()
            self._want(now)
            new = [x for x in self.hist if x["t"] > since]
            return {"samples": new[-self.KEEP:], "last": self.hist[-1] if self.hist else None}

    def _want(self, now: float) -> None:
        if now - self.touched > 4:
            self.touched = now
            with contextlib.suppress(OSError):
                self.want_path.parent.mkdir(parents=True, exist_ok=True)
                self.want_path.write_text(str(time.time()), encoding="utf-8")

    def _gaming(self) -> bool:
        with contextlib.suppress(OSError):
            return time.time() - self.live_path.stat().st_mtime < 10
        return False

    def _loop(self) -> None:
        if self.sampler is None:
            self.sampler = Sampler(self.live_path, self.ping)
            time.sleep(1.0)  # el uso por hilo y los contadores de tasa necesitan un segundo entre lecturas: sin esto, 0 %
        while True:
            now = time.monotonic()
            gaming = self._gaming()
            if now - self.asked >= self.IDLE_S and not gaming:
                break
            if gaming:
                with self.lock:
                    self._want(now)  # que el motor siga dando FPS aunque la ventana esté tapada por el juego
            t0 = time.monotonic()
            with contextlib.suppress(Exception):  # un sensor que falla una vez no apaga el monitor
                s = self.sampler.sample()
                with self.lock:
                    self.hist.append(s)
                    del self.hist[:-self.KEEP]
            time.sleep(max(0.05, 1.0 - (time.monotonic() - t0)))
        with self.lock:
            self.hist.clear()


# ---------------------------------------------------------------- overlay en el juego (OSD)
GRAPH_POINTS = 300  # la gráfica del overlay mide ~200 px de ancho: más puntos no se ven y cuestan JSON y CPU


def graph_points(frames: list, n: int = GRAPH_POINTS) -> list:
    """Hasta n puntos para la gráfica de tiempos de fotograma. Cada punto es el tramo de fotogramas que representa:
    su suma (lo que dura, para el eje del tiempo) no hace falta; se envía el peor (máximo) para que un tirón no se
    pierda al reducir. Con la gráfica apagada, el motor no envía ninguno."""
    if len(frames) <= n:
        return list(frames)
    step = len(frames) / n
    return [max(frames[int(i * step):max(int(i * step) + 1, int((i + 1) * step))]) for i in range(n)]


OSD_ITEMS = ("fps", "p1", "ft", "gpu_util", "gpu_temp", "cpu_util", "cpu_core_max", "vram", "ram")  # «Columna precisa»


def prefs_path() -> Path:
    """Lo que eliges en el monitor de la app (la ventana lo guarda en %LOCALAPPDATA%\\ZDGE\\monitor.json)."""
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "ZDGE" / "monitor.json"


def osd_prefs(path: Path | None = None) -> dict:
    """{"on", "corner", "items"}: el overlay está apagado salvo que lo enciendas en el monitor."""
    d = {}
    with contextlib.suppress(OSError, ValueError, AttributeError):
        d = json.loads((path or prefs_path()).read_text(encoding="utf-8")).get("osd") or {}
    items = [i for i in d.get("items") or OSD_ITEMS if isinstance(i, str)]
    return {"on": bool(d.get("on")), "corner": d.get("corner") if d.get("corner") in ("tl", "tr", "bl", "br") else "tl",
            "items": items or list(OSD_ITEMS), "hotkey_on": d.get("hotkey_on") is not False}


def toggle_osd(path: Path | None = None) -> bool:
    """Ctrl+Mayús+O en partida: enciende o apaga el overlay, igual que el interruptor del monitor (lo guarda en
    monitor.json, así la app enseña el interruptor como quedó). Devuelve cómo queda."""
    p = path or prefs_path()
    d = {}
    with contextlib.suppress(OSError, ValueError):
        d = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(d, dict):
        d = {}
    osd = d.get("osd") if isinstance(d.get("osd"), dict) else {}
    osd["on"] = not bool(osd.get("on"))
    d["osd"] = osd
    with contextlib.suppress(OSError):
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps(d), encoding="utf-8")
        os.replace(tmp, p)
    return osd["on"]


class Feed:
    """Lo que dibuja el overlay (ZDGE.exe --osd): una muestra por segundo de los sensores más los FPS al momento
    (livefps), en data/osd.json. Lo lleva el motor de Game Mode durante la partida, solo con el overlay encendido."""

    def __init__(self, out: Path, live, prefs, why=lambda: None):
        self.out, self.live, self.prefs, self.why = out, live, prefs, why
        self.running = False
        self.thread = None
        self.sampler = None

    def start(self) -> None:
        self.running = True
        self.thread = threading.Thread(target=self._loop, name="zdge-osd-feed", daemon=True)
        self.thread.start()

    def _loop(self) -> None:
        with contextlib.suppress(Exception):
            self.sampler = Sampler(None, None)
        time.sleep(1.0)
        while self.running:
            t0 = time.monotonic()
            with contextlib.suppress(Exception):
                s = self.sampler.sample() if self.sampler else {"m": {}, "info": {}}
                lv = self.live() or {}
                for k in GAME:
                    s["m"][k] = lv.get(k)
                p = self.prefs()
                doc = {"t": time.time(), "m": s["m"], "info": s.get("info", {}), "api": lv.get("api"),
                       "frames": graph_points(lv.get("span", [])) if "ft_graph" in p["items"] else [],
                       "items": p["items"], "corner": p["corner"],
                       "hotkey": bool(p.get("hotkey")),  # el overlay recuerda Ctrl+Mayús+O solo si funciona
                       "why": None if lv else self.why()}  # por qué aún no hay FPS (p. ej. sin administrador)
                tmp = self.out.with_name(self.out.name + ".tmp")
                tmp.write_text(json.dumps(doc), encoding="utf-8")
                os.replace(tmp, self.out)
            time.sleep(max(0.05, 0.5 - (time.monotonic() - t0)))  # dos veces por segundo: los FPS se ven al momento

    def stop(self) -> None:
        self.running = False
        if self.thread:
            self.thread.join(timeout=3)
        with contextlib.suppress(OSError):
            self.out.unlink(missing_ok=True)  # sin archivo, el overlay se cierra solo
