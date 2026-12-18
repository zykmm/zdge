"""APIs nativas de Windows vía ctypes: privilegios, purga de la Standby List y topología P/E-core."""
import contextlib
import ctypes
import os
import struct
from ctypes import wintypes

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_adv = ctypes.WinDLL("advapi32", use_last_error=True)
_nt = ctypes.WinDLL("ntdll")


class _LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class _TOKEN_PRIVILEGES(ctypes.Structure):  # con un único LUID_AND_ATTRIBUTES
    _fields_ = [("PrivilegeCount", wintypes.DWORD), ("Luid", _LUID), ("Attributes", wintypes.DWORD)]


_k32.GetCurrentProcess.restype = wintypes.HANDLE
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_k32.LocalFree.argtypes, _k32.LocalFree.restype = [ctypes.c_void_p], ctypes.c_void_p
_k32.GetSystemCpuSetInformation.argtypes = [
    ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG), wintypes.HANDLE, wintypes.ULONG]
_adv.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
_adv.LookupPrivilegeValueW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.POINTER(_LUID)]
_adv.AdjustTokenPrivileges.argtypes = [
    wintypes.HANDLE, wintypes.BOOL, ctypes.POINTER(_TOKEN_PRIVILEGES), wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p]
_nt.NtSetSystemInformation.argtypes = [ctypes.c_int, ctypes.c_void_p, wintypes.ULONG]
_nt.NtSetSystemInformation.restype = ctypes.c_long  # NTSTATUS


class _PPT(ctypes.Structure):  # PROCESS_POWER_THROTTLING_STATE
    _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG), ("StateMask", wintypes.ULONG)]


_k32.OpenProcess.restype = wintypes.HANDLE
_k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_k32.SetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
_k32.GetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
_nt.NtQueryTimerResolution.argtypes = [ctypes.POINTER(wintypes.ULONG)] * 3
_ProcessMemoryPriority, _ProcessPowerThrottling = 0, 4
MEMORY_PRIORITY_VERY_LOW, MEMORY_PRIORITY_NORMAL = 1, 5


def _proc_info(pid: int, cls: int, struct, setter: bool) -> bool:
    h = _k32.OpenProcess(0x1200 if setter else 0x1000, False, pid)  # SET_INFORMATION|QUERY_LIMITED / QUERY_LIMITED
    if not h:
        return False
    try:
        fn = _k32.SetProcessInformation if setter else _k32.GetProcessInformation
        return bool(fn(h, cls, ctypes.byref(struct), ctypes.sizeof(struct)))
    finally:
        _k32.CloseHandle(h)


def set_eco_qos(pid: int, on: bool) -> bool:
    """EcoQoS: el scheduler lo manda a E-cores a la frecuencia más eficiente. off = devolver la decisión al sistema."""
    return _proc_info(pid, _ProcessPowerThrottling, _PPT(1, 0x1 if on else 0, 0x1 if on else 0), True)


def get_power_throttling(pid: int) -> list[int] | None:
    """Exact control/state masks; unavailable on some Windows builds."""
    state = _PPT(1, 0, 0)
    if not _proc_info(pid, _ProcessPowerThrottling, state, False):
        return None
    return [state.ControlMask, state.StateMask]


def set_power_throttling(pid: int, state: list[int]) -> bool:
    return _proc_info(pid, _ProcessPowerThrottling, _PPT(1, *state), True)


def get_memory_priority(pid: int) -> int | None:
    v = wintypes.ULONG()
    return v.value if _proc_info(pid, _ProcessMemoryPriority, v, False) else None


def set_memory_priority(pid: int, prio: int) -> bool:
    """Sus páginas van a las listas Standby de menor prioridad: se reciclan antes que las del juego."""
    return _proc_info(pid, _ProcessMemoryPriority, wintypes.ULONG(prio), True)


def timer_resolution_ms() -> tuple[float, float, float]:
    """(peor, mejor, actual) en ms — la resolución global real del reloj del kernel."""
    a, b, c = wintypes.ULONG(), wintypes.ULONG(), wintypes.ULONG()
    _nt.NtQueryTimerResolution(ctypes.byref(a), ctypes.byref(b), ctypes.byref(c))
    return a.value / 1e4, b.value / 1e4, c.value / 1e4


_nt.NtSetTimerResolution.argtypes = [wintypes.ULONG, wintypes.BOOLEAN, ctypes.POINTER(wintypes.ULONG)]
_k32.Sleep.argtypes = [wintypes.DWORD]


_timer_prev_throttling: list[int] | None = None


def set_timer_resolution(ms: float | None) -> float:
    """Pide al kernel esta resolución del reloj para este proceso (None = retirar la petición). Devuelve la real, en
    ms. En Windows 11 solo afecta a este proceso salvo con GlobalTimerResolutionRequests=1 (timer_global()).
    Windows 11 ignora la petición de un proceso en EcoQoS o sin ventana visible (el motor, que se pone EcoQoS a sí
    mismo): mientras dure la petición se apagan las dos cosas (0x1 EcoQoS, 0x4 IGNORE_TIMER_RESOLUTION) y al
    retirarla vuelve lo que había."""
    global _timer_prev_throttling
    cur = wintypes.ULONG()
    me = os.getpid()
    if ms is None:
        _nt.NtSetTimerResolution(0, False, ctypes.byref(cur))
        if _timer_prev_throttling is not None:
            with contextlib.suppress(OSError, ValueError, TypeError):
                set_power_throttling(me, _timer_prev_throttling)
            _timer_prev_throttling = None
    else:
        with contextlib.suppress(OSError, ValueError, TypeError):
            prev = get_power_throttling(me) or [0, 0]
            if _timer_prev_throttling is None:
                _timer_prev_throttling = list(prev)
            set_power_throttling(me, [prev[0] | 0x5, prev[1] & ~0x5])
        _nt.NtSetTimerResolution(int(round(ms * 1e4)), True, ctypes.byref(cur))
    return cur.value / 1e4


def sleep_1ms() -> None:
    """Sleep(1) de Win32: el que usan los juegos para esperar al siguiente frame. Su error depende de la resolución del
    reloj (time.sleep de Python usa otro temporizador y no sirve para medirla)."""
    _k32.Sleep(1)


