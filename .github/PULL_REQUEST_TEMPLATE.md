## What changed

<!-- One or two sentences. -->

## Checklist

- [ ] Every system change is reversible: the previous state is saved before the change and restored after, nothing left behind.
- [ ] No game-memory access, and no changes to the game process when an anti-cheat is present.
- [ ] Tests pass: `python -m unittest test_zdge test_release test_hardening`.
- [ ] If the UI changed: strings added in English and Spanish (and the other languages the UI ships), and `cd ui; npm ci; npm run build` succeeds.
- [ ] Docs updated (`README.md`, `README.es.md`, `CHANGELOG.md`) where behaviour changed.
