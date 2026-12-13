# Changelog

All notable changes to ZDGE are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.3.1] - 2026-12-13

### Fixed

- Ctrl+Shift+O did nothing in a match unless the overlay was already on in the Monitor: it only hid a visible
  overlay. It now turns the overlay on and off during the match, instantly, and the Monitor switch follows. ZDGE
  registers the shortcut only while a game runs, so other apps keep it the rest of the time.

## [1.3.0] - 2026-12-13

### Added

- Monitor (new tab): everything the PC does while you play, live, like MSI Afterburner but with no driver and nothing
  injected. GPU usage, temperature, clocks, VRAM, power, power limit and fan (NVML on NVIDIA; the data Task Manager
  uses on AMD and Intel), CPU usage, busiest thread and real effective clock (turbo included), RAM, committed memory,
  disk, network and ping. Each item is a card with min/avg/max and a graph that glides smoothly; choose what you see,
  1/5/15-minute range, per-thread CPU bars. CPU temperature is shown as unavailable and why: Windows only gives it
  through a low-level driver that anti-cheats block.
- Live FPS, frame time, 1 % and 0.1 % lows for any game, anti-cheat included: Windows' own presentation events (ETW
  real-time session: DXGI, D3D9, and DxgKrnl for Vulkan/OpenGL). The game is never opened. Runs only while the monitor
  or the overlay asks for it. The frame-time graph marks stutters, and a line says what limits your FPS (graphics card,
  one CPU thread, a cap, temperature or power limit).
- In-game overlay: FPS and the data you pick in a corner of the game, on top in borderless and windowed games (not in
  true exclusive fullscreen). A precise column: label on the left, figure aligned on the right, thin separators between
  GPU, CPU and memory, FPS in lime; fixed width, so it never jumps. Click-through, never takes focus, Ctrl+Shift+O hides
  it (the hint shows for a few seconds, then fades). Redraws only when data changes.
  While you play with the window hidden, the monitor keeps recording: back in the app you see the whole match.
- Game Mode switch in the app (sidebar and Overview) and in the tray menu. Off turns the logo grey; on plays the
  installer's green spin-up. Task Manager › Startup apps now only decides whether ZDGE starts with Windows.
- Network: «Check again», the time of the last check, and settings changed outside ZDGE (by hand, a driver or a
  Windows update) show up again as pending, marked, so «Optimize network» can reapply them.

### Changed

- Overview fits on one screen: «Your PC right now» moved to the Monitor, «Check my PC» is a button (its panel appears
  when you run it), games in 4 columns with round play buttons, the recent steps list is shorter.
- Game Mode: six equal cards in three columns (no empty space, no loose switch); «More thorough» and «Pause apps» are
  cards of their own; the duplicate heading and the link to Matches are gone.
- History has a «← Matches» link.
- The installer, `zdge.py install` and the status texts no longer say Game Mode can only be turned off in Task
  Manager: they point to the switch in the app and the tray menu.

### Fixed

- Matches played after a PresentMon live capture could end with no FPS at all (Fortnite and CS2 here: 9.4 and 3.8
  million events lost). When PresentMon was killed at the end of a match its ETW session stayed open with nobody
  reading it, and from then on every frame capture lost all its events. ZDGE now closes that session when the engine
  starts, after every match and before each capture (measured: 157 million lost before, 0 after).
- Mouse-wheel scrolling got stuck on Overview's step list (and on Game Mode's app picker): lists no longer scroll
  inside the page.
- The installer no longer offers the browser's context menu (Save as, Print, Inspect) or its shortcuts.

## [1.2.9] - 2026-12-12

### Added

- Overview: "Your games", with a Play button on each installed game. It opens straight from its store, without the
  store's library: Steam (`steam://rungameid`), Epic (silent launch), Riot Client (`--launch-product=valorant`),
  Battle.net, Ubisoft Connect and Xbox; other games open their own .exe. Games open with your normal rights, never
  as administrator. If the store asks you to sign in (Riot without "Stay signed in"), the card says so: ZDGE never
  stores passwords. A game that is already open says so instead of opening twice.

### Fixed

