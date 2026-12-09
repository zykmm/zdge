# ZDGE · Zero-Degradation Game Environment

Hace que lo que instalas con el tiempo deje de robarle CPU a tus juegos, y **demuestra con datos** qué es lo que se lo roba. Los optimizadores aplican tweaks a ciegas. ZDGE mide primero, atribuye después y solo entonces actúa, siempre de forma reversible.

## Un clic

**`ZDGE.bat`** (doble clic): se eleva a Administrador, instala psutil si falta y ejecuta `zdge.py auto`:

1. Descarga **PresentMon** (Intel) desde GitHub. Verifica el SHA‑256 publicado por GitHub y la **firma Authenticode de Intel**; si algo no cuadra, no lo instala.
2. Crea la línea base del sistema la primera vez; las siguientes veces muestra qué entró desde entonces.
3. Ejecuta el diagnóstico completo (`doctor`).
4. Deja el modo juego esperando **cualquier juego** (`games.py`: unos 80 juegos por nombre, todo lo que esté en carpetas de Steam, Epic, Riot, HoYo, Xbox, GOG, EA, Ubisoft, Battle.net, Rockstar, Amazon e itch, y Minecraft Java; los demás se añaden a `targets` en `config.json`). Al cerrarlo verás el informe y la sesión queda en el historial.

**Minecraft Java** se reconoce aunque su ventana no esté al frente: por la ruta del Java (Lunar Client usa `%USERPROFILE%\.lunarclient\jre\...\javaw.exe`, el launcher oficial `.minecraft\runtime`) o por la línea de comandos (Forge, Fabric, Prism, Feather, Badlion...). Un servidor (`nogui`, `server.jar`) no cuenta como juego.

## Ritmo de frames (frame pacing) y límite estable

Los FPS medios no dicen si los frames llegan parejos. ZDGE mide ahora, en cada informe de sesión, la **variación entre frames consecutivos** (cambio medio de un frame al siguiente, en % del frame medio; por debajo del 5 % el ritmo es parejo) y el **modo de presentación** (`Hardware: Independent Flip` es lo ideal; `Composed` significa que Windows compone la imagen: más latencia y peor ritmo).

**Límite estable (técnica propia).** En vez de adivinar un límite («justo por debajo de tus 1 % lows»), ZDGE simula cada límite posible sobre los frames reales de tus partidas: con un límite de C FPS cada frame dura max(trabajo, 1000/C). El límite estable es el más alto que tu PC cumple en el 99 % de los frames, sin pasar del techo VRR del monitor (Hz·3600/(Hz+3600): 225 a 240 Hz, el mismo que aplica NVIDIA Reflex). Solo da valores que el juego acepta (en Fortnite, los del menú).

```
python zdge.py pacing                 # últimas 3 sesiones de cada juego
python zdge.py pacing --game fortnite
```

En este equipo (9‑dic‑2026, monitor 240 Hz): Fortnite varía un 23 % entre frames sin límite; con **120 FPS** fallaría el 0.8 % de los frames y la variación bajaría a ~0.4 %. Valorant: **182 FPS** (19.6 % → 0.7 %). L4D2: **198 FPS** (15.2 % → 0.9 %).

Es una simulación: supone que el trabajo de cada frame no cambia con el límite (cierto si el juego va limitado por CPU, como Fortnite en modo Rendimiento). Para confirmarlo, juega con el límite y compara con `python zdge.py bench ANTES.csv DESPUES.csv`. Para jugar en competitivo, el **techo VRR** da más FPS a cambio de un ritmo menos parejo; el informe muestra las dos opciones. ZDGE no edita la configuración de los juegos: te dice qué valor poner y dónde.

## Siempre activo (sin abrir nada)

