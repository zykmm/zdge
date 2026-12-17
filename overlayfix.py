"""Que el overlay de ZDGE se vea encima de cualquier juego, sin tocar el juego y sin sumar latencia.

Una ventana de otro programa solo puede verse encima de un juego si Windows compone la imagen o si el juego va por
un plano propio de la gráfica (MPO). En pantalla completa exclusiva («Hardware: Legacy Flip» en PresentMon) el juego
manda sus fotogramas directo a la pantalla y nada puede dibujarse encima sin inyectar código en el juego, cosa que
ZDGE no hace nunca (antitrampas). Lo que sí se puede, sin tocar el juego, es pedir a Windows o al driver que lo
presente con el modelo flip moderno: va igual de directo a la pantalla (Independent Flip, misma latencia que la
exclusiva) y deja que otras ventanas se vean encima.

El modo no se adivina: se mide en cada partida (PresentMon) y se guarda en data/present.json. Con eso:
- OpenGL o Vulkan en exclusiva con gráfica NVIDIA (Minecraft Java, juegos antiguos): ajuste del driver «Vulkan/OpenGL
  present method» = DXGI, solo para ese .exe, con la API oficial de NVIDIA (NVAPI, la del Panel de control).
- DirectX en exclusiva porque alguien quitó las «optimizaciones de pantalla completa» de Windows en la casilla de
  compatibilidad de ESE .exe: se devuelven para ese juego. El ajuste global (GameConfigStore) ya no se toca: cambiaba
  todo el PC solo para que se viera el overlay.
- DirectX 10/11 en ventana con el modelo antiguo (copia por GDI): «Optimizaciones para juegos en ventana» de Windows
  para ese .exe (modelo flip, menos latencia).
- Con el overlay encima, el juego conserva Independent Flip solo si la gráfica le da un plano propio (MPO). Si MPO
  está apagado en el registro (OverlayTestMode=5) ya NO se ofrece encenderlo: casi siempre lo apagó quien juega
  contra parpadeos (es la solución que publica NVIDIA) y encenderlo los volvía a traer. Se dice y nada más.
Todo se aplica al abrir el juego la próxima vez (nada cambia con el juego abierto: no puede cerrarlo ni colgarlo),
todo se apunta en data/overlay_fixes.json con su valor anterior y todo se deshace con un clic. Tras la siguiente
partida se vuelve a medir: si el juego sigue en exclusiva, el cambio se deshace solo."""
from __future__ import annotations

import contextlib
import ctypes
import json
import os
import time
import re
import winreg
from pathlib import Path

import paths

EXCLUSIVE = ("Hardware: Legacy Flip", "Hardware: Legacy Copy to front buffer")
IFLIP = ("Hardware: Independent Flip", "Hardware Composed: Independent Flip")
BLT = ("Composed: Copy with GPU GDI", "Composed: Copy with CPU GDI")
COMPOSED = ("Composed: Flip", "Composed: Composition Atlas")

LAYERS = r"Software\Microsoft\Windows NT\CurrentVersion\AppCompatFlags\Layers"
NO_FSO = "DISABLEDXMAXIMIZEDWINDOWEDMODE"
GPU_PREFS = r"Software\Microsoft\DirectX\UserGpuPreferences"
DWM = r"SOFTWARE\Microsoft\Windows\Dwm"
GAME_CFG = r"System\GameConfigStore"


def kind(mode: str | None) -> str:
    """exclusive (el overlay no se ve) · iflip (directo a pantalla) · composed (Windows compone: +1 fotograma) ·
    blt (modelo antiguo en ventana) · unknown."""
    m = mode or ""
    if m in EXCLUSIVE:
        return "exclusive"
    if m in IFLIP:
        return "iflip"
    if m in BLT:
        return "blt"
    if m in COMPOSED:
        return "composed"
    return "unknown"


def _read(p: Path) -> dict:
    with contextlib.suppress(OSError, ValueError):
        d = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(d, dict):
            return d
    return {}


