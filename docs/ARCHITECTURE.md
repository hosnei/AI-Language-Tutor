# Architecture

## Overview

```mermaid
flowchart LR
    subgraph Browser
        UI[UI: HTML + ES modules]
        MIC[MediaRecorder]
    end
    subgraph API[FastAPI app]
        R[Routes: thin HTTP layer]
        A[AuthService]
        S[ConversationService]
        P[ProfileService]
        E[EvaluationService]
        J[JourneyService]
        D[DictionaryService]
        V[ReviewService]
        C[TtsCache]
        RL[Rate limiters]
        LOOP[Evaluation loop]
    end
    subgraph Ports
        STT[SpeechToText]
        LLM[ChatModel]
        TTS[TextToSpeech]
    end
    DB[(SQLite / Postgres)]
    FS[(Audio cache: disk / object storage)]

    MIC --> UI --> R
    R --> RL
    R --> A
    R --> S
    R --> J
    R --> D
    R --> V
    S --> P
    S --> STT
    S --> LLM
    LOOP --> E
    J --> E
    E --> LLM
    E --> V
    D --> STT
    D --> LLM
    D --> C
    R --> C --> TTS
    C --> FS
    S & E & J & P & V & A & D --> DB
    STT -.-> Groq1[Groq Whisper]
    LLM -.-> Groq2[Groq / Ollama / OpenRouter]
    TTS -.-> Edge[Edge neural voices]
```

Layers depend inwards only: `api` → `services` → `providers/base` (ports) and `db`.
Concrete vendors are chosen in one place (`providers/factory.py`) from configuration.

## A turn, step by step

1. The browser records audio (webm/opus or mp4 on Safari) and posts it with an
   `Idempotency-Key` header, one key per answer.
2. Rate limit check per learner (token bucket). 429 with `Retry-After` when exceeded.
3. Upload read with a hard size cap, then type and length validation.
4. Per-session lock: one answer at a time per conversation, so history stays ordered.
5. Idempotency check: a retried request returns the stored turn (no second LLM bill).
6. STT with `language=de` and a verbatim prompt, so Whisper does not silently fix the
   learner's mistakes. Whisper's segment timings and confidence are turned into a few
   speech signals (words per minute, pauses, hesitations, clarity), because the audio
   itself is not kept. Pure arithmetic, no extra call.
7. Build the prompt: scenario, level guide, last N turns (bounded context window), and
   the LEARNER block: profile, latest evaluation, focus points, known mistakes, coach
   notes, plus a stretch or support rule when the learner is above or below the level.
8. LLM call in JSON mode, then validation against `TutorFeedback`. Invalid output gets one
   repair retry; if still invalid, a safe fallback reply is stored and flagged `degraded`.
