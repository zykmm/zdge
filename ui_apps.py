"""Juegos instalados, procesos, limpieza y desinstalación de apps. Parte de ui_server (que lo reexporta): lo compartido se usa como srv.X. GPL-3.0-only."""
import appinfo
import collections
import contextlib
import ctypes
import hashlib
import json
import native
import os
import re
import time
from ctypes import wintypes
from pathlib import Path

class _Srv:
    """ui_server, al usarlo (no al importar): así no hay ciclo de importación y los parches de las pruebas a ui_server.X se ven."""

    def __getattr__(self, name):
        import ui_server
        return getattr(ui_server, name)


srv = _Srv()


def _window_pids() -> set[int]:
    pids: set[int] = set()
    user32 = ctypes.windll.user32

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            pids.add(pid.value)
        return True
    user32.EnumWindows(cb, 0)
    return pids


def _app_meta(name: str, path: str = "", icon_src: str = "", icon_alt: str = "") -> dict:
    """Nombre e icono originales de una app, para enseñarla como en Windows: 'Brave Browser' con su león.
    icon_src: un icono mejor que el del .exe (Riot guarda el de 256 px aparte; el del .exe es de 32).
    icon_alt: el de la tienda, solo si el .exe no trae (Steam, GOG)."""
    base = name.rsplit(".", 1)[0]
    known = srv.PRETTY_EXACT.get(base.lower()) or srv.PRETTY.get(
        base.replace("-Win64-Shipping", "").replace("_", " ").lower().replace(" ", ""))
    title = known or (appinfo.title(path, name) if path else appinfo.pretty_stem(base))
    # un .exe cuya descripción es su propio nombre pegado («SilverPalaceClient»): se separa como el nombre del archivo
    if " " not in title and base.lower().startswith(title.lower()) and re.search(r"[a-z][A-Z]", title):
        title = appinfo.pretty_stem(title)
    inst = srv._installed_icons().get(name.lower(), ("", ""))
    sources = [icon_src or inst[0], path, icon_alt or inst[1]]
    icon = None
    if any(sources):
        iid = hashlib.sha1("|".join(sources).lower().encode()).hexdigest()[:16]
        srv.ICON_PATHS[iid] = sources
        icon = f"/icon/{iid}.png?t={srv.TOKEN}"
    return {"title": title, "icon": icon}


def _remember_paths(found: dict[str, str]) -> None:
    known = srv._read_json(srv.APP_PATHS) or {}
    new = {k: v for k, v in found.items() if v and known.get(k) != v}
    if new:
        with contextlib.suppress(OSError):
            srv.DATA.mkdir(parents=True, exist_ok=True)
            srv.APP_PATHS.write_text(json.dumps({**known, **new}, indent=1), encoding="utf-8")


def _game_dirs() -> list[Path]:
    """Carpetas donde viven los juegos instalados: bibliotecas de Steam, instalaciones de Epic y Riot."""
    dirs: list[Path] = []
    for pf in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")):
        vdf = Path(pf or "") / "Steam" / "steamapps" / "libraryfolders.vdf"
        with contextlib.suppress(OSError):
            for m in re.finditer(r'"path"\s+"([^"]+)"', vdf.read_text(encoding="utf-8", errors="ignore")):
                dirs.append(Path(m.group(1).replace("\\\\", "\\")) / "steamapps" / "common")
        dirs.append(Path(pf or "") / "Riot Games")
    with contextlib.suppress(OSError):
        import games
        dirs += [Path(d) for d in games.epic_dirs()]
    dirs.append(Path(r"C:\Riot Games"))
    return [d for d in dict.fromkeys(dirs) if d.is_dir()]


def _find_installed(name: str, depth: int = 5) -> str:
    target = name.lower()
    for root in srv._game_dirs():
        top = len(root.parts)
        for cur, subdirs, files in os.walk(root):
            hit = next((f for f in files if f.lower() == target), None)
            if hit:
                return str(Path(cur) / hit)
            if len(Path(cur).parts) - top >= depth:
                subdirs.clear()
    return ""


def _installed() -> list[dict]:
    """Juegos instalados (Steam, Epic, Riot, Xbox, GOG y los que Windows reconoce), releídos cada 2 min como mucho."""
    import games
    if time.time() - srv._INSTALLED[0] > 120:
        with contextlib.suppress(OSError):
            srv._INSTALLED[:] = [time.time(), games.installed()]
    return srv._INSTALLED[1]