IFEO = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Image File Execution Options"
IFEO_ABOVE_NORMAL = 6  # PerfOptions\CpuPriorityClass: 1 baja, 2 normal, 3 alta, 5 bajo lo normal, 6 sobre lo normal


def ifeo_priority(exe: str, cls: int | None, hive=None) -> bool:
    """Prioridad con la que Windows arranca este .exe (PerfOptions). La pone el propio Windows al crear el proceso:
    nadie abre el juego, así que vale también con antitrampas. cls=None la quita. Requiere Administrador."""
    import winreg
    hive = hive or winreg.HKEY_LOCAL_MACHINE
    key = rf"{IFEO}\{exe}\PerfOptions"
    try:
        if cls is None:
            with winreg.OpenKey(hive, key, 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, "CpuPriorityClass")
            with contextlib.suppress(OSError):
                winreg.DeleteKey(hive, key)  # solo si quedó vacía
            return True
        with winreg.CreateKeyEx(hive, key, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "CpuPriorityClass", 0, winreg.REG_DWORD, cls)
        return True
    except OSError:
        return False


def ifeo_get(exe: str, hive=None) -> int | None:
    import winreg
    hive = hive or winreg.HKEY_LOCAL_MACHINE
    try:
        with winreg.OpenKey(hive, rf"{IFEO}\{exe}\PerfOptions") as k:
            return winreg.QueryValueEx(k, "CpuPriorityClass")[0]
    except OSError:
        return None


TIMER_KEY = r"SYSTEM\CurrentControlSet\Control\Session Manager\kernel"


