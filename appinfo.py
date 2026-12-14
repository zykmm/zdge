"""Nombre e icono originales de cada app, leídos de su .exe igual que los enseña Windows.

- Nombre: la "Descripción del archivo" del .exe (Brave Browser, Epic Games Launcher...), o el nombre del producto si
  la descripción no sirve (vacía, o solo repite el nombre del .exe).
- Icono: el del propio .exe a 256x256 (nítido en pantallas 4K), como PNG con transparencia; si el .exe no trae
  (apps de la Store y del sistema), el logo que declara su paquete; y si tampoco, el icono genérico de aplicación
  de Windows, como hace el Administrador de tareas. Se guarda en data/icons/ para no volver a extraerlo.
"""
import contextlib
import ctypes
import hashlib
import io
import re
from ctypes import wintypes
from functools import lru_cache
from pathlib import Path

ICON_SIZE = 256

_ver = ctypes.WinDLL("version")
_ver.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
_ver.GetFileVersionInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
_ver.VerQueryValueW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p),
                                ctypes.POINTER(wintypes.UINT)]
_user32, _gdi32 = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
_user32.PrivateExtractIconsW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                         ctypes.POINTER(wintypes.HICON), ctypes.POINTER(wintypes.UINT),
                                         wintypes.UINT, wintypes.UINT]
_user32.PrivateExtractIconsW.restype = wintypes.UINT
_user32.GetIconInfo.argtypes = [wintypes.HICON, ctypes.c_void_p]
_user32.DestroyIcon.argtypes = [wintypes.HICON]
_user32.GetDC.restype = wintypes.HDC
_user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
_gdi32.GetObjectW.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p]
_gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p,
                             ctypes.c_void_p, wintypes.UINT]
_gdi32.DeleteObject.argtypes = [wintypes.HANDLE]


class _ICONINFO(ctypes.Structure):
    _fields_ = [("fIcon", wintypes.BOOL), ("xHotspot", wintypes.DWORD), ("yHotspot", wintypes.DWORD),
                ("hbmMask", wintypes.HBITMAP), ("hbmColor", wintypes.HBITMAP)]


class _BITMAP(ctypes.Structure):
    _fields_ = [("bmType", wintypes.LONG), ("bmWidth", wintypes.LONG), ("bmHeight", wintypes.LONG),
                ("bmWidthBytes", wintypes.LONG), ("bmPlanes", wintypes.WORD), ("bmBitsPixel", wintypes.WORD),
                ("bmBits", ctypes.c_void_p)]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


