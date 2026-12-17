<p align="center">
  <img src="docs/media/banner.png" alt="ZDGE: Measure first. Then optimize. A real Valorant session: lobby spikes to 996 FPS, the match runs at a median of 287 FPS." width="100%" />
</p>

<p align="center">
  <a href="https://github.com/zykmm/zdge/releases/latest"><b>Download for Windows</b></a>&nbsp;&nbsp;&nbsp;
  <a href="#install"><b>Install</b></a>&nbsp;&nbsp;&nbsp;
  <a href="#how-it-works"><b>How it works</b></a>&nbsp;&nbsp;&nbsp;
  <a href="#measured-not-promised"><b>Results</b></a>&nbsp;&nbsp;&nbsp;
  <a href="README.es.md"><b>Español</b></a>
</p>

<p align="center">
  <a href="https://github.com/zykmm/zdge/releases/latest"><img alt="Download ZDGE 1.3.2 for Windows 11" src="https://img.shields.io/badge/download-ZDGE%201.3.2-000?style=flat-square&labelColor=000" /></a>
  <img alt="Windows 11" src="https://img.shields.io/badge/Windows-11-000?style=flat-square&labelColor=000" />
  <img alt="GPL-3.0-only" src="https://img.shields.io/badge/license-GPL--3.0--only-000?style=flat-square&labelColor=000" />
  <img alt="Every change is reversible" src="https://img.shields.io/badge/changes-reversible-000?style=flat-square&labelColor=000" />
</p>

<br />

Your PC was fast the week you built it. Three months later the same game runs slower, and nobody can tell you why.
Most optimizers answer with a list of registry tweaks applied blind. Windows 11 quietly undoes half of them, and the
other half were never measured.

**ZDGE measures first.** It records every frame you play with Intel's PresentMon, works out what is taking CPU time
from your game, isolates it while you play, and puts everything back the moment you close the game.

<p align="center">
  <img src="docs/media/home.png" alt="ZDGE overview: the rotor and the new lane mark, Game Mode armed, the last session as a readout and your progress per game" width="100%" />
</p>

## What happens when you open a game

The engine runs quietly at sign-in, with no window. The app itself closes to the system tray, so it is one click away
and never in the way. When a game starts, ZDGE notices within a few seconds and:

- **Gives the game the fast cores.** Every other third-party app moves to the efficiency cores with
  [EcoQoS](https://devblogs.microsoft.com/performance-diagnostics/introducing-ecoqos/), low memory priority and low I/O
  priority, so their pages are reclaimed before the game's.
- **Pauses Windows background work.** Search indexing, Windows Update, delivery optimization and telemetry are stopped
  for the session, without changing their startup type. Windows has nothing to "repair", so nothing drifts.
- **Watches for anything that wakes up.** Windows restarts Update mid-match. ZDGE checks every 30 seconds and pauses
  it again, and it moves Windows maintenance processes to the background cores too.
- **Restores everything** when you close the game: affinities, priorities, services. Everything it changes is written
  to a state file first, so if ZDGE is killed mid-session, its next start puts it all back.

It never touches the game process when an anti-cheat is present, and **never reads or writes game memory** (no
injection, no hooks, no driver). It never stops networking, audio, Bluetooth, controllers, Defender or anti-cheat
services. That list is hard-coded and wins over any setting, and `config.json` can't add services to it: the engine
runs as administrator and that file is writable by any of your programs.

### What ZDGE no longer does

An audit in December 2026 removed every tweak that changed Windows for good without a measured gain, or with a known
cost. If an older version applied one, the engine undoes it once at its next start (from its own journals only) and
the app asks for a restart when needed:

- emptying the standby list and app working sets ("Free up RAM"): Windows refills it at once, and the data then has
  to be read from disk again;
- pausing SysMain; light mode now pauses only a short allowlist of other apps' updaters, and it is on by default only
  on modest PCs;
- the game's priority at launch (IFEO `PerfOptions`): it stayed outside the match and leaked into compare mode;
- `GlobalTimerResolutionRequests`, which let any app impose 1 ms on the whole system;
- pinning USB, network and audio interrupts to one CPU, and the GPU interrupt "tuning" (two matches and 3 % is noise);
- `PnPCapabilities` on laptops (the network card has to be able to sleep on Modern Standby);
- whole-PC overlay changes: turning MPO back on (it brings back the flicker its owner turned it off for) and the global
  fullscreen setting. Per-game fixes stay;
- cleaning crash dumps (`Minidump`, `LiveKernelReports`: the only evidence of a BSOD, TDR or WHEA error), Windows
  Update downloads and Service Worker storage;
- freezing crash reporters and any process that has a visible window.

The compare mode's "off" matches apply nothing persistent and run no DPC trace.

## Stats that only count the match

Menus are cheap to draw. In the session on the banner, Valorant's menus hit **996 FPS** while the match ran at a
median of **287**. Average the whole session and you get **411 FPS**, a number you never saw while playing.
Averaged over the match alone, it's **306**.

ZDGE reads the game's own log to know when you are in a match, in the lobby, loading or alt-tabbed. Fortnite, Valorant
and other Unreal Engine games write that down to the millisecond. For other games it infers the phases from the frame
rate. Only match time goes into your stats, and the rest stays visible in grey.

<p align="center">
  <img src="docs/media/stats-view.png" alt="ZDGE sessions: fluency score, match-only FPS, stutters per minute and per-session charts" width="100%" />
</p>


When a session comes out worse than your usual, ZDGE says what changed: a frame cap you forgot, a new background
service that used 68 % of a core, a game update, a driver update.

**Your progress** on the overview puts each game next to its first measured session: average FPS, 1 % low and
stutters per minute, with the change in each. Drops show up as plainly as gains.

## Every game, without a list

ZDGE finds what you have installed from Steam, Epic, Riot, Xbox, GOG and Minecraft launchers, and from the list
Windows itself keeps for Game Bar. Anything else you run fullscreen that renders in 3D on the GPU counts as a game
too, and ZDGE remembers it from then on. Browsers, video players and wallpaper engines don't count.

<p align="center">
  <img src="docs/media/games.png" alt="Game Mode settings: what ZDGE isolates while you play, app pause list and when it turns on" width="100%" />
</p>

## Clean up, then uninstall with care

**Cleanup** looks for what Windows and your apps rebuild on their own: temp files, app crash dumps, browser and app
caches (Chrome, Edge, Brave, Opera, Firefox, Discord, Spotify, Teams, Steam, Epic) and developer caches. Only files
older than 24 hours. System crash dumps and Windows Update downloads are left alone: the first are the only evidence
of a blue screen, and Windows Update has its own supported cleanup. Shader caches and Prefetch stay on purpose:
deleting them makes your next sessions stutter while everything recompiles. Old installers in Downloads and the
Recycle Bin are listed too, unchecked, and the installers go to the Recycle Bin rather than being deleted.

<p align="center">
  <img src="docs/media/cleanup.png" alt="ZDGE cleanup: categories sorted by size, the Recycle Bin unchecked and marked permanent, Windows Update downloads, temp files, browser and app caches" width="100%" />
</p>

**Apps** lists everything installed, heaviest first, with each app's own icon. Uninstall runs the app's own
uninstaller, then ZDGE looks for what it left behind: folders and registry keys named exactly like the app, or
`publisherpp`. Nothing goes without your pick. Folders go to the Recycle Bin, and registry keys are exported to a
`.reg` file before they are removed. If another app with the same name is still installed, such as a second Python
version, its folders are never treated as leftovers.

<p align="center">
  <img src="docs/media/apps.png" alt="ZDGE apps: installed apps sorted by size with a size bar, publisher and version, and an Uninstall button; WebView2 is flagged because ZDGE needs it" width="100%" />
</p>

## Measured, not promised

These come from a single PC (Core i5-12600KF, RTX 5060, one DDR5 module, 240 Hz monitor). They are not a promise
for yours. ZDGE exists so you can measure your own.

| What | Result |
|---|---|
| OS noise on the performance cores, everything open | 2.3 to 2.8 % of CPU time stolen, with gaps up to **34 ms** (10 frames at 300 FPS) |
| Same, with the 8 noisiest apps frozen | **0.15 %**, about 15 times less |
| Session average with menus vs. match only (Valorant) | 411 FPS vs. **306 FPS** |
| Frame captures on disk, 15 sessions | 2,032 MB of CSV vs. **246 MB**, every value kept, read 3 times faster |
| Services Windows re-enabled a month after "debloat" scripts disabled them | DoSvc, SysMain, WSearch: **all three** |

## How it works

Three techniques do the measuring:

1. **osnoise for Windows.** Linux has an [osnoise tracer](https://docs.kernel.org/trace/osnoise-tracer.html) that
   measures how much time the OS steals from a thread. Windows has nothing like it. `zdge noise` runs a loop on every
   CPU that reads the QPC every ~140 ns, and any gap over 5 µs is stolen time. Running it again at high priority
   separates kernel and driver noise from process noise, without kernel tracing.
2. **Bisecting your apps.** `zdge blame` is `git bisect` over the programs you have open. It freezes half of them,
   measures, and follows the half that reduces noise, finding the culprit in O(log n) steps. It re-measures the
   baseline at every level, detects apps that only matter in pairs, and says so when your apps are not the cause.
3. **Performance with provenance.** Every session is stored with its frame times, CPU throttling and a fingerprint
   of the system: game build, driver, Windows build, auto-start services, boot drivers, Run keys and timer
   resolution. When FPS drop, `zdge history` names what changed between the last good session and the bad one.
   A/B comparisons use a block bootstrap, because frame times are autocorrelated and a plain bootstrap "finds"
   improvements in noise.

It also computes a **stable frame cap** for each game. It replays your real frames under every possible cap and picks
the highest one your PC holds for 99 % of frames, below your monitor's VRR ceiling.

<details>
<summary><b>Architecture</b></summary>

<br />

| Module | Role |
|---|---|
| `gamemode.py` | The engine: detects games, isolates everything else on 4 axes (cores, EcoQoS, memory priority, I/O), pauses services, captures frames, restores |
| `games.py` | Game inventory (Steam, Epic, Riot, Xbox, GOG, Windows GameConfigStore, Minecraft) and the learned-games library |
| `matchlog.py` | Match, lobby and loading phases from the game's own log (Unreal Engine), or estimated from frame rate |
| `native.py` | ctypes, no dependencies: CPU sets and P/E topology, EcoQoS, memory priority, timer resolution, PDH counters, per-process GPU usage |
| `bench.py` | Frame-time metrics (1 % and 0.1 % lows, stutter), A/B with block bootstrap, session history, regression attribution |
| `frames.py` | Lossless columnar compression for captures (`.zcsv`: scaled integers, zigzag deltas, byte planes, zstd) |
| `noise.py` | The osnoise probe, core calibration and app bisection |
| `doctor.py` | Checks optimizers don't: RAM channels, XMP, VBS/HVCI, kernel anti-cheat, global timer, shader cache, frame caps |
| `audit.py` | Snapshots of services, drivers, Run keys and scheduled tasks, and the diff since the last snapshot |
| `cleanup.py` | Regenerable files only, older than 24 hours; never shader caches, Prefetch, Program Files or ZDGE's data |
| `apps.py` | Installed apps by size, the app's own uninstaller, and leftovers to the Recycle Bin or a `.reg` backup |
| `ui_server.py`, `native/`, `ui/` | Local API on 127.0.0.1 with a random token; `ZDGE.exe`, a native Rust window (Slint, no WebView2); the React interface for the browser |

</details>

## Install

**Easiest:** download [`ZDGE-1.3.2-setup.exe`](https://github.com/zykmm/zdge/releases/latest) from the
[latest release](https://github.com/zykmm/zdge/releases/latest) and run it. Accept the one Windows prompt: the
installer puts ZDGE in `C:\Program Files\ZDGE`, where only an administrator can change the code the engine runs,
registers Game Mode and leaves it on. Your sessions and settings live in `%LOCALAPPDATA%\ZDGE`. Python is bundled,
so you do not need Git, Node or Rust. To remove it: Settings > Apps > Installed apps > ZDGE > Uninstall; any active
session is restored first. A portable `ZDGE-1.3.2-windows-x64.zip` and `SHA256SUMS.txt` are on the same page.
The in-app updater only installs a release whose `SHA256SUMS.txt` is signed with ZDGE's key
(`SHA256SUMS.txt.sig`, Ed25519; the public key is built into the app), so a hijacked GitHub account alone can't
push an installer to you.

<p align="center">
  <img src="docs/installer/01-bienvenida.png" alt="The ZDGE installer: a frameless, see-through window with a spinning rotor, the ZDGE Game Booster title and a lime Install button" width="70%" />
</p>

<p align="center">
  <img src="docs/installer/02-instalando.png" alt="Installing: the percentage, step counter and progress bar while the rotor spins" width="32%" />
  <img src="docs/installer/03-listo.png" alt="Done: Game Mode on, starts with Windows, no extra windows" width="32%" />
  <img src="docs/installer/04-desinstalar.png" alt="Uninstalling: the same window in red" width="32%" />
</p>

From source you need Windows 11 and [Python 3.14 or later](https://www.python.org/downloads/):

```powershell
git clone https://github.com/zykmm/zdge.git
cd zdge
.\ZDGE-instalar.bat
```

That installs the pinned `psutil` and `Pillow` from `requirements.txt`, registers ZDGE to start at sign-in with no
window, and starts it. From a folder you own the engine runs **without** administrator rights (no paused services,
no DPC trace): any of your programs could edit that code, and it would then run as administrator at every sign-in.
For everything, use the installer. PresentMon downloads on first use, and ZDGE verifies its SHA-256 and Intel's Authenticode signature before
running it. To turn Game Mode off or on, use the switch in the app or right-click the tray icon; Task Manager > Startup apps
only decides whether ZDGE starts with Windows. To remove it, run `python zdge.py uninstall`.

To build the desktop window yourself, you also need Rust:

```powershell
cargo build --release --manifest-path native/Cargo.toml   # copy native\target\release\zdge-native.exe to ZDGE.exe
```

`scripts\build-release.ps1` builds everything and packs it into the installer in `setup\` (Tauri, transparent
window). Run the built `zdge-setup.exe --demo` to see the installer without touching the system.

### Command line

```powershell
python zdge.py clean --apply      # free temp files and dumps Windows can recreate
python zdge.py doctor             # start here: what is limiting this PC
python zdge.py noise              # stolen CPU time per core: total, kernel, processes
python zdge.py blame              # which open app causes the noise
python zdge.py history            # every session, and what changed when FPS dropped
python zdge.py pacing             # stable frame cap per game
python zdge.py bench a.csv b.csv  # A/B test with 95 % confidence intervals
python zdge.py bench --timer      # timer resolution at which Sleep(1) wakes most precisely (--apply: per match only)
python zdge.py dpc                # which driver steals the most CPU with DPCs and ISRs (ETW, admin)
python zdge.py irq                # list device interrupts (--undo reverts what an older version pinned)
python -m unittest test_zdge test_release test_hardening  # tests, no admin needed
```

To test a tweak, play the same route twice before and twice after, then run `bench`. If the confidence interval
crosses zero, the tweak does nothing you can prove: revert it.

## Design rules

- **Pause, don't disable.** Windows 11 re-enables what you disable. Services are stopped for the session and started
  again after it, never reconfigured.
- **Third-party processes only.** No process under `C:\Windows` is moved to other cores, lowered or frozen: shifting
  audiodg, dwm or csrss causes audio dropouts and stutter. The exception is a fixed list of Windows *services*
  (search indexer, Windows Update, telemetry, diagnostics and similar, listed in `gamemode.py`), which are stopped
  for the match and started again after it. Network, audio, security and anti-cheat services are never stopped.
- **Wait for the anti-cheat.** No app is frozen and no service is stopped until 45 seconds after the game starts. Until then background apps are only moved to the efficiency cores.
- **Back off when Windows insists.** If Windows restarts a service three times in one session, ZDGE leaves it alone.
- **Never guess a number.** Caps, cores and culprits come from measurements on your PC, with the data shown.

## Roadmap

- Counter-Strike 2 and Dota 2 match state through Valve's Game State Integration

## Contributing

Bug reports with a session report attached are the most useful thing you can send: see
[CONTRIBUTING.md](CONTRIBUTING.md). If ZDGE doesn't recognise one of your games, open a
[game not detected](../../issues/new?template=game-not-detected.yml) issue with the game's `.exe` path.

## Credits

[PresentMon](https://github.com/GameTechDev/PresentMon) by Intel captures the frames.
[valleyofdoom/PC-Tuning](https://github.com/valleyofdoom/PC-Tuning) set the standard for evidence over folklore.
Icons from [Lucide](https://lucide.dev). The full research log, with every hypothesis and its verdict, is in
[docs/research-log.es.md](docs/research-log.es.md) (Spanish).