def _write(p: Path, d: dict) -> None:
    """Lo que escribe el motor: con administrador, el original va a HKLM (paths.write_state) y aquí queda la copia."""
    with contextlib.suppress(OSError):
        p.parent.mkdir(parents=True, exist_ok=True)
        paths.write_state(p, d)


def _trusted(p: Path) -> dict:
    """Para cambiar el sistema con administrador: solo lo que escribió el motor elevado (un archivo de data/ que haya
    reescrito otro programa no decide qué se escribe en el registro ni en el driver)."""
    with contextlib.suppress(OSError, ValueError):  # paths.Untrusted es un ValueError
        d = paths.read_state(p, {})
        if isinstance(d, dict):
            return d
    return {}


# ---------------------------------------------------------------- lo medido

def record(data_dir: Path, exe: str, path: str | None, modes: dict, runtime: str | None, osd: bool,
           avg_fps: float | None = None) -> dict | None:
    """Tras cada partida: el modo de presentación de la swapchain principal (el que más frames tuvo)."""
    if not modes or not exe:
        return None
    total = sum(modes.values()) or 1
    mode, n = max(modes.items(), key=lambda kv: kv[1])
    entry_m = {"mode": mode, "share": round(100 * n / total, 1), "runtime": runtime or "", "osd": bool(osd),
               "t": time.time(), "fps": avg_fps}
    f = data_dir / "present.json"
    d = _trusted(f)
    e = d.get(exe.lower()) or {}
    e.update({"exe": exe, "path": path or e.get("path") or "", "last": entry_m})
    if osd:
        e["with_osd"] = entry_m
    d[exe.lower()] = e
    _write(f, d)
    return e


def live_mode(data_dir: Path, exe: str, mode: str, runtime: str | None) -> None:
    """Durante la partida (cola del CSV de PresentMon): así la app lo sabe sin esperar a que acabe."""
    _write(data_dir / "present_live.json", {"exe": exe, "mode": mode, "runtime": runtime or "", "t": time.time()})


def tail_mode(csv: Path, pid: int, header: list[str] | None = None) -> tuple[str | None, str | None, list[str] | None]:
    """El modo de presentación y la API de los últimos fotogramas del juego, leyendo solo el final del CSV que
    PresentMon está escribiendo (unos KB: no cuesta nada aunque la partida dure horas). Con el módulo csv: un nombre
    de programa con comas va entre comillas y partir por comas a mano corría las columnas."""
    import csv as csvmod
    try:
        with open(csv, "rb") as fh:
            if header is None:
                header = next(csvmod.reader([fh.readline().decode("utf-8", "replace")]), [])
                header = [h.strip() for h in header]
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - 65536))
            raw = fh.read().decode("utf-8", "replace")
    except OSError:
        return None, None, header
    lines = raw.splitlines()[1:]  # la primera puede estar cortada por el seek
    if lines and not raw.endswith(("\n", "\r")):
        lines.pop()  # la última, a medio escribir por PresentMon
    try:
        ip, im = header.index("ProcessID"), header.index("PresentMode")
    except ValueError:
        return None, None, header
    ir = header.index("Runtime") if "Runtime" in header else None
    counts: dict[str, int] = {}
    rts: dict[str, int] = {}
    for c in csvmod.reader(lines):
        if len(c) != len(header) or c[ip] != str(pid):
            continue
        counts[c[im]] = counts.get(c[im], 0) + 1
        if ir is not None:
            rts[c[ir]] = rts.get(c[ir], 0) + 1
    if not counts:
        return None, None, header
    return max(counts, key=counts.get), (max(rts, key=rts.get) if rts else None), header


# ---------------------------------------------------------------- Windows: MPO, optimizaciones de pantalla completa y en ventana

def _reg_get(root, key: str, name: str):
    try:
        with winreg.OpenKey(root, key) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def _reg_set(root, key: str, name: str, value, typ=winreg.REG_SZ) -> None:
    with winreg.CreateKeyEx(root, key, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, name, 0, typ, value)


