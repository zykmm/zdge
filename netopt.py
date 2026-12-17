"""Red: solo ajustes con un efecto real, todos con copia de seguridad y vuelta atrás exacta (un botón).

  · Ahorro de energía de la tarjeta de red (EEE, Green Ethernet, Gigabit Lite, suspensión selectiva...): al
    «despertar» el enlace tarda, y eso son picos de ping. Se apaga solo si la tarjeta lo tiene y está encendido.
  · «Permitir que el equipo apague este dispositivo»: Windows puede apagar la tarjeta y cortar la conexión.
  · Ahorro de energía del Wi-Fi en el plan de energía (enchufado): en Wi-Fi provoca picos de 50-200 ms.
  · Prioridad DSCP 46 (la de la voz) para los juegos que has jugado: en Wi-Fi (WMM) sus paquetes salen antes que una
    descarga del mismo PC; por cable solo ayuda si el router respeta DSCP. No cambia nada más.

Nada de «tweaks» de TCP (Nagle, TcpAckFrequency...): los juegos usan UDP y no hacen nada medible.
Al aplicar se comprueba que sigue habiendo Internet; si se perdió, se deshace todo solo."""
import json
import re
import socket
import subprocess
import time
import winreg
from pathlib import Path

import paths

NO_WINDOW = subprocess.CREATE_NO_WINDOW
# palabra clave del registro -> nombre para la interfaz. Solo se tocan si existen y su «apagado» es 0.
POWER_KEYWORDS = {
    "*EEE": "Energy Efficient Ethernet", "EEE": "Energy Efficient Ethernet", "AdvancedEEE": "Advanced EEE",
    "EEELinkAdvertisement": "EEE", "EnableGreenEthernet": "Green Ethernet", "GreenEthernet": "Green Ethernet",
    "GigaLite": "Gigabit Lite", "PowerSavingMode": "Power Saving Mode", "*SelectiveSuspend": "Selective Suspend",
    "ULPMode": "Ultra Low Power Mode", "EnableSavePowerNow": "Save Power Now", "SavePowerNowEnabled": "Save Power Now",
    "*DeviceSleepOnDisconnect": "Device Sleep on Disconnect", "AutoPowerSaveModeEnabled": "Auto Power Save",
}
WIFI_SUB, WIFI_SET = "19cbb8fa-5279-450e-9fac-8a3d5fedd0c1", "12bbebe6-58d6-4636-95bb-3217ef867c1a"  # 0 = máximo rendimiento
QOS_PREFIX, DSCP = "ZDGE ", 46
ONLINE_HOSTS = (("1.1.1.1", 443), ("8.8.8.8", 443), ("9.9.9.9", 443))
# leer la red con PowerShell cuesta unos segundos de CPU: por debajo de lo normal, nunca le quita CPU a un juego
BELOW_NORMAL = 0x00004000


def _ps(script: str, timeout: float = 60) -> subprocess.CompletedProcess:
    return subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
                           script], capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout, creationflags=NO_WINDOW | BELOW_NORMAL)


def _q(s) -> str:
    return "'" + str(s).replace("'", "''") + "'"


SCAN = r"""$ErrorActionPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$kw = @(%s)
$ad = @(Get-NetAdapter -Physical | Where-Object { $_.Status -eq 'Up' })
$props = foreach ($a in $ad) { Get-NetAdapterAdvancedProperty -Name $a.Name | Where-Object { $kw -contains $_.RegistryKeyword } |
  ForEach-Object { [pscustomobject]@{ adapter = $a.Name; keyword = $_.RegistryKeyword; display = $_.DisplayName;
    value = "$($_.RegistryValue)"; valid = @($_.ValidRegistryValues | ForEach-Object { "$_" }) } } }
$gw = (Get-NetRoute -DestinationPrefix '0.0.0.0/0' | Sort-Object RouteMetric | Select-Object -First 1).NextHop
$qos = @(Get-NetQosPolicy | Where-Object { $_.Name -like 'ZDGE *' } | ForEach-Object { $_.Name })
[pscustomobject]@{
  adapters = @($ad | ForEach-Object { [pscustomobject]@{ name = $_.Name; desc = $_.InterfaceDescription; speed = $_.LinkSpeed;
    wifi = ($_.NdisPhysicalMedium -eq 9); guid = "$($_.InterfaceGuid)" } })
  props = @($props); gateway = "$gw"; qos = $qos
} | ConvertTo-Json -Depth 5 -Compress"""


