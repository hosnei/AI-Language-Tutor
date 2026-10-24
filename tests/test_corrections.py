"""Corrections and notes: full correction of a typed or spoken text, kept as a note."""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient

from app.providers.factory import Providers
from tests.conftest import FAKE_WEBM

TEXT = "Ich habe 24 Jahre alt und ich komme von Marokko. Ich mache eine Pause."


def _correct(client: TestClient, text: str = TEXT, key: str | None = None) -> dict:
    res = client.post(
        "/api/corrections",
        data={"text": text},
        headers={"Idempotency-Key": key or str(uuid.uuid4())},
    )
    assert res.status_code == 201, res.text
    return res.json()


def test_text_gets_a_full_correction(client: TestClient, providers: Providers) -> None:
    body = _correct(client)
    result = body["result"]
    assert result["has_errors"] is True
    assert {e["fix"] for e in result["errors"]} == {"ich bin 24 Jahre alt", "ich komme aus Marokko"}
    assert result["corrected_text"].startswith("Ich bin 24 Jahre alt")
    assert result["expressions"][0]["better"] == "Ich mache kurz Pause"
    assert set(body["audio"]) == {"corrected", "improved"}
    assert body["input_mode"] == "text" and body["text"] == TEXT

    system = providers.llm.calls[-1][0].content
    assert "TASK: TEXT_CORRECTION" in system and "French" in system


def test_spoken_text_keeps_the_mistakes(client: TestClient, providers: Providers) -> None:
    res = client.post("/api/corrections", files={"audio": ("t.webm", FAKE_WEBM, "audio/webm")})
    assert res.status_code == 201, res.text
    assert res.json()["input_mode"] == "voice"
    assert providers.stt.languages[-1] == "de"  # verbatim German transcription
    assert "speech recognition" in providers.llm.calls[-1][-1].content


def test_retry_with_the_same_key_is_not_paid_twice(
    client: TestClient, providers: Providers
) -> None:
    first = _correct(client, key="k1")
    calls = len(providers.llm.calls)
    again = _correct(client, key="k1")
    assert again["id"] == first["id"]
    assert len(providers.llm.calls) == calls
    assert len(client.get("/api/corrections").json()) == 1


def test_too_long_text_is_rejected(client: TestClient, providers: Providers) -> None:
    res = client.post("/api/corrections", data={"text": "Wort " * 300})
    assert res.status_code == 400 and "trop long" in res.json()["error"]["message"]
    assert providers.llm.calls == []
    assert client.post("/api/corrections").status_code == 400


def test_notes_history_and_ownership(client: TestClient) -> None:
    first = _correct(client)
    _correct(client, text="Ich wohne in Rabat.")
    notes = client.get("/api/corrections").json()
    assert [n["excerpt"] for n in notes] == ["Ich wohne in Rabat.", TEXT]
    assert notes[1]["errors"] == 2

    assert client.get(f"/api/corrections/{first['id']}").json()["text"] == TEXT
    stranger = {"X-Learner-Id": str(uuid.uuid4())}
    assert client.get(f"/api/corrections/{first['id']}", headers=stranger).status_code == 404
    client.delete(f"/api/corrections/{first['id']}", headers=stranger)  # no effect
    assert len(client.get("/api/corrections").json()) == 2

    assert client.delete(f"/api/corrections/{first['id']}").status_code == 204
    assert client.get(f"/api/corrections/{first['id']}").status_code == 404


def test_mistakes_become_review_cards(client: TestClient) -> None:
    cid = _correct(client)["id"]
    card = client.post(f"/api/corrections/{cid}/review", json={"kind": "error", "index": 0})
    assert card.status_code == 201, card.text
    assert card.json()["kind"] == "rule" and card.json()["source"] == "correction"
    assert card.json()["back"] == "ich bin 24 Jahre alt"

    expression = client.post(
        f"/api/corrections/{cid}/review", json={"kind": "expression", "index": 0}
    )
    assert expression.json()["back"] == "Ich mache kurz Pause"
    assert client.get("/api/review").json()["due"] == 2

    missing = client.post(f"/api/corrections/{cid}/review", json={"kind": "error", "index": 9})
    assert missing.status_code == 404


def test_correction_audio(client: TestClient) -> None:
    body = _correct(client)
    audio = client.get(body["audio"]["improved"])
    assert audio.status_code == 200 and audio.headers["content-type"] == "audio/mpeg"
    bad = client.get(f"/api/corrections/{body['id']}/audio?part=text")
    assert bad.status_code == 422  # only the corrected and improved versions are spoken
