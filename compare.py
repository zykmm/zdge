"""Comparar con y sin ZDGE en tus partidas de verdad (config "compare": true).

Partida a partida, en cada juego, el motor alterna:
  · "on":  Game Mode completo (como siempre).
  · "off": solo mide los FPS (PresentMon/ETW como siempre); no aparta apps, no para servicios, no toca la energía,
           el reloj de Windows, la RAM ni la prioridad. Es el PC tal cual, medido igual.
Una partida que no cuenta (menos de MIN_MINUTES o sin FPS medidos) se repite con la misma condición. El resultado
compara las medias por partida (la unidad es la partida, no el fotograma) con un intervalo de confianza del 95 %
de Welch: con pocas partidas el intervalo es ancho y se dice. Cada partida cambia de mapa, jugadores y escena, así
que hacen falta varias de cada. GPL-3.0-only."""
from __future__ import annotations

import json
import math
import statistics
from pathlib import Path

MIN_MINUTES = 5.0
# lo que la condición "off" apaga: todo lo que Game Mode cambia; la medición se queda
MEASURE_ONLY = {"isolate": False, "suspend": [], "hibernate_services": [], "hibernate_aggressive": [],
                "aggressive_services": False, "light_mode": "off", "reactive_services": [], "purge_standby": False,
                "touch_game": [], "windows_background": [], "confine": [], "measure_only": True}


def _rows(sessions: Path, game: str) -> list[dict]:
    out = []
    try:
        text = sessions.read_text(encoding="utf-8")
    except OSError:
        return out
    for line in text.splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict) and str(r.get("game", "")).lower() == game.lower() and r.get("ab") in ("on", "off"):
            out.append(r)
    return out


def counts(r: dict) -> bool:
    m = r.get("metrics") or {}
    return float(r.get("minutes") or 0) >= MIN_MINUTES and bool(m.get("avg_fps")) and m.get("valid", True) is not False


def next_condition(sessions: Path, game: str) -> str:
    """La condición de la próxima partida de `game`: la contraria de la última que contó; si la última no contó
    (corta o sin FPS), la misma otra vez. La primera, "off": así la referencia sin ZDGE existe cuanto antes."""
    rows = _rows(sessions, game)
    if not rows:
        return "off"
    last = rows[-1]
    if not counts(last):
        return last["ab"]
    return "on" if last["ab"] == "off" else "off"


def measure_only_cfg(cfg: dict) -> dict:
    return {**cfg, **MEASURE_ONLY}


def _ci(a: list[float], b: list[float]) -> tuple[float, float] | None:
    """IC 95 % de Welch para media(a) - media(b). None con menos de 2 partidas en algún lado."""
    if len(a) < 2 or len(b) < 2:
        return None
    va, vb = statistics.variance(a) / len(a), statistics.variance(b) / len(b)
    se = math.sqrt(va + vb)
    if se == 0:
        return (0.0, 0.0)
    df = (va + vb) ** 2 / ((va ** 2) / (len(a) - 1) + (vb ** 2) / (len(b) - 1))
    # t de Student al 97,5 % (aproximación de Cornish-Fisher; suficiente para un intervalo orientativo)
    z = 1.959964
    t = z + (z ** 3 + z) / (4 * df) + (5 * z ** 5 + 16 * z ** 3 + 3 * z) / (96 * df ** 2)
    d = statistics.mean(a) - statistics.mean(b)
    return (d - t * se, d + t * se)


def results(sessions: Path, game: str) -> dict:
    """{"on": {...}, "off": {...}, "diff": {...}} con las partidas que cuentan. Medias ponderadas por partida."""
    rows = [r for r in _rows(sessions, game) if counts(r)]
    out: dict = {"game": game, "n_on": 0, "n_off": 0}
    groups = {k: [r for r in rows if r["ab"] == k] for k in ("on", "off")}
    for k, g in groups.items():
        out[f"n_{k}"] = len(g)
        if g:
            ms = [r["metrics"] for r in g]
            out[k] = {"avg": statistics.mean(m["avg_fps"] for m in ms),
                      "p1": statistics.mean(m.get("p1_low") or 0 for m in ms),
                      "stutter": statistics.mean(m.get("stutter_per_min") or 0 for m in ms)}
    if groups["on"] and groups["off"]:
        diff = {}
        for key, field in (("avg", "avg_fps"), ("p1", "p1_low"), ("stutter", "stutter_per_min")):
            a = [r["metrics"].get(field) or 0 for r in groups["on"]]
            b = [r["metrics"].get(field) or 0 for r in groups["off"]]
            d = statistics.mean(a) - statistics.mean(b)
            base = statistics.mean(b) or 1
            ci = _ci(a, b)
            diff[key] = {"abs": d, "pct": 100 * d / base, "ci": ci,
                         "sure": bool(ci and (ci[0] > 0 or ci[1] < 0))}  # el intervalo no cruza el cero
        out["diff"] = diff
    return out


def render(res: dict) -> str:
    g = res["game"]
    if not res.get("diff"):
        return (f"{g}: {res['n_on']} partidas con ZDGE y {res['n_off']} sin ZDGE que cuentan (≥ {MIN_MINUTES:.0f} min)."
                " Hace falta al menos una de cada; para un resultado fiable, 3 o más de cada.")
    d, on, off = res["diff"], res["on"], res["off"]

    def line(name, key, unit="FPS", better_high=True):
        x = d[key]
        ci = x["ci"]
        ci_txt = f" (IC 95 %: {ci[0]:+.1f} a {ci[1]:+.1f})" if ci else " (sin intervalo: hace falta ≥ 2 de cada)"
        verdict = "" if not x["sure"] else ("  ✓ mejor con ZDGE" if (x["abs"] > 0) == better_high else "  ✗ peor con ZDGE")
        return (f"  {name}: con {on[key]:.1f} · sin {off[key]:.1f} {unit} → {x['abs']:+.1f} ({x['pct']:+.1f} %)"
                f"{ci_txt}{verdict}")
    return "\n".join([f"{g}: {res['n_on']} partidas con ZDGE frente a {res['n_off']} sin ZDGE",
                      line("FPS de media", "avg"), line("1 % bajo", "p1"),
                      line("Tirones por minuto", "stutter", "", better_high=False)])