- Matches showed a single match: it opened filtered to the game of your last match. It now opens on all games.
- Installs without administrator kept the match history inside the program folder, and every update wiped it. Data
  now lives in `%LOCALAPPDATA%\ZDGE`; the installer saves any history it finds before emptying a folder, and the
  engine merges matches recorded by other ZDGE copies (source folder, portable, older installs) without duplicates.
- Game detection: launchers that ship next to the game (`dowser.exe`, `PlayGTAV.exe`, `start_protected_game.exe`,
  `ffxivboot.exe`), error reporters and the Epic overlay are no longer taken for games. A program recognised only by
  its folder must also draw with the GPU. An unknown full-screen program needs about 16 seconds (was 6) and is
  remembered as a game only after a 3-minute session with measured FPS. Titles such as "Apparition" or "Galaxy on
  Fire" are no longer discarded as apps.

## [1.2.8] - 2026-12-12

### Fixed

- The game card disappeared after half a second when the game took the foreground (Left 4 Dead 2 covered it at
  29 %). A separate thread now owns the card's window and puts it back on top the instant the game takes the
  foreground or changes its z-order (and checks every 4 ms), without taking focus from the game. Tested against a
  window that steals the foreground and goes topmost 8 times a second: visible in 240 of 240 samples.
  Games in true exclusive fullscreen (some old DirectX 9 titles) cannot be drawn over without injecting into the
  game, which anti-cheats punish; there the card shows when you Alt+Tab.
- The card used enough CPU to show up in a CPU-bound game's stutters: it now draws at most 120 frames per second
  with a high-resolution timer (the old wait returned instantly when the screen was idle and spun the loop).

## [1.2.7] - 2026-12-12

### Changed

