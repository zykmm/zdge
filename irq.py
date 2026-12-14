"""Afinidad de interrupciones por dispositivo (la idea de Stutter Guard), con copia y vuelta atrás exacta.

Windows reparte las interrupciones de cada dispositivo donde quiere, también en los núcleos del juego. La política se
guarda en el registro de cada dispositivo PCI:
  Enum\\PCI\\<dev>\\<inst>\\Device Parameters\\Interrupt Management\\Affinity Policy
    DevicePolicy = 4 (IrqPolicySpecifiedProcessors) · AssignmentSetOverride = máscara de CPUs (KAFFINITY, 8 bytes)
Surte efecto al reiniciar. Por defecto solo USB, red y audio: la GPU está en el camino de cada frame y moverla puede
empeorar las cosas; solo con --devices gpu y midiendo antes y después."""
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


def apply(devs: list[dict], cpu: int, backup: Path) -> list[str]:
    """Fija los `devs` a la CPU `cpu`. Guarda antes lo que había (se acumula). Requiere Administrador y reiniciar."""
    try:
        prev = list(paths.read_state(backup, []))
    except paths.Untrusted:
        prev = []
    known = {p["path"] for p in prev}
    backup.parent.mkdir(parents=True, exist_ok=True)
    paths.write_state(backup, prev + [{"path": d["path"], "name": d["name"], "values": _snapshot(d["path"])}
                                      for d in devs if d["path"] not in known], flush=True)
    done = []
    for d in devs:
        with winreg.CreateKeyEx(HIVE, rf"{d['path']}\{POLICY}", 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "DevicePolicy", 0, winreg.REG_DWORD, 4)
            winreg.SetValueEx(k, "AssignmentSetOverride", 0, winreg.REG_BINARY, (1 << cpu).to_bytes(8, "little"))
        done.append(f"{d['kind']}: {d['name']} -> CPU {cpu}")
    return done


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


# ---------------------------------------------------------------- GPU: afinidad elegida por benchmark
# Mover las interrupciones de la GPU puede mejorar o empeorar los tirones según el PC: no hay regla fija. Así que se
# prueba. Cada opción (como estaba, y un par de CPUs) se usa durante SESSIONS partidas del MISMO juego y gana la de
# mejor 1 % low (los peores momentos, que es lo que nota quien juega). El cambio solo vale tras reiniciar: una
# partida cuenta para una opción solo si Windows arrancó después de aplicarla. Si nada gana con claridad, se deja
# como estaba. Las sesiones son el benchmark: no hace falta un programa aparte ni quedarse mirando.
SESSIONS = 2
MIN_GAIN = 0.03  # +3 % de 1 % low para cambiar la GPU de como estaba


def gpu_candidates(game_cpus: list[int], bg_cpus: list[int]) -> list[int | None]:
    """[None (como estaba), la última CPU del juego, y una de fondo (o la mitad de las del juego)]. Nunca la CPU 0:
    es la que más interrupciones del sistema recibe ya."""
    out: list[int | None] = [None]
    game = [c for c in game_cpus if c != 0] or list(game_cpus)
    if game:
        out.append(game[-1])
    other = [c for c in bg_cpus if c != 0 and c not in game_cpus] or [c for c in game if c not in out]
    if other:
        out.append(other[0] if bg_cpus != game_cpus else other[len(other) // 2])
    return list(dict.fromkeys(out))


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


def tune_start(state: Path, candidates: list[int | None]) -> dict:
    st = {"candidates": candidates, "i": 0, "applied_at": 0, "game": None,
          "results": {}, "done": False, "winner": None}
    state.parent.mkdir(parents=True, exist_ok=True)
    paths.write_state(state, st)
    return st


def _key(c: int | None) -> str:
    return "default" if c is None else str(c)


def _median(xs: list[float]) -> float:
    xs = sorted(xs)
    return xs[len(xs) // 2] if len(xs) % 2 else (xs[len(xs) // 2 - 1] + xs[len(xs) // 2]) / 2


def pick(st: dict) -> int | None:
    """Gana la mediana de 1 % low más alta; si no supera a "como estaba" en MIN_GAIN, como estaba."""
    med = {k: _median(v) for k, v in st["results"].items() if v}
    base = med.get("default")
    best = max(med, key=med.get) if med else "default"
    if best == "default" or base is None or med[best] < base * (1 + MIN_GAIN):
        return None
    return int(best)


def tune_on_session(state: Path, backup: Path, record: dict, boot_time: float, now: float) -> str | None:
    """Tras cada partida. Devuelve un aviso para la interfaz (o None): 'next:<cpu>' (aplicada la siguiente prueba,
    vale tras reiniciar) o 'done:<cpu|default>'."""
    try:
        st = paths.read_state(state)
    except paths.Untrusted:
        return None
    if st is None:
        return None
    m = record.get("metrics") or {}
    if st["done"] or not m.get("valid") or not m.get("p1_low"):
        return None
    if boot_time < st["applied_at"]:
        return None  # la opción a prueba aún no está activa: falta reiniciar
    if st["game"] is None:
        st["game"] = record.get("game")
    if record.get("game") != st["game"]:
        return None  # comparar Valorant con Fortnite no dice nada de la GPU
    cur = st["candidates"][st["i"]]
    st["results"].setdefault(_key(cur), []).append(float(m["p1_low"]))
    msg = None
    if len(st["results"][_key(cur)]) >= SESSIONS:
        gpus = [d for d in devices() if d["kind"] == "gpu"]
        st["i"] += 1
        if st["i"] < len(st["candidates"]):
            nxt = st["candidates"][st["i"]]
            if nxt is None:
                restore_devices(backup, {d["path"] for d in gpus})
            else:
                apply(gpus, nxt, backup)
            st["applied_at"], msg = now, f"next:{_key(nxt)}"
        else:
            win = pick(st)
            if win is None:
                restore_devices(backup, {d["path"] for d in gpus})
            else:
                apply(gpus, win, backup)
            st["done"], st["winner"], st["applied_at"] = True, _key(win), now
            msg = f"done:{_key(win)}"
    paths.write_state(state, st)
    return msg
