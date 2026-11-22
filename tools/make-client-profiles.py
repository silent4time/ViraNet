#!/usr/bin/env python3
"""Build decrypted official-client .ovpn files from backend/seed.

The PKCS#8 key passphrase is read only from VIRANET_OVPN_KEY_PASSPHRASE.
It is never printed, logged, or written to the output. Output files are
mode 0600; the output directory is created with mode 0700.

Usage:
  VIRANET_OVPN_KEY_PASSPHRASE=... python3 tools/make-client-profiles.py --out /secure/dir
"""
from __future__ import annotations

import argparse
import os
import re
import stat
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from app.ovpnutil import merge_ovpn  # noqa: E402

KEY_BLOCK = re.compile(
    r"-----BEGIN ENCRYPTED PRIVATE KEY-----.*?-----END ENCRYPTED PRIVATE KEY-----",
    re.S,
)
# Keep auth-user-pass. Strip any askpass line so official clients do not look for a file.
ASKPASS_RE = re.compile(r"(?m)^\s*askpass\b.*\n?")


class BuildError(SystemExit):
    pass


def _fail(msg, code=1):
    print(msg, file=sys.stderr)
    raise BuildError(code)


def _passphrase():
    return os.environ.get("VIRANET_OVPN_KEY_PASSPHRASE") or ""


def _decrypt_pkcs8(pem: bytes, password: bytes) -> bytes:
    try:
        from cryptography.hazmat.primitives.serialization import (
            Encoding,
            NoEncryption,
            PrivateFormat,
            load_pem_private_key,
        )
    except ImportError:
        return _decrypt_pkcs8_openssl(pem, password)
    try:
        key = load_pem_private_key(pem, password=password)
        return key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
    except Exception:
        _fail("باز کردن کلید ناموفق بود.")


def _decrypt_pkcs8_openssl(pem: bytes, password: bytes) -> bytes:
    import subprocess

    # Pass the secret only through an env var to openssl, never via argv.
    env = os.environ.copy()
    env["VIRANET_OVPN_KEY_PASSPHRASE"] = password.decode("utf-8")
    src = dst = None
    try:
        src = tempfile.NamedTemporaryFile(prefix="viranet-k-", suffix=".pem", delete=False)
        src.write(pem)
        src.close()
        os.chmod(src.name, 0o600)
        dst_name = src.name + ".out"
        try:
            subprocess.run(
                [
                    "openssl", "pkcs8", "-in", src.name, "-out", dst_name,
                    "-passin", "env:VIRANET_OVPN_KEY_PASSPHRASE",
                ],
                check=True, env=env, capture_output=True, timeout=30,
            )
        except (subprocess.CalledProcessError, FileNotFoundError, subprocess.TimeoutExpired):
            _fail("باز کردن کلید ناموفق بود.")
        os.chmod(dst_name, 0o600)
        data = Path(dst_name).read_bytes()
        return data
    finally:
        for path in (src.name if src else None, (src.name + ".out") if src else None):
            if not path:
                continue
            try:
                Path(path).unlink()
            except OSError:
                pass


def decrypt_profile(text: str, password: bytes) -> str:
    text = ASKPASS_RE.sub("", text)
    blocks = list(KEY_BLOCK.finditer(text))
    if not blocks:
        _fail("در فایل بذر کلید رمزدار پیدا نشد.")
    out = text
    # Replace from the end so offsets stay valid.
    for m in reversed(blocks):
        plain = _decrypt_pkcs8(m.group(0).encode("ascii"), password)
        try:
            plain_text = plain.decode("ascii")
        except UnicodeError:
            _fail("باز کردن کلید ناموفق بود.")
        if "BEGIN ENCRYPTED PRIVATE KEY" in plain_text or "BEGIN PRIVATE KEY" not in plain_text:
            _fail("باز کردن کلید ناموفق بود.")
        out = out[:m.start()] + plain_text.strip() + out[m.end():]
    if "BEGIN ENCRYPTED PRIVATE KEY" in out:
        _fail("باز کردن کلید ناموفق بود.")
    return out


def _read_seed(seed: Path, name: str) -> str:
    path = seed / name
    if not path.is_file():
        _fail("فایل بذر پیدا نشد: %s" % name)
    return path.read_text(encoding="utf-8")


def build(seed: Path, out: Path):
    password = _passphrase()
    if not password:
        _fail("گذرواژه تنظیم نشده است.")
    secret = password.encode("utf-8")
    out.mkdir(parents=True, exist_ok=True)
    os.chmod(out, 0o700)

    plans = {
        "new": ["new-1.ovpn", "new-2.ovpn"],
        "old": ["old-1.ovpn", "old-2.ovpn", "old-3.ovpn", "old-4.ovpn",
                "old-5.ovpn", "old-6.ovpn"],
    }
    written = []
    for group, names in plans.items():
        for i, name in enumerate(names, start=1):
            body = decrypt_profile(_read_seed(seed, name), secret)
            dest = out / f"{group}-{i}.ovpn"
            dest.write_text(body, encoding="utf-8")
            os.chmod(dest, 0o600)
            written.append(dest.name)
    s7 = merge_ovpn([
        decrypt_profile(_read_seed(seed, "old-7.ovpn"), secret),
        decrypt_profile(_read_seed(seed, "old-8.ovpn"), secret),
    ])
    if not s7:
        _fail("ادغام پروفایل s7 ممکن نشد.")
    dest = out / "old-7.ovpn"
    dest.write_text(s7, encoding="utf-8")
    os.chmod(dest, 0o600)
    written.append(dest.name)
    print("نوشته شد: %s" % ", ".join(written))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Build decrypted official-client OpenVPN profiles.")
    parser.add_argument("--seed", type=Path, default=ROOT / "backend" / "seed")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    seed = args.seed.resolve()
    out = args.out.expanduser().resolve()
    if not seed.is_dir():
        _fail("پوشهٔ بذر پیدا نشد.")
    build(seed, out)


if __name__ == "__main__":
    main()
