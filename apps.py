"""Apps instaladas: lista por peso, desinstalación con el desinstalador oficial de cada app y búsqueda de restos.

Cómo trabaja (la misma idea que Revo Uninstaller, en modo prudente):
  1. Lista: las entradas de «Aplicaciones instaladas» del registro (HKLM 64/32 bits y HKCU), sin componentes del
     sistema ni actualizaciones. El peso sale de EstimatedSize o, si la app no lo declara, se mide su carpeta.
  2. Desinstalar: se lanza SU desinstalador (UninstallString) como lo haría Windows, con su propio aviso de UAC.
  3. Restos: al terminar se buscan carpetas y claves con el nombre exacto de la app (o editor\\app) en los sitios
     habituales. Nada se borra solo: tú eliges. Las carpetas van a la papelera y las claves se exportan a un .reg
     en los datos de ZDGE antes de quitarse, así todo se puede deshacer.
"""
from __future__ import annotations

import contextlib
import ctypes
import hashlib
import json
import os
import re
import subprocess
import threading
import time
import winreg
from ctypes import wintypes
from pathlib import Path

import cleanup
import paths

ROOTS = [
    (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", winreg.KEY_WOW64_64KEY),
    (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", winreg.KEY_WOW64_32KEY),
    (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", 0),
]
HIVE_NAME = {winreg.HKEY_LOCAL_MACHINE: "HKLM", winreg.HKEY_CURRENT_USER: "HKCU"}
SIZES = paths.DATA / "app_sizes.json"
BACKUPS = paths.DATA / "backups"
CREATE_NO_WINDOW = 0x0800_0000

# Lo que ZDGE necesita para funcionar, o de lo que dependen muchas otras apps: se avisa antes de quitarlo.
CRITICAL = ("webview2", "zdge")
SHARED = ("visual c++", "redistributable", ".net", "directx", "runtime", "driver", "nvidia", "amd software",
          "realtek", "intel(r)", "vulkan", "physx", "microsoft edge")
NEVER_LEFTOVER = {"windows", "microsoft", "common files", "windowsapps", "packages", "temp", "programs", "zdge",
                  "microsoft shared", "installer", "package cache", "nvidia corporation", "intel", "amd"}


def _val(k, name, default=None):
    with contextlib.suppress(OSError):
        return winreg.QueryValueEx(k, name)[0]
    return default


def _clean_path(s: str | None) -> str:
    """'"C:\\x\\app.exe",0' -> 'C:\\x\\app.exe'."""
    if not s:
        return ""
    s = s.strip()
    if s.startswith('"'):
        s = s[1:].split('"', 1)[0]
    else:
        s = re.split(r",\s*-?\d+$", s)[0]
    return os.path.expandvars(s.strip())


def _norm(s: str) -> str:
    """Nombre comparable: sin versión, arquitectura ni símbolos. 'Discord 1.0 (x64)' -> 'discord'."""
    s = re.sub(r"\(.*?\)|\bv?\d+(\.\d+)+\b|\b(x64|x86|64-bit|32-bit|amd64)\b", " ", s.lower())
    return re.sub(r"[^a-z0-9]+", "", s)


def _app_id(hive, view, sub: str) -> str:
    return hashlib.sha1(f"{HIVE_NAME[hive]}|{view}|{sub}".lower().encode()).hexdigest()[:16]


def _date(s: str | None) -> float | None:
    with contextlib.suppress(ValueError, TypeError):
        return time.mktime(time.strptime(str(s)[:8], "%Y%m%d"))
    return None


# ---------------------------------------------------------------- tamaños medidos (las apps que no lo declaran)

_sizes: dict[str, int] = {}
_sizing = threading.Lock()
_pending: list[str] = []


def _load_sizes() -> None:
    global _sizes
    if not _sizes and SIZES.exists():
        with contextlib.suppress(ValueError, OSError):
            _sizes = json.loads(SIZES.read_text(encoding="utf-8"))


def _measure(folder: str, budget_s: float = 20.0) -> int:
    total, t0 = 0, time.time()
    for dirpath, dirnames, filenames in os.walk(folder, followlinks=False):
        dirnames[:] = [d for d in dirnames if not cleanup._is_link(Path(dirpath, d))]
        for f in filenames:
            with contextlib.suppress(OSError):
                total += os.lstat(os.path.join(dirpath, f)).st_size
        if time.time() - t0 > budget_s:
            break
    return total


def _size_worker() -> None:
    with _sizing:
        while _pending:
            folder = _pending.pop(0)
            _sizes[folder.lower()] = _measure(folder)
            with contextlib.suppress(OSError):
                SIZES.parent.mkdir(parents=True, exist_ok=True)
                SIZES.write_text(json.dumps(_sizes), encoding="utf-8")


# ---------------------------------------------------------------- lista

def _entries():
    for hive, base, view in ROOTS:
        with contextlib.suppress(OSError), winreg.OpenKey(hive, base, 0, winreg.KEY_READ | view) as root:
            for i in range(winreg.QueryInfoKey(root)[0]):
                with contextlib.suppress(OSError):
                    sub = winreg.EnumKey(root, i)
                    with winreg.OpenKey(root, sub) as k:
                        yield hive, view, f"{base}\\{sub}", sub, k


_NOT_MAIN = re.compile(r"unins|update|crash|setup|install|helper|squirrel|elevat|report|notif|launcher-stub|vc_?redist", re.I)
_GUID = re.compile(r"^\{[0-9A-Fa-f-]{36}\}$")


def _main_exe(loc: str, name: str) -> str:
    """El .exe de la app en su carpeta (o una subcarpeta: Discord y Postman lo guardan en app-x.y.z): el que se llama
    como ella; si ninguno, el más grande. Sin desinstaladores ni actualizadores."""
    if not loc or not os.path.isdir(loc):
        return ""
    words = [w for w in _norm(name).split() if len(w) > 2]
    found: list[tuple[int, int, str]] = []
    dirs = [loc]
    with contextlib.suppress(OSError):
        dirs += [e.path for e in os.scandir(loc) if e.is_dir(follow_symlinks=False)][:40]
    for d in dirs:
        with contextlib.suppress(OSError):
            for e in os.scandir(d):
                if e.is_file() and e.name.lower().endswith(".exe") and not _NOT_MAIN.search(e.name):
                    stem = e.name[:-4].lower().replace(" ", "")
                    match = any(w in stem or stem in w for w in words)
                    found.append((match, e.stat().st_size, e.path))
    return max(found)[2] if found else ""


def _icon_sources(name: str, icon: str, loc: str, uninst_exe: str, sub: str) -> list[str]:
    """De dónde sacar el icono, de mejor a peor. Sin ninguna, el genérico de Windows (nunca un hueco vacío)."""
    out = []
    if icon and icon.lower().endswith((".exe", ".ico", ".dll")) and os.path.exists(icon):
        out.append(icon)
    if exe := _main_exe(loc, name):
        out.append(exe)
    if _GUID.match(sub):  # MSI: Windows guarda su icono (ARPPRODUCTICON) en C:\Windows\Installer\{producto}
        folder = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "Installer" / sub
        with contextlib.suppress(OSError):
            out += sorted(str(f) for f in folder.iterdir() if f.suffix.lower() in (".ico", ".exe"))
    if uninst_exe.lower().endswith(".exe") and "msiexec" not in uninst_exe.lower() and os.path.exists(uninst_exe):
        out.append(uninst_exe)
    return out or ["generic"]


def list_apps() -> dict:
    """Todas las apps desinstalables, de más a menos pesada. sizing=True mientras se miden carpetas en segundo plano."""
    _load_sizes()
    out, seen, todo = [], set(), []
    for hive, view, key, sub, k in _entries():
        name = _val(k, "DisplayName")
        uninst = _val(k, "UninstallString")
        if not name or not uninst or _val(k, "SystemComponent") == 1 or _val(k, "ParentKeyName") \
                or _val(k, "ReleaseType") in ("Update", "Security Update", "Hotfix"):
            continue
        dedup = (_norm(name), str(_val(k, "DisplayVersion", "")))
        if dedup in seen:
            continue
        seen.add(dedup)
        loc = _clean_path(_val(k, "InstallLocation"))
        icon = _clean_path(_val(k, "DisplayIcon"))
        est = _val(k, "EstimatedSize")
        size, measured = (int(est) * 1024 if isinstance(est, int) and est > 0 else None), False
        if size is None and loc and os.path.isdir(loc) and not cleanup._forbidden(Path(loc)):
            size = _sizes.get(loc.lower())
            measured = True
            if size is None and loc not in _pending:
                todo.append(loc)
        exe = _clean_path(uninst)
        low = name.lower()
        out.append({
            "id": _app_id(hive, view, sub), "name": name, "publisher": _val(k, "Publisher", "") or "",
            "version": str(_val(k, "DisplayVersion", "") or ""), "installed": _date(_val(k, "InstallDate")),
            "bytes": size, "measured": measured, "location": loc,
            "icon_srcs": _icon_sources(name, icon, loc, exe, sub),
            "user": hive == winreg.HKEY_CURRENT_USER, "msi": "msiexec" in uninst.lower(),
            "broken": bool(exe) and exe.lower().endswith(".exe") and "msiexec" not in exe.lower()
            and not os.path.exists(exe),
            "risk": "critical" if any(c in low for c in CRITICAL) else "shared" if any(s in low for s in SHARED) else None,
        })
    if todo:
        _pending.extend(todo)
        threading.Thread(target=_size_worker, daemon=True).start()
    out.sort(key=lambda a: -(a["bytes"] or 0))
    return {"apps": out, "sizing": bool(_pending) or _sizing.locked()}


def _find(app_id: str):
    for hive, view, key, sub, k in _entries():
        if _app_id(hive, view, sub) == app_id:
            return hive, view, key, {n: _val(k, n) for n in ("DisplayName", "Publisher", "UninstallString",
                                                              "InstallLocation", "DisplayIcon")}
    return None


# ---------------------------------------------------------------- desinstalar

class _SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("fMask", wintypes.ULONG), ("hwnd", wintypes.HWND),
                ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]


def _split_command(cmd: str) -> tuple[str, str]:
    cmd = cmd.strip()
    if cmd.startswith('"'):
        exe, _, rest = cmd[1:].partition('"')
        return os.path.expandvars(exe), rest.strip()
    m = re.match(r"(?i)(.+?\.exe)\b(.*)", cmd)
    if m:
        return os.path.expandvars(m.group(1)), m.group(2).strip()
    exe, _, rest = cmd.partition(" ")
    return os.path.expandvars(exe), rest


def _msi_args(cmd: str) -> str:
    m = re.search(r"\{[0-9A-Fa-f-]{36}\}", cmd)
    return f"/X{m.group(0)}" if m else re.sub(r"(?i)^.*?msiexec(\.exe)?\s*", "", cmd).replace("/I", "/X")


def _shell_run(exe: str, params: str) -> int | None:
    """Lanza como ShellExecute (así los desinstaladores que piden administrador muestran su UAC) y espera."""
    SEE_MASK_NOCLOSEPROCESS, SW_SHOWNORMAL = 0x40, 1
    info = _SHELLEXECUTEINFOW(cbSize=ctypes.sizeof(_SHELLEXECUTEINFOW), fMask=SEE_MASK_NOCLOSEPROCESS,
                              lpVerb="open", lpFile=exe, lpParameters=params or None, nShow=SW_SHOWNORMAL)
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(info)) or not info.hProcess:
        return None
    k32 = ctypes.windll.kernel32
    k32.WaitForSingleObject(info.hProcess, 0xFFFFFFFF)
    code = wintypes.DWORD()
    k32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
    k32.CloseHandle(info.hProcess)
    return code.value


_jobs: dict[str, dict] = {}


def _wait_gone(key_exists, timeout_s: float = 600.0) -> None:
    """Muchos desinstaladores se copian a %TEMP% y siguen ahí tras cerrar el proceso que lanzamos: esperamos a que
    desaparezca su entrada del registro (o a que pase un rato sin cambios)."""
    t0 = time.time()
    while time.time() - t0 < timeout_s and key_exists():
        time.sleep(1.5)
        if time.time() - t0 > 20 and key_exists():
            # si tras 20 s sigue la entrada, miramos si queda algún proceso con «unins» / «setup» / «uninstall» vivo
            try:
                alive = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True,
                                       creationflags=CREATE_NO_WINDOW, timeout=20).stdout.lower()
            except (OSError, subprocess.SubprocessError):
                return
            if not re.search(r"unins|uninstall|au_\.exe|un_a\.exe|setup\.exe", alive):
                return


