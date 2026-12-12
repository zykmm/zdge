# Auditoría de seguridad, medición y rendimiento — 10 de diciembre de 2026

Estado: correcciones parciales de seguridad y medición; **ninguna mejora de rendimiento validada**. No es una certificación antitrampas, de recuperación ante apagón ni del presupuesto de CPU/RAM. El objetivo global sigue pendiente.

Base revisada: `cff5f850fede35c1ba7bbd5907a5782ae411f7d7`. El usuario autorizó corregir seguridad y medición con pruebas aisladas antes del A/B real. Esa excepción no autoriza a presentar simulaciones, pruebas unitarias o comparaciones históricas como ganancias de FPS.

## Evidencia disponible

Se revisaron el árbol de `zykmm/zdge`, sus ramas publicadas, releases, issues y artefactos de Actions. No aparecieron capturas crudas en esos lugares: `data/` está ignorado por Git; las releases contienen instaladores/paquetes y sumas de comprobación. La visualización de Valorant en `docs/media/src/valorant-trace.js` no sustituye los datos originales. No se afirma haber revisado cada objeto histórico de todos los repositorios de la cuenta.

También se buscaron datos en repositorios relacionados. En [pc-alexis](https://github.com/zykmm/pc-alexis/blob/main/tweaks/auditoria/INFORME_LATENCIA.md) hay un informe DPC/ISR de 150 segundos del 6 de diciembre: 2.351.151 eventos y actividad elevada en CPU 0. Es evidencia histórica del sistema, no prueba causal de una mejora durante una partida. Las pruebas de memoria/kernel/disco tras reposo tampoco constituyen un A/B de videojuegos.

En el workspace sí existen **17 capturas `.zcsv`**, leídas sin alterarlas: **9.214.075 filas**, 11 filas irregulares, 358 frames de más de 250 ms y 18.617 valores positivos de latencia de clic. La ausencia de una muestra de clic no significa latencia cero. Distribución: Fortnite 8, L4D2 4, Valorant 2, Java 1 y osu 2. Quince sesiones tenían `metrics.valid=true`, ocho segmentación por log y cuatro carecían de procedencia. `valid` solo significa duración suficiente; no certifica comparabilidad.

No hay identificación suficiente de hardware/escena/condición A/B para demostrar ≥3 repeticiones equivalentes en un PC modesto y otro potente. Las capturas no incluyen `FrameType`, por lo que no sirven para separar de forma fiable frames generados y renderizados al evaluar generación de frames.

| Tipo de PC | Antes | Después | IC 95 % de la diferencia | Estado |
|---|---|---|---|---|
| Modesto | Falta línea base identificada | Falta condición B repetida | No calculable | No verificado |
| Potente | Falta línea base identificada | Falta condición B repetida | No calculable | No verificado |
| Portátil | Falta identificar cargador, modo energético y temperatura | Pendiente | No calculable | No verificado |

No se ha demostrado +50 % de FPS ni otra ganancia. No es una cifra garantizable para cada juego y hardware.

## Fallos reproducidos y correcciones aplicadas

### Restauración

Antes, `restore_state` podía contar como restaurado un proceso cuyas llamadas fallaban; `restore_file` eliminaba su único respaldo. La prueba con `AccessDenied` reproducía ese comportamiento. Ahora conserva los registros pendientes, distingue restaurados de pendientes y permite reintentar. Un PID reutilizado se descarta sin modificar el proceso nuevo. Una reanudación ya conseguida queda registrada para no repetirla en el siguiente reintento.

Antes, aislamiento y CPU Sets podían modificarse antes de guardar el estado en disco. Ahora se publica primero un JSON completo mediante temporal en el mismo directorio, `flush`, `fsync` y reemplazo. Si falla la publicación, no se ejecuta la siguiente modificación. La prueba de fallo de escritura/reemplazo comprueba que el respaldo anterior permanece intacto. Se aplica también a los diarios de servicios y energía.

Se guardan afinidad y prioridad observadas, sin inventar valores normales para procesos recién creados. Se leen y conservan las máscaras originales de PowerThrottling/EcoQoS; si Windows no permite leerlas, esa modificación se omite. Los registros antiguos que no guardaban máscaras siguen teniendo una recuperación limitada: el estado original no puede reconstruirse retroactivamente. [GetProcessInformation](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-getprocessinformation), [SetProcessInformation](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-setprocessinformation).

Los fallos de restauración energética ya no borran el respaldo. Una nueva sesión no puede sobrescribir un diario de procesos o energía pendiente. El evento de restauración incluye el número de procesos pendientes.

**Límite:** la publicación atómica reduce ventanas de corrupción, pero no demuestra persistencia ante pérdida física de energía, ni recuperación inmediata si mueren todos los componentes. Deben probarse puntos de fallo, reinicio y apagón en un entorno controlado. Tampoco resuelve aún todas las escrituras de registro del proyecto.

### Medición

El análisis eliminaba automáticamente frames >250 ms y mesetas de FPS atribuidas a menús. Eso podía ocultar precisamente los tirones que se quiere mejorar. Reproducción sintética: 40.000 frames de 4 ms y 50 de 300 ms dan un 0,1 % low de aproximadamente 3,3 FPS; quitando los frames largos se convertía artificialmente en 250 FPS.

Las métricas oficiales, el comando `bench` y las entradas al análisis de pacing conservan ahora esos frames. Solo una segmentación externa por log permite excluir intervalos; sin ella la selección queda `unverified`. Los filtros heurísticos antiguos siguen disponibles como utilidades, pero ya no alimentan esas rutas oficiales. Un log tampoco demuestra por sí solo que dos escenas sean equivalentes.

`METRICS_VERSION=6` distingue esta definición de historiales anteriores. No se reescribieron las capturas ni el historial del usuario. El 1 %/0,1 % low se define expresamente como el inverso del percentil 99/99,9 del frametime, no como la media del peor porcentaje.

El bootstrap circular mantiene el tamaño de muestra e incluye la cola que antes podía truncarse. Calcula diferencias sin redondearlas antes de obtener intervalos. Se comparan 1 % low, 0,1 % low, varianza y FPS medios; para varianza, bajar es mejorar. Se rechazan valores no finitos/no positivos. Un intervalo que cruza cero sigue siendo inconcluso.

**Límite:** `zdge bench A B` sigue comparando dos capturas. Sus intervalos por bloques no sustituyen un experimento con repeticiones independientes, ni corrigen por selección de la mejor técnica entre muchas. No se mide latencia física completa de entrada con frametimes. Hace falta evaluación a nivel de repetición y un criterio de aceptación conjunto; no basta que una sola columna diga `MEJORA`.

### Handles sobre el juego (regla 1) — segunda pasada, mismo día

Reproducido: en psutil 7.2.2, `psutil.Process(pid)` llama en su constructor a `create_time(fast_only=True)`, que abre el proceso con `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)`. `process_iter()` construye un `Process` por cada PID nuevo, y `pid_exists()` también abre el proceso. Por tanto la detección (`find_game`), `refresh()` (aislamiento del fondo), el informe, la comprobación de IFEO (`self.game.nice()` sobre un juego protegido) y la interfaz (`gm_list_processes`, escaneo de apps) abrían el juego y su antitrampas en cada sondeo.

Corrección: `native.procs()` (`NtQuerySystemInformation` clase 5) y `native.image_path()` (clase 88, `SystemProcessIdInformation`) leen pid, padre, hora de creación, nombre, CPU, cambios de contexto, memoria, prioridad base y ruta **sin abrir ningún proceso**. El juego se representa con `native.Ref`, que nunca se abre. Solo se abre un proceso con psutil después de decidir, por nombre y ruta, que se va a tocar, y tras comprobar su identidad (pid + hora de creación) en la tabla del sistema, de modo que un PID reutilizado por un juego no se abre al restaurar. Las únicas excepciones conscientes: juegos listados en `touch_game` (sin antitrampas, para subir su prioridad) y la línea de comandos de `java.exe` para reconocer Minecraft Java (sin antitrampas de cliente).

Verificación: los valores coinciden con psutil en los 194 procesos de este equipo (nombre, hora de creación, CPU, cambios de contexto, ruta). Una enumeración completa con rutas cuesta ~4,4 ms, frente a ~7,7 ms de la primera pasada de psutil. Nueva prueba `Live.test_protected_game_is_never_opened`: un proceso hijo hace de juego protegido y se intercepta `psutil.Process.__init__` y `OpenProcess` de `native`; detección, sesión, `refresh()` y restauración no abren el juego y sí el proceso de fondo. Se comprobó que la prueba falla si se reintroduce un `psutil.Process(fg)` en la detección. **No verificado:** auditoría a nivel de kernel (SACL/ETW de acceso a objetos) con un antitrampas real; llamadas indirectas que psutil u otras bibliotecas hagan fuera de estas rutas.

### Temporizador: resultados negativos medidos

`test_timer_resolution_is_requested_and_released` falla de forma intermitente (pide 0,5 ms y recibe 1,0 ms) tras ejecutar la clase `Live` entera; pasa sola y falla igual sin los cambios de esta pasada. No hay un único test culpable (bisección dejando uno fuera). Se probaron dos hipótesis, 3 repeticiones × 5 mediciones de 200 `Sleep(1)`:

| Condición | Error mediano de `Sleep(1)` | Conclusión |
|---|---|---|
| Normal | 0,31–0,35 ms | Base |
| Excluir `IGNORE_TIMER_RESOLUTION` (máscara 0x4) | 0,33–0,34 ms | Sin efecto: descartado |
| Motor con EcoQoS | 0,33–0,34 ms | EcoQoS no anula la petición aquí |
| EcoQoS + exclusión 0x4 | 0,31–0,35 ms | Sin efecto: descartado |

Es un microbenchmark del proceso que pide la resolución, no una mejora de juego. En un proceso en segundo plano o con la pantalla apagada el comportamiento de Windows 11 puede diferir; no verificado.

### Primer A/B en partida real: Deadlock, ZDGE activado frente a desactivado

`scripts/ab_live.py` (Administrador): el motor instalado suelta el juego; 8 bloques de 60 s en orden ABBAABBA en la misma partida; ON = sesión completa de ZDGE de este repositorio (54 procesos a las CPU 12–15 con EcoQoS y memoria/E-S bajas, 3–4 congelados, 6 servicios en pausa, modo de energía), OFF = todo restaurado; 10 s de asentamiento por bloque; frames por ETL (0 eventos perdidos). Unidad = bloque, IC 95 % de Welch. PC potente (este equipo, ~120–230 FPS).

Ejecución 1: inválida por escena. Un bloque ON con el juego a ~9 FPS durante 40 s (segundo plano o menú), dos bloques con límites de FPS distintos (120 y 233) y un tirón de 2,4 s en un OFF. Única pareja comparable (bloques 5 y 6, ambos limitados a 120 FPS): ON 1 % low 87,4 / 0,1 % low 82,4; OFF 87,7 / 83,5.

Ejecución 2 (escena más estable):

| Métrica | ON − OFF | IC 95 % | Veredicto |
|---|---|---|---|
| 1 % low | −5,44 FPS | [−28,79, +17,91] | inconcluso |
| 0,1 % low | −16,70 FPS | [−58,85, +25,46] | inconcluso |
| Desviación del frametime | +0,18 ms | [−0,27, +0,62] | inconcluso |
| FPS medios | −2,20 | [−34,05, +29,65] | inconcluso |

Frames >2,5× la mediana del bloque: ON 25, 0, 23, 12; OFF 0, 14, 0, 10. Aparecen en ambas condiciones y repartidos por el bloque, no al principio (no es la transición). La tendencia apunta en contra de ZDGE en este PC, **sin significancia**: no se puede afirmar ni que mejore ni que empeore. Variación entre bloques por escena: 1 % low ±13,4, 0,1 % low ±24,2 y FPS medios ±18,2. Para detectar 5 FPS de diferencia con potencia del 80 % harían falta ~113, ~369 y ~209 bloques por condición: en partida libre es inviable. Hace falta una escena determinista (repetición/demo del juego o benchmark integrado), con cada pasada como unidad.

## Incumplimientos pendientes que impiden certificar el motor

1. **Handles de procesos.** Corregido en detección, sesión, informe e interfaz (ver arriba). Quedan rutas que no se ejecutan con un juego abierto (`blame` sale si hay uno) o que solo abren procesos propios de ZDGE.
2. **PresentMon en vivo.** Sustituido por ETL + análisis sin conexión en juegos protegidos (ver «Captura de frames por ETL»). `QueryProcessName` del código fuente 2.6.1 abre `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)` fuera de la ruta de ETL offline. `no_touch` de ZDGE no cambia ese comportamiento. La captura en vivo existente no está certificada bajo la prohibición estricta del usuario. Evaluar consumidor ETW propio o captura ETL y análisis offline, con auditoría de llamadas y coste. [OutputThread.cpp](https://github.com/GameTechDev/PresentMon/blob/v2.6.1/PresentMon/OutputThread.cpp).
3. **Cambios persistentes.** IFEO y preferencias de GPU necesitan diario previo, identidad del valor/tipo original, restauración de ausencia/herencia, detección de cambios ajenos y recuperación automática. Actualmente no toda esa cadena existe. La rama del juego tocable también necesita restaurar exactamente sus ajustes, no solo los de fondo.
4. **Supervisor.** El relanzamiento por actualización no es un supervisor completo de recuperación tras cualquier terminación. No se ha probado la muerte simultánea de interfaz/motor ni un apagón.
5. **Servicios y trabajo del usuario.** No cambiar el tipo de inicio es necesario, pero insuficiente: parar un servicio o suspender una app puede interrumpir trabajo. Las listas amplias no demuestran ausencia de impacto.
6. **Diagnóstico previo.** El modo ligero aplica acciones por características del equipo antes de demostrar el cuello de botella de la sesión. Medianas CPU/GPU no distinguen con fiabilidad espera por límite de FPS, memoria, potencia o temperatura.
7. **Presupuesto.** El muestreador de culpables conserva series que crecen con la sesión; ETW tiene buffers adicionales y la interfaz posee sus propios sondeos. CPU <0,3 %, RAM <60 MB y despertares mínimos **no están verificados**. Medir motor, ayudantes y buffers por separado y en conjunto.
8. **Diagnóstico de hardware.** `ConfiguredClockSpeed < Speed` de SMBIOS no prueba que XMP/EXPO esté desactivado ni sustituye leer perfiles SPD. Un módulo tampoco basta para afirmar el modo real de canales. La limitación de rendimiento de CPU no distingue por sí sola temperatura y potencia. [Win32_PhysicalMemory](https://learn.microsoft.com/en-us/windows/win32/cimwin32prov/win32-physicalmemory).

## Investigación de técnicas y productos

Esta revisión cubre documentación, código público relevante y contraste con ZDGE. No equivale a haber ejecutado cada producto o benchmark en hardware representativo.

| Producto/técnica | Hallazgo y decisión |
|---|---|
| [Razer Cortex](https://www.razer.com/cortex/booster) | Gestión de aplicaciones y recursos de fondo. ZDGE ya actúa en ese ámbito; no hay prueba local de que ampliar cierres mejore lows sin perjudicar el trabajo. Pendiente de A/B selectivo. |
| [Advanced SystemCare](https://www.iobit.com/product-manuals/asc-help/) | Turbo Boost actúa sobre servicios/apps. Su restauración manual no cumple por sí sola la recuperación automática requerida. No copiar ajustes masivos ni limpiadores como supuesta mejora medida. |
| [Process Lasso](https://bitsum.com/automation/) | Prioridades/CPU Sets y reglas por carga son candidatos para fondo. Una prioridad mayor no aumenta capacidad de cómputo. Comparar reglas selectivas contra no intervenir; nunca operar sobre un juego protegido. |
| [LatencyMon](https://www.resplendence.com/latencymon_using) | Útil para investigar DPC/ISR y problemas de audio; sus umbrales no son métricas de FPS ni latencia de entrada. Controlar perturbación de la propia herramienta y pérdida de eventos. |
| [Special K](https://wiki.special-k.info/specialk/global) | La inyección global no cumple la restricción. Descartada esa integración por seguridad, no por un resultado de rendimiento negativo. |
| [Lossless Scaling](https://store.steampowered.com/app/993090/Lossless_Scaling/) | Herramienta externa de escalado/generación. No se incorpora bajo la restricción actual de mecanismos aplicados por Windows/driver. Más frames presentados no prueba menor latencia. |
| [NVIDIA NVAPI DRS](https://docs.nvidia.com/nvapi/group__drsapi.html) | Candidato: perfiles por ejecutable con lectura/restauración exacta de ajustes, ausencia y herencia. Probar límite, energía y baja latencia por separado. Restaurar defaults no equivale a restaurar el perfil del usuario. |
| [NVIDIA Reflex/baja latencia](https://www.nvidia.com/en-us/geforce/guides/system-latency-optimization-guide/) | Reflex tiene precedencia sobre Ultra Low Latency cuando está activo. No acumular opciones suponiendo beneficios aditivos. |
| [Smooth Motion](https://nvidia.custhelp.com/app/answers/detail/a_id/5621) | Soporte dependiente de GPU/driver. Consultar capacidad real y medir frames renderizados/presentados, latencia y calidad; no contabilizar generación como +50 % de rendimiento de renderizado. |
| [AMD AFMF](https://www.amd.com/en/products/software/adrenalin/afmf.html) | Candidato dependiente de hardware, versión, VSync y juego. Medir latencia además de fluidez. No activar globalmente por detección del fabricante. |
| [AMD ADLX AFMF](https://gpuopen.com/manuals/adlx/adlx-sdk-references/adlx-interfaces/3d-graphics/iadlx3damdfluidmotionframes/) | Existe consulta de soporte/estado y setter. El alcance puede afectar varias GPU; registrar y restaurar dependencias, no asumir aislamiento por juego. |
| [AMD RSR](https://gpuopen.com/manuals/adlx/adlx-sdk-references/adlx-interfaces/3d-graphics/iadlx3dradeonsuperresolution/) | Interactúa con GPU scaling y otras funciones. Separar el beneficio por menor resolución del coste/calidad del escalador. Exigir misma calidad objetivo acordada y recuperación de dependencias. |
| [Intel Control Library](https://intel.github.io/drivers.gpu.control-library/Control/api.html) | Consultar capacidades soportadas para límites, pacing y baja latencia. No asumir equivalencia universal con NVAPI/ADLX. |
| Límite FPS | La simulación `max(trabajo, periodo)` genera hipótesis, no demuestra pacing real. A/B del limitador concreto, con escena/VRR/Reflex constantes y latencia incluida. |
| HAGS/VRR/MPO/ReBAR | Diagnosticar soporte y estado antes de recomendar. No hay justificación para apagar MPO o HAGS universalmente. MPO puede favorecer presentación eficiente. [DXGI flip model](https://learn.microsoft.com/en-us/windows/win32/direct3ddxgi/for-best-performance--use-dxgi-flip-model). |
| Interrupciones GPU/red | Windows recomienda normalmente la política predeterminada. El selector actual de IRQ de ZDGE usa pocas sesiones y una mediana, insuficiente para el criterio solicitado. [Interrupt affinity](https://learn.microsoft.com/en-us/windows-hardware/drivers/kernel/interrupt-affinity-and-priority). |
| Temporizador | Mejorar `Sleep(1)` del medidor no prueba mejorar un juego. El comportamiento es dependiente de proceso/versión y puede elevar consumo. No aplicar un ganador del microbenchmark como ganador de FPS. [timeBeginPeriod](https://learn.microsoft.com/en-us/windows/win32/api/timeapi/nf-timeapi-timebeginperiod). |
| ETW en proceso | Candidato para retirar procesos auxiliares/archivos. Debe conservar eventos perdidos, tiempo real y coste de buffers; una captura con pérdidas no puede demostrar ausencia de tirones. [ETW](https://learn.microsoft.com/en-us/windows/win32/etw/about-event-tracing). |
| Rust | Candidato arquitectónico, no ganancia supuesta. Medir primero el coste por componente y conservar pruebas de paridad. No se reescribió el motor sin esa evidencia. |

Otras hipótesis: caché de shaders fría, compilación en segundo plano, presión de memoria y paginación, disco mecánico/lleno, overlays, selección real de GPU y cargador. No eliminar cachés ni recortar working sets indiscriminadamente: forzar recargas puede empeorar lows. Comparar escenarios fríos y calientes de forma explícita. Para portátiles, comprobar suministro eléctrico mediante [GetSystemPowerStatus](https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-getsystempowerstatus) y correlacionarlo con telemetría; la recomendación de enchufar no requiere cambiar políticas a ciegas.

## Descartes y resultados negativos

- Inyección/hooking de Special K y técnicas equivalentes: fuera de las reglas; **no probado por rendimiento**.
- Inferir menús por un frametime largo o una meseta de FPS: descartado para métricas oficiales por sesgo reproducido.
- Restaurar a valores por defecto inventados y eliminar respaldo después de un fallo: descartado por fallo de reversibilidad reproducido.
- Usar microbenchmarks de temporizador, FPS generados o simulaciones de pacing para anunciar ganancias reales: evidencia insuficiente.
- Desactivar servicios, HAGS/MPO o cambiar IRQ de forma universal: sin evidencia específica que permita aceptarlo.

No hay una lista de técnicas con A/B real negativo: no se han realizado esos experimentos. No se presenta una técnica no probada como si hubiera perdido un benchmark.

## Protocolo necesario para continuar rendimiento

Registrar ID del equipo, CPU/GPU/RAM, velocidad efectiva y procedencia del dato, placa/BIOS, Windows/driver, alimentación, pantalla, configuración/resolución del juego, escena/ruta reproducible y hashes de configuración. Guardar versión de capturador, pérdidas de eventos y frames generados cuando existan.

Establecer ≥3 repeticiones base por equipo. Aleatorizar/contrabalancear A/B, separar calentamiento de medición, fijar caché y condiciones térmicas y repetir cada condición. Usar la repetición como unidad experimental; los frames de una misma partida no son miles de experimentos independientes. Predefinir duración, exclusiones externas y métricas antes de ver resultados.

Analizar por orden 1 % low, 0,1 % low, varianza, latencia y FPS medios, con IC 95 %. Falta de significancia de una regresión no demuestra ausencia de regresión. No aceptar una técnica si alguna métrica necesaria falta o resulta inconclusa para el criterio de no empeorar. Al explorar muchas técnicas, controlar selección/multiplicidad y confirmar en capturas nuevas. El resultado aceptado debe ser específico de hardware/juego/escenario.

## Verificación de esta entrega

Segunda pasada: `python -B -m unittest test_zdge test_release` → **144 pruebas, OK** en las dos últimas ejecuciones completas. Dos tests dependen del estado del equipo y fallan a veces: el del temporizador (descrito arriba, también sin estos cambios) y `test_trim_only_frees_big_background_apps` (espera 1,5 s a que un hijo reserve 80 MB). Ambos pasan al ejecutarlos solos. El instalador se compiló con `scripts/build-release.ps1` a prioridad Idle y se dejó en `build/candidate/ZDGE-1.2.3-setup.exe` (SHA-256 `c5c547be0b86783b884826c085fdf280a02e1a4b5550ffc8abc2ea8940b9f310`, recompilado con `frametrace.py`) para no sobrescribir el 1.2.3 publicado en `dist/`. El paquete preparado importa y ejecuta `native.procs`, `audit.read_processes` y `ui_server.gm_list_processes` con su runtime embebido. **No ejecutado:** instalar/desinstalar ese candidato (sustituiría el ZDGE activo del usuario).

### Captura de frames por ETL (juegos con antitrampas)

Implementado en `frametrace.py`. En juegos que no están en `touch_game`, ZDGE ya no lanza PresentMon en vivo (que abre cada proceso que presenta para leer su nombre). El motor crea su propia sesión ETW (`StartTraceW`/`EnableTraceEx2`, sin logman ni procesos auxiliares) que escribe a un `.etl` con los mismos proveedores, IDs de evento, niveles y keywords que PresentMon 2.6.1 con sus opciones por defecto (pantalla, GPU y entrada), con reloj QPC. Al cerrar el juego se ejecuta `PresentMon --etl_file … --process_id …` sin conexión, a prioridad Idle y sin ventana; en ese modo PresentMon no llama a `OpenProcess`. El `.etl` se borra tras convertirlo. Los eventos perdidos de ETW constan en el informe y en `sessions.jsonl` (`"etw"`, `"capture": "etl"`).

Reversibilidad: antes de grabar se escribe `data/frames_trace.json`. Si el motor muere, al arrancar para la sesión ETW huérfana y borra el `.etl` a medias. El archivo tiene un tope de 4 GB (modo secuencial: al llegar ETW deja de escribir). Sin Administrador no hay captura, y nunca se recurre a PresentMon en vivo para un juego protegido.

Diferencias con PresentMon en vivo: no se replican el proveedor `Microsoft-Windows-Direct3D12` (solo para compilación de shaders, desactivado por defecto) ni `Nvidia_PCL` (opción `--track_pc_latency`). En Windows 10, PresentMon quita algunos bits de keyword de ciertos eventos; aquí se usa la unión, ligeramente más amplia, y el filtro por ID evita el resto.

Verificado sin Administrador: estructuras binarias (`EVENT_TRACE_PROPERTIES` 120 bytes, `ENABLE_TRACE_PARAMETERS` 48 bytes, filtro de IDs), que un juego protegido nunca lanza PresentMon en vivo, la llamada al análisis sin conexión y la recuperación tras un cierre forzado (6 pruebas nuevas, 150 en total).

**Verificado en real** con `scripts/verify_etl.py` (PowerShell de Administrador): las dos capturas a la vez, 30 s, sobre Deadlock (`deadlock.exe`, sin antitrampas de kernel conocido; PresentMon en vivo solo se usó como referencia sobre ese juego), en este PC, dos ejecuciones:

| Ejecución | `.etl` | MB/hora | Eventos perdidos | FPS medios vivo / ETL | 1 % low vivo / ETL | 0,1 % low vivo / ETL | Análisis |
|---|---|---|---|---|---|---|---|
| 1, sin compresión | 53,2 MB | 6270 | 0 | 137,41 / 137,31 | 92,05 / 91,93 | 68,23 / 67,94 | 0,5 s |
| 2, `EVENT_TRACE_COMPRESSED_MODE` | 6,7 MB | 788 | 0 | 130,46 / 130,70 | 86,06 / 85,78 | 32,82 / 32,82 | 0,3 s |

Ejecución 2, frame a frame: los 3912 frames de la captura en vivo aparecen en la del ETL (79 más fuera de su ventana, porque el ETL empieza antes y acaba después). Diferencia mediana < 1,5 µs en `MsBetweenPresents`, `MsCPUBusy`, `MsGPUBusy`, `MsBetweenDisplayChange`, `MsUntilDisplayed`, `MsClickToPhotonLatency` y `MsAllInputToPhotonLatency`; máxima 57 µs (cada sesión ETW pone su propia marca de tiempo). `PresentMode` idéntico en todos.

Tamaño (ejecución 1, `tracerpt -summary`): 338 366 eventos en 30 s, el 75 % `QueuePacket`/`DmaPacket` de DxgKrnl de todos los procesos. No se pueden quitar: alimentan `MsGPUBusy` (diagnóstico CPU/GPU), el modo de presentación y la latencia. El `.etl` se comprime ~8× (zlib-1) o ~13× (zstd-1); con `EVENT_TRACE_COMPRESSED_MODE` ETW lo comprime al escribir: 6270 → 788 MB/hora. Con el tope de 4 GB, unas 5 h de partida a ~130 FPS; a más FPS, proporcionalmente menos (no medido).

CPU del proceso grabador: 0,031–0,047 s en 30 s, frente a 0,12–0,28 s de PresentMon en vivo. **No equivale a un ahorro demostrado:** el coste de ETW dentro del kernel (escritura y compresión de búferes) no aparece en esas cifras. No se midió en un PC modesto ni con un juego con antitrampas real (que es justo el caso de uso: ahí PresentMon en vivo no se puede usar como referencia).

Primera pasada:

`python -B -m unittest test_zdge test_release`: **143 pruebas, OK**, 13,308 segundos en el entorno local. Incluye procesos hijos propios para aislamiento/restauración y regresiones de diario/estadística. Una ejecución parcial previa tuvo `WinError 10053` en una conexión HTTP local; no reapareció en la suite completa. No se presenta ese fallo intermitente como corregido.

La compilación y comprobación del paquete se registran al finalizar. La instalación interactiva completa, reinstalación, desinstalación, apagón, presupuesto durante juegos y A/B en dos equipos permanecen pendientes. Un instalador compilado no convierte los incumplimientos pendientes del motor en requisitos satisfechos.
