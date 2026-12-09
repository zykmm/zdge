"""osnoise para Windows: mide cuánto tiempo le roba el sistema a un hilo que solo quiere correr.

Cada CPU ejecuta en paralelo un bucle que lee QPC (perf_counter_ns, ~140 ns por vuelta en un P-core).
Cualquier hueco > umbral es tiempo en que el hilo no corrió: interrupción, DPC, o un hilo de igual o mayor
prioridad que le quitó el núcleo. Es lo que sufre el hilo principal del juego, medido sin el juego.

`attribute()` usa ese número como oráculo para encontrar, por búsqueda binaria con suspensiones, qué
programa instalado mete ruido en los núcleos del juego: un `git bisect` del sistema operativo.
"""
import contextlib
import gc
import json
import multiprocessing as mp
import statistics
import time
from pathlib import Path

import psutil

THRESHOLD_NS = 5_000  # mismo umbral por defecto que el osnoise tracer de Linux


def probe(args) -> dict:
    cpu, seconds, prio = args
    p = psutil.Process()
    p.cpu_affinity([cpu])
    p.nice(prio)
    pc, thr = time.perf_counter_ns, THRESHOLD_NS
    gaps = []
    gc.disable()
    try:
        start = last = pc()
        end = start + int(seconds * 1e9)
        while last < end:
            t = pc()
            if t - last > thr:
                gaps.append(t - last)
            last = t
    finally:
        gc.enable()
    span = last - start
    gaps.sort()
    return {"cpu": cpu, "noise_pct": 100 * sum(gaps) / span, "events_s": len(gaps) / (span / 1e9),
            "max_us": gaps[-1] / 1000 if gaps else 0.0,
            "p99_us": gaps[int(len(gaps) * 0.99)] / 1000 if gaps else 0.0}


class Prober:
    """Pool persistente: un proceso por CPU, todos midiendo a la vez (carga realista, como un juego multihilo)."""

    def __init__(self, cpus: list[int], prio=psutil.NORMAL_PRIORITY_CLASS):
        self.cpus, self.prio = cpus, prio
        self.pool = mp.Pool(len(cpus))

    def scan(self, seconds: float = 2.0) -> list[dict]:
        return self.pool.map(probe, [(c, seconds, self.prio) for c in self.cpus])

    def noise(self, seconds: float = 2.0, repeats: int = 3) -> float:
        """Mediana de `repeats` escaneos del ruido medio: robusta a una ráfaga puntual."""
        return statistics.median(statistics.fmean(r["noise_pct"] for r in self.scan(seconds)) for _ in range(repeats))

    def close(self):
        self.pool.terminate()
        self.pool.join()


def calibrate(noise_by_cpu: dict[int, float], core_of: dict[int, int], game_cpus: list[int],
              bg_cpus: list[int], factor: float = 3.0, floor_pct: float = 1.0) -> tuple[list[int], list[int]]:
    """Saca del juego los núcleos FÍSICOS ruidosos (ambos hermanos SMT: comparten unidades de ejecución y caché L1/L2)
    y los cede al fondo, que así concentra todo el ruido en los mismos sitios. Ruidoso = peor hermano por encima de
    `factor` x la mediana de los núcleos del juego y de `floor_pct`. Nunca quita más de 1/3 de los núcleos."""
    cores: dict[int, list[int]] = {}
    for c in game_cpus:
        cores.setdefault(core_of[c], []).append(c)
    med = statistics.median(noise_by_cpu[c] for c in game_cpus)
    worst = sorted(cores.items(), key=lambda kv: -max(noise_by_cpu[c] for c in kv[1]))
    noisy = [cpus for _, cpus in worst if max(noise_by_cpu[c] for c in cpus) > max(factor * med, floor_pct)]
    noisy = noisy[:len(cores) // 3]
    out = {c for cpus in noisy for c in cpus}
    return [c for c in game_cpus if c not in out], sorted(bg_cpus + sorted(out))


def attribute(items: list, measure, min_effect: float, frac: float = 0.25) -> tuple[float, float, list]:
    """Búsqueda binaria adaptativa del subconjunto de `items` cuya suspensión reduce el ruido.

    measure(subset) -> ruido con `subset` suspendido. Devuelve (ruido_base, ruido_sin_todos, [(culpable, efecto)]).
    Si suspender TODO no baja el ruido en >= min_effect, el software instalado no es la causa
    (hay que mirar drivers/DPC): esa respuesta negativa vale tanto como encontrar un culpable.
    Medición pareada: la base se vuelve a medir en cada nivel, porque el ruido deriva en segundos y comparar
    contra una base vieja (quizá alta por azar) culpa a todos. Umbral = max(min_effect, frac x efecto total).
    """
    base = measure([])
    floor = measure(items)
    total = base - floor
    thr = max(min_effect, frac * total)
    culprits = []

    def rec(group, effect):
        if len(group) == 1:
            culprits.append((group[0], effect))
            return
        ref = measure([])
        hit = False
        for half in (group[:len(group) // 2], group[len(group) // 2:]):
            e = ref - measure(half)
            if e >= thr:
                hit = True
                rec(half, e)
        # ninguna mitad sola: o hay interacción (el efecto exige congelar ambas) o el efecto del padre fue deriva
        # de la base. Se re-verifica emparejado antes de culpar al grupo.
        if not hit and (e := ref - measure(group)) >= thr:
            culprits.append((tuple(group), e))

    if total >= min_effect:
        rec(list(items), total)
    return base, floor, culprits


@contextlib.contextmanager
def suspended(procs: list[psutil.Process], state_path: Path):
    """Suspende y SIEMPRE reanuda; deja el estado en disco (formato de gamemode.restore_state) por si morimos."""
    state = {}
    for p in procs:
        try:
            state[str(p.pid)] = {"ctime": p.create_time(), "name": p.name(), "affinity": p.cpu_affinity(),
                                 "nice": p.nice(), "suspended": True}
        except psutil.Error:
            pass
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state), encoding="utf-8")  # antes de suspender nada
    try:
        for p in procs:
            with contextlib.suppress(psutil.Error):
                p.suspend()
        yield
    finally:
        for p in procs:
            with contextlib.suppress(psutil.Error):
                p.resume()
        state_path.unlink(missing_ok=True)


def noisy_apps(eligible, sample_s: float = 2.0, top: int = 12) -> list[tuple[str, int, list[psutil.Process]]]:
    """[(app.exe, despertares/s, procesos)] agrupado por ejecutable: Brave con 8 procesos es UNA decisión."""
    apps: dict[str, list] = {}
    for rate, p in noisy_candidates(eligible, sample_s, top=10_000):
        with contextlib.suppress(psutil.Error):
            entry = apps.setdefault(p.name(), [0, []])
            entry[0] += rate
            entry[1].append(p)
    return sorted(((n, r, ps) for n, (r, ps) in apps.items()), key=lambda x: -x[1])[:top]


def noisy_candidates(eligible, sample_s: float = 2.0, top: int = 16) -> list[tuple[int, psutil.Process]]:
    """Procesos de terceros ordenados por cambios de contexto/s (despertares) en una ventana corta."""
    procs, before = [], {}
    for p in psutil.process_iter():
        if eligible(p):
            with contextlib.suppress(psutil.Error):
                before[p.pid] = p.num_ctx_switches()[0]
                procs.append(p)
    time.sleep(sample_s)
    rate = []
    for p in procs:
        with contextlib.suppress(psutil.Error):
            rate.append((int((p.num_ctx_switches()[0] - before[p.pid]) / sample_s), p))
    rate.sort(key=lambda x: -x[0])
    return [r for r in rate[:top] if r[0] > 0]
