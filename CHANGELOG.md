# Changelog

All notable changes to ZDGE are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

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