def scan() -> dict:
    """Lo que hay ahora mismo (no hace falta ser administrador, salvo para ver la gestión de energía)."""
    r = _ps(SCAN % ", ".join(_q(k) for k in POWER_KEYWORDS))
    try:
        d = json.loads(r.stdout.strip() or "{}")
    except ValueError:
        d = {}
    for k in ("adapters", "props", "qos"):
        v = d.get(k) or []
        d[k] = v if isinstance(v, list) else [v]
    d["pm"] = [{"adapter": a["name"], "key": key, "caps": caps} for a in d["adapters"]
               if (key := _class_key(a.get("guid", ""))) for caps in [_pnp_caps(key)]]
    d["laptop"] = _laptop()
    d["wifi_power"] = wifi_power()
    return d


# «Permitir que el equipo apague este dispositivo» no tiene comando: es PnPCapabilities en la clave del driver
# (0x10 = no se puede apagar para ahorrar energía; 24 = 0x18 es lo que pone la casilla desmarcada).
NET_CLASS = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e972-e325-11ce-bfc1-08002be10318}"
PNP_NO_POWER_OFF = 0x18
HIVE = winreg.HKEY_LOCAL_MACHINE  # los tests lo cambian a HKCU


def _class_key(guid: str) -> str | None:
    if not guid:
        return None
    try:
        with winreg.OpenKey(HIVE, NET_CLASS) as k:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(k, i)
                except OSError:
                    return None
                i += 1
                try:
                    with winreg.OpenKey(k, sub) as s:
                        if str(winreg.QueryValueEx(s, "NetCfgInstanceId")[0]).lower() == guid.lower():
                            return rf"{NET_CLASS}\{sub}"
                except OSError:
                    continue
    except OSError:
        return None


def _pnp_caps(key: str) -> int | None:
    try:
        with winreg.OpenKey(HIVE, key) as k:
            return int(winreg.QueryValueEx(k, "PnPCapabilities")[0])
    except (OSError, ValueError):
        return None


def _set_pnp_caps(key: str, value: int | None) -> None:
    with winreg.OpenKey(HIVE, key, 0, winreg.KEY_SET_VALUE) as k:
        if value is None:
            try:
                winreg.DeleteValue(k, "PnPCapabilities")
            except FileNotFoundError:
                pass
        else:
            winreg.SetValueEx(k, "PnPCapabilities", 0, winreg.REG_DWORD, int(value))


def _scheme() -> str | None:
    r = subprocess.run(["powercfg", "/getactivescheme"], capture_output=True, text=True, errors="replace",
                       creationflags=NO_WINDOW)
    m = re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", r.stdout, re.I)
    return m.group(0) if m else None


def wifi_power() -> dict | None:
    """{"scheme", "ac"}: el ahorro de energía del Wi-Fi enchufado (0 = máximo rendimiento ... 3 = máximo ahorro)."""
    scheme = _scheme()
    if not scheme:
        return None
    r = subprocess.run(["powercfg", "/query", scheme, WIFI_SUB, WIFI_SET], capture_output=True, text=True,
                       errors="replace", creationflags=NO_WINDOW)
    vals = re.findall(r":\s*0x([0-9a-f]{8})\s*$", r.stdout, re.I | re.M)
    if r.returncode or len(vals) < 2:
        return None
    return {"scheme": scheme, "ac": int(vals[-2], 16)}  # los dos últimos: corriente alterna y batería


def _laptop() -> bool:
    """¿Tiene batería? En un portátil (Modern Standby) Windows TIENE que poder apagar la tarjeta para dormir bien."""
    try:
        import native
        return bool(native.hardware().get("battery"))
    except (OSError, ImportError, AttributeError):
        return True  # si no se sabe, lo prudente: como si lo fuera (no se ofrece)


