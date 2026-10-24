// "Corrections et notes": type or say a German text (up to about 150 words) and get a
// full correction. Every correction is kept as a note; any mistake can become a card.

import { api } from "./api.js";
import { micToggle } from "./recorder.js";
import { actionBtn, el, errorItem, fmtDateTime, friendlyError, highlight, icon, playButton, player } from "./ui.js";

const MAX_WORDS = 150;
const MAX_CHARS = 1000; // the server's limit (CORRECTION_MAX_CHARS)
const EXPRESSION_KINDS = {
  literal_translation: "traduction mot à mot", unnatural: "peu naturel",
  register: "registre", false_friend: "faux ami",
};

let micControl = null;

export function stopCorrections() {
  micControl?.cancel();
}

const countWords = (text) => text.trim().split(/\s+/).filter(Boolean).length;

export async function renderCorrectionsPage(body, app) {
  const input = el("textarea", {
    id: "correction-input", class: "correction-input", lang: "de", dir: "auto", rows: "6",
    maxlength: String(MAX_CHARS), spellcheck: "false",
    placeholder: "Écris ton texte en allemand : un e-mail, une présentation, ce que tu veux dire…",
  });
  const counter = el("span", { class: "hint", "aria-live": "polite" });
  const mic = el("button", {
    type: "button", class: "send-btn dict-mic", "aria-pressed": "false", "aria-label": "Dire le texte",
  }, icon("mic"));
  const submit = el("button", { type: "submit", class: "primary-btn", text: "Corriger" });
  const status = el("p", { class: "status", role: "status" });
  const result = el("div", { class: "correction-out", "aria-live": "polite" });
  const notes = el("div", {});
  let busy = false;

  const setStatus = (text, isError = false) => {
    status.textContent = text;
    status.classList.toggle("error", isError);
  };
  const updateCounter = () => {
    const n = countWords(input.value);
    counter.textContent = `${n} / ${MAX_WORDS} mots`;
    counter.classList.toggle("over", n > MAX_WORDS);
  };
  input.addEventListener("input", updateCounter);
  updateCounter();

  async function correct(payload) {
    if (busy) return;
    busy = true;
    submit.disabled = mic.disabled = true;
    setStatus(payload.audio ? "Transcription puis correction…" : "Correction en cours…");
    try {
      const res = await api.correct(payload);
      setStatus("");
      if (res.input_mode === "voice") input.value = res.text;
      updateCounter();
      show(res);
      loadNotes();
    } catch (err) {
      setStatus(friendlyError(err), true);
    } finally {
      busy = false;
      submit.disabled = mic.disabled = false;
    }
  }

  function show(res) {
    result.replaceChildren(renderCorrection(res, app));
    result.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  async function loadNotes() {
    let items;
    try {
      items = await api.corrections();
    } catch (err) {
      notes.replaceChildren(el("p", { class: "muted", text: friendlyError(err) }));
      return;
    }
    if (!items.length) {
      notes.replaceChildren(el("p", { class: "muted", text: "Tes textes corrigés apparaîtront ici." }));
      return;
    }
    const list = el("ul", { class: "word-list notes-list" });
    for (const n of items) {
      const open = actionBtn("Ouvrir", "chip", async () => {
        try {
          show(await api.correction(n.id));
        } catch (err) {
          setStatus(friendlyError(err), true);
        }
      });
      const del = actionBtn("Supprimer", "link-btn", async () => {
        if (!confirm("Supprimer cette note ?")) return;
        try {
          await api.deleteCorrection(n.id);
          loadNotes();
        } catch (err) {
          setStatus(friendlyError(err), true);
        }
      });
      const errors = n.errors ? `${n.errors} erreur(s)` : "sans erreur";
      list.append(el("li", {},
        el("span", { lang: "de", dir: "auto", text: n.excerpt }),
        el("span", { class: "when", text: `${fmtDateTime(n.created_at)} · ${n.input_mode === "voice" ? "dicté" : "écrit"} · ${errors}` }),
        el("span", { class: "actions" }, open, del)));
    }
    notes.replaceChildren(list);
  }

  const form = el("form", { class: "correction-form", autocomplete: "off" },
    el("label", { for: "correction-input", class: "visually-hidden", text: "Ton texte en allemand" }),
    input,
    el("div", { class: "actions" }, submit, mic, counter));
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const text = input.value.trim();
    if (!text) {
      setStatus("Écris ou dis un texte en allemand.", true);
      return;
    }
    correct({ text });
  });

  body.replaceChildren(
    el("p", { class: "muted", text: "Écris ou dis un texte (jusqu'à 150 mots). Tu reçois toutes les erreurs avec leur explication, ce qu'il vaut mieux dire, une version améliorée et des conseils." }),
    form, status, result,
    el("h2", { class: "section-title", text: "Mes notes" }),
    notes);

  micControl = micToggle(mic, {
    onFile: (audio) => correct({ audio }),
    onStatus: setStatus,
    onStart: () => player.stop(),
    isBusy: () => busy,
    listening: "Je t'écoute… Parle en allemand, puis appuie à nouveau (1 minute max).",
  });
  await loadNotes();
}

