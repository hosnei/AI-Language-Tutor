from __future__ import annotations

import uuid

from fastapi.testclient import TestClient

from app.services.auth import COOKIE_NAME
from tests.conftest import answer

CREDENTIALS = {"email": "Housni@Example.com", "password": "sehr-geheim-123"}


def _new_device(client: TestClient) -> str:
    """Forget the session cookie and use another anonymous id, like a second phone."""
    client.cookies.clear()
    other = str(uuid.uuid4())
    client.headers["X-Learner-Id"] = other
    return other


def test_signup_keeps_the_anonymous_journey(client: TestClient) -> None:
    anonymous_id = client.headers["X-Learner-Id"]
    sid = answer(client)
    res = client.post("/api/auth/signup", json={**CREDENTIALS, "display_name": "Housni"})
    assert res.status_code == 201, res.text
    me = res.json()
    assert me == {
        "authenticated": True,
        "learner_id": anonymous_id,  # the account IS the browser's learner id
        "email": "housni@example.com",
        "display_name": "Housni",
    }
    assert COOKIE_NAME in client.cookies
    assert [s["id"] for s in client.get("/api/sessions").json()] == [sid]


def test_owned_id_requires_login(client: TestClient) -> None:
    owner_id = client.headers["X-Learner-Id"]
    answer(client)
    client.post("/api/auth/signup", json=CREDENTIALS)

    client.cookies.clear()  # someone who only knows the id, without the cookie
    res = client.get("/api/sessions", headers={"X-Learner-Id": owner_id})
    assert res.status_code == 401
    assert res.json()["error"]["code"] == "auth_required"


def test_login_on_another_device_and_logout(client: TestClient) -> None:
    sid = answer(client)
    client.post("/api/auth/signup", json=CREDENTIALS)

    _new_device(client)
    assert client.get("/api/sessions").json() == []  # anonymous on the new device
    assert client.get("/api/me").json() == {
        "authenticated": False,
        "learner_id": None,
        "email": None,
        "display_name": "",
    }
    res = client.post("/api/auth/login", json=CREDENTIALS)
    assert res.status_code == 200, res.text
    assert [s["id"] for s in client.get("/api/sessions").json()] == [sid]

    assert client.post("/api/auth/logout").status_code == 204
    assert COOKIE_NAME not in client.cookies
    assert client.get("/api/me").json()["authenticated"] is False


def test_bad_credentials(client: TestClient) -> None:
    client.post("/api/auth/signup", json=CREDENTIALS)
    _new_device(client)
    wrong = client.post("/api/auth/login", json={**CREDENTIALS, "password": "falsch-falsch"})
    unknown = client.post("/api/auth/login", json={**CREDENTIALS, "email": "x@example.com"})
    for res in (wrong, unknown):
        assert res.status_code == 401
        assert res.json()["error"]["code"] == "invalid_credentials"
    assert wrong.json() == unknown.json()  # does not reveal which emails exist


def test_signup_validation(client: TestClient) -> None:
    assert client.post("/api/auth/signup", json=CREDENTIALS).status_code == 201
    _new_device(client)
    duplicate = client.post("/api/auth/signup", json=CREDENTIALS)
    assert duplicate.status_code == 409
    short = client.post("/api/auth/signup", json={"email": "a@b.de", "password": "kurz"})
    assert short.status_code == 400
    bad_email = client.post("/api/auth/signup", json={"email": "nope", "password": "lang-genug"})
    assert bad_email.status_code == 400


def test_signup_does_not_steal_an_owned_id(client: TestClient) -> None:
    owner_id = client.headers["X-Learner-Id"]
    client.post("/api/auth/signup", json=CREDENTIALS)
    client.cookies.clear()
    res = client.post(
        "/api/auth/signup",
        json={"email": "other@example.com", "password": "anderes-passwort"},
        headers={"X-Learner-Id": owner_id},
    )
    assert res.status_code == 201
    assert res.json()["learner_id"] != owner_id