def _key_exists(hive, view, key) -> bool:
    try:
        winreg.CloseKey(winreg.OpenKey(hive, key, 0, winreg.KEY_READ | view))
        return True
    except OSError:
        return False


def uninstall(app_id: str) -> dict:
    found = _find(app_id)
    if not found:
        return {"ok": False, "error": "not_found"}
    hive, view, key, info = found
    if _jobs.get(app_id, {}).get("state") == "running":
        return {"ok": True}
    job = _jobs[app_id] = {"state": "running", "name": info["DisplayName"], "leftovers": [], "started": time.time()}

    def run():
        cmd = info["UninstallString"] or ""
        if "msiexec" in cmd.lower():
            code = _shell_run("msiexec.exe", _msi_args(cmd))
        else:
            exe, args = _split_command(cmd)
            code = _shell_run(exe, args)
        if code is None:
            job.update(state="failed", error="launch")
            return
        _wait_gone(lambda: _key_exists(hive, view, key))
        job["removed"] = not _key_exists(hive, view, key)
        # si se canceló el desinstalador la app sigue ahí: su carpeta no es un resto
        job["leftovers"] = leftovers(info) if job["removed"] else []
        job["state"] = "done"

    threading.Thread(target=run, daemon=True).start()
    return {"ok": True}


