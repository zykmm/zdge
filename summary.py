"""Resumen de la partida en una notificación de Windows, en cuanto cierras el juego: mientras juegas no abres ZDGE,
así que lo importante tiene que llegarte solo. Tres líneas: cuántos FPS, si fue mejor o peor que la vez anterior y qué
te limitó (lo único accionable). Se silencia en Configuración › Notificaciones › ZDGE, como cualquier app."""
import json
import os
import subprocess
import winreg
from pathlib import Path
from xml.sax.saxutils import escape

AUMID = "ZDGE.GameMode"
PRETTY = {"fortniteclient": "Fortnite", "valorant": "Valorant", "left4dead2": "Left 4 Dead 2", "javaw": "Minecraft",
          "cs2": "Counter-Strike 2", "r5apex": "Apex Legends", "overwatch": "Overwatch 2",
          "rocketleague": "Rocket League", "project8": "Deadlock", "deadlock": "Deadlock"}
SAME_PCT = 3  # menos que esto entre dos partidas es ruido (otro mapa, otra gente)


def pretty(exe: str) -> str:
    base = exe.rsplit(".", 1)[0].replace("-Win64-Shipping", "").replace("_", " ")
    return PRETTY.get(base.lower().replace(" ", ""), base)


def lang() -> str:
    """El idioma que elegiste en la ventana de ZDGE; si nunca lo cambiaste, el de Windows."""
    with_pref = Path(os.environ.get("LOCALAPPDATA", "")) / "ZDGE" / "lang"
    try:
        return "en" if with_pref.read_text(encoding="utf-8").strip() == "en" else "es"
    except OSError:
        import ctypes
        return "es" if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x0A else "en"


def previous(sessions: Path, entry: dict) -> dict | None:
    """La última partida válida del mismo juego antes de esta."""
    try:
        lines = sessions.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        m = r.get("metrics") or {}
        if (r.get("game") == entry.get("game") and (r.get("ts"), r.get("csv")) != (entry.get("ts"), entry.get("csv"))
                and m.get("valid") and m.get("avg_fps")):
            return r
    return None


def text(entry: dict, prev: dict | None, lg: str = "es") -> tuple[str, list[str]] | None:
    """(título, líneas) o None si la partida no da para un resumen (sin FPS o demasiado corta)."""
    m = entry.get("metrics") or {}
    if not m.get("avg_fps") or not m.get("valid"):
        return None
    es = lg == "es"
    title = f"{pretty(entry['game'])} · {round(m.get('seconds', 0) / 60) or entry.get('minutes', 0):.0f} min"
    stut = f"{m.get('stutter_per_min', 0):.1f}"
    lines = [f"{m['avg_fps']:.0f} FPS de media · peores momentos {m.get('p1_low', 0):.0f} · "
             f"{stut.replace('.', ',')} tirones/min" if es else
             f"{m['avg_fps']:.0f} FPS average · worst moments {m.get('p1_low', 0):.0f} · {stut} stutters/min"]
    pm = (prev or {}).get("metrics") or {}
    if pm.get("avg_fps"):
        d = round(100 * (m["avg_fps"] - pm["avg_fps"]) / pm["avg_fps"])
        if abs(d) < SAME_PCT:
            lines.append("Igual que tu partida anterior." if es else "Same as your previous match.")
        else:
            lines.append((f"{d:+d} % frente a tu partida anterior" if es else f"{d:+d}% vs your previous match")
                         + ("" if d > 0 else (": abre ZDGE › Sesiones para ver por qué." if es
                                              else ": open ZDGE › Sessions to see why.")))
    lines.append(limit(m, es))
    return title, [x for x in lines if x][:3]


def limit(m: dict, es: bool) -> str:
    """Qué te limitó, dicho de forma que sepas qué hacer (o que no hay nada que hacer)."""
    pace = m.get("pacing") or {}
    neck = pace.get("bottleneck") or {}
    culprits = [c.get("name") for c in m.get("culprits") or [] if c.get("name")]
    if culprits:
        return (f"Los tirones coincidieron con {culprits[0]}." if es else f"Stutters lined up with {culprits[0]}.")
    if pace.get("cap") and abs(m.get("avg_fps", 0) - pace["cap"]) <= 0.05 * pace["cap"]:
        return (f"Fuiste a tu límite de {pace['cap']} FPS: el PC tenía margen." if es else
                f"You were at your {pace['cap']} FPS cap: the PC had headroom.")
    cpu, gpu = neck.get("cpu_ceiling"), neck.get("gpu_ceiling")
    if cpu and gpu:
        if 100 - neck.get("gpu_bound_pct", 0) >= 50:
            return (f"Te limitó el procesador: la gráfica podía dar ~{gpu} FPS." if es else
                    f"The processor held you back: the graphics card could do ~{gpu} FPS.")
        return (f"Te limitó la gráfica: el procesador podía dar ~{cpu} FPS." if es else
                f"The graphics card held you back: the processor could do ~{cpu} FPS.")
    return ""


def register(icon: Path | None) -> None:
    """Identidad de la notificación (nombre e icono) sin acceso directo: AppUserModelId en HKCU."""
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\AppUserModelId\{AUMID}") as k:
        winreg.SetValueEx(k, "DisplayName", 0, winreg.REG_SZ, "ZDGE")
        if icon and icon.is_file():
            winreg.SetValueEx(k, "IconUri", 0, winreg.REG_SZ, str(icon))


def toast_xml(title: str, lines: list[str]) -> str:
    body = "".join(f"<text>{escape(x)}</text>" for x in lines[:3])
    return (f'<toast><visual><binding template="ToastGeneric"><text>{escape(title)}</text>{body}</binding></visual>'
            f'<audio silent="true"/></toast>')


def show(title: str, lines: list[str], icon: Path | None = None) -> bool:
    """La notificación, sin ventanas: PowerShell oculto con las clases de Windows (WinRT)."""
    register(icon)
    xml = toast_xml(title, lines).replace("'", "''")
    ps = ("[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null;"
          "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null;"
          f"$x = New-Object Windows.Data.Xml.Dom.XmlDocument; $x.LoadXml('{xml}');"
          f"[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{AUMID}')"
          ".Show([Windows.UI.Notifications.ToastNotification]::new($x))")
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", ps],
                       capture_output=True, timeout=20, creationflags=subprocess.CREATE_NO_WINDOW)
    return r.returncode == 0


def notify_session(entry: dict, sessions: Path, root: Path) -> bool:
    if os.environ.get("ZDGE_NO_TOAST"):
        return False
    msg = text(entry, previous(sessions, entry), lang())
    icon = next((i for i in (root / "icon.png", root / "native" / "ui" / "img" / "icon.png") if i.is_file()), None)
    return bool(msg) and show(*msg, icon=icon)