def plan(d: dict, games: list[str]) -> list[dict]:
    """Los cambios que mejorarían la red de este PC, cada uno con su valor actual (para deshacerlo)."""
    out = []
    for p in d["props"]:
        if p["value"] != "0" and "0" in (p.get("valid") or []):
            out.append({"id": f"prop:{p['adapter']}:{p['keyword']}", "kind": "prop", "adapter": p["adapter"],
                        "keyword": p["keyword"], "prev": p["value"], "to": "0",
                        "name": p.get("display") or POWER_KEYWORDS.get(p["keyword"], p["keyword"]),
                        "title": f"{p.get('display') or POWER_KEYWORDS.get(p['keyword'], p['keyword'])} ({p['adapter']})",
                        "why": "ahorro de energía de la tarjeta: provoca picos de ping al despertar el enlace"})
    # PnPCapabilities («Permitir que el equipo apague este dispositivo»): solo en sobremesa. En un portátil con Modern
    # Standby impedir que Windows apague la tarjeta gasta batería durante la suspensión.
    for p in ([] if d.get("laptop") else d["pm"]):
        if not (p["caps"] or 0) & 0x10:
            out.append({"id": f"pm:{p['adapter']}", "kind": "pm", "adapter": p["adapter"], "key": p["key"],
                        "prev": p["caps"], "to": (p["caps"] or 0) | PNP_NO_POWER_OFF,
                        "title": f"Windows puede apagar la tarjeta ({p['adapter']})",
                        "why": "si la apaga para ahorrar energía se corta la conexión (cuenta tras reiniciar)"})
    wp = d.get("wifi_power")
    if any(a.get("wifi") for a in d["adapters"]) and wp and wp["ac"] != 0:
        out.append({"id": "wifi_power", "kind": "wifi_power", "scheme": wp["scheme"], "prev": wp["ac"], "to": 0,
                    "title": "Ahorro de energía del Wi-Fi (enchufado)",
                    "why": "en modo ahorro el Wi-Fi se duerme entre paquetes: picos de 50-200 ms"})
    have = set(d.get("qos") or [])
    for g in games:
        name = QOS_PREFIX + g
        if name not in have:
            out.append({"id": f"qos:{g}", "kind": "qos", "exe": g, "name": name, "prev": None, "to": DSCP,
                        "title": f"Prioridad de red para {g}",
                        "why": "DSCP 46: en Wi-Fi sus paquetes salen antes que las descargas del PC"})
    return out


def _set(it: dict, value) -> str:
    """El PowerShell que deja `it` con `value` (el nuevo o, al deshacer, el que tenía)."""
    k = it["kind"]
    if k == "prop":
        return (f"Set-NetAdapterAdvancedProperty -Name {_q(it['adapter'])} -RegistryKeyword {_q(it['keyword'])} "
                f"-RegistryValue {_q(value)} -NoRestart:$false -ErrorAction Stop")
    if k == "qos":
        if value is None:
            return f"Remove-NetQosPolicy -Name {_q(it['name'])} -Confirm:$false -ErrorAction Stop"
        return (f"New-NetQosPolicy -Name {_q(it['name'])} -AppPathNameMatchCondition {_q(it['exe'])} "
                f"-DSCPAction {int(value)} -NetworkProfile All -Confirm:$false -ErrorAction Stop | Out-Null")
    raise ValueError(k)


def _apply_one(it: dict, value) -> str | None:
    """None si fue bien; si no, el error."""
    if it["kind"] == "wifi_power":
        rcs = [subprocess.run(["powercfg", "/setacvalueindex", it["scheme"], WIFI_SUB, WIFI_SET, str(int(value))],
                              capture_output=True, creationflags=NO_WINDOW).returncode]
        if it["scheme"] == _scheme():
            rcs.append(subprocess.run(["powercfg", "/setactive", it["scheme"]], capture_output=True,
                                      creationflags=NO_WINDOW).returncode)
        return None if not any(rcs) else f"powercfg {rcs}"
    if it["kind"] == "pm":
        try:
            _set_pnp_caps(it["key"], value)
            return None
        except OSError as e:
            return str(e)[:200]
    r = _ps(_set(it, value))
    return None if r.returncode == 0 else (r.stderr.strip().splitlines() or [f"código {r.returncode}"])[0][:200]