function renderCorrection(res, app) {
  const r = res.result;
  const lang = app.state.lang;
  const section = (title, ...children) => [el("h3", { text: title }), ...children];
  const card = el("article", { class: "card correction-card" });

  card.append(el("p", { class: "file-meta", text: `${fmtDateTime(res.created_at)} · ${res.input_mode === "voice" ? "texte dicté" : "texte écrit"}${r.estimated_level ? ` · niveau estimé ${r.estimated_level}` : ""}` }));
  card.append(...section("Ton texte", el("p", { class: "original", lang: "de", dir: "auto", text: res.text })));

  if (r.has_errors && r.corrected_text) {
    card.append(...section("Texte corrigé",
      el("p", { class: "corrected", lang: "de", dir: "auto" }, highlight(r.corrected_text, r.errors.map((e) => e.fix))),
      playButton("▶ Écouter", { url: res.audio.corrected, text: r.corrected_text })));
  } else {
    card.append(el("p", { class: "ok-line", text: "Aucune erreur de grammaire, bravo !" }));
  }
  if (r.overall_comment) card.append(el("p", { class: "coach-quote", dir: "auto", lang, text: r.overall_comment }));

  if (r.errors.length) {
    const list = el("ul", { class: "errors" });
    r.errors.forEach((e, i) => {
      const item = errorItem(e, lang);
      item.append(toReview(res.id, "error", i));
      list.append(item);
    });
    card.append(...section(`Erreurs (${r.errors.length})`, list));
  }

  if (r.expressions.length) {
    const list = el("ul", { class: "errors" });
    r.expressions.forEach((x, i) => {
      const kind = EXPRESSION_KINDS[x.kind] ? `${EXPRESSION_KINDS[x.kind]} : ` : "";
      list.append(el("li", {},
        el("span", { class: "pair", lang: "de" },
          el("del", { text: x.original }), document.createTextNode(" → "), el("mark", { text: x.better })),
        el("span", { class: "explain", dir: "auto", lang, text: `${kind}${x.explanation}` }),
        toReview(res.id, "expression", i)));
    });
    card.append(...section("Dis plutôt", list));
  }

  if (r.improved_version) {
    card.append(...section("Version améliorée",
      el("p", { class: "better-text", lang: "de", dir: "auto", text: r.improved_version }),
      playButton("▶ Écouter", { url: res.audio.improved, text: r.improved_version })));
  }

  const bullets = (items) => el("ul", {}, ...items.map((t) => el("li", { dir: "auto", lang, text: t })));
  if (r.strengths.length) card.append(...section("Points forts", bullets(r.strengths)));
  if (r.tips.length) card.append(...section("À travailler", bullets(r.tips)));

  if (r.vocabulary.length) {
    const list = el("ul", { class: "word-list" });
    for (const v of r.vocabulary) {
      const save = actionBtn("+ Ajouter à mes mots", "chip", async () => {
        save.disabled = true;
        try {
          await api.saveWord({ de: v.de, meaning: v.meaning });
          save.textContent = "Ajouté ✓";
        } catch (err) {
          save.disabled = false;
          save.textContent = friendlyError(err);
        }
      });
      list.append(el("li", {}, el("b", { lang: "de", text: v.de }),
        el("span", { dir: "auto", lang, text: v.meaning }), save));
    }
    card.append(...section("Vocabulaire", list));
  }
  return card;
}

function toReview(correctionId, kind, index) {
  const btn = actionBtn("+ À réviser", "chip", async () => {
    btn.disabled = true;
    try {
      await api.correctionToReview(correctionId, kind, index);
      btn.textContent = "Dans tes révisions ✓";
    } catch (err) {
      btn.disabled = false;
      btn.textContent = friendlyError(err);
    }
  });
  btn.classList.add("review-chip");
  return btn;
}