- Fewer tabs (7): History leaves the sidebar (Overview's "What ZDGE did" opens the full history) and Monitor is gone
  (it repeated Overview's "Your PC right now"). "Sessions" is now "Matches", the word used everywhere else.
- Overview drops "Your progress": it compared each game with its very first session and showed red drops that
  usually came from in-game settings, not from the PC. Per-game FPS stays in Matches.
- Matches drops the stutters-per-minute chart (the numbers above already show it); "What causes stutters" uses the
  full width.

## [1.2.6] - 2026-12-12

### Changed

- Simpler interface: one short line under each page title, shorter Game Mode switches, no folder paths in Cleanup,
  a shorter Help without the command line, and Monitor out of the sidebar (Overview's "Your PC right now" opens it).
- More contrast: card outlines, row borders and secondary text are easier to see.
- "Check my PC" is a fixed list of 8 checks that tick off in place, one line each with the numbers first; nothing
  jumps or reflows while it runs.

### Fixed

- The Windows permission prompt said "Python": ZDGE now asks for permission as ZDGE.exe.
- Network page: applying again said "Applied 0 settings"; it now says everything was already applied, waits longer
  for Windows, and no longer lists settings ZDGE already applied.
- "Check my PC" showed an internal error on the background apps check.
- The sidebar showed the version as "v1.2" instead of the full number.

## [1.2.5] - 2026-12-12

### Added

- Automatic updates: ZDGE checks GitHub for a newer release (at most every 6 hours, nothing about your PC is sent)
  and shows an "Update" card in the sidebar. One click downloads the installer, checks its SHA256 against the
  release's SHA256SUMS.txt (a mismatch is deleted and never run) and updates in place, then reopens ZDGE.
- `scripts/publish-release.ps1`: one command to build and publish a release that installed copies pick up.

### Changed

- Installing over an existing ZDGE is an update: the installer says "Update 1.2.4 → 1.2.5", installs in the same
  folder and keeps settings, stats and games. After installing or updating, ZDGE is back in the tray right away.
- A ZDGE installed for the whole PC is updated in place: the installer asks for administrator permission instead
  of creating a second copy for the user. An administrator installing over a per-user copy replaces it.

### Fixed

- The uninstaller removes the right "Installed apps" entry and Start menu shortcut whether or not it runs as
  administrator.
- The interface reported version 1.1.7; the version now comes from a single place.

## [1.2.4] - 2026-12-12

### Added

- A short card at the top of the game window when a game starts ("Carril"): it shows, step by step, what ZDGE
  actually finished (priority, freed RAM, background processes set aside, FPS measurement, paused updates) and closes
  itself. It follows the game: centered on a windowed game such as Minecraft, on the game's monitor in fullscreen,
  and on that monitor's desktop after a quick Alt+Tab. Click-through, never takes focus, drawn at the monitor's
  refresh rate with per-pixel transparency, below-normal priority (about 16 MB for a few seconds).
- Network page: "During your matches" shows which download services were paused in the last session.

### Changed

- ZDGE starts with Windows straight into the system tray (bottom right), without opening its window; the interface
  only loads when you open it.
- Installing without administrator rights (a work or school PC without the password) now works: ZDGE installs for
  the current user in %LOCALAPPDATA%\Programs\ZDGE, and the engine runs with the user's rights and skips only what
  needs administrator. Cancelling the password prompt in the app no longer leaves the engine off.
- Background processes are counted once per process, so the numbers match what was really set aside (e.g. "148
  background processes set aside" instead of 14), and history groups them by app.
- Apps page: apps whose registry entry has no icon now get it from their own executable, the MSI icon cache or their
  uninstaller, and the Windows generic icon otherwise, never an empty space.

### Fixed

- Uninstalling briefly opened a black console window running ping.
- Things that could leave ZDGE stuck:
  - A process that could not be restored after a match (protected, or owned by another user) kept the engine from
    starting until a reboot. It is now set aside after about a minute, retried in the background, and ZDGE keeps
    working.
  - Calls to Task Scheduler, `sc`, PowerShell and `reg` now have a time limit instead of waiting forever when
    Windows is busy (for example during Windows Update).
  - If a previous ZDGE window hangs, opening ZDGE now closes it and opens a working one.
  - The window notices a stopped local interface in about 30 s instead of 4 minutes, and restarts it on its own.

## [1.2.3] - 2026-12-09

### Fixed

- Installing after an uninstall failed with "os error 32" on C:\Program Files\ZDGE: the empty folder left behind was
  still held (Explorer, or the deferred cleanup). The installer now empties and reuses the folder instead of deleting
  it, and the deferred cleanup only removes it when it is empty, so a quick reinstall can no longer lose files.
- Installing or uninstalling no longer refuses while a game is open. A game detected in the background (or a
  leftover status file after a crash) could block uninstalling forever; ZDGE now restores apps and services first
  and goes ahead.

## [1.2.2] - 2026-12-09

### Changed

- Games with anti-cheat (Roblox, Valorant, Fortnite...) now get above-normal priority too: Windows sets it when the
  game starts (Image File Execution Options), so ZDGE still never opens the game's process. Takes effect from the
  next launch; removed on uninstall.
- Background apps that raise their own priority above normal also drop to below normal during the session.

## [1.2.1] - 2026-12-09

### Fixed

- A known game open in the background (Roblox stays open minimized) no longer starts Game Mode: only the game in the
  foreground does. Switching to another game for a few seconds moves Game Mode to it (Roblox -> Geometry Dash was
  never detected before).

### Added

- `zdge bench --timer`: sweeps the timer resolution and measures how late Sleep(1) wakes at each one; 0.500 ms is not
  always the most precise. A value is only recommended when it clearly beats the finest one. `--apply` makes Game Mode
  request it during each session (and sets GlobalTimerResolutionRequests on Windows 11 when run as admin).
- `zdge dpc` and an automatic 20-second ETW capture one minute into each session: DPC and ISR time per driver, with
  the longest one (LatencyMon-style), in the session report. Uses Windows' own logman and tracerpt.
- `zdge irq --tune-gpu`: picks the CPU for the GPU's interrupts with your own sessions as the benchmark (two
  sessions of the same game per option, after a restart), keeping the best 1 % low or leaving it as it was.

## [1.2.0] - 2026-12-09

### Changed

- ZDGE.exe is a native Rust + Slint window: it no longer needs WebView2. All eight screens are ported, with the tray
  icon, a single window and hide-on-close. With the window open it uses ~1-11 % of a core (was ~65 %), 0.1 % in the
  tray, and it stops drawing while a fullscreen game is in front.
- Light mode is the base on every PC (the "More thorough" switch, on by default): while you play, Game Mode also
  pauses third-party, diagnostics and telemetry services and updaters, hands background apps' RAM to the game and
  sets the power mode to best performance. Nothing is closed and everything is restored when the game closes, also
  after a crash. Drivers, audio, peripherals, VPNs, anti-cheat and game stores are never touched.

### Added

- Laptops with two graphics cards: games get Windows' "High performance" GPU preference unless you chose one.
  A laptop on battery gets a warning to plug in the charger.
- The Sticky/Filter/Toggle Keys shortcuts are off while you play (unless you use the feature), without saving it.
- "Check my PC" has a new "Your PC" step: RAM, cores, disk type, and warnings for Xbox Game Bar background
  recording, Windows Game Mode off or a missing page file.

## [1.1.7] - 2026-12-09

### Fixed

- With the window closed to the tray or minimized, the WebView kept drawing the UI's animations and used about
  0.6 of a CPU core all the time, games included. The page now sleeps (WebView2 `IsVisible=false` + `TrySuspend`)
  and wakes up as it was when the window is shown: 62 % → 0.5 % of a core in the tray, 65 % → 0 % minimized,
  287 → 221 MB.
- The UI server no longer relies on the page's heartbeat when started by `ZDGE.exe`: it exits when `ZDGE.exe` does,
  so a sleeping page does not shut it down.

## [1.1.6] - 2026-12-09

### Changed

- Cleanup is 2–6× faster at deleting and 2–10× faster at scanning (measured on 60,000 files): each worker lists and
  empties a whole folder, and file age and size come from the directory listing instead of opening every file. At most
  a few thousand files are queued at once, so cleaning Windows Update (400,000+ files) no longer takes hundreds of MB.
- The Windows prompt during cleanup says "Python": the progress text now explains that it is the ZDGE engine.

### Fixed

- With Windows folders selected, the progress bar filled to 100 % before the Windows prompt and stayed there while
  the elevated part was still deleting for minutes. The elevated process was told only 1 byte was left. The bar is now
  split between your files and the Windows part.
- On a medium-width window the home headline collapsed to one letter per line.

## [1.1.5] - 2026-12-09

### Fixed

- Uninstalling could stop with "os error 32" after every file was gone, leaving an empty `C:\Program Files\ZDGE` and
  ZDGE still listed in Installed apps. A ZDGE process outside `ZDGE.exe`'s tree (the elevated Game Mode engine) kept
  the folder open. The installer and uninstaller now close every process running from the install folder first.
- If only the empty folder is left and another program (such as an Explorer window) still holds it, the uninstall
  finishes anyway and the folder is removed as soon as it is released.
- The uninstaller's temporary copy always runs from `%TEMP%`, never from the folder it removes.

## [1.1.4] - 2026-12-09

### Fixed

- Cleaning "Installed Windows Update downloads" (and other folders under `C:\Windows` or `C:\ProgramData`) never
  progressed: the app runs without administrator rights, so every file failed with "access denied" while the bar sat at
  0 %. Those categories are now marked "asks Windows for permission" and cleaned after one Windows prompt, on the same
  progress bar. If the prompt is declined, they stay in the list with a note.
- The progress bar counts files that are in use too, so it never stalls.

## [1.1.3] - 2026-12-09

### Changed

- Cleanup starts deleting right away. "Clean" reuses the scan already on screen instead of scanning the whole disk
  again (the bar sat at 0 % for about a minute), deletes while it walks each folder on 8 threads, and shows a progress
  bar. Cleaned items leave the list without another scan.

### Fixed

- Switching tabs during a cleanup lost it: the scan, your selection, the progress and the result now stay when you
  come back. The Apps tab keeps its list and measured sizes too.
- Opening `uninstall.exe` from the ZDGE folder showed the installer. It now opens the uninstaller, as it already did
  from Settings > Apps > Installed apps.

## [1.1.2] - 2026-12-09

### Changed

- Animations always play, even with Windows "Animation effects" off: the motion is part of ZDGE's look.

### Fixed

- The installer no longer stutters when it opens. Its entrance animations used to animate a blur over a transparent
  window; they now move only opacity and position, and wait until the window is on screen and the font is loaded.

## [1.1.1] - 2026-12-09

### Fixed

- The installer, the app and the startup screen no longer freeze when Windows "Animation effects" is off (common on
  PCs tuned for gaming). Only big moves (page slides, trembling, speed streaks) are dropped; rings, the arc and the
  logo keep moving.
- The startup screen uses the new rotor and lane mark instead of plain text.

### Removed

- Old screenshots from the previous design (help, timeline, why-worse) that no page used.

## [1.1.0] - 2026-12-09

### Added

- Apps page: every installed app sorted by size, removed with its own uninstaller, then a careful search for what it
  left behind (folders go to the Recycle Bin, registry keys are backed up to a `.reg` file first). Apps still
  installed under the same name are never treated as leftovers.
- Cleanup finds browser and app caches (Chrome, Edge, Brave, Opera, Firefox, Discord, Spotify, Teams, Steam, Epic),
  Windows Update downloads, the Windows web cache, developer caches, old installers in Downloads (to the Recycle Bin,
  unchecked by default) and the Recycle Bin (unchecked by default). Shader caches and Prefetch stay on purpose:
  deleting them causes stutter in the next sessions.
- "Your progress" on the overview: each game against its first measured session (average FPS, 1% low, stutters).
- Closing the window with X keeps ZDGE in the system tray (Open / Quit); opening it again shows the same window.
- New logo: three slanted lanes, one per CPU core group, with the game's lane in lime crossing the parked work.

- New installer (`setup/`): a transparent, frameless window with motion, in English and Spanish. It installs to
  `C:\Program Files\ZDGE`, registers Game Mode right away, adds Start menu and optional desktop shortcuts, and appears
  in Installed apps with its own uninstaller that restores any active session first.
- Cleanup, History and Monitor pages in the navigation. Cleanup lets you pick categories and confirm before deleting.
- Icons for Microsoft Store and Xbox games (from their package logos), GOG games and games registered with Windows;
  a generic Windows icon instead of a blank tile.

### Changed

- The overview title fits its column at any width and puts the game's name on its own line.
- The rotor moves with intent: green surges and breathes while ZDGE works; red jerks and trembles on uninstall or when
  the engine is stopped. Reduced-motion settings turn it off.
- Ghost Tune's design (same author) is back, pushed toward a game booster: acid lime accent, angled panels, a turbine
  ring that shows what the engine is doing, frameless window with its own buttons. Built with Tailwind CSS v4.
- The overview shows the engine's real state (not active, off in Task Manager, starting, armed, boosting) with an
  "Activate Game Mode" button when it is not registered.
- User data and settings live in `%LOCALAPPDATA%\ZDGE`; `config.json` is created from `config.default.json`.
- Server texts (activity feed, PC check, history, cleanup) come in both languages.

### Fixed

- Cleanup no longer touches Prefetch or folders outside its targets, skips links, logs and files newer than 24 hours,
  and never deletes the target folders themselves.
- The release build includes every engine module (`cleanup`, `paths`).

### Security

- The engine that runs with administrator rights now runs from Program Files, so a standard user cannot change it.
- The local API rejects requests whose Host header is not 127.0.0.1/localhost (DNS rebinding), requires the token for
  the page itself, compares tokens in constant time and limits request size.
- PresentMon found outside the protected install folder is checked against Intel's signature before every use.

## [1.0.0] - 2026-12-09

Initial public release.

### Added

- Measure-first Game Mode: when a game starts, ZDGE moves third-party software to the
  efficiency cores with EcoQoS, low memory priority and low I/O priority, pauses a fixed
  list of Windows background services, and restores everything when the game closes.
- Frame capture with Intel's PresentMon, checked against a pinned SHA-256 and Intel's
  Authenticode signature before it runs.
- Match vs lobby statistics: phases read from the game's own log (Unreal Engine) or
  inferred from frame rate, so the averages count the match and not the menus.
- Reversible isolation: the previous state is written to `data/` before anything is
  changed, restored on game exit or on the next start, with `python zdge.py restore` for
  interrupted sessions.
- Bilingual UI and documentation (English and Spanish).
- Installer with a bundled Python runtime in the packaged release.

### Security

- The local engine listens on 127.0.0.1 with a random token.
- Game processes with an anti-cheat are never touched; game memory is never read or
  written.

[Unreleased]: https://github.com/zykmm/zdge/compare/v1.0.0...HEAD
[1.0.0]: https://github.com/zykmm/zdge/releases/tag/v1.0.0
