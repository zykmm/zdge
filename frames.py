"""Capturas de PresentMon comprimidas sin perder ningún dato: frames-AAAAMMDD-HHMMSS.zcsv en vez del .csv.

Un CSV de PresentMon ocupa ~250 B por fotograma (28 columnas con números como 19.93630000000000): una partida de 3 h
a 250 FPS son ~700 MB. Aquí se guarda lo mismo por columnas y cada número como entero exacto (19.9363 -> 199363 con 4
decimales), con la diferencia respecto al anterior en las columnas que solo crecen (tiempos), bytes agrupados por
peso y zstd. Todas las filas y columnas siguen ahí, y cada valor vuelve idéntico (el mismo número; solo se pierden
los ceros de relleno del final). compress() lo comprueba valor a valor antes de borrar el CSV.

Formato: b"ZCSV1\\n" + cabecera JSON + "\\n" + bloques [8 bytes de longitud + zstd(bloque)] de BLOCK filas.
"""
from __future__ import annotations

import contextlib
import csv
import io
import itertools
import json
import os
import re
import struct
from array import array
from pathlib import Path

from compression import zstd

MAGIC = b"ZCSV1\n"
EXT = ".zcsv"
BLOCK = 131_072
LEVEL = 12
MAX_DEC = 12
_NUM = re.compile(r"-?\d+(?:\.\d*)?\Z")
_TYPE = {1: "B", 2: "H", 4: "I", 8: "Q"}


def resolve(path: Path) -> Path:
    """La captura, esté como .csv o ya comprimida (las sesiones guardan el nombre .csv)."""
    path = Path(path)
    if path.exists():
        return path
    z = path.with_suffix(EXT)
    return z if z.exists() else path


def exists(path: Path) -> bool:
    return resolve(path).exists()


# ------------------------------------------------------------------ codificación de una columna
def _num(s: str):
    """'19.93630000000000' -> (199363, 4) · 'NA'/'' -> None · no numérico -> False."""
    if s == "NA" or s == "":
        return None
    if not _NUM.match(s):
        return False
    if "." in s:
        ip, fp = s.split(".")
        fp = fp.rstrip("0")
        return int((ip or "0") + fp) if not ip.startswith("-") else -int(ip[1:] + fp or "0"), len(fp)
    return int(s), 0


def _width(m: int) -> int | None:
    for w in (1, 2, 4, 8):
        if m < 1 << (8 * w):
            return w
    return None


def _pack(vals: list[int], w: int) -> bytes:
    raw = array(_TYPE[w], vals).tobytes()
    return b"".join(raw[i::w] for i in range(w))  # primero todos los bytes bajos, luego los altos: comprime mucho más


def _unpack(data: bytes, w: int, n: int) -> list[int]:
    out = bytearray(n * w)
    for i in range(w):
        out[i::w] = data[i * n:(i + 1) * n]
    return array(_TYPE[w], bytes(out)).tolist()


def _zz(v: int) -> int:
    return v << 1 if v >= 0 else (-v << 1) - 1


def _unzz(u: int) -> int:
    return u >> 1 if not u & 1 else -((u + 1) >> 1)


def _encode_col(vals: list[str]) -> tuple[dict, bytes]:
    parsed = [_num(v) for v in vals]
    if all(p is not False for p in parsed):
        dec = max((p[1] for p in parsed if p), default=0)
        if dec <= MAX_DEC:
            na = [p is None for p in parsed]
            ints, last = [], 0
            for p in parsed:
                if p is not None:
                    last = p[0] * 10 ** (dec - p[1])
                ints.append(last)
            deltas = [b - a for a, b in zip([0] + ints, ints)]
            use_delta = max(map(abs, deltas), default=0) < max(map(abs, ints), default=0)
            src = deltas if use_delta else ints
            zz = [_zz(v) for v in src]
            w = _width(max(zz, default=0))
            if w:
                body = (bytes(na) if any(na) else b"") + _pack(zz, w)
                return {"k": "n", "d": dec, "delta": use_delta, "w": w, "na": any(na), "len": len(body)}, body
    uniq = list(dict.fromkeys(vals))
    idx = {v: i for i, v in enumerate(uniq)}
    w = _width(len(uniq)) or 8
    body = _pack([idx[v] for v in vals], w)
    return {"k": "t", "vals": uniq, "w": w, "len": len(body)}, body


