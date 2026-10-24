"""Situations described by the learner: propose, revise, practise, practise again."""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient

from app.providers.factory import Providers
from tests.conftest import FAKE_WEBM


def _calls(providers: Providers, task: str) -> list:
    return [c for c in providers.llm.calls if f"TASK: {task}" in c[0].content]


def _propose(client: TestClient, description: str = "Je veux appeler mon médecin.", **extra):
    res = client.post(
        "/api/custom-scenarios",
        data={"description": description, "level": "A2", "explain_lang": "fr", **extra},
    )
    assert res.status_code == 201, res.text
    return res.json()


def _start(client: TestClient, scenario_id: str, key: str | None = None):
    res = client.post(
        f"/api/custom-scenarios/{scenario_id}/start",
        headers={"Idempotency-Key": key or str(uuid.uuid4())},
    )
    assert res.status_code == 201, res.text
    return res.json()


def test_propose_returns_a_title_and_a_description(
    client: TestClient, providers: Providers
) -> None:
    body = _propose(client)
    assert body["title"] == "Termin beim Arzt"
    assert "Je veux appeler mon médecin." in body["description"]
    assert body["level"] == "A2" and body["revisions_left"] == 5
    assert body["practice_count"] == 0 and body["heard"] is None
    assert len(_calls(providers, "SCENARIO_PROPOSAL")) == 1
    assert _calls(providers, "SCENARIO_SPEC") == []  # the role-play waits for the start

    saved = client.get("/api/custom-scenarios").json()
    assert [s["id"] for s in saved] == [body["id"]]


def test_revise_changes_the_proposal_until_the_limit(
    client: TestClient, providers: Providers
) -> None:
    sid = _propose(client)["id"]
    revised = client.post(
        f"/api/custom-scenarios/{sid}/revise", data={"instruction": "plutôt chez le dentiste"}
    )
    assert revised.status_code == 200, revised.text
    body = revised.json()
    assert "plutôt chez le dentiste" in body["description"]
    assert body["revisions_left"] == 4
    # The revision sees the current proposal and the change request.
    last = _calls(providers, "SCENARIO_PROPOSAL")[-1]
    assert last[-2].role == "assistant" and "Termin beim Arzt" in last[-2].content

    for _ in range(4):
        url = f"/api/custom-scenarios/{sid}/revise"
        assert client.post(url, data={"instruction": "encore"}).status_code == 200
    refused = client.post(f"/api/custom-scenarios/{sid}/revise", data={"instruction": "encore"})
    assert refused.status_code == 400


def test_start_expands_once_then_replays_for_free(client: TestClient, providers: Providers) -> None:
    sid = _propose(client)["id"]
    session = _start(client, sid, key="first")
    assert session["scenario_title"] == "Termin beim Arzt"
    assert session["exam"] == "Situation personnalisée" and session["level"] == "A2"
    assert session["turns"][0]["tutor_text"] == "Guten Tag! Was kann ich für Sie tun?"
    assert len(_calls(providers, "SCENARIO_SPEC")) == 1

    # A retry with the same key returns the same session.
    assert _start(client, sid, key="first")["id"] == session["id"]

    calls = len(providers.llm.calls)
    again = _start(client, sid, key="second")
    assert again["id"] != session["id"]
    assert len(providers.llm.calls) == calls  # the stored role-play is reused
    saved = client.get(f"/api/custom-scenarios/{sid}").json()
    assert saved["practice_count"] == 2 and saved["last_practiced_at"]


def test_custom_session_runs_like_any_other(client: TestClient, providers: Providers) -> None:
    sid = _propose(client)["id"]
    session = _start(client, sid)
    turn = client.post(
        f"/api/sessions/{session['id']}/turns", data={"text": "Ich habe 24 Jahre alt."}
    )
    assert turn.status_code == 201, turn.text
    system = providers.llm.calls[-1][0].content
    assert "A friendly receptionist (demo partner)" in system
    assert "Wie ist Ihr Name, bitte?" in system  # the generated question ideas
    assert turn.json()["feedback"]["correction"]["has_errors"] is True

    listed = client.get("/api/sessions").json()
    assert listed[0]["scenario_title"] == "Termin beim Arzt"
    assert client.post(f"/api/sessions/{session['id']}/finish").status_code == 200


def test_revision_after_practice_regenerates_the_role_play(
    client: TestClient, providers: Providers
) -> None:
    sid = _propose(client)["id"]
    first = _start(client, sid)
    client.post(f"/api/custom-scenarios/{sid}/revise", data={"instruction": "au téléphone"})
    second = _start(client, sid)
    assert len(_calls(providers, "SCENARIO_SPEC")) == 2
    assert second["scenario_title"] == "Termin beim Arzt vereinbaren"
    # The past conversation keeps the scenario it ran.
    assert client.get(f"/api/sessions/{first['id']}").json()["scenario_title"] == "Termin beim Arzt"


def test_deleted_scenario_keeps_its_past_sessions(client: TestClient) -> None:
    sid = _propose(client)["id"]
    session = _start(client, sid)
    assert client.delete(f"/api/custom-scenarios/{sid}").status_code == 204
    assert client.get("/api/custom-scenarios").json() == []
    assert client.get(f"/api/custom-scenarios/{sid}").status_code == 404
    reopened = client.get(f"/api/sessions/{session['id']}")
    assert reopened.status_code == 200 and reopened.json()["scenario_title"] == "Termin beim Arzt"


def test_spoken_description_detects_the_language(client: TestClient, providers: Providers) -> None:
    res = client.post(
        "/api/custom-scenarios",
        data={"level": "B1", "explain_lang": "ar"},
        files={"audio": ("d.webm", FAKE_WEBM, "audio/webm")},
    )
    assert res.status_code == 201, res.text
    assert res.json()["heard"] == providers.stt.text
    assert providers.stt.languages[-1] is None  # French or Arabic descriptions work


def test_base_scenario_is_personalised(client: TestClient, providers: Providers) -> None:
    body = _propose(client, description="", base_scenario_id="vorstellungsgespraech")
    assert body["base_scenario_id"] == "vorstellungsgespraech"
    system = _calls(providers, "SCENARIO_PROPOSAL")[-1][0].content
    assert "BASE SITUATION" in system
    _start(client, body["id"])
    assert "BASE SITUATION" in _calls(providers, "SCENARIO_SPEC")[-1][0].content


def test_input_validation_and_ownership(client: TestClient) -> None:
    empty = client.post("/api/custom-scenarios", data={"level": "A1", "description": "  "})
    assert empty.status_code == 400
    unknown = client.post("/api/custom-scenarios", data={"level": "A1", "base_scenario_id": "nope"})
    assert unknown.status_code == 404

    sid = _propose(client)["id"]
    stranger = {"X-Learner-Id": str(uuid.uuid4())}
    assert client.get(f"/api/custom-scenarios/{sid}", headers=stranger).status_code == 404
    assert client.post(f"/api/custom-scenarios/{sid}/start", headers=stranger).status_code == 404


def test_catalogue_scenarios_keep_their_static_opening(
    client: TestClient, providers: Providers
) -> None:
    res = client.post(
        "/api/sessions",
        json={"scenario_id": "sich-vorstellen", "level": "A1", "explain_lang": "fr"},
    )
    assert res.status_code == 201
    assert res.json()["turns"][0]["tutor_text"].startswith("Guten Tag! Willkommen zur Prüfung.")
    assert providers.llm.calls == []  # still zero LLM cost to start
