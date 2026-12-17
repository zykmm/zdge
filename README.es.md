<p align="center">
  <img src="docs/media/banner.png" alt="ZDGE: primero mide, luego optimiza. Una partida real de Valorant: el lobby sube a 996 FPS y la partida va a una mediana de 287 FPS." width="100%" />
</p>

<p align="center">
  <a href="https://github.com/zykmm/zdge/releases/latest"><b>Descargar para Windows</b></a>&nbsp;&nbsp;&nbsp;
  <a href="#instalar"><b>Instalar</b></a>&nbsp;&nbsp;&nbsp;
  <a href="#cómo-funciona"><b>Cómo funciona</b></a>&nbsp;&nbsp;&nbsp;
  <a href="#medido-no-prometido"><b>Resultados</b></a>&nbsp;&nbsp;&nbsp;
  <a href="README.md"><b>English</b></a>
</p>

<p align="center">
  <a href="https://github.com/zykmm/zdge/releases/latest"><img alt="Descargar ZDGE 1.3.2 para Windows 11" src="https://img.shields.io/badge/descargar-ZDGE%201.3.2-000?style=flat-square&labelColor=000" /></a>
  <img alt="Windows 11" src="https://img.shields.io/badge/Windows-11-000?style=flat-square&labelColor=000" />
  <img alt="Python 3.14+" src="https://img.shields.io/badge/Python-3.14%2B-000?style=flat-square&labelColor=000" />
  <img alt="Rust + Slint" src="https://img.shields.io/badge/Rust-Slint-000?style=flat-square&labelColor=000" />
  <img alt="Todo cambio es reversible" src="https://img.shields.io/badge/cambios-reversibles-000?style=flat-square&labelColor=000" />
</p>

<br />

Tu PC iba rápido la semana que lo montaste. Tres meses después el mismo juego va más lento y nadie sabe decirte por qué.
Casi todos los optimizadores responden con una lista de ajustes del registro aplicados a ciegas. Windows 11 deshace la
mitad sin avisar, y la otra mitad nunca se midió.

**ZDGE mide primero.** Graba cada frame que juegas con PresentMon de Intel, averigua qué le está quitando procesador a
tu juego, lo aparta mientras juegas y lo deja todo como estaba en cuanto cierras el juego.

<p align="center">
  <img src="docs/media/home.es.png" alt="Inicio de ZDGE en español: el rotor con el nuevo logo de carriles, Game Mode activo, la última partida y tu evolución por juego" width="100%" />
</p>

## Qué pasa cuando abres un juego

El motor arranca al iniciar sesión, sin ventanas. La app se cierra a la bandeja del sistema: queda a un clic y nunca
estorba. Cuando empieza un juego, ZDGE lo nota en pocos segundos y:

