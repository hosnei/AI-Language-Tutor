"""The daily evaluation, the journey dashboard, the context files and the review cards."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.providers.factory import Providers
from app.providers.fake import FakeChat, FakeSTT, FakeTTS
from tests.conftest import answer

PROFILE = {
    "target_level": "B1",
    "target_exam": "goethe",
    "exam_date": "2027-03-15",
    "ausbildung_field": "Pflegefachmann",
    "interests": "Fußball, Kochen",
    "explain_lang": "fr",
    "weekly_goal_min": 150,
}


def _evaluation_calls(providers: Providers) -> list:
    return [c for c in providers.llm.calls if "TASK: DAILY_EVALUATION" in c[0].content]


def test_answers_wait_for_the_daily_evaluation(client: TestClient, providers: Providers) -> None:
    answer(client, texts=("Ich habe 24 Jahre alt.", "Ich komme von Marokko."))
    journey = client.get("/api/journey").json()
    assert journey["evaluation"] is None
    assert journey["pending_answers"] == 2
    assert journey["due_now"] is False and journey["evaluating"] is False
    assert journey["next_evaluation_at"] is not None  # 24 h after the first answer
    assert journey["stats"]["answers_7d"] == 2 and journey["stats"]["streak_days"] == 1
    assert _evaluation_calls(providers) == []  # no LLM cost per answer


def test_daily_evaluation_refreshes_the_context(
    instant_client: TestClient, providers: Providers
) -> None:
    client = instant_client
    client.put("/api/profile", json=PROFILE)
    answer(client, texts=("Ich habe 24 Jahre alt.", "Ich wohne in Rabat."), voice=True)

    first = client.get("/api/journey").json()
    assert first["evaluating"] is True  # scheduled after the response

    journey = client.get("/api/journey").json()
    evaluation = journey["evaluation"]
    assert evaluation is not None and journey["pending_answers"] == 0
    assert evaluation["level_label"] == "A1+" and evaluation["kind"] == "daily"
    assert evaluation["criteria"]["grammar"]["level"] == 1.5
    assert evaluation["weakest"] == "grammar"
    assert evaluation["readiness_pct"] == 0  # target B1 is still far
    assert evaluation["eta"] == {"weeks_min": 20, "weeks_max": 30, "basis": "coach"}
    assert evaluation["recommended"]["id"] == "sich-vorstellen"
    assert journey["timeline"][0]["theta"] == evaluation["theta"]
    assert journey["due_reviews"] == 2  # one rule + one word from the evaluation

    calls = _evaluation_calls(providers)
    assert len(calls) == 1
    prompt = calls[0][-1].content
    assert "Ich wohne in Rabat." in prompt and "speech: " in prompt  # saved speech signals
    assert "MEASURED SPEECH SIGNALS: voice answers 1" in prompt
    assert "Pflegefachmann" in prompt  # the profile is part of the context

    client.get("/api/journey")
    assert len(_evaluation_calls(providers)) == 1  # nothing new: no second evaluation


def test_corrected_texts_count_for_the_evaluation(
    instant_client: TestClient, providers: Providers
) -> None:
    client = instant_client
    res = client.post("/api/corrections", data={"text": "Ich habe 24 Jahre alt."})
    assert res.status_code == 201
    assert client.get("/api/journey").json()["evaluating"] is True  # corrections alone

    journey = client.get("/api/journey").json()
    assert journey["evaluation"] is not None and journey["pending_answers"] == 0
    prompt = _evaluation_calls(providers)[0][-1].content
    assert "CORRECTED TEXTS OF THIS PERIOD (1 shown)" in prompt
    assert "correction | - | mode=text] Ich habe 24 Jahre alt." in prompt
    assert "CORRECTED TEXTS: 1, words: 4" in prompt  # measured in code ("24" is no word)

    client.get("/api/journey")
    assert len(_evaluation_calls(providers)) == 1  # the period covered the text: no repeat

    # Answers and texts together: both pending, both in one evaluation.
    answer(client, texts=("Ich wohne in Rabat.",))
    client.post("/api/corrections", data={"text": "Ich komme von Marokko."})
    client.get("/api/journey")
    assert client.get("/api/journey").json()["pending_answers"] == 0
    prompt = _evaluation_calls(providers)[-1][-1].content
    assert "Ich wohne in Rabat." in prompt and "Ich komme von Marokko." in prompt


def test_tutor_uses_the_learner_context(instant_client: TestClient, providers: Providers) -> None:
    client = instant_client
    client.put("/api/profile", json=PROFILE)
    answer(client)
    client.get("/api/journey")  # runs the evaluation

    answer(client, scenario_id="vorstellungsgespraech", level="A2", texts=("Guten Tag!",))
    system = providers.llm.calls[-1][0].content
    assert "LEARNER (personalise" in system
    assert "Wants an Ausbildung as: Pflegefachmann" in system
    assert "Coach notes: Apprenant motivé" in system
    assert "Ich habe 24 Jahre alt. -> Ich bin 24 Jahre alt." in system  # known mistake


def test_placement_test_gives_a_first_evaluation_now(
    client: TestClient, providers: Providers
) -> None:
    client.put("/api/profile", json=PROFILE)
    sid = answer(client, scenario_id="einstufung", level="A2", texts=("Ich heiße Housni.",))
    assert "PLACEMENT TEST" in providers.llm.calls[-1][0].content

    assert client.post(f"/api/sessions/{sid}/finish").status_code == 200
    profile = client.get("/api/profile").json()
    assert profile["placement_level"] == "A1" and profile["placement_done_at"]

    journey = client.get("/api/journey").json()  # 24 h interval, yet evaluated already
    assert journey["placement_done"] is True
    assert journey["evaluation"]["kind"] == "placement"
    assert journey["pending_answers"] == 0


def test_context_files_are_always_readable(client: TestClient) -> None:
    files = {f["name"]: f for f in client.get("/api/context").json()["files"]}
    assert list(files) == [
        "profil.md",
        "evaluation.md",
        "prochaines-etapes.md",
        "a-savoir.md",
        "memoire-du-coach.md",
        "historique.md",
        "reponses-en-attente.md",
    ]
    assert "Pas encore de profil" in files["profil.md"]["content"]

    client.put("/api/profile", json=PROFILE)
    answer(client, texts=("Ich habe 24 Jahre alt.",))
    files = {f["name"]: f for f in client.get("/api/context?tz_offset=-60").json()["files"]}
    assert "Pflegefachmann" in files["profil.md"]["content"]
    assert "15/03/2027" in files["profil.md"]["content"]
    pending = files["reponses-en-attente.md"]["content"]
    assert "1 réponse(s) enregistrée(s)" in pending and "Ich habe 24 Jahre alt." in pending


def test_context_files_after_evaluation(instant_client: TestClient) -> None:
    client = instant_client
    answer(client)
    client.get("/api/journey")
    files = {f["name"]: f["content"] for f in client.get("/api/context").json()["files"]}
    assert "## Niveau estimé : A1+" in files["evaluation.md"]
    assert "Grammaire** A1+ (1,5) : Confusion haben / sein." in files["evaluation.md"]
    assert "L'âge avec « sein »" in files["prochaines-etapes.md"]
    assert "~~Ich habe 24 Jahre alt.~~" in files["a-savoir.md"]
    assert "Confond haben et sein" in files["memoire-du-coach.md"]
    assert "évaluation quotidienne" in files["historique.md"]
    assert "Aucune nouvelle réponse" in files["reponses-en-attente.md"]


def test_unusable_evaluation_keeps_answers_pending(settings, providers) -> None:
    from app.main import create_app

    class BrokenEvaluator(FakeChat):
        @staticmethod
        def _evaluation(user: str) -> dict:
            return {"summary": "no levels at all"}

    settings.evaluation_interval_hours = 0
    broken = Providers(stt=FakeSTT(), llm=BrokenEvaluator(), tts=FakeTTS())
    with TestClient(create_app(settings, broken)) as client:
        client.headers["X-Learner-Id"] = "7c8f6f8e-3c55-4b8e-9a43-1b2a3c4d5e6f"
        answer(client)
        client.get("/api/journey")
        journey = client.get("/api/journey").json()
        assert journey["evaluation"] is None
        assert journey["pending_answers"] == 1  # nothing lost: retried after a cooldown
        assert journey["due_now"] is False and journey["evaluating"] is False
        # One call (valid JSON, so no repair retry), and no new attempt on every page visit.
        assert len(_evaluation_calls(broken)) == 1


def test_review_cards(instant_client: TestClient) -> None:
    client = instant_client
    answer(client)
    client.get("/api/journey")

    due = client.get("/api/review").json()
    assert due["due"] == 2
    rule = next(c for c in due["cards"] if c["kind"] == "rule")
    assert rule["front"] == "Ich habe 24 Jahre alt." and rule["back"] == "Ich bin 24 Jahre alt."

    graded = client.post(f"/api/review/{rule['id']}", json={"grade": "good"}).json()
    assert graded["interval_days"] == 1.0
    assert client.get("/api/review").json()["due"] == 1

    word = client.post("/api/review/words", json={"de": "der Termin", "meaning": "le rendez-vous"})
    assert word.status_code == 201
    words = client.get("/api/review/cards?kind=word").json()["cards"]
    assert {w["front"] for w in words} == {"der Termin", "die Ausbildung"}

    assert client.delete(f"/api/review/{word.json()['id']}").status_code == 204
    assert client.post("/api/review/nope", json={"grade": "good"}).status_code == 404


def test_profile_validation(client: TestClient) -> None:
    assert client.get("/api/profile").json()["exists"] is False
    assert client.put("/api/profile", json={**PROFILE, "target_level": "C2"}).status_code == 422
    saved = client.put("/api/profile", json={**PROFILE, "interests": "  Fußball,   Kochen "})
    assert saved.json()["interests"] == "Fußball, Kochen"
    assert client.get("/api/profile").json()["exists"] is True


def test_b2_scenarios(client: TestClient) -> None:
    b2 = {s["id"] for s in client.get("/api/scenarios?level=B2").json()}
    assert {"b2-vortrag", "b2-diskussion", "vorstellungsgespraech"} <= b2
    res = client.post(
        "/api/sessions", json={"scenario_id": "b2-diskussion", "level": "B2", "explain_lang": "fr"}
    )
    assert res.status_code == 201
    assert "Diskussion" in res.json()["scenario_title"]