def online(timeout: float = 2.0) -> bool:
    for host in ONLINE_HOSTS:
        try:
            with socket.create_connection(host, timeout=timeout):
                return True
        except OSError:
            continue
    return False


def _wait_online(seconds: float) -> bool:
    """Cambiar una propiedad reinicia la tarjeta: el enlace vuelve en 2-10 s."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if online():
            return True
        time.sleep(1.5)
    return False


def _load(backup: Path) -> list[dict]:
    try:
        return list(paths.read_state(backup, []))  # con administrador, solo la copia de HKLM (paths.read_state)
    except (OSError, ValueError):
        return []


def apply(items: list[dict], backup: Path, check=online, wait=_wait_online) -> dict:
    """Guarda lo que había (se acumula: deshacer siempre vuelve al estado de antes de la primera vez), aplica y
    comprueba Internet. Si había Internet y ya no vuelve, deshace todo. Requiere Administrador."""
    was_online = check()
    prev = _load(backup)
    known = {p["id"] for p in prev}
    saved = prev + [i for i in items if i["id"] not in known]
    backup.parent.mkdir(parents=True, exist_ok=True)
    paths.write_state(backup, saved, flush=True)
    done, errors = [], []
    for it in items:
        err = _apply_one(it, it["to"])
        (errors.append({"title": it["title"], "error": err}) if err else done.append(it["title"]))
    # lo que falló no hay que deshacerlo: se quita de la copia para que «Restablecer» no lo toque
    failed = {it["id"] for it in items if any(e["title"] == it["title"] for e in errors)}
    if failed:
        paths.write_state(backup, [s for s in saved if s["id"] not in failed], flush=True)
    if was_online and done and not wait(30):
        back = undo(backup)
        return {"ok": False, "reverted": True, "done": [], "errors": errors, "restored": back["restored"]}
    return {"ok": not errors, "reverted": False, "done": done, "errors": errors}


def undo(backup: Path) -> dict:
    """Vuelve cada ajuste al valor que tenía antes de que ZDGE lo tocara y borra la copia."""
    restored, errors = [], []
    for it in reversed(_load(backup)):
        err = _apply_one(it, it["prev"])
        (errors.append({"title": it["title"], "error": err}) if err else restored.append(it["title"]))
    if errors:  # lo que no se pudo devolver se queda en la copia para volver a intentarlo
        keep = [it for it in _load(backup) if any(e["title"] == it["title"] for e in errors)]
        paths.write_state(backup, keep, flush=True)
    else:
        paths.drop_state(backup)
    return {"ok": not errors, "restored": restored, "errors": errors}


def undo_kind(backup: Path, kind: str) -> list[str]:
    """Deshace solo los ajustes de un tipo (p. ej. "pm" en un portátil) y deja el resto en la copia."""
    items = _load(backup)
    mine, rest = [i for i in items if i.get("kind") == kind], [i for i in items if i.get("kind") != kind]
    if not mine:
        return []
    done, failed = [], []
    for it in reversed(mine):
        (failed if _apply_one(it, it["prev"]) else done).append(it)
    keep = rest + failed
    if keep:
        paths.write_state(backup, keep, flush=True)
    else:
        paths.drop_state(backup)
    return [it.get("title", "") for it in done]


def played_games(sessions: Path, limit: int = 30) -> list[str]:
    """Los ejecutables de los juegos con partidas registradas, del más reciente al más antiguo."""
    seen: list[str] = []
    try:
        lines = sessions.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for line in reversed(lines):
        try:
            g = json.loads(line).get("game")
        except ValueError:
            continue
        if g and g.lower().endswith(".exe") and g not in seen and re.fullmatch(r"[\w .()+&'-]+\.exe", g, re.I):
            seen.append(g)
        if len(seen) >= limit:
            break
    return seen
