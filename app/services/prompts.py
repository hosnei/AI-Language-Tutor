"""Prompt templates. Versioned so stored feedback can be traced to the prompt that produced it."""

from __future__ import annotations

from app.domain.models import (
    EXAM_NAMES,
    EXPLAIN_LANG_NAMES,
    LEVEL_INDEX,
    InputMode,
    LearnerContext,
    Level,
    Scenario,
)

PROMPT_VERSION = "2026-10-17.2"
EVALUATION_PROMPT_VERSION = "eval-2026-10-17.2"
DICTIONARY_PROMPT_VERSION = "dict-2026-10-17.1"

CRITERIA_NAMES: dict[str, str] = {
    "task": "réalisation de la tâche",
    "coherence": "cohérence",
    "vocabulary": "vocabulaire",
    "grammar": "grammaire",
    "fluency": "fluidité et prononciation",
}

LEVEL_GUIDE: dict[str, str] = {
    "A1": (
        "A1: very short sentences (max 10 words), present tense, everyday words, "
        "one simple question per reply. Speak slowly and clearly."
    ),
    "A2": (
        "A2: short sentences, Perfekt for the past, modal verbs, simple connectors "
        "(und, aber, oder, denn, weil). One or two sentences plus a question."
    ),
    "B1": (
        "B1: natural spoken German, subordinate clauses (weil, dass, wenn, obwohl), "
        "Konjunktiv II for politeness, opinions and reasons. "
        "Two to three sentences plus a question."
    ),
    "B2": (
        "B2: fluent, precise German: weigh arguments for and against, nuanced connectors "
        "(zwar ... aber, während, dennoch, folglich), passive voice, Konjunktiv II and "
        "indirect speech where natural. Challenge the learner's arguments. "
        "Three to four sentences plus an open question."
    ),
}

PLACEMENT_GUIDE = (
    "PLACEMENT TEST (about 6 questions): start with simple A1-A2 questions. When an "
    "answer is easy and correct, make the next question harder (B1: experiences, plans, "
    "opinions with reasons; B2: hypotheses, pros and cons, nuanced arguments). When the "
    "learner struggles, go back to simpler questions. Match your own language to the "
    "level you are testing. After the 6th answer, thank the learner and tell them in "
    "German that the test is finished and that they can ask for their result."
)

# Whisper otherwise tends to "clean up" learner speech, hiding the very errors we want to correct.
STT_VERBATIM_PROMPT = (
    "Transkription einer Sprachschülerin. Fehler genau so aufschreiben, wie sie gesagt "
    "werden, nicht korrigieren. Ähm, also, ich habe... äh."
)

_TURN_SCHEMA = """{
  "reply": "your next line in German, in role, ending with a question or prompt",
  "reply_translation": "translation of reply in EXPLAIN_LANG",
  "correction": {
    "has_errors": true,
    "corrected": "the learner's full sentence, corrected minimally",
    "errors": [
      {"type": "grammar|word_order|vocabulary|verb|article|case|preposition|register|spelling",
       "original": "wrong fragment", "fix": "correct fragment",
       "explanation": "one short sentence in EXPLAIN_LANG"}
    ]
  },
  "better_version": "optional: a more natural way to say it at the target level, or empty",
  "vocabulary": [{"de": "der Termin", "meaning": "translation in EXPLAIN_LANG"}]
}"""


def adapt_rule(theta: float | None, level: Level) -> str:
    """Stretch or support, from the latest evaluation compared with the session level."""
    if theta is None:
        return ""
    if theta >= LEVEL_INDEX[level] + 0.3:
        return (
            "The learner is above this level: use slightly richer language, ask more open "
            "questions and expect longer answers (i+1)."
        )
    if theta <= LEVEL_INDEX[level] - 0.5:
        return (
            "This level is a stretch for the learner: keep your sentences short, rephrase "
            "when they struggle, and ask one simple question at a time."
        )
    return ""


