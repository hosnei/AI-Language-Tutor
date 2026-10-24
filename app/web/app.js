import { renderAccountPage, renderProfilePage } from "./account.js";
import { api, setLearnerId } from "./api.js";
import { renderCorrectionsPage, stopCorrections } from "./corrections.js";
import { initDictionary, stopDictionary } from "./dictionary.js";
import { renderDossierPage, renderJourney } from "./journey.js";
import { Recorder } from "./recorder.js";
import { renderReviewPage } from "./review.js";
import { initCustomScenarios, personalise, refreshCustomScenarios, stopCustom } from "./scenario.js";
import { $, actionBtn, el, errorItem, friendlyError, highlight, player, tpl } from "./ui.js";

const PREFS_KEY = "sprechstunde.prefs";
const TTS_RATE = { A1: 0.85, A2: 0.92, B1: 1, B2: 1.05 };
const PLACEMENT_ID = "einstufung";
const PLACEMENT_ANSWERS = 6;
const CUSTOM_PREFIX = "custom:";

const state = {
  config: null,
  scenarios: [],
  level: "A1",
  levelManual: false, // true once the learner picks a level: then we stop suggesting one
  lang: "fr",
  session: null,
  busy: false,
  me: { authenticated: false },
  authExpired: false,
  journey: null,
  dossierFile: null,
};

// What the page modules may use, so they do not import app.js (no import cycles).
const app = {
  state,
  go,
  startSession,
  startCustom,
  refreshJourney,
  setLang(lang) {
    state.lang = lang;
    savePrefs();
    renderPickers();
    renderScenarios();
  },
};

// ---------- preferences ----------

function loadPrefs() {
  try {
    const p = JSON.parse(localStorage.getItem(PREFS_KEY) || "{}");
    if (["A1", "A2", "B1", "B2"].includes(p.level)) state.level = p.level;
    if (["fr", "ar", "en"].includes(p.lang)) state.lang = p.lang;
    state.levelManual = p.levelManual === true;
  } catch { /* storage unavailable */ }
}
function savePrefs() {
  try {
    localStorage.setItem(PREFS_KEY, JSON.stringify({
      level: state.level, lang: state.lang, levelManual: state.levelManual,
    }));
  } catch { /* storage unavailable */ }
}

// The coach's practice level preselects the situations, until the learner picks one.
function applyPracticeLevel(level) {
  $("#level-hint").textContent = level ? `· conseillé pour toi : ${level}` : "";
  if (!level || state.levelManual || level === state.level) return;
  state.level = level;
  savePrefs();
  renderPickers();
  renderScenarios();
}

// ---------- helpers ----------

const scenarioById = (id) => state.scenarios.find((s) => s.id === id);
const isPlacement = (session) => session?.scenario_id === PLACEMENT_ID;
// A situation the learner described: its id follows the prefix.
const customId = (session) =>
  session?.scenario_id?.startsWith(CUSTOM_PREFIX) ? session.scenario_id.slice(CUSTOM_PREFIX.length) : null;

function setStatus(text, isError = false) {
  const s = $("#status");
  s.textContent = text;
  s.classList.toggle("error", isError);
}

function scrollToEnd() {
  requestAnimationFrame(() => window.scrollTo({ top: document.body.scrollHeight, behavior: "smooth" }));
}

function stopEverything() {
  player.stop();
  recorder.cancel();
  stopDictionary();
  stopCustom();
  stopCorrections();
  clearTimeout(journeyTimer);
}

function showView(id) {
  for (const v of ["view-setup", "view-chat", "view-page"]) $(`#${v}`).hidden = v !== id;
}

// ---------- routing ----------

function go(hash) {
  const target = hash === "#/" ? "" : hash;
  if (location.hash === target || (!target && !location.hash)) route();
  else location.hash = target;
}

