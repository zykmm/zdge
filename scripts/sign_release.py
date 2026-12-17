"""Firma la lista de huellas de una release (dist/SHA256SUMS.txt -> dist/SHA256SUMS.txt.sig) con la clave privada de
ZDGE. El actualizador de la app no instala nada cuya lista no venga firmada con la clave pública que lleva dentro
(updater.PUBLIC_KEY): así, aunque alguien entrara en la cuenta de GitHub y cambiara el instalador y su huella, la app
no lo ejecutaría.

  python scripts/sign_release.py dist/SHA256SUMS.txt     firma (lo hace build-release.ps1)
  python scripts/sign_release.py --new-key               crea la clave (una vez) y enseña la pública

La clave privada vive FUERA del repositorio: ZDGE_SIGNING_KEY o %USERPROFILE%\\.zdge-release\\signing.key. Haz una
copia de seguridad (un USB, un gestor de contraseñas): sin ella, las apps instaladas no aceptarán ninguna versión
nueva firmada con otra clave. GPL-3.0-only."""
from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import zsign  # noqa: E402


def key_path() -> Path:
    return Path(os.environ.get("ZDGE_SIGNING_KEY") or Path.home() / ".zdge-release" / "signing.key")


def load_seed() -> bytes:
    p = key_path()
    try:
        seed = bytes.fromhex(p.read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        sys.exit(f"No encuentro la clave de firma en {p}. Créala una vez con: python scripts/sign_release.py --new-key")
    if len(seed) != 32:
        sys.exit(f"{p} no es una clave Ed25519 (32 bytes en hexadecimal).")
    return seed


def main() -> None:
    if sys.argv[1:] == ["--new-key"]:
        p = key_path()
        if p.exists():
            sys.exit(f"Ya hay una clave en {p}: no se sobrescribe (las apps instaladas confían en ella).")
        p.parent.mkdir(parents=True, exist_ok=True)
        seed = secrets.token_bytes(32)
        p.write_text(seed.hex(), encoding="ascii")
        print(f"Clave privada: {p}  (haz una copia de seguridad y no la subas a ningún sitio)")
        print(f"Clave pública (va en updater.PUBLIC_KEY): {zsign.public_key(seed).hex()}")
        return
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sums = Path(sys.argv[1])
    seed = load_seed()
    data = sums.read_bytes()
    sig = zsign.sign(seed, data)
    if not zsign.verify(zsign.public_key(seed), data, sig):
        sys.exit("La firma recién hecha no se verifica: no se publica nada.")
    out = sums.with_name(sums.name + ".sig")
    out.write_text(sig.hex() + "\n", encoding="ascii")
    print(f"Firmado: {out} (clave pública {zsign.public_key(seed).hex()})")


if __name__ == "__main__":
    main()