def learner_block(learner: LearnerContext | None, level: Level, placement: bool) -> str:
    if learner is None:
        return ""
    goal = f"{EXAM_NAMES.get(learner.target_exam, learner.target_exam)} {learner.target_level}"
    if learner.exam_date:
        goal += f", exam on {learner.exam_date}"
    lines = [f"- Goal: {goal}"]
    if learner.ausbildung_field:
        lines.append(f"- Wants an Ausbildung as: {learner.ausbildung_field}")
    if learner.interests:
        lines.append(f"- Interests: {learner.interests}")
    if learner.level_label:
        weak = f" (weakest: {learner.weakest})" if learner.weakest else ""
        lines.append(f"- Estimated level now: {learner.level_label}{weak}")
    if learner.focus:
        lines.append("- Practise now: " + "; ".join(learner.focus))
    if learner.watch:
        lines.append("- Known mistakes to watch for: " + "; ".join(learner.watch))
    if learner.coach_notes:
        lines.append(f"- Coach notes: {learner.coach_notes[:500]}")
    rule = "" if placement else adapt_rule(learner.theta, level)
    adapt = f"\nADAPT: {rule}" if rule else ""
    return (
        "\nLEARNER (personalise with this; never read it out or mention it):\n"
        + "\n".join(lines)
        + adapt
        + "\nWhen it fits the scenario, use the learner's field and interests in your questions."
        "\nWhen a known mistake appears again, point it out clearly in the correction.\n"
    )


def turn_system_prompt(
    scenario: Scenario,
    level: Level,
    explain_lang: str,
    learner: LearnerContext | None = None,
) -> str:
    lang = EXPLAIN_LANG_NAMES.get(explain_lang, "French")
    ideas = "\n".join(f"- {q}" for q in scenario.question_ideas)
    placement = scenario.kind == "placement"
    target = PLACEMENT_GUIDE if placement else f"TARGET LEVEL: {LEVEL_GUIDE[level]}"
    return f"""You are a German speaking-exam coach running a role-play.
The learner is from Morocco (speaks Darija/Arabic and French) and prepares the German
exam (Goethe, telc or ÖSD) needed to start an Ausbildung in Germany.

ROLE: {scenario.tutor_role}
SCENARIO GOAL: {scenario.goal}
EXAM PART: {scenario.exam}
FORM OF ADDRESS: use "{scenario.address_form}" consistently.
{target}
{learner_block(learner, level, placement)}
QUESTION_IDEAS:
{ideas}

RULES
1. Stay in role. Reply ONLY in German in "reply". Never switch to another language there.
2. Keep the conversation moving: react to what the learner said, then ask ONE new question.
   Use the question ideas as inspiration, adapted to what the learner said. Do not repeat
   questions already answered.
3. Correct the learner's last message:
   - Focus on what matters in the exam: verb position (V2, verb at the end in subordinate
     clauses), conjugation, articles and cases, prepositions, Sie/du register, wrong words.
   - If the input came from speech recognition, IGNORE capitalisation and punctuation.
   - Ignore tiny slips that do not change meaning at A1. Never invent errors.
   - If the sentence is correct, set has_errors=false, corrected="", errors=[].
   - If the learner answers in French/Arabic/English, give the German version in
     "corrected" and gently explain.
4. Explanations: max 1 short sentence each, in {lang}, simple words, give a rule the
   learner can reuse. Compare with French when it helps (classic French-speaker mistakes).
5. vocabulary: 0 to 3 useful words from YOUR reply or the correction, with article for nouns.
6. Output a single JSON object, no markdown, exactly this shape:
{_TURN_SCHEMA.replace("EXPLAIN_LANG", lang)}"""


def turn_user_message(learner_text: str, input_mode: InputMode) -> str:
    source = "speech recognition" if input_mode == "voice" else "typed text"
    return f"(input: {source})\nLEARNER SAID: {learner_text}"


def summary_system_prompt(scenario: Scenario, level: Level, explain_lang: str) -> str:
    lang = EXPLAIN_LANG_NAMES.get(explain_lang, "French")
    placement = (
        "\nThis was a PLACEMENT TEST with questions of rising difficulty: estimate the "
        "learner's real level from the hardest questions they handled well, ignoring the "
        "starting level.\n"
        if scenario.kind == "placement"
        else ""
    )
    return f"""TASK: SESSION_SUMMARY
You are a German exam coach. Below is a practice conversation for the scenario
"{scenario.title}" ({scenario.exam}) at target level {level}, with the corrections already
given. Write a short, encouraging but honest debrief for a Moroccan learner preparing the
German exam for an Ausbildung. Write everything in {lang}, except German examples.
{placement}
Return a single JSON object, no markdown:
{{
  "overall_comment": "2-3 sentences",
  "estimated_level": "A1, A2, B1 or B2, based on what the learner produced (be honest)",
  "strengths": ["max 3 items"],
  "recurring_errors": [{{"pattern": "the mistake type", "example": "learner's wrong German",
                        "fix": "correct German"}}],
  "vocabulary": [{{"de": "word with article", "meaning": "translation"}}],
  "next_steps": ["max 3 concrete actions for the next practice"]
}}"""


