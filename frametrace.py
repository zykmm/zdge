"""Captura de frames SIN abrir el juego: los eventos de presentación se graban a un .etl durante la partida y
PresentMon los analiza después, sin conexión (--etl_file).

Por qué: PresentMon en vivo resuelve el nombre de cada proceso que presenta con OpenProcess (QueryProcessName en
PresentMon/OutputThread.cpp, v2.6.1). Con un antitrampas, ZDGE no abre el juego ni deja que lo abra una herramienta
suya. Al analizar un .etl, PresentMon no llama a OpenProcess (PMTraceSession::Start salta StartTrace/EnableProviders
y solo hace OpenTrace sobre el archivo).

Los proveedores, IDs de evento, niveles y keywords son los mismos que activa PresentMon 2.6.1 con sus opciones por
defecto (pantalla, GPU y entrada: PresentData/PresentMonTraceSession.cpp, EnableProvidersListing), con el mismo filtro
por ID de evento, así que el .etl lleva lo que PresentMon necesita y poco más. Reloj QPC, como PresentMon: las horas
del CSV (--qpc_time_ms) siguen alineadas con time.perf_counter().

Sin logman ni procesos auxiliares: StartTraceW/EnableTraceEx2/ControlTraceW desde el propio motor. Durante la partida
nadie consume los eventos en tiempo real (el kernel los escribe al disco): se ahorra el proceso de PresentMon.
Una sesión ETW sobrevive al proceso que la creó: si el motor muere, la siguiente arranque la para (recover()).
Requiere Administrador (o el grupo Performance Log Users), como PresentMon en vivo. GPL-3.0-only."""
import contextlib
import ctypes
import json
import subprocess
import uuid
from ctypes import wintypes
from pathlib import Path

SESSION = "ZDGE-frames"
MAX_MB = 4096  # tope del .etl: en modo secuencial, al llegar ETW deja de escribir (no llena el disco)

_adv = ctypes.WinDLL("advapi32", use_last_error=True)


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8)]

    @classmethod
    def of(cls, text: str) -> "GUID":
        u = uuid.UUID(text)
        g = cls()
        g.Data1, g.Data2, g.Data3 = u.fields[0], u.fields[1], u.fields[2]
        g.Data4[:] = list(u.bytes[8:])
        return g


class WNODE_HEADER(ctypes.Structure):
    _fields_ = [("BufferSize", wintypes.ULONG), ("ProviderId", wintypes.ULONG), ("HistoricalContext", ctypes.c_uint64),
                ("TimeStamp", ctypes.c_int64), ("Guid", GUID), ("ClientContext", wintypes.ULONG),
                ("Flags", wintypes.ULONG)]


class EVENT_TRACE_PROPERTIES(ctypes.Structure):
    _fields_ = [("Wnode", WNODE_HEADER), ("BufferSize", wintypes.ULONG), ("MinimumBuffers", wintypes.ULONG),
                ("MaximumBuffers", wintypes.ULONG), ("MaximumFileSize", wintypes.ULONG),
                ("LogFileMode", wintypes.ULONG), ("FlushTimer", wintypes.ULONG), ("EnableFlags", wintypes.ULONG),
                ("AgeLimit", wintypes.LONG), ("NumberOfBuffers", wintypes.ULONG), ("FreeBuffers", wintypes.ULONG),
                ("EventsLost", wintypes.ULONG), ("BuffersWritten", wintypes.ULONG),
                ("LogBuffersLost", wintypes.ULONG), ("RealTimeBuffersLost", wintypes.ULONG),
                ("LoggerThreadId", wintypes.HANDLE), ("LogFileNameOffset", wintypes.ULONG),
                ("LoggerNameOffset", wintypes.ULONG)]


class EVENT_FILTER_DESCRIPTOR(ctypes.Structure):
    _fields_ = [("Ptr", ctypes.c_uint64), ("Size", wintypes.ULONG), ("Type", wintypes.ULONG)]


class ENABLE_TRACE_PARAMETERS(ctypes.Structure):
    _fields_ = [("Version", wintypes.ULONG), ("EnableProperty", wintypes.ULONG), ("ControlFlags", wintypes.ULONG),
                ("SourceId", GUID), ("EnableFilterDesc", ctypes.POINTER(EVENT_FILTER_DESCRIPTOR)),
                ("FilterDescCount", wintypes.ULONG)]


