"""Lo que ZDGE ya no hace (auditoría del 15/12/2026) y cómo deshace lo que dejó una versión anterior. GPL-3.0-only.

Se quitaron porque cambiaban Windows de forma permanente sin ninguna ganancia medida, o con riesgo:
  · la prioridad del juego al abrirlo (IFEO PerfOptions): persistía fuera de la partida y contaminaba el modo
    comparación; los antivirus vigilan esas escrituras;
  · GlobalTimerResolutionRequests: cualquier app que pidiera 1 ms lo imponía a todo el sistema, para siempre;
  · fijar las interrupciones de USB, red y audio a una CPU, y la prueba de la GPU (2 partidas y un 3 %: ruido);
  · PnPCapabilities en portátiles: sin poder apagar la tarjeta de red, la suspensión gasta batería;
  · los cambios de TODO el PC para ver el overlay: encender MPO (revivía los parpadeos de quien lo apagó) y el FSE
    global.

Al arrancar, el motor con administrador deshace lo que una versión anterior apuntó en sus diarios de confianza
(paths.read_state: solo lo que ZDGE escribió). Cada diario se borra al terminar, así que pasa una vez. Lo que pide
reiniciar se apunta en data/retired.json para que la app lo diga."""
from __future__ import annotations

import contextlib
import json
import time
from pathlib import Path

import native
import paths


def _ifeo(data: Path) -> bool:
    log = data / "ifeo.json"
    if not paths.state_exists(log):
        return False
    mine = paths.read_state(log, []) or []
    for exe in mine:
        # solo un nombre de .exe, y solo si sigue con la prioridad que puso ZDGE (si alguien la cambió, es suya)
        if isinstance(exe, str) and exe.lower().endswith(".exe") and "\\" not in exe and "/" not in exe \
                and native.ifeo_get(exe) == native.IFEO_ABOVE_NORMAL:
            native.ifeo_priority(exe, None)
    paths.drop_state(log)
    return bool(mine)


def _timer(data: Path) -> bool:
    """timer.json no es un diario de HKLM, pero lo único que decide aquí es APAGAR lo que ZDGE encendió."""
    f = data / "timer.json"
    try:
        saved = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(saved, dict) or "global_prev" not in saved:
        return False
    prev, changed = saved.pop("global_prev"), False
    if native.timer_global() and not prev:  # lo encendió ZDGE (antes estaba apagado o sin poner)
        native.set_timer_global(None if prev is None else False)
        changed = True
    if saved.get("ms"):
        f.write_text(json.dumps(saved), encoding="utf-8")  # la resolución durante la partida se queda
    else:
        f.unlink(missing_ok=True)
    return changed


def _irq(data: Path) -> bool:
    import irq
    back, tune = data / "irq_backup.json", data / "irq_tune.json"
    names = irq.undo(back) if paths.state_exists(back) else []
    paths.drop_state(tune)
    return bool(names)


def _pnp(data: Path) -> bool:
    import netopt
    back = data / "net_backup.json"
    if not paths.state_exists(back) or not native.hardware().get("battery"):
        return False
    return bool(netopt.undo_kind(back, "pm"))


def _overlay(data: Path) -> bool:
    import overlayfix
    if not paths.state_exists(data / "overlay_fixes.json"):
        return False
    return bool(overlayfix.undo_global(data))


STEPS = (("ifeo", "prioridad al abrir los juegos (IFEO)", _ifeo, False),
         ("timer", "GlobalTimerResolutionRequests", _timer, True),
         ("irq", "interrupciones fijadas a una CPU", _irq, True),
         ("pnp", "Windows ya puede apagar la tarjeta de red del portátil", _pnp, True),
         ("overlay", "MPO y pantalla completa de todo el PC como estaban", _overlay, True))


CONFIG_STEP = 1  # sube si hace falta otro arreglo de una vez sobre config.json


def upgrade_config(cfg_path: Path | None) -> bool:
    """Una vez por config.json (marca "_retired"): lo que la versión anterior dejó por defecto y ya no se hace.
    · light_mode "on": la interfaz lo escribía para todos (el interruptor «Más a fondo» venía encendido). Pasa a
      "auto": solo los PCs modestos. Quien lo quiera en todos lo vuelve a encender en Modo juego.
    · purge_standby y sus umbrales: vaciar la lista Standby ya no existe.
    · SysMain en hibernate_aggressive: ya no se para (el motor lo filtra igual; esto solo limpia el archivo).
    No necesita administrador: es el archivo de ajustes del usuario."""
    if not cfg_path:
        return False
    try:
        raw = Path(cfg_path).read_text(encoding="utf-8-sig")
        cfg = json.loads(raw)
    except (OSError, ValueError):
        return False
    if not isinstance(cfg, dict) or int(cfg.get("_retired") or 0) >= CONFIG_STEP:
        return False
    if cfg.get("light_mode") == "on":
        cfg["light_mode"] = "auto"
        cfg["aggressive_services"] = False
    for k in ("purge_standby", "standby_list_mb", "standby_free_below_mb"):
        cfg.pop(k, None)
    if isinstance(cfg.get("hibernate_aggressive"), list):
        cfg["hibernate_aggressive"] = [s for s in cfg["hibernate_aggressive"] if str(s).lower() != "sysmain"]
    cfg["_retired"] = CONFIG_STEP
    with contextlib.suppress(OSError):
        tmp = Path(cfg_path).with_suffix(".tmp")
        tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(cfg_path)
        print("[retire] config.json: «Más a fondo» pasa a automático (solo PCs modestos); sin «Liberar RAM» ni SysMain")
        return True
    return False


def run(data: Path) -> list[str]:
    """Deshace lo que dejaron las funciones quitadas. Solo con administrador. Devuelve lo que deshizo."""
    if not native.is_admin():
        return []
    done, reboot = [], False
    for key, what, fn, needs_reboot in STEPS:
        try:
            if fn(data):
                done.append(key)
                reboot = reboot or needs_reboot
                print(f"[retire] Deshecho de una versión anterior: {what}")
        except paths.Untrusted as e:
            print(f"[retire] {e}")
        except Exception as e:  # una cosa que falle no impide deshacer las demás; se reintenta en el próximo arranque
            print(f"[retire] No se pudo deshacer {what}: {e!r}")
    if done:
        with contextlib.suppress(OSError, ValueError):
            paths.atomic_json(data / "retired.json", {"t": time.time(), "done": done, "reboot": reboot})
    return done