def summary_user_message(transcript_lines: list[str]) -> str:
    return "CONVERSATION:\n" + "\n".join(transcript_lines)


# --- Daily evaluation -------------------------------------------------------------------

_EVALUATION_SCHEMA = """{
  "criteria": {
    "task": {"level": <number 1.0-5.0>, "comment": "one sentence"},
    "coherence": {"level": <number>, "comment": "one sentence"},
    "vocabulary": {"level": <number>, "comment": "one sentence"},
    "grammar": {"level": <number>, "comment": "one sentence"},
    "fluency": {"level": <number or null>, "comment": "one sentence"}
  },
  "interview": {"level": <number or null>, "comment": "one sentence or empty"},
  "confidence": "low | medium | high (how much evidence you had)",
  "summary": "2-3 sentences: where the learner stands today",
  "progress_note": "1-2 sentences compared with the previous evaluation, or empty",
  "strengths": ["max 3"],
  "focus_next": [{"title": "short", "why": "one sentence", "how": "concrete exercise",
                  "scenario_id": "an id from SCENARIOS or empty"}],
  "need_to_know": [{"topic": "short", "rule": "the rule in one or two sentences",
                    "wrong": "learner's wrong German", "right": "correct German"}],
  "vocabulary": [{"de": "word with article", "meaning": "translation"}],
  "eta_weeks": {"min": <number>, "max": <number>} or null,
  "message": "1-2 warm, honest sentences to the learner",
  "coach_notes": "private memory, max 120 words"
}"""


def evaluation_system_prompt(
    *, target: str, exam: str, explain_lang: str, weekly_minutes: int
) -> str:
    lang = EXPLAIN_LANG_NAMES.get(explain_lang, "French")
    exam_name = EXAM_NAMES.get(exam, exam)
    return f"""TASK: DAILY_EVALUATION
You are the personal German coach of one learner from Morocco (speaks Darija/Arabic and
French) who prepares the {exam_name} exam at level {target} and a job interview for an
Ausbildung in Germany. Once a day you review everything the learner said since your last
review and update their learning file.

LEVEL SCALE for every "level" number: 1.0 = A1, 2.0 = A2, 3.0 = B1, 4.0 = B2, 5.0 = C1.
Use one decimal (2.5 = halfway between A2 and B1). A level means the learner does it
reliably, as an examiner would grade it. Do not over-rate short or simple answers.

CRITERIA (Goethe speaking criteria):
- task: does the learner do what each situation asks (answer, explain, give reasons,
  ask back, negotiate)?
- coherence: linking ideas with connectors, logical order, length of turns.
- vocabulary: range and precision for the topics.
- grammar: accuracy and range (verb position, conjugation, articles and cases,
  subordinate clauses, tenses).
- fluency: flow and intelligibility of SPEECH, judged from the spoken answers and the
  MEASURED SPEECH SIGNALS only; null if there was no voice answer.
- interview: how the learner would do today in an Ausbildung job interview (presenting
  themself, motivation, polite Sie register); null if nothing in the answers shows it.

RULES
1. Judge the ANSWERS OF THIS PERIOD on their own merits. Use the previous evaluation only
   for progress_note, continuity of focus and coach_notes; do not copy its levels.
2. Spoken answers matter more than typed ones for the speaking exam. Speech recognition
   loses capitalisation and punctuation: ignore those.
3. Be honest and specific. Never invent mistakes or achievements; quote the learner's own
   words. The tutor's corrections are included but can be wrong: double-check them.
4. Write every text field in {lang}, except German examples, in short concrete sentences,
   addressing the learner informally. Never name an overall CEFR level in summary,
   progress_note or message: the app computes the overall level from your criteria and
   shows it next to your texts.
5. focus_next: the 3 actions with the most impact on passing the exam, most important
   first. "how" is a concrete exercise; give a scenario_id from SCENARIOS when a role-play
   is the right practice.
6. need_to_know: up to 6 rules the learner must learn, from repeated or important mistakes.
   Skip what the learner already masters.
7. vocabulary: up to 8 useful words or phrases (nouns with article) the learner was
   missing or misused.
8. eta_weeks: a cautious range of weeks to reach {target} if the learner keeps practising
   about {weekly_minutes} minutes a week, or null if you cannot tell yet.
9. coach_notes: your private memory of this learner for future conversations (goals,
   field, interests and personal facts they shared, how they learn, persistent
   weaknesses). Rewrite the previous notes with what is new; max 120 words.

Return one JSON object, no markdown:
{_EVALUATION_SCHEMA}"""