_adv.StartTraceW.argtypes = [ctypes.POINTER(ctypes.c_uint64), wintypes.LPCWSTR, ctypes.c_void_p]
_adv.StartTraceW.restype = wintypes.ULONG
_adv.ControlTraceW.argtypes = [ctypes.c_uint64, wintypes.LPCWSTR, ctypes.c_void_p, wintypes.ULONG]
_adv.ControlTraceW.restype = wintypes.ULONG
_adv.EnableTraceEx2.argtypes = [ctypes.c_uint64, ctypes.POINTER(GUID), wintypes.ULONG, ctypes.c_ubyte,
                                ctypes.c_uint64, ctypes.c_uint64, wintypes.ULONG,
                                ctypes.POINTER(ENABLE_TRACE_PARAMETERS)]
_adv.EnableTraceEx2.restype = wintypes.ULONG

ENABLE, CAPTURE_STATE = 1, 2  # EVENT_CONTROL_CODE_*
CONTROL_QUERY, CONTROL_STOP = 0, 1
FILE_MODE_SEQUENTIAL = 0x1
COMPRESSED_MODE = 0x04000000  # EVENT_TRACE_COMPRESSED_MODE (Windows 8+): ETW comprime cada búfer al escribirlo
WNODE_FLAG_TRACED_GUID = 0x00020000
CLOCK_QPC = 1
EVENT_FILTER_TYPE_EVENT_ID = 0x80000200
IGNORE_KEYWORD_0 = 0x10
ERROR_ALREADY_EXISTS = 183

# (nombre, GUID, nivel, MatchAny, MatchAll, IDs de evento (None = sin filtro), capture_state (IDs, any, all, nivel))
# Valores de PresentMon 2.6.1 con trackDisplay, trackGPU y trackInput (sus opciones por defecto) en Windows 11.
# En Windows 10 PresentMon quita algunos bits de keyword de ciertos eventos: aquí MatchAny es la unión (un poco más
# amplia) y MatchAll es la misma, así que el .etl lleva al menos lo mismo; el filtro por ID evita lo demás.
PROVIDERS = [
    ("Microsoft-Windows-Kernel-Process", "22FB2CD6-0E7B-422B-A0C7-2FAD1FD0E716", 4,
     0x8000000000000010, 0x8000000000000010, [0x1, 0x2, 0xF],
     ([0x1, 0x2, 0xF], 0x8000000000000010, 0x8000000000000010, 4)),  # rundown: procesos ya abiertos (el juego)
    ("Microsoft-Windows-DxgKrnl", "802EC45A-1E99-4B83-9920-87C98277BA9D", 4, 0x0000000008000841, 0,
     [0xab, 0xa6, 0x1f5, 0xa8, 0x10a, 0xfc, 0x17e, 0x111, 0x74, 0x103, 0xb8, 0xac, 0xd7, 0xb2, 0xf4, 0xb4, 0x11,
      0x20, 0x1e, 0x1f, 0x1d, 0x1b, 0x1c, 0x1a8, 0x1a6, 0xb1, 0xaf],
     ([0x20, 0x1d], 0x840, 0x840, 0)),  # rundown: contextos y dispositivos de GPU creados antes de empezar
    ("Microsoft-Windows-DxgKrnl (Win7)", "65cd4c8a-0848-4583-92a0-31c0fbaf00c0", 4, 0, 0, None, None),
    ("Microsoft-Windows-Win32k", "8C416C79-D49B-4F01-A467-E56D3AA8234C", 4, 0x8400000440C01000, 0,
     [0xc9, 0x12d, 0x49, 0x3f, 0xe1], None),
    ("Microsoft-Windows-Dwm-Core", "9E9BBA3C-2E38-40CB-99F4-9E8281425164", 5, 0x8000000000000081, 0,
     [0x40, 0xf, 0xc4, 0x45, 0x46, 0x65], None),
    ("Microsoft-Windows-Dwm-Core (Win7)", "8c9dd1ad-e6e5-4b07-b455-684a9d879900", 5, 0, 0, None, None),
    ("Microsoft-Windows-DXGI", "CA11C036-0102-4A2D-A6AD-F03CFED5D3C9", 0, 0x8000000000000002, 0x8000000000000002,
     [0x2a, 0x2b, 0x37, 0x38], None),
    ("Microsoft-Windows-D3D9", "783ACA0A-790E-4D7F-8451-AA850511C6B9", 0, 0x8000000000000002, 0x8000000000000002,
     [0x1, 0x2], None),
    ("NvidiaDisplayDriver_Events", "AE4F8626-8265-40D1-A70B-11B64240E8E9", 4, 0x1000000000000000,
     0x1000000000000000, [0x1], None),
]