def timer_global() -> bool | None:
    """GlobalTimerResolutionRequests: en Windows 11 hace que la resolución que pide un proceso valga para todos (como
    en Windows 10). None si no está puesto."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, TIMER_KEY) as k:
            return bool(winreg.QueryValueEx(k, "GlobalTimerResolutionRequests")[0])
    except OSError:
        return None


def set_timer_global(on: bool | None) -> None:
    """Escribe (o borra, con None) GlobalTimerResolutionRequests. Requiere Administrador; vale tras reiniciar."""
    import winreg
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, TIMER_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on is None:
            with contextlib.suppress(OSError):
                winreg.DeleteValue(k, "GlobalTimerResolutionRequests")
        else:
            winreg.SetValueEx(k, "GlobalTimerResolutionRequests", 0, winreg.REG_DWORD, int(on))


class _PDH_VALUE(ctypes.Structure):
    _fields_ = [("CStatus", wintypes.DWORD), ("doubleValue", ctypes.c_double)]


_pdh = ctypes.WinDLL("pdh")
_pdh.PdhOpenQueryW.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
_pdh.PdhAddEnglishCounterW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
_pdh.PdhCollectQueryData.argtypes = [ctypes.c_void_p]
_pdh.PdhGetFormattedCounterValue.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(_PDH_VALUE)]


class PerfCounters:
    """Contadores PDH por su nombre en inglés: funcionan igual en un Windows en español."""

    def __init__(self, *paths: str):
        self.q, self.c = ctypes.c_void_p(), {}
        if _pdh.PdhOpenQueryW(None, None, ctypes.byref(self.q)):
            raise OSError("PdhOpenQuery falló")
        for p in paths:
            h = ctypes.c_void_p()
            if _pdh.PdhAddEnglishCounterW(self.q, p, None, ctypes.byref(h)) == 0:
                self.c[p] = h
        _pdh.PdhCollectQueryData(self.q)  # los contadores de tasa necesitan una primera muestra

    def read(self) -> dict[str, float]:
        _pdh.PdhCollectQueryData(self.q)
        out = {}
        for p, h in self.c.items():
            v = _PDH_VALUE()
            if _pdh.PdhGetFormattedCounterValue(h, 0x200, None, ctypes.byref(v)) == 0:  # PDH_FMT_DOUBLE
                out[p] = v.doubleValue
        return out

    def close(self) -> None:
        """El motor vive semanas y abre una consulta por partida: sin cerrarla, handles y memoria crecían cada vez."""
        if self.q:
            _pdh.PdhCloseQuery(self.q)
            self.q, self.c = ctypes.c_void_p(), {}

    def __del__(self):
        with contextlib.suppress(Exception):
            self.close()


_u32 = ctypes.WinDLL("user32")
_u32.GetForegroundWindow.restype = wintypes.HWND
_u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]


def foreground_pid() -> int:
    """PID de la ventana en primer plano (0 si no hay). No abre ningún handle al proceso."""
    pid = wintypes.DWORD()
    hwnd = _u32.GetForegroundWindow()
    if hwnd:
        _u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


_WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
_u32.EnumWindows.argtypes = [_WNDENUMPROC, wintypes.LPARAM]
_u32.IsWindowVisible.argtypes = [wintypes.HWND]


def window_pids() -> set[int]:
    """Procesos con alguna ventana visible de primer nivel. Sin abrir ningún proceso. Un proceso congelado con ventana
    no contesta a los mensajes y cuelga a quien le escriba (el Explorador, un broadcast de Windows)."""
    out: set[int] = set()

    def each(hwnd, _lp):
        if _u32.IsWindowVisible(hwnd):
            pid = wintypes.DWORD()
            _u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            out.add(pid.value)
        return True

    _u32.EnumWindows(_WNDENUMPROC(each), 0)
    return out


class _DEVMODEW(ctypes.Structure):
    _fields_ = [("dmDeviceName", wintypes.WCHAR * 32), ("dmSpecVersion", wintypes.WORD),
                ("dmDriverVersion", wintypes.WORD), ("dmSize", wintypes.WORD), ("dmDriverExtra", wintypes.WORD),
                ("dmFields", wintypes.DWORD), ("dmUnion", ctypes.c_byte * 16), ("dmColor", ctypes.c_short),
                ("dmDuplex", ctypes.c_short), ("dmYResolution", ctypes.c_short), ("dmTTOption", ctypes.c_short),
                ("dmCollate", ctypes.c_short), ("dmFormName", wintypes.WCHAR * 32), ("dmLogPixels", wintypes.WORD),
                ("dmBitsPerPel", wintypes.DWORD), ("dmPelsWidth", wintypes.DWORD), ("dmPelsHeight", wintypes.DWORD),
                ("dmDisplayFlags", wintypes.DWORD), ("dmDisplayFrequency", wintypes.DWORD),
                ("dmRest", wintypes.DWORD * 8)]


_u32.EnumDisplaySettingsW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(_DEVMODEW)]


def refresh_rate() -> int | None:
    """Hz de la pantalla principal (None si Windows no lo sabe: 0 o 1 = 'por defecto del hardware')."""
    dm = _DEVMODEW()
    dm.dmSize = ctypes.sizeof(_DEVMODEW)
    if not _u32.EnumDisplaySettingsW(None, 0xFFFFFFFF, ctypes.byref(dm)):  # ENUM_CURRENT_SETTINGS
        return None
    return dm.dmDisplayFrequency if dm.dmDisplayFrequency > 1 else None


def is_admin() -> bool:
    return bool(ctypes.windll.shell32.IsUserAnAdmin())


def enable_privilege(name: str) -> bool:
    token = wintypes.HANDLE()
    if not _adv.OpenProcessToken(_k32.GetCurrentProcess(), 0x20 | 0x8, ctypes.byref(token)):  # ADJUST_PRIVILEGES|QUERY
        return False
    try:
        tp = _TOKEN_PRIVILEGES(1, _LUID(), 0x2)  # SE_PRIVILEGE_ENABLED
        if not _adv.LookupPrivilegeValueW(None, name, ctypes.byref(tp.Luid)):
            return False
        ok = _adv.AdjustTokenPrivileges(token, False, ctypes.byref(tp), 0, None, None)
        return bool(ok) and ctypes.get_last_error() == 0  # 1300 = el token no posee el privilegio (sin admin)
    finally:
        _k32.CloseHandle(token)


_nt.NtQuerySystemInformation.argtypes = [ctypes.c_int, ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG)]
_nt.NtQuerySystemInformation.restype = ctypes.c_long


def _query_system(cls: int) -> bytes:
    n = 1 << 20
    while True:
        buf, ret = ctypes.create_string_buffer(n), wintypes.ULONG()
        st = _nt.NtQuerySystemInformation(cls, buf, n, ctypes.byref(ret))
        if st == -1073741820:  # STATUS_INFO_LENGTH_MISMATCH
            n = max(n * 2, ret.value + 4096)
            continue
        if st:
            raise OSError(f"NtQuerySystemInformation({cls}) = {st & 0xFFFFFFFF:#x}")
        return buf.raw


def kernel_modules() -> list[tuple[int, int, str]]:
    """[(base, tamaño, driver.sys)] de SystemModuleInformation (11). Sin SeDebugPrivilege las bases salen a 0."""
    raw = _query_system(11)
    out = []
    for i in range(struct.unpack_from("<I", raw, 0)[0]):
        o = 8 + i * 296  # RTL_PROCESS_MODULE_INFORMATION: ImageBase@0x10 ImageSize@0x18 OffsetToFileName@0x26 Path@0x28
        base, size = struct.unpack_from("<QI", raw, o + 0x10)
        name = raw[o + 0x28:o + 296].split(b"\0")[0].decode(errors="replace")
        out.append((base, size, name[struct.unpack_from("<H", raw, o + 0x26)[0]:]))
    return out


def process_threads(pid: int) -> dict[int, tuple[int, int, int]]:
    """{tid: (tiempo de CPU en 100 ns, cambios de contexto, dirección de inicio)} vía SystemExtendedProcessInformation
    (57). La dirección de inicio solo es visible con SeDebugPrivilege (si no, 0)."""
    raw, off = _query_system(57), 0
    while True:
        nxt, nthreads = struct.unpack_from("<II", raw, off)
        if struct.unpack_from("<Q", raw, off + 0x50)[0] == pid:  # SYSTEM_PROCESS_INFORMATION.UniqueProcessId
            out, t = {}, off + 0x100
            for _ in range(nthreads):  # SYSTEM_EXTENDED_THREAD_INFORMATION (0x88 bytes)
                kt, ut = struct.unpack_from("<qq", raw, t)
                start, tid = struct.unpack_from("<Q", raw, t + 0x20)[0], struct.unpack_from("<Q", raw, t + 0x30)[0]
                cs, w32 = struct.unpack_from("<I", raw, t + 0x40)[0], struct.unpack_from("<Q", raw, t + 0x60)[0]
                out[tid] = (kt + ut, cs, w32 or start)
                t += 0x88
            return out
        if not nxt:
            return {}
        off += nxt


def kernel_cpu_by_driver(before: dict, after: dict, mods: list[tuple[int, int, str]]) -> dict[str, tuple[float, int]]:
    """{driver: (segundos de CPU, cambios de contexto)} de los hilos de System (pid 4) entre dos process_threads(4).
    Vacío si Windows oculta las direcciones (sin admin/SeDebugPrivilege): mejor nada que atribuirlo todo a ntoskrnl."""
    if not any(a for *_, a in after.values()) or not any(b for b, _, _ in mods):
        return {}
    out: dict[str, list] = {}
    for tid, (cpu, cs, addr) in after.items():
        cpu0, cs0, _ = before.get(tid, (0, 0, 0))
        name = next((n for b, s, n in mods if b <= addr < b + s), "desconocido")
        acc = out.setdefault(name, [0.0, 0])
        acc[0] += max(0, cpu - cpu0) / 1e7
        acc[1] += max(0, cs - cs0)
    return {k: (v[0], v[1]) for k, v in out.items()}


class _MemLists(ctypes.Structure):  # SYSTEM_MEMORY_LIST_INFORMATION
    _fields_ = [("zero", ctypes.c_size_t), ("free", ctypes.c_size_t), ("modified", ctypes.c_size_t),
                ("modified_nowrite", ctypes.c_size_t), ("bad", ctypes.c_size_t), ("standby", ctypes.c_size_t * 8),
                ("repurposed", ctypes.c_size_t * 8), ("modified_pagefile", ctypes.c_size_t)]


def memory_lists() -> tuple[int, int] | None:
    """(MB libres de verdad (listas Free + Zero), MB en Standby). Una llamada al kernel, sin admin: barato cada pocos
    segundos. None si Windows no lo da."""
    info, got = _MemLists(), wintypes.ULONG()
    if _nt.NtQuerySystemInformation(80, ctypes.byref(info), ctypes.sizeof(info), ctypes.byref(got)) != 0:
        return None
    page = 4096
    return (info.zero + info.free) * page // 2**20, sum(info.standby) * page // 2**20


# Vaciar la lista Standby (NtSetSystemInformation) y EmptyWorkingSet se quitaron: obligaban a releer del disco en plena
# partida y no tenían ninguna ganancia medida. memory_lists() se queda: solo lee.


class _SPQ(ctypes.Structure):  # STORAGE_PROPERTY_QUERY
    _fields_ = [("PropertyId", wintypes.DWORD), ("QueryType", wintypes.DWORD), ("Extra", ctypes.c_ubyte * 1)]


class _SEEK(ctypes.Structure):  # DEVICE_SEEK_PENALTY_DESCRIPTOR
    _fields_ = [("Version", wintypes.DWORD), ("Size", wintypes.DWORD), ("IncursSeekPenalty", wintypes.BOOLEAN)]


_k32.CreateFileW.restype = wintypes.HANDLE
_k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                             wintypes.DWORD, wintypes.HANDLE]
_k32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                                 wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]


def system_disk_hdd() -> bool | None:
    """¿Windows está en un disco duro mecánico? (IOCTL_STORAGE_QUERY_PROPERTY, StorageDeviceSeekPenaltyProperty).
    Sin permisos de administrador: abrir el volumen con acceso 0 basta. None si no se sabe."""
    import os
    drive = os.environ.get("SystemDrive", "C:")
    h = _k32.CreateFileW(f"\\\\.\\{drive}", 0, 3, None, 3, 0, None)  # FILE_SHARE_READ|WRITE, OPEN_EXISTING
    if not h or h == wintypes.HANDLE(-1).value:
        return None
    try:
        q, out, n = _SPQ(7, 0), _SEEK(), wintypes.DWORD()
        if not _k32.DeviceIoControl(h, 0x2D1400, ctypes.byref(q), ctypes.sizeof(q), ctypes.byref(out),
                                    ctypes.sizeof(out), ctypes.byref(n), None):
            return None
        return bool(out.IncursSeekPenalty)
    finally:
        _k32.CloseHandle(h)


def hardware() -> dict:
    """Lo que define un PC modesto: RAM, núcleos físicos y si Windows está en un disco duro."""
    import psutil
    return {"ram_gb": round(psutil.virtual_memory().total / 2**30, 1), "cores": psutil.cpu_count(False) or 0,
            "threads": psutil.cpu_count() or 0, "hdd": system_disk_hdd(), "battery": _battery()}


LOW_RAM_GB, LOW_CORES = 8.5, 4  # 8 GB "de verdad" se ven como 7,8-7,9 GB


def low_end_reasons(hw: dict) -> list[str]:
    """Vacía = PC normal. 'ram' (≤ 8 GB), 'cores' (≤ 4 núcleos físicos), 'hdd' (Windows en disco mecánico)."""
    out = []
    if hw.get("ram_gb", 99) <= LOW_RAM_GB:
        out.append("ram")
    if 0 < hw.get("cores", 99) <= LOW_CORES:
        out.append("cores")
    if hw.get("hdd"):
        out.append("hdd")
    return out


class _SPS(ctypes.Structure):  # SYSTEM_POWER_STATUS
    _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte), ("BatteryLifePercent", ctypes.c_ubyte),
                ("SystemStatusFlag", ctypes.c_ubyte), ("BatteryLifeTime", wintypes.DWORD),
                ("BatteryFullLifeTime", wintypes.DWORD)]


def _power_status() -> _SPS | None:
    s = _SPS()
    return s if _k32.GetSystemPowerStatus(ctypes.byref(s)) else None


def _battery() -> bool:
    s = _power_status()
    return bool(s) and s.BatteryFlag not in (128, 255)  # 128 = sin batería, 255 = desconocido


def on_ac_power() -> bool:
    s = _power_status()
    return not s or s.ACLineStatus != 0  # 0 = con batería; 1 = enchufado; 255 = no se sabe (sobremesa)


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8)]

    @classmethod
    def parse(cls, s: str) -> "_GUID":
        import uuid
        u = uuid.UUID(s)
        g = cls(u.time_low, u.time_mid, u.time_hi_version)
        g.Data4[:] = list(u.bytes[8:])
        return g

    def __str__(self) -> str:
        import uuid
        return str(uuid.UUID(bytes_le=bytes(self)))


# el control "Modo de energía" de Configuración (Windows 10 1709+) sobre el plan Equilibrado
BEST_PERFORMANCE = "ded574b5-45a0-4f42-8737-46345c09c238"
try:
    _pp = ctypes.WinDLL("powrprof")
    _pp.PowerGetActualOverlayScheme.argtypes = [ctypes.POINTER(_GUID)]
    _pp.PowerSetActiveOverlayScheme.argtypes = [ctypes.POINTER(_GUID)]
    _pp.PowerGetActiveScheme.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.POINTER(_GUID))]
    _pp.PowerSetActiveScheme.argtypes = [ctypes.c_void_p, ctypes.POINTER(_GUID)]
    _pp.PowerReadACValueIndex.argtypes = [ctypes.c_void_p, *[ctypes.POINTER(_GUID)] * 3, ctypes.POINTER(wintypes.DWORD)]
    _pp.PowerWriteACValueIndex.argtypes = [ctypes.c_void_p, *[ctypes.POINTER(_GUID)] * 3, wintypes.DWORD]
except (OSError, AttributeError):
    _pp = None


def power_mode() -> str | None:
    """Modo de energía activo (GUID del overlay). None si este Windows no tiene el control."""
    g = _GUID()
    if not _pp or _pp.PowerGetActualOverlayScheme(ctypes.byref(g)) != 0:
        return None
    return str(g)


def set_power_mode(guid: str) -> bool:
    """Mismo efecto que mover "Modo de energía" en Configuración: no cambia el plan ni deja nada que reparar."""
    if not _pp:
        return False
    g = _GUID.parse(guid)
    return _pp.PowerSetActiveOverlayScheme(ctypes.byref(g)) == 0


_SUB_PROCESSOR = "54533251-82be-4824-96c1-47b60b740d00"
_IDLE_DISABLE = "5d76a2ca-e8c0-402f-a133-2158492d58ad"  # 1 = los núcleos no duermen (sin estados C)


def active_plan() -> str | None:
    """GUID del plan de energía activo."""
    ptr = ctypes.POINTER(_GUID)()
    if not _pp or _pp.PowerGetActiveScheme(None, ctypes.byref(ptr)) != 0:
        return None
    try:
        return str(ptr.contents)
    finally:
        _k32.LocalFree(ctypes.cast(ptr, ctypes.c_void_p))


def idle_disabled(plan: str) -> int | None:
    """«Deshabilitar inactividad del procesador» (enchufado) de ese plan: 0 = lo normal. None si el plan no existe."""
    v = wintypes.DWORD()
    if not _pp or _pp.PowerReadACValueIndex(None, ctypes.byref(_GUID.parse(plan)), ctypes.byref(_GUID.parse(_SUB_PROCESSOR)),
                                            ctypes.byref(_GUID.parse(_IDLE_DISABLE)), ctypes.byref(v)) != 0:
        return None
    return v.value


def set_idle_disabled(plan: str, value: int) -> bool:
    """Lo escribe en el plan y, si es el activo, hace que Windows lo aplique ya."""
    if not _pp or _pp.PowerWriteACValueIndex(None, ctypes.byref(_GUID.parse(plan)), ctypes.byref(_GUID.parse(_SUB_PROCESSOR)),
                                             ctypes.byref(_GUID.parse(_IDLE_DISABLE)), int(value)) != 0:
        return False
    return active_plan() != plan or _pp.PowerSetActiveScheme(None, ctypes.byref(_GUID.parse(plan))) == 0


_u32_spi = ctypes.WinDLL("user32", use_last_error=True)
_u32_spi.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT]
# (SPI_GET, SPI_SET, nº de DWORD de la estructura, bit "atajo activo", bit "función encendida")
_ACCESS_KEYS = {"sticky": (0x3A, 0x3B, 2, 0x4, 0x1),   # STICKYKEYS: Mayús 5 veces
                "filter": (0x32, 0x33, 6, 0x4, 0x1),   # FILTERKEYS: Mayús derecha 8 s
                "toggle": (0x34, 0x35, 2, 0x4, 0x1)}   # TOGGLEKEYS: Bloq Num 5 s


def access_hotkeys_off() -> list[str]:
    """Apaga los atajos de Teclas especiales (pulsar Mayús 5 veces abre un aviso que saca al escritorio en plena
    partida; Razer Cortex hace lo mismo). Solo el atajo y solo si la función no está en uso: quien usa Teclas
    especiales las conserva. Sin guardar en el perfil (fWinIni=0): al reiniciar Windows vuelve solo a lo de antes,
    aunque ZDGE se cierre a la fuerza. Devuelve lo que cambió, para restore_access_hotkeys()."""
    changed = []
    for key, (get, put, n, hot, on) in _ACCESS_KEYS.items():
        buf = (wintypes.DWORD * n)(n * 4)
        if not _u32_spi.SystemParametersInfoW(get, n * 4, buf, 0):
            continue
        if buf[1] & hot and not buf[1] & on:
            buf[1] &= ~hot
            if _u32_spi.SystemParametersInfoW(put, n * 4, buf, 0):
                changed.append(key)
    return changed


def restore_access_hotkeys(changed: list[str]) -> None:
    for key in changed:
        get, put, n, hot, _ = _ACCESS_KEYS[key]
        buf = (wintypes.DWORD * n)(n * 4)
        if _u32_spi.SystemParametersInfoW(get, n * 4, buf, 0):
            buf[1] |= hot
            _u32_spi.SystemParametersInfoW(put, n * 4, buf, 0)


def set_high_qos(pid: int) -> bool:
    """Le dice a Windows que nunca frene este proceso por ahorro de energía (EcoQoS apagado de forma explícita, no
    "que decida el sistema"): en un portátil, Windows rebaja los procesos que cree de fondo aunque sean el juego."""
    return _proc_info(pid, _ProcessPowerThrottling, _PPT(1, 0x1, 0), True)


_GPU_CLASS = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
_VIRTUAL_GPU = ("microsoft basic", "remote", "virtual", "parsec", "idd", "citrix", "vmware", "hyper-v", "spacedesk",
                "displaylink", "mirage", "meta", "oculus")


def gpus() -> list[str]:
    """Tarjetas gráficas reales instaladas (sin las virtuales de escritorio remoto, Parsec, VR...)."""
    import winreg
    out = []
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _GPU_CLASS)
    except OSError:
        return out
    with root:
        for i in range(winreg.QueryInfoKey(root)[0]):
            sub = winreg.EnumKey(root, i)
            if not sub.isdigit():
                continue
            try:
                with winreg.OpenKey(root, sub) as k:
                    name = str(winreg.QueryValueEx(k, "DriverDesc")[0])
            except OSError:
                continue
            if name and not any(v in name.lower() for v in _VIRTUAL_GPU) and name not in out:
                out.append(name)
    return out


_GPU_PREFS = r"Software\Microsoft\DirectX\UserGpuPreferences"


def unprefer_gpu(exe: str) -> None:
    """Deshace prefer_fast_gpu (desinstalación): solo si el valor sigue siendo el que puso ZDGE."""
    import winreg
    with contextlib.suppress(OSError):
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _GPU_PREFS, 0, winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as k:
            if winreg.QueryValueEx(k, exe)[0] == "GpuPreference=2;":
                winreg.DeleteValue(k, exe)


def prefer_fast_gpu(exe: str) -> bool:
    """Configuración › Pantalla › Gráficos › "Alto rendimiento" para este juego: en portátiles con dos GPU evita que
    corra en la integrada. Solo si nadie eligió antes (lo que el usuario haya puesto, manda). Vale desde la próxima
    vez que abras el juego. True si se escribió."""
    import winreg
    if not exe:
        return False
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _GPU_PREFS) as k:
            try:
                winreg.QueryValueEx(k, exe)
                return False
            except FileNotFoundError:
                winreg.SetValueEx(k, exe, 0, winreg.REG_SZ, "GpuPreference=2;")
                return True
    except OSError:
        return False


def _reg_dword(hive, path: str, name: str) -> int | None:
    import winreg
    try:
        with winreg.OpenKey(hive, path) as k:
            return int(winreg.QueryValueEx(k, name)[0])
    except (OSError, ValueError, TypeError):
        return None


def windows_gaming_checks() -> dict:
    """Ajustes de Windows que cuestan FPS en PCs justos: grabación en segundo plano de la Xbox Game Bar, el Modo de
    juego de Windows apagado y el archivo de paginación desactivado (con poca RAM, el juego se cierra sin avisar)."""
    import winreg
    import psutil
    hc = winreg.HKEY_CURRENT_USER
    dvr = _reg_dword(hc, r"System\GameConfigStore", "GameDVR_Enabled")
    bg = _reg_dword(hc, r"Software\Microsoft\Windows\CurrentVersion\GameDVR", "HistoricalCaptureEnabled")
    gm = _reg_dword(hc, r"Software\Microsoft\GameBar", "AutoGameModeEnabled")
    return {"background_recording": bool(bg) and dvr != 0, "windows_game_mode": gm != 0,
            "pagefile_mb": psutil.swap_memory().total // 2**20}


def cpu_efficiency_classes() -> dict[int, int]:
    """{cpu_lógica: EfficiencyClass} del grupo 0. En Alder Lake: P-core=1, E-core=0."""
    return {lp: eff for lp, (eff, _) in cpu_topology().items()}


def cpu_topology() -> dict[int, tuple[int, int]]:
    """{cpu_lógica: (EfficiencyClass, CoreIndex)}: CoreIndex agrupa los hermanos SMT del mismo núcleo físico."""
    size = wintypes.ULONG()
    _k32.GetSystemCpuSetInformation(None, 0, ctypes.byref(size), None, 0)
    buf = ctypes.create_string_buffer(size.value)
    if not _k32.GetSystemCpuSetInformation(buf, size, ctypes.byref(size), None, 0):
        raise ctypes.WinError(ctypes.get_last_error())
    raw, off, out = buf.raw, 0, {}
    # SYSTEM_CPU_SET_INFORMATION: Size@0 Type@4 Group@12 LogicalProcessorIndex@14 CoreIndex@15 EfficiencyClass@18
    while off < size.value:
        rec = int.from_bytes(raw[off:off + 4], "little")
        if rec == 0:
            break
        if int.from_bytes(raw[off + 4:off + 8], "little") == 0 and int.from_bytes(raw[off + 12:off + 14], "little") == 0:
            out[raw[off + 14]] = (raw[off + 18], raw[off + 15])
        off += rec
    return out


# --- CPU Sets: como la afinidad pero "blanda": los hilos que fijan su propia afinidad/CPU Sets la conservan, y
# Windows no rompe a las apps que leen su máscara. Lo que usan ThreadPilot y Game Optimizer.
_k32.GetProcessDefaultCpuSets.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.ULONG), wintypes.ULONG,
                                          ctypes.POINTER(wintypes.ULONG)]
_k32.SetProcessDefaultCpuSets.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.ULONG), wintypes.ULONG]


def cpu_set_ids() -> dict[int, int]:
    """{cpu_lógica: Id de CPU Set} del grupo 0 (SYSTEM_CPU_SET_INFORMATION.Id @8)."""
    size = wintypes.ULONG()
    _k32.GetSystemCpuSetInformation(None, 0, ctypes.byref(size), None, 0)
    buf = ctypes.create_string_buffer(size.value)
    if not _k32.GetSystemCpuSetInformation(buf, size, ctypes.byref(size), None, 0):
        raise ctypes.WinError(ctypes.get_last_error())
    raw, off, out = buf.raw, 0, {}
    while off < size.value:
        rec = struct.unpack_from("<I", raw, off)[0]
        if rec == 0:
            break
        if struct.unpack_from("<I", raw, off + 4)[0] == 0 and struct.unpack_from("<H", raw, off + 12)[0] == 0:
            out[raw[off + 14]] = struct.unpack_from("<I", raw, off + 8)[0]
        off += rec
    return out


def get_cpu_sets(pid: int) -> list[int] | None:
    """Ids de los CPU Sets por defecto del proceso ([] = ninguno, el caso normal); None si no se puede leer."""
    h = _k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        arr, need = (wintypes.ULONG * 64)(), wintypes.ULONG()
        if not _k32.GetProcessDefaultCpuSets(h, arr, 64, ctypes.byref(need)):
            return None
        return list(arr[:need.value])
    finally:
        _k32.CloseHandle(h)


def set_cpu_sets(pid: int, ids: list[int]) -> bool:
    """[] borra los CPU Sets del proceso (vuelve a todas las CPUs)."""
    h = _k32.OpenProcess(0x2000, False, pid)  # PROCESS_SET_LIMITED_INFORMATION
    if not h:
        return False
    try:
        # Siempre puntero válido: con Count=0 Windows ignora los datos, pero algunos builds
        # rechazan un puntero nulo al limpiar.
        n = len(ids)
        arr = (wintypes.ULONG * max(1, n))(*(ids if n else (0,)))
        if not _k32.SetProcessDefaultCpuSets(h, arr, n):
            return False
        if n == 0:
            # Verificar: si el build no limpió, forzar afinidad completa como respaldo.
            probe = get_cpu_sets(pid)
            return probe == [] or probe is None
        return True
    finally:
        _k32.CloseHandle(h)


# --- Muestreo barato de CPU por proceso: UNA llamada (SystemProcessInformation) en vez de abrir 300 procesos.
class ProcSampler:
    """read() -> {(pid, create_time): (nombre, cpu en 100 ns)}. Reutiliza el búfer; el nombre se decodifica una vez."""

    def __init__(self):
        self.n, self.buf, self.names = 1 << 20, None, {}
        self.buf = ctypes.create_string_buffer(self.n)

    def read(self) -> dict[tuple[int, int], tuple[str, int]]:
        ret = wintypes.ULONG()
        while True:
            st = _nt.NtQuerySystemInformation(5, self.buf, self.n, ctypes.byref(ret))
            if st == -1073741820:
                self.n = max(self.n * 2, ret.value + 65536)
                self.buf = ctypes.create_string_buffer(self.n)
                continue
            if st:
                raise OSError(f"NtQuerySystemInformation(5) = {st & 0xFFFFFFFF:#x}")
            break
        raw, base, off, out, seen = self.buf.raw, ctypes.addressof(self.buf), 0, {}, set()
        while True:
            nxt = struct.unpack_from("<I", raw, off)[0]
            ct, ut, kt = struct.unpack_from("<qqq", raw, off + 0x20)
            pid = struct.unpack_from("<Q", raw, off + 0x50)[0]
            key = (pid, ct)
            seen.add(key)
            name = self.names.get(key)
            if name is None:
                ln, ptr = struct.unpack_from("<H", raw, off + 0x38)[0], struct.unpack_from("<Q", raw, off + 0x40)[0]
                name = raw[ptr - base:ptr - base + ln].decode("utf-16-le", "replace") if ptr and ln else (
                    "Idle" if pid == 0 else "System")
                self.names[key] = name
            out[key] = (name, ut + kt)
            if not nxt:
                break
            off += nxt
        if len(self.names) > 4 * len(seen):
            self.names = {k: v for k, v in self.names.items() if k in seen}
        return out


# --- Procesos SIN abrir handles. psutil.Process(pid), process_iter(), pid_exists(), create_time() y cpu_times()
# llaman a OpenProcess sobre cada proceso (también el juego y su antitrampas). Esto lee lo mismo del kernel con
# NtQuerySystemInformation, que no abre ningún proceso: es lo que ven el Administrador de tareas y los antitrampas
# como "lectura del sistema", no como acceso a su proceso.
_EPOCH_100NS = 116444736000000000  # 1601-01-01 -> 1970-01-01


class Proc(tuple):
    """(pid, ppid, ctime, name, cpu_s, ctx, wset, prio). ctime en segundos Unix, como psutil.create_time(); prio es
    la prioridad base (8 = normal, 10 = por encima de lo normal, 13 = alta)."""
    __slots__ = ()
    pid = property(lambda s: s[0])
    ppid = property(lambda s: s[1])
    ctime = property(lambda s: s[2])
    name = property(lambda s: s[3])
    cpu = property(lambda s: s[4])
    ctx = property(lambda s: s[5])
    wset = property(lambda s: s[6])
    prio = property(lambda s: s[7])


_proc_buf = [1 << 20, None]


def procs(ctx: bool = False) -> dict[int, Proc]:
    """{pid: Proc} de todo el sistema en una sola llamada (SystemProcessInformation), sin tocar ningún proceso.
    ctx: sumar los cambios de contexto de cada hilo (miles de hilos: es lo que más cuesta del recorrido). Solo lo
    piden las dos fotos de CPU de la partida (al empezar y al acabar); en lo demás va a 0."""
    n, buf = _proc_buf
    ret = wintypes.ULONG()
    while True:
        if buf is None or len(buf) < n:
            buf = ctypes.create_string_buffer(n)
        st = _nt.NtQuerySystemInformation(5, buf, n, ctypes.byref(ret))
        if st == -1073741820:  # STATUS_INFO_LENGTH_MISMATCH
            n = max(n * 2, ret.value + 65536)
            continue
        if st:
            raise OSError(f"NtQuerySystemInformation(5) = {st & 0xFFFFFFFF:#x}")
        break
    _proc_buf[:] = [n, buf]
    raw, base, off, out = buf.raw, ctypes.addressof(buf), 0, {}
    while True:
        nxt, nthreads = struct.unpack_from("<II", raw, off)
        ct, ut, kt = struct.unpack_from("<qqq", raw, off + 0x20)
        pid, ppid = struct.unpack_from("<QQ", raw, off + 0x50)
        wset, prio = struct.unpack_from("<Q", raw, off + 0x90)[0], struct.unpack_from("<i", raw, off + 0x48)[0]
        ln, ptr = struct.unpack_from("<H", raw, off + 0x38)[0], struct.unpack_from("<Q", raw, off + 0x40)[0]
        name = raw[ptr - base:ptr - base + ln].decode("utf-16-le", "replace") if ptr and ln else (
            "System Idle Process" if pid == 0 else "System")
        # SYSTEM_THREAD_INFORMATION (0x50 bytes) justo después de los 0x100 del proceso; ContextSwitches @0x40
        cs = sum(struct.unpack_from("<I", raw, off + 0x100 + 0x50 * i + 0x40)[0] for i in range(nthreads)) if ctx else 0
        out[pid] = Proc((pid, ppid, (ct - _EPOCH_100NS) / 1e7 if ct else 0.0, name, (ut + kt) / 1e7, cs, wset, prio))
        if not nxt:
            break
        off += nxt
    return out


class _SPII(ctypes.Structure):  # SYSTEM_PROCESS_ID_INFORMATION
    _fields_ = [("ProcessId", ctypes.c_void_p), ("Length", wintypes.USHORT), ("MaximumLength", wintypes.USHORT),
                ("Buffer", ctypes.c_void_p)]


def image_path(pid: int) -> str:
    """Ruta del .exe (C:\\...) sin abrir el proceso (SystemProcessIdInformation, la que usa el Administrador de
    tareas). "" si no existe o no se puede leer."""
    if pid in (0, 4):
        return ""
    size = 1024
    for _ in range(3):
        name = ctypes.create_unicode_buffer(size // 2)
        info = _SPII(pid, 0, size, ctypes.cast(name, ctypes.c_void_p))
        st = _nt.NtQuerySystemInformation(88, ctypes.byref(info), ctypes.sizeof(info), None)
        if st == -1073741820 and info.MaximumLength > size:
            size = info.MaximumLength
            continue
        if st:
            return ""
        return _dos_path(name.value[:info.Length // 2])
    return ""


_dos_map: dict[str, str] = {}


def _dos_path(nt: str) -> str:
    r"""\Device\HarddiskVolume3\x.exe -> C:\x.exe."""
    if not nt.startswith("\\Device\\"):
        return nt
    if not _dos_map:
        buf = ctypes.create_unicode_buffer(1024)
        for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            if _k32.QueryDosDeviceW(f"{letter}:", buf, 1024):
                _dos_map[buf.value] = f"{letter}:"
    for dev, drive in _dos_map.items():
        if nt.startswith(dev + "\\"):
            return drive + nt[len(dev):]
    return nt


_k32.QueryDosDeviceW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]


class Ref:
    """Un proceso identificado por (pid, hora de creación) que NUNCA se abre: lo que ZDGE guarda del juego.
    Responde a lo mismo que se le pedía a psutil.Process (pid, name, exe, create_time, is_running)."""

    def __init__(self, pid: int, table: dict[int, Proc] | None = None):
        p = (table if table is not None else procs()).get(pid)
        if p is None or not pid:
            raise ProcessLookupError(pid)
        self.pid, self._ctime, self._name, self._exe = pid, p.ctime, p.name, None

    def name(self) -> str:
        return self._name

    def exe(self) -> str:
        if self._exe is None:
            self._exe = image_path(self.pid)
        return self._exe

    def create_time(self) -> float:
        return self._ctime

    def base_priority(self) -> int | None:
        p = procs().get(self.pid)
        return p.prio if p is not None and abs(p.ctime - self._ctime) < 0.01 else None

    def is_running(self, table: dict[int, Proc] | None = None) -> bool:
        p = (table if table is not None else procs()).get(self.pid)
        return p is not None and abs(p.ctime - self._ctime) < 0.01

    def __repr__(self) -> str:
        return f"Ref(pid={self.pid}, name={self._name!r})"


# ---------------------------------------------------------------- ¿hay un juego en pantalla? (detección genérica)
class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD)]


_u32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
_u32.MonitorFromWindow.restype = wintypes.HANDLE
_u32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
_u32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MONITORINFO)]
_u32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Windows.UI.Core.CoreWindow"}


def fullscreen_pid() -> int:
    """PID de la ventana en primer plano si ocupa la pantalla entera (pantalla completa o ventana sin bordes, como
    juegan casi todos). 0 si no. El escritorio y la barra de tareas no cuentan."""
    hwnd = _u32.GetForegroundWindow()
    if not hwnd:
        return 0
    cls = ctypes.create_unicode_buffer(64)
    _u32.GetClassNameW(hwnd, cls, 64)
    if cls.value in _SHELL_CLASSES:
        return 0
    r, mi = wintypes.RECT(), _MONITORINFO()
    mi.cbSize = ctypes.sizeof(_MONITORINFO)
    mon = _u32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
    if not _u32.GetWindowRect(hwnd, ctypes.byref(r)) or not mon or not _u32.GetMonitorInfoW(mon, ctypes.byref(mi)):
        return 0
    m = mi.rcMonitor
    if r.left > m.left or r.top > m.top or r.right < m.right or r.bottom < m.bottom:
        return 0
    return foreground_pid()


_pdh = ctypes.WinDLL("pdh")


class _PDH_VALUE(ctypes.Structure):
    _fields_ = [("CStatus", wintypes.DWORD), ("pad", wintypes.DWORD), ("doubleValue", ctypes.c_double)]


class _PDH_ITEM(ctypes.Structure):
    _fields_ = [("szName", wintypes.LPWSTR), ("FmtValue", _PDH_VALUE)]


_pdh.PdhOpenQueryW.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
_pdh.PdhAddEnglishCounterW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, ctypes.c_void_p,
                                       ctypes.POINTER(ctypes.c_void_p)]
_pdh.PdhCollectQueryData.argtypes = [ctypes.c_void_p]
_pdh.PdhGetFormattedCounterArrayW.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                              ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
_pdh.PdhCloseQuery.argtypes = [ctypes.c_void_p]


class GpuUsage:
    """Uso del motor 3D de la GPU por proceso (el mismo dato que la columna GPU del Administrador de tareas).
    Un juego dibujando ocupa la GPU; un vídeo o una web a pantalla completa, casi nada. Cada read() da la media
    desde la lectura anterior. Sin permisos especiales."""

    def __init__(self):
        self.q, self.c = ctypes.c_void_p(), ctypes.c_void_p()
        self.ok = (_pdh.PdhOpenQueryW(None, None, ctypes.byref(self.q)) == 0 and _pdh.PdhAddEnglishCounterW(
            self.q, r"\GPU Engine(*engtype_3D)\Utilization Percentage", None, ctypes.byref(self.c)) == 0)
        if self.ok:
            _pdh.PdhCollectQueryData(self.q)

    def read(self) -> dict[int, float]:
        """{pid: % de la GPU 3D}."""
        if not self.ok or _pdh.PdhCollectQueryData(self.q) != 0:
            return {}
        size, count = wintypes.DWORD(0), wintypes.DWORD(0)
        _pdh.PdhGetFormattedCounterArrayW(self.c, 0x200, ctypes.byref(size), ctypes.byref(count), None)  # DOUBLE
        if not size.value:
            return {}
        buf = ctypes.create_string_buffer(size.value)
        if _pdh.PdhGetFormattedCounterArrayW(self.c, 0x200 | 0x8000, ctypes.byref(size), ctypes.byref(count), buf):
            return {}  # 0x8000: PDH_FMT_NOCAP100 no hace falta, pero evita recortes raros con varias GPU
        items = ctypes.cast(buf, ctypes.POINTER(_PDH_ITEM))
        out: dict[int, float] = {}
        for i in range(count.value):
            name = items[i].szName or ""
            if name.startswith("pid_") and items[i].FmtValue.CStatus in (0, 1):
                with contextlib.suppress(ValueError):
                    pid = int(name[4:name.index("_", 4)])
                    out[pid] = out.get(pid, 0.0) + items[i].FmtValue.doubleValue
        return out

    def close(self) -> None:
        if self.ok:
            _pdh.PdhCloseQuery(self.q)
            self.ok = False
