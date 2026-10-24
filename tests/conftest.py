from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.providers.factory import Providers
from app.providers.fake import FakeChat, FakeSTT, FakeTTS


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        database_url=f"sqlite+aiosqlite:///{tmp_path}/test.db",
        data_dir=tmp_path,
        tts_provider="fake",
        rate_limit_per_minute=1000,
        dictionary_rate_per_minute=1000,
        auth_rate_per_minute=1000,
        scenario_rate_per_minute=1000,
        correction_rate_per_minute=1000,
        evaluation_check_minutes=0,  # no background loop: tests trigger evaluations themselves
        groq_api_key=None,
    )


@pytest.fixture
def providers() -> Providers:
    return Providers(stt=FakeSTT(), llm=FakeChat(), tts=FakeTTS())


@pytest.fixture
def client(settings: Settings, providers: Providers) -> Iterator[TestClient]:
    app = create_app(settings, providers)
    with TestClient(app) as c:
        c.headers.update({"X-Learner-Id": str(uuid.uuid4())})
        yield c


@pytest.fixture
def instant_client(settings: Settings, providers: Providers) -> Iterator[TestClient]:
    """Evaluation interval 0: the "daily" evaluation is due as soon as answers exist."""
    settings.evaluation_interval_hours = 0
    app = create_app(settings, providers)
    with TestClient(app) as c:
        c.headers.update({"X-Learner-Id": str(uuid.uuid4())})
        yield c


def answer(
    client: TestClient,
    scenario_id: str = "sich-vorstellen",
    level: str = "A1",
    texts: tuple[str, ...] = ("Ich habe 24 Jahre alt.",),
    voice: bool = False,
) -> str:
    """Start a session and answer it; returns the session id."""
    sid = client.post(
        "/api/sessions", json={"scenario_id": scenario_id, "level": level, "explain_lang": "fr"}
    ).json()["id"]
    for text in texts:
        res = client.post(f"/api/sessions/{sid}/turns", data={"text": text})
        assert res.status_code == 201, res.text
    if voice:
        res = client.post(
            f"/api/sessions/{sid}/turns", files={"audio": ("a.webm", FAKE_WEBM, "audio/webm")}
        )
        assert res.status_code == 201, res.text
    return sid


@pytest.fixture
def session_id(client: TestClient) -> str:
    res = client.post(
        "/api/sessions",
        json={"scenario_id": "sich-vorstellen", "level": "A1", "explain_lang": "fr"},
    )
    assert res.status_code == 201, res.text
    return res.json()["id"]


FAKE_WEBM = b"\x1a\x45\xdf\xa3" + b"\x00" * 4000
