"""Ritmo de frames (frame pacing): no cuántos frames, sino qué tan parejos llegan.

El límite estable de ZDGE: en vez de adivinar un límite de FPS («justo por debajo de tus 1 % lows», «un 10-15 % menos
que tu media»), se SIMULA cada límite posible sobre los frames reales de tus partidas. Con un límite de C FPS cada
frame tarda max(trabajo, 1000/C): los que el PC termina antes esperan, los que no, llegan tarde y rompen el ritmo.
El límite estable es el más alto que el PC cumple en el 99 % de los frames, sin pasar del techo VRR del monitor.

Supuesto: el trabajo de cada frame no cambia con el límite (cierto si el juego va limitado por CPU, como Fortnite en
modo Rendimiento; con GPU al 100 % un límite incluso lo acorta). La precisión del propio limitador (~0.1 ms en los
de juego, RTSS y NVIDIA) no se modela."""
import bisect
import statistics

MAX_MISS = 0.01  # el límite debe cumplirse en el 99 % de los frames
LATE = 1.02  # un frame un 2 % más largo que el presupuesto no se ve: no cuenta como fallo
SMOOTH_PCT = 5.0  # variación media entre frames consecutivos por debajo de la cual el ritmo es "parejo"
VRR_K = 3600  # techo VRR: Hz*3600/(Hz+3600) = 225 @240, 138 @144 (el que aplica NVIDIA Reflex con G-SYNC + V-SYNC)

# Dónde se pone el límite y qué valores acepta cada juego (None = cualquier entero)
WHERE = {
    "fortniteclient-win64-shipping.exe": ("Fortnite: Ajustes > Vídeo > Límite de FPS",
                                          (30, 45, 60, 90, 120, 144, 165, 180, 200, 240, 360)),
    "valorant-win64-shipping.exe": ("Valorant: Vídeo > General > Limitar FPS siempre", None),
    "left4dead2.exe": ("L4D2: consola, fps_max N (o +fps_max N en opciones de lanzamiento de Steam)", None),
    "javaw.exe": ("Minecraft: Opciones > Gráficos > FPS máximos", tuple(range(10, 261, 10))),
    "java.exe": ("Minecraft: Opciones > Gráficos > FPS máximos", tuple(range(10, 261, 10))),
    "cs2.exe": ("CS2: consola, fps_max N", None),
}
FALLBACK = "Panel de control de NVIDIA > Administrar la configuración 3D > Velocidad máxima de fotogramas (o el límite del juego, que tiene menos latencia)"


def vrr_ceiling(hz: int) -> int:
    return int(hz * VRR_K / (hz + VRR_K))


def jitter_pct(ft: list[float]) -> float:
    """Cambio medio entre un frame y el siguiente, en % del frame medio. 120 FPS a 8.3 ms clavados = 0 %; alternar
    6 y 10 ms (misma media) = 48 %: los FPS no lo ven, el ojo sí."""
    if len(ft) < 2:
        return 0.0
    d = sum(abs(ft[i] - ft[i - 1]) for i in range(1, len(ft))) / (len(ft) - 1)
    return 100 * d / (sum(ft) / len(ft))


def simulate(ft: list[float], cap: float) -> dict:
    """Qué habría pasado con un límite de `cap` FPS sobre estos mismos frames."""
    b = 1000 / cap
    iv = [x if x > b else b for x in ft]
    return {"cap": cap, "miss_pct": round(100 * sum(x > b * LATE for x in ft) / len(ft), 2),
            "jitter_pct": round(jitter_pct(iv), 1), "avg_fps": round(1000 * len(iv) / sum(iv), 1)}