def _decode_col(meta: dict, body: bytes, n: int) -> list:
    """Valores de la columna: int/float exactos para las numéricas ('NA' donde no había dato), str para el resto."""
    if meta["k"] == "t":
        vals = meta["vals"]
        return [vals[i] for i in _unpack(body, meta["w"], n)]
    na = body[:n] if meta["na"] else None
    zz = _unpack(body[n:] if na else body, meta["w"], n)
    ints = [_unzz(u) for u in zz]
    if meta["delta"]:
        ints = list(itertools.accumulate(ints))
    d = meta["d"]
    out = ints if d == 0 else [v / 10 ** d for v in ints]  # int/int en Python redondea igual que float("19.9363")
    if na:
        out = ["NA" if f else v for v, f in zip(out, na)]
    return out


def _encode_block(rows: list[list[str]], ncols: int) -> bytes:
    metas, bodies = [], []
    for c in range(ncols):
        m, b = _encode_col([r[c] for r in rows])
        metas.append(m)
        bodies.append(b)
    meta = json.dumps({"n": len(rows), "cols": metas}, separators=(",", ":")).encode()
    return struct.pack("<I", len(meta)) + meta + b"".join(bodies)


def _blocks(path: Path):
    with open(path, "rb") as f:
        if f.read(len(MAGIC)) != MAGIC:
            raise ValueError(f"{path}: no es una captura comprimida de ZDGE")
        head = json.loads(f.readline())
        yield head
        while hdr := f.read(8):
            (size,) = struct.unpack("<Q", hdr)
            raw = zstd.decompress(f.read(size))
            (mlen,) = struct.unpack("<I", raw[:4])
            meta = json.loads(raw[4:4 + mlen])
            yield meta, memoryview(raw)[4 + mlen:]


# ------------------------------------------------------------------ lectura
class _Reader:
    """Como csv.DictReader: .fieldnames y filas {columna: valor}. En .zcsv los números ya vienen como número."""

    def __init__(self, path: Path, wanted: list[str] | None):
        self.path, self.wanted = resolve(path), wanted
        self._f = None
        with open(self.path, "rb") as probe:
            packed = probe.read(len(MAGIC)) == MAGIC  # por el contenido, no por la extensión (.zcsv.tmp al verificar)
        if packed:
            self._gen = self._zrows()
            head = next(self._gen)
            self.fieldnames = head
        else:
            self._f = open(self.path, newline="", encoding="utf-8-sig", errors="replace")  # PresentMon 2 pone BOM
            self._dr = csv.DictReader(self._f)
            self.fieldnames = self._dr.fieldnames or []
            self._gen = iter(self._dr)

    def _zrows(self):
        it = _blocks(self.path)
        head = next(it)
        cols = head["cols"]
        keep = [i for i, c in enumerate(cols) if self.wanted is None or c in self.wanted]
        names = [cols[i] for i in keep]
        yield cols
        odd = {i: r for i, r in head.get("odd", [])}

        def short(r: list[str]) -> dict:  # como csv.DictReader: lo que falta, None; lo que sobra, fuera
            return {cols[k]: r[k] if k < len(r) else None for k in keep}
        n_out = 0
        for meta, data in it:
            n = meta["n"]
            pos, colvals = 0, {}
            for i, m in enumerate(meta["cols"]):
                if i in keep:
                    colvals[i] = _decode_col(m, bytes(data[pos:pos + m["len"]]), n)
                pos += m["len"]
            for j in range(n):
                while n_out in odd:  # filas raras (p. ej. la última, cortada al cerrar el juego), en su sitio
                    yield short(odd.pop(n_out))
                    n_out += 1
                yield {names[x]: colvals[i][j] for x, i in enumerate(keep)}
                n_out += 1
        for k in sorted(odd):
            yield short(odd[k])

    def __iter__(self):
        return self._gen

    def close(self):
        if self._f:
            self._f.close()
        elif hasattr(self._gen, "close"):
            self._gen.close()  # cierra el archivo que el generador tiene abierto

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def reader(path: Path, wanted: list[str] | None = None) -> _Reader:
    """Lee una captura (.csv o .zcsv). wanted: solo esas columnas (en .zcsv no se descomprime el resto)."""
    return _Reader(Path(path), wanted)


# ------------------------------------------------------------------ escritura
def _fmt(v) -> str:
    if isinstance(v, float):
        s = repr(v)
        return s[:-2] if s.endswith(".0") else s
    return str(v)


