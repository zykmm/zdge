"""Reglas por juego (config "game_rules": {"fortniteclient-win64-shipping.exe": {"p_cores": false, ...}}).

Solo cambia lo que la regla nombra; el resto sigue los ajustes generales. Claves:
  off       Game Mode apagado en este juego: solo se miden sus FPS, no se toca nada (el interruptor de Inicio)
  p_cores   apartar las demás apps a los núcleos lentos
  services  pausar servicios de Windows (y el modo «Más a fondo», si está encendido en general)
  priority  prioridad alta al juego (lo abre: solo para juegos sin antitrampas)
  freeze    congelar las apps de «Pausar mientras juegas»
GPL-3.0-only."""
from __future__ import annotations

KEYS = ("off", "p_cores", "services", "priority", "freeze")


def clean(rules) -> dict:
    """Lo que la interfaz manda -> {exe en minúsculas: {clave: bool}}; descarta lo que no es una regla válida."""
    out = {}
    if not isinstance(rules, dict):
        return out
    for exe, r in rules.items():
        if not isinstance(exe, str) or not exe.lower().endswith(".exe") or not isinstance(r, dict):
            continue
        r = {k: bool(v) for k, v in r.items() if k in KEYS and isinstance(v, bool)}
        if r:
            out[exe.lower()] = r
    return out


def apply(cfg: dict, exe: str, safe_services) -> tuple[dict, dict]:
    """(cfg para esta partida, la regla aplicada). cfg no se modifica."""
    rule = clean(cfg.get("game_rules")).get(exe.lower(), {})
    if not rule:
        return cfg, {}
    if rule.get("off"):
        import compare  # solo aquí: rules no carga nada más
        return compare.measure_only_cfg(cfg), rule
    c = dict(cfg)
    if "p_cores" in rule:
        c["isolate"] = rule["p_cores"]
    if "services" in rule:
        if not rule["services"]:
            c.update(hibernate_services=[], hibernate_aggressive=[], aggressive_services=False, light_mode="off",
                     reactive_services=[])
        elif not c.get("hibernate_services"):
            c["hibernate_services"] = list(safe_services)
    if "priority" in rule:
        touch = [t for t in c.get("touch_game", []) if t.lower() != exe.lower()]
        c["touch_game"] = touch + [exe] if rule["priority"] else touch
    if "freeze" in rule and not rule["freeze"]:
        c["suspend"] = []
    return c, rule
