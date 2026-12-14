"""FPS y tiempo de fotograma EN DIRECTO de cualquier juego, también con antitrampas, sin abrirlo ni inyectar nada.

Una sesión ETW en tiempo real ("ZDGE-live") escucha los eventos de presentación que Windows ya emite para cada
fotograma: DXGI Present_Start (DirectX 10/11/12), D3D9 Present_Start (DirectX 9: Left 4 Dead 2, CS:Source…) y, para
Vulkan y OpenGL, el Present de DxgKrnl. Cada evento trae el proceso y su hora QPC en la cabecera: ni el juego ni su
antitrampas se abren nunca. Es lo mismo que hace PresentMon (MsBetweenPresents), sin su OpenProcess.

Solo funciona mientras alguien la pide (el monitor de la app o el overlay): fuera de eso, ninguna sesión ni coste.
Requiere Administrador (o Performance Log Users), como cualquier sesión ETW en tiempo real: la abre el motor.
Si el motor muere, la siguiente vez se para la sesión huérfana (stop_session). GPL-3.0-only."""
from __future__ import annotations

import ctypes
import json
import math
import os
import threading
import time
import uuid
from collections import deque
from ctypes import wintypes
from pathlib import Path

import frametrace as ft

SESSION = "ZDGE-live"
DXGI = "CA11C036-0102-4A2D-A6AD-F03CFED5D3C9"
D3D9 = "783ACA0A-790E-4D7F-8451-AA850511C6B9"
DXGKRNL = "802EC45A-1E99-4B83-9920-87C98277BA9D"
DXGI_PRESENT, D3D9_PRESENT, DXGK_PRESENT = 0x2A, 0x1, 0xB8
WINDOW_S = 30.0  # los «1 % y 0,1 % bajos» del monitor: sobre los últimos 30 s, como el modo benchmark de RTSS
REAL_TIME = 0x00000100  # EVENT_TRACE_REAL_TIME_MODE
PROCESS_TRACE_MODE_REAL_TIME, PROCESS_TRACE_MODE_EVENT_RECORD = 0x00000100, 0x10000000
# sin esto Windows convierte la hora de cada evento a hora del sistema (FILETIME) y ya no se puede comparar con
# QueryPerformanceCounter: todos los fotogramas parecían «del último segundo», los FPS eran la media desde el principio
# (se quedaban «pegados») y la lista crecía sin fin. Con él, la hora queda en el reloj de la sesión (QPC).
PROCESS_TRACE_MODE_RAW_TIMESTAMP = 0x00001000
STALE_S = 3.0  # sin fotogramas nuevos en este rato (juego en pausa, captura parada): «sin datos», no el último número
MAX_FRAMES = 60_000  # tope por fuente (30 s a 2000 FPS): pase lo que pase, la lista no crece sin fin
INVALID_TRACE = (1 << 64) - 1
EVENT_FILTER_TYPE_PID = 0x80000004

_adv = ft._adv
_k32 = ctypes.WinDLL("kernel32")


class EVENT_DESCRIPTOR(ctypes.Structure):
    _fields_ = [("Id", ctypes.c_ushort), ("Version", ctypes.c_ubyte), ("Channel", ctypes.c_ubyte),
                ("Level", ctypes.c_ubyte), ("Opcode", ctypes.c_ubyte), ("Task", ctypes.c_ushort),
                ("Keyword", ctypes.c_uint64)]


class EVENT_HEADER(ctypes.Structure):
    _fields_ = [("Size", ctypes.c_ushort), ("HeaderType", ctypes.c_ushort), ("Flags", ctypes.c_ushort),
                ("EventProperty", ctypes.c_ushort), ("ThreadId", wintypes.ULONG), ("ProcessId", wintypes.ULONG),
                ("TimeStamp", ctypes.c_int64), ("ProviderId", ft.GUID), ("EventDescriptor", EVENT_DESCRIPTOR),
                ("ProcessorTime", ctypes.c_uint64), ("ActivityId", ft.GUID)]