**`ZDGE-instalar.bat`** (doble clic, una vez): registra la tarea programada **ZDGE**, que arranca sola cada vez que inicias sesión, como Administrador y sin ventana. Espera en segundo plano y, al abrir cualquier juego, hiberna los servicios, aparta los programas de fondo y captura FPS; al cerrar el juego lo restaura todo. Los informes siguen en `data/reports/` y lo que haría en pantalla queda en `data/zdge.log`.

- Antes de instalar, cierra la ventana de `ZDGE.bat` con **Ctrl+C**.
- Con la tarea activa, `ZDGE.bat` dirá «ZDGE ya está abierto» (solo puede haber uno). Si abres la ventana antes de que arranque la tarea, la tarea espera y toma el relevo cuando la cierres.
- `python zdge.py stop` lo para y restaura procesos y servicios; `python zdge.py start` lo vuelve a arrancar; `python zdge.py uninstall` lo quita (los tres desde una terminal de Administrador).
- No es un servicio de Windows de verdad a propósito: los servicios corren en la sesión 0 y no ven qué ventana tienes al frente, que es como se detectan los juegos que no están en la lista.

## Lo que se aprendió de Windows 11 (y por qué ZDGE no "desactiva" servicios)

Tus 13 scripts de `Desktop\TWEAKS` desactivaron DoSvc, SysMain y WSearch. Un mes después, **los tres están en ejecución**:

