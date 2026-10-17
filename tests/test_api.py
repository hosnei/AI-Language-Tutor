from __future__ import annotations

import uuid

from fastapi.testclient import TestClient

from tests.conftest import FAKE_WEBM


def test_health_and_readiness(client: TestClient) -> None:
    assert client.get("/healthz").json() == {"status": "ok"}
    ready = client.get("/readyz").json()
    assert ready["status"] == "ready"
    assert ready["llm"] == "fake"


def test_config_reports_demo_mode(client: TestClient) -> None:
    cfg = client.get("/api/config").json()
    assert cfg["demo_mode"] is True
    assert cfg["tts_mode"] == "server"
    assert set(cfg["explain_langs"]) == {"fr", "ar", "en"}


def test_scenarios_filtered_by_level(client: TestClient) -> None:
    all_ids = {s["id"] for s in client.get("/api/scenarios").json()}
    b1_ids = {s["id"] for s in client.get("/api/scenarios?level=B1").json()}
    assert "praesentation" in b1_ids
    assert "fragen-karten" not in b1_ids
    assert b1_ids < all_ids


def test_index_page_served(client: TestClient) -> None:
    res = client.get("/")
    assert res.status_code == 200
    assert "Sprechstunde" in res.text


def test_requires_learner_id(client: TestClient) -> None:
    res = client.get("/api/sessions", headers={"X-Learner-Id": "not-a-uuid"})
    assert res.status_code == 400


def test_start_session_has_static_opening(client: TestClient, providers) -> None:
    res = client.post(
        "/api/sessions",
        json={"scenario_id": "sich-vorstellen", "level": "A1", "explain_lang": "ar"},
    )
    body = res.json()
    assert res.status_code == 201
    assert body["turns"][0]["tutor_text"].startswith("Guten Tag")
    assert body["turns"][0]["audio_url"].endswith("/audio")
    assert providers.llm.calls == []  # opening costs no LLM call


def test_level_not_offered_by_scenario(client: TestClient) -> None:
    res = client.post(
        "/api/sessions", json={"scenario_id": "praesentation", "level": "A1", "explain_lang": "fr"}
    )
    assert res.status_code == 400


def test_unknown_scenario(client: TestClient) -> None:
    res = client.post("/api/sessions", json={"scenario_id": "nope", "level": "A1"})
    assert res.status_code == 404


def test_text_turn_returns_correction(client: TestClient, session_id: str) -> None:
    res = client.post(f"/api/sessions/{session_id}/turns", data={"text": "ich habe 24 Jahre alt"})
    assert res.status_code == 201, res.text
    turn = res.json()
    assert turn["idx"] == 1
    assert turn["input_mode"] == "text"
    corr = turn["feedback"]["correction"]
    assert corr["has_errors"] is True
    assert corr["corrected"] == "Ich bin 24 Jahre alt"
    assert "llm" in turn["timings_ms"]


def test_voice_turn_goes_through_stt(client: TestClient, session_id: str) -> None:
    res = client.post(
        f"/api/sessions/{session_id}/turns",
        files={"audio": ("answer.webm", FAKE_WEBM, "audio/webm;codecs=opus")},
    )
    assert res.status_code == 201, res.text
    turn = res.json()
    assert turn["input_mode"] == "voice"
    assert turn["learner_text"].startswith("Ich habe 24")
    assert {"stt", "llm"} <= set(turn["timings_ms"])
    assert len(turn["feedback"]["correction"]["errors"]) == 2


def test_audio_validation(client: TestClient, session_id: str) -> None:
    too_short = client.post(
        f"/api/sessions/{session_id}/turns", files={"audio": ("a.webm", b"x" * 10, "audio/webm")}
    )
    assert too_short.status_code == 422
    assert too_short.json()["error"]["code"] == "empty_transcript"

    wrong_type = client.post(
        f"/api/sessions/{session_id}/turns", files={"audio": ("a.txt", FAKE_WEBM, "text/plain")}
    )
    assert wrong_type.status_code == 415


