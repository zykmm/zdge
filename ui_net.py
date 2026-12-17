"""La pestaña de red: estado, aplicar, deshacer y probar. Parte de ui_server (que lo reexporta): lo compartido se usa como srv.X. GPL-3.0-only."""
import contextlib
import json
import statistics
import threading
import time
from pathlib import Path

class _Srv:
    """ui_server, al usarlo (no al importar): así no hay ciclo de importación y los parches de las pruebas a ui_server.X se ven."""

    def __getattr__(self, name):
        import ui_server
        return getattr(ui_server, name)


srv = _Srv()


def net_status(_a=None):
    """Página Red: el tipo de conexión, lo que se puede mejorar, si ya hay cambios de ZDGE (con copia para deshacer)
    y el resultado de la última vez que se aplicó o deshizo."""
    import netopt
    srv.want_ping()  # la página Red está abierta
    d = netopt.scan()
    items = netopt.plan(d, netopt.played_games(srv.DATA / "sessions.jsonl"))
    backup = srv.DATA / "net_backup.json"
    try:
        applied = json.loads(backup.read_text(encoding="utf-8")) if backup.exists() else []
    except ValueError:
        applied = []
    # lo que ZDGE cambió y sigue así sale como aplicado. Si vuelve a hacer falta (lo cambió alguien a mano, el driver
    # se reinstaló o Windows lo restableció con una actualización), sale otra vez como pendiente, marcado: «Optimizar
    # red» lo vuelve a aplicar y la copia guarda el valor de antes de la primera vez. Todo esto se lee sin
    # administrador (propiedades de la tarjeta, registro, plan de energía y QoS); si la lectura falla, el plan sale
    # vacío y nada se marca por error.
    fresh = {i["id"]: i for i in items}
    done_ids = {i.get("id") for i in applied}
    drift = [dict(fresh[i["id"]], drift=True) for i in applied if i.get("id") in fresh]
    items = [i for i in items if i["id"] not in done_ids] + drift
    applied = [i for i in applied if i.get("id") not in fresh]
    return {"adapters": d["adapters"], "gateway": d.get("gateway") or None,
            "items": [srv._net_item(i) for i in items], "applied": [srv._net_item(i) for i in applied],
            "drift": len(drift), "checked": time.time(),
            "last": srv._read_json(srv.DATA / "net_result.json"), "in_game": srv.net_in_game()}


def net_in_game(path: Path | None = None) -> dict | None:
    """Lo que Game Mode hizo con tu conexión en la última partida: qué servicios de descargas pausó y cuánto tiempo.
    Es lo que más ancho de banda libera en Windows, y antes no se veía en ningún sitio."""
    events = []
    with contextlib.suppress(OSError):
        for raw in (path or srv.DATA / "activity.jsonl").read_text(encoding="utf-8", errors="replace").splitlines()[-4000:]:
            with contextlib.suppress(ValueError):
                events.append(json.loads(raw))
    starts = [i for i, e in enumerate(events) if isinstance(e, dict) and e.get("kind") == "start"]
    if not starts:
        return None
    run = events[starts[-1]:]
    paused = [e for e in run if e.get("kind") == "svc" and e.get("result") == "stopped"
              and str(e.get("name", "")).lower() in srv.NET_SERVICES]
    first = min((e["t"] for e in paused), default=None)
    end = next((e["t"] for e in run if e.get("kind") == "restore"), None)
    return {"game": srv._pretty(run[0].get("name", "")), "t": run[0].get("t"),
            "es": [srv._svc(e["name"]) for e in paused], "en": [srv._svc(e["name"], "en") for e in paused],
            "minutes": round((end - first) / 60) if first and end else None, "running": end is None}


def _net_item(i: dict) -> dict:
    """Los datos, sin frases: la ventana escribe el texto en el idioma elegido."""
    out = {k: i.get(k) for k in ("id", "kind", "adapter", "exe", "name", "title")}
    out["drift"] = bool(i.get("drift"))
    if i.get("exe"):
        out["game"] = srv._pretty(i["exe"])
    return out


def net_apply(_a=None):
    if not srv._runas(["net", "--apply"]):
        raise RuntimeError("Permission was not granted / No se concedió el permiso de Windows.")
    return {"requested": time.time()}


def net_undo(_a=None):
    if not srv._runas(["net", "--undo"]):
        raise RuntimeError("Permission was not granted / No se concedió el permiso de Windows.")
    return {"requested": time.time()}


def _probe(send, host: str, n: int = 20, gap: float = 0.1) -> dict:
    """n pings: media, variación entre pings seguidos (jitter), el peor y los perdidos."""
    got = []
    for _ in range(n):
        ms = None
        with contextlib.suppress(OSError):
            ms = send(host)
        got.append(ms)
        time.sleep(gap)
    ok = [x for x in got if x is not None]
    if not ok:
        return {"host": host, "avg": None, "jitter": None, "max": None, "loss": 100}
    jit = statistics.fmean(abs(a - b) for a, b in zip(ok, ok[1:])) if len(ok) > 1 else 0.0
    return {"host": host, "avg": round(statistics.fmean(ok), 1), "jitter": round(jit, 1), "max": max(ok),
            "loss": round(100 * (len(got) - len(ok)) / len(got))}


def net_test(_a=None):
    """Prueba de 4 s: ping al router (tu red de casa: cable o Wi-Fi) y a Internet (tu proveedor). Así se ve dónde
    está el problema, si lo hay."""
    import netopt
    try:
        sends = srv._icmp(), srv._icmp()  # uno por hilo: cada uno con su búfer de respuesta
    except (OSError, AttributeError):
        raise RuntimeError("ICMP is not available / El ping no está disponible en este PC.") from None
    gw = netopt.scan().get("gateway") or None
    res: dict = {}
    th = []
    if gw:
        th.append(threading.Thread(target=lambda: res.__setitem__("router", srv._probe(sends[0], gw))))
    th.append(threading.Thread(target=lambda: res.__setitem__("internet", srv._probe(sends[1], srv.PING["host"]))))
    for t in th:
        t.start()
    for t in th:
        t.join()
    return res