class EVENT_RECORD(ctypes.Structure):
    _fields_ = [("EventHeader", EVENT_HEADER), ("BufferContext", wintypes.ULONG),
                ("ExtendedDataCount", ctypes.c_ushort), ("UserDataLength", ctypes.c_ushort),
                ("ExtendedData", ctypes.c_void_p), ("UserData", ctypes.c_void_p), ("UserContext", ctypes.c_void_p)]


class EVENT_TRACE_HEADER(ctypes.Structure):
    _fields_ = [("Size", ctypes.c_ushort), ("FieldTypeFlags", ctypes.c_ushort), ("Version", wintypes.ULONG),
                ("ThreadId", wintypes.ULONG), ("ProcessId", wintypes.ULONG), ("TimeStamp", ctypes.c_int64),
                ("Guid", ft.GUID), ("ProcessorTime", ctypes.c_uint64)]


class EVENT_TRACE(ctypes.Structure):
    _fields_ = [("Header", EVENT_TRACE_HEADER), ("InstanceId", wintypes.ULONG), ("ParentInstanceId", wintypes.ULONG),
                ("ParentGuid", ft.GUID), ("MofData", ctypes.c_void_p), ("MofLength", wintypes.ULONG),
                ("ClientContext", wintypes.ULONG)]


class SYSTEMTIME(ctypes.Structure):
    _fields_ = [(n, wintypes.WORD) for n in ("y", "m", "dow", "d", "h", "mi", "s", "ms")]


class TIME_ZONE_INFORMATION(ctypes.Structure):
    _fields_ = [("Bias", wintypes.LONG), ("StandardName", wintypes.WCHAR * 32), ("StandardDate", SYSTEMTIME),
                ("StandardBias", wintypes.LONG), ("DaylightName", wintypes.WCHAR * 32), ("DaylightDate", SYSTEMTIME),
                ("DaylightBias", wintypes.LONG)]


class TRACE_LOGFILE_HEADER(ctypes.Structure):
    _fields_ = [("BufferSize", wintypes.ULONG), ("Version", wintypes.ULONG), ("ProviderVersion", wintypes.ULONG),
                ("NumberOfProcessors", wintypes.ULONG), ("EndTime", ctypes.c_int64), ("TimerResolution", wintypes.ULONG),
                ("MaximumFileSize", wintypes.ULONG), ("LogFileMode", wintypes.ULONG), ("BuffersWritten", wintypes.ULONG),
                ("LogInstanceGuid", ft.GUID), ("LoggerName", ctypes.c_void_p), ("LogFileName", ctypes.c_void_p),
                ("TimeZone", TIME_ZONE_INFORMATION), ("BootTime", ctypes.c_int64), ("PerfFreq", ctypes.c_int64),
                ("StartTime", ctypes.c_int64), ("ReservedFlags", wintypes.ULONG), ("BuffersLost", wintypes.ULONG)]


EVENT_RECORD_CALLBACK = ctypes.WINFUNCTYPE(None, ctypes.POINTER(EVENT_RECORD))
BUFFER_CALLBACK = ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)


class EVENT_TRACE_LOGFILEW(ctypes.Structure):
    _fields_ = [("LogFileName", wintypes.LPWSTR), ("LoggerName", wintypes.LPWSTR), ("CurrentTime", ctypes.c_int64),
                ("BuffersRead", wintypes.ULONG), ("ProcessTraceMode", wintypes.ULONG), ("CurrentEvent", EVENT_TRACE),
                ("LogfileHeader", TRACE_LOGFILE_HEADER), ("BufferCallback", BUFFER_CALLBACK),
                ("BufferSize", wintypes.ULONG), ("Filled", wintypes.ULONG), ("EventsLost", wintypes.ULONG),
                ("EventRecordCallback", EVENT_RECORD_CALLBACK), ("IsKernelTrace", wintypes.ULONG),
                ("Context", ctypes.c_void_p)]


