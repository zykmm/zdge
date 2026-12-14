# Contributing to ZDGE

Thank you for helping. ZDGE is licensed GPL-3.0-only. By contributing you agree that your
work is distributed under the same license, with copyright held by the ZDGE contributors,
and that you follow the [Code of Conduct](CODE_OF_CONDUCT.md).

Contributions with data beat contributions with opinions. A bug report with a session
report attached, or a change with a before/after measurement, is the fastest way in.

---

# Contribuir a ZDGE

Gracias por ayudar. ZDGE se distribuye bajo GPL-3.0-only. Al contribuir aceptas que tu
trabajo se publique bajo la misma licencia, con copyright de los colaboradores de ZDGE, y
que sigues el [Código de Conducta](CODE_OF_CONDUCT.md).

Las contribuciones con datos ganan a las contribuciones con opiniones. Un informe de error
con un informe de sesión adjunto, o un cambio con una medición antes/después, es lo más
rápido para entrar.

## English

### Report a bug

Open a [bug report](https://github.com/zykmm/zdge/issues/new?template=bug_report.yml) and
attach a session report:

1. Reproduce the problem with Game Mode on.
2. Run `python zdge.py history` and paste the output into the issue. It lists every session
   with its frame metrics and, when FPS dropped, what changed on the system between the
   good session and the bad one.
3. If the bug is about one session in particular, also attach the matching files from
   `data/reports/` (frame captures and audit snapshots) and `data/zdge.log`. You can redact
   personal paths.

Fill in the Windows build (Winver), the game, and the ZDGE version: the release you
installed, or `git rev-parse --short HEAD` for a source install. Say what you expected and
what actually happened.

### A game is not detected

Open a [game not detected](https://github.com/zykmm/zdge/issues/new?template=game-not-detected.yml)
issue with the game's name, the full path of its `.exe`, the launcher you start it from
(Steam, Epic, Riot, Xbox, GOG, Minecraft or other) and how it runs: fullscreen, borderless
or windowed. No session report is needed for this one.

### Run the tests

Tests need no administrator rights and change nothing on the system:

```powershell
python -m unittest test_zdge test_release test_hardening
```

`test_zdge` covers the engine (noise attribution, game mode, metrics, pacing);
`test_release` covers the install and onboarding path. Run both before opening a pull
request. CI runs the same tests, builds the browser UI and checks the native window.

### Build the interface

`ZDGE.exe` is a native Rust window in `native/` (Slint, software renderer, no WebView2). Each screen of
`ui/src/*.jsx` has its module in `native/src/pages/`, with the same data, maths and texts; the layout lives in
`native/ui/*.slint`. Build it with `cargo build --release --manifest-path native/Cargo.toml` and copy
`native/target/release/zdge-native.exe` to `ZDGE.exe`. `ZDGE_NATIVE_ROUTE=stats` opens a given screen.

The browser interface is React + Vite under `ui/` (`python ui_server.py`):

```powershell
cd ui
npm ci
npm run build
```

`npm test` runs the Playwright UI tests (CI installs Chromium first with
`npx playwright install chromium`).

### Code style

- **Python 3.14.** Standard library plus `psutil` and `Pillow` only. A new runtime
  dependency needs an issue and a reason first.
- Match the file you are editing. Comments explain why, not what.
- **UI.** React 19, plain CSS. Run `npm run format` in `ui/` (Prettier) before committing.
- **Strings.** Every new user-facing string goes into all languages the interface ships
  (English, Spanish, Polish, German). Documentation is kept in English (`README.md`) and
  Spanish (`README.es.md`); update both when behaviour changes.

### Design rules: reversible and measured

These are not preferences. They are what the project is:

- **Reversible.** Write the previous state to `data/` before you change it and restore it
  afterwards, the way `gamemode.py` and `fixes.py` do. A change that cannot be undone does
  not ship. If a session is interrupted, `python zdge.py restore` puts the system back.
- **Pause, don't disable.** Services are stopped for the session and started again after
  it. Their startup type is never reconfigured.
- **Third-party software only.** Nothing under `C:\Windows` is moved or paused.
- **No game-memory access.** Never read or write game memory, and never touch the game
  process when an anti-cheat is present. Anti-cheat, networking, audio, Bluetooth,
  controllers and Defender are off-limits; that list is hard-coded and wins over any
  setting.
- **Measured.** If you claim an improvement, show the numbers: play the same route twice
  before and twice after, then run `python zdge.py bench a.csv b.csv`. If the 95 %
  confidence interval crosses zero, the improvement is not proven and the change is
  reverted.

### Security

Report vulnerabilities privately through
[GitHub Security Advisories](https://github.com/zykmm/zdge/security/advisories/new), not in
a public issue. See [SECURITY.md](SECURITY.md).

---

## Español

### Informar un error

Abre un [informe de error](https://github.com/zykmm/zdge/issues/new?template=bug_report.yml)
y adjunta un informe de sesión:

1. Reproduce el problema con el Modo juego activo.
2. Ejecuta `python zdge.py history` y pega el resultado en la incidencia. Lista cada sesión
   con sus métricas de frames y, cuando bajaron los FPS, qué cambió en el sistema entre la
   sesión buena y la mala.
3. Si el fallo es de una sesión concreta, adjunta también los archivos de `data/reports/`
   (capturas de frames y auditorías) y `data/zdge.log`. Puedes tachar rutas personales.

Indica la compilación de Windows (Winver), el juego y la versión de ZDGE: la release
instalada, o `git rev-parse --short HEAD` si vas desde el código. Di qué esperabas y qué
pasó de verdad.

### Un juego no se detecta

Abre una incidencia de
[juego no detectado](https://github.com/zykmm/zdge/issues/new?template=game-not-detected.yml)
con el nombre del juego, la ruta completa de su `.exe`, el lanzador desde el que lo abres
(Steam, Epic, Riot, Xbox, GOG, Minecraft u otro) y cómo se ejecuta: pantalla completa, sin
bordes o en ventana. Para esto no hace falta informe de sesión.

### Ejecutar las pruebas

Las pruebas no requieren administrador y no cambian nada del sistema:

```powershell
python -m unittest test_zdge test_release test_hardening
```

`test_zdge` cubre el motor (atribución de ruido, modo juego, métricas, pacing);
`test_release` cubre la instalación y la puesta en marcha. Ejecuta las dos antes de abrir
un pull request. CI ejecuta las mismas pruebas, compila la interfaz del navegador y comprueba
la ventana nativa.

### Compilar la interfaz

`ZDGE.exe` es una ventana nativa en Rust en `native/` (Slint, renderizado por software, sin WebView2). Cada
pantalla de `ui/src/*.jsx` tiene su módulo en `native/src/pages/`, con los mismos datos, cálculos y textos; el
diseño está en `native/ui/*.slint`. Se compila con `cargo build --release --manifest-path native/Cargo.toml` y
se copia `native/target/release/zdge-native.exe` como `ZDGE.exe`. `ZDGE_NATIVE_ROUTE=stats` abre una pantalla.

La interfaz del navegador es React + Vite en `ui/` (`python ui_server.py`):

```powershell
cd ui
npm ci
npm run build
```

`npm test` ejecuta las pruebas de Playwright (CI instala Chromium primero con
`npx playwright install chromium`).

### Estilo de código

- **Python 3.14.** Solo biblioteca estándar más `psutil` y `Pillow`. Una dependencia nueva
  necesita antes una incidencia y un motivo.
- Sigue el estilo del archivo que tocas. Los comentarios explican el porqué, no el qué.
- **Interfaz.** React 19, CSS llano. Ejecuta `npm run format` en `ui/` (Prettier) antes de
  confirmar.
- **Cadenas.** Cada cadena nueva de la interfaz va en todos los idiomas que esta publica
  (inglés, español, polaco, alemán). La documentación se mantiene en inglés (`README.md`)
  y español (`README.es.md`); actualiza las dos si cambia el comportamiento.

### Reglas de diseño: reversible y medido

No son preferencias. Son el proyecto:

- **Reversible.** Guarda el estado anterior en `data/` antes de cambiarlo y restáuralo
  después, como hacen `gamemode.py` y `fixes.py`. Un cambio que no se puede deshacer no se
  publica. Si una sesión se interrumpe, `python zdge.py restore` devuelve el sistema a su
  estado.
- **Pausar, no desactivar.** Los servicios se detienen durante la sesión y vuelven a
  arrancar al terminar. Nunca se cambia su tipo de inicio.
- **Solo software de terceros.** Nada bajo `C:\Windows` se mueve o se pausa.
- **Sin acceso a memoria del juego.** Nunca leer ni escribir la memoria del juego, ni tocar
  el proceso del juego cuando hay anti-cheat. Anti-cheat, red, audio, Bluetooth, mandos y
  Defender están fuera de alcance; esa lista está fijada en el código y gana a cualquier
  ajuste.
- **Medido.** Si afirmas una mejora, enseña los números: juega la misma ruta dos veces
  antes y dos después y ejecuta `python zdge.py bench a.csv b.csv`. Si el intervalo de
  confianza del 95 % cruza el cero, la mejora no está probada y el cambio se revierte.

### Seguridad

Informa de las vulnerabilidades de forma privada mediante
[GitHub Security Advisories](https://github.com/zykmm/zdge/security/advisories/new), no en
una incidencia pública. Ver [SECURITY.md](SECURITY.md).