def _props(etl: Path | None = None) -> tuple[ctypes.Array, EVENT_TRACE_PROPERTIES]:
    name_bytes, file_bytes = 2 * (len(SESSION) + 1), 2 * 1024
    size = ctypes.sizeof(EVENT_TRACE_PROPERTIES)
    buf = ctypes.create_string_buffer(size + name_bytes + file_bytes)
    p = EVENT_TRACE_PROPERTIES.from_buffer(buf)
    p.Wnode.BufferSize = len(buf)
    p.LoggerNameOffset, p.LogFileNameOffset = size, size + name_bytes
    if etl is not None:
        path = str(etl)
        if len(path) >= 1023:
            raise OSError("ruta del .etl demasiado larga")
        ctypes.memmove(ctypes.addressof(buf) + size + name_bytes, ctypes.create_unicode_buffer(path), 2 * (len(path) + 1))
    return buf, p


def _event_filter(ids: list[int]) -> tuple[ctypes.Array, EVENT_FILTER_DESCRIPTOR]:
    raw = ctypes.create_string_buffer(4 + 2 * len(ids))  # EVENT_FILTER_EVENT_ID: FilterIn, Reserved, Count, Events[]
    raw[0] = 1
    ctypes.c_ushort.from_buffer(raw, 2).value = len(ids)
    for i, e in enumerate(ids):
        ctypes.c_ushort.from_buffer(raw, 4 + 2 * i).value = e
    return raw, EVENT_FILTER_DESCRIPTOR(ctypes.addressof(raw), len(raw), EVENT_FILTER_TYPE_EVENT_ID)


def _enable(handle: int, session_guid: GUID, guid: str, code: int, level: int, any_kw: int, all_kw: int,
            ids: list[int] | None) -> int:
    g = GUID.of(guid)
    if ids is None:
        return _adv.EnableTraceEx2(handle, ctypes.byref(g), code, level, any_kw, all_kw, 0, None)
    raw, desc = _event_filter(ids)
    params = ENABLE_TRACE_PARAMETERS(2, IGNORE_KEYWORD_0, 0, session_guid, ctypes.pointer(desc), 1)
    rc = _adv.EnableTraceEx2(handle, ctypes.byref(g), code, level, any_kw, all_kw, 0, ctypes.byref(params))
    del raw
    return rc


def stop_session(name: str = SESSION) -> dict | None:
    """Para la sesión (también la que dejó un motor muerto). Devuelve sus contadores, o None si no existía."""
    size = ctypes.sizeof(EVENT_TRACE_PROPERTIES)
    buf = ctypes.create_string_buffer(size + 2 * (len(name) + 1) + 2048)
    p = EVENT_TRACE_PROPERTIES.from_buffer(buf)
    p.Wnode.BufferSize = len(buf)
    p.LoggerNameOffset = size
    if _adv.ControlTraceW(0, name, ctypes.addressof(buf), CONTROL_STOP) != 0:
        return None
    return {"events_lost": p.EventsLost, "buffers_written": p.BuffersWritten, "log_buffers_lost": p.LogBuffersLost}


PRESENTMON_SESSION = "zdge"  # la sesión en vivo de PresentMon (--session_name zdge)


def stop_orphans() -> dict | None:
    """Para la sesión en vivo de PresentMon si sigue abierta sin nadie que la lea. Pasa cuando PresentMon muere a la
    fuerza (terminate al acabar la partida, motor cerrado): la sesión ETW sobrevive al proceso, con los mismos
    proveedores activados y los búferes llenos, y desde ahí TODAS las capturas de frames pierden sus eventos (medido:
    157 millones perdidos; tras pararla, 0). Devuelve sus contadores, o None si no existía."""
    return stop_session(PRESENTMON_SESSION)