async function route() {
  const hash = location.hash;
  const chat = hash.match(/^#\/s\/([\w-]+)$/);
  if (chat) {
    if (state.session?.id === chat[1]) showChat();
    else await openSession(chat[1]);
    return;
  }
  const pages = {
    "#/compte": ["Mon compte", "", (body) => renderAccountPage(body, app)],
    "#/profil": ["Mon profil", "Pour que ton coach s'adapte à toi", (body) => renderProfilePage(body, app)],
    "#/dossier": ["Mon dossier", "Ce que ton coach sait de toi", (body) => renderDossierPage(body, app)],
    "#/reviser": ["Réviser", "Tes règles et tes mots", (body) => renderReviewPage(body, app)],
    "#/corrections": ["Corrections et notes", "Ton texte, entièrement corrigé", (body) => renderCorrectionsPage(body, app)],
  };
  if (pages[hash]) await showPage(...pages[hash]);
  else showSetup();
}

async function showPage(title, meta, render) {
  stopEverything();
  state.session = null;
  showView("view-page");
  $("#page-title").textContent = title;
  $("#page-meta").textContent = meta;
  const body = $("#page-body");
  body.replaceChildren(el("p", { class: "muted", text: "Chargement…" }));
  window.scrollTo({ top: 0 });
  try {
    await render(body);
  } catch (err) {
    body.replaceChildren(el("p", { class: "notice", text: friendlyError(err) }));
  }
}

// ---------- home ----------

function renderPickers() {
  const levels = $("#level-picker");
  levels.querySelectorAll("label").forEach((n) => n.remove());
  for (const lv of state.config.levels) {
    levels.append(el("label", {},
      el("input", { type: "radio", name: "level", value: lv, checked: lv === state.level }),
      el("span", { text: lv })));
  }
  const langs = $("#lang-picker");
  langs.querySelectorAll("label").forEach((n) => n.remove());
  for (const [code, name] of Object.entries(state.config.explain_langs)) {
    langs.append(el("label", {},
      el("input", { type: "radio", name: "lang", value: code, checked: code === state.lang }),
      el("span", { text: name, lang: code, dir: "auto" })));
  }
}

function renderScenarios() {
  const list = $("#scenario-list");
  list.replaceChildren();
  const visible = state.scenarios.filter((x) => x.kind !== "placement" && x.levels.includes(state.level));
  for (const s of visible) {
    const btn = el("button", { type: "button", class: "scenario", "data-id": s.id },
      el("span", { class: "scenario-title", lang: "de", text: s.title }),
      el("span", { class: "scenario-summary", dir: "auto", lang: state.lang,
        text: s.summary[state.lang] || s.summary.fr }),
      el("span", { class: "scenario-exam", text: s.exam }));
    btn.addEventListener("click", () => startSession(s.id));
    // Two sibling buttons: a button cannot contain another one.
    const custom = actionBtn("Personnaliser", "link-btn personalise", () => personalise(s),
      { "aria-label": `Personnaliser : ${s.title}` });
    list.append(el("li", { class: "scenario-item" }, btn, custom));
  }
}

async function renderHistory() {
  try {
    const items = await api.sessions();
    const list = $("#history-list");
    list.replaceChildren();
    const fmt = new Intl.DateTimeFormat("fr-FR", { dateStyle: "short", timeStyle: "short" });
    for (const s of items.slice(0, 8)) {
      const btn = el("button", { type: "button" },
        el("span", {}, el("span", { lang: "de", text: s.scenario_title }),
          document.createTextNode(` (${s.level}${s.status === "finished" ? ", terminé" : ""})`)),
        el("span", { class: "when", text: fmt.format(new Date(s.created_at)) }));
      btn.addEventListener("click", () => openSession(s.id));
      list.append(el("li", {}, btn));
    }
    $("#history").hidden = items.length === 0;
  } catch { $("#history").hidden = true; }
}

function renderAccountButton() {
  const btn = $("#account-btn");
  btn.textContent = state.me.authenticated ? (state.me.display_name || "Mon compte") : "Se connecter";
}

// While the coach is evaluating, check back a few times (not forever).
let journeyTimer = 0;
let journeyPolls = 0;

async function refreshJourney({ poll = false } = {}) {
  clearTimeout(journeyTimer);
  if (!poll) journeyPolls = 0;
  try {
    state.journey = await api.journey();
  } catch (err) {
    if (err.code !== "auth_required") {
      $("#journey").replaceChildren(el("p", { class: "muted", text: friendlyError(err) }));
    }
    return;
  }
  renderJourney($("#journey"), state.journey, app);
  applyPracticeLevel(state.journey.practice_level);
  if (state.journey.evaluating && journeyPolls < 5 && !$("#view-setup").hidden) {
    journeyPolls += 1;
    journeyTimer = setTimeout(() => refreshJourney({ poll: true }), 6000);
  }
}

function showSetup() {
  stopEverything();
  state.session = null;
  history.replaceState(null, "", "/");
  showView("view-setup");
  renderAccountButton();
  renderHistory();
  refreshJourney();
  refreshCustomScenarios();
  window.scrollTo({ top: 0 });
}

// ---------- chat view ----------

function showChat() {
  showView("view-chat");
  const s = state.session;
  const placement = isPlacement(s);
  $("#chat-title").textContent = s.scenario_title;
  $("#chat-title").lang = "de";
  $("#chat-meta").textContent = placement ? "Test de niveau, 6 questions" : `${s.exam}, niveau ${s.level}`;
  const finished = s.status === "finished";
  $("#dock").hidden = finished;
  $("#finish-btn").hidden = finished;
  $("#finish-btn").textContent = placement ? "Voir mon résultat" : "Voir mon bilan";
  $("#messages").replaceChildren(...s.turns.flatMap(renderTurn));
  if (s.summary) renderSummary(s.summary); else $("#summary").hidden = true;
  history.replaceState(null, "", `#/s/${s.id}`);
  setStatus(Recorder.supported() ? "Appuie sur le micro pour répondre." : "Micro indisponible : écris ta réponse.");
  scrollToEnd();
}

function renderTurn(turn) {
  const nodes = [];
  if (turn.learner_text) {
    const bubble = tpl("tpl-learner");
    $(".msg-text", bubble).textContent = turn.learner_text;
    $(".msg-source", bubble).textContent = turn.input_mode === "voice" ? "Dicté" : "Écrit";
    nodes.push(bubble);
    if (turn.feedback) nodes.push(renderCorrection(turn.feedback));
  }
  nodes.push(renderTutor(turn));
  return nodes;
}

function renderCorrection(fb) {
  const card = tpl("tpl-correction");
  const c = fb.correction || {};
  if (c.has_errors && c.errors?.length) {
    $(".corrected", card).append(highlight(c.corrected || "", c.errors.map((e) => e.fix)));
    for (const e of c.errors) $(".errors", card).append(errorItem(e, state.session.explain_lang));
  } else {
    card.classList.add("ok");
    $(".corrected", card).replaceWith(el("p", { class: "ok-line", text: "Phrase correcte, bravo !" }));
    $(".errors", card).remove();
  }
  if (fb.better_version) {
    $(".better", card).hidden = false;
    $(".better-text", card).textContent = fb.better_version;
  }
  return card;
}

function renderTutor(turn) {
  const bubble = tpl("tpl-tutor");
  bubble.dataset.turnId = turn.id;
  $(".msg-text", bubble).textContent = turn.tutor_text;
  $(".play", bubble).addEventListener("click", () => speak(turn));

  const fb = turn.feedback;
  if (fb?.reply_translation) {
    const btn = $(".translate", bubble);
    const tr = $(".translation", bubble);
    tr.textContent = fb.reply_translation;
    tr.lang = state.session.explain_lang;
    btn.hidden = false;
    btn.setAttribute("aria-pressed", "false");
    btn.addEventListener("click", () => {
      tr.hidden = !tr.hidden;
      btn.setAttribute("aria-pressed", String(!tr.hidden));
    });
  }
  if (fb?.vocabulary?.length) {
    const ul = $(".vocab", bubble);
    ul.hidden = false;
    for (const v of fb.vocabulary) {
      ul.append(el("li", {}, el("b", { lang: "de", text: v.de }),
        v.meaning ? el("span", { dir: "auto", text: ` ${v.meaning}` }) : null));
    }
  }
  return bubble;
}

function pendingNodes(label) {
  const learner = el("li", { class: "msg msg-learner pending" }, el("p", { class: "msg-text", text: label }));
  const tutor = el("li", { class: "msg msg-tutor pending", "aria-label": "Le tuteur écrit" },
    el("span", { class: "typing" }, el("i"), el("i"), el("i")));
  return [learner, tutor];
}

async function speak(turn) {
  try {
    if (state.config.tts_mode === "server" && turn.audio_url) await player.play(turn.audio_url);
    else player.say(turn.tutor_text, TTS_RATE[state.session?.level] ?? 1);
  } catch (err) {
    // Autoplay can be blocked; the "Réécouter" button stays available.
    if (err?.name !== "NotAllowedError") setStatus("Lecture audio impossible. Lis la réponse ou réessaie.", true);
  }
}

// ---------- actions ----------

async function startSession(scenarioId, level = state.level) {
  if (state.busy) return;
  const scenario = scenarioById(scenarioId);
  if (scenario && !scenario.levels.includes(level)) level = scenario.levels[0];
  state.busy = true;
  try {
    state.session = await api.start({ scenario_id: scenarioId, level, explain_lang: state.lang });
    stopEverything();
    showChat();
    speak(state.session.turns[0]);
  } catch (err) {
    alert(friendlyError(err));
  } finally {
    state.busy = false;
  }
}

// A situation the learner described. The first practice writes its opening line (one
// LLM call), so errors go back to the caller's status line. Returns true on success.
async function startCustom(id, { onError } = {}) {
  if (state.busy) return false;
  state.busy = true;
  try {
    state.session = await api.startCustom(id);
    stopEverything();
    showChat();
    speak(state.session.turns[0]);
    return true;
  } catch (err) {
    if (onError) onError(friendlyError(err));
    else alert(friendlyError(err));
    return false;
  } finally {
    state.busy = false;
  }
}

async function openSession(id) {
  try {
    state.session = await api.session(id);
    stopEverything();
    showChat();
  } catch (err) {
    if (err.status === 404) showSetup();
    else if (err.code !== "auth_required") alert(friendlyError(err));
  }
}

async function sendAnswer({ text, audio }) {
  if (state.busy || !state.session) return;
  state.busy = true;
  setBusyUi(true);
  player.stop();
  const [learnerNode, tutorNode] = pendingNodes(audio ? "Transcription…" : text);
  $("#messages").append(learnerNode, tutorNode);
  setStatus(audio ? "Transcription puis correction…" : "Le tuteur réfléchit…");
  scrollToEnd();
  try {
    const turn = await api.sendTurn(state.session.id, { text, audio });
    state.session.turns.push(turn);
    learnerNode.remove();
    tutorNode.replaceWith(...renderTurn(turn));
    const answers = state.session.turns.filter((t) => t.learner_text).length;
    if (isPlacement(state.session) && answers >= PLACEMENT_ANSWERS) {
      setStatus("Test terminé ! Appuie sur « Voir mon résultat ».");
    } else {
      setStatus("À toi ! Appuie sur le micro pour répondre.");
    }
    scrollToEnd();
    speak(turn);
  } catch (err) {
    learnerNode.remove();
    tutorNode.remove();
    if (text) $("#text-input").value = text;
    setStatus(friendlyError(err), true);
  } finally {
    state.busy = false;
    setBusyUi(false);
  }
}

function setBusyUi(busy) {
  $("#mic-btn").disabled = busy;
  $("#text-form button").disabled = busy;
  $("#finish-btn").disabled = busy;
}

async function finishSession() {
  if (state.busy || !state.session) return;
  if (!state.session.turns.some((t) => t.learner_text)) {
    setStatus("Réponds au moins une fois avant de demander ton bilan.", true);
    return;
  }
  state.busy = true;
  setBusyUi(true);
  player.stop();
  setStatus(isPlacement(state.session) ? "Calcul de ton niveau…" : "Préparation de ton bilan…");
  try {
    const summary = await api.finish(state.session.id);
    state.session.summary = summary;
    state.session.status = "finished";
    $("#dock").hidden = true;
    $("#finish-btn").hidden = true;
    renderSummary(summary);
    $("#summary").scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (err) {
    setStatus(friendlyError(err), true);
  } finally {
    state.busy = false;
    setBusyUi(false);
  }
}

function renderSummary(s) {
  const box = $("#summary");
  const lang = state.session.explain_lang;
  const placement = isPlacement(state.session);
  const custom = customId(state.session);
  const again = () => (custom
    ? startCustom(custom) // replays the stored situation: no new LLM call
    : startSession(state.session.scenario_id, state.session.level));
  const list = (items, render) => el("ul", {}, ...items.map((i) => el("li", { dir: "auto" }, render(i))));
  box.replaceChildren(
    el("h2", { id: "summary-title", text: placement ? "Ton résultat" : "Ton bilan" }),
    s.estimated_level ? el("p", {}, document.createTextNode(placement ? "Ton niveau de départ : " : "Niveau estimé : "),
      el("span", { class: "level-badge", text: s.estimated_level })) : null,
    el("p", { dir: "auto", lang, text: s.overall_comment }),
    placement ? el("p", { class: "notice", text: "Ton coach prépare maintenant ton dossier et tes prochaines étapes : regarde « Mon parcours » dans un instant." }) : null,
    s.strengths?.length ? el("h3", { text: "Points forts" }) : null,
    s.strengths?.length ? list(s.strengths, (x) => document.createTextNode(x)) : null,
    s.recurring_errors?.length ? el("h3", { text: "Erreurs à travailler" }) : null,
    s.recurring_errors?.length ? list(s.recurring_errors, (e) => el("span", {},
      el("b", { text: e.pattern }),
      e.example ? el("span", { lang: "de" }, document.createTextNode(" "), el("del", { text: e.example })) : null,
      e.fix ? el("span", { lang: "de" }, document.createTextNode(" → "), el("mark", { text: e.fix })) : null,
    )) : null,
    s.vocabulary?.length ? el("h3", { text: "Vocabulaire" }) : null,
    s.vocabulary?.length ? list(s.vocabulary, (v) => el("span", {},
      el("b", { lang: "de", text: v.de }), document.createTextNode(v.meaning ? ` ${v.meaning}` : ""))) : null,
    s.next_steps?.length ? el("h3", { text: "Pour la prochaine fois" }) : null,
    s.next_steps?.length ? list(s.next_steps, (x) => document.createTextNode(x)) : null,
    el("div", { class: "actions" },
      placement
        ? actionBtn("Voir mon parcours", "primary-btn", () => go("#/"))
        : actionBtn("Refaire cette situation", "primary-btn", again),
      actionBtn(placement ? "Choisir une situation" : "Retour à l'accueil", "text-btn", () => go("#/"))),
  );
  box.hidden = false;
}

// ---------- microphone ----------

const recorder = new Recorder({
  onLevel: (lv) => $("#mic-btn").style.setProperty("--level", lv.toFixed(2)),
  onAutoStop: () => toggleRecording(),
});

async function toggleRecording() {
  const mic = $("#mic-btn");
  if (state.busy) return;
  if (!recorder.recording) {
    player.stop();
    try {
      await recorder.start();
      mic.setAttribute("aria-pressed", "true");
      mic.setAttribute("aria-label", "Arrête et envoie");
      setStatus("Je t'écoute… Appuie encore pour envoyer.");
    } catch {
      setStatus("Micro refusé. Autorise le micro dans le navigateur, ou écris ta réponse.", true);
    }
    return;
  }
  mic.setAttribute("aria-pressed", "false");
  mic.setAttribute("aria-label", "Appuie pour parler");
  const file = await recorder.stop();
  if (file && file.size > 0) sendAnswer({ audio: file });
}

// ---------- boot ----------

async function boot() {
  loadPrefs();
  try {
    [state.config, state.scenarios, state.me] = await Promise.all([api.config(), api.scenarios(), api.me()]);
  } catch (err) {
    document.body.prepend(el("p", { class: "notice", text: `Serveur injoignable : ${friendlyError(err)}` }));
    return;
  }
  if (state.me.authenticated) setLearnerId(state.me.learner_id);
  $("#demo-banner").hidden = !state.config.demo_mode;
  renderPickers();
  renderScenarios();
  initDictionary($("#dictionary"), app);
  initCustomScenarios($("#custom"), app);
  $("#corrections-btn").addEventListener("click", () => go("#/corrections"));

  // An account owns this browser's id but the login expired: ask to log in again.
  window.addEventListener("sp:auth-required", () => {
    state.me = { authenticated: false };
    state.authExpired = true;
    if (location.hash !== "#/compte") go("#/compte");
  });
  window.addEventListener("hashchange", route);

  $("#level-picker").addEventListener("change", (e) => {
    state.level = e.target.value; state.levelManual = true; savePrefs(); renderScenarios();
  });
  $("#lang-picker").addEventListener("change", (e) => {
    state.lang = e.target.value; savePrefs(); renderScenarios();
  });
  $("#account-btn").addEventListener("click", () => go("#/compte"));
  $("#back-btn").addEventListener("click", () => go("#/"));
  $("#page-back").addEventListener("click", () => go("#/"));
  $("#finish-btn").addEventListener("click", finishSession);
  $("#mic-btn").addEventListener("click", toggleRecording);
  if (!Recorder.supported()) $("#mic-btn").hidden = true;
  $("#text-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const input = $("#text-input");
    const text = input.value.trim();
    if (!text) return;
    input.value = "";
    sendAnswer({ text });
  });

  route();
}

boot();