_adv.OpenTraceW.argtypes = [ctypes.POINTER(EVENT_TRACE_LOGFILEW)]
_adv.OpenTraceW.restype = ctypes.c_uint64
_adv.ProcessTrace.argtypes = [ctypes.POINTER(ctypes.c_uint64), wintypes.ULONG, ctypes.c_void_p, ctypes.c_void_p]
_adv.ProcessTrace.restype = wintypes.ULONG
_adv.CloseTrace.argtypes = [ctypes.c_uint64]
_adv.CloseTrace.restype = wintypes.ULONG


def _qpc_freq() -> int:
    f = ctypes.c_int64()
    _k32.QueryPerformanceFrequency(ctypes.byref(f))
    return f.value or 10_000_000


def _guid_key(g: ft.GUID) -> str:
    return str(uuid.UUID(bytes_le=bytes(g))).upper()


def _props() -> tuple[ctypes.Array, ft.EVENT_TRACE_PROPERTIES]:
    size = ctypes.sizeof(ft.EVENT_TRACE_PROPERTIES)
    buf = ctypes.create_string_buffer(size + 2 * (len(SESSION) + 1) + 16)
    p = ft.EVENT_TRACE_PROPERTIES.from_buffer(buf)
    p.Wnode.BufferSize = len(buf)
    p.LoggerNameOffset = size
    return buf, p


def stop_session() -> bool:
    """Para la sesión en directo (también la que dejó un motor muerto)."""
    buf, _ = _props()
    return _adv.ControlTraceW(0, SESSION, ctypes.addressof(buf), ft.CONTROL_STOP) == 0


def _pid_filter(pids: list[int]) -> tuple[ctypes.Array, ft.EVENT_FILTER_DESCRIPTOR]:
    raw = (wintypes.ULONG * len(pids))(*pids)
    return raw, ft.EVENT_FILTER_DESCRIPTOR(ctypes.addressof(raw), ctypes.sizeof(raw), EVENT_FILTER_TYPE_PID)


def stats(times_ms: list[float]) -> dict:
    """FPS medio, tiempo de fotograma medio y peor, 1 % y 0,1 % bajos (media de los peores fotogramas, convertida a
    FPS: el método de PresentMon/CapFrameX). Con pocos fotogramas, los bajos no se inventan: None."""
    if not times_ms:
        return {"fps": None, "ft": None, "ft_max": None, "p1": None, "p01": None}
    total = sum(times_ms)
    srt = sorted(times_ms, reverse=True)

    def low(frac: float, need: int) -> float | None:
        if len(srt) < need:
            return None
        k = max(1, math.ceil(len(srt) * frac))
        worst = sum(srt[:k]) / k
        return round(1000.0 / worst, 1) if worst > 0 else None
    return {"fps": round(1000.0 * len(times_ms) / total, 1) if total > 0 else None,
            "ft": round(total / len(times_ms), 2), "ft_max": round(srt[0], 2),
            "p1": low(0.01, 100), "p01": low(0.001, 1000)}