9. Insert the turn (feedback and speech signals in the turn's JSON). `UNIQUE(session_id, idx)`
   and `UNIQUE(session_id, idempotency_key)` arbitrate any race that slips past the lock.
10. Return text immediately. Audio is a separate request
    (`GET .../turns/{id}/audio`), so the learner reads the reply while speech is
    synthesized.

Latency budget target (p95): STT under 0.8 s, LLM under 1.5 s, first audio byte under 1 s.
Per-stage timings are logged and returned in `timings_ms`; token usage is logged per LLM call.

## The learner's journey: a daily evaluation

Answers are **not** assessed one by one. During the day they are only saved. Once a day
one LLM call per learner looks at everything said since the last evaluation and refreshes
the learner's context. This keeps the cost per answer flat, and a judgement over a whole
day of speaking is far more reliable than one over a single sentence.

```mermaid
flowchart TB
    T[Answers saved all day<br/>text, corrections, speech signals] --> DUE{New answers and<br/>24 h since last evaluation?}
    DUE -- no --> W[Wait]
    DUE -- yes --> F[Facts measured in code<br/>over ALL pending answers]
    F --> Q[Prompt: profile, previous evaluation, history,<br/>facts, debriefs, sampled answers]
    Q --> L[One LLM call: DailyEvaluation JSON]
    L --> B[Blend with previous levels, compute θ,<br/>readiness and time-to-target in code]
    B --> S[(evaluations)]
    B --> RC[(review_cards)]
    S --> CTX[Context files, dashboard,<br/>LEARNER block of every turn]
```

**When it runs.** An evaluation is due when there are new answers and
`EVALUATION_INTERVAL_HOURS` (24) have passed since the last one (for a new learner, since
their first answer). Three triggers, all in the background:

- a loop in the app's lifespan, every `EVALUATION_CHECK_MINUTES` (30). It skips learners
  who answered in the last 10 minutes, so the evaluation's tokens do not slow a live
  conversation;
- opening the dashboard (`GET /api/journey` schedules it after the response);
- finishing the placement test (the first evaluation comes at once, not tomorrow).

A per-learner lock prevents double runs. A failed evaluation leaves the answers pending
and is retried after a 30-minute cooldown, never on every page visit.

**What the LLM sees.** The profile; the previous evaluation and the history (for progress
and continuity, not to copy levels); facts measured in code over all pending answers
(`services/metrics.py`: words per answer, subordinate clauses and connectors per 100 words,
Konjunktiv II, lexical variety (MATTR), errors per 100 words by type, repeated mistakes,
speech rate, pauses, hesitations, recognition confidence, practice time); session
debriefs; and up to `EVALUATION_MAX_ANSWERS` answers sampled evenly over the period. The
sample bound keeps one evaluation under the free tier's per-minute token limit.

**What it returns** (`DailyEvaluation`): a level per Goethe speaking criterion (task,
coherence, vocabulary, grammar, fluency) on the numeric CEFR scale (A1 = 1 … B2 = 4,
C1 = 5), an interview level, a confidence, a summary, a progress note, strengths, the
3 most useful next steps (with a scenario id), up to 6 rules to know (with the learner's
own wrong and right German), vocabulary to learn, an optional time estimate, a message,
and private coach notes (the memory reused in every conversation).

**What the code computes** (`services/progress.py`, pure and unit-tested):

- **Blending.** New level = previous + w × (today − previous), with w growing from 0.3
  (a handful of answers) to 0.8 (20+ answers). One bad or great day does not swing the
  estimate; a criterion without evidence today (fluency with no voice answer) keeps its
  previous value.
- **θ** = mean of the criteria; label by nearest level ("A2-" = almost A2, "A2+" =
  advanced A2).
- **Readiness** for target T = progress through the band below it: θ = T − 1 → 0 %,
  θ ≥ T → 100 %. The same for the interview track.
- **Time to target.** Once there are 3 evaluations over 7 days, a least-squares line of θ
  against cumulative practice hours gives the learner's own gain per hour; the remaining
  gap divided by that rate, at the learner's current weekly practice time, gives weeks
  (shown as a range). Before that, the coach's estimate is shown and labelled as such.

**Review cards.** Rules and words from each evaluation become spaced-repetition cards
(`services/review.py`, a simplified SM-2). A rule that comes back in a later evaluation is
made due again: the mistake is back, so is the card. Dictionary words join the same queue.

**Context files.** `GET /api/context` renders the learner's context as Markdown files,
always current, read-only and downloadable ("Mon dossier"): `profil.md`, `evaluation.md`,
`prochaines-etapes.md`, `a-savoir.md`, `memoire-du-coach.md`, `historique.md`,
`reponses-en-attente.md`. They show exactly what the coach knows and uses.

## Accounts

Email and password, Argon2id hashes (argon2-cffi, hashed in a worker thread), and an
HttpOnly `SameSite=Lax` cookie (`Secure` when `APP_ENV=prod`). Only a SHA-256 of the cookie
token is stored. Signing up claims the browser's anonymous learner id: the account id is
that id, so everything done before signing up stays attached without moving data. Once
an id belongs to an account, the anonymous header alone is refused (401 `auth_required`):
knowing someone's id is not enough. Login has its own rate limit per IP, and a failed
login takes the same time whether or not the email exists.

## Quick dictionary

`POST /api/dictionary` takes a typed query or a recording. Spoken queries go through
Whisper without a language hint, so the learner can say the French or Arabic word. The
answer (`DictionaryResult`: German form with article, plural or verb forms, meaning,
examples at the learner's level with translations, collocations, a tip) is cached in the
database by prompt version, explanation language, level and query. Audio for headwords
and examples goes through the TTS cache; only text that belongs to a cached entry can be
spoken, so the endpoint is not an open TTS service.

## Design decisions and trade-offs

| Decision | Why | Trade-off / next step |
| --- | --- | --- |
| Ports and adapters for STT/LLM/TTS | Swap Groq for Ollama or Azure by config; offline tests with fakes | Small amount of indirection |
| One OpenAI-compatible adapter | Groq, Ollama, OpenRouter, Gemini all speak it | Provider-specific features need their own adapter |
| Static opening line per scenario and level | First turn has zero LLM latency and cost | Less variety on turn one |
| JSON output validated with Pydantic + one repair retry | LLM output is untrusted input | Extra call on rare failures |
| Idempotency keys | Mobile networks retry; retries must not double-bill or duplicate | Keys stored per turn |
| Per-session in-process lock + DB unique constraints | Ordered history; constraints are the cross-replica safety net | Use a Redis lock or sticky sessions when scaling out |
| Content-addressed TTS cache, atomic writes, request coalescing | Same sentence synthesized once for everyone; no thundering herd | Local disk; move to object storage + CDN at scale |
| Separate audio endpoint | Text appears before audio is ready; audio is cacheable and immutable | One extra request per turn |
| Bounded history window | Predictable token cost and latency | Long sessions lose early context; the coach notes carry the long-term memory |
| One evaluation per day instead of per answer | Flat cost per answer; a day of speech is a better sample than a sentence | Levels move once a day, not live |
| Facts measured in code, judgement by the LLM | The LLM does not count; code does, reproducibly | Heuristic German patterns (no parser) |
| Speech signals saved with each voice answer | The audio is not kept, so its timing must be captured at answer time | Whisper segments are coarse: a fluency proxy, not pronunciation scoring |
| Blending with evidence-weighted steps | Stable levels; no swing from one bad day | Real progress shows up over a few days |
| Measured time-to-target only after 7 days | An early trend would be noise | The first week shows the coach's labelled estimate |
| Context files generated on request | Always consistent with the database; no sync | Not editable; the profile is edited in its form |
| Cookie sessions + claim of the anonymous id | No data migration on sign-up; leaked ids are useless | No password reset yet (no email service) |
| Free-tier aware LLM calls | Groq meters tokens per minute: 429s become `503 provider_busy` + `Retry-After`; the browser retries idempotent calls; background evaluations wait out a busy minute | A burst of answers can wait a few seconds |
| SQLite in WAL mode + Alembic migrations run on startup | Zero-ops; a deploy only starts the new image; a test fails when `tables.py` has no matching migration | Move to Postgres for multiple writers; migrations stay additive so a rollback is safe |
| One VM, one worker per environment, image promoted from staging to production | Free (Oracle Always Free); production runs exactly what was tested | No zero-downtime deploy (a few seconds of restart); see docs/DEPLOYMENT.md |
| Prompt version stored with each turn and evaluation | Feedback can be traced to the prompt that produced it | Add offline evals before changing prompts |

## Data model

```
sessions(id, learner_id, scenario_id, level, explain_lang, status, summary JSON, timestamps)
turns(id, session_id → sessions, idx, idempotency_key, input_mode, learner_text,
      tutor_text, feedback JSON (incl. speech signals), audio_seconds, timings_ms JSON, created_at)
  UNIQUE(session_id, idx)
  UNIQUE(session_id, idempotency_key)
users(id = learner id, email UNIQUE, password_hash, display_name, created_at)
auth_sessions(token_hash, user_id → users, created_at, expires_at)
learner_profiles(learner_id, target_level, target_exam, exam_date, ausbildung_field,
                 interests, explain_lang, weekly_goal_min, placement_level, placement_done_at)
evaluations(id, learner_id, kind daily|placement, created_at, period_start, period_end,
            answers_count, practice_minutes, cumulative_minutes, target_level, theta,
            interview_theta, criteria JSON, facts JSON, raw JSON, prompt_version)
review_cards(id, learner_id, kind rule|word, key, front, back, example, source, due_at,
             interval_days, ease, reps, lapses)
  UNIQUE(learner_id, kind, key)
dictionary_cache(key, query, entry JSON, created_at)
```

Answers created after the latest evaluation's `period_end` are the pending ones.
The schema is versioned by Alembic (`app/db/migrations`); `alembic_version` holds the
current revision.

## Deployment and delivery

```
PR ──► CI: ruff · lock check · pytest (+ migrations) · node --check · shellcheck · image smoke test
main ─► image sha-xxxxxxx (arm64 + amd64) on GHCR ─► staging (auto, password-protected)
tag v* ─► same image retagged ─► production   ·   "Run workflow" with an old tag = rollback

Oracle Always Free VM: Caddy (HTTPS) ─► app (prod) / staging, each with its own SQLite volume
```

`deploy/deploy.sh` pulls first, backs up production, starts the new container (which runs
the migrations), waits for `/readyz` to report the new version and puts the previous tag
back otherwise. Step-by-step setup and day-to-day commands: [DEPLOYMENT.md](DEPLOYMENT.md).

## Free tier limits (Groq free tier, October 2026)

The LLM figures were read from Groq's rate-limit headers and 429 responses; the Whisper
figures are Groq's published free-tier values. Check console.groq.com/settings/limits.

| Model | Use | Limits |
| --- | --- | --- |
| `whisper-large-v3-turbo` | speech to text | about 2,000 requests and 8 h of audio per day |
| `qwen/qwen3.8-27b` (default LLM) | tutor, debrief, evaluation, dictionary | 1,000 requests/day, 8,000 input tokens/min, **1,000 output tokens/min** |
| `openai/gpt-oss-120b` | alternative | 1,000 requests/day, 8,000 tokens/min, no output cap hit in tests |

Typical costs: a tutor turn about 1.2k input + 300 output tokens; a debrief about 600 + 550;
a daily evaluation about 2k–5k input + 1.3k output; a dictionary lookup about 470 + 280
(once per word, then cached). The output cap allows about 3 answers a minute: enough for
one learner speaking at a natural pace, which is why bursts are retried rather than failed.

## Scaling path

1. Postgres (the migrations already run on it through SQLAlchemy); connection pooling (pgbouncer).
2. Redis: shared rate-limit buckets, distributed per-session and per-learner locks, hot cache.
3. Move the evaluation loop to a job queue (one worker, provider-aware rate limiting).
4. Object storage (S3 / Azure Blob) for audio, served through a CDN with signed URLs.
5. Stream the LLM reply (SSE or WebSocket) and start TTS per sentence to cut perceived latency.
6. Password reset and email verification (magic link via an email provider), per-user quotas,
   usage metering for billing.
7. Observability: OpenTelemetry traces across STT, LLM and TTS; Prometheus metrics for
   per-stage latency, error rate, tokens per session; SLO alerts.
8. Containers on Kubernetes or a managed container service, Terraform for infra,
   image scanning and canary deploys on top of the existing CI/CD.

## Product roadmap ideas

- Pronunciation scoring per word (Azure Pronunciation Assessment has a free tier).
- Mock exam mode: timed parts, official-style rubric, pass/fail estimate.
- Calibrate the level estimate on CEFR-rated learner texts (MERLIN corpus) and track the
  agreement in CI.
- Explanations in Darija.
- Installable PWA for phones, with a daily reminder for due reviews.
- LLM evals in CI: a fixed set of learner sentences with known errors, checked on every
  prompt change (precision of corrections, no invented errors).