def _installed_icons() -> dict[str, tuple[str, str]]:
    return {g["exe"].lower(): (g.get("icon", ""), g.get("icon_alt", "")) for g in srv._INSTALLED[1]}  # sin forzar la búsqueda


def _installed_paths() -> dict[str, str]:
    return {g["exe"].lower(): g["path"] for g in srv._installed()}


def games_installed(_a=None):
    """Para "Añadir juego" y "Tus juegos": tus juegos instalados con su nombre e icono originales, sin abrirlos, y cómo
    iniciarlos (games.launch_plan)."""
    import games
    out = []
    for g in srv._installed():
        meta = srv._app_meta(g["exe"], g["path"], g.get("icon", ""), g.get("icon_alt", ""))
        plan = {}
        with contextlib.suppress(OSError):
            plan = games.launch_plan(g)
        out.append({"name": g["exe"], "path": g["path"], "store": g["store"],
                    "title": g["title"] if g["store"] != "Windows" and g["title"] else meta["title"],
                    "icon": meta["icon"], "via": plan.get("via", ""), "can_play": plan.get("kind") != "none",
                    "why": plan.get("why", "")})
    return out


def game_play(a=None):
    """«Jugar» en Inicio: si ya está abierto, y si no, cómo pedirle a su tienda que lo abra. Quien lo abre es la
    ventana de ZDGE, con los permisos del usuario: un juego abierto como administrador molesta a los antitrampas."""
    import games
    exe = str((a or {}).get("exe") or "").lower()
    g = next((x for x in srv._installed() if x["exe"].lower() == exe), None)
    if not g:
        raise ValueError("Ese juego ya no está instalado")
    running = exe in {q.name.lower() for q in native.procs().values()}  # sin abrir procesos
    if exe == "javaw.exe":
        running = False  # cualquier Java se llama así: que el launcher decida
    return {"running": running, "plan": games.launch_plan(g), "title": g["title"] or g["exe"]}


# Apps conocidas cuyo .exe de trabajo no trae icono ni está en las listas de instalados (7z.exe, el de consola):
# el icono y la ruta salen del programa principal de la misma instalación.
# También las apps cuya caché limpia Limpieza, para enseñar su logo. Rutas relativas a Program Files (las dos) y a
# %LOCALAPPDATA%; admiten comodines (Discord guarda cada versión en app-X.Y.Z).
_WELL_KNOWN = {
    "7z.exe": r"7-Zip\7zFM.exe", "7zg.exe": r"7-Zip\7zFM.exe", "7zfm.exe": r"7-Zip\7zFM.exe",
    "winrar.exe": r"WinRAR\WinRAR.exe", "rar.exe": r"WinRAR\WinRAR.exe",
    "brave.exe": r"BraveSoftware\Brave-Browser\Application\brave.exe",
    "chrome.exe": r"Google\Chrome\Application\chrome.exe",
    "msedge.exe": r"Microsoft\Edge\Application\msedge.exe",
    "firefox.exe": r"Mozilla Firefox\firefox.exe",
    "opera.exe": r"Programs\Opera\opera.exe",
    "discord.exe": r"Discord\app-*\Discord.exe",
    "spotify.exe": r"Microsoft\WindowsApps\Spotify.exe",
    "steam.exe": r"Steam\steam.exe",
    "epicgameslauncher.exe": r"Epic Games\Launcher\Portal\Binaries\Win64\EpicGamesLauncher.exe",
}


def _well_known(name: str) -> str:
    rel = _WELL_KNOWN.get(name.lower())
    bases = (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), os.environ.get("LOCALAPPDATA"))
    for base in bases if rel else ():
        if not base:
            continue
        hits = sorted(Path(base).glob(rel), reverse=True) if "*" in rel else [Path(base) / rel]
        for p in hits:
            if p.exists():
                return str(p)
    return ""