def export_csv(src: Path, dst: Path) -> None:
    """Vuelve a CSV normal (para abrirlo en otras herramientas). Mismos valores, sin los ceros de relleno."""
    with reader(src) as r, open(dst, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(r.fieldnames)
        for row in r:
            w.writerow([_fmt(row.get(c, "")) for c in r.fieldnames])


def _same(a: str, b) -> bool:
    if isinstance(b, str):
        return a == b
    try:
        return float(a) == b
    except ValueError:
        return False


def compress(src: Path, level: int = LEVEL) -> Path:
    """frames-X.csv -> frames-X.zcsv. Se comprueba valor a valor contra el CSV y solo entonces se borra el CSV."""
    src = Path(src)
    dst, tmp = src.with_suffix(EXT), src.with_suffix(f"{EXT}.{os.getpid()}.tmp")  # propio: otro puede estar bloqueado
    try:
        _write(src, tmp, level)
        _verify(src, tmp)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    os.replace(tmp, dst)
    src.unlink()
    return dst


def _write(src: Path, tmp: Path, level: int) -> None:
    size = src.stat().st_size
    with open(src, newline="", encoding="utf-8-sig", errors="replace") as f:
        rd = csv.reader(f)
        head = next(rd, None)
        if not head:
            raise ValueError(f"{src}: vacío")
        odd, block, count = [], [], 0
        with open(tmp, "wb") as out:
            out.write(MAGIC)
            pending = io.BytesIO()
            for row in rd:
                if len(row) != len(head):
                    odd.append([count, row])
                else:
                    block.append(row)
                count += 1
                if len(block) >= BLOCK:
                    z = zstd.compress(_encode_block(block, len(head)), level)
                    pending.write(struct.pack("<Q", len(z)) + z)
                    block = []
            if block:
                z = zstd.compress(_encode_block(block, len(head)), level)
                pending.write(struct.pack("<Q", len(z)) + z)
            out.write(json.dumps({"cols": head, "rows": count, "odd": odd, "source": src.name, "size": size},
                                 ensure_ascii=False).encode() + b"\n")
            out.write(pending.getvalue())


def _verify(csv_path: Path, z_path: Path) -> None:
    with open(csv_path, newline="", encoding="utf-8-sig", errors="replace") as f:
        rd = csv.reader(f)
        head = next(rd)
        with _Reader(z_path, None) as zr:
            if zr.fieldnames != head:
                raise ValueError("cabecera distinta")
            zit = iter(zr)
            for i, row in enumerate(rd):
                got = next(zit, None)
                if got is None:
                    raise ValueError("faltan filas")
                for c, v in zip(head, row):
                    if c in got and not _same(v, got[c]):
                        raise ValueError(f"fila {i}, {c}: {v!r} != {got[c]!r}")
            if next(zit, None) is not None:
                raise ValueError("sobran filas")


def in_use(path: Path) -> bool:
    """¿Lo tiene abierto otro proceso (PresentMon escribiendo la partida en curso)? Abrirlo sin compartir falla."""
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                wintypes.DWORD, wintypes.HANDLE]
    h = k32.CreateFileW(str(path), 0x80000000, 0, None, 3, 0x80, None)  # GENERIC_READ, sin compartir, OPEN_EXISTING
    if h in (None, wintypes.HANDLE(-1).value):
        return ctypes.get_last_error() == 32  # ERROR_SHARING_VIOLATION
    k32.CloseHandle(h)
    return False


def _source_size(z: Path) -> int | None:
    with contextlib.suppress(OSError, ValueError), open(z, "rb") as f:
        if f.read(len(MAGIC)) == MAGIC:
            return json.loads(f.readline()).get("size")
    return None


def compress_pending(reports: Path, skip: set[str] = frozenset(), min_age_s: float = 180) -> list[tuple[str, int, int]]:
    """Comprime las capturas .csv terminadas (no la de la partida en curso). [(nombre, bytes antes, bytes después)]."""
    import time
    done = []
    for t in Path(reports).glob("frames-*.tmp"):  # restos de un intento que se cortó (apagado, cierre forzado)
        with contextlib.suppress(OSError):
            if time.time() - t.stat().st_mtime > 3600:
                t.unlink()
    for f in sorted(Path(reports).glob("frames-*.csv")):
        if f.name in skip or time.time() - f.stat().st_mtime < min_age_s or in_use(f):
            continue
        if _source_size(f.with_suffix(EXT)) == f.stat().st_size:  # ya comprimida y verificada; el CSV no se pudo borrar
            with contextlib.suppress(OSError):
                f.unlink()
            continue
        before = f.stat().st_size
        with contextlib.suppress(OSError, ValueError):
            z = compress(f)
            done.append((f.name, before, z.stat().st_size))
    return done