class Live:
    """Live(pid, out).start() … stop(). Escribe `out` (JSON) dos veces por segundo con los FPS del proceso pid:
    {pid, t, fps, ft, ft_max, p1, p01, api, frames: [ms de cada fotograma del último segundo]}."""

    def __init__(self, pid: int, out: Path | None = None):
        self.pid, self.out = int(pid), out
        self.freq = _qpc_freq()
        self.lock = threading.Lock()
        self.last = {"dxgi": None, "d3d9": None, "dxgk": None}  # hora QPC del último Present de cada fuente
        self.frames = {k: deque(maxlen=MAX_FRAMES) for k in ("dxgi", "d3d9", "dxgk")}  # (hora del evento, ms)
        self.arrived = 0  # QPC (reloj de ZDGE) de la última llegada de un fotograma: si deja de crecer, no hay datos
        self.handle = None
        self.trace = None
        self.thread = self.writer = None
        self.running = False
        self.events = 0
        self._cb = EVENT_RECORD_CALLBACK(self._on_event)
        self._keep = []

    # ---- eventos (hilo de ProcessTrace)
    def _on_event(self, rec_p) -> None:
        try:
            h = rec_p.contents.EventHeader
            if h.ProcessId != self.pid:
                return
            eid = h.EventDescriptor.Id
            prov = h.ProviderId.Data1
            if prov == 0xCA11C036 and eid == DXGI_PRESENT:
                src = "dxgi"
            elif prov == 0x783ACA0A and eid == D3D9_PRESENT:
                src = "d3d9"
            elif prov == 0x802EC45A and eid == DXGK_PRESENT:
                src = "dxgk"
            else:
                return
            ts = h.TimeStamp
            with self.lock:
                self.events += 1
                prev = self.last[src]
                self.last[src] = ts
                if prev is not None and ts > prev:
                    ms = (ts - prev) * 1000.0 / self.freq
                    if ms < 2000:  # una pausa (menú, alt-tab largo) no es un fotograma
                        self.frames[src].append((ts, ms))
                        self.arrived = self._now()
        except Exception:
            pass  # nunca una excepción dentro del callback de ETW

    def _source(self) -> str | None:
        """La API del juego: DXGI o D3D9 si las hay (lo que mide PresentMon); DxgKrnl solo para Vulkan/OpenGL."""
        for src in ("dxgi", "d3d9", "dxgk"):
            if self.frames[src]:
                return src
        return None

    def snapshot(self) -> dict:
        now = self._now()
        with self.lock:
            # las ventanas se miden desde el fotograma más nuevo (en la hora de los eventos) y «hay datos» con el reloj
            # de ZDGE (cuándo llegó el último): así no depende del reloj que use la sesión ETW ni del retraso de entrega
            for q in self.frames.values():
                while q and (q[-1][0] - q[0][0]) / self.freq > WINDOW_S:
                    q.popleft()
            src = self._source()
            q = self.frames[src] if src else deque()
            alive = bool(q) and (now - self.arrived) / self.freq <= STALE_S
            newest = q[-1][0] if q else 0
            all_ms = [ms for _, ms in q] if alive else []
            recent = [ms for ts, ms in q if (newest - ts) / self.freq <= 1.0] if alive else []
            span = [ms for ts, ms in q if (newest - ts) / self.freq <= 3.0] if alive else []
        s = stats(recent)
        lows = stats(all_ms)
        stale = not recent
        return {"pid": self.pid, "t": time.time(), "api": {"dxgi": "DirectX 10-12", "d3d9": "DirectX 9",
                                                             "dxgk": "Vulkan / OpenGL"}.get(src or "", None),
                "fps": None if stale else s["fps"], "ft": None if stale else s["ft"],
                "ft_max": None if stale else s["ft_max"], "p1": lows["p1"], "p01": lows["p01"],
                "frames": [round(x, 2) for x in recent[-500:]], "span": [round(x, 2) for x in span[-1500:]]}

    def _now(self) -> int:
        c = ctypes.c_int64()
        _k32.QueryPerformanceCounter(ctypes.byref(c))
        return c.value

    # ---- sesión
    def start(self) -> bool:
        ft.stop_orphans()  # con la sesión huérfana de PresentMon abierta, aquí no llegaba ni un evento
        guid = ft.GUID.of(str(uuid.uuid4()))
        h = ctypes.c_uint64()
        buf, p = _props()
        p.Wnode.Guid, p.Wnode.ClientContext, p.Wnode.Flags = guid, ft.CLOCK_QPC, ft.WNODE_FLAG_TRACED_GUID
        p.BufferSize, p.MinimumBuffers, p.MaximumBuffers = 64, 8, 64
        p.LogFileMode, p.FlushTimer = REAL_TIME, 1
        rc = _adv.StartTraceW(ctypes.byref(h), SESSION, ctypes.addressof(buf))
        if rc == ft.ERROR_ALREADY_EXISTS:  # huérfana de un motor que murió
            stop_session()
            rc = _adv.StartTraceW(ctypes.byref(h), SESSION, ctypes.addressof(buf))
        if rc != 0:
            return False
        self.handle = h.value
        ok = 0
        for g, ids in ((DXGI, [DXGI_PRESENT]), (D3D9, [D3D9_PRESENT])):
            # filtro por proceso: Windows solo entrega los eventos del juego (los proveedores de modo usuario lo admiten)
            raw_ids, desc_ids = ft._event_filter(ids)
            raw_pid, desc_pid = _pid_filter([self.pid])
            descs = (ft.EVENT_FILTER_DESCRIPTOR * 2)(desc_ids, desc_pid)
            params = ft.ENABLE_TRACE_PARAMETERS(2, ft.IGNORE_KEYWORD_0, 0, guid,
                                                ctypes.cast(descs, ctypes.POINTER(ft.EVENT_FILTER_DESCRIPTOR)), 2)
            gg = ft.GUID.of(g)
            if _adv.EnableTraceEx2(self.handle, ctypes.byref(gg), ft.ENABLE, 0, 0x8000000000000002,
                                   0x8000000000000002, 0, ctypes.byref(params)) == 0:
                ok += 1
            self._keep += [raw_ids, raw_pid, descs]
        # DxgKrnl (proveedor del kernel: sin filtro por proceso, se filtra aquí) para Vulkan y OpenGL
        if ft._enable(self.handle, guid, DXGKRNL, ft.ENABLE, 4, 0x0000000008000841, 0, [DXGK_PRESENT]) == 0:
            ok += 1
        if not ok:
            self.stop()
            return False
        log = EVENT_TRACE_LOGFILEW()
        log.LoggerName = SESSION
        log.ProcessTraceMode = PROCESS_TRACE_MODE_REAL_TIME | PROCESS_TRACE_MODE_EVENT_RECORD | PROCESS_TRACE_MODE_RAW_TIMESTAMP
        log.EventRecordCallback = self._cb
        self._log = log
        self.trace = _adv.OpenTraceW(ctypes.byref(log))
        if self.trace in (INVALID_TRACE, 0xFFFFFFFF):
            self.trace = None
            self.stop()
            return False
        self.running = True
        self.thread = threading.Thread(target=self._process, name="zdge-live-etw", daemon=True)
        self.thread.start()
        if self.out is not None:
            self.writer = threading.Thread(target=self._write_loop, name="zdge-live-out", daemon=True)
            self.writer.start()
        return True

    def alive(self) -> bool:
        """¿Sigue viva la captura? ProcessTrace vuelve en cuanto la sesión ETW se para (la paró otro programa, Windows…)."""
        return bool(self.running and self.thread is not None and self.thread.is_alive())

    def _process(self) -> None:
        t = ctypes.c_uint64(self.trace)
        self.process_rc = _adv.ProcessTrace(ctypes.byref(t), 1, None, None)  # vuelve cuando se para la sesión

    def _write_loop(self) -> None:
        while self.running:
            snap = self.snapshot()
            try:
                tmp = self.out.with_name(self.out.name + ".tmp")
                tmp.write_text(json.dumps(snap), encoding="utf-8")
                os.replace(tmp, self.out)
            except OSError:
                pass
            time.sleep(0.5)

    def stop(self) -> None:
        self.running = False
        if self.trace is not None:
            _adv.CloseTrace(self.trace)
            self.trace = None
        if self.handle is not None:
            self.handle = None
            stop_session()
        if self.thread:
            self.thread.join(timeout=3)
        if self.out is not None:
            try:
                self.out.unlink(missing_ok=True)
            except OSError:
                pass