class Capture:
    """start(etl) graba; stop() para y devuelve los contadores (eventos perdidos incluidos). Un .etl con eventos
    perdidos no puede demostrar que no hubo tirones: el informe lo dice."""

    def __init__(self, etl: Path):
        self.etl, self.handle, self.failed, self.compressed = etl, None, [], False

    def start(self) -> bool:
        stop_orphans()  # una sesión de PresentMon huérfana hace perder todos los eventos de esta
        self.etl.parent.mkdir(parents=True, exist_ok=True)
        self.etl.unlink(missing_ok=True)
        guid = GUID.of(str(uuid.uuid4()))
        h = ctypes.c_uint64()
        # Medido (30 s de Deadlock a 137 FPS): sin comprimir, ~6,3 GB por hora, casi todo paquetes de GPU de DxgKrnl
        # que PresentMon necesita (MsGPUBusy, modo de presentación, latencia). Ese .etl se comprime ~8 veces.
        for mode in (FILE_MODE_SEQUENTIAL | COMPRESSED_MODE, FILE_MODE_SEQUENTIAL):
            buf, p = _props(self.etl)
            p.Wnode.Guid, p.Wnode.ClientContext, p.Wnode.Flags = guid, CLOCK_QPC, WNODE_FLAG_TRACED_GUID
            p.BufferSize, p.MinimumBuffers, p.MaximumBuffers = 64, 16, 128  # KB; sin consumidor en vivo bastan pocos
            p.MaximumFileSize, p.LogFileMode, p.FlushTimer = MAX_MB, mode, 1
            rc = _adv.StartTraceW(ctypes.byref(h), SESSION, ctypes.addressof(buf))
            if rc == ERROR_ALREADY_EXISTS:  # la dejó un motor que murió: es nuestra, se para y se empieza otra
                stop_session()
                rc = _adv.StartTraceW(ctypes.byref(h), SESSION, ctypes.addressof(buf))
            if rc == 0:
                self.compressed = bool(mode & COMPRESSED_MODE)
                break
        if rc != 0:
            return False
        self.handle = h.value
        for name, g, level, any_kw, all_kw, ids, state in PROVIDERS:
            if _enable(self.handle, guid, g, ENABLE, level, any_kw, all_kw, ids) != 0:
                self.failed.append(name)  # un proveedor que no existe en este Windows (o el de NVIDIA sin NVIDIA)
                continue
            if state:
                _enable(self.handle, guid, g, CAPTURE_STATE, state[3], state[1], state[2], state[0])
        if "Microsoft-Windows-DxgKrnl" in self.failed or "Microsoft-Windows-DXGI" in self.failed:
            self.stop()
            return False
        return True

    def stop(self) -> dict | None:
        if self.handle is None:
            return None
        self.handle = None
        return stop_session()


def analyze(presentmon: str, etl: Path, pid: int, csv: Path, timeout: float = 900) -> bool:
    """PresentMon sin conexión sobre el .etl, solo el proceso del juego, a prioridad mínima y sin ventana."""
    csv.unlink(missing_ok=True)
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        r = subprocess.run([presentmon, "--etl_file", str(etl), "--process_id", str(pid), "--output_file", str(csv),
                            "--qpc_time_ms", "--no_console_stats"], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=timeout,
                           creationflags=subprocess.CREATE_NO_WINDOW | subprocess.IDLE_PRIORITY_CLASS)
        return r.returncode == 0 and csv.exists() and csv.stat().st_size > 0
    return False


def recover(journal: Path) -> None:
    """Tras un cierre forzado: para la sesión si sigue grabando y borra el .etl a medias (no se analiza: el juego que
    lo generó ya no está y el archivo puede ser enorme)."""
    import paths
    try:
        rec = paths.read_state(journal)
    except (paths.Untrusted, OSError, ValueError):
        # un diario que no escribió el motor elevado no decide qué archivo se borra. La sesión sí se para: tiene el
        # nombre fijo de ZDGE y, huérfana (p. ej. la de un motor anterior al actualizar), seguiría grabando un .etl
        # cada vez más grande mientras juegas
        stop_session()
        return
    if rec is None:
        return
    stop_session()
    with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
        etl = Path(rec["etl"])
        if etl.suffix.lower() == ".etl" and etl.parent.resolve() == (journal.parent / "reports").resolve():
            etl.unlink(missing_ok=True)  # solo una grabación de ZDGE en data/reports, nunca otra ruta
    paths.drop_state(journal)
