"""Package 3: the dev C2PA signing credential (CA-signed EC P-256 leaf) in ~/.brand-studio/keys. Host-side only."""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import hashlib
import logging
import os
import stat
import sys
from dataclasses import dataclass
from pathlib import Path

from cryptography import x509
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from studio import policy
from studio.constants import (
    CERT_DAYS,
    CHAIN_FILE,
    KEY_FILE,
    KEY_FILE_MODE,
    KEYS_DIR_MODE,
    KEYS_DIR_PARTS,
    PROJECT_ROOT,
)

log = logging.getLogger(__name__)
FIX = "run `studio passport-keys` as the owner"


class KeysRefused(ValueError):
    """Owner-facing reason; never holds key bytes."""


@dataclass(frozen=True)
class SigningKeys:
    key_pem: bytes
    chain_pem: bytes
    fingerprint: str  # "sha256:<hex of leaf DER>"

    def __repr__(self) -> str:  # never show key bytes in tracebacks or logs
        return f"SigningKeys(fingerprint={self.fingerprint!r})"


def keys_dir() -> Path:
    d = Path.home().joinpath(*KEYS_DIR_PARTS)
    if d.resolve().is_relative_to(PROJECT_ROOT):
        raise KeysRefused(f"keys dir {d} is inside the project; keys never live in the repo")
    return d


def _name(cn: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn), x509.NameAttribute(NameOID.ORGANIZATION_NAME, "brand-studio")])


def _cert(subject: x509.Name, issuer: x509.Name, pub: ec.EllipticCurvePublicKey, signer: ec.EllipticCurvePrivateKey,
          issuer_pub: ec.EllipticCurvePublicKey, ca: bool) -> x509.Certificate:
    now = dt.datetime.now(dt.UTC)
    usage = dict.fromkeys(("content_commitment", "key_encipherment", "data_encipherment", "key_agreement",
                           "encipher_only", "decipher_only"), False)
    b = (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer).public_key(pub)
         .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(minutes=5))
         .not_valid_after(now + dt.timedelta(days=CERT_DAYS))
         .add_extension(x509.BasicConstraints(ca=ca, path_length=0 if ca else None), critical=True)
         .add_extension(x509.KeyUsage(digital_signature=not ca, key_cert_sign=ca, crl_sign=ca, **usage), critical=True)
         .add_extension(x509.SubjectKeyIdentifier.from_public_key(pub), critical=False)
         .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer_pub), critical=False))
    if not ca:
        b = b.add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.EMAIL_PROTECTION]), critical=False)
    return b.sign(signer, hashes.SHA256())


def _write_new(dfd: int, name: str, data: bytes) -> None:
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, KEY_FILE_MODE, dir_fd=dfd)
    with os.fdopen(fd, "wb") as f:
        os.fchmod(f.fileno(), KEY_FILE_MODE)  # umask-proof, on the file we opened
        f.write(data)


