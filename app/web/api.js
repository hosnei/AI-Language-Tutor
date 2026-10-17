// Thin API client: identity header, error normalisation, retries with idempotency.

const LEARNER_KEY = "sprechstunde.learnerId";
let memoryLearnerId = null;

// Anonymous identity: a UUID kept by the browser. Once logged in, the session cookie
// identifies the learner and this id is set to the account id.
export function learnerId() {
  try {
    let id = localStorage.getItem(LEARNER_KEY);
    if (!id) {
      id = crypto.randomUUID();
      localStorage.setItem(LEARNER_KEY, id);
    }
    return id;
  } catch {
    memoryLearnerId ??= crypto.randomUUID();
    return memoryLearnerId;
  }
}

export function setLearnerId(id) {
  memoryLearnerId = id;
  try { localStorage.setItem(LEARNER_KEY, id); } catch { /* storage unavailable */ }
}

// After logging out, this browser starts a fresh anonymous journey.
export function resetLearnerId() {
  const id = crypto.randomUUID();
  setLearnerId(id);
  return id;
}

export class ApiError extends Error {
  constructor(status, code, message, retryAfter = null) {
    super(message);
    this.status = status;
    this.code = code;
    this.retryAfter = retryAfter;
  }
}

async function request(path, { method = "GET", json, form, headers = {} } = {}) {
  const init = { method, headers: { "X-Learner-Id": learnerId(), ...headers } };
  if (json !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(json);
  } else if (form) {
    init.body = form;
  }
  let res;
  try {
    res = await fetch(path, init);
  } catch {
    throw new ApiError(0, "network", "network");
  }
  if (res.ok) return res;
  let code = "http_" + res.status;
  let message = res.statusText;
  try {
    const body = await res.json();
    if (body.error) ({ code, message } = body.error);
    else if (body.detail) message = typeof body.detail === "string" ? body.detail : "Requête invalide.";
  } catch { /* non-JSON error body */ }
  if (code === "auth_required") window.dispatchEvent(new CustomEvent("sp:auth-required"));
  const ra = Number(res.headers.get("Retry-After"));
  throw new ApiError(res.status, code, message, Number.isFinite(ra) ? ra : null);
}

const getJson = async (path, opts) => (await request(path, opts)).json();
const tz = () => new Date().getTimezoneOffset();

// The free AI tier meters tokens per minute: when it is saturated the server answers
// "provider_busy" with Retry-After. Safe to repeat for idempotent calls.
async function retryBusy(call, retries = 2) {
  for (let attempt = 0; ; attempt++) {
    try {
      return await call();
    } catch (err) {
      if (err.code !== "provider_busy" || attempt >= retries) throw err;
      await new Promise((r) => setTimeout(r, Math.min((err.retryAfter ?? 5) * 1000, 10_000)));
    }
  }
}

export const api = {
  config: () => getJson("/api/config"),
  scenarios: (level) => getJson(`/api/scenarios${level ? `?level=${level}` : ""}`),
  sessions: () => getJson("/api/sessions"),
  session: (id) => getJson(`/api/sessions/${id}`),
  start: (body) => getJson("/api/sessions", { method: "POST", json: body }),
  finish: (id) => retryBusy(() => getJson(`/api/sessions/${id}/finish`, { method: "POST" })),

  me: () => getJson("/api/me"),
  signup: (body) => getJson("/api/auth/signup", { method: "POST", json: body }),
  login: (body) => getJson("/api/auth/login", { method: "POST", json: body }),
  logout: () => request("/api/auth/logout", { method: "POST" }),

  profile: () => getJson("/api/profile"),
  saveProfile: (body) => getJson("/api/profile", { method: "PUT", json: body }),
  journey: () => getJson(`/api/journey?tz_offset=${tz()}`),
  context: () => getJson(`/api/context?tz_offset=${tz()}`),

  dictionary({ query, audio }) {
    const form = new FormData();
    if (audio) form.append("audio", audio, audio.name || "word.webm");
    else form.append("query", query);
    return retryBusy(() => getJson("/api/dictionary", { method: "POST", form }));
  },

  reviewDue: () => getJson("/api/review"),
  reviewCards: (kind) => getJson(`/api/review/cards${kind ? `?kind=${kind}` : ""}`),
  grade: (id, grade) => getJson(`/api/review/${id}`, { method: "POST", json: { grade } }),
  saveWord: (body) => getJson("/api/review/words", { method: "POST", json: body }),
  deleteCard: (id) => request(`/api/review/${id}`, { method: "DELETE" }),

  // One idempotency key per answer: retries after a network drop never create duplicates.
  async sendTurn(sessionId, { text, audio }, { retries = 2 } = {}) {
    const key = crypto.randomUUID();
    for (let attempt = 0; ; attempt++) {
      const form = new FormData();
      if (audio) form.append("audio", audio, audio.name || "answer.webm");
      else form.append("text", text);
      try {
        return await getJson(`/api/sessions/${sessionId}/turns`, {
          method: "POST", form, headers: { "Idempotency-Key": key },
        });
      } catch (err) {
        const retryable = err.code === "network" || err.status >= 500 || err.status === 429;
        if (!retryable || attempt >= retries || err.code === "provider_error") throw err;
        const wait = err.retryAfter ? err.retryAfter * 1000 : 600 * 2 ** attempt;
        await new Promise((r) => setTimeout(r, Math.min(wait, 8000)));
      }
    }
  },

  // <audio src> cannot send headers, so fetch the MP3 and play it from a blob URL.
  async audioUrl(path) {
    const res = await request(path);
    return URL.createObjectURL(await res.blob());
  },
};