def _reg_del(root, key: str, name: str) -> None:
    with contextlib.suppress(FileNotFoundError):
        with winreg.OpenKey(root, key, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, name)


def mpo_off() -> bool:
    """MPO (planos de superposición) apagado a mano en el registro: con el overlay encima, Windows compone."""
    return _reg_get(winreg.HKEY_LOCAL_MACHINE, DWM, "OverlayTestMode") == 5


def fso_blocked(path: str) -> list[str]:
    """Dónde le quitaron al juego las optimizaciones de pantalla completa: 'HKCU'/'HKLM' (casilla de compatibilidad
    del .exe) o 'global' (GameConfigStore, el ajuste que tocan muchos optimizadores)."""
    out = []
    for name, root in (("HKCU", winreg.HKEY_CURRENT_USER), ("HKLM", winreg.HKEY_LOCAL_MACHINE)):
        v = _reg_get(root, LAYERS, path) if path else None
        if isinstance(v, str) and NO_FSO in v.upper().split():
            out.append(name)
    if (_reg_get(winreg.HKEY_CURRENT_USER, GAME_CFG, "GameDVR_FSEBehaviorMode") == 2
            and _reg_get(winreg.HKEY_CURRENT_USER, GAME_CFG, "GameDVR_HonorUserFSEBehaviorMode") == 1):
        out.append("global")
    return out


def windowed_opt(path: str) -> bool:
    """«Optimizaciones para juegos en ventana» activas para este .exe (por juego o en general)."""
    v = _reg_get(winreg.HKEY_CURRENT_USER, GPU_PREFS, path) if path else None
    if isinstance(v, str) and "SwapEffectUpgradeEnable=1" in v:
        return True
    if isinstance(v, str) and "SwapEffectUpgradeEnable=0" in v:
        return False
    g = _reg_get(winreg.HKEY_CURRENT_USER, GPU_PREFS, "DirectXUserGlobalSettings")
    return isinstance(g, str) and "SwapEffectUpgradeEnable=1" in g


def _set_kv(s: str | None, key: str, val: str) -> str:
    """«A=1;B=2;» con key=val puesto (sin tocar lo demás: la preferencia de GPU del usuario se queda)."""
    parts = [p for p in (s or "").split(";") if p and not p.startswith(key + "=")]
    return ";".join([*parts, f"{key}={val}"]) + ";"


# ---------------------------------------------------------------- NVIDIA: NVAPI DRS (perfiles del driver)

class _Setting(ctypes.Structure):
    """NVDRS_SETTING_V1 (nvapi.h) tal como lo compila el driver: sin relleno entre las uniones (12320 bytes). Con la
    alineación a 8 que sugiere el NvU64 del nvapi.h actual saldrían 12328 y el driver responde -9 (versión
    incompatible): medido con el driver de esta RTX 5060."""
    _pack_ = 4

    class _Bin(ctypes.Structure):
        _fields_ = [("valueLength", ctypes.c_uint32), ("valueData", ctypes.c_uint8 * 4096)]

    class _Val(ctypes.Union):
        _pack_ = 4

    _Val._fields_ = [("u32", ctypes.c_uint32), ("bin", _Bin), ("wsz", ctypes.c_uint16 * 2048),
                     ("u64", ctypes.c_uint64), ("f32", ctypes.c_float)]
    _fields_ = [("version", ctypes.c_uint32), ("settingName", ctypes.c_uint16 * 2048), ("settingId", ctypes.c_uint32),
                ("settingType", ctypes.c_uint32), ("settingLocation", ctypes.c_uint32),
                ("isCurrentPredefined", ctypes.c_uint32), ("isPredefinedValid", ctypes.c_uint32),
                ("predefined", _Val), ("current", _Val)]


class _App(ctypes.Structure):
    """NVDRS_APPLICATION_V1."""
    _fields_ = [("version", ctypes.c_uint32), ("isPredefined", ctypes.c_uint32), ("appName", ctypes.c_wchar * 2048),
                ("userFriendlyName", ctypes.c_wchar * 2048), ("launcher", ctypes.c_wchar * 2048)]