- **Le da al juego los núcleos rápidos.** Las demás apps de terceros pasan a los núcleos de ahorro con
  [EcoQoS](https://devblogs.microsoft.com/performance-diagnostics/introducing-ecoqos/), prioridad de memoria baja y
  prioridad de disco baja, así Windows recicla sus páginas antes que las del juego.
- **Pausa el trabajo de fondo de Windows.** La búsqueda, Windows Update, la optimización de entrega y la telemetría se
  detienen durante la partida sin cambiar su tipo de inicio. Windows no tiene nada que «reparar», así que nada se
  desajusta con el tiempo.
- **Vigila lo que se despierta.** Windows rearranca Update a mitad de partida. ZDGE lo comprueba cada 30 segundos y lo
  vuelve a pausar, y también manda a los núcleos de fondo los procesos de mantenimiento de Windows.
- **Lo restaura todo** al cerrar el juego: afinidades, prioridades y servicios. Todo lo que cambia queda apuntado antes
  en un archivo de estado: si ZDGE se cierra a mitad de partida, al volver a arrancar lo deja todo como estaba.

Nunca toca el proceso del juego si tiene antitrampas y **nunca lee ni escribe la memoria del juego** (ni inyección, ni
hooks, ni driver). Nunca detiene la red, el audio, el Bluetooth, los mandos, Defender ni los servicios de antitrampas.
Esa lista está en el código y manda sobre cualquier ajuste, y `config.json` no puede añadirle servicios: el motor corre
con administrador y ese archivo lo puede cambiar cualquier programa tuyo.

### Lo que ZDGE ya no hace

Una auditoría en diciembre de 2026 quitó todos los ajustes que cambiaban Windows para siempre sin una ganancia medida,
o con un coste conocido. Si una versión anterior aplicó alguno, el motor lo deshace una vez al arrancar (solo desde
sus propios diarios) y la app pide reiniciar cuando hace falta:

- vaciar la lista Standby y la memoria de las apps («Liberar memoria RAM»): Windows la vuelve a llenar enseguida y
  luego hay que leer del disco lo que ya estaba en memoria;
- pausar SysMain; el modo ligero solo pausa una lista corta de actualizadores de otras apps, y por defecto solo va en
  los PCs modestos;
- la prioridad del juego al abrirlo (IFEO `PerfOptions`): se quedaba fuera de la partida y contaminaba el modo
  comparación;
- `GlobalTimerResolutionRequests`, que dejaba a cualquier app imponer 1 ms a todo el sistema;
- fijar las interrupciones de USB, red y audio a una CPU, y el «ajuste» de las de la GPU (dos partidas y un 3 % es
  ruido);
- `PnPCapabilities` en portátiles (con Modern Standby la tarjeta de red tiene que poder dormirse);
- los cambios de todo el PC para el overlay: volver a encender MPO (trae de vuelta los parpadeos por los que su dueño
  lo apagó) y la pantalla completa global. Los arreglos por juego se quedan;
- limpiar los volcados del sistema (`Minidump`, `LiveKernelReports`: la única prueba de un pantallazo azul, un TDR o
  un error WHEA), las descargas de Windows Update y el almacenamiento de los Service Workers;
- congelar los informes de errores y cualquier proceso con una ventana visible.

Las partidas «sin ZDGE» del modo comparación no aplican nada que dure ni lanzan la traza DPC.

## Estadísticas que solo cuentan la partida

Los menús se dibujan muy rápido. En la sesión del banner, los menús de Valorant llegaron a **996 FPS** mientras la
partida iba a una mediana de **287**. Con la media de toda la sesión salen **411 FPS**, un número que nunca viste
jugando. Con la media solo de la partida, **306**.

ZDGE lee el registro del propio juego para saber cuándo estás en partida, en el lobby, cargando o con el juego
minimizado. Fortnite, Valorant y otros juegos de Unreal Engine lo apuntan al milisegundo. En los demás deduce las fases
por los FPS. Solo el tiempo de partida entra en tus estadísticas, y lo demás se sigue viendo en gris.

<p align="center">
  <img src="docs/media/stats-view.png" alt="Sesiones de ZDGE: fluidez, FPS solo de partida, tirones por minuto y gráficos por sesión" width="100%" />
</p>


Cuando una partida sale peor de lo normal, ZDGE dice qué cambió: un límite de FPS que olvidaste, un servicio nuevo de
fondo que usó el 68 % de un núcleo, una actualización del juego o del driver.

**Tu evolución**, en Inicio, pone cada juego junto a su primera partida medida: FPS medio, 1 % bajo y tirones por
minuto, con el cambio de cada uno. Las bajadas se ven igual de claras que las subidas.

## Todos tus juegos, sin listas

ZDGE encuentra lo que tienes instalado en Steam, Epic, Riot, Xbox, GOG y los launchers de Minecraft, y en la lista que
el propio Windows guarda para la Game Bar. Cualquier otro programa que abras a pantalla completa y que dibuje en 3D con
la tarjeta gráfica también cuenta como juego, y ZDGE lo recuerda desde ese momento. Los navegadores, los reproductores
de vídeo y los fondos animados no cuentan.

<p align="center">
  <img src="docs/media/games.png" alt="Ajustes de Game Mode: qué aísla ZDGE mientras juegas, apps en pausa y cuándo se activa" width="100%" />
</p>

## Limpia y desinstala con cuidado

**Limpieza** busca lo que Windows y tus apps reconstruyen solos: temporales, volcados de las apps, cachés de
navegadores y apps (Chrome, Edge, Brave, Opera, Firefox, Discord, Spotify, Teams, Steam, Epic) y cachés de
programación. Solo archivos de más de 24 horas. Los volcados del sistema y las descargas de Windows Update no se tocan:
los primeros son la única prueba de un pantallazo azul, y Windows Update tiene su propia limpieza soportada. Las cachés de shaders y Prefetch se quedan a
propósito: borrarlas hace que tus próximas partidas den tirones mientras todo se recompila. Los instaladores viejos de
Descargas y la papelera también salen, sin marcar, y los instaladores van a la papelera en vez de borrarse.

<p align="center">
  <img src="docs/media/cleanup.png" alt="Limpieza de ZDGE: categorías ordenadas por tamaño, la papelera sin marcar y señalada como definitiva, descargas de Windows Update, temporales y cachés de navegadores y apps" width="100%" />
</p>

**Apps** muestra todo lo instalado, de más a menos pesado, con el icono de cada app. Desinstalar lanza el desinstalador
de la propia app y después ZDGE busca lo que dejó atrás: carpetas y claves del registro que se llaman exactamente como
la app, o `editor\app`. Nada se va sin que lo elijas. Las carpetas van a la papelera y las claves se exportan a un
`.reg` antes de quitarse. Si sigue instalada otra app con el mismo nombre, como otra versión de Python, sus carpetas
nunca cuentan como restos.

<p align="center">
  <img src="docs/media/apps.png" alt="Apps en ZDGE: apps instaladas ordenadas por peso con barra de tamaño, editor y versión, y un botón Desinstalar; WebView2 aparece señalada porque ZDGE la necesita" width="100%" />
</p>

## Medido, no prometido

Estos datos son de un solo PC (Core i5-12600KF, RTX 5060, un módulo DDR5, monitor de 240 Hz). No son una promesa para
el tuyo. ZDGE existe para que midas el tuyo.

| Qué | Resultado |
|---|---|
| Ruido del sistema en los núcleos de rendimiento, todo abierto | Del 2,3 al 2,8 % del tiempo de CPU robado, con huecos de hasta **34 ms** (10 frames a 300 FPS) |
| Lo mismo, con las 8 apps más ruidosas congeladas | **0,15 %**, unas 15 veces menos |
| Media de la sesión con menús frente a solo la partida (Valorant) | 411 FPS frente a **306 FPS** |
| Capturas de frames en disco, 15 sesiones | 2.032 MB en CSV frente a **246 MB**, sin perder un valor y 3 veces más rápidas de leer |
| Servicios que Windows reactivó un mes después de que scripts de «debloat» los desactivaran | DoSvc, SysMain y WSearch: **los tres** |

## Cómo funciona

Tres técnicas hacen las mediciones:

1. **osnoise para Windows.** Linux tiene un [trazador osnoise](https://docs.kernel.org/trace/osnoise-tracer.html) que
   mide cuánto tiempo le roba el sistema a un hilo. Windows no tiene nada parecido. `zdge noise` corre en cada CPU un
   bucle que lee el QPC cada ~140 ns, y cualquier hueco de más de 5 µs es tiempo robado. Repetirlo con prioridad alta
   separa el ruido del kernel y los drivers del de los procesos, sin trazado de kernel.
2. **Bisección de tus apps.** `zdge blame` es un `git bisect` sobre los programas que tienes abiertos. Congela la mitad,
   mide y sigue por la mitad que reduce el ruido, así encuentra al culpable en O(log n) pasos. Vuelve a medir la base en
   cada nivel, detecta apps que solo molestan de dos en dos y te dice cuándo tus apps no son la causa.
3. **Rendimiento con procedencia.** Cada partida se guarda con sus tiempos de frame, el *throttling* de la CPU y una
   huella del sistema: versión del juego, driver, build de Windows, servicios de inicio automático, drivers de arranque,
   entradas Run y resolución del temporizador. Cuando bajan los FPS, `zdge history` dice qué cambió entre la última
   partida buena y la mala. Las comparaciones A/B usan *block bootstrap*, porque los tiempos de frame están
   autocorrelacionados y un bootstrap normal «encuentra» mejoras en el ruido.

Además calcula un **límite de FPS estable** para cada juego. Repite tus frames reales con cada límite posible y elige el
más alto que tu PC cumple en el 99 % de los frames, por debajo del techo VRR de tu monitor.

<details>
<summary><b>Arquitectura</b></summary>

<br />

| Módulo | Qué hace |
|---|---|
| `gamemode.py` | El motor: detecta juegos, aparta todo lo demás en 4 dimensiones (núcleos, EcoQoS, prioridad de memoria, disco), pausa servicios, captura frames y restaura |
| `games.py` | Inventario de juegos (Steam, Epic, Riot, Xbox, GOG, GameConfigStore de Windows, Minecraft) y la biblioteca de juegos aprendidos |
| `matchlog.py` | Fases de partida, lobby y carga desde el registro del propio juego (Unreal Engine), o estimadas por los FPS |
| `native.py` | ctypes sin dependencias: CPU sets y topología P/E, EcoQoS, prioridad de memoria, resolución del temporizador, contadores PDH y uso de GPU por proceso |
| `bench.py` | Métricas de tiempo de frame (1 % y 0,1 % low, tirones), A/B con block bootstrap, historial de partidas y atribución de regresiones |
| `frames.py` | Compresión columnar sin pérdida de las capturas (`.zcsv`: enteros escalados, deltas en zigzag, planos de bytes y zstd) |
| `noise.py` | La sonda osnoise, la calibración de núcleos y la bisección de apps |
| `doctor.py` | Lo que los optimizadores no miran: canales de RAM, XMP, VBS/HVCI, antitrampas en kernel, temporizador global, caché de shaders, límites de FPS |
| `audit.py` | Fotos de servicios, drivers, entradas Run y tareas programadas, y qué cambió desde la última |
| `cleanup.py` | Solo archivos regenerables de más de 24 horas; nunca cachés de shaders, Prefetch, Program Files ni datos de ZDGE |
| `apps.py` | Apps instaladas por peso, el desinstalador de cada app y los restos a la papelera o a una copia `.reg` |
| `ui_server.py`, `native/`, `ui/` | API local en 127.0.0.1 con un token aleatorio; `ZDGE.exe`, una ventana nativa en Rust (Slint, sin WebView2); la interfaz en React para el navegador |

</details>

## Instalar

**Lo más fácil:** descarga [`ZDGE-1.3.2-setup.exe`](https://github.com/zykmm/zdge/releases/latest) desde la
[última versión](https://github.com/zykmm/zdge/releases/latest) y ejecútalo. Acepta el único aviso de Windows: el
instalador deja ZDGE en `C:\Program Files\ZDGE`, donde solo un administrador puede cambiar el código que ejecuta el
motor, registra Game Mode y lo deja activo. Tus partidas y ajustes se guardan en `%LOCALAPPDATA%\ZDGE`. Python va
dentro, así que no necesitas Git, Node ni Rust. Para quitarlo: Configuración > Aplicaciones > Aplicaciones instaladas >
ZDGE > Desinstalar; antes se restaura cualquier sesión activa. En la misma página están el
`ZDGE-1.3.2-windows-x64.zip` portátil y el `SHA256SUMS.txt`. El actualizador de la app solo instala una versión cuyo
`SHA256SUMS.txt` venga firmado con la clave de ZDGE (`SHA256SUMS.txt.sig`, Ed25519; la clave pública va dentro de la
app): quien entrara en la cuenta de GitHub no podría colarte un instalador solo con eso.

<p align="center">
  <img src="docs/installer/01-bienvenida.png" alt="El instalador de ZDGE: ventana sin marco y translúcida, con un rotor girando, el título ZDGE Game Booster y el botón Instalar en lima" width="70%" />
</p>

<p align="center">
  <img src="docs/installer/02-instalando.png" alt="Instalando: porcentaje, contador de pasos y barra de progreso mientras gira el rotor" width="32%" />
  <img src="docs/installer/03-listo.png" alt="Listo: Game Mode activo, arranca con Windows, sin ventanas de más" width="32%" />
  <img src="docs/installer/04-desinstalar.png" alt="Desinstalando: la misma ventana en rojo" width="32%" />
</p>

Desde el código necesitas Windows 11 y [Python 3.14 o posterior](https://www.python.org/downloads/):

```powershell
git clone https://github.com/zykmm/zdge.git
cd zdge
.\ZDGE-instalar.bat
```

Eso instala `psutil` y `Pillow` en las versiones fijadas en `requirements.txt`, registra ZDGE para que arranque al
iniciar sesión sin ventana y lo pone en marcha. Desde una carpeta tuya el motor corre **sin** administrador (sin pausar
servicios ni medir DPC): cualquier programa tuyo podría cambiar ese código, y correría como administrador en cada inicio
de sesión. Para tenerlo todo, usa el instalador. PresentMon se descarga la primera vez que hace falta, y ZDGE comprueba su SHA-256 y la firma Authenticode
de Intel antes de ejecutarlo. Para apagar o encender Game Mode, usa el interruptor de la app o el clic derecho en el icono de la
bandeja; Administrador de tareas > Aplicaciones de arranque solo decide si ZDGE arranca con Windows. Para
quitarlo, ejecuta `python zdge.py uninstall`.

Para compilar tú la ventana de escritorio necesitas además Rust:

```powershell
cargo build --release --manifest-path native/Cargo.toml   # copia native\target\release\zdge-native.exe como ZDGE.exe
```

`scripts\build-release.ps1` compila todo y lo mete en el instalador de `setup\` (Tauri, ventana
transparente). Con `zdge-setup.exe --demo` ves el instalador sin tocar el sistema.

### Línea de comandos

```powershell
python zdge.py clean --apply      # libera temporales y volcados que Windows puede regenerar
python zdge.py doctor             # empieza aquí: qué limita a este PC
python zdge.py noise              # tiempo de CPU robado por núcleo: total, kernel y procesos
python zdge.py blame              # qué app abierta mete el ruido
python zdge.py history            # cada partida, y qué cambió cuando bajaron los FPS
python zdge.py pacing             # límite de FPS estable para cada juego
python zdge.py bench a.csv b.csv  # prueba A/B con intervalos de confianza del 95 %
python zdge.py bench --timer      # la resolución del reloj con la que Sleep(1) despierta más exacto (--apply: solo en partida)
python zdge.py dpc                # qué driver roba más CPU con DPC e ISR (ETW, admin)
python zdge.py irq                # lista las interrupciones (--undo deshace lo que fijó una versión anterior)
python -m unittest test_zdge test_release test_hardening  # pruebas, sin administrador
```

Para probar un ajuste, juega la misma ruta dos veces antes y dos después, y ejecuta `bench`. Si el intervalo de
confianza cruza el cero, el ajuste no hace nada que puedas demostrar: deshazlo.

## Reglas de diseño

- **Pausar, no desactivar.** Windows 11 reactiva lo que desactivas. Los servicios se detienen durante la partida y se
  arrancan después, sin cambiar su configuración.
- **Solo procesos de terceros.** Ningún proceso de `C:\Windows` se mueve de núcleo, se baja de prioridad ni se congela:
  apartar audiodg, dwm o csrss provoca cortes de audio y tirones. La excepción es una lista fija de *servicios* de
  Windows (indexador de búsqueda, Windows Update, telemetría, diagnóstico y parecidos, en `gamemode.py`), que se
  detienen durante la partida y se arrancan después. Nunca los de red, audio, seguridad ni antitrampas.
- **Esperar al antitrampas.** No se congela ninguna app ni se para ningún servicio hasta 45 segundos después de que arranque el juego. Hasta entonces las apps de fondo solo pasan a los núcleos de ahorro.
- **Ceder cuando Windows insiste.** Si Windows rearranca un servicio tres veces en una partida, ZDGE lo deja en paz.
- **Nunca adivinar un número.** Los límites, los núcleos y los culpables salen de mediciones en tu PC, con los datos a
  la vista.

## Próximamente

- Estado de la partida de Counter-Strike 2 y Dota 2 con la Game State Integration de Valve

## Contribuir

Lo más útil que puedes mandar es un fallo con el informe de la partida adjunto: mira
[CONTRIBUTING.md](CONTRIBUTING.md). Si ZDGE no reconoce uno de tus juegos, abre una incidencia de
[juego no detectado](../../issues/new?template=game-not-detected.yml) con la ruta del `.exe`.

## Créditos

[PresentMon](https://github.com/GameTechDev/PresentMon) de Intel captura los frames.
[valleyofdoom/PC-Tuning](https://github.com/valleyofdoom/PC-Tuning) marcó el camino de las pruebas frente a los mitos.
Iconos de [Lucide](https://lucide.dev). El registro completo de la investigación, con cada hipótesis y su veredicto, está
en [docs/research-log.es.md](docs/research-log.es.md).
