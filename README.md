# Sprechstunde

Voice practice for the German speaking exam (Goethe, telc, ÖSD), from A1 to B2, built for
learners in Morocco preparing an Ausbildung in Germany.

You pick an exam situation, speak (or type) in German, and an AI tutor answers in role,
corrects every sentence with a short explanation in French, Arabic or English, reads its
answer aloud, and gives a debrief at the end.

Around the conversations, a personal coach follows the learner's journey:

- **Profile and placement test.** Target exam and level (A2, B1 or B2), exam date,
  Ausbildung field, interests; a 6-question placement test gives the starting level.
- **Daily evaluation.** Answers are saved during the day; once a day one LLM call reviews
  them (with facts measured in code and Whisper's speech signals) and refreshes the
  estimated level per exam criterion, readiness for the exam and for an Ausbildung
  interview, an estimated time to the target, what to work on next and the rules to know.
- **"Mon dossier".** The learner can always read (and download) the context files the
  coach uses: profile, level, next steps, rules to know, the coach's memory, history and
  the answers waiting for the next evaluation.
- **Personalised tutor.** Every conversation knows the learner's goal, field, interests,
  current level and recurring mistakes, and stretches or simplifies accordingly.
- **Quick dictionary.** Type or say a word or phrase in German, French, Arabic or English:
  German forms, meaning, examples with audio, collocations, a tip; one tap to save it.
- **Review.** Spaced-repetition cards from the learner's own mistakes and saved words.
- **Accounts.** Email and password, so the journey follows the learner across devices.

Situations included: self-introduction, the A1 card game, polite requests, planning
something together (A2/B1), the B1 presentation, the B2 talk and the B2 discussion, an
Ausbildung job interview, booking a doctor's appointment by phone, visiting a shared flat,
registering at the Bürgeramt, and the placement test.

## Quick start

Requirements: Python 3.11+ and a browser with microphone access (Chrome, Edge, Firefox, Safari).

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements-dev.lock && pip install --no-deps -e .
cp .env.example .env               # then paste your GROQ_API_KEY
uvicorn app.main:app --reload
```

Open http://localhost:8000.

Get a free Groq key (no credit card) at https://console.groq.com/keys. One key covers
both speech recognition (Whisper) and the tutor LLM. Without a key the app starts in
demo mode with a scripted tutor, so you can still try the whole flow.

In VS Code: open the folder, install the recommended extensions, then press F5 and pick
"Sprechstunde: run server". `requests.http` lets you call the API directly.

The microphone only works on `localhost` or over HTTPS. To test on your phone, expose the
server with a tunnel such as `cloudflared tunnel --url http://localhost:8000`.

### Docker

```bash
docker compose up --build
```

Data (SQLite database and audio cache) lives in a named volume.

### Deploying

Free hosting on an Oracle Cloud Always Free VM with HTTPS (Caddy + DuckDNS), and a
GitHub Actions pipeline: every merge to `main` is tested and deployed to a staging copy,
and a version tag (`git tag v0.3.0 && git push origin v0.3.0`) promotes the same image to
production, with a backup first and an automatic rollback if it does not come up. See
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

### Tests and lint

```bash
make test     # 93 tests, fully offline thanks to fake providers
make lint
```

Changing a table in `app/db/tables.py` needs a migration: `make migration m="what changed"`
(the app applies migrations on startup). Changing dependencies in `pyproject.toml` needs
`make lock`. CI checks both.

## Free provider stack

| Part | Default | Alternatives (config only) |
| --- | --- | --- |
| Speech to text | Groq `whisper-large-v3-turbo` | `whisper-large-v3`, any OpenAI-compatible server (faster-whisper-server, OpenAI) |
| Tutor LLM | Groq `qwen/qwen3.8-27b` | `openai/gpt-oss-120b`, Ollama local (`qwen3`), OpenRouter, Gemini OpenAI endpoint |
| Text to speech | Edge neural voices (`de-DE-KatjaNeural`) | `browser` (speechSynthesis, zero server cost) |

Edge TTS uses an unofficial endpoint: fine for learning and prototypes, but replace it
(Azure Speech, Piper, ...) before charging money for the product.

On Groq's free tier, `qwen/qwen3.8-27b` is limited to 1,000 output tokens per minute,
about three tutor answers a minute. When the limit is hit the server answers
`503 provider_busy` with `Retry-After` and the browser retries on its own; the daily
evaluation runs when the learner is not practising. See "Free tier limits" in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Project layout

```
app/
  main.py              composition root: lifespan, shared resources, routes
  core/                config, logging, errors, middleware, rate limiting, locks
  api/                 HTTP layer: routes, request/response schemas, dependencies
  services/            use cases: conversation, daily evaluation, journey and context files,
                       profile, accounts, dictionary, review cards, prompts, metrics,
                       learner-model arithmetic, LLM JSON parsing, TTS cache
  providers/           ports (base.py) and adapters: OpenAI-compatible, Edge TTS, fakes
  domain/              domain models and the scenario catalogue
  db/                  SQLAlchemy tables, engine, repositories, Alembic migrations
  tools/               operational commands (python -m app.tools.backup)
  data/scenarios.json  exam situations (content, editable without code)
  web/                 the UI: plain HTML, CSS and ES modules, no build step
tests/                 API, unit and migration tests (no network)
deploy/                the VM stack: compose.yml, Caddyfile, deploy.sh, bootstrap.sh
.github/               CI, release (production deploy), Dependabot
docs/ARCHITECTURE.md   design decisions, trade-offs and the scaling roadmap
```

Adding a situation means adding an entry to `app/data/scenarios.json`.
Adding a provider means writing one class that implements a protocol in
`app/providers/base.py` and wiring it in `app/providers/factory.py`.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for how a turn flows through the system,
how the daily evaluation estimates the level and the time to the target, and what to
change when you scale it.
