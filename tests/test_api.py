"""Tests de la validación del token. La clave de firma se genera aquí: no se llama a Entra ID."""
import json
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from app import auth
from app.main import app

TENANT = "11111111-2222-3333-4444-555555555555"
AUDIENCE = "api://test-api"
ISSUER_V1 = f"https://sts.windows.net/{TENANT}/"
ISSUER_V2 = f"https://login.microsoftonline.com/{TENANT}/v2.0"

SIGNING_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(autouse=True)
def config(monkeypatch):
    monkeypatch.setenv("TENANT_ID", TENANT)
    monkeypatch.setenv("ALLOWED_AUDIENCES", f"{AUDIENCE}, test-api-client-id")
    monkeypatch.setattr(auth, "get_signing_key", lambda token: SIGNING_KEY.public_key())


@pytest.fixture
def client():
    return TestClient(app)


def make_token(key=SIGNING_KEY, **overrides) -> str:
    claims = {
        "aud": AUDIENCE,
        "iss": ISSUER_V1,
        "tid": TENANT,
        "appid": "client-app-id",
        "roles": ["Orders.Read"],
        "ver": "1.0",
        "exp": int(time.time()) + 600,
    }
    claims.update(overrides)
    claims = {name: value for name, value in claims.items() if value is not None}
    return jwt.encode(claims, key, algorithm="RS256")


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def last_log(capsys) -> dict:
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


# --- Validación ---------------------------------------------------------------

def test_valid_token_returns_orders(client):
    response = client.get("/v1/orders", headers=bearer(make_token()))
    assert response.status_code == 200
    body = response.json()
    assert body["pagination"] == {"page": 1, "limit": 100, "pages": 3, "total": 250}
    assert len(body["data"]) == 100
    assert set(body["data"][0]) == {"id", "customer", "amount", "created_at", "status"}


def test_v2_token_is_accepted(client):
    token = make_token(iss=ISSUER_V2, aud="test-api-client-id", ver="2.0", appid=None, azp="client-app-id")
    assert client.get("/v1/orders", headers=bearer(token)).status_code == 200


def test_expired_token(client, capsys):
    response = client.get("/v1/orders", headers=bearer(make_token(exp=int(time.time()) - 60)))
    assert response.status_code == 401
    assert response.json()["detail"]["error"] == "token_expired"
    assert last_log(capsys)["reason"] == "token_expired"


def test_wrong_audience_is_rejected_but_logged(client, capsys):
    response = client.get("/v1/orders", headers=bearer(make_token(aud="https://other.example")))
    assert response.status_code == 401
    log = last_log(capsys)
    assert log["result"] == "rejected"
    assert log["reason"] == "invalid_audience"
    assert log["claims"]["aud"] == "https://other.example"  # se ve aunque se rechace


def test_token_without_role(client, capsys):
    response = client.get("/v1/orders", headers=bearer(make_token(roles=None)))
    assert response.status_code == 403
    assert "WWW-Authenticate" not in response.headers
    assert last_log(capsys)["reason"] == "missing_role"


def test_no_token(client, capsys):
    response = client.get("/v1/orders", headers={"User-Agent": "test-agent"})
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == (
        f'Bearer authorization_uri="https://login.microsoftonline.com/{TENANT}/oauth2/authorize"'
    )
    log = last_log(capsys)
    assert log["has_authorization"] is False
    assert log["reason"] == "missing_authorization_header"
    assert log["user_agent"] == "test-agent"


def test_empty_bearer_token(client, capsys):
    # Es lo que envía Power Query para provocar el desafío 401.
    response = client.get("/v1/orders", headers={"Authorization": "Bearer"})
    assert response.status_code == 401
    log = last_log(capsys)
    assert (log["scheme"], log["token_present"], log["reason"]) == ("Bearer", False, "empty_bearer_token")


def test_wrong_signature(client, capsys):
    response = client.get("/v1/orders", headers=bearer(make_token(key=OTHER_KEY)))
    assert response.status_code == 401
    assert last_log(capsys)["reason"] == "invalid_signature"


def test_wrong_issuer(client, capsys):
    token = make_token(iss="https://sts.windows.net/another-tenant/")
    assert client.get("/v1/orders", headers=bearer(token)).status_code == 401
    assert last_log(capsys)["reason"] == "invalid_issuer"


def test_garbage_token(client, capsys):
    assert client.get("/v1/orders", headers=bearer("not-a-jwt")).status_code == 401
    assert last_log(capsys)["reason"] == "malformed_token"


def test_new_audience_is_accepted_after_changing_the_setting(client, monkeypatch):
    token = make_token(aud="https://new.example")
    assert client.get("/v1/orders", headers=bearer(token)).status_code == 401
    monkeypatch.setenv("ALLOWED_AUDIENCES", f"{AUDIENCE},https://new.example")
    assert client.get("/v1/orders", headers=bearer(token)).status_code == 200


# --- Diagnóstico --------------------------------------------------------------

def test_log_never_contains_the_token(client, capsys):
    accepted, rejected = make_token(), make_token(aud="https://other.example")
    client.get("/v1/orders", headers=bearer(accepted))
    client.get("/v1/orders", headers=bearer(rejected))
    client.get("/v1/orders", headers={"Authorization": accepted})  # token sin esquema
    output = capsys.readouterr().out
    assert len(output.strip().splitlines()) == 3
    for token in (accepted, rejected):
        assert token not in output
        assert token.split(".")[2] not in output  # tampoco la firma


def test_accepted_request_log(client, capsys):
    client.get("/v1/orders?page=2", headers=bearer(make_token()))
    log = last_log(capsys)
    assert log["result"] == "accepted"
    assert log["path"] == "/v1/orders"
    assert log["status"] == 200
    assert log["claims"] == {
        "aud": AUDIENCE, "iss": ISSUER_V1, "tid": TENANT,
        "appid": "client-app-id", "roles": ["Orders.Read"], "ver": "1.0",
    }


def test_unknown_path_is_logged(client, capsys):
    assert client.get("/nope").status_code == 404
    assert last_log(capsys)["result"] == "not_protected"


# --- Endpoints ----------------------------------------------------------------

def test_health_needs_no_token(client, capsys):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert capsys.readouterr().out == ""


def test_root_is_protected(client):
    assert client.get("/").status_code == 401
    assert client.get("/", headers=bearer(make_token())).status_code == 200


def test_whoami_returns_claims(client):
    body = client.get("/v1/whoami", headers=bearer(make_token())).json()
    assert body["aud"] == AUDIENCE
    assert body["roles"] == ["Orders.Read"]
    assert set(body) == {"aud", "iss", "tid", "appid", "roles", "ver", "exp"}


def test_pagination_and_status_filter(client):
    headers = bearer(make_token())
    last_page = client.get("/v1/orders?page=3&limit=100", headers=headers).json()
    assert len(last_page["data"]) == 50
    closed = client.get("/v1/orders?status=closed&limit=10", headers=headers).json()
    assert closed["pagination"]["total"] < 250
    assert all(order["status"] == "closed" for order in closed["data"])
    assert client.get("/v1/orders?limit=101", headers=headers).status_code == 422


def test_orders_are_deterministic():
    from app import orders
    assert orders._generate() == orders.ORDERS