class _Profile(ctypes.Structure):
    """NVDRS_PROFILE_V1."""
    _fields_ = [("version", ctypes.c_uint32), ("profileName", ctypes.c_wchar * 2048), ("gpuSupport", ctypes.c_uint32),
                ("isPredefined", ctypes.c_uint32), ("numOfApps", ctypes.c_uint32), ("numOfSettings", ctypes.c_uint32)]


assert ctypes.sizeof(_Setting) == 12320 and ctypes.sizeof(_App) == 12296 and ctypes.sizeof(_Profile) == 4116

PRESENT_ID = 0x20D690F8  # OGL_CPL_PREFER_DXPRESENT: «Vulkan/OpenGL present method»
DX_ON, DX_OFF, DX_AUTO = 1, 0, 2  # PREFER_ENABLED (= «Prefer layered on DXGI Swapchain»), PREFER_DISABLED, AUTO
NOT_FOUND = (-160, -163, -166)  # NVAPI_SETTING_NOT_FOUND, PROFILE_NOT_FOUND, EXECUTABLE_NOT_FOUND
_IDS = {"init": 0x0150E828, "create": 0x0694D52E, "destroy": 0xDAD9CFF8, "load": 0x375DBD6B, "save": 0xFCBC7E14,
        "find_app": 0xEEE566B2, "find_prof": 0x7E4A9A0B, "new_prof": 0xCC176068, "del_prof": 0x17093206,
        "new_app": 0x4347A9DE, "get": 0x73BF8338, "set": 0x577DD202, "del_set": 0xE4A26362}  # nvapi_interface.h


def _ver(struct, n: int) -> int:
    return ctypes.sizeof(struct) | (n << 16)  # MAKE_NVAPI_VERSION


