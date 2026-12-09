# ZDGE design

The design language is Ghost Tune's, by the same author, published here under GPL-3.0-only: a monochrome, near-black
interface with frosted glass panels, raised white controls and wide Archivo display type. ZDGE sharpens it into a
game booster: a single acid lime accent, angled cuts, telemetry grids and motion that only plays when the engine is
working. It never implies a promised FPS gain.

Tokens (`ui/src/styles.css`, Tailwind v4 `@theme`): ink #000; paper #fff; ash #a3a3a3 (secondary text); graphite
#5c5c5c (tertiary); rule #2a2a2a; smoke #e5e5e5; volt #d4ff3d (active state and the main action, used sparingly);
heat #ff4d2e (destructive and uninstall). Type: Archivo Variable; `.display-x` uses width 125, weight 900, uppercase and
a -10 degree slant for page titles and big numbers. Data uses tabular numerals.

Components: Ghost Tune's layer lives in `ui/src/ghost.css` (surface, tile, btn, switch, nav-item, glass, popover).
`ui/src/boost.css` adds the booster layer: `panel` and `panel-live` (lime edge light while a game runs), `cut`
(chamfered corners), `btn-boost` (slanted lime button with a light sweep), `tag` chips, the `turbine` ring (fast while
boosting, slow when armed, still when off), `speed` streaks, and `gauge` bars.

Navigation: Overview, Sessions, Game Mode, Monitor, Cleanup, History, Help, plus the Game Mode status card. The window
is frameless; the header is the drag area and holds the language selector and window buttons. Unknown values show an
en dash, never an invented zero. Loading, connection loss, no sessions and empty states are explicit. Focus rings stay
visible, and reduced motion turns off every animation. No external fonts or artwork are loaded at runtime; game icons
come from the games installed on the PC.

The installer (`setup/ui/index.html`) uses the same tokens in a transparent, frameless window: a chamfered glass card
with a rotor that spins faster while installing and turns red for uninstall.
