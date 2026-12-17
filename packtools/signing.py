# SPDX-License-Identifier: Apache-2.0
"""Manifest signing — ed25519, minisign wire-compatible.

The catalog manifest is the only thing the Pi trusts; everything else
(pack integrity) hangs off the per-pack sha256 values *inside* the signed
manifest. So this module is the root of the trust chain:

    committed public key  ->  manifest.json.minisig  ->  manifest sha256s
                                                          ->  each .pack

Design choices:

  * **Signatures and public keys are real minisign format.** A human (or a
    third party) can verify a manifest with the stock ``minisign`` binary:
    ``minisign -Vm manifest.json -p keys/minisign.pub``. No lock-in to our
    tooling on the *verify* side.

  * **The SECRET key is NOT minisign's password-encrypted format.** CI signs
    unattended, so the secret is a plain base64 blob (key_id ‖ seed) stored
    in a GitHub Actions secret / offline backup. Only our tooling signs;
    that never needs the stock binary.

  * **Pure PyNaCl, no native dependency.** The Pi verifies with the same
    code path, so the build and consume sides can never drift.

  * Legacy ``"Ed"`` signature type (signs the raw bytes) — the manifest is a
    few KB, so prehashing buys nothing. Verification also accepts ``"ED"``
    (prehashed) in case a manifest is ever signed with the stock binary.

  * **A verifier trusts a small key set, not one key** (CERT16). ``verify``
    takes one public key or a sequence of them (the device ships current +
    next) and picks the one whose key id the signature names. Rotation is
    then "sign with next"; a device that already carries next needs nothing.
    Procedure: docs/signing_key.md.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

import nacl.signing
import nacl.exceptions

_SIG_LEGACY = b"Ed"   # signature is over the raw message
_SIG_PREHASH = b"ED"  # signature is over BLAKE2b-512(message)

_DEFAULT_UNTRUSTED = "signature from makerplane-data minisign key"


# --------------------------------------------------------------------------
# key material
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class SecretKey:
    key_id: bytes            # 8 bytes
    signing_key: nacl.signing.SigningKey

    def to_b64(self) -> str:
        """Serialise as base64(key_id ‖ 32-byte seed) for a GH secret/env."""
        seed = bytes(self.signing_key)  # SigningKey bytes == 32-byte seed
        return base64.b64encode(self.key_id + seed).decode("ascii")

    @classmethod
    def from_b64(cls, blob: str) -> "SecretKey":
        raw = base64.b64decode(blob.strip())
        if len(raw) != 40:
            raise ValueError("secret key blob must be 40 bytes (8 key_id + 32 seed)")
        return cls(raw[:8], nacl.signing.SigningKey(raw[8:]))

    def public_key_text(self, comment: str = "makerplane-data public key") -> str:
        vk = self.signing_key.verify_key
        blob = _SIG_LEGACY + self.key_id + bytes(vk)
        return f"untrusted comment: {comment}\n{base64.b64encode(blob).decode('ascii')}\n"


@dataclass(frozen=True)
class PublicKey:
    key_id: bytes
    verify_key: nacl.signing.VerifyKey

    @classmethod
    def from_text(cls, text: str) -> "PublicKey":
        line = _payload_line(text)
        blob = base64.b64decode(line)
        if len(blob) != 42:
            raise ValueError("public key payload must be 42 bytes (2 alg + 8 id + 32 key)")
        return cls(blob[2:10], nacl.signing.VerifyKey(blob[10:]))


def generate_keypair(comment: str = "makerplane-data public key") -> tuple[SecretKey, str]:
    """Return a fresh (SecretKey, public_key_text). key_id is random."""
    sk = SecretKey(secrets.token_bytes(8), nacl.signing.SigningKey.generate())
    return sk, sk.public_key_text(comment)


# --------------------------------------------------------------------------
# the trusted key set
# --------------------------------------------------------------------------

# makerplane-data production signing key (key id 178caefeabc5afb1).
# Mirrors keys/minisign.pub in the repo; embedded for runtime independence.
PUBLIC_KEY = (
    "untrusted comment: makerplane-data production signing key "
    "(custody: Bill Mallard; rotatable)\n"
    "RWQXjK7+q8WvsWtCd+QPQNxO7OcI5XuF1uxY7MGp+R2JidxFSO/20AR4\n"
)

# The keys a device trusts (CERT16): the current key, then the next one
# once it exists. A manifest is accepted if a key in this set signed it, so a
# device that carries the next key survives the rotation to it with no
# update. Adding or removing a key here is the rotation and revocation
# procedure in docs/signing_key.md; no next key has been generated yet.
# Here, not in pyefis_data, so the build side reads the live catalog against
# the same set the device does (PACKSIG1): a writer signing with next must
# accept a catalog current signed.
PUBLIC_KEYS = (PUBLIC_KEY,)


# Tests only (SIGKEY1): lets a throwaway key write a catalog. Set by the
# ``untrusted_signer`` fixture in tests/conftest.py; nothing else sets it.
ALLOW_UNTRUSTED_SIGNER = False


def build_trusted_keys(secret: "SecretKey") -> tuple[str, ...]:
    """The keys a catalog writer accepts the live catalog or feed under: the
    device's set. A secret whose key is not in that set is refused, since
    every device would refuse what it signs (SIGKEY1); a new key ships in a
    device release before anything signs with it (docs/signing_key.md)."""
    own = PublicKey.from_text(secret.public_key_text())
    if any((k.key_id, bytes(k.verify_key)) == (own.key_id, bytes(own.verify_key))
           for k in map(PublicKey.from_text, PUBLIC_KEYS)):
        return tuple(PUBLIC_KEYS)
    if ALLOW_UNTRUSTED_SIGNER:
        return tuple(PUBLIC_KEYS) + (secret.public_key_text(),)
    raise ValueError(f"signing key {own.key_id.hex()} is not in the device's trusted set "
                     "(PUBLIC_KEYS): every device would refuse what it signs")


# --------------------------------------------------------------------------
# signing / verification
# --------------------------------------------------------------------------

def sign(data: bytes, secret: SecretKey, *,
         trusted_comment: str = "",
         untrusted_comment: str = _DEFAULT_UNTRUSTED) -> str:
    """Produce minisign-format ``.minisig`` text for ``data``."""
    signature = secret.signing_key.sign(data).signature          # 64 bytes
    sig_blob = _SIG_LEGACY + secret.key_id + signature
    # The global signature binds the trusted comment to the signature so it
    # cannot be swapped. minisign signs (signature ‖ trusted_comment_bytes).
    global_sig = secret.signing_key.sign(
        signature + trusted_comment.encode("utf-8")).signature
    return (
        f"untrusted comment: {untrusted_comment}\n"
        f"{base64.b64encode(sig_blob).decode('ascii')}\n"
        f"trusted comment: {trusted_comment}\n"
        f"{base64.b64encode(global_sig).decode('ascii')}\n"
    )


def verify(data: bytes, sig_text: str, public_key_text: str | Sequence[str]) -> str:
    """Verify a minisign signature. Returns the trusted comment on success.

    ``public_key_text`` is one public key or a sequence of them (the trusted
    key set). The signature's key id selects the key; a signature by a key
    that is not in the set is refused before any crypto is done.

    Raises ``BadSignatureError`` (or ValueError on a malformed signature or
    an untrusted key) on any failure. The caller treats *any* exception as
    "do not install".
    """
    keys = [public_key_text] if isinstance(public_key_text, str) else list(public_key_text)
    if not keys:
        raise ValueError("no trusted public key")
    trusted = [PublicKey.from_text(k) for k in keys]
    lines = [ln for ln in sig_text.splitlines()]
    # All four lines are required, as stock minisign requires them: without
    # the global signature the trusted comment is bound to nothing.
    try:
        sig_blob = base64.b64decode(lines[1])
        trusted_comment = lines[2].split("trusted comment: ", 1)[1]
        global_sig = base64.b64decode(lines[3])
    except (IndexError, ValueError) as e:
        raise ValueError(f"malformed signature file: {e}") from e

    sig_alg, key_id, signature = sig_blob[:2], sig_blob[2:10], sig_blob[10:]
    pk = next((k for k in trusted if k.key_id == key_id), None)
    if pk is None:
        raise ValueError(f"signature key id {key_id.hex()} does not match "
                         f"any trusted public key")

    if sig_alg == _SIG_LEGACY:
        message = data
    elif sig_alg == _SIG_PREHASH:
        message = hashlib.blake2b(data, digest_size=64).digest()
    else:
        raise ValueError(f"unknown signature algorithm {sig_alg!r}")

    pk.verify_key.verify(message, signature)               # raises on bad sig
    pk.verify_key.verify(signature + trusted_comment.encode("utf-8"), global_sig)
    return trusted_comment


# --------------------------------------------------------------------------
# file helpers
# --------------------------------------------------------------------------

def sign_file(path: str | Path, secret: SecretKey, **kw) -> Path:
    path = Path(path)
    sig_path = path.with_name(path.name + ".minisig")
    sig_path.write_text(sign(path.read_bytes(), secret, **kw), encoding="ascii")
    return sig_path


def verify_file(path: str | Path, public_key_text: str,
                sig_path: str | Path | None = None) -> str:
    path = Path(path)
    sig_path = Path(sig_path) if sig_path else path.with_name(path.name + ".minisig")
    return verify(path.read_bytes(), sig_path.read_text(encoding="ascii"), public_key_text)


def sha256_file(path: str | Path, _chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(_chunk), b""):
            h.update(block)
    return h.hexdigest()


def _payload_line(text: str) -> str:
    """Return the first non-comment, non-empty base64 line of a key file."""
    for line in text.splitlines():
        s = line.strip()
        if s and not s.lower().startswith("untrusted comment:") \
              and not s.lower().startswith("trusted comment:"):
            return s
    raise ValueError("no key payload line found")