class Drs:
    """Sesión de perfiles del driver de NVIDIA. Sin gráfica NVIDIA (o driver sin NVAPI), ok=False y nada más."""

    def __init__(self):
        self.ok, self.h, self.f = False, ctypes.c_void_p(), {}
        try:
            dll = ctypes.CDLL("nvapi64.dll")
            q = dll.nvapi_QueryInterface
            q.restype, q.argtypes = ctypes.c_void_p, [ctypes.c_uint32]
            sig = {"init": [], "create": [ctypes.c_void_p], "destroy": [ctypes.c_void_p], "load": [ctypes.c_void_p],
                   "save": [ctypes.c_void_p], "find_app": [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p],
                   "find_prof": [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p],
                   "new_prof": [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p],
                   "del_prof": [ctypes.c_void_p, ctypes.c_void_p], "new_app": [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p],
                   "get": [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p],
                   "set": [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p],
                   "del_set": [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32]}
            for k, fid in _IDS.items():
                p = q(fid)
                if not p:
                    return  # driver demasiado viejo para algo de esto: mejor no hacer nada a medias
                self.f[k] = ctypes.CFUNCTYPE(ctypes.c_int, *sig[k])(p)
            if self.f["init"]() != 0 or self.f["create"](ctypes.byref(self.h)) != 0:
                return
            if self.f["load"](self.h) != 0:
                self.f["destroy"](self.h)
                return
            self.ok = True
        except (OSError, AttributeError):
            pass

    def close(self) -> None:
        if self.ok:
            self.f["destroy"](self.h)
            self.ok = False

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def app_profile(self, exe: str) -> ctypes.c_void_p | None:
        prof, app = ctypes.c_void_p(), _App()
        app.version = _ver(_App, 1)
        name = ctypes.create_unicode_buffer(exe, 2048)  # NvAPI_UnicodeString: 2048 caracteres
        return prof if self.f["find_app"](self.h, name, ctypes.byref(prof), ctypes.byref(app)) == 0 else None

    def get(self, prof, sid: int = PRESENT_ID) -> tuple[int | None, bool]:
        """(valor, es el predefinido del driver). (None, True) si el perfil no lo fija."""
        s = _Setting()
        s.version = _ver(_Setting, 1)
        r = self.f["get"](self.h, prof, sid, ctypes.byref(s))
        if r in NOT_FOUND:
            return None, True
        if r != 0:
            raise OSError(f"NVAPI GetSetting {r}")
        return int(s.current.u32), bool(s.isCurrentPredefined)

    def present(self, exe: str) -> int | None:
        """El «Vulkan/OpenGL present method» que el driver usa para este .exe (None: el de serie, Auto)."""
        prof = self.app_profile(exe)
        return self.get(prof)[0] if prof else None

    def set_present(self, exe: str, value: int) -> dict:
        """Lo fija para este .exe. Devuelve lo necesario para deshacerlo exactamente."""
        undo = {"exe": exe}
        prof = self.app_profile(exe)
        if prof is None:  # ningún perfil conoce este .exe: uno propio, solo con él
            p = _Profile()
            p.version = _ver(_Profile, 1)
            p.profileName = f"ZDGE {exe}"[:2047]
            prof = ctypes.c_void_p()
            r = self.f["new_prof"](self.h, ctypes.byref(p), ctypes.byref(prof))
            if r == -164:  # PROFILE_NAME_IN_USE: de una vez anterior
                r = self.f["find_prof"](self.h, ctypes.create_unicode_buffer(p.profileName, 2048), ctypes.byref(prof))
            if r != 0:
                raise OSError(f"NVAPI CreateProfile {r}")
            a = _App()
            a.version, a.appName = _ver(_App, 1), exe
            r = self.f["new_app"](self.h, prof, ctypes.byref(a))
            if r not in (0, -165):  # -165: la app ya está en ese perfil
                self.f["del_prof"](self.h, prof)
                raise OSError(f"NVAPI CreateApplication {r}")
            undo["profile"] = p.profileName
        else:
            old, predefined = self.get(prof)
            undo["prev"] = None if predefined else old  # None: quitar el nuestro devuelve el predefinido del driver
        s = _Setting()
        s.version, s.settingId, s.settingType, s.current.u32 = _ver(_Setting, 1), PRESENT_ID, 0, value
        if (r := self.f["set"](self.h, prof, ctypes.byref(s))) != 0:
            raise OSError(f"NVAPI SetSetting {r}")
        if (r := self.f["save"](self.h)) != 0:
            raise OSError(f"NVAPI SaveSettings {r} (hace falta administrador)")
        return undo

    def undo(self, u: dict) -> None:
        if u.get("profile"):
            prof = ctypes.c_void_p()
            if self.f["find_prof"](self.h, ctypes.create_unicode_buffer(u["profile"], 2048), ctypes.byref(prof)) == 0:
                self.f["del_prof"](self.h, prof)
        elif (prof := self.app_profile(u["exe"])) is not None:
            if u.get("prev") is None:
                self.f["del_set"](self.h, prof, PRESENT_ID)
            else:
                s = _Setting()
                s.version, s.settingId, s.settingType, s.current.u32 = _ver(_Setting, 1), PRESENT_ID, 0, int(u["prev"])
                self.f["set"](self.h, prof, ctypes.byref(s))
        if (r := self.f["save"](self.h)) != 0:
            raise OSError(f"NVAPI SaveSettings {r}")


def nvidia() -> bool:
    with Drs() as d:
        return d.ok


# ---------------------------------------------------------------- diagnóstico

def entry(data_dir: Path, exe: str | None = None) -> dict | None:
    """El juego del que hablar: el indicado, el que está en marcha (medido en directo) o el último medido."""
    d = _read(data_dir / "present.json")
    live = _read(data_dir / "present_live.json")
    fresh = live if time.time() - float(live.get("t") or 0) < 30 else {}
    key = (exe or fresh.get("exe") or "").lower()
    if not key and d:
        key = max(d, key=lambda k: float(((d[k] or {}).get("last") or {}).get("t") or 0))
    if not key:
        return None
    e = dict(d.get(key) or {"exe": fresh.get("exe") or exe, "path": ""})
    if fresh and fresh.get("exe", "").lower() == key:
        e["live"] = fresh
    return e