def _version_strings(path: str) -> dict[str, str]:
    size = _ver.GetFileVersionInfoSizeW(path, None)
    if not size:
        return {}
    buf = ctypes.create_string_buffer(size)
    if not _ver.GetFileVersionInfoW(path, 0, size, buf):
        return {}
    ptr, n = ctypes.c_void_p(), wintypes.UINT()
    langs = []
    if _ver.VerQueryValueW(buf, r"\VarFileInfo\Translation", ctypes.byref(ptr), ctypes.byref(n)) and n.value >= 4:
        words = (wintypes.WORD * (n.value // 2)).from_address(ptr.value)
        langs = [f"{words[i]:04x}{words[i + 1]:04x}" for i in range(0, len(words) - 1, 2)]
    langs += ["040904b0", "040904e4", "000004b0", "0c0a04b0"]
    out = {}
    for key in ("FileDescription", "ProductName"):
        for lang in langs:
            if _ver.VerQueryValueW(buf, rf"\StringFileInfo\{lang}\{key}", ctypes.byref(ptr), ctypes.byref(n)) \
                    and n.value > 1 and ptr.value:
                s = ctypes.wstring_at(ptr.value, n.value).split("\x00")[0].strip()
                if s:
                    out[key] = s
                    break
    return out


def _squash(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _useful(s: str | None, stem: str) -> bool:
    return bool(s) and len(s) <= 48 and not s.lower().endswith(".exe") and _squash(s) != _squash(stem)


def pretty_stem(stem: str) -> str:
    """'EpicGamesLauncher' -> 'Epic Games Launcher', 'claude' -> 'Claude', 'GhostTune.Sensors' -> 'GhostTune Sensors',
    'SilverPalaceClient-Win64-Shipping' -> 'Silver Palace Client' (el sufijo de Unreal no es parte del nombre)."""
    stem = re.sub(r"-(Win64|WinGDK|Win32)-Shipping$", "", stem, flags=re.I)
    s = re.sub(r"[-_.]+", " ", stem).strip()
    s = re.sub(r"(?<=[a-z])(?=[A-Z][a-z])", " ", s)
    return s[:1].upper() + s[1:] if s else stem


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("®", "").replace("™", "").replace("(R)", "").replace("(TM)", "")).strip()


@lru_cache(maxsize=512)
def title(path: str, fallback: str = "") -> str:
    """'C:/.../brave.exe' -> 'Brave Browser'. fallback: el nombre del .exe si no hay ruta."""
    stem = Path(path).stem if path else Path(fallback).stem
    info = {}
    with contextlib.suppress(OSError, ValueError):
        info = _version_strings(path) if path else {}
    names = [_clean(info[k]) for k in ("FileDescription", "ProductName") if info.get(k)]
    for s in names:
        if _useful(s, stem):
            return s
    for s in names:  # repite el nombre del .exe pero bien escrito ('Claude' para claude.exe)
        if _squash(s) == _squash(stem) and s != s.lower():
            return s
    return pretty_stem(stem)


def _hicon_to_png(hicon) -> bytes | None:
    from PIL import Image  # solo hace falta al extraer un icono nuevo

    ii = _ICONINFO()
    if not _user32.GetIconInfo(hicon, ctypes.byref(ii)):
        return None
    try:
        bm = _BITMAP()
        if not ii.hbmColor or not _gdi32.GetObjectW(ii.hbmColor, ctypes.sizeof(bm), ctypes.byref(bm)):
            return None
        w, h = bm.bmWidth, bm.bmHeight

        def bits(hbm):
            bih = _BITMAPINFOHEADER(biSize=ctypes.sizeof(_BITMAPINFOHEADER), biWidth=w, biHeight=-h, biPlanes=1,
                                    biBitCount=32, biCompression=0)
            buf = ctypes.create_string_buffer(w * h * 4)
            hdc = _user32.GetDC(None)
            try:
                ok = _gdi32.GetDIBits(hdc, hbm, 0, h, buf, ctypes.byref(bih), 0)
            finally:
                _user32.ReleaseDC(None, hdc)
            return buf.raw if ok else None

        color = bits(ii.hbmColor)
        if not color:
            return None
        img = Image.frombuffer("RGBA", (w, h), color, "raw", "BGRA", 0, 1)
        if img.getchannel("A").getextrema() == (0, 0):  # icono antiguo sin canal alfa: la transparencia va en la máscara
            mask = bits(ii.hbmMask)
            if mask:
                m = Image.frombuffer("RGBA", (w, h), mask, "raw", "BGRA", 0, 1).convert("L")
                img.putalpha(m.point(lambda v: 0 if v > 127 else 255))
            else:
                img.putalpha(255)
        if img.getchannel("A").getbbox() is None:
            return None
        out = io.BytesIO()
        img.save(out, "PNG", optimize=True)
        return out.getvalue()
    finally:
        for hbm in (ii.hbmColor, ii.hbmMask):
            if hbm:
                _gdi32.DeleteObject(hbm)


IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".bmp", ".webp")


def _image_png(path: Path) -> bytes | None:
    """Una imagen (.png/.jpg del launcher o de la Store) como icono cuadrado de 256 px con transparencia."""
    from PIL import Image

    try:
        with Image.open(path) as im:
            im = im.convert("RGBA")
    except (OSError, ValueError):
        return None
    if (bbox := im.getchannel("A").getbbox()) is None:
        return None
    im = im.crop(bbox)  # los logos de la Store traen margen transparente: el icono llena su hueco como los demás
    side = max(im.size)
    sq = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    sq.paste(im, ((side - im.width) // 2, (side - im.height) // 2))
    sq = sq.resize((ICON_SIZE, ICON_SIZE), Image.LANCZOS)
    out = io.BytesIO()
    sq.save(out, "PNG", optimize=True)
    return out.getvalue()


def _exe_png(path: Path) -> bytes | None:
    hicon, iid = wintypes.HICON(), wintypes.UINT()
    n = _user32.PrivateExtractIconsW(str(path), 0, ICON_SIZE, ICON_SIZE, ctypes.byref(hicon), ctypes.byref(iid), 1, 0)
    if n in (0, 0xFFFFFFFF) or not hicon:
        return None
    try:
        return _hicon_to_png(hicon)
    finally:
        _user32.DestroyIcon(hicon)


_QUAL = re.compile(r"\.(?:(?:scale|targetsize)-(\d+))?(?:_altform-([a-z]+))?(?:_[a-z]+-[a-z]+)*$", re.I)


def _best_asset(folder: Path, logo: str) -> Path | None:
    """'Assets\\AppList.png' -> la variante más nítida que exista: AppList.targetsize-256_altform-unplated.png, ...
    'unplated' es el icono sin la placa de color de fondo, el que Windows enseña en la barra de tareas."""
    rel = Path(logo.replace("\\", "/"))
    base, ext = rel.stem.lower(), rel.suffix.lower()
    exact = folder / rel
    best, score = (exact if exact.is_file() else None), -1.0
    with contextlib.suppress(OSError):
        for f in (folder / rel.parent).iterdir():
            n = f.name.lower()
            if not (n.startswith(base + ".") and n.endswith(ext)):
                continue
            m = _QUAL.search(n[len(base):-len(ext)] if ext else n[len(base):])
            if not m:
                continue
            size, alt = int(m.group(1) or 100), (m.group(2) or "").lower()
            sc = size + (1000 if alt == "unplated" else 0) - (2000 if alt in ("lightunplated", "colorful") else 0)
            sc -= 500 if "theme-light" in n or "contrast" in n else 0
            if sc > score:
                best, score = f, sc
    return best


def package_logo(path: str) -> Path | None:
    """Logo de una app de la Store o del sistema (WindowsApps, SystemApps): el .exe no trae icono, lo declara el
    AppxManifest.xml de su paquete. Busca el manifiesto subiendo desde el .exe y elige el logo de su aplicación."""
    p = Path(path)
    for folder in list(p.parents)[:12]:
        xml = ""
        for name in ("AppxManifest.xml", "MicrosoftGame.config"):  # MicrosoftGame.config: juegos de Xbox para PC
            with contextlib.suppress(OSError):
                xml = (folder / name).read_text(encoding="utf-8", errors="ignore")
                break
        if not xml:
            continue
        rel = str(p.relative_to(folder)).replace("/", "\\").lower()
        apps = re.findall(r"<Application\b(.*?)</Application>", xml, re.S | re.I) or [xml]
        app = next((a for a in apps if f'executable="{rel}"' in a.lower()), apps[0])
        for attr in ("Square44x44Logo", "Square150x150Logo", "StoreLogo", "Logo"):
            if m := re.search(rf'\b{attr}="([^"]+)"', app) or re.search(rf"<{attr}>([^<]+)</{attr}>", xml):
                if found := _best_asset(folder, m.group(1)):
                    return found
        return None
    return None


@lru_cache(maxsize=1)
def generic_png() -> bytes | None:
    """El icono genérico de aplicación de Windows (shell32.dll, índice 2)."""
    import os

    hicon, iid = wintypes.HICON(), wintypes.UINT()
    dll = str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "shell32.dll")
    n = _user32.PrivateExtractIconsW(dll, 2, ICON_SIZE, ICON_SIZE, ctypes.byref(hicon), ctypes.byref(iid), 1, 0)
    if n in (0, 0xFFFFFFFF) or not hicon:
        return None
    try:
        return _hicon_to_png(hicon)
    finally:
        _user32.DestroyIcon(hicon)


def icon_png(path: str, cache_dir: Path | None = None, generic: bool = True) -> bytes | None:
    """Icono a 256x256 en PNG con transparencia: de un .exe/.ico, de una imagen, o del logo de su paquete de la Store.
    None si de verdad no tiene (procesos protegidos del sistema)."""
    p = Path(path)
    try:
        key = hashlib.sha1(f"v2|{p}|{p.stat().st_mtime_ns}|{ICON_SIZE}|{generic}".encode()).hexdigest()[:20]
    except OSError:
        return None
    cached = cache_dir / f"{key}.png" if cache_dir else None
    if cached and cached.exists():
        return cached.read_bytes() or None  # vacío = ya se intentó y no tiene icono
    if p.suffix.lower() in IMAGE_SUFFIXES:
        png = _image_png(p)
    else:
        png = _exe_png(p)
        if png is None and (logo := package_logo(str(p))):
            png = _image_png(logo)
        if png is None and generic and p.suffix.lower() == ".exe":
            png = generic_png()  # como el Administrador de tareas: el icono de aplicación de Windows
    if cached:
        with contextlib.suppress(OSError):
            cached.parent.mkdir(parents=True, exist_ok=True)
            cached.write_bytes(png or b"")
    return png


def best_icon(sources: list[str], cache_dir: Path | None = None) -> bytes | None:
    """El primer icono de verdad entre varias fuentes (icono del launcher, .exe, caché de la tienda); si ninguna lo
    tiene, el genérico de Windows."""
    for src in sources:
        if src and (png := icon_png(src, cache_dir, generic=False)):
            return png
    return generic_png() if any(sources) else None
