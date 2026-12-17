"""Lo que dura más que una partida: adoptar los diarios de versiones anteriores al instalar y deshacerlo todo al desinstalar. Parte de zdge (que lo reexporta): lo compartido se usa como srv.X. GPL-3.0-only."""
import json
import native
import paths

class _Srv:
    """zdge, al usarlo (no al importar): así no hay ciclo de importación y los parches de las pruebas a zdge.X se ven."""

    def __getattr__(self, name):
        import zdge
        return getattr(zdge, name)


srv = _Srv()


def _legacy_validators() -> dict:
    """Cada diario de antes de 1.3.3 (solo archivo, sin original en HKLM) y qué entradas suyas se aceptan: solo las
    que ese módulo escribe de verdad. Lo demás se descarta al adoptarlo."""
    import re as _re

    import fixes as fx
    import irq
    import netopt
    from light import wakeable_services
    exe = _re.compile(r"[^\\/:*?\"<>|\x00-\x1f]{1,255}\.exe", _re.I)
    guid = _re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", _re.I)

    def lst(f):
        return lambda v: [x for x in v if isinstance(x, dict) and f(x)] if isinstance(v, list) else []

    def net(it):
        k = it.get("kind")
        if k == "pm":
            return str(it.get("key", "")).upper().startswith(netopt.NET_CLASS.upper() + "\\")
        if k == "wifi_power":
            return bool(guid.fullmatch(str(it.get("scheme", ""))))
        return k in ("prop", "qos") and all(isinstance(it.get(n, ""), str) for n in ("adapter", "keyword", "name", "exe"))

    def overlay(v):
        ok_ops = {"nv", "fso", "fso_global", "windowed"}
        out = {}
        for key, fx_ in (v.items() if isinstance(v, dict) else []):
            if key == "_mpo" and isinstance(fx_, dict):
                out[key] = {"old": fx_.get("old") if isinstance(fx_.get("old"), int) else None, "t": fx_.get("t")}
            elif isinstance(fx_, dict) and exe.fullmatch(str(key)):
                ops = [o for o in fx_.get("ops") or [] if isinstance(o, dict) and o.get("op") in ok_ops
                       and o.get("where", "HKCU") in ("HKCU", "HKLM")]
                out[key] = {**fx_, "ops": ops}
        return out

    def present(v):
        return {k: e for k, e in (v.items() if isinstance(v, dict) else [])
                if exe.fullmatch(str(k)) and isinstance(e, dict)
                and (not e.get("path") or str(e["path"]).lower().endswith(".exe"))}

    return {
        "fixes_backup.json": lst(lambda it: str(it.get("path", "")).startswith((fx.IFEO + "\\", fx.PT_KEY))),
        "irq_backup.json": lst(lambda it: str(it.get("path", "")).upper().startswith(irq.ENUM.upper() + "\\")),
        "net_backup.json": lst(net),
        "overlay_fixes.json": overlay,
        "present.json": present,
        "ifeo.json": lambda v: [x for x in v if isinstance(x, str) and exe.fullmatch(x)] if isinstance(v, list) else [],
        # los de la partida en curso: si el motor anterior, al pararse para actualizar, no pudo devolverlo todo (un
        # servicio que no arrancó), el nuevo lo sigue intentando. Solo servicios que ZDGE puede pausar (los de sus
        # listas y de terceros): reanudar uno de esos es devolverlo a lo normal, nunca otra cosa.
        "hibernated_services.json": lambda v: wakeable_services(v) if isinstance(v, list) else [],
        "power_mode.json": lambda v: ({"prev": v["prev"]} if isinstance(v, dict) and guid.fullmatch(str(v.get("prev", "")))
                                      else {}),
    }


def adopt_legacy_journals() -> list[str]:
    """Al instalar con administrador (quien instala acaba de dar permiso): los diarios que dejó una versión anterior
    solo como archivo pasan a HKLM, filtrados, para que el motor nuevo pueda seguir deshaciendo lo de antes. Una vez:
    lo que ya tiene original en HKLM no se toca."""
    if not native.is_admin():
        return []
    done = []
    for name, keep in srv._legacy_validators().items():
        f = srv.DATA / name
        if not f.is_file() or paths._state_get(f) is not None:
            continue
        try:
            v = keep(json.loads(f.read_text(encoding="utf-8-sig")))
        except (OSError, ValueError):
            continue
        if v:
            paths.write_state(f, v, flush=True)
            done.append(name)
        else:
            paths.set_aside_untrusted(f)
    return done


def undo_persistent() -> list[str]:
    """Desinstalar no deja nada de ZDGE en el sistema: deshace también lo que dura más que una partida (arreglos del
    overlay, red, ajustes de Windows, interrupciones de la GPU y la GPU preferida de los portátiles). Cada cosa sale
    de su diario de confianza (paths.read_state): solo se deshace lo que ZDGE apuntó."""
    out = []

    def step(what: str, fn) -> None:
        try:
            if fn():
                out.append(f"Deshecho: {what}")
        except paths.Untrusted as e:
            out.append(f"Sin tocar: {e}")
        except Exception as e:  # una cosa que falle no impide deshacer las demás
            out.append(f"No se pudo deshacer {what}: {e}")

    import overlayfix

    def overlays():
        applied = paths.read_state(srv.DATA / "overlay_fixes.json", {}) or {}
        for exe in list(applied):
            overlayfix.undo(srv.DATA, exe)
        paths.drop_state(srv.DATA / "overlay_fixes.json")
        return bool(applied)

    def gpu_prefs():
        mine = paths.read_state(srv.DATA / "gpu_prefs.json", []) or []
        for exe in mine:
            native.unprefer_gpu(exe)
        paths.drop_state(srv.DATA / "gpu_prefs.json")
        return bool(mine)

    step("ver el overlay encima de los juegos", overlays)
    step("GPU preferida de los juegos", gpu_prefs)
    if native.is_admin():
        import fixes as fx
        import irq
        import netopt
        step("ajustes de red", lambda: paths.state_exists(srv.NET_BACKUP) and netopt.undo(srv.NET_BACKUP)["restored"])
        step("ajustes de Windows", lambda: paths.state_exists(srv.FIX_BACKUP) and fx.undo(srv.FIX_BACKUP))
        step("interrupciones de la GPU", lambda: paths.state_exists(srv.IRQ_BACKUP) and irq.undo(srv.IRQ_BACKUP))
        paths.drop_state(srv.IRQ_TUNE)
    return out