def _apps_meta(names: list[dict]) -> dict:
    """Para las listas guardadas (juegos, apps en pausa): la ruta guardada, la de la app abierta, la última vez que se
    vio abierta, o la instalación del juego en Steam/Epic/Riot. Con la ruta salen su nombre y su icono originales."""
    running = {}
    for q in native.procs().values():  # sin abrir procesos: rutas leídas del sistema
        if q.name.lower() not in running and (exe := native.image_path(q.pid)):
            running[q.name.lower()] = exe
    known = srv._read_json(srv.APP_PATHS) or {}
    inv = srv._installed_paths() if names else {}
    out, found = {}, {}
    for a in names:
        n = a.get("name", "")
        k = n.lower()
        path = a.get("path") or running.get(k) or inv.get(k) or known.get(k, "") or _well_known(n)
        if path and not Path(path).exists():
            path = ""
        if not path and k not in known:  # se busca una sola vez; "" = no está instalado en sitios conocidos
            path = found[k] = srv._find_installed(n)
            known[k] = path
        out[k] = srv._app_meta(n, path)
    if found:
        with contextlib.suppress(OSError):
            srv.DATA.mkdir(parents=True, exist_ok=True)
            srv.APP_PATHS.write_text(json.dumps(known, indent=1), encoding="utf-8")
    return out


def gm_list_processes(_a=None):
    win, by = srv._window_pids(), {}
    windir = os.environ.get("SystemRoot", r"C:\Windows").lower()
    for q in native.procs().values():  # sin abrir procesos: nombre, ruta y memoria salen de la tabla del sistema
        name = q.name
        if not name or q.pid in (0, 4):
            continue
        e = by.get(name.lower())
        if e is None:
            e = by[name.lower()] = {"name": name, "path": native.image_path(q.pid), "icon": None, "count": 0,
                                    "memory": 0, "has_window": False, "protected": False}
        e["count"] += 1
        e["memory"] += q.wset  # = rss de psutil (WorkingSetSize)
        e["has_window"] |= q.pid in win
        e["protected"] |= name.lower() in srv.PROTECTED or (e["path"] or "").lower().startswith(windir)
    for e in by.values():
        e.update(srv._app_meta(e["name"], e["path"]))
    srv._remember_paths({k: e["path"] for k, e in by.items() if e["path"] and not e["protected"]})
    return sorted(by.values(), key=lambda e: -e["memory"])


def cleanup_preview(_a=None):
    import cleanup
    items = cleanup.find()
    srv._CLEAN.update(at=time.time(), items=items)
    return {"items": items, "min_age_hours": cleanup.MIN_AGE_HOURS}


def cleanup_apply(a=None):
    """Borra solo las categorías elegidas en la interfaz (todas si no se elige ninguna). Usa el escaneo que ya ve la
    interfaz si es reciente (medir todo otra vez tardaba un minuto con la barra parada en 0 %); si no, mide solo las
    categorías elegidas. Emite cleanup://progress mientras borra."""
    import cleanup
    if not srv._CLEAN_LOCK.acquire(blocking=False):
        raise RuntimeError("Ya hay una limpieza en marcha")
    try:
        return srv._cleanup_apply(cleanup, set((a or {}).get("ids") or []))
    finally:
        srv._CLEAN_LOCK.release()


