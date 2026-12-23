"""The Ed25519 key pair behind FinGuard's tokens.

    uv run python -m common.keys --out var/keys

writes `finguard_signing_key.pem` (private: only the FinGuard process may read it) and
`finguard_public_key.pem` (given to the bank server and the API, which only verify).
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from common.config import ConfigError

SIGNING_KEY_FILE = "finguard_signing_key.pem"
PUBLIC_KEY_FILE = "finguard_public_key.pem"
_HINT = "generate a key pair with `uv run python -m common.keys --out var/keys`"


def load_signing_key(path: Path) -> Ed25519PrivateKey:
    try:
        key = serialization.load_pem_private_key(path.read_bytes(), password=None)
    except (OSError, ValueError, TypeError, UnsupportedAlgorithm) as exc:
        raise ConfigError(f"cannot read the FinGuard signing key at {path}: {_HINT}") from exc
    if not isinstance(key, Ed25519PrivateKey):
        raise ConfigError(f"{path} is not an Ed25519 private key: {_HINT}")
    return key


def load_public_key(path: Path) -> Ed25519PublicKey:
    try:
        key = serialization.load_pem_public_key(path.read_bytes())
    except (OSError, ValueError, UnsupportedAlgorithm) as exc:
        raise ConfigError(f"cannot read the FinGuard public key at {path}: {_HINT}") from exc
    if not isinstance(key, Ed25519PublicKey):
        raise ConfigError(f"{path} is not an Ed25519 public key: {_HINT}")
    return key


def write_key_pair(directory: Path, signing_key_mode: int = 0o600) -> tuple[Path, Path]:
    """Create a new pair. Refuses to replace an existing signing key."""
    directory.mkdir(parents=True, exist_ok=True)
    directory.chmod(0o700)  # also when it existed: the key file itself may be mode 444
    private_path, public_path = directory / SIGNING_KEY_FILE, directory / PUBLIC_KEY_FILE
    key = Ed25519PrivateKey.generate()
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    fd = os.open(private_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, signing_key_mode)
    with os.fdopen(fd, "wb") as fh:
        fh.write(pem)
    private_path.chmod(signing_key_mode)  # regardless of the umask
    public_path.write_bytes(
        key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
    )
    public_path.chmod(0o644)
    return private_path, public_path


def main() -> int:
    p = argparse.ArgumentParser(prog="python -m common.keys")
    p.add_argument("--out", type=Path, default=Path("var/keys"))
    p.add_argument("--if-missing", action="store_true", help="keep an existing pair")
    p.add_argument(
        "--mode", type=lambda v: int(v, 8), default=0o600, help="signing key file mode (octal)"
    )
    args = p.parse_args()
    try:
        private_path, public_path = write_key_pair(args.out, args.mode)
    except FileExistsError:
        if args.if_missing:
            return 0
        sys.stderr.write(f"{args.out / SIGNING_KEY_FILE} already exists; not replacing it\n")
        return 1
    sys.stdout.write(f"signing key: {private_path}\npublic key:  {public_path}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
