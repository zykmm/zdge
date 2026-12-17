"""Afinidad de interrupciones por dispositivo (la idea de Stutter Guard), con copia y vuelta atrás exacta.

Windows reparte las interrupciones de cada dispositivo donde quiere, también en los núcleos del juego. La política se
guarda en el registro de cada dispositivo PCI:
  Enum\\PCI\\<dev>\\<inst>\\Device Parameters\\Interrupt Management\\Affinity Policy
    DevicePolicy = 4 (IrqPolicySpecifiedProcessors) · AssignmentSetOverride = máscara de CPUs (KAFFINITY, 8 bytes)
Surte efecto al reiniciar.

ZDGE ya NO fija ninguna interrupción (ni USB/red/audio con --cpu ni la prueba de la GPU con --tune-gpu): concentrar
todas las interrupciones en un núcleo puede crear los tirones que quería evitar y la GPU se decidía con 2 partidas y un
umbral del 3 %, que es ruido. Este módulo solo enseña la política de cada dispositivo y deshace, desde su diario, lo
que dejó una versión anterior (retire.py, zdge irq --undo, desinstalar)."""
import json
import winreg
from pathlib import Path

import paths

ENUM = r"SYSTEM\CurrentControlSet\Enum\PCI"
POLICY = r"Device Parameters\Interrupt Management\Affinity Policy"
MSI = r"Device Parameters\Interrupt Management\MessageSignaledInterruptProperties"
HIVE = winreg.HKEY_LOCAL_MACHINE  # los tests lo cambian a HKCU
KINDS = {"Display": "gpu", "USB": "usb", "Net": "net", "MEDIA": "audio",  # Class, o su ClassGUID:
         "{4d36e968-e325-11ce-bfc1-08002be10318}": "gpu", "{36fc9e60-c465-11cf-8056-444553540000}": "usb",
         "{4d36e972-e325-11ce-bfc1-08002be10318}": "net", "{4d36e96c-e325-11ce-bfc1-08002be10318}": "audio"}
POLICIES = {0: "por defecto", 1: "todas las CPUs", 2: "una CPU cercana", 3: "todas las cercanas", 4: "CPUs fijadas",
            5: "con propagación"}


def _get(path: str, name: str):
    try:
        with winreg.OpenKey(HIVE, path) as k:
            return winreg.QueryValueEx(k, name)
    except OSError:
        return None


def _subkeys(path: str) -> list[str]:
    try:
        with winreg.OpenKey(HIVE, path) as k:
            out, i = [], 0
            while True:
                try:
                    out.append(winreg.EnumKey(k, i))
                except OSError:
                    return out
                i += 1
    except OSError:
        return []


def _desc(raw: str) -> str:
    """"@usb.inf,%x%;%1 USB %2 Host Controller;(Intel(R),3.20)" -> "Intel(R) USB 3.20 Host Controller"."""
    parts = raw.split(";")
    if raw.startswith("@") and len(parts) > 1:
        parts = parts[1:]
    name = parts[0]
    if len(parts) > 1 and "%1" in name:
        for i, a in enumerate(parts[1].strip("()").split(","), 1):
            name = name.replace(f"%{i}", a.strip())
    return name


def mask_cpus(raw: bytes | None) -> list[int]:
    v = int.from_bytes(raw or b"", "little")
    return [i for i in range(64) if v >> i & 1]


def devices() -> list[dict]:
    """Dispositivos PCI de tipo GPU/USB/red/audio con su política actual."""
    out = []
    for dev in _subkeys(ENUM):
        for inst in _subkeys(rf"{ENUM}\{dev}"):
            base = rf"{ENUM}\{dev}\{inst}"
            raw = (_get(base, "FriendlyName") or _get(base, "DeviceDesc") or ["?"])[0]
            name = _desc(raw)
            cls = (_get(base, "Class") or _get(base, "ClassGUID") or [""])[0]
            # el controlador HD Audio (Intel, NVIDIA) es de clase "System": se reconoce por el nombre
            kind = KINDS.get(cls) or KINDS.get(cls.lower()) or ("audio" if "audio" in name.lower() else None)
            if not kind:
                continue
            pol = _get(rf"{base}\{POLICY}", "DevicePolicy")
            ov = _get(rf"{base}\{POLICY}", "AssignmentSetOverride")
            msi = _get(rf"{base}\{MSI}", "MSISupported")
            out.append({"path": base, "kind": kind, "name": name, "policy": pol[0] if pol else 0,
                        "cpus": mask_cpus(ov[0]) if ov else [], "msi": bool(msi and msi[0])})
    return out


def _snapshot(path: str) -> dict:
    vals = {}
    for n in ("DevicePolicy", "AssignmentSetOverride"):
        v = _get(rf"{path}\{POLICY}", n)
        vals[n] = [v[0].hex() if isinstance(v[0], bytes) else v[0], v[1]] if v else None
    return vals


def undo(backup: Path) -> list[str]:
    items = paths.read_state(backup, [])
    names = _undo_items(items)
    paths.drop_state(backup)
    return names


def _undo_items(items: list[dict]) -> list[str]:
    """Devuelve los valores guardados. Solo claves de dispositivos (Enum): el diario no sirve para escribir otra cosa."""
    items = [it for it in items if str(it.get("path", "")).upper().startswith(ENUM.upper() + "\\")]
    for it in items:
        with winreg.CreateKeyEx(HIVE, rf"{it['path']}\{POLICY}", 0, winreg.KEY_SET_VALUE) as k:
            for n, v in it["values"].items():
                if v is None:
                    try:
                        winreg.DeleteValue(k, n)
                    except OSError:
                        pass
                else:
                    data = bytes.fromhex(v[0]) if v[1] == winreg.REG_BINARY else v[0]
                    winreg.SetValueEx(k, n, 0, v[1], data)
    return [it["name"] for it in items]


def render(devs: list[dict]) -> str:
    L = ["tipo   MSI  política              CPUs   dispositivo"]
    for d in sorted(devs, key=lambda d: (d["kind"], d["name"])):
        L.append(f"{d['kind']:<6} {'sí' if d['msi'] else 'no':<4} {POLICIES.get(d['policy'], d['policy']):<20}"
                 f" {','.join(map(str, d['cpus'])) or '-':<6} {d['name']}")
    return "\n".join(L)


def restore_devices(backup: Path, paths: set[str]) -> list[str]:
    """Como undo(), pero solo para estos dispositivos (lo demás que fijaras con --cpu se queda)."""
    import paths as zpaths  # el parámetro `paths` tapa el módulo
    items = zpaths.read_state(backup, [])
    mine, rest = [i for i in items if i["path"] in paths], [i for i in items if i["path"] not in paths]
    names = _undo_items(mine)
    if rest:
        zpaths.write_state(backup, rest, flush=True)
    else:
        zpaths.drop_state(backup)
    return names
