"""Diagnóstico de causas que NO son "programas en segundo plano" y que un optimizador típico ignora:
hardware mal configurado, seguridad por virtualización, antitrampas en kernel, caché de shaders,
timer global, modo de render del juego, throttling y tweaks previos sin medir."""
import json
import os
import re
import shutil
import subprocess
import time
import winreg
from pathlib import Path

import psutil

import audit
import native

CRIT, WARN, INFO, OK = "CRÍTICO", "AVISO", "INFO", "OK"
LOCAL = Path(os.environ.get("LOCALAPPDATA", ""))
KERNEL_ANTICHEATS = {"vgk": "Riot Vanguard", "FACEIT": "FACEIT", "EasyAntiCheat_EOSSys": "EAC (EOS)",
                     "BEDaisy": "BattlEye", "mhyprot3": "miHoYo", "ACE-BASE": "ACE (Tencent)"}

_CIM = r"""
$o = @{}
$o.dimms = @(Get-CimInstance Win32_PhysicalMemory | Select-Object Speed,ConfiguredClockSpeed,Capacity,DeviceLocator)
$o.slots = (Get-CimInstance Win32_PhysicalMemoryArray | Measure-Object MemoryDevices -Sum).Sum
$dg = Get-CimInstance -Namespace root\Microsoft\Windows\DeviceGuard -ClassName Win32_DeviceGuard -ErrorAction SilentlyContinue
$o.vbs = $dg.VirtualizationBasedSecurityStatus; $o.vbs_running = @($dg.SecurityServicesRunning)
$o.power = (powercfg /getactivescheme) -join ''
$o | ConvertTo-Json -Depth 4 -Compress
"""


def _reg(hive, path, name):
    try:
        with winreg.OpenKey(hive, path) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def _dir_mb(p: Path) -> int:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) // 2**20 if p.exists() else 0