def diagnose(e: dict | None, fixes: dict, env: dict) -> dict:
    """Qué le pasa al overlay en ese juego y qué se puede hacer. env: nvidia, mpo_off, fso (lista), windowed (bool),
    nv_present (valor del driver para el .exe)."""
    if not e or not e.get("exe"):
        return {"state": "none"}
    exe = e["exe"]
    fx = fixes.get(exe.lower()) or {}
    m = (e.get("live") or e.get("with_osd") or e.get("last") or {})
    k, rt = kind(m.get("mode")), (m.get("runtime") or "")
    applied_after = fx.get("t") and float(((e.get("last") or {}).get("t") or 0)) > float(fx["t"])
    out = {"exe": exe, "mode": m.get("mode"), "kind": k, "runtime": rt, "applied": bool(fx.get("ops")),
           "verified": bool(applied_after), "fix": None, "state": "ok"}
    if fx.get("failed"):
        out["state"] = "failed"
        return out
    if fx.get("ops") and not applied_after and k == "exclusive" and not e.get("live"):
        out["state"] = "pending"  # aplicado: falta abrir el juego otra vez
        return out
    if k == "exclusive":
        out["state"] = "hidden"
        if rt == "Other" and env.get("nvidia"):
            out["fix"] = "nv_dxgi"
        elif rt in ("DXGI", "D3D9") and [w for w in env.get("fso") or [] if w != "global"]:
            out["fix"] = "fso"  # solo la casilla de ESE .exe; el ajuste global de todo el PC no se toca
        else:
            out["fix"] = None  # solo el ajuste de vídeo del propio juego («Sin bordes»)
        if fx.get("ops"):
            out["state"] = "pending"
        return out
    if k == "blt" and rt == "DXGI" and not env.get("windowed"):
        out.update(state="latency", fix="windowed")
        return out
    if k == "composed" and m.get("osd"):
        out["state"] = "composed"  # MPO encendido pero la gráfica no le dio plano: +1 fotograma con el overlay
    return out


def env_for(e: dict | None) -> dict:
    path = (e or {}).get("path") or ""
    env = {"mpo_off": mpo_off(), "fso": fso_blocked(path), "windowed": windowed_opt(path) if path else True}
    with Drs() as d:
        env["nvidia"] = d.ok
        if d.ok and e and e.get("exe"):
            with contextlib.suppress(OSError):
                env["nv_present"] = d.present(e["exe"])
    return env


# ---------------------------------------------------------------- aplicar y deshacer (con administrador: el motor)

def apply(data_dir: Path, exe: str, fix: str) -> dict:
    """Aplica `fix` al juego `exe` (uno de los medidos) y apunta cómo deshacerlo."""
    f = data_dir / "overlay_fixes.json"
    fixes = _trusted(f)
    e = (_trusted(data_dir / "present.json").get(exe.lower()) or {})
    live = _trusted(data_dir / "present_live.json")
    if not e and str(live.get("exe", "")).lower() == exe.lower():
        e = {"exe": live["exe"], "path": "", "last": {}}  # medido en directo en la primera partida
    if fix not in FIXES:
        raise ValueError("arreglo que ZDGE ya no hace")  # «mpo» y el FSE global: cambiaban todo el PC
    if not e:
        raise ValueError("juego sin medir")
    path = e.get("path") or ""
    fx = fixes.get(exe.lower()) or {"exe": exe, "ops": []}
    n0 = len(fx["ops"])
    if fix == "nv_dxgi":
        with Drs() as d:
            if not d.ok:
                raise OSError("sin NVAPI")
            fx["ops"].append({"op": "nv", "undo": d.set_present(exe, DX_ON)})
    elif fix == "fso":
        for where in fso_blocked(path):
            if where == "global":
                continue  # ajuste de todo el PC (y lo que el propio usuario eligió): ya no se toca
            else:
                root = winreg.HKEY_CURRENT_USER if where == "HKCU" else winreg.HKEY_LOCAL_MACHINE
                old = _reg_get(root, LAYERS, path)
                rest = " ".join(t for t in str(old).split() if t.upper() != NO_FSO)
                if rest.strip() in ("", "~"):
                    _reg_del(root, LAYERS, path)
                else:
                    _reg_set(root, LAYERS, path, rest)
                fx["ops"].append({"op": "fso", "where": where, "path": path, "old": old})
    elif fix == "windowed":
        old = _reg_get(winreg.HKEY_CURRENT_USER, GPU_PREFS, path)
        _reg_set(winreg.HKEY_CURRENT_USER, GPU_PREFS, path, _set_kv(old, "SwapEffectUpgradeEnable", "1"))
        fx["ops"].append({"op": "windowed", "path": path, "old": old})
    else:
        raise ValueError(fix)
    if len(fx["ops"]) == n0:
        raise ValueError("no hay nada que cambiar solo para este juego")
    fx["t"] = time.time()
    fx.setdefault("fps_before", (e.get("last") or {}).get("fps"))  # para comparar en la próxima partida
    fx.pop("failed", None)
    fixes[exe.lower()] = fx
    _write(f, fixes)
    return {"ok": True, "restart_game": True}