def _cleanup_apply(cleanup, wanted: set[str]):
    if time.time() - srv._CLEAN["at"] < srv.CLEAN_FRESH_S and srv._CLEAN["items"]:
        items = [i for i in srv._CLEAN["items"] if not wanted or i["id"] in wanted]
    else:
        srv.emit("cleanup://progress", {"pct": 0, "bytes": 0, "total": 0, "measuring": True})
        items = cleanup.find(only=wanted or None)
    if not items:
        return {"files": 0, "bytes": 0, "errors": 0, "by_id": {}}
    total = sum(i.get("bytes", 0) for i in items) or 1
    # carpetas de Windows (Windows Update, C:\Windows\Temp...): esta interfaz corre sin administrador y ahí cada
    # archivo fallaría con «acceso denegado»; esa parte la hace un proceso elevado, con un solo aviso de UAC
    adm = [] if native.is_admin() else [i for i in items if i.get("admin")]
    # la barra se reparte: primero lo tuyo, luego (con permiso) lo de Windows. La primera parte nunca pasa de su
    # tramo: apply() termina diciendo «100 %» y eso dejaba la barra llena antes de empezar lo de Windows
    adm_bytes = sum(i.get("bytes", 0) for i in adm)
    first = total - adm_bytes

    def progress(done_bytes, _total, _pct):
        d = min(done_bytes, first)
        srv.emit("cleanup://progress", {"pct": min(100, d * 100 // total), "bytes": d, "total": total})

    srv.emit("cleanup://progress", {"pct": 0, "bytes": 0, "total": total})
    res = cleanup.apply(items, progress=progress, admin=False if adm else None)
    denied: list[str] = []
    if adm:
        res2 = srv._clean_elevated([i["id"] for i in adm], first, total)
        if res2 is None:
            denied = [i["id"] for i in adm]
            for i in adm:  # lo que no se borró por no aceptar el aviso cuenta como no borrado
                res.setdefault(i["id"], {"bytes": 0, "files": 0, "errors": 0})["errors"] += i.get("files", 0)
        else:
            for k, v in res2.items():
                r = res.setdefault(k, {"bytes": 0, "files": 0, "errors": 0})
                for f in ("bytes", "files", "errors"):
                    r[f] += v.get(f, 0)
    out = {"files": sum(v["files"] for v in res.values()), "bytes": sum(v["bytes"] for v in res.values()),
           "errors": sum(v["errors"] for v in res.values()), "by_id": res, "admin_denied": denied}
    # el escaneo guardado ya no vale para lo que se acaba de limpiar
    srv._CLEAN["items"] = [i for i in srv._CLEAN["items"] if i["id"] not in res or i["id"] in denied]
    srv.emit("cleanup://progress", {"pct": 100, "bytes": total, "total": total, "done": True})
    return out


class _SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
                ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]


def _runas_process(args: list[str]):
    """Como _runas, pero devuelve el proceso elevado (handle) para seguirlo; None si no se aceptó el aviso."""
    exe, params = srv._elevate_target(args)
    SEE_MASK_NOCLOSEPROCESS, SEE_MASK_NOASYNC = 0x40, 0x100
    info = srv._SHELLEXECUTEINFOW(cbSize=ctypes.sizeof(srv._SHELLEXECUTEINFOW), fMask=SEE_MASK_NOCLOSEPROCESS | SEE_MASK_NOASYNC,
                              lpVerb="runas", lpFile=exe, lpParameters=params, lpDirectory=str(srv.ROOT), nShow=0)
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(info)) or not info.hProcess:
        return None
    return info.hProcess


def _clean_elevated(ids: list[str], done_before: int, total: int) -> dict | None:
    """Limpia las categorías que piden administrador en un proceso elevado y pasa su avance a la barra.
    None si el usuario no aceptó el aviso de Windows."""
    k32 = ctypes.windll.kernel32
    prog = srv.DATA / f"cleanup-progress-{os.getpid()}.json"
    prog.unlink(missing_ok=True)
    srv.emit("cleanup://progress", {"pct": min(100, done_before * 100 // total), "bytes": done_before, "total": total,
                                "admin_wait": True})
    h = srv._runas_process(["clean", "--admin-only", "--ids", ",".join(ids), "--progress", str(prog),
                        "--total", str(max(1, total - done_before))])
    if h:  # ya aceptado: el proceso elevado manda desde aquí
        srv.emit("cleanup://progress", {"pct": min(100, done_before * 100 // total), "bytes": done_before, "total": total})
    if not h:
        return None
    last: dict = {}
    try:
        while True:
            exited = k32.WaitForSingleObject(h, 250) == 0
            with contextlib.suppress(OSError, ValueError):
                last = json.loads(prog.read_text(encoding="utf-8"))
            d = done_before + int(last.get("bytes", 0))
            srv.emit("cleanup://progress", {"pct": min(100, d * 100 // total), "bytes": min(d, total), "total": total})
            if last.get("done") or exited:
                return last.get("by_id") or {}
    finally:
        k32.CloseHandle(h)
        prog.unlink(missing_ok=True)


def _icon_url(sources: list[str]) -> str | None:
    sources = [x for x in sources if x]
    if not sources:
        return None
    iid = hashlib.sha1("|".join(sources).lower().encode()).hexdigest()[:16]
    srv.ICON_PATHS[iid] = sources
    return f"/icon/{iid}.png?t={srv.TOKEN}"


def apps_list(_a=None):
    import apps
    r = apps.list_apps()
    for a in r["apps"]:
        a["icon"] = srv._icon_url(a.pop("icon_srcs", []))
    return r


def apps_uninstall(a):
    import apps
    return apps.uninstall(str((a or {}).get("id", "")))


def apps_status(a):
    import apps
    return apps.status(str((a or {}).get("id", "")))


def _isolated(run: list[dict]) -> dict:
    """Una tanda de procesos apartados, en una línea: «148 procesos de 25 apps → núcleos de ahorro: chrome ×40…».
    Un navegador son decenas de procesos: una línea por proceso llenaba el historial de «git → núcleos de ahorro»."""
    by_pid = {e.get("pid", f"#{i}"): e for i, e in enumerate(run)}
    n = len(by_pid)
    counts = collections.Counter(srv._app(e.get("name", "")) for e in by_pid.values())
    frozen = sum(e.get("kind") == "frozen" for e in by_pid.values())
    top = [f"{a} ×{c}" if c > 1 else a for a, c in counts.most_common(3)]
    more = len(counts) - len(top)
    es_top = ", ".join(top) + (f" y {more} más" if more else "")
    en_top = ", ".join(top) + (f" and {more} more" if more else "")
    if len(counts) == 1:
        (only, _), = counts.items()
        text = srv._b(f"{n} procesos de {only} → núcleos de ahorro", f"{n} {only} processes → efficiency cores")
    else:
        text = srv._b(f"{n} procesos de {len(counts)} apps → núcleos de ahorro: {es_top}",
                  f"{n} processes from {len(counts)} apps → efficiency cores: {en_top}")
    if frozen:
        text = {k: v + (f" · {frozen} en pausa" if k == "es" else f" · {frozen} paused") for k, v in text.items()}
    return {"t": run[-1]["t"], "kind": "app", "text": text, "tone": "ok"}


def _services(run: list[dict]) -> dict:
    """La tanda de servicios en una línea: «5 servicios en pausa: Windows Update, BITS… · 9 ya estaban parados»."""
    def names(result: str, lang: str) -> list[str]:
        return list(dict.fromkeys(srv._svc(e.get("name", ""), lang) for e in run if e.get("result") == result))

    def listed(xs: list[str], more: str) -> str:
        return ", ".join(xs[:4]) + (f" {more} {len(xs) - 4}" if len(xs) > 4 else "")
    stopped = sum(e.get("result") == "stopped" for e in run)
    idle = len(run) - stopped
    if stopped:
        es = f"{stopped} servicios en pausa: {listed(names('stopped', 'es'), 'y')}" + (" más" if len(names('stopped', 'es')) > 4 else "")
        en = f"{stopped} services paused: {listed(names('stopped', 'en'), 'and')}" + (" more" if len(names('stopped', 'en')) > 4 else "")
        if idle:
            es, en = es + f" · {idle} ya estaban parados", en + f" · {idle} were already stopped"
    else:
        es = f"{idle} servicios ya estaban parados: {listed(names('idle', 'es'), 'y')}" + (" más" if len(names('idle', 'es')) > 4 else "")
        en = f"{idle} services were already stopped: {listed(names('idle', 'en'), 'and')}" + (" more" if len(names('idle', 'en')) > 4 else "")
    return {"t": run[-1]["t"], "kind": "svc", "text": srv._b(es, en), "tone": "ok"}


def _group(e: dict):
    """Qué líneas seguidas se juntan: los procesos apartados, y los servicios pausados o ya parados."""
    k = e.get("kind")
    if k in srv.ISOLATE:
        return "isolate"
    if k == "svc" and e.get("result") in ("stopped", "idle"):
        return "svc"
    return None


def _lines(events: list[dict]) -> list[dict]:
    """Los pasos en palabras, en orden; lo que pasa en tanda (procesos, servicios) va junto en una línea."""
    out: list[dict] = []
    run: list[dict] = []

    def flush() -> None:
        if len(run) == 1:
            out.append(srv._line(run[0]))
        elif run:
            out.append(srv._isolated(run) if srv._group(run[0]) == "isolate" else srv._services(run))
        run.clear()
    for e in events:
        g = srv._group(e)
        if g is not None and (not run or srv._group(run[0]) == g):
            run.append(e)
            continue
        x = None
        if g is None:
            with contextlib.suppress(KeyError, TypeError):
                x = srv._line(e)
            if not x:
                continue  # lo que no se enseña (svc_try entre servicio y servicio) no corta la tanda
        flush()
        if g is not None:
            run.append(e)
        else:
            out.append(x)
    flush()
    return [x for x in out if x]


def apps_remove_leftovers(a):
    import apps
    a = a or {}
    return apps.remove_leftovers(str(a.get("id", "")), [str(i) for i in a.get("ids") or []])