def create(force: bool = False) -> Path:
    """Write a fresh key + chain (leaf then CA); the CA key is discarded after signing the leaf."""
    d = keys_dir()
    paths = (d / KEY_FILE, d / CHAIN_FILE)
    if any(p.exists() or p.is_symlink() for p in paths) and not force:
        raise KeysRefused(f"keys already exist in {d}; pass --force to replace them")
    if d.is_symlink():
        raise KeysRefused(f"keys dir {d} is a symlink; remove it and {FIX}")
    d.mkdir(parents=True, exist_ok=True)
    ca_key, leaf_key = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    ca_name, leaf_name = _name("brand-studio dev CA"), _name("brand-studio dev signer")
    ca = _cert(ca_name, ca_name, ca_key.public_key(), ca_key, ca_key.public_key(), ca=True)
    leaf = _cert(leaf_name, ca_name, leaf_key.public_key(), ca_key, ca_key.public_key(), ca=False)
    key_pem = leaf_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                     serialization.NoEncryption())
    chain_pem = leaf.public_bytes(serialization.Encoding.PEM) + ca.public_bytes(serialization.Encoding.PEM)
    dfd = os.open(d, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fchmod(dfd, KEYS_DIR_MODE)
        for name, data in ((KEY_FILE, key_pem), (CHAIN_FILE, chain_pem)):
            with contextlib.suppress(FileNotFoundError):
                os.unlink(name, dir_fd=dfd)
            _write_new(dfd, name, data)
    finally:
        os.close(dfd)
    log.info("passport keys written to %s (%s)", d, _fingerprint(leaf))
    return d


def _fingerprint(leaf: x509.Certificate) -> str:
    return "sha256:" + hashlib.sha256(leaf.public_bytes(serialization.Encoding.DER)).hexdigest()


def _open_private(path: Path, what: str, flags: int = os.O_RDONLY, dir_fd: int | None = None,
                  shown: Path | None = None) -> int:
    """Open without following a symlink, then check mode and owner on the open fd (no check-then-read race)."""
    path, opened = shown or path, path
    try:
        fd = os.open(opened, flags | os.O_NOFOLLOW, dir_fd=dir_fd)
    except FileNotFoundError:
        raise KeysRefused(f"{what} {path} is missing; {FIX}") from None
    except OSError:  # ELOOP: a symlink; ENOTDIR: a symlinked dir opened with O_DIRECTORY
        raise KeysRefused(f"{what} {path} is a symlink or not readable; {FIX}") from None
    try:
        _check_private(os.fstat(fd), path, what)
    except KeysRefused:
        os.close(fd)
        raise
    return fd


def _read_private(dfd: int, d: Path, name: str, what: str) -> bytes:
    fd = _open_private(Path(name), what, dir_fd=dfd, shown=d / name)
    with os.fdopen(fd, "rb") as f:
        return f.read()


def _check_private(st: os.stat_result, path: Path, what: str) -> None:
    if stat.S_IMODE(st.st_mode) & 0o077:
        raise KeysRefused(f"{what} {path} is readable by others (mode {stat.S_IMODE(st.st_mode):o}); {FIX} --force")
    if st.st_uid != os.getuid():
        raise KeysRefused(f"{what} {path} is not owned by this user; {FIX}")


def _parse(key_pem: bytes, chain_pem: bytes) -> x509.Certificate:
    try:
        key = serialization.load_pem_private_key(key_pem, password=None)
        leaf = x509.load_pem_x509_certificates(chain_pem)[0]
    except (ValueError, TypeError, UnsupportedAlgorithm, IndexError):  # TypeError: an encrypted key
        raise KeysRefused(f"keys cannot be parsed; {FIX} --force") from None
    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
        raise KeysRefused(f"signer key is not an EC P-256 key; {FIX} --force")
    pub = serialization.PublicFormat.SubjectPublicKeyInfo
    if key.public_key().public_bytes(serialization.Encoding.DER, pub) != leaf.public_key().public_bytes(
            serialization.Encoding.DER, pub):
        raise KeysRefused(f"signer key does not match the leaf certificate; {FIX} --force")
    if leaf.not_valid_after_utc <= dt.datetime.now(dt.UTC):
        raise KeysRefused(f"signing certificate expired {leaf.not_valid_after_utc:%Y-%m-%d}; {FIX} --force")
    return leaf


def load() -> SigningKeys:
    """Host-only reader: refuses with a role set, loose modes, symlinks, foreign owner, expiry or a key mismatch."""
    role = policy.current_role()
    if role is not None:
        raise KeysRefused(f"signing keys are owner-only (STUDIO_ROLE={role}); hand it to the owner")
    d = keys_dir()
    dfd = _open_private(d, "keys dir", os.O_RDONLY | os.O_DIRECTORY)
    try:
        key_pem = _read_private(dfd, d, KEY_FILE, "key file")
        chain_pem = _read_private(dfd, d, CHAIN_FILE, "chain file")
    finally:
        os.close(dfd)
    return SigningKeys(key_pem, chain_pem, _fingerprint(_parse(key_pem, chain_pem)))


def main(argv: list[str]) -> int:
    """CLI: passport-keys [--force]; prints the dir and fingerprint, never key material."""
    p = argparse.ArgumentParser(prog="studio passport-keys", description=main.__doc__)
    p.add_argument("--force", action="store_true", help="replace existing keys")
    a = p.parse_args(argv)
    try:
        d = create(force=a.force)
        sys.stdout.write(f"{d}\n{load().fingerprint}\n")
    except KeysRefused as e:
        sys.stderr.write(f"studio: {e}\n")
        return 2
    return 0