def checks(noise_scan=None) -> list[tuple[str, str, str]]:
    """[(severidad, título, explicación)]. `noise_scan`: resultado de noise.Prober.scan() (opcional)."""
    R = []
    cim = json.loads(audit._run("powershell", "-NoProfile", "-Command", _CIM).stdout or "{}")

    # --- memoria: canales y XMP/EXPO
    dimms = cim.get("dimms") or []
    if len(dimms) == 1 and (cim.get("slots") or 0) >= 2:
        R.append((CRIT, "RAM en un solo canal",
                  f"1 módulo de {int(dimms[0]['Capacity']) // 2**30} GB en {cim['slots']} ranuras. Con un solo DIMM el "
                  "controlador de memoria pierde la mitad del ancho de banda. En las pruebas publicadas la media de FPS "
                  "cambia pocos %, pero los peores frames hasta un ~11 % (PCGH): justo lo que se nota en un juego CPU-bound. "
                  "Un 2º módulo idéntico en la ranura que indique el manual (normalmente A2+B2) es la mejora de hardware "
                  "más barata; verifica la ganancia con `zdge bench`."))
    for d in dimms:
        if d.get("ConfiguredClockSpeed") and d.get("Speed") and d["ConfiguredClockSpeed"] < d["Speed"]:
            R.append((CRIT, "XMP/EXPO desactivado",
                      f"{d['DeviceLocator']}: corre a {d['ConfiguredClockSpeed']} MT/s, el módulo soporta {d['Speed']}. "
                      "Una actualización de BIOS o un reset de CMOS lo apaga en silencio: típica caída 'misteriosa'."))

    # --- VBS / HVCI / antitrampas de kernel
    if cim.get("vbs") == 2:
        hvci = 2 in (cim.get("vbs_running") or [])
        R.append((WARN, f"VBS en ejecución{' + HVCI' if hvci else ''}",
                  "El hipervisor está cargado bajo Windows. Cuesta del orden de 0-10 % en juegos CPU-bound (más con "
                  "HVCI sin MBEC). Puede haberlo activado una actualización o un antitrampas (Vanguard On-Demand lo exige). "
                  "Mídelo con `zdge bench` antes de decidir: desactivarlo baja la seguridad."))
    svcs = audit.read_services()
    for name, label in KERNEL_ANTICHEATS.items():
        s = svcs.get(name)
        if s and s["start"] <= 1:
            R.append((WARN, f"Antitrampas en kernel desde el arranque: {label}",
                      f"El driver '{name}' carga en el boot (Start={s['start']}) y vive en ring 0 aunque no juegues a su juego. "
                      "Si no lo usas a diario, desinstalarlo/ponerlo bajo demanda es la prueba A/B más barata."))

    # --- timer
    worst, best, cur = native.timer_resolution_ms()
    glob = _reg(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\kernel",
                "GlobalTimerResolutionRequests")
    if cur < 1.0 and glob == 1:
        R.append((WARN, f"Timer global fijado a {cur} ms (GlobalTimerResolutionRequests=1)",
                  "Con el timer global, TODOS los procesos que esperan con Sleep/timeouts despiertan hasta 32x más "
                  "a menudo: más cambios de contexto y más ruido en los núcleos del juego. Puede ayudar al frame pacing "
                  "o empeorarlo; nadie lo sabe sin medir. Compara `zdge noise` con y sin el holder activo."))

    # --- caché de shaders
    dx, d3d = _dir_mb(LOCAL / "NVIDIA/DXCache"), _dir_mb(LOCAL / "D3DSCache")
    if dx > 3000:
        R.append((WARN, f"Caché de shaders NVIDIA casi llena ({dx} MB)",
                  "Al llegar al límite el driver expulsa shaders viejos y los recompila en partida (tirones que "
                  "empeoran con los meses y con cada juego nuevo que instalas). Panel NVIDIA -> Tamaño de caché de "
                  "sombreadores -> 10 GB o Ilimitado."))
    R.append((INFO, "Cachés de shaders", f"NVIDIA DXCache {dx} MB · D3DSCache {d3d} MB"))

    # --- juego
    ini = LOCAL / "FortniteGame/Saved/Config/WindowsClient/GameUserSettings.ini"
    if ini.exists():
        txt = ini.read_text(encoding="utf-8", errors="replace")
        rhi = re.search(r"PreferredFeatureLevel=(\w+)", txt)
        if rhi and rhi.group(1).lower() == "es31":
            R.append((INFO, "Fortnite en modo Rendimiento (es31)",
                      "Renderer ligero: el límite es CPU + latencia/ancho de banda de RAM, no la GPU. Por eso el ruido "
                      "del SO y la RAM en un canal pesan tanto aquí, y por eso una RTX 5060 no sube los FPS."))
        if m := re.search(r"^FrameRateLimit=([\d.]+)", txt, re.M):  # no FrontendFrameRateLimit (el del menú)
            R.append((INFO, "Límite de FPS", "sin límite" if float(m.group(1)) == 0 else f"{float(m.group(1)):.0f} FPS"))

    # --- energía y throttling
    if cim.get("power"):
        R.append((INFO, "Plan de energía", cim["power"].split("(")[-1].rstrip(")")))
    pc = native.PerfCounters(r"\Processor Information(_Total)\% Performance Limit")
    time.sleep(0.5)
    lim = pc.read().get(r"\Processor Information(_Total)\% Performance Limit", 100)
    if lim < 100:
        R.append((CRIT, f"CPU limitada al {lim:.0f} % ahora mismo",
                  "Térmica/energía. Polvo en 3-4 meses = misma curva que tu caída de FPS. `zdge watch` registra el mínimo "
                  "de cada partida."))

    # --- disco, uptime
    du = shutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\")
    if du.free / du.total < 0.15:
        R.append((WARN, "Disco del sistema casi lleno", f"{du.free // 2**30} GB libres: pagefile y streaming de assets sufren."))

    # --- tweaks que se contradicen con el aislamiento o se deshicieron solos
    if _reg(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Power\PowerThrottling", "PowerThrottlingOff") == 1:
        R.append((WARN, "PowerThrottlingOff=1: EcoQoS apagado en todo el sistema",
                  "Los navegadores ponen sus pestañas de fondo en EcoQoS para que el scheduler las mande a los núcleos E. "
                  "Con este tweak eso deja de pasar y el aislamiento EcoQoS de `watch` queda anulado: el ruido de Brave "
                  "puede caer en los núcleos del juego. Quítalo con `python zdge.py fix --apply` (reversible), reinicia "
                  "y compara `zdge noise`."))
    ifeo = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Image File Execution Options"
    risky = [n for n in ("svchost.exe", "csrss.exe", "dwm.exe", "audiodg.exe", "lsass.exe", "ShellExperienceHost.exe",
                         "explorer.exe") if _reg(winreg.HKEY_LOCAL_MACHINE, rf"{ifeo}\{n}\PerfOptions", "CpuPriorityClass")]
    if risky:
        R.append((WARN, f"Prioridad fija por IFEO en procesos del sistema: {', '.join(risky)}",
                  "Se aplica a TODAS sus instancias para siempre (en svchost: red, audio, entrada, Windows Update). "
                  "Puede causar latencias raras que ninguna herramienta atribuye. `python zdge.py fix --apply` lo quita "
                  "con copia de seguridad (`--undo` lo devuelve)."))
    if cim.get("vbs") == 2 and _reg(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\DeviceGuard",
                                    "EnableVirtualizationBasedSecurity") == 0:
        R.append((WARN, "Deriva: VBS desactivado en el registro pero en ejecución",
                  "Algo lo volvió a encender (hipervisor por Hyper-V/VMP/WSL/Sandbox, un antitrampas o una actualización). "
                  "Es el patrón de la degradación con los meses: los tweaks no 'se quedan'. `zdge history` registra la deriva "
                  "por sesión; `audit` la muestra contra la línea base."))

    # --- tweaks previos sin medir
    for d in Path(os.environ.get("ProgramData", r"C:\ProgramData")).glob("*Tweak*"):
        R.append((WARN, f"Tweaks previos detectados: {d}",
                  "Se aplicaron ajustes en bloque sin benchmark. Cualquiera puede ser parte de la caída. Usa "
                  "`zdge bench A.csv B.csv` aplicándolos/revirtiéndolos de uno en uno."))

    # --- ruido del SO en los núcleos del juego
    if noise_scan:
        worst_cpu = max(noise_scan, key=lambda r: r["noise_pct"])
        sev = CRIT if worst_cpu["noise_pct"] > 2 else WARN if worst_cpu["noise_pct"] > 0.5 else OK
        R.append((sev, f"Ruido del SO en núcleos del juego: peor CPU {worst_cpu['cpu']} = {worst_cpu['noise_pct']:.2f} %",
                  f"hueco máx {worst_cpu['max_us']:.0f} µs (un frame a 300 FPS dura 3333 µs). `zdge blame` busca al culpable."))

    R.append((INFO, "RAM total / en uso", f"{psutil.virtual_memory().total // 2**30} GB / {psutil.virtual_memory().percent:.0f} %"))
    order = {CRIT: 0, WARN: 1, INFO: 2, OK: 3}
    return sorted(R, key=lambda r: order[r[0]])


def render(results) -> str:
    return "\n\n".join(f"[{sev}] {title}\n    {body}" for sev, title, body in results)
