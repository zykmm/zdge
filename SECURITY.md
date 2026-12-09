# Security Policy

## Reporting a vulnerability

Report security issues privately through
[GitHub Security Advisories for zykmm/zdge](https://github.com/zykmm/zdge/security/advisories/new).
Do not open a public issue for a vulnerability.

Include the ZDGE version (release tag, or `git rev-parse --short HEAD` for a source
install), the Windows build, the steps to reproduce, and what a buggy release or an
attacker would gain. We will answer on the advisory and coordinate disclosure there.

Bugs that are not security issues go in the
[bug report](https://github.com/zykmm/zdge/issues/new?template=bug_report.yml) instead.

## What ZDGE does to the system

Knowing the boundaries makes reports easier to judge:

- Installing needs administrator rights: the code goes to `C:\Program Files\ZDGE`, which standard users cannot
  change, and ZDGE is registered to run at sign-in. Game Mode
  runs elevated too, because pausing services and changing process affinities requires it.
- During a game session ZDGE pauses a fixed list of Windows and third-party services and
  moves third-party processes to the efficiency cores. Everything is restored when the
  game closes: the previous state is written to `%LOCALAPPDATA%\ZDGE\data` before anything is changed, and
  the next start (or `runtime\python.exe zdge.py restore` in the install folder) reverts an interrupted session.
- ZDGE never reads or writes game memory, never touches the game process when an anti-cheat
  is present, and never stops networking, audio, Bluetooth, controllers, Defender or
  anti-cheat services.
- ZDGE is not an anti-cheat bypass and never claims to be one. It does not tamper with
  anti-cheat, does not inject code into games, and does not hide or spoof anything from
  anti-cheat software.

## What counts as a security issue

Report privately if a release:

- performs changes outside its documented reversible session changes: anything that
  survives the session, or that `restore` does not put back;
- runs something unverified where it claims to verify it (PresentMon is checked against a
  pinned SHA-256 and Intel's Authenticode signature before it is executed);
- exposes the local UI API (`ui_server.py`, bound to 127.0.0.1 with a random token) to
  other machines or to other users on the same PC;
- executes or loads files controlled by someone other than you;
- asks for more privilege than documented.

Report too if ZDGE presents itself as an anti-cheat bypass or behaves like one. That would
be a documentation and behaviour problem with security implications.

## Supported versions

The latest release is supported. Older releases may not receive fixes: upgrade first and
re-test.

---

# Política de seguridad

## Cómo informar de una vulnerabilidad

Informa de los problemas de seguridad de forma privada mediante
[GitHub Security Advisories para zykmm/zdge](https://github.com/zykmm/zdge/security/advisories/new).
No abras una incidencia pública para una vulnerabilidad.

Incluye la versión de ZDGE (release, o `git rev-parse --short HEAD` si vas desde el
código), la compilación de Windows, los pasos para reproducirlo y qué conseguiría una
release defectuosa o un atacante. Responderemos en el advisory y allí coordinaremos la
divulgación.

Los fallos que no son de seguridad van en el
[informe de error](https://github.com/zykmm/zdge/issues/new?template=bug_report.yml).

## Qué hace ZDGE en el sistema

Conocer los límites hace los informes más fáciles de valorar:

- La instalación necesita derechos de administrador: el código va a `C:\Program Files\ZDGE`, que un usuario
  estándar no puede cambiar, y ZDGE se registra para arrancar con la sesión. El Modo juego también funciona elevado, porque pausar servicios y cambiar
  afinidades de procesos lo exige.
- Durante una partida, ZDGE pausa una lista fija de servicios de Windows y de terceros y
  mueve los procesos de terceros a los núcleos de eficiencia. Todo se devuelve al cerrar el
  juego: el estado anterior se guarda en `%LOCALAPPDATA%\ZDGE\data` antes de tocar nada, y el
  siguiente arranque (o `runtime\python.exe zdge.py restore` en la carpeta de instalación) revierte una sesión interrumpida.
- ZDGE nunca lee ni escribe memoria del juego, nunca toca el proceso del juego cuando hay
  anti-cheat y nunca detiene red, audio, Bluetooth, mandos, Defender ni servicios de
  anti-cheat.
- ZDGE no es un bypass de anti-cheat y nunca lo afirma. No manipula el anti-cheat, no
  inyecta código en los juegos y no oculta ni falsifica nada ante el software de anti-cheat.

## Qué cuenta como problema de seguridad

Informa de forma privada si una release:

- hace cambios fuera de sus cambios de sesión reversibles documentados: lo que sobreviva a
  la sesión, o lo que `restore` no devuelva;
- ejecuta algo sin verificar donde dice verificarlo (PresentMon se comprueba contra un
  SHA-256 fijado y la firma Authenticode de Intel antes de ejecutarlo);
- expone la API local de la interfaz (`ui_server.py`, limitada a 127.0.0.1 con token
  aleatorio) a otras máquinas o a otros usuarios del mismo PC;
- ejecuta o carga archivos controlados por alguien que no eres tú;
- pide más privilegios de los documentados.

Informa también si ZDGE se presenta como bypass de anti-cheat o se comporta como tal.
Sería un problema de documentación y de comportamiento con implicaciones de seguridad.

## Versiones admitidas

Solo se admite la release más reciente. Las anteriores pueden no recibir correcciones:
actualiza primero y vuelve a probar.
