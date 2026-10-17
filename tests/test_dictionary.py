from __future__ import annotations

from fastapi.testclient import TestClient

from app.providers.factory import Providers
from tests.conftest import FAKE_WEBM


def test_lookup_is_cached(client: TestClient, providers: Providers) -> None:
    first = client.post("/api/dictionary", data={"query": "  Termin "})
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["query"] == "Termin" and body["cached"] is False and body["heard"] is None
    assert body["result"]["entries"][0]["de"] == "Termin"
    assert len(body["audio"]) == 2  # headword + one example
    calls = len(providers.llm.calls)

    again = client.post("/api/dictionary", data={"query": "Termin"}).json()
    assert again["cached"] is True and again["key"] == body["key"]
    assert len(providers.llm.calls) == calls  # served from the database


def test_spoken_lookup_detects_the_language(client: TestClient, providers: Providers) -> None:
    res = client.post("/api/dictionary", files={"audio": ("word.webm", FAKE_WEBM, "audio/webm")})
    assert res.status_code == 200, res.text
    assert res.json()["heard"] == providers.stt.text
    assert providers.stt.languages[-1] is None  # no language forced: French works too


def test_dictionary_audio(client: TestClient, providers: Providers) -> None:
    body = client.post("/api/dictionary", data={"query": "Termin"}).json()
    audio = client.get(body["audio"][1])
    assert audio.status_code == 200 and audio.headers["content-type"] == "audio/mpeg"
    assert client.get(f"/api/dictionary/{body['key']}/audio?i=9").status_code == 404
    assert client.get("/api/dictionary/not-a-key/audio").status_code == 422


def test_lookup_input_validation(client: TestClient) -> None:
    assert client.post("/api/dictionary").status_code == 400
    both = client.post(
        "/api/dictionary",
        data={"query": "Termin"},
        files={"audio": ("w.webm", FAKE_WEBM, "audio/webm")},
    )
    assert both.status_code == 400
    assert client.post("/api/dictionary", data={"query": " ?! "}).status_code == 400
