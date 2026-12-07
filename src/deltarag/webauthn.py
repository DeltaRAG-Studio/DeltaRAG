"""Minimal WebAuthn relying party (passkeys).

Supports ES256 and RS256 assertions. Attestation is not trusted; the
credential public key is taken from authenticator data, which is what
`attestation: none` registrations provide.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa


def b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def b64url_decode(value: str) -> bytes:
    pad = "=" * (-len(value) % 4)
    return base64.b64decode(value + pad, altchars=b"-_", validate=True)


def cbor_decode(data: bytes) -> Any:
    value, index = _cbor_read(data, 0)
    if index != len(data):
        raise ValueError("Unexpected trailing CBOR.")
    return value


def _cbor_read(data: bytes, index: int, depth: int = 0) -> tuple[Any, int]:
    if depth > 32:
        raise ValueError("CBOR nesting is too deep.")
    if index >= len(data):
        raise ValueError("Truncated CBOR.")
    initial = data[index]
    major = initial >> 5
    info = initial & 0x1F
    index += 1
    argument, index = _cbor_argument(data, index, info)
    if major == 0:
        return argument, index
    if major == 1:
        return -1 - argument, index
    if major in {2, 3}:
        end = index + argument
        if end > len(data):
            raise ValueError("Truncated CBOR string.")
        value = data[index:end]
        return (value if major == 2 else value.decode("utf-8")), end
    if major == 4:
        items: list[Any] = []
        for _ in range(argument):
            item, index = _cbor_read(data, index, depth + 1)
            items.append(item)
        return items, index
    if major == 5:
        mapping: dict[Any, Any] = {}
        for _ in range(argument):
            key, index = _cbor_read(data, index, depth + 1)
            val, index = _cbor_read(data, index, depth + 1)
            mapping[key] = val
        return mapping, index
    if major == 6:
        return _cbor_read(data, index, depth + 1)
    if major == 7:
        if info == 20:
            return False, index
        if info == 21:
            return True, index
        if info == 22:
            return None, index
        raise ValueError("Unsupported CBOR simple value.")
    raise ValueError("Unsupported CBOR major type.")


def _cbor_argument(data: bytes, index: int, info: int) -> tuple[int, int]:
    if info < 24:
        return info, index
    widths = {24: 1, 25: 2, 26: 4, 27: 8}
    width = widths.get(info)
    if width is None:
        raise ValueError("Unsupported CBOR argument.")
    end = index + width
    if end > len(data):
        raise ValueError("Truncated CBOR argument.")
    return int.from_bytes(data[index:end], "big"), end


def parse_authenticator_data(raw: bytes) -> dict[str, Any]:
    if len(raw) < 37:
        raise ValueError("Authenticator data is too short.")
    flags = raw[32]
    parsed: dict[str, Any] = {
        "rp_id_hash": raw[:32],
        "flags": flags,
        "sign_count": int.from_bytes(raw[33:37], "big"),
        "credential_id": b"",
        "cose_key": b"",
    }
    offset = 37
    if flags & 0x40:
        if len(raw) < 55:
            raise ValueError("Attested credential data is truncated.")
        cred_len = int.from_bytes(raw[53:55], "big")
        start = 55
        end = start + cred_len
        if end > len(raw):
            raise ValueError("Credential id is truncated.")
        parsed["credential_id"] = raw[start:end]
        _key, offset = _cbor_read(raw, end)
        parsed["cose_key"] = raw[end:offset]
    if flags & 0x80:
        extensions, offset = _cbor_read(raw, offset)
        if not isinstance(extensions, dict):
            raise ValueError("Authenticator extensions must be a CBOR map.")
    if offset != len(raw):
        raise ValueError("Unexpected trailing authenticator data.")
    return parsed


def _cose_public_key(cose_key: bytes) -> ec.EllipticCurvePublicKey | rsa.RSAPublicKey:
    decoded = cbor_decode(cose_key)
    if not isinstance(decoded, dict):
        raise TypeError("COSE key is not a map.")
    kty = decoded.get(1)
    if kty == 2 and decoded.get(3) == -7 and decoded.get(-1) == 1:
        x = decoded.get(-2)
        y = decoded.get(-3)
        if not isinstance(x, bytes) or not isinstance(y, bytes):
            raise ValueError("EC public key is incomplete.")
        return ec.EllipticCurvePublicNumbers(
            int.from_bytes(x, "big"),
            int.from_bytes(y, "big"),
            ec.SECP256R1(),
        ).public_key()
    if kty == 3 and decoded.get(3) == -257:
        modulus = decoded.get(-1)
        exponent = decoded.get(-2)
        if not isinstance(modulus, bytes) or not isinstance(exponent, bytes):
            raise ValueError("RSA public key is incomplete.")
        return rsa.RSAPublicNumbers(
            int.from_bytes(exponent, "big"),
            int.from_bytes(modulus, "big"),
        ).public_key()
    raise ValueError("Only ES256 and RS256 passkeys are supported.")


def validate_cose_key(cose_key: bytes) -> None:
    _cose_public_key(cose_key)


def verify_assertion(
    *,
    cose_key: bytes,
    authenticator_data: bytes,
    client_data_json: bytes,
    signature: bytes,
) -> None:
    signed = authenticator_data + hashlib.sha256(client_data_json).digest()
    key = _cose_public_key(cose_key)
    try:
        if isinstance(key, ec.EllipticCurvePublicKey):
            key.verify(signature, signed, ec.ECDSA(hashes.SHA256()))
        else:
            key.verify(signature, signed, padding.PKCS1v15(), hashes.SHA256())
    except InvalidSignature as exc:
        raise ValueError("Passkey signature is invalid.") from exc


def client_data(raw: bytes) -> dict[str, Any]:
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("clientDataJSON is not valid JSON.") from exc
    if not isinstance(data, dict):
        raise TypeError("clientDataJSON must be an object.")
    return data


def check_client_data(
    data: dict[str, Any],
    *,
    expected_type: str,
    challenge: str,
    origin: str,
) -> None:
    if data.get("type") != expected_type:
        raise ValueError("Unexpected WebAuthn ceremony type.")
    got = str(data.get("challenge") or "")
    if not hmac.compare_digest(got, challenge):
        raise ValueError("WebAuthn challenge does not match.")
    if str(data.get("origin") or "") != origin:
        raise ValueError("WebAuthn origin does not match this site.")


def rp_id_hash(rp_id: str) -> bytes:
    return hashlib.sha256(rp_id.encode("utf-8")).digest()


def cose_es256(x: bytes, y: bytes) -> bytes:
    """Encode a P-256 public key as a COSE_Key. Used by tests and tooling."""
    return _cbor_encode({1: 2, 3: -7, -1: 1, -2: x, -3: y})


def _cbor_encode(value: Any) -> bytes:
    if isinstance(value, bool):
        return bytes([0xF5 if value else 0xF4])
    if isinstance(value, int):
        if value >= 0:
            return _cbor_head(0, value)
        return _cbor_head(1, -1 - value)
    if isinstance(value, bytes):
        return _cbor_head(2, len(value)) + value
    if isinstance(value, str):
        raw = value.encode("utf-8")
        return _cbor_head(3, len(raw)) + raw
    if isinstance(value, list):
        return _cbor_head(4, len(value)) + b"".join(_cbor_encode(item) for item in value)
    if isinstance(value, dict):
        body = b"".join(_cbor_encode(key) + _cbor_encode(val) for key, val in value.items())
        return _cbor_head(5, len(value)) + body
    raise TypeError(f"Cannot encode {type(value)} as CBOR.")


def _cbor_head(major: int, argument: int) -> bytes:
    prefix = major << 5
    if argument < 24:
        return bytes([prefix | argument])
    if argument < 256:
        return bytes([prefix | 24, argument])
    if argument < 65536:
        return bytes([prefix | 25]) + argument.to_bytes(2, "big")
    if argument < 2**32:
        return bytes([prefix | 26]) + argument.to_bytes(4, "big")
    return bytes([prefix | 27]) + argument.to_bytes(8, "big")


__all__ = [
    "b64url_decode",
    "b64url_encode",
    "check_client_data",
    "client_data",
    "cose_es256",
    "parse_authenticator_data",
    "rp_id_hash",
    "verify_assertion",
]