class _Scan(Live):
    """Prueba: cuenta los Present de TODOS los procesos (para comprobar la sesión sin saber qué pid mirar)."""

    def __init__(self):
        super().__init__(0)
        self.count: dict[tuple[int, str], int] = {}
        self.total = 0
        self.rcs = []

    def _on_event(self, rec_p) -> None:
        try:
            h = rec_p.contents.EventHeader
            self.total += 1
            src = {0xCA11C036: "dxgi", 0x783ACA0A: "d3d9", 0x802EC45A: "dxgk"}.get(h.ProviderId.Data1)
            if src:
                k = (h.ProcessId, src)
                self.count[k] = self.count.get(k, 0) + 1
        except Exception:
            pass


def scan(seconds: float, out: Path) -> None:
    """Sin filtro por proceso (DXGI/D3D9 sin el filtro de pid): qué procesos presentan y cuántos fotogramas por segundo."""
    import psutil
    sc = _Scan()
    sc.pid = 0
    ok = sc.start_unfiltered()
    time.sleep(seconds)
    sc.stop()
    rows = []
    for (pid, src), n in sorted(sc.count.items(), key=lambda kv: -kv[1])[:12]:
        try:
            name = psutil.Process(pid).name()
        except Exception:
            name = "?"
        rows.append({"pid": pid, "name": name, "api": src, "fps": round(n / seconds, 1)})
    out.write_text(json.dumps({"started": ok, "enable_rc": sc.rcs, "events": sc.total, "rows": rows}, indent=1), encoding="utf-8")