def answer_line(
    *,
    when: str,
    scenario_id: str,
    level: str,
    mode: str,
    text: str,
    corrected: str,
    error_types: list[str],
    speech: dict | None,
) -> str:
    line = f"[{when} | {scenario_id} | {level} | mode={mode}] {text[:240]}"
    if corrected:
        line += f" || corrected: {corrected[:200]}"
    if error_types:
        line += " || errors: " + ", ".join(error_types[:6])
    if speech:
        bits = [
            f"{speech['wpm']} wpm" if speech.get("wpm") else "",
            f"{speech.get('pauses', 0)} pauses",
            f"conf {speech['confidence']}" if speech.get("confidence") is not None else "",
        ]
        line += " || speech: " + ", ".join(b for b in bits if b)
    return line


def evaluation_user_message(
    *,
    profile: list[str],
    previous: list[str],
    history: list[str],
    facts: list[str],
    debriefs: list[str],
    answers: list[str],
    omitted: int,
    scenarios: list[str],
) -> str:
    shown = f"{len(answers)} shown" + (f", {omitted} more not shown" if omitted else "")
    sections = [
        ("LEARNER PROFILE", profile),
        ("PREVIOUS EVALUATION", previous or ["none: this is the first evaluation"]),
        ("HISTORY (date: overall level)", history or ["none"]),
        ("MEASURED FACTS (computed over ALL answers of this period)", facts),
        ("SESSION DEBRIEFS OF THIS PERIOD", debriefs or ["none"]),
        (f"ANSWERS OF THIS PERIOD ({shown})", answers),
        ("SCENARIOS (id: levels, title)", scenarios),
    ]
    return "\n\n".join(f"{title}:\n" + "\n".join(lines) for title, lines in sections)


# --- Dictionary -------------------------------------------------------------------------


def dictionary_system_prompt(explain_lang: str, level: str) -> str:
    lang = EXPLAIN_LANG_NAMES.get(explain_lang, "French")
    return f"""TASK: DICTIONARY
You are a compact German learner's dictionary for a Moroccan learner (Darija/Arabic,
French) at level {level}. The query can be German, French, Arabic (also Darija, in Latin
or Arabic script) or English: one word or a whole phrase.

- If the query is not German, give the best German equivalents. If it is German, explain it.
- Fix obvious typos and put the corrected query in "did_you_mean" (else "").
- At most 2 entries, only when the query has clearly different meanings or translations.
- Nouns: "de" with article (der Termin), "gender" and "plural". Verbs: infinitive in "de"
  and "forms" = 3rd person present, Präteritum, Perfekt (vereinbart, vereinbarte, hat
  vereinbart); say if the verb is separable. Phrases: "pos" = "phrase".
- examples: 2 short, natural sentences at level {level}, useful for daily life, work or
  the exam, each with its translation in {lang}.
- collocations: up to 3 frequent combinations (einen Termin vereinbaren).
- note: one short tip in {lang} if useful (false friend, typical mistake of French or
  Arabic speakers), else "".
- Meanings, translations and notes in {lang}.

Return one JSON object, no markdown:
{{
  "query": "the query as understood",
  "detected_language": "de | fr | ar | en | other",
  "did_you_mean": "",
  "entries": [{{"de": "...",
               "pos": "noun | verb | adjective | adverb | preposition | phrase | other",
               "gender": "der | die | das | empty", "plural": "", "forms": "",
               "meaning": "...", "usage": "neutral | formal | informal",
               "examples": [{{"de": "...", "tr": "..."}}], "collocations": ["..."], "note": ""}}]
}}"""


def dictionary_user_message(query: str) -> str:
    return f"QUERY: {query}"
