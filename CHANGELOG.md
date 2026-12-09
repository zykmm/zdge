# Changelog

All notable changes to ZDGE are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- New installer (`setup/`): a transparent, frameless window with motion, in English and Spanish. It installs to
  `C:\Program Files\ZDGE`, registers Game Mode right away, adds Start menu and optional desktop shortcuts, and appears
  in Installed apps with its own uninstaller that restores any active session first.
- Cleanup, History and Monitor pages in the navigation. Cleanup lets you pick categories and confirm before deleting.
- Icons for Microsoft Store and Xbox games (from their package logos), GOG games and games registered with Windows;
  a generic Windows icon instead of a blank tile.

### Changed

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

## [1.0.0] - Unreleased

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
