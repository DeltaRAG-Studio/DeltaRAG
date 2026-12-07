from __future__ import annotations

import hashlib
import json
from typing import Any

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from fastapi.testclient import TestClient

from deltarag.config import DeltaRAGConfig
from deltarag.engine.service import DeltaRAGService
from deltarag.interfaces.api import create_app
from deltarag.webauthn import _cbor_encode, b64url_encode, cose_es256, rp_id_hash

BASE = "/api/v1/auth/passkeys"
CREDENTIAL = b"local-test-credential"
ACCOUNT = {"email": "passkey@example.test", "username": "Tester", "password": "password123"}


@pytest.fixture
def client(tmp_path):
    cfg = DeltaRAGConfig()
    cfg.storage.sqlite_path = str(tmp_path / "passkeys.db")
    cfg.storage.cas_dir = str(tmp_path / "blobs")
    with TestClient(create_app(DeltaRAGService(cfg)), base_url="http://localhost", client=("10.0.0.9", 60000)) as studio:
        assert studio.post("/api/v1/auth/register", json=ACCOUNT).is_success
        yield studio


def _client_data(ceremony: str, options: dict[str, Any], origin: str) -> bytes:
    return json.dumps(
        {"type": f"webauthn.{ceremony}", "challenge": options["challenge"], "origin": origin},
    ).encode()


def _registration_payload(options, origin, cose_key, *, extensions=False):
    flags = 0x41 | (0x80 if extensions else 0)
    raw = (
        rp_id_hash(options["rp"]["id"]) + bytes([flags]) + b"\0" * 20
        + len(CREDENTIAL).to_bytes(2, "big") + CREDENTIAL + cose_key
    )
    if extensions:
        raw += _cbor_encode({"credProtect": 2})
    return {
        "id": b64url_encode(CREDENTIAL),
        "response": {
            "clientDataJSON": b64url_encode(_client_data("create", options, origin)),
            "attestationObject": b64url_encode(_cbor_encode({"fmt": "none", "authData": raw, "attStmt": {}})),
        },
    }


@pytest.mark.parametrize(("key_type", "headers", "origin", "rp_id", "extensions"), [
    ("ES256", {}, "http://localhost", "localhost", False),
    ("RS256", {}, "http://localhost", "localhost", True),
    ("ES256", {"X-Forwarded-Proto": "https", "X-Forwarded-Host": "passkeys.example.test:443"},
     "https://passkeys.example.test", "passkeys.example.test", True),
])
def test_passkey_registration_and_login(client, key_type, headers, origin, rp_id, extensions):
    if key_type == "ES256":
        private = ec.generate_private_key(ec.SECP256R1())
        numbers = private.public_key().public_numbers()
        cose_key = cose_es256(numbers.x.to_bytes(32, "big"), numbers.y.to_bytes(32, "big"))
    else:
        private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        numbers = private.public_key().public_numbers()
        cose_key = _cbor_encode({1: 3, 3: -257, -1: numbers.n.to_bytes(256, "big"), -2: b"\x01\x00\x01"})

    options = client.post(BASE + "/register/options", headers=headers).json()
    assert options["rp"]["id"] == rp_id
    registered = client.post(
        BASE + "/register/verify",
        json=_registration_payload(options, origin, cose_key, extensions=extensions),
        headers=headers,
    )
    assert registered.status_code == 200, registered.text
    assert registered.json()["user"]["passkeys"][0]["credential_id"] == b64url_encode(CREDENTIAL)

    client.cookies.clear()
    login = client.post(BASE + "/login/options", headers=headers).json()
    assert login["rpId"] == rp_id
    client_raw = _client_data("get", login, origin)
    authenticator = rp_id_hash(rp_id) + b"\x01" + (1).to_bytes(4, "big")
    signed = authenticator + hashlib.sha256(client_raw).digest()
    if isinstance(private, ec.EllipticCurvePrivateKey):
        signature = private.sign(signed, ec.ECDSA(hashes.SHA256()))
    else:
        signature = private.sign(signed, padding.PKCS1v15(), hashes.SHA256())
    verified = client.post(
        BASE + "/login/verify", headers=headers,
        json={
            "id": b64url_encode(CREDENTIAL),
            "response": {
                "clientDataJSON": b64url_encode(client_raw),
                "authenticatorData": b64url_encode(authenticator),
                "signature": b64url_encode(signature),
            },
        },
    )
    assert verified.status_code == 200, verified.text
    assert verified.json()["user"]["email"] == ACCOUNT["email"]
    assert client.get("/api/v1/auth/status").json()["current_user"]["email"] == ACCOUNT["email"]


@pytest.mark.parametrize("action", ["login", "register"])
def test_passkey_malformed_payloads_return_bad_request(client, action):
    verifier = BASE + f"/{action}/verify"
    for payload in (
        {"response": []},
        {"id": b64url_encode(CREDENTIAL), "response": {"clientDataJSON": "!invalid"}},
        {"id": b64url_encode(CREDENTIAL), "response": {"clientDataJSON": b64url_encode(b"[]")}},
    ):
        assert client.post(verifier, json=payload).status_code == 400
    assert client.post(verifier, content="{", headers={"Content-Type": "application/json"}).status_code == 400


@pytest.mark.parametrize("cose_key", [_cbor_encode({1: 1, 3: -8}), _cbor_encode([]), b"\xbf"])
def test_passkey_registration_rejects_invalid_or_unsupported_cose_key(client, cose_key):
    options = client.post(BASE + "/register/options").json()
    verified = client.post(BASE + "/register/verify", json=_registration_payload(options, "http://localhost", cose_key))
    assert verified.status_code == 400
    assert not client.get("/api/v1/auth/status").json()["current_user"]["passkeys"]
