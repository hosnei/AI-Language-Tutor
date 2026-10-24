// Quick dictionary on the home page: type or say a word or phrase, in any language.

import { api } from "./api.js";
import { micToggle } from "./recorder.js";
import { $, actionBtn, el, friendlyError, playButton, player } from "./ui.js";

const POS = {
  noun: "nom", verb: "verbe", adjective: "adjectif", adverb: "adverbe",
  preposition: "préposition", phrase: "expression", other: "",
};
const USAGE = { formal: "soutenu", informal: "familier" };

let micControl = null;

export function stopDictionary() {
  micControl?.cancel();
}

export function initDictionary(root, app) {
  const form = $("#dict-form", root);
  const input = $("#dict-input", root);
  const mic = $("#dict-mic", root);
  const status = $("#dict-status", root);
  const out = $("#dict-result", root);
  let busy = false;

  const setStatus = (text, isError = false) => {
    status.textContent = text;
    status.classList.toggle("error", isError);
  };

  async function lookup(payload) {
    if (busy) return;
    busy = true;
    form.querySelectorAll("button").forEach((b) => { b.disabled = true; });
    setStatus(payload.audio ? "J'écoute ce que tu as dit…" : "Recherche…");
    out.setAttribute("aria-busy", "true");
    try {
      const res = await api.dictionary(payload);
      setStatus("");
      out.replaceChildren(...render(res, app));
      if (res.heard) input.value = res.heard;
    } catch (err) {
      setStatus(friendlyError(err), true);
    } finally {
      busy = false;
      form.querySelectorAll("button").forEach((b) => { b.disabled = false; });
      out.removeAttribute("aria-busy");
    }
  }

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const query = input.value.trim();
    if (query) lookup({ query });
  });

  micControl = micToggle(mic, {
    onFile: (audio) => lookup({ audio }),
    onStatus: setStatus,
    onStart: () => player.stop(),
    isBusy: () => busy,
    listening: "Dis le mot ou la phrase, puis appuie à nouveau.",
    denied: "Micro refusé. Autorise le micro, ou écris le mot.",
  });
}

function render(res, app) {
  const result = res.result;
  const nodes = [];
  if (res.heard) nodes.push(el("p", { class: "dict-note", dir: "auto", text: `J'ai entendu : « ${res.heard} »` }));
  if (result.did_you_mean) {
    nodes.push(el("p", { class: "dict-note", dir: "auto", text: `Tu voulais dire : « ${result.did_you_mean} » ?` }));
  }
  let audioIndex = 0; // audio URLs follow the order: headword, its examples, next entry...
  for (const entry of result.entries) {
    const headUrl = res.audio[audioIndex++];
    const exampleUrls = entry.examples.map(() => res.audio[audioIndex++]);
    nodes.push(renderEntry(entry, headUrl, exampleUrls, app));
  }
  return nodes;
}

function renderEntry(entry, headUrl, exampleUrls, app) {
  const grammar = [POS[entry.pos] ?? entry.pos, entry.plural, USAGE[entry.usage]].filter(Boolean).join(" · ");
  const card = el("article", { class: "dict-entry" },
    el("div", { class: "dict-head" },
      playButton("▶", { url: headUrl, text: entry.de, cls: "icon-chip" }),
      el("h3", { lang: "de", text: entry.de }),
      grammar ? el("span", { class: "dict-grammar", text: grammar }) : null),
    entry.meaning ? el("p", { class: "dict-meaning", dir: "auto", text: entry.meaning }) : null,
    entry.forms ? el("p", { class: "dict-forms", lang: "de", text: entry.forms }) : null);

  if (entry.examples.length) {
    const list = el("ul", { class: "dict-examples" });
    entry.examples.forEach((ex, i) => {
      list.append(el("li", {},
        playButton("▶", { url: exampleUrls[i], text: ex.de, cls: "icon-chip" }),
        el("span", {},
          el("span", { lang: "de", text: ex.de }),
          ex.tr ? el("span", { class: "dict-tr", dir: "auto", text: ex.tr }) : null)));
    });
    card.append(list);
  }
  if (entry.collocations.length) {
    card.append(el("ul", { class: "vocab" }, ...entry.collocations.map((c) => el("li", { lang: "de", text: c }))));
  }
  if (entry.note) card.append(el("p", { class: "dict-tip", dir: "auto", text: entry.note }));

  const save = actionBtn("+ Ajouter à mes mots", "chip", async () => {
    save.disabled = true;
    try {
      await api.saveWord({ de: entry.de, meaning: entry.meaning, example: entry.examples[0]?.de ?? "" });
      save.textContent = "Ajouté à tes révisions ✓";
      app.refreshJourney();
    } catch (err) {
      save.disabled = false;
      save.textContent = friendlyError(err);
    }
  });
  card.append(el("div", { class: "msg-actions" }, save));
  return card;
}