def _start_unfiltered(self) -> bool:
    """Como start(), sin el filtro por proceso (solo para la prueba)."""
    guid = ft.GUID.of(str(uuid.uuid4()))
    h = ctypes.c_uint64()
    buf, p = _props()
    p.Wnode.Guid, p.Wnode.ClientContext, p.Wnode.Flags = guid, ft.CLOCK_QPC, ft.WNODE_FLAG_TRACED_GUID
    p.BufferSize, p.MinimumBuffers, p.MaximumBuffers = 64, 8, 64
    p.LogFileMode, p.FlushTimer = REAL_TIME, 1
    rc = _adv.StartTraceW(ctypes.byref(h), SESSION, ctypes.addressof(buf))
    if rc == ft.ERROR_ALREADY_EXISTS:
        stop_session()
        rc = _adv.StartTraceW(ctypes.byref(h), SESSION, ctypes.addressof(buf))
    if rc != 0:
        return False
    self.handle = h.value
    for g, ids in ((DXGI, [DXGI_PRESENT]), (D3D9, [D3D9_PRESENT])):
        self.rcs.append(ft._enable(self.handle, guid, g, ft.ENABLE, 0, 0x8000000000000002, 0x8000000000000002, ids))
    self.rcs.append(ft._enable(self.handle, guid, DXGKRNL, ft.ENABLE, 4, 0x0000000008000841, 0, [DXGK_PRESENT]))
    log = EVENT_TRACE_LOGFILEW()
    log.LoggerName = SESSION
    log.ProcessTraceMode = PROCESS_TRACE_MODE_REAL_TIME | PROCESS_TRACE_MODE_EVENT_RECORD | PROCESS_TRACE_MODE_RAW_TIMESTAMP
    log.EventRecordCallback = self._cb
    self._log = log
    self.trace = _adv.OpenTraceW(ctypes.byref(log))
    if self.trace in (INVALID_TRACE, 0xFFFFFFFF):
        self.trace = None
        self.stop()
        return False
    self.running = True
    self.thread = threading.Thread(target=self._process, daemon=True)
    self.thread.start()
    return True


_Scan.start_unfiltered = _start_unfiltered


if __name__ == "__main__":  # prueba: python livefps.py <pid> [segundos]  ·  python livefps.py --scan <salida.json>
    import sys
    if sys.argv[1] == "--scan":
        scan(6.0, Path(sys.argv[2]))
        sys.exit(0)
    pid, secs = int(sys.argv[1]), float(sys.argv[2]) if len(sys.argv) > 2 else 5
    lv = Live(pid)
    print("start", lv.start())
    for _ in range(int(secs)):
        time.sleep(1)
        s = lv.snapshot()
        print({k: s[k] for k in ("api", "fps", "ft", "ft_max", "p1", "p01")}, "events", lv.events)
    lv.stop()
