"""Package 3 keys: dev C2PA signing credential under ~/.brand-studio/keys, host-only, never in the repo or sandbox."""
import json
import os
import stat
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID

from studio import passport_keys
from studio.constants import CHAIN_FILE, KEY_FILE, PROJECT_ROOT, STEPS_REL
from studio.passport_keys import KeysRefused
from studio.sandbox import run_script

FIX = "studio passport-keys"


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.delenv("STUDIO_ROLE", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return tmp_path / "home"


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.lstat().st_mode)


def test_create_writes_0700_dir_and_0600_files(home):
    d = passport_keys.create()
    assert d == home / ".brand-studio" / "keys"
    assert _mode(d) == 0o700
    assert _mode(d / KEY_FILE) == 0o600 and _mode(d / CHAIN_FILE) == 0o600
    certs = x509.load_pem_x509_certificates((d / CHAIN_FILE).read_bytes())
    assert len(certs) == 2
    eku = certs[0].extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    assert list(eku) == [ExtendedKeyUsageOID.EMAIL_PROTECTION]
    assert certs[0].issuer == certs[1].subject != certs[0].subject
    keys = passport_keys.load()
    assert keys.fingerprint.startswith("sha256:") and len(keys.fingerprint) == 7 + 64
    before = (d / KEY_FILE).read_bytes()
    with pytest.raises(KeysRefused, match="--force"):
        passport_keys.create()
    assert (d / KEY_FILE).read_bytes() == before
    passport_keys.create(force=True)
    assert (d / KEY_FILE).read_bytes() != before
    assert passport_keys.load().fingerprint != keys.fingerprint


def test_main_prints_dir_and_fingerprint_not_key(home, capsys):
    assert passport_keys.main([]) == 0
    out = capsys.readouterr().out
    keys = passport_keys.load()
    assert keys.fingerprint in out and str(passport_keys.keys_dir()) in out
    assert b"PRIVATE" not in out.encode() and keys.key_pem.decode() not in out
    assert passport_keys.main([]) == 2  # exists, no --force
    assert passport_keys.main(["--force"]) == 0


def _loose_key(d: Path) -> None:
    (d / KEY_FILE).chmod(0o644)


def _loose_dir(d: Path) -> None:
    d.chmod(0o755)


def _symlinked_key(d: Path) -> None:
    real = d.parent / "elsewhere.key"
    (d / KEY_FILE).rename(real)
    (d / KEY_FILE).symlink_to(real)


def _symlinked_dir(d: Path) -> None:
    real = d.parent / "realkeys"
    d.rename(real)
    d.symlink_to(real)


@pytest.mark.parametrize("spoil", [_loose_key, _loose_dir, _symlinked_key, _symlinked_dir])
def test_load_refuses_loose_modes_and_symlinks(home, spoil):
    d = passport_keys.create()
    spoil(d)
    with pytest.raises(KeysRefused, match=FIX):
        passport_keys.load()


def test_load_refuses_missing_and_mismatched_key(home):
    with pytest.raises(KeysRefused, match=FIX):
        passport_keys.load()
    d = passport_keys.create()
    other = (d / KEY_FILE).read_bytes()
    passport_keys.create(force=True)
    (d / KEY_FILE).chmod(0o600)
    (d / KEY_FILE).write_bytes(other)  # key from the first credential, chain from the second
    with pytest.raises(KeysRefused, match=FIX):
        passport_keys.load()


def _encrypted_key() -> bytes:
    key = ec.generate_private_key(ec.SECP256R1())
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.BestAvailableEncryption(b"pw"))


def _rsa_key() -> bytes:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())


@pytest.mark.parametrize(("make", "match"), [(_encrypted_key, "cannot be parsed"), (_rsa_key, "EC P-256")])
def test_load_refuses_encrypted_or_rsa_key(home, make, match):
    d = passport_keys.create()
    (d / KEY_FILE).write_bytes(make())
    with pytest.raises(KeysRefused, match=match):
        passport_keys.load()


def test_load_refused_with_studio_role(home, monkeypatch):
    passport_keys.create()
    key = (passport_keys.keys_dir() / KEY_FILE).read_bytes()
    monkeypatch.setenv("STUDIO_ROLE", "asset-editor")
    with pytest.raises(KeysRefused) as e:
        passport_keys.load()
    assert "asset-editor" in str(e.value)
    assert key.decode() not in str(e.value) and "PRIVATE" not in str(e.value)


def test_keys_dir_inside_repo_refused(monkeypatch):
    home = PROJECT_ROOT / "fake-home-never-created"
    monkeypatch.setenv("HOME", str(home))
    with pytest.raises(KeysRefused, match="inside the project"):
        passport_keys.create()
    assert not home.exists()


def test_sandbox_cannot_see_keys(tmp_path, home, monkeypatch):
    monkeypatch.setenv("STUDIO_ROOT", str(tmp_path / "root"))
    root = tmp_path / "root"
    root.mkdir()
    key_path = passport_keys.create() / KEY_FILE
    key = key_path.read_bytes()
    src = f'''
import os
def main(api):
    try:
        open({str(key_path)!r}, "rb").read()
        opened = "read"
    except OSError:
        opened = "hidden"
    try:
        os.listdir("/home")
        listed = "listed"
    except OSError:
        listed = "hidden"
    try:
        api.critic.stage1(profile={str(key_path)!r}, fmt="post", text="x")
        op = "ran"
    except Exception as e:
        op = "refused: " + str(e)
    return [opened, listed, op]
'''
    out = run_script(src, root=root)
    assert out["status"] == "completed", out
    opened, listed, op = out["result"]
    assert (opened, listed) == ("hidden", "hidden")
    assert op.startswith("refused: bad input for critic.stage1")  # schema refuses an absolute path before _p
    body = key.decode().splitlines()[1]  # a base64 line of the key itself
    assert body not in json.dumps(out)
    assert body not in (root / STEPS_REL).read_text()
    assert os.path.exists(key_path)
