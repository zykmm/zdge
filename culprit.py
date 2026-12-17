"""Quién causó cada tirón, sin admin y sin ETW.

Durante la partida un hilo de ZDGE (en núcleos E, con EcoQoS) lee cada 0,5 s la CPU de todos los procesos con una sola
llamada al sistema (~1 ms) y la CPU de interrupciones (DPC/ISR) de cada núcleo. Al cerrar el juego cruza esas ventanas
con los frames lentos de PresentMon: el culpable es lo que se dispara cuando hay tirón y no cuando no lo hay.
No es ETW: no ve hilos sueltos ni drivers concretos, y un tirón que dura menos que la ventana se atribuye a la ventana
entera. Por eso se exige repetición (varios tirones) y contraste (lift) antes de señalar a nadie."""
import os
import statistics
import threading
import time

import psutil

import native

PERIOD_S = 0.5
PERIOD_SLOW_S = 2.0  # CPU no híbrida: sin núcleos E, el muestreo compite con el juego
MIN_MS = 2.0  # menos de 2 ms de CPU en 0,5 s no se guarda: la memoria no crece con los procesos dormidos
BURST_MS = 5.0  # una ráfaga: >= 5 ms de CPU en la ventana y >= 3x lo normal de ese proceso
MIN_HITS, MIN_SHARE, MIN_LIFT = 3, 0.15, 2.0
IRQ = "interrupciones (DPC/ISR de drivers)"
KERNEL = "kernel (System)"


class Sampler(threading.Thread):
    """samples: [(t_fin en segundos de perf_counter, {nombre: ms de CPU en la ventana})]; irq_cpu: ms por núcleo."""

    def __init__(self, skip_pids: set[int], period: float = PERIOD_S):
        super().__init__(daemon=True, name="zdge-culprit")
        self.skip, self.period = set(skip_pids) | {0, os.getpid()}, period
        self.samples: list[tuple[float, dict[str, float]]] = []
        self.irq_cpu: list[float] = []
        self._stop = threading.Event()
        self._ps = native.ProcSampler()

    @staticmethod
    def _irq() -> list[float]:
        return [(c.interrupt + c.dpc) * 1000 for c in psutil.cpu_times(percpu=True)]

    def run(self) -> None:
        try:
            prev, irq0, t0 = self._ps.read(), self._irq(), time.perf_counter()
        except OSError:
            return
        first = irq0
        while not self._stop.wait(self.period):
            try:
                cur, irq = self._ps.read(), self._irq()
            except OSError:
                continue
            t = time.perf_counter()
            win: dict[str, float] = {}
            for key, (name, cpu) in cur.items():
                if key[0] in self.skip:
                    continue
                d = (cpu - prev.get(key, (name, cpu))[1]) / 1e4  # 100 ns -> ms
                if d >= MIN_MS:
                    name = KERNEL if key[0] == 4 else name
                    win[name] = win.get(name, 0.0) + d  # varios chrome.exe -> uno
            d_irq = sum(irq) - sum(irq0)
            if d_irq >= MIN_MS:
                win[IRQ] = d_irq
            self.samples.append((t, win))
            prev, irq0, t0 = cur, irq, t
        self.irq_cpu = [b - a for a, b in zip(first, self._irq())]

    def stop(self) -> None:
        self._stop.set()
        self.join(timeout=2)


def stutter_spans(timeline: list[tuple[float, float]], pause_ms: float = 250.0, window_ms: float = 5000,
                  min_ms: float = 5.0) -> list[tuple[float, float]]:
    """[(inicio, fin)] en segundos de los frames lentos, con el mismo criterio que bench.stutters():
    > 2x la mediana local (5 s) y > mediana + 5 ms. Los > 250 ms son pausas/cargas, no tirones."""
    out, i = [], 0
    while i < len(timeline):
        j, acc = i, 0.0
        while j < len(timeline) and acc < window_ms:
            acc += timeline[j][1]
            j += 1
        win = [ft for _, ft in timeline[i:j] if ft <= pause_ms]
        if win:
            med = statistics.median(win)
            th = max(2 * med, med + min_ms)
            out += [(t, t + ft / 1000) for t, ft in timeline[i:j] if th < ft <= pause_ms]
        i = j
    return out


