"""The learner's context, rendered as Markdown files they can read and download.

These files show exactly what the coach knows and uses: the profile, the latest
evaluation, what to work on next, the rules to know, the coach's memory, the history,
and the answers saved since the last evaluation. They are generated on request from
the database, so they are always current. The UI is in French, so are the headings;
the coach's own texts are in the learner's explanation language.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

from app.core.clock import as_utc
from app.db.tables import EvaluationRow, ProfileRow, TurnRow
from app.domain.models import CUSTOM_EXAM, CUSTOM_PREFIX, EXAM_NAMES, DailyEvaluation
from app.services import progress
from app.services.prompts import CRITERIA_NAMES

LANG_LABELS = {"fr": "français", "ar": "arabe", "en": "anglais"}
KIND_LABELS = {"daily": "évaluation quotidienne", "placement": "test de niveau"}
MODE_LABELS = {"voice": "à l'oral", "text": "à l'écrit"}
CONFIDENCE_LABELS = {"low": "faible", "medium": "moyenne", "high": "élevée"}
ERROR_LABELS = {
    "grammar": "grammaire",
    "word_order": "ordre des mots",
    "vocabulary": "vocabulaire",
    "verb": "verbe",
    "article": "article",
    "case": "cas",
    "preposition": "préposition",
    "register": "Sie / du",
    "spelling": "orthographe",
}


def _num(value: float | None, digits: int = 1) -> str:
    return "?" if value is None else f"{value:.{digits}f}".replace(".", ",")


def _when(value: datetime, tz: timezone) -> str:
    return as_utc(value).astimezone(tz).strftime("%d/%m/%Y à %H:%M")


def _day(value: date) -> str:
    return value.strftime("%d/%m/%Y")


def _level(theta: float | None) -> str:
    return f"{progress.level_label(theta)} ({_num(theta)})"


def _file(name: str, title: str, updated: datetime | None, lines: list[str]) -> dict:
    return {
        "name": name,
        "title": title,
        "updated_at": as_utc(updated) if updated else None,
        "content": "\n".join(lines).strip() + "\n",
    }


def eta_text(eta: dict | None) -> str:
    if eta is None:
        return "pas encore estimable"
    if eta["basis"] == "reached":
        return "objectif atteint selon l'estimation actuelle"
    lo, hi = round(eta["weeks_min"]), round(eta["weeks_max"])
    span = f"{lo} semaines" if lo == hi else f"{lo} à {hi} semaines"
    basis = (
        "mesuré sur tes progrès réels"
        if eta["basis"] == "measured"
        else "estimation du coach, pas encore mesurée"
    )
    return f"{span} ({basis})"


def render(
    *,
    profile: ProfileRow | None,
    last: EvaluationRow | None,
    judged: DailyEvaluation | None,
    eta: dict | None,
    history: list[EvaluationRow],
    pending: list[tuple[TurnRow, str, str]],
    pending_total: int,
    next_at: datetime | None,
    titles: dict[str, str],
    tz: timezone,
) -> list[dict]:
    target = profile.target_level if profile else "B1"
    updated = as_utc(last.created_at) if last else None
    return [
        _profile_file(profile, tz),
        _evaluation_file(last, judged, eta, target, tz),
        _next_steps_file(last, judged, titles),
        _know_file(last, judged),
        _memory_file(last, judged, tz),
        _history_file(history, target, tz),
        _pending_file(pending, pending_total, next_at, titles, updated, tz),
    ]


def _profile_file(profile: ProfileRow | None, tz: timezone) -> dict:
    lines = ["# Mon profil", ""]
    if profile is None:
        lines += [
            "Pas encore de profil. Crée-le dans « Mon profil » pour que le coach s'adapte à toi."
        ]
        return _file("profil.md", "Profil", None, lines)
    exam = EXAM_NAMES.get(profile.target_exam, profile.target_exam)
    exam_date = _day(profile.exam_date) if profile.exam_date else "pas encore fixée"
    lines += [
        f"- **Objectif :** {exam} {profile.target_level}",
        f"- **Date de l'examen :** {exam_date}",
        f"- **Ausbildung visée :** {profile.ausbildung_field or 'non précisée'}",
        f"- **Centres d'intérêt :** {profile.interests or 'non précisés'}",
        f"- **Explications en :** {LANG_LABELS.get(profile.explain_lang, profile.explain_lang)}",
        f"- **Pratique visée :** {profile.weekly_goal_min} minutes par semaine",
    ]
    if profile.placement_done_at:
        lines.append(
            f"- **Test de niveau :** {profile.placement_level or '?'} "
            f"(passé le {_when(profile.placement_done_at, tz)})"
        )
    else:
        lines.append("- **Test de niveau :** pas encore passé")
    lines += ["", "_Tu peux modifier ces informations dans « Mon profil »._"]
    return _file("profil.md", "Profil", profile.updated_at, lines)


def _evaluation_file(
    last: EvaluationRow | None,
    judged: DailyEvaluation | None,
    eta: dict | None,
    target: str,
    tz: timezone,
) -> dict:
    lines = ["# Mon niveau", ""]
    if last is None or judged is None:
        lines += [
            "Pas encore d'évaluation. Ton coach évalue tes réponses une fois par jour : "
            "pratique quelques situations (ou passe le test de niveau) "
            "et ton niveau apparaîtra ici."
        ]
        return _file("evaluation.md", "Niveau", None, lines)

    lines += [
        f"{KIND_LABELS.get(last.kind, last.kind).capitalize()} du {_when(last.created_at, tz)}, "
        f"sur {last.answers_count} réponses. Confiance : "
        f"{CONFIDENCE_LABELS.get(judged.confidence, judged.confidence)}.",
        "",
        f"## Niveau estimé : {_level(last.theta)}",
        "",
        f"- **Objectif {target} :** {progress.readiness_pct(last.theta, target)} % du chemin",
    ]
    if last.interview_theta is not None:
        lines.append(
            f"- **Entretien d'Ausbildung :** {_level(last.interview_theta)}, "
            f"{progress.readiness_pct(last.interview_theta, target)} % du chemin vers {target}"
        )
    lines += [f"- **Temps estimé :** {eta_text(eta)}", "", "## Par critère", ""]
    for name, value in last.criteria.items():
        label = CRITERIA_NAMES.get(name, name).capitalize()
        comment = f" : {value['comment']}" if value.get("comment") else ""
        lines.append(f"- **{label}** {_level(value.get('level'))}{comment}")
    lines += ["", "## Bilan", "", judged.summary]
    if judged.progress_note:
        lines += ["", judged.progress_note]
    if judged.strengths:
        lines += ["", "## Points forts", ""] + [f"- {s}" for s in judged.strengths]
    lines += ["", "## Mesures de la période", ""] + _fact_lines(last.facts)
    lines += [
        "",
        "_Comment c'est calculé : chaque jour, le coach juge tes nouvelles réponses ; ce jugement "
        "est mélangé avec ton niveau précédent (plus il y a de réponses, plus il compte). "
        "Échelle : A1 = 1, A2 = 2, B1 = 3, B2 = 4 ; « A2- » veut dire presque A2, "
        "« A2+ » un A2 bien avancé._",
    ]
    return _file("evaluation.md", "Niveau", last.created_at, lines)


def _fact_lines(facts: dict) -> list[str]:
    text, errors, speech = facts.get("text", {}), facts.get("errors", {}), facts.get("speech", {})
    by_type = ", ".join(
        f"{ERROR_LABELS.get(k, k)} {v}" for k, v in (errors.get("by_type") or {}).items()
    )
    lines = [
        f"- Réponses : {text.get('answers', 0)}, {text.get('words', 0)} mots "
        f"({_num(text.get('words_per_answer'))} par réponse)",
        f"- Subordonnées : {_num(text.get('subordinate_clauses_per_100w'))} pour 100 mots ; "
        f"connecteurs : {_num(text.get('connectors_per_100w'))} pour 100 mots ; "
        f"Konjunktiv II : {text.get('konjunktiv2_uses', 0)}",
        f"- Variété du vocabulaire : {_num(text.get('lexical_variety'), 2)} (de 0 à 1)",
        f"- Corrections : {errors.get('errors', 0)} "
        f"({_num(errors.get('errors_per_100w'))} pour 100 mots)"
        + (f", dont {by_type}" if by_type else ""),
        f"- Réponses sans faute : {errors.get('answers_without_error', 0)}",
    ]
    for r in errors.get("repeated") or []:
        lines.append(f"- Erreur répétée ({r['count']} fois) : ~~{r['wrong']}~~ → {r['right']}")
    if speech.get("voice_answers"):
        pauses = round((speech.get("avg_pause_ratio") or 0) * 100)
        lines.append(
            f"- À l'oral : {speech['voice_answers']} réponses, "
            f"{_num(speech.get('minutes_spoken'))} min, "
            f"{speech.get('avg_wpm') or '?'} mots/min, pauses {pauses} % du temps, "
            f"hésitations {_num(speech.get('fillers_per_100w'))} pour 100 mots, "
            f"clarté {_num(speech.get('avg_confidence'), 2)} (de 0 à 1)"
        )
    else:
        lines.append("- À l'oral : aucune réponse orale dans cette période")
    lines.append(f"- Temps de pratique estimé : {round(facts.get('practice_minutes', 0))} min")
    return lines


def _next_steps_file(
    last: EvaluationRow | None, judged: DailyEvaluation | None, titles: dict[str, str]
) -> dict:
    lines = ["# Prochaines étapes", ""]
    if judged is None:
        lines += ["Ton coach te proposera ici quoi travailler après ta première évaluation."]
        return _file("prochaines-etapes.md", "Prochaines étapes", None, lines)
    if judged.message:
        lines += [f"> {judged.message}", ""]
    for i, item in enumerate(judged.focus_next, 1):
        lines += [f"## {i}. {item.title}", ""]
        if item.why:
            lines += [item.why, ""]
        if item.how:
            lines += [f"**Comment :** {item.how}", ""]
        if item.scenario_id in titles:
            lines += [f"**Situation conseillée :** {titles[item.scenario_id]}", ""]
    return _file(
        "prochaines-etapes.md", "Prochaines étapes", last.created_at if last else None, lines
    )


def _know_file(last: EvaluationRow | None, judged: DailyEvaluation | None) -> dict:
    lines = ["# À savoir", ""]
    if judged is None or not (judged.need_to_know or judged.vocabulary):
        lines += [
            "Les règles et les mots importants pour toi apparaîtront ici après une évaluation."
        ]
        return _file("a-savoir.md", "À savoir", None, lines)
    for item in judged.need_to_know:
        lines += [f"## {item.topic}", ""]
        if item.rule:
            lines += [item.rule, ""]
        if item.wrong:
            lines.append(f"- ~~{item.wrong}~~")
        if item.right:
            lines.append(f"- **{item.right}**")
        lines.append("")
    if judged.vocabulary:
        lines += ["## Vocabulaire à apprendre", ""]
        lines += [f"- **{v.de}** : {v.meaning}" for v in judged.vocabulary]
    lines += ["", "_Ces règles et ces mots sont aussi dans « Réviser »._"]
    return _file("a-savoir.md", "À savoir", last.created_at if last else None, lines)


def _memory_file(last: EvaluationRow | None, judged: DailyEvaluation | None, tz: timezone) -> dict:
    lines = ["# Mémoire du coach", ""]
    if judged is None or not judged.coach_notes:
        lines += ["Ton coach n'a encore rien noté sur toi."]
        return _file("memoire-du-coach.md", "Mémoire du coach", None, lines)
    lines += [
        "Ce que ton coach retient de toi. Le tuteur s'en sert dans chaque conversation "
        "pour adapter ses questions.",
        "",
        judged.coach_notes,
        "",
        f"_Mise à jour le {_when(last.created_at, tz)}._" if last else "",
    ]
    return _file(
        "memoire-du-coach.md", "Mémoire du coach", last.created_at if last else None, lines
    )


def _history_file(history: list[EvaluationRow], target: str, tz: timezone) -> dict:
    lines = ["# Historique", ""]
    if not history:
        lines += ["Aucune évaluation pour l'instant."]
        return _file("historique.md", "Historique", None, lines)
    for e in reversed(history):
        lines.append(
            f"- **{_when(e.created_at, tz)}** · {KIND_LABELS.get(e.kind, e.kind)} · "
            f"{_level(e.theta)} · {progress.readiness_pct(e.theta, target)} % vers {target} · "
            f"{e.answers_count} réponses · {round(e.practice_minutes)} min"
        )
    return _file("historique.md", "Historique", history[-1].created_at, lines)


def _title(titles: dict[str, str], scenario_id: str) -> str:
    if scenario_id.startswith(CUSTOM_PREFIX):
        return CUSTOM_EXAM  # a situation the learner described
    return titles.get(scenario_id, scenario_id)


def _pending_file(
    pending: list[tuple[TurnRow, str, str]],
    total: int,
    next_at: datetime | None,
    titles: dict[str, str],
    updated: datetime | None,
    tz: timezone,
) -> dict:
    lines = ["# Réponses en attente", ""]
    if total == 0:
        lines += [
            "Aucune nouvelle réponse depuis la dernière évaluation. "
            "La prochaine évaluation aura lieu après ta prochaine pratique."
        ]
        return _file("reponses-en-attente.md", "En attente", updated, lines)
    when = _when(next_at, tz) if next_at else "bientôt"
    lines += [
        f"{total} réponse(s) enregistrée(s) depuis la dernière évaluation. "
        f"Prochaine évaluation : à partir du {when}.",
        "",
    ]
    for turn, scenario_id, level in reversed(pending):
        fb = turn.feedback or {}
        n_errors = len((fb.get("correction") or {}).get("errors") or [])
        label = f"{n_errors} correction(s)" if n_errors else "sans faute"
        lines.append(
            f"- {_when(turn.created_at, tz)} · {_title(titles, scenario_id)} ({level}) · "
            f"{MODE_LABELS.get(turn.input_mode or 'text', '')} · « {turn.learner_text} » · {label}"
        )
    if total > len(pending):
        lines += ["", f"_… et {total - len(pending)} réponse(s) plus ancienne(s)._"]
    return _file(
        "reponses-en-attente.md",
        "En attente",
        pending[-1][0].created_at if pending else updated,
        lines,
    )
