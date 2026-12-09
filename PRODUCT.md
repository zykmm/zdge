# ZDGE

ZDGE is a Windows 11 x64 desktop tool for PC players who want to understand frame-time consistency and reduce background interference while gaming. It measures using PresentMon, records local sessions, and restores session changes when the game exits. Results depend on the user's hardware and game.

The public app must use original source and assets, with English and Spanish UI, documentation and installation. It is GPL-3.0-only. The engine remains Python with a React frontend and a Tauri window. The installer bundles Python; users should not need developer tools.

Primary tasks: see whether Game Mode is running, inspect the latest session, compare sessions of the same game, configure isolation, and recover paused applications. Data stays on the PC; diagnostic exports can contain local paths. No guaranteed FPS gains or anti-cheat certification.

Publication requires a clean source tree without the recovered Ghost Tune interface or assets. The prior private Git history contains those files and must not be exposed as part of the new public source.