def undo(data_dir: Path, exe: str) -> dict:
    """Deja el juego `exe` (o MPO, exe='_mpo') exactamente como estaba antes de ZDGE."""
    f = data_dir / "overlay_fixes.json"
    fixes = _trusted(f)
    if exe == "_mpo":
        g = fixes.pop("_mpo", None)
        if g and g.get("old") is not None:
            _reg_set(winreg.HKEY_LOCAL_MACHINE, DWM, "OverlayTestMode", int(g["old"]), winreg.REG_DWORD)
        _write(f, fixes)
        return {"ok": True, "reboot": True}
    fx = fixes.get(exe.lower()) or {}
    for op in reversed(fx.get("ops") or []):
        with contextlib.suppress(OSError):
            if op["op"] == "nv":
                with Drs() as d:
                    if d.ok:
                        d.undo(op["undo"])
            elif op["op"] == "fso_global":
                for n, v in (op.get("old") or {}).items():
                    if v is None:
                        _reg_del(winreg.HKEY_CURRENT_USER, GAME_CFG, n)
                    else:
                        _reg_set(winreg.HKEY_CURRENT_USER, GAME_CFG, n, int(v), winreg.REG_DWORD)
            elif op["op"] in ("fso", "windowed"):
                root = winreg.HKEY_LOCAL_MACHINE if op.get("where") == "HKLM" else winreg.HKEY_CURRENT_USER
                key = LAYERS if op["op"] == "fso" else GPU_PREFS
                if op.get("old") is None:
                    _reg_del(root, key, op["path"])
                else:
                    _reg_set(root, key, op["path"], op["old"])
    fixes.pop(exe.lower(), None)
    _write(f, fixes)
    return {"ok": True, "restart_game": True}


def undo_global(data_dir: Path) -> list[str]:
    """Deshace lo que una versión anterior cambió en TODO el PC para ver el overlay: MPO (OverlayTestMode) y el FSE
    global (GameConfigStore). Lo de cada juego se queda. Devuelve qué se deshizo."""
    f = data_dir / "overlay_fixes.json"
    fixes = _trusted(f)
    done = []
    if "_mpo" in fixes:
        undo(data_dir, "_mpo")
        fixes = _trusted(f)
        done.append("MPO")
    changed = False
    for key, fx in list(fixes.items()):
        if key == "_mpo" or not isinstance(fx, dict):
            continue
        glob = [o for o in fx.get("ops") or [] if o.get("op") == "fso_global"]
        for op in glob:
            with contextlib.suppress(OSError):
                for n, v in (op.get("old") or {}).items():
                    if v is None:
                        _reg_del(winreg.HKEY_CURRENT_USER, GAME_CFG, n)
                    else:
                        _reg_set(winreg.HKEY_CURRENT_USER, GAME_CFG, n, int(v), winreg.REG_DWORD)
        if glob:
            fx["ops"] = [o for o in fx["ops"] if o.get("op") != "fso_global"]
            changed = True
            if "FSE" not in done:
                done.append("FSE")
    if changed:
        _write(f, fixes)
    return done