- **DoSvc** solo aparecía como "desactivado" en los scripts; hoy está en Manual y corriendo. Windows lo restauró: el servicio de reparación de Windows Update [reactiva componentes de actualización](https://thewindowsclub.com/windows-update-medic-service).
- **SysMain y DiagTrack** aparecen en *ambos* sentidos (auto y desactivado) en scripts distintos: tus scripts se pisaban entre sí.
- **VBS**: el registro dice "desactivado" (`EnableVirtualizationBasedSecurity=0`), pero VBS está en ejecución.

**Conclusión de diseño:** en Windows 11, desactivar no aguanta. ZDGE **hiberna** durante la partida: detiene WSearch, DoSvc, wuauserv, UsoSvc, BITS, WerSvc, DiagTrack, MapsBroker e InventorySvc sin cambiar su tipo de inicio, y los arranca al cerrar el juego. Así Windows no tiene nada que "reparar" y no hay deriva. La lista está en `hibernate_services` (config.json). Si ZDGE muere a mitad de partida, el siguiente arranque los reanuda solo.

Reglas (detalle y fuentes en `reports/Servicios de Windows al jugar.md`):
- **Se esperan 45 s desde que arranca el juego** antes de parar nada, para que el antitrampas ya haya hecho sus comprobaciones.
- **Lista "nunca detener" en el código** (`audit.NEVER_STOP`), que manda aunque edites config.json: red (NlaSvc, iphlpsvc, Dnscache...), audio y micrófono (Audiosrv, camsvc), Bluetooth y mandos Xbox, Store/Game Pass, Defender y antitrampas. Otros optimizadores paran varios de estos y rompen mandos, micrófonos BT o el chat de Xbox.
- No se para un servicio si otro en marcha depende de él, ni la pila de Windows Update si hay una instalación en curso.
- Si Windows rearranca un servicio 3 veces en la misma partida, se deja en paz: algo lo necesita.
- **Reactivos** (`reactive_services`: StorSvc, CDPSvc): solo se paran si gastan más del 3 % de un núcleo durante 20 s.
- **Nivel agresivo** (`"aggressive_services": true`): añade SysMain, CDPSvc, PcaSvc, los actualizadores de Edge y Google, y Spooler (no podrás imprimir durante la partida). Sin beneficio medido: solo si tus informes muestran que gastan CPU.

**Windows Update se rearranca a mitad de partida** (medido el 7‑dic: UsoSvc volvió a correr, `wuaucltcore.exe` usaba un núcleo entero y TiWorker instalaba mientras se jugaba a Fortnite). Por eso `watch` vuelve a comprobar la lista cada 30 s y para lo que haya revivido (el informe dice cuántas veces), y aísla los procesos de mantenimiento de Windows (`windows_background` en config.json: wuaucltcore, TiWorker, MoUsoCoreWorker, CompatTelRunner, indexador...) igual que el software de terceros: núcleos E, EcoQoS y prioridades bajas, todo revertido al cerrar.

**Voz (Discord)**: no se congela ni se le baja la prioridad, porque cortaría el audio. Pero usaba entre el 11 y el 23 % de un núcleo **P** en cada partida, así que los procesos de `confine` (config.json) solo se **mueven a los núcleos de fondo**.

**Kernel (System, pid 4)**: con admin, el informe reparte su CPU **por driver** (hilos de System agrupados por módulo de inicio, con `NtQuerySystemInformation`, sin ETW). Si `% DPC Time` es bajo y System está alto, no son interrupciones: es trabajo de hilos del kernel.

Como el svchost está dividido (un proceso por servicio cuando hay más de 3,5 GB de RAM), el informe de cada partida muestra `svchost.exe [WSearch]` en vez de un `svchost.exe` opaco: **telemetría por servicio de Windows sin ETW**.

**Ajustes previos que el diagnóstico marca como conflictivos:**
- `PowerThrottlingOff=1` apaga EcoQoS en todo el sistema ([política oficial](https://learn.microsoft.com/en-us/answers/questions/2224687/how-do-i-permanently-disable-efficiency-mode-that-the-task-managers-put-my-applications-in)). Los navegadores ya no pueden mandar sus pestañas de fondo a los núcleos E, y Brave fue un culpable medido.
- IFEO `CpuPriorityClass` en `svchost.exe` fuerza una prioridad baja en **los 79** svchost (red, audio, entrada, Update) para siempre.

## Las tres técnicas nuevas

1. **osnoise para Windows** (`zdge noise`). Linux tiene el [osnoise tracer](https://docs.kernel.org/trace/osnoise-tracer.html) para medir cuánto tiempo le roba el SO a un hilo. Windows no tiene nada parecido. Aquí, en cada CPU a la vez corre un bucle que lee el QPC cada ~140 ns, y cualquier hueco de más de 5 µs es tiempo robado por una interrupción, un DPC u otro hilo.
   **Descomposición por prioridad diferencial**: se mide con prioridad normal y luego con prioridad alta. Con prioridad alta ningún hilo normal puede expulsar a la sonda, así que lo que queda es ruido de kernel y drivers. La diferencia es ruido de procesos. Es la atribución de osnoise, pero sin trazado de kernel ni drivers.
2. **Bisect del sistema operativo** (`zdge blame`). Es un `git bisect` sobre tus programas, usando el ruido medido como oráculo. Congela mitades de las aplicaciones candidatas (`NtSuspendProcess`), mide y baja por la mitad que reduce el ruido. Así encuentra al culpable en O(log n) pasos.
   - Usa **medición pareada**: la base se vuelve a medir en cada nivel, porque el ruido deriva en segundos.
   - El umbral es relativo al efecto total.
   - Detecta interacciones (cuando el efecto solo aparece congelando dos aplicaciones a la vez).
   - Da una **respuesta negativa explícita** si tus programas no son la causa: entonces hay que mirar drivers y DPC.
3. **Rendimiento con procedencia y atribución de regresiones** (`watch` + `history`). Cada partida queda registrada con sus frametimes (PresentMon), el *throttling* de la CPU y una huella del sistema (versión del juego, driver, build de Windows, servicios automáticos, drivers de arranque, entradas Run y resolución del temporizador). Cuando los FPS caen, `history` dice **qué cambió** entre la última sesión buena y la mala. Las comparaciones A/B (`bench`) usan *block bootstrap*, porque los frametimes están autocorrelacionados y un bootstrap normal "detecta" mejoras que son ruido.

Además, `noise --calibrate` elige los núcleos del juego **midiendo**: saca del juego los núcleos físicos con ruido de *drivers* (ambos hermanos SMT) y se los cede al fondo, que así concentra todo el ruido en los mismos núcleos.

## Lo que se midió en este equipo (6‑dic‑2026)

| Medida | Resultado |
|---|---|
| Ruido en núcleos P, todo abierto | 2,3‑2,8 % de media; CPU 0 hasta 21 % con huecos de **34 ms** (10 frames a 300 FPS) |
| Mismo ruido con 8 aplicaciones congeladas | **0,15 %**: unas 15 veces menos |
| Culpables (`blame`) | VS Code −3,5 puntos · Brave −1,7 · pythonw −1,1 |
| Ruido de kernel/drivers | CPU 0: 4 % (se queda en el CPU 0, donde Windows enruta las interrupciones); el resto < 0,25 % |
| Cambios de contexto en reposo | ~53 000/s (alto) con un temporizador global de 0,5 ms |

## Hipótesis sobre "300 → 150 FPS" y su veredicto

| # | Hipótesis | Evidencia | Veredicto |
|---|---|---|---|
| H1 | Los programas instalados roban CPU a los núcleos del juego | `blame`: 15 veces menos ruido al congelarlos | **Confirmada** (es lo que `watch` aísla) |
| H2 | El juego mismo cambió (temporadas/parches) | Hay informes de caídas tras parches ([C6S4](https://forums.unrealengine.com/t/c6s4-major-performance-issue/2646088), [v42.00](https://forums.unrealengine.com/t/fps-performance-issues-after-v42-00/2745411)) | Posible; `history` registra la versión de cada sesión para separarlo |
| H3 | La caché de shaders se llena y expulsa shaders | DXCache 3,2 GB; hay [informes de expulsión que causa recompilación](https://forums.developer.nvidia.com/t/pre-compiled-shader-cache-cleaned-by-nvidia-driver-causing-stutter-when-launching-vulkan-apps/336196) | Plausible para los tirones (1 % lows) → panel NVIDIA: 10 GB o Ilimitado |
| H4 | VBS/HVCI activado después de instalar | VBS en ejecución (sin HVCI). [Tom's Hardware](https://www.tomshardware.com/news/windows-11-gaming-benchmarks-performance-vbs-hvci-security) mide el coste | Coste pequeño-moderado; medir con `bench` |
| H5 | Antitrampas en kernel cargado siempre | Vanguard (`vgk`) arranca con el boot. Riot ya ofrece [modo On-Demand](https://www.tomshardware.com/video-games/pc-gaming/riot-vanguard-adds-an-on-demand-mode-that-stops-anti-cheat-loading-at-boot-on-secured-windows-11-pcs) | Prueba A/B barata |
| H6 | RAM | **1 solo módulo DDR5 en 4 ranuras → un canal** | No explica la *caída* (siempre fue así), pero es el techo. Fortnite está en modo Rendimiento (es31), que depende de la CPU y la RAM |
| H7 | Térmica/polvo a los 3‑4 meses | Sin throttling en reposo | `watch` registra el `% Performance Limit` mínimo de cada partida |
| H8 | El temporizador global de 0,5 ms despierta a todo el sistema | A/B/A/B con admin: ruido en núcleos P 0,234 % (0,5 ms) frente a 0,244 % (1,0 ms) | **Descartada**: se mantiene. Además había 3 holders duplicados (la tarea deja huérfanos); se dejó uno |
| H9 | ~30 tweaks previos aplicados sin medir (AlexisTweaks v3) | `C:\ProgramData\AlexisTweaks` | Abierta: revertir uno a uno con `bench` |
| H10 | El CPU 0 recibe las interrupciones y el juego lo usa | 4 % de ruido de kernel en el CPU 0 | **Confirmada** → calibrado: juego en 2‑11, fondo en 0‑1 y 12‑15 |
| H11 | Windows deshace los ajustes con el tiempo | DoSvc, SysMain y WSearch desactivados → hoy en ejecución; `hypervisorlaunchtype off` → hoy `Auto`, porque la característica **HypervisorPlatform** está habilitada y vuelve a cargar el hipervisor (de ahí VBS) | **Confirmada** → hibernar en vez de desactivar |
| H12 | `PowerThrottlingOff` empuja el ruido de los navegadores a los núcleos P | EcoQoS apagado en todo el sistema y Brave culpable medido | **Corregido** (6‑dic): valor borrado con respaldo. Requiere reiniciar |
| H13 | Prioridad fija por IFEO en los 79 svchost, ShellExperienceHost y Discord (idle) | Persistente para todo el sistema | **Corregido** (6‑dic): solo las subclaves `PerfOptions`; la clave de Windows queda intacta |

Los cambios del 6‑dic se deshacen con `data\backups\20261206-140944\deshacer.bat`.

**Verificación con administrador (6‑dic):**
- Purga de la Standby List: 4.935 MB → 5 MB.
- Sesión simulada: 90 procesos aislados, 8 servicios hibernados y **0 diferencias tras restaurar**.
- PresentMon `--process_name` capturó 418 frames (Code.exe). Excepción: `dwm.exe` no se puede filtrar por nombre.

## Arquitectura

| Módulo | Qué hace |
|---|---|
| `native.py` | ctypes sin dependencias: topología P/E y SMT (`GetSystemCpuSetInformation`), EcoQoS (`SetProcessInformation(ProcessPowerThrottling)`), prioridad de memoria, purga de la Standby List (`NtSetSystemInformation(80,4)`), resolución real del temporizador (`NtQueryTimerResolution`) y contadores PDH por nombre en inglés (funcionan en Windows en español) |
| `audit.py` | Snapshot de servicios/drivers, Run, tareas y procesos; diff contra la línea base; servicios auto→manual con respaldo |
| `gamemode.py` | Aislamiento en **4 dimensiones** para el software de terceros: núcleos E + **EcoQoS** ([Microsoft](https://devblogs.microsoft.com/performance-diagnostics/introducing-ecoqos/)) + prioridad de memoria VERY_LOW (sus páginas se reciclan antes que las del juego) + E/S baja. También: congelación opcional, PresentMon automático, *throttling*, telemetría por proceso, reversión garantizada (archivo de estado) y el vigilante aislándose a sí mismo |
| `noise.py` | Sonda osnoise, calibración de núcleos, bisect con suspensión segura (siempre reanuda, incluso si falla) |
| `bench.py` | Métricas de frametime (avg FPS correcto = frames/tiempo, 1 %/0,1 % low, stutter), A/B con block bootstrap, procedencia, historial y atribución de regresiones. **Métricas v4**: `history` compara las mismas fases de partida (minutos 0-5, 5-10... desde el inicio de cada partida), no las medias totales; se quitan las pausas (> 250 ms: alt-tab, cargas) en todos los juegos; en Fortnite, los segundos fijados a 120 (lobby) o 30 FPS (minimizado) y 2 s a cada lado; el stutter cuenta frames > 2× la mediana *local* (5 s) **y** > mediana + 5 ms; una sesión con menos de 2 min de partida no sirve de referencia |
| `doctor.py` | Causas que un optimizador no mira: canal de RAM, XMP, VBS/HVCI, antitrampas en kernel, temporizador global, caché de shaders, modo de render, límite de FPS, *throttling*, disco y tweaks previos |

## Uso

```powershell
python zdge.py doctor                 # empieza aquí
python zdge.py noise                  # ruido por CPU: total / kernel / procesos
python zdge.py noise --calibrate      # guarda en config.json los núcleos del juego medidos
python zdge.py blame                  # qué aplicación mete el ruido (congela unos segundos y reanuda)
python zdge.py baseline               # foto del sistema (una vez)
python zdge.py audit                  # qué entró desde la foto
ZDGE.bat                              # doble clic: TODO lo anterior + modo juego
python zdge.py history                # sesiones en el tiempo y qué cambió cuando cayeron los FPS
python zdge.py history --rebuild      # recalcula todas las sesiones desde sus CSV con las métricas actuales (v2)
python zdge.py bench antes.csv despues.csv   # A/B con IC 95 %
python -m unittest -v                 # pruebas, sin admin
```

**PresentMon** se descarga y verifica solo ([GameTechDev/PresentMon](https://github.com/GameTechDev/PresentMon/releases)). Para capturar necesita Administrador, que `ZDGE.bat` ya pide.

**Protocolo A/B para probar un tweak**: hazlo siempre con la misma ruta (por ejemplo, una repetición de Fortnite o un mapa de Creativo de benchmark), dos capturas por condición, y `bench`. Si el IC 95 % cruza el 0, el tweak no hace nada demostrable: revértelo.

## Decisiones de ingeniería

- Solo se toca software de terceros (fuera de `C:\Windows`). Mover audiodg, dwm o csrss provoca cortes de audio y tirones.
- El juego **no se toca** salvo los de `touch_game` (sin antitrampas), que reciben prioridad ABOVE_NORMAL. Sin afinidad dura: el calibrado 2-11 le quitaba 1 de 6 núcleos P y ningún dato de FPS lo respaldaba (el "15 veces menos ruido" se midió congelando programas). No se usa `bcdedit useplatformclock`.
- No se lee ni se escribe memoria del juego (EAC). Si EAC deniega la prioridad o la afinidad, el resto del aislamiento sigue funcionando.
- La afinidad dura se hereda a los hijos: los procesos nacidos durante la partida se restauran a los valores por defecto, no a los heredados.
- EcoQoS no se puede leer de vuelta: al restaurar se devuelve la decisión al sistema.

## Pendiente (próximas ampliaciones)

- Afinidad de interrupciones de la GPU por benchmark, como [AutoGpuAffinity](https://github.com/valleyofdoom/AutoGpuAffinity). Requiere reiniciar el driver.
- Atribución de DPC/ISR por driver con ETW (xperf `-a dpcisr`), para explicar el 4 % del CPU 0.
- Probar la resolución del temporizador por micro-ajuste ([TimerResolution](https://github.com/valleyofdoom/TimerResolution)) dentro de `bench`.
- Disparadores que arranquen un servicio en manual al abrir su programa.

Referencias de criterio: [valleyofdoom/PC-Tuning](https://github.com/valleyofdoom/PC-Tuning) (enfoque basado en evidencia), [CPU Sets](https://learn.microsoft.com/windows/win32/procthread/cpu-sets), [MEMORY_PRIORITY_INFORMATION](https://learn.microsoft.com/windows/win32/api/processthreadsapi/ns-processthreadsapi-memory_priority_information), [PresentMon](https://github.com/GameTechDev/PresentMon).

## Interfaz gráfica

**`ZDGE.exe`** es la app: una ventana nativa (Rust + Tauri, WebView2) con la interfaz en español.
Al abrirla lanza el motor (`ui_server.py`) oculto en 127.0.0.1 con un token aleatorio; al cerrarla se cierran los dos.
Sin ZDGE.exe, `python zdge.py ui` abre la misma interfaz en una ventana de Edge.

Pantallas: **Inicio** (Game Mode, tu última partida y el PC en directo), **Game Mode** (ajustes),
**Estadísticas** (gráficos de FPS, 1 % low, tirones y culpables por partida), **Recursos** e **Historial de cambios**.

Compilar:

```
cd ui && npx vite build                      # interfaz -> ui/dist
cd app && cargo build --release               # app -> app/target/release/zdge.exe (copiar como ZDGE.exe)
```