def status(app_id: str) -> dict:
    return _jobs.get(app_id) or {"state": "idle"}


# ---------------------------------------------------------------- restos

def _folder_size(p: Path) -> int:
    return _measure(str(p), budget_s=5.0)


def leftovers(info: dict) -> list[dict]:
    """Carpetas y claves que se llaman exactamente como la app (o editor\\app) y siguen ahí. Prudente a propósito."""
    name, pub = _norm(info.get("DisplayName") or ""), _norm(info.get("Publisher") or "")
    if len(name) < 3:
        return []
    # lo que sigue instalado manda: si otra app se llama igual (Python 3.12 y 3.13) o vive dentro de una carpeta,
    # esa carpeta no es un resto
    others = [a for a in list_apps()["apps"] if a["name"] != info.get("DisplayName")]
    if any(_norm(a["name"]) == name for a in others):
        return []
    alive = [str(Path(a["location"])).lower().rstrip("\\") for a in others if a["location"]]
    out, seen = [], set()

    def add_dir(p: Path):
        k = str(p).lower()
        if k in seen or not p.is_dir() or cleanup._is_link(p) or cleanup._forbidden(p):
            return
        if p.name.lower() in NEVER_LEFTOVER or any(
                x == k or x.startswith(k + "\\") or k.startswith(x + "\\") for x in alive):
            return
        seen.add(k)
        out.append({"id": hashlib.sha1(k.encode()).hexdigest()[:12], "kind": "folder", "path": str(p),
                    "bytes": _folder_size(p)})

    loc = _clean_path(info.get("InstallLocation"))
    if loc and os.path.isdir(loc):
        add_dir(Path(loc))
    bases = [os.environ.get(v) for v in ("ProgramFiles", "ProgramFiles(x86)", "ProgramData", "LOCALAPPDATA", "APPDATA")]
    bases += [os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")]
    for base in filter(None, bases):
        with contextlib.suppress(OSError):
            for d in Path(base).iterdir():
                n = _norm(d.name)
                if not d.is_dir():
                    continue
                if n == name:
                    add_dir(d)
                elif pub and n == pub:  # editor\app
                    with contextlib.suppress(OSError):
                        for sub in d.iterdir():
                            if sub.is_dir() and _norm(sub.name) == name:
                                add_dir(sub)
    # claves del registro
    for h in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for v in ((0,) if h == winreg.HKEY_CURRENT_USER else (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY)):
            with contextlib.suppress(OSError), winreg.OpenKey(h, "SOFTWARE", 0, winreg.KEY_READ | v) as sw:
                for i in range(winreg.QueryInfoKey(sw)[0]):
                    with contextlib.suppress(OSError):
                        sk = winreg.EnumKey(sw, i)
                        n = _norm(sk)
                        if n in NEVER_LEFTOVER or not n:
                            continue
                        paths_ = []
                        if n == name:
                            paths_.append(f"SOFTWARE\\{sk}")
                        elif pub and n == pub:
                            with winreg.OpenKey(sw, sk) as pk:
                                for j in range(winreg.QueryInfoKey(pk)[0]):
                                    sub = winreg.EnumKey(pk, j)
                                    if _norm(sub) == name:
                                        paths_.append(f"SOFTWARE\\{sk}\\{sub}")
                        for rp in paths_:
                            full = f"{HIVE_NAME[h]}\\{rp}"
                            if full.lower() not in seen:
                                seen.add(full.lower())
                                out.append({"id": hashlib.sha1(f"{full}|{v}".lower().encode()).hexdigest()[:12],
                                            "kind": "key", "path": full, "view": v, "bytes": 0})
    return out


def _delete_tree(hive, path: str, view: int) -> None:
    with winreg.OpenKey(hive, path, 0, winreg.KEY_ALL_ACCESS | view) as k:
        while True:
            try:
                sub = winreg.EnumKey(k, 0)
            except OSError:
                break
            _delete_tree(hive, f"{path}\\{sub}", view)
    winreg.DeleteKeyEx(hive, path, winreg.KEY_WOW64_64KEY if view == 0 else view, 0)


def remove_leftovers(app_id: str, ids: list[str]) -> dict:
    """Carpetas a la papelera; claves exportadas a backups\\*.reg y quitadas. Devuelve lo hecho y lo que falló."""
    job = _jobs.get(app_id) or {}
    items = [i for i in job.get("leftovers", []) if i["id"] in set(ids)]
    done, failed = [], []
    folders = [i for i in items if i["kind"] == "folder"]
    for f in folders:
        (done if cleanup.to_recycle_bin([Path(f["path"])]) and not os.path.exists(f["path"]) else failed).append(f["id"])
    BACKUPS.mkdir(parents=True, exist_ok=True)
    for k in (i for i in items if i["kind"] == "key"):
        hive_s, _, sub = k["path"].partition("\\")
        hive = winreg.HKEY_CURRENT_USER if hive_s == "HKCU" else winreg.HKEY_LOCAL_MACHINE
        backup = BACKUPS / f"{time.strftime('%Y%m%d-%H%M%S')}-{k['id']}.reg"
        flag = ["/reg:32"] if k.get("view") == winreg.KEY_WOW64_32KEY else ["/reg:64"]
        try:  # sin copia de seguridad (reg colgado o fallido) no se borra nada
            r = subprocess.run(["reg", "export", k["path"], str(backup), "/y", *flag], capture_output=True,
                               creationflags=CREATE_NO_WINDOW, timeout=60)
        except (OSError, subprocess.SubprocessError):
            r = subprocess.CompletedProcess([], 1)
        try:
            if r.returncode != 0:
                raise OSError("backup")
            _delete_tree(hive, sub, k.get("view") or 0)
            done.append(k["id"])
        except OSError:
            failed.append(k["id"])
    job["leftovers"] = [i for i in job.get("leftovers", []) if i["id"] not in done]
    return {"done": done, "failed": failed, "backups": str(BACKUPS)}
