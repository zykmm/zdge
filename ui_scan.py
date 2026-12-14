"""El análisis del PC (pc_scan). Parte de ui_server (que lo reexporta): lo compartido se usa como srv.X. GPL-3.0-only."""
import autostart
import contextlib
import native
import os
import psutil
import sys
import threading
import time

class _Srv:
    """ui_server, al usarlo (no al importar): así no hay ciclo de importación y los parches de las pruebas a ui_server.X se ven."""

    def __getattr__(self, name):
        import ui_server
        return getattr(ui_server, name)


srv = _Srv()


def _scan_step(key: str) -> dict:
    """Una comprobación de «Revisar mi PC». Textos de una línea, con el número delante: se leen de un vistazo."""
    cfg = srv._cfg()
    if key == "apps":
        windir = os.environ.get("SystemRoot", r"C:\Windows").lower()
        # Sin abrir procesos (puede haber un juego con antitrampas abierto): tabla del sistema dos veces, 1 s aparte
        t0 = native.procs()
        procs = []
        for q in t0.values():
            exe = native.image_path(q.pid).lower()
            if exe and not exe.startswith(windir) and q.name.lower() not in srv.PROTECTED:
                procs.append(q)
        time.sleep(1)
        t1 = native.procs()
        cpu = 0.0
        for q in procs:
            if (r := t1.get(q.pid)) is not None and abs(r.ctime - q.ctime) < 0.01:
                cpu += 100 * max(0.0, r.cpu - q.cpu)  # % de un núcleo en 1 s, como cpu_percent()
        cpu /= psutil.cpu_count()
        names = len({(q.name or "").lower() for q in procs})
        return {"tone": "ok", "text": srv._b(f"{names} apps abiertas · {cpu:.0f} % de CPU · se apartan al jugar",
                                         f"{names} open apps · {cpu:.0f}% CPU · set aside while you play")}
    if key == "pc":
        hw = native.hardware()
        disk = {True: ("disco duro", "hard drive"), False: ("SSD", "SSD"), None: ("disco", "disk")}[hw.get("hdd")]
        ram = f"{hw['ram_gb']:.1f}"
        base = srv._b(f"{ram.replace('.', ',')} GB de RAM · {hw['cores']} núcleos · {disk[0]}",
                  f"{ram} GB RAM · {hw['cores']} cores · {disk[1]}")
        win = native.windows_gaming_checks()
        if win["background_recording"]:
            return {"tone": "warn", "text": srv._b("Xbox Game Bar graba en segundo plano: quítalo en Configuración › Juegos",
                                               "Xbox Game Bar records in the background: turn it off in Settings › Gaming")}
        if not win["windows_game_mode"]:
            return {"tone": "warn", "text": srv._b("Modo de juego de Windows apagado: actívalo en Configuración › Juegos",
                                               "Windows Game Mode is off: turn it on in Settings › Gaming")}
        if win["pagefile_mb"] == 0 and hw["ram_gb"] <= 16:
            return {"tone": "warn", "text": srv._b("Sin archivo de paginación: los juegos pueden cerrarse sin avisar",
                                               "No page file: games can close without warning")}
        return {"tone": "ok", "text": base}
    if key == "cores":
        try:
            topo = native.cpu_topology()
            top = max(e for e, _ in topo.values())
            fast = len({c for e, c in topo.values() if e == top})
            slow = len({c for e, c in topo.values() if e != top})
        except (OSError, ValueError):
            fast, slow = psutil.cpu_count(False), 0
        if slow:
            return {"tone": "ok", "text": srv._b(f"{fast} núcleos rápidos para el juego · {slow} de ahorro para el resto",
                                             f"{fast} fast cores for the game · {slow} efficiency cores for the rest")}
        return {"tone": "ok", "text": srv._b(f"{fast} núcleos · el resto de apps irá con prioridad baja",
                                         f"{fast} cores · other apps run at low priority")}
    if key == "services":
        names = list(cfg.get("hibernate_services") or [])
        if cfg.get("aggressive_services") or cfg.get("light_mode", "on") == "on":
            names += ["SysMain", "CDPSvc", "PcaSvc", "edgeupdate", "gupdate", "Spooler"]
        running = []
        for n in names:
            with contextlib.suppress(psutil.Error, OSError):
                if psutil.win_service_get(n).status() == "running":
                    running.append(n)
        if not names:
            return {"tone": "warn", "text": srv._b("La pausa de servicios está apagada (actívala en Game Mode)",
                                               "Service pausing is off (turn it on in Game Mode)")}
        if not running:
            return {"tone": "ok", "text": srv._b("Ninguno molesta ahora mismo", "None is in the way right now")}
        return {"tone": "ok", "text": srv._b(f"{len(running)} se pausarán mientras juegas (Windows Update y otros)",
                                         f"{len(running)} will pause while you play (Windows Update and more)")}
    if key == "ram":
        vm = psutil.virtual_memory()
        free, total = vm.available / 2**30, vm.total / 2**30
        low = free < 4
        es = f"{free:.1f} GB libres de {total:.1f} GB".replace(".", ",")
        return {"tone": "warn" if low else "ok",
                "text": srv._b(es + (" · va justa: cierra lo que no uses" if low else ""),
                           f"{free:.1f} GB free of {total:.1f} GB" + (" · tight: close what you don't need" if low else ""))}
    if key == "clean":
        import cleanup
        items = cleanup.find()
        if not items:
            return {"tone": "ok", "text": srv._b("Nada que limpiar ahora", "Nothing to clean right now")}
        total = cleanup.fmt_size(sum(i["bytes"] for i in items))
        return {"tone": "info", "action": "clean", "text": srv._b(f"{total} de temporales que se pueden borrar",
                                                              f"{total} of temporary files you can delete")}
    if key == "games":
        s = [x for x in srv.zdge_stats() if x["minutes"] >= 5]
        if not s:
            return {"tone": "info", "text": srv._b("Juega una partida y aquí verás tus FPS reales",
                                               "Play a match and your real FPS show up here")}
        last = s[-1]
        return {"tone": "ok", "text": srv._b(f"{last['game']}: {last['avg']} FPS de media · {len(s)} partidas medidas",
                                         f"{last['game']}: {last['avg']} FPS average · {len(s)} sessions measured")}
    if key == "service":
        if srv._service_running():
            return {"tone": "ok", "text": srv._b("Activo y vigilando tus juegos", "On and watching for your games")}
        if autostart.registered() is None:
            return {"tone": "warn", "action": "install", "text": srv._b("Sin activar: actívalo en Inicio", "Not active: turn it on in Overview")}
        if autostart.is_off():
            return {"tone": "warn", "text": srv._b("Apagado: enciéndelo con el interruptor", "Off: turn it on with the switch")}
        return {"tone": "warn", "text": srv._b("Parado: enciéndelo con el interruptor", "Stopped: turn it on with the switch")}
    return {"tone": "info", "text": srv._b("", "")}


def _scan_run() -> None:
    for key in srv.SCAN_STEPS:
        srv.SCAN["current"] = key
        t0 = time.time()
        try:
            res = srv._scan_step(key)
        except Exception as e:  # una comprobación rota no tumba el resto
            print(f"[revisar] {key}: {e!r}", file=sys.stderr)  # el detalle va al registro, no a la pantalla
            res = {"tone": "info", "text": srv._b("No se pudo comprobar esta vez", "Could not check this time")}
        time.sleep(max(0.0, 0.5 - (time.time() - t0)))  # que cada paso se vea, sin alargar los que ya tardan
        srv.SCAN["steps"].append({"key": key, **res})
    srv.SCAN.update(running=False, done=True, current=None)


def pc_scan_start(_a=None):
    if not srv.SCAN["running"]:
        srv.SCAN.update(running=True, done=False, steps=[], current=None, started=time.time())
        threading.Thread(target=srv._scan_run, daemon=True).start()
    return srv.pc_scan_status()


def pc_scan_status(_a=None):
    return {"running": srv.SCAN["running"], "done": srv.SCAN["done"], "steps": srv.SCAN["steps"], "total": len(srv.SCAN_STEPS),
            "current": srv.SCAN.get("current")}
