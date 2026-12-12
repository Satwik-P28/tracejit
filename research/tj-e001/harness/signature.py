"""Pure-Python Ed25519 signatures for TJ-E001 revision 1.3.3 (E001-B8.2).

The clearance grant must be authenticated by an identity that the execution
operator does not control. A shared secret read from the operator's environment
cannot establish that identity, so revision 1.3.3 verifies an Ed25519 signature
against a reviewer public key pinned in ``corpus/reviewer-key.json``.

Ed25519 needs no third-party dependency and no platform randomness for
verification. This module implements the RFC 8032 reference arithmetic with
``hashlib.sha512`` only. Signing is an issuer-side helper used by tests; the
production verifier only calls :func:`verify`.

The implementation is deliberately small and direct. It does not claim
side-channel resistance, and it must not be used to protect secrets.
"""

from __future__ import annotations

import hashlib

P = 2 ** 255 - 19
L = 2 ** 252 + 27742317777372353535851937790883648493
D = -121665 * pow(121666, P - 2, P) % P
I = pow(2, (P - 1) // 4, P)


class SignatureError(ValueError):
    """A key or signature is malformed."""


def _inv(x: int) -> int:
    return pow(x, P - 2, P)


def _recover_x(y: int) -> int:
    xx = (y * y - 1) * _inv(D * y * y + 1) % P
    x = pow(xx, (P + 3) // 8, P)
    if (x * x - xx) % P != 0:
        x = x * I % P
    if (x * x - xx) % P != 0:
        raise SignatureError("point is not on the curve")
    if x % 2 != 0:
        x = P - x
    return x


_BY = 4 * _inv(5) % P
_BX = _recover_x(_BY)
_B = (_BX % P, _BY % P, 1, (_BX * _BY) % P)


def _edwards(point, other):
    x1, y1, z1, t1 = point
    x2, y2, z2, t2 = other
    a = (y1 - x1) * (y2 - x2) % P
    b = (y1 + x1) * (y2 + x2) % P
    c = t1 * 2 * D * t2 % P
    dd = z1 * 2 * z2 % P
    e = b - a
    f = dd - c
    g = dd + c
    h = b + a
    return (e * f % P, g * h % P, f * g % P, e * h % P)


def _scalarmult(point, scalar: int):
    result = (0, 1, 1, 0)
    addend = point
    while scalar:
        if scalar & 1:
            result = _edwards(result, addend)
        addend = _edwards(addend, addend)
        scalar >>= 1
    return result


def _encode_point(point) -> bytes:
    x, y, z, _ = point
    zi = _inv(z)
    x = x * zi % P
    y = y * zi % P
    return int.to_bytes(y | ((x & 1) << 255), 32, "little")


def _decode_point(data: bytes):
    if len(data) != 32:
        raise SignatureError("point encoding must be 32 bytes")
    value = int.from_bytes(data, "little")
    y = value & ((1 << 255) - 1)
    if y >= P:
        raise SignatureError("point encoding is not canonical")
    x = _recover_x(y)
    if x & 1 != value >> 255:
        x = P - x
    point = (x, y, 1, x * y % P)
    if (-x * x + y * y - 1 - D * x * x * y * y) % P != 0:
        raise SignatureError("point is not on the curve")
    return point


def _hash(data: bytes) -> bytes:
    return hashlib.sha512(data).digest()


_IDENTITY_ENCODING = b"\x01" + b"\x00" * 31


def _is_small_order(point) -> bool:
    """True when the point has order dividing eight.

    RFC 8032 verification must reject a public key or R that lies in the
    small-order subgroup. Multiplying by the cofactor 8 gives the identity
    exactly for those points, and never for a point of large prime order.
    """
    return _encode_point(_scalarmult(point, 8)) == _IDENTITY_ENCODING


def _secret_key(secret_hex: str) -> bytes:
    if not isinstance(secret_hex, str) or len(secret_hex) != 64 or any(
            character not in "0123456789abcdef" for character in secret_hex):
        raise SignatureError("secret key must be 32 bytes of lowercase hex")
    return bytes.fromhex(secret_hex)


def _public_key_bytes(secret_hex: str) -> bytes:
    seed = _secret_key(secret_hex)
    digest = _hash(seed)
    scalar = int.from_bytes(digest[:32], "little")
    scalar &= (1 << 254) - 8
    scalar |= 1 << 254
    return _encode_point(_scalarmult(_B, scalar))


def public_key(secret_hex: str) -> str:
    """Return the 32-byte public key as lowercase hex."""
    return _public_key_bytes(secret_hex).hex()


def sign(secret_hex: str, message: bytes) -> str:
    """Return the 64-byte detached signature as lowercase hex."""
    if not isinstance(message, (bytes, bytearray)):
        raise SignatureError("message must be bytes")
    seed = _secret_key(secret_hex)
    digest = _hash(seed)
    scalar = int.from_bytes(digest[:32], "little")
    scalar &= (1 << 254) - 8
    scalar |= 1 << 254
    prefix = digest[32:]
    public = _public_key_bytes(secret_hex)
    r = int.from_bytes(_hash(prefix + bytes(message)), "little") % L
    encoded_r = _encode_point(_scalarmult(_B, r))
    challenge = int.from_bytes(_hash(encoded_r + public + bytes(message)), "little") % L
    s = (r + challenge * scalar) % L
    return (encoded_r + int.to_bytes(s, 32, "little")).hex()


def verify(public_hex: str, message: bytes, signature_hex: str) -> bool:
    """Verify one detached signature. Malformed input is a refusal, not an error."""
    try:
        if not isinstance(public_hex, str) or len(public_hex) != 64 or any(
                character not in "0123456789abcdef" for character in public_hex):
            return False
        if not isinstance(signature_hex, str) or len(signature_hex) != 128 or any(
                character not in "0123456789abcdef" for character in signature_hex):
            return False
        if not isinstance(message, (bytes, bytearray)):
            return False
        public = bytes.fromhex(public_hex)
        signature = bytes.fromhex(signature_hex)
        encoded_r, encoded_s = signature[:32], signature[32:]
        s = int.from_bytes(encoded_s, "little")
        if s >= L:
            return False
        a = _decode_point(public)
        r = _decode_point(encoded_r)
        if _is_small_order(a) or _is_small_order(r):
            return False
        challenge = int.from_bytes(
            _hash(encoded_r + public + bytes(message)), "little") % L
        left = _encode_point(_scalarmult(_B, s))
        right = _encode_point(_edwards(r, _scalarmult(a, challenge)))
        return left == right
    except (SignatureError, ValueError, OverflowError):
        return False