def test_exactly_one_of_text_or_audio(client: TestClient, session_id: str) -> None:
    assert client.post(f"/api/sessions/{session_id}/turns").status_code == 400
    both = client.post(
        f"/api/sessions/{session_id}/turns",
        data={"text": "Hallo"},
        files={"audio": ("a.webm", FAKE_WEBM, "audio/webm")},
    )
    assert both.status_code == 400


def test_idempotent_retry_does_not_duplicate(
    client: TestClient, session_id: str, providers
) -> None:
    headers = {"Idempotency-Key": "answer-1"}
    first = client.post(
        f"/api/sessions/{session_id}/turns", data={"text": "Ich heiße Housni."}, headers=headers
    )
    second = client.post(
        f"/api/sessions/{session_id}/turns", data={"text": "Ich heiße Housni."}, headers=headers
    )
    assert first.status_code == second.status_code == 201
    assert first.json()["id"] == second.json()["id"]
    assert len(providers.llm.calls) == 1
    turns = client.get(f"/api/sessions/{session_id}").json()["turns"]
    assert len(turns) == 2  # opening + one answer


def test_sessions_are_private_to_learner(client: TestClient, session_id: str) -> None:
    other = {"X-Learner-Id": str(uuid.uuid4())}
    assert client.get(f"/api/sessions/{session_id}", headers=other).status_code == 404
    assert client.get("/api/sessions", headers=other).json() == []
    assert len(client.get("/api/sessions").json()) == 1


def test_tutor_audio_is_cached(client: TestClient, session_id: str, providers) -> None:
    url = client.get(f"/api/sessions/{session_id}").json()["turns"][0]["audio_url"]
    a = client.get(url)
    b = client.get(url)
    assert a.status_code == b.status_code == 200
    assert a.headers["content-type"] == "audio/mpeg"
    assert a.content == b.content
    assert providers.tts.calls == 1


def test_history_is_sent_to_llm_in_order(client: TestClient, session_id: str, providers) -> None:
    for text in ["Ich heiße Housni.", "Ich komme aus Marokko.", "Ich wohne in Rabat."]:
        client.post(f"/api/sessions/{session_id}/turns", data={"text": text})
    last_call = providers.llm.calls[-1]
    assert last_call[0].role == "system"
    assert "QUESTION_IDEAS" in last_call[0].content
    contents = [m.content for m in last_call[1:]]
    assert contents[0].startswith("Guten Tag")  # opening line
    assert "Housni" in contents[1] and "Rabat" in contents[-1]


def test_finish_session_summary_is_idempotent(
    client: TestClient, session_id: str, providers
) -> None:
    client.post(f"/api/sessions/{session_id}/turns", data={"text": "ich habe 24 Jahre alt"})
    first = client.post(f"/api/sessions/{session_id}/finish")
    assert first.status_code == 200, first.text
    calls = len(providers.llm.calls)
    second = client.post(f"/api/sessions/{session_id}/finish")
    assert second.json() == first.json()
    assert len(providers.llm.calls) == calls  # served from storage

    session = client.get(f"/api/sessions/{session_id}").json()
    assert session["status"] == "finished"
    assert session["summary"]["estimated_level"] == "A1"

    late = client.post(f"/api/sessions/{session_id}/turns", data={"text": "Hallo"})
    assert late.status_code == 400


def test_finish_requires_an_answer(client: TestClient, session_id: str) -> None:
    assert client.post(f"/api/sessions/{session_id}/finish").status_code == 400


def test_rate_limit(settings, providers) -> None:
    from app.main import create_app

    settings.rate_limit_per_minute = 2
    with TestClient(create_app(settings, providers)) as c:
        c.headers["X-Learner-Id"] = str(uuid.uuid4())
        sid = c.post(
            "/api/sessions", json={"scenario_id": "sich-vorstellen", "level": "A1"}
        ).json()["id"]
        codes = [
            c.post(f"/api/sessions/{sid}/turns", data={"text": f"Satz {i}"}).status_code
            for i in range(3)
        ]
        assert codes[:2] == [201, 201]
        assert codes[2] == 429
        res = c.post(f"/api/sessions/{sid}/turns", data={"text": "noch einer"})
        assert int(res.headers["Retry-After"]) >= 1