def stable_cap(ft: list[float], hz: int | None = None, max_miss: float = MAX_MISS, steps=None, floor: int = 30):
    """El límite más alto que se cumple en (1 - max_miss) de los frames. Sin pasar del techo VRR (con Hz conocidos)
    ni de la mediana de FPS (un límite que casi nunca actúa no ordena nada). `steps`: valores que acepta el juego."""
    s = sorted(ft)
    n = len(s)
    if n < 100:
        return None
    top = int(1000 / s[n // 2])
    if hz:
        top = min(top, vrr_ceiling(hz))
    cands = sorted((c for c in steps if floor <= c <= top), reverse=True) if steps else range(top, floor - 1, -1)
    for cap in cands:
        if (n - bisect.bisect_right(s, 1000 / cap * LATE)) / n <= max_miss:
            return cap
    return None


def analyze(ft: list[float], hz: int | None, game: str = "") -> dict:
    """Resumen de pacing de la partida (frames ya filtrados por bench.gameplay)."""
    where, steps = WHERE.get(game.lower(), (FALLBACK, None))
    out = {"jitter_pct": round(jitter_pct(ft), 1), "p99_jump_ms": None, "hz": hz,
           "ceiling": vrr_ceiling(hz) if hz else None, "cap": None, "where": where}
    if len(ft) > 1:
        jumps = sorted(abs(ft[i] - ft[i - 1]) for i in range(1, len(ft)))
        out["p99_jump_ms"] = round(jumps[min(len(jumps) - 1, int(0.99 * len(jumps)))], 2)
    cap = stable_cap(ft, hz, steps=steps)
    if cap:
        out["cap"] = cap
        out["sim"] = simulate(ft, cap)
    if hz and out["ceiling"]:
        out["sim_ceiling"] = simulate(ft, out["ceiling"])
    return out


def bottleneck(busy: dict | None) -> dict | None:
    """Quién limita cada frame, con las columnas de PresentMon 2 (MsCPUBusy / MsGPUBusy): un frame es de GPU si la GPU
    estuvo ocupada al menos tanto como la CPU. Techos: los FPS si el otro componente fuera infinitamente rápido."""
    c, g = (busy or {}).get("cpu") or [], (busy or {}).get("gpu") or []
    n = min(len(c), len(g))
    if n < 100:
        return None
    mc, mg = statistics.median(c[:n]), statistics.median(g[:n])
    return {"gpu_bound_pct": round(100 * sum(g[i] >= c[i] for i in range(n)) / n, 1),
            "cpu_ceiling": round(1000 / mc) if mc > 0 else None, "gpu_ceiling": round(1000 / mg) if mg > 0 else None}


def render_bottleneck(b: dict | None) -> str:
    if not b or not b["cpu_ceiling"] or not b["gpu_ceiling"]:
        return ""
    cpu_pct = round(100 - b["gpu_bound_pct"], 1)
    who = "CPU" if cpu_pct >= 50 else "GPU"
    line = (f"LÍMITE · {who} en el {max(cpu_pct, b['gpu_bound_pct'])} % de los frames · techo CPU ~{b['cpu_ceiling']} FPS"
            f" · techo GPU ~{b['gpu_ceiling']} FPS (estimados con los tiempos de cada frame)")
    if b["gpu_ceiling"] > 1.3 * b["cpu_ceiling"]:
        line += ("\n       la GPU va sobrada: puedes subir calidad gráfica casi gratis; para más FPS solo ayudan CPU, RAM"
                 " (doble canal, XMP) y quitarle trabajo de fondo a los núcleos P")
    elif b["cpu_ceiling"] > 1.3 * b["gpu_ceiling"]:
        line += ("\n       la CPU va sobrada y el límite es la gráfica: optimizar Windows apenas lo subirá; ayuda que nada"
                 " más use la GPU mientras juegas (overlays, grabación, navegador) y que no se caliente")
    return line


def present_share(modes: dict) -> tuple[str, float]:
    """(modo principal, % de frames). 'Hardware: Independent Flip' es lo ideal (sin pasar por el compositor)."""
    total = sum(modes.values()) or 1
    mode, n = max(modes.items(), key=lambda kv: kv[1], default=("?", 0))
    return mode, round(100 * n / total, 1)


def render(p: dict, modes: dict | None = None) -> str:
    L = [f"PACING · variación entre frames {p['jitter_pct']} % "
         f"({'pareja' if p['jitter_pct'] < SMOOTH_PCT else 'irregular: los FPS no lo muestran, el ojo sí'})"
         f" · salto p99 {p['p99_jump_ms']} ms"]
    if p.get("cap"):
        sim = p["sim"]
        L.append(f"       límite estable: {p['cap']} FPS -> el PC lo cumple en el {100 - sim['miss_pct']:.1f} % de los frames"
                 f" y la variación bajaría a ~{sim['jitter_pct']} %  ({p['where']})")
    else:
        L.append("       límite estable: ninguno por encima de 30 FPS (partida demasiado irregular o corta)")
    if p.get("sim_ceiling"):
        c = p["sim_ceiling"]
        L.append(f"       techo VRR {p['ceiling']} FPS (monitor {p['hz']} Hz): fallaría el {c['miss_pct']} % · variación ~{c['jitter_pct']} %"
                 "  <- competitivo: máximo FPS sin salir de G-SYNC/FreeSync")
    if modes:
        import overlayfix
        mode, share = present_share(modes)
        k = overlayfix.kind(mode)
        warn = {
            "iflip": "" if share >= 90 else "  <- directo a la pantalla casi siempre; el resto lo compuso Windows (Alt+Tab, avisos encima)",
            "composed": "  <- compuesto por Windows (DWM): unos ms más de latencia; sin bordes con MPO encendido lo evita",
            "exclusive": "  <- pantalla completa exclusiva: ningún overlay puede verse encima (el monitor de ZDGE lo arregla si se puede)",
            "blt": "  <- modo de ventana antiguo de DirectX: más latencia; «Optimizaciones para juegos en ventana» de Windows",
        }.get(k, "")
        L.append(f"       presentación: {mode} {share} %{warn}")
    return "\n".join(L)
