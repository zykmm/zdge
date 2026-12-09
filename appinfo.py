"""Nombre e icono originales de cada app, leídos de su .exe igual que los enseña Windows.

- Nombre: la "Descripción del archivo" del .exe (Brave Browser, Epic Games Launcher...), o el nombre del producto si
  la descripción no sirve (vacía, o solo repite el nombre del .exe).
- Icono: el del propio .exe a 256x256 (nítido en pantallas 4K), como PNG con transparencia. Se guarda en
  data/icons/ para no volver a extraerlo.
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
    """'EpicGamesLauncher' -> 'Epic Games Launcher', 'claude' -> 'Claude', 'GhostTune.Sensors' -> 'GhostTune Sensors'."""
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


def icon_png(path: str, cache_dir: Path | None = None) -> bytes | None:
    """Icono del .exe a 256x256 en PNG, o None si no tiene (apps de la Store, procesos protegidos...)."""
    p = Path(path)
    try:
        key = hashlib.sha1(f"{p}|{p.stat().st_mtime_ns}|{ICON_SIZE}".encode()).hexdigest()[:20]
    except OSError:
        return None
    cached = cache_dir / f"{key}.png" if cache_dir else None
    if cached and cached.exists():
        return cached.read_bytes() or None  # vacío = ya se intentó y no tiene icono
    hicon, iid = wintypes.HICON(), wintypes.UINT()
    n = _user32.PrivateExtractIconsW(str(p), 0, ICON_SIZE, ICON_SIZE, ctypes.byref(hicon), ctypes.byref(iid), 1, 0)
    png = None
    if n not in (0, 0xFFFFFFFF) and hicon:
        try:
            png = _hicon_to_png(hicon)
        finally:
            _user32.DestroyIcon(hicon)
    if cached:
        with contextlib.suppress(OSError):
            cached.parent.mkdir(parents=True, exist_ok=True)
            cached.write_bytes(png or b"")
    return png
