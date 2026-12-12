"""Actualizaciones de ZDGE desde las releases de GitHub.

- check(): cada 6 h como mucho pregunta a GitHub cuál es la última release publicada (no borradores ni previas) y la
  compara con la versión instalada (version.txt, que escribe scripts/build-release.ps1).
- install(): descarga ZDGE-<versión>-setup.exe de esa release, comprueba su SHA256 con el SHA256SUMS.txt publicado
  junto a él y abre el instalador con --update: actualiza en su sitio (ajustes y estadísticas se conservan) y vuelve
  a abrir ZDGE. Si la huella no coincide, el archivo se borra y no se ejecuta nada.

A GitHub solo se le pide la página pública de la release: ningún dato del PC ni del usuario.
GPL-3.0-only.
"""
from __future__ import annotations

import contextlib
import ctypes
import hashlib
import json
import re
import time
import urllib.request
from pathlib import Path

REPO = "zykmm/zdge"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
CHECK_EVERY = 6 * 3600
HEADERS = {"User-Agent": "ZDGE-updater", "Accept": "application/vnd.github+json"}
TRUSTED = ("https://github.com/", "https://objects.githubusercontent.com/",
           "https://release-assets.githubusercontent.com/")


def current_version(root: Path) -> str:
    """La versión instalada: version.txt (instalador) o, desde el código fuente, la de native/Cargo.toml."""
    with contextlib.suppress(OSError):
        return (root / "version.txt").read_text(encoding="utf-8").strip()
    with contextlib.suppress(OSError):
        m = re.search(r'^version\s*=\s*"([^"]+)"', (root / "native" / "Cargo.toml").read_text(encoding="utf-8"), re.M)
        if m:
            return m.group(1)
    return "0"


def parse(v: str) -> tuple[int, ...]:
    """'v1.2.10' -> (1, 2, 10). Lo que no es número se ignora (1.3.0-beta -> (1, 3, 0))."""
    return tuple(int(x) for x in re.findall(r"\d+", v.lstrip("vV").split("-")[0])[:4]) or (0,)


def newer(latest: str, current: str) -> bool:
    return parse(latest) > parse(current)


def _get(url: str, timeout: float = 15) -> bytes:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 (solo https de GitHub)
        return r.read()


def _release(rel: dict, current: str) -> dict:
    latest = str(rel.get("tag_name") or "").lstrip("vV")
    assets = {a.get("name"): a for a in rel.get("assets") or []}
    setup = assets.get(f"ZDGE-{latest}-setup.exe") or {}
    sums = assets.get("SHA256SUMS.txt") or {}
    ok = bool(setup.get("browser_download_url")) and bool(sums.get("browser_download_url"))
    return {"current": current, "latest": latest, "available": ok and newer(latest, current),
            "notes": str(rel.get("body") or "")[:2000], "page": rel.get("html_url") or f"https://github.com/{REPO}/releases",
            "setup": setup.get("browser_download_url"), "sums": sums.get("browser_download_url"),
            "size": setup.get("size") or 0, "checked": time.time()}


def check(root: Path, data: Path, force: bool = False) -> dict:
    """¿Hay versión nueva? Con caché de 6 h en data/update.json; sin conexión devuelve lo último que se supo."""
    current = current_version(root)
    cache = data / "update.json"
    old: dict = {}
    with contextlib.suppress(OSError, ValueError):
        old = json.loads(cache.read_text(encoding="utf-8"))
    if old and not force and time.time() - old.get("checked", 0) < CHECK_EVERY:
        old.update(current=current, available=bool(old.get("setup")) and newer(old.get("latest", "0"), current))
        return old
    try:
        rel = json.loads(_get(API, timeout=10))
        if rel.get("draft") or rel.get("prerelease"):
            raise ValueError("sin release estable")
        info = _release(rel, current)
    except Exception as e:  # sin internet, GitHub caído, límite de peticiones: no es un error de ZDGE
        info = dict(old) if old else {"current": current, "latest": "", "available": False}
        info.update(current=current, error=str(e), checked=time.time(),
                    available=bool(info.get("setup")) and newer(info.get("latest", "0"), current))
    with contextlib.suppress(OSError):
        data.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(info), encoding="utf-8")
    return info


def _expected_hash(sums: str, name: str) -> str | None:
    for line in sums.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[-1].lstrip("*") == name and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            return parts[0].lower()
    return None


def download(info: dict, folder: Path, progress=None) -> Path:
    """Descarga el instalador de la release y lo verifica. progress(bytes, total)."""
    url, sums_url, latest = info.get("setup") or "", info.get("sums") or "", info.get("latest") or ""
    if not (url.startswith(TRUSTED) and sums_url.startswith(TRUSTED)):
        raise ValueError("la descarga no viene de GitHub")
    name = f"ZDGE-{latest}-setup.exe"
    expected = _expected_hash(_get(sums_url, timeout=20).decode("utf-8", "replace"), name)
    if not expected:
        raise ValueError("la release no publica la huella del instalador")
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("ZDGE-*-setup.exe*"):  # instaladores de actualizaciones anteriores
        with contextlib.suppress(OSError):
            old.unlink()
    part, dest = folder / f"{name}.part", folder / name
    h, got = hashlib.sha256(), 0
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=30) as r, open(part, "wb") as f:  # noqa: S310
        total = int(r.headers.get("Content-Length") or info.get("size") or 0)
        while chunk := r.read(256 * 1024):
            f.write(chunk)
            h.update(chunk)
            got += len(chunk)
            if progress:
                progress(got, total)
    if h.hexdigest() != expected:
        part.unlink(missing_ok=True)
        raise ValueError("la huella SHA256 del instalador no coincide: no se ejecuta")
    part.replace(dest)
    return dest


def run_setup(exe: Path) -> bool:
    """Abre el instalador en modo actualización (con el aviso de UAC si ZDGE está instalado para todo el PC)."""
    r = ctypes.windll.shell32.ShellExecuteW(None, "open", str(exe), "--update", str(exe.parent), 1)
    return r > 32