def analyze(samples: list[tuple[float, dict[str, float]]], spans: list[tuple[float, float]],
            period: float = PERIOD_S) -> dict:
    """{'windows', 'stutter_windows', 'culprits': [{name, hits, share, lift, ms_stutter, ms_normal}]}.
    Una ventana es "de tirón" si se solapa con algún frame lento (con medio periodo de margen por el desfase)."""
    if len(samples) < 10:
        return {"windows": len(samples), "stutter_windows": 0, "culprits": []}
    spans = sorted(spans)
    bad, k = [], 0
    for t, _ in samples:
        a, b = t - period - period / 2, t + period / 2
        while k < len(spans) and spans[k][1] < a:
            k += 1
        bad.append(k < len(spans) and spans[k][0] <= b)
    nb = sum(bad)
    ng = len(samples) - nb
    if not nb or not ng:
        return {"windows": len(samples), "stutter_windows": nb, "culprits": []}
    names = {n for _, w in samples for n in w}
    out = []
    for n in names:
        vals = [w.get(n, 0.0) for _, w in samples]
        normal = [v for v, s in zip(vals, bad) if not s]
        base = sum(normal) / ng
        th = max(BURST_MS, 3 * base)
        hits = sum(v >= th for v, s in zip(vals, bad) if s)
        miss = sum(v >= th for v in normal)
        p_bad, p_good = hits / nb, (miss + 0.5) / (ng + 1)  # +0.5: sin dividir entre cero
        lift = p_bad / p_good
        if hits >= MIN_HITS and p_bad >= MIN_SHARE and lift >= MIN_LIFT:
            out.append({"name": n, "hits": hits, "share": round(100 * p_bad, 1), "lift": round(lift, 1),
                        "ms_stutter": round(sum(v for v, s in zip(vals, bad) if s) / nb, 1), "ms_normal": round(base, 1)})
    out.sort(key=lambda c: (-c["hits"], -c["lift"]))
    return {"windows": len(samples), "stutter_windows": nb, "culprits": out[:5]}


def irq_summary(irq_ms: list[float], seconds: float, game_cpus: list[int]) -> dict | None:
    """Reparto de la CPU de interrupciones por núcleo: {'total_pct', 'game_share', 'top': [(cpu, %)]}."""
    if not irq_ms or seconds <= 0:
        return None
    total = sum(irq_ms)
    if total <= 0:
        return None
    game = sum(irq_ms[c] for c in game_cpus if c < len(irq_ms))
    top = sorted(((c, 100 * ms / (seconds * 1000)) for c, ms in enumerate(irq_ms)), key=lambda x: -x[1])[:4]
    return {"total_pct": round(100 * total / (seconds * 1000), 2), "game_share": round(100 * game / total, 1),
            "top": [(c, round(p, 2)) for c, p in top]}


def render(res: dict, irq: dict | None, game_cpus: list[int], hybrid: bool) -> str:
    L = []
    if res["stutter_windows"]:
        if res["culprits"]:
            L.append(f"CULPABLES · {res['stutter_windows']} momentos con tirón (de {res['windows']} medidos):")
            for c in res["culprits"]:
                L.append(f"       {c['name']}: activo en {c['hits']} ({c['share']} %) · {c['lift']}x más que sin tirón"
                         f" · {c['ms_stutter']} ms de CPU por 0,5 s (normal {c['ms_normal']})")
        else:
            L.append(f"CULPABLES · {res['stutter_windows']} momentos con tirón y ningún proceso se dispara a la vez:"
                     " lo más probable es el propio juego (shaders, carga de mapa, recolector de memoria) o la GPU")
    if irq:
        cpus = " · ".join(f"CPU{c} {p} %" for c, p in irq["top"])
        line = (f"INTERRUPCIONES · {irq['total_pct']} % de un núcleo en total · {irq['game_share']} % en núcleos del juego"
                f" · {cpus}")
        if hybrid and irq["total_pct"] >= 1.0 and irq["game_share"] >= 70:
            # ZDGE ya no fija interrupciones (sin ganancia medida); se dice de qué dispositivo son, nada más
            line += "\n       caen sobre los núcleos del juego: `python zdge.py irq` dice de qué dispositivo son"
        L.append(line)
    return "\n".join(L)