def worked(fx: dict, k: str) -> bool:
    """¿Sirvió lo aplicado, según lo que buscaba cada arreglo? NVIDIA y FSO quieren sacar al juego de la pantalla
    completa exclusiva (el overlay no se ve); «optimizaciones en ventana» quiere quitar el modelo antiguo de copia (blt,
    un fotograma más). Un modo que no se pudo leer (unknown) no cuenta como fallo."""
    ops = {o.get("op") for o in fx.get("ops") or []}
    if ops & {"nv", "fso", "fso_global"} and k == "exclusive":
        return False
    if "windowed" in ops and k in ("blt", "exclusive"):
        return False
    return True


def after_match(data_dir: Path, exe: str) -> str | None:
    """Tras una partida medida: si se aplicó algo y el juego siguió en exclusiva, no sirvió en este juego: se deshace
    solo y se apunta (la app lo dice y deja de ofrecerlo). Devuelve qué pasó, para el registro."""
    fixes = _trusted(data_dir / "overlay_fixes.json")
    fx = fixes.get(exe.lower())
    e = _trusted(data_dir / "present.json").get(exe.lower()) or {}
    if not fx or not fx.get("ops") or float((e.get("last") or {}).get("t") or 0) <= float(fx.get("t") or 0):
        return None
    if worked(fx, kind((e.get("last") or {}).get("mode"))):
        return "ok"
    undo(data_dir, exe)
    fixes = _trusted(data_dir / "overlay_fixes.json")
    fixes[exe.lower()] = {"exe": exe, "ops": [], "failed": True, "t": time.time()}
    _write(data_dir / "overlay_fixes.json", fixes)
    return "failed"


# ---------------------------------------------------------------- peticiones de la app (sin administrador) al motor (con él)

def serve(data_dir: Path) -> bool:
    """Lo llama el motor (elevado) en cada vuelta: una petición de la app en overlay.request → overlay.result."""
    req_f, res_f = data_dir / "overlay.request", data_dir / "overlay.result"
    taken = data_dir / f"overlay.taken-{os.getpid()}"
    try:
        os.replace(req_f, taken)  # se queda con la petición: nadie más (ni el aviso de UAC de la app) la hace también
    except OSError:
        return False
    req = _read(taken)
    with contextlib.suppress(OSError):
        taken.unlink()
    with contextlib.suppress(OSError):  # «recibida»: la app espera al resultado en vez de pedirlo con UAC
        paths.atomic_json(data_dir / "overlay.ack", {"id": req.get("id")})
    res = handle(data_dir, req)
    with contextlib.suppress(OSError):
        paths.atomic_json(res_f, res)  # la respuesta no es un diario: no va a HKLM
    return True


FIXES = ("nv_dxgi", "fso", "windowed")  # solo para el .exe de un juego medido; nada de todo el PC
EXE_NAME = re.compile(r'[^\\/:*?"<>|\x00-\x1f]{1,255}\.exe', re.I)


def handle(data_dir: Path, req: dict) -> dict:
    """La app pide; el motor elevado decide. Solo arreglos conocidos, para juegos que el propio motor midió, y deshacer
    solo lo que el propio motor apuntó."""
    rid, op, exe, fix = req.get("id"), req.get("op"), str(req.get("exe") or ""), str(req.get("fix") or "")
    if not isinstance(rid, str) or len(rid) > 64:
        rid = None
    try:
        if not EXE_NAME.fullmatch(exe) and not (op == "undo" and exe == "_mpo"):
            raise ValueError("juego no válido")
        if op == "apply" and fix in FIXES:
            r = apply(data_dir, exe, fix)
        elif op == "undo":
            r = undo(data_dir, exe)
        else:
            raise ValueError("petición desconocida")
    except (OSError, ValueError) as ex:
        r = {"ok": False, "error": str(ex)}
    return {"id": rid, **r}
