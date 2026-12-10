# ZDGE

ZDGE is a Windows 11 x64 desktop tool for PC players who want to understand frame-time consistency and reduce background interference while gaming. It measures using PresentMon, records local sessions, and restores session changes when the game exits. Results depend on the user's hardware and game.

The public app must use original source and assets, with English and Spanish UI, documentation and installation. It is GPL-3.0-only. The engine remains Python; `ZDGE.exe` is a native Rust window (Slint) with no WebView2, and the React frontend remains for the browser. The installer (`setup/`, a transparent Tauri window) bundles Python, installs to Program Files, keeps user data in `%LOCALAPPDATA%\ZDGE`, registers Game Mode and removes everything on uninstall; users should not need developer tools.

Primary tasks: see whether Game Mode is running, inspect the latest session, compare sessions of the same game, configure isolation, and recover paused applications. Data stays on the PC; diagnostic exports can contain local paths. No guaranteed FPS gains or anti-cheat certification.

The visual design comes from Ghost Tune, an earlier app by the same author, and is published in ZDGE under GPL-3.0-only. ZDGE pushes it toward a game-booster feel (one acid lime accent, angled cuts, motion that means work is happening) without promising FPS gains. Third-party game artwork is never bundled: game icons are read at runtime from the games installed on the user's PC.
