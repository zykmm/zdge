"""Restaurar lo que tocó una partida (procesos, energía, red), también tras un cierre forzado. Lo que se
deshace con administrador sale de los diarios de confianza (paths.read_state). GPL-3.0-only."""
import contextlib
import time
from pathlib import Path

import psutil

import games
import native
import paths
from gm_consts import NEVER_SUSPEND


def _try(fn, *args) -> bool:
    try:
        return fn(*args) is not False
    except psutil.Error:
        return False


# lo que una partida puede dejar a medias: con uno de estos sin restaurar no empieza otra sesión
PENDING = ("session_state.json", "power_mode.json", "cpu_awake.json")


def restore_power(data_dir: Path) -> None:
    """Devuelve la energía a como estaba antes de la partida (también tras un cierre forzado)."""
    _restore_cpu_idle(data_dir)
    _restore_mode(data_dir)


def _restore_cpu_idle(data_dir: Path) -> None:
    """El reposo del procesador, en el plan en el que se quitó aunque ahora haya otro activo."""
    path = data_dir / "cpu_awake.json"
    try:
        rec = paths.read_state(path)
        if rec is None:
            return
        plan, prev = str(rec["plan"]), int(rec["prev"])
        gone = native.idle_disabled(plan) is None  # borraste ese plan: no queda nada que devolver
        if gone or native.set_idle_disabled(plan, prev):
            paths.drop_state(path)
    except paths.Untrusted as e:
        print(f"[restore] {e}")
    except (OSError, ValueError, KeyError, TypeError):
        _set_aside(path, "ilegible")


def _restore_mode(data_dir: Path) -> None:
    path = data_dir / "power_mode.json"
    try:
        rec = paths.read_state(path)
        if rec is None:
            return
        prev = rec["prev"]
    except paths.Untrusted as e:
        print(f"[restore] {e}")
        return
    except (OSError, ValueError, KeyError, TypeError):
        _set_aside(path, "ilegible")  # un archivo roto no puede bloquear el motor para siempre
        return
    # Never discard the only recovery record on failure.
    if native.set_power_mode(prev):
        paths.drop_state(path)


_STUCK: dict[str, int] = {}  # intentos seguidos de restaurar sin conseguirlo, por archivo


STUCK_TRIES = 6  # el servicio reintenta cada 10 s: ~1 minuto


def _set_aside(path: Path, why: str) -> None:
    """Aparta un respaldo que no se puede terminar de restaurar (un proceso protegido, de otro usuario o que ya no
    deja tocarse): se conserva con otro nombre y se sigue reintentando, pero ya no impide nuevas partidas."""
    dest = path.with_name(f"{path.stem}.pending-{int(time.time())}.json")
    with contextlib.suppress(OSError, ValueError):
        paths.move_state(path, dest)
        print(f"[restore] {path.name} apartado ({why}): {dest.name}; ZDGE sigue funcionando.")


def unblock(data_dir: Path) -> None:
    """Restauraciones pendientes que no avanzan: tras unos intentos se apartan, y las apartadas se reintentan."""
    for old in sorted(data_dir.glob("session_state.pending-*.json")):
        with contextlib.suppress(OSError, ValueError):  # paths.Untrusted es un ValueError: se aparta y no se obedece
            pending: dict = {}
            restore_state(paths.read_state(old, {}), pending)
            if pending:
                paths.write_state(old, pending)
            else:
                paths.drop_state(old)
    for name in PENDING:
        path = data_dir / name
        if not paths.state_exists(path):
            _STUCK.pop(name, None)
            continue
        _STUCK[name] = _STUCK.get(name, 0) + 1
        if _STUCK[name] >= STUCK_TRIES:
            _STUCK.pop(name)
            _set_aside(path, f"{STUCK_TRIES} intentos sin poder restaurarlo")


def _open(pid, ctime: float, table: dict | None = None, name: str | None = None,
          confined: bool = False) -> psutil.Process | None:
    """psutil.Process(pid) solo si ese pid sigue siendo el mismo proceso que se tocó. La identidad se comprueba
    ANTES de abrirlo: si el pid se reutilizó (por ejemplo, por un juego con antitrampas), no se abre nunca. Con name,
    también el nombre tiene que coincidir. Nunca se abre un proceso protegido (antitrampas, launchers, el propio
    ZDGE): ZDGE no los toca (solo «confina» Discord: núcleos, nada más), así que un registro que los nombre no es suyo."""
    q = (table if table is not None else native.procs()).get(int(pid))
    if q is None or abs(q.ctime - ctime) > 0.01:
        return None
    low = q.name.lower()
    if name is not None and low != str(name).lower():
        return None
    if low in NEVER_SUSPEND or not confined and any(s in low for s in games.PROTECT):
        return None
    p = psutil.Process(int(pid))
    return p if abs(p.create_time() - ctime) <= 0.01 else None


def restore_state(touched: dict, pending: dict | None = None) -> int:
    """Restore independently; report success only when every requested write succeeds."""
    pending = {} if pending is None else pending
    n, table = 0, native.procs()
    for pid, r in touched.items():
        remaining = dict(r)
        try:
            p = _open(pid, r["ctime"], table, r.get("name"), bool(r.get("confined")))
            if p is None:  # ya no existe o el PID es de otro proceso: no hay nada que restaurar
                continue
        except psutil.NoSuchProcess:
            continue
        except (OSError, ValueError, psutil.Error):
            pending[pid] = remaining
            continue
        ok = True

        def attempt(fn, *args):
            nonlocal ok
            try:
                success = fn(*args) is not False
            except (OSError, ValueError, psutil.Error):
                success = False
            ok = ok and success
            return success

        if r["suspended"] and attempt(p.resume):
            remaining["suspended"] = False
        if r.get("cpusets") is not None:
            attempt(native.set_cpu_sets, p.pid, r["cpusets"])
        # La afinidad solo se escribe si ZDGE la cambió (los CPU Sets fallaron y se usó afinidad): escribirla siempre
        # pisaba la afinidad que cada hilo de la app había elegido, aunque ZDGE solo hubiera usado CPU Sets.
        try:
            same = sorted(p.cpu_affinity()) == sorted(r["affinity"])
        except (OSError, ValueError, TypeError, psutil.Error):
            same = False
        if not same:
            attempt(p.cpu_affinity, r["affinity"])
        if not r.get("confined"):
            attempt(p.nice, r["nice"])
        if r.get("io") is not None:
            attempt(p.ionice, r["io"])
        if r.get("mem") is not None:
            attempt(native.set_memory_priority, p.pid, r["mem"])
        if r.get("eco"):
            if r.get("power_throttling") is not None:
                attempt(native.set_power_throttling, p.pid, r["power_throttling"])
            else:  # Legacy records never saved the masks; best-effort compatibility only.
                attempt(native.set_eco_qos, p.pid, False)
        if ok:
            n += 1
        else:
            pending[pid] = remaining
    return n


def restore_file(path: Path) -> None:
    try:
        touched = paths.read_state(path)
    except paths.Untrusted as e:
        print(f"[restore] {e}")
        return
    if touched is not None:
        pending = {}
        n = restore_state(touched, pending)
        if pending:
            paths.write_state(path, pending)
        else:
            paths.drop_state(path)
        print(f"[restore] {n} procesos restaurados; {len(pending)} pendientes.")
