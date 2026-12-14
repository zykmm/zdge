"""Deshace tweaks dañinos de otros optimizadores, con copia de seguridad y vuelta atrás exacta.

Solo dos, los que este equipo tenía y que van contra lo que ZDGE hace bien:
  · IFEO PerfOptions en procesos de Windows (svchost.exe en Idle): baja para siempre la prioridad de TODOS los
    servicios que viven en svchost (red, audio, entrada, Windows Update). Con el juego usando la CPU al 100 % pueden
    quedarse sin turno justo cuando el juego los espera.
  · PowerThrottlingOff=1: apaga EcoQoS en todo el sistema, y con él la parte del aislamiento de ZDGE que manda el
    trabajo de fondo a frecuencia eficiente (y a los núcleos E)."""
import json
import winreg
from pathlib import Path

import paths

IFEO = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Image File Execution Options"
SYSTEM_EXES = ("svchost.exe", "csrss.exe", "dwm.exe", "audiodg.exe", "lsass.exe", "ShellExperienceHost.exe",
               "explorer.exe", "services.exe", "wininit.exe", "winlogon.exe")
PT_KEY = r"SYSTEM\CurrentControlSet\Control\Power\PowerThrottling"
HIVE = winreg.HKEY_LOCAL_MACHINE  # los tests lo cambian a HKCU


def _values(hive, path) -> dict | None:
    try:
        with winreg.OpenKey(hive, path) as k:
            out, i = {}, 0
            while True:
                try:
                    name, data, typ = winreg.EnumValue(k, i)
                except OSError:
                    return out
                out[name] = [data, typ]
                i += 1
    except OSError:
        return None


def find() -> list[dict]:
    """Tweaks dañinos presentes ahora mismo."""
    out = []
    for exe in SYSTEM_EXES:
        v = _values(HIVE, rf"{IFEO}\{exe}\PerfOptions")
        if v:
            out.append({"id": f"ifeo:{exe}", "path": rf"{IFEO}\{exe}\PerfOptions", "values": v,
                        "desc": f"Prioridad fija por IFEO en {exe}: "
                                + ", ".join(f"{k}={d}" for k, (d, _) in v.items())})
    pt = _values(HIVE, PT_KEY) or {}
    if pt.get("PowerThrottlingOff", [0])[0] == 1:
        out.append({"id": "powerthrottlingoff", "path": PT_KEY, "values": {"PowerThrottlingOff": pt["PowerThrottlingOff"]},
                    "desc": "PowerThrottlingOff=1 (EcoQoS apagado en todo el sistema)"})
    return out


def apply(items: list[dict], backup: Path) -> list[str]:
    """Guarda los valores actuales en `backup` (se acumula) y borra los tweaks. Requiere Administrador."""
    try:
        prev = list(paths.read_state(backup, []))
    except paths.Untrusted:
        prev = []
    known = {p["id"] for p in prev}
    backup.parent.mkdir(parents=True, exist_ok=True)
    paths.write_state(backup, prev + [i for i in items if i["id"] not in known], flush=True)
    done = []
    for it in items:
        if it["id"].startswith("ifeo:"):
            winreg.DeleteKey(HIVE, it["path"])  # PerfOptions no tiene subclaves
        else:
            with winreg.OpenKey(HIVE, it["path"], 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, "PowerThrottlingOff")
        done.append(it["desc"])
    return done


def undo(backup: Path) -> list[str]:
    """Vuelve a escribir exactamente lo que había. Requiere Administrador."""
    items = paths.read_state(backup, [])  # con administrador, solo la copia que escribió ZDGE elevado (HKLM)
    for it in items:
        if not str(it.get("path", "")).startswith((IFEO + "\\", PT_KEY)):
            continue  # solo las claves que este módulo toca: el diario no sirve para escribir otra cosa
        with winreg.CreateKeyEx(HIVE, it["path"], 0, winreg.KEY_SET_VALUE) as k:
            for name, (data, typ) in it["values"].items():
                winreg.SetValueEx(k, name, 0, typ, data)
    paths.drop_state(backup)
    return [it["desc"] for it in items]
