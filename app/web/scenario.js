// "Ta situation": the learner describes the situation they want to practise (typed or
// spoken, in any language), the coach proposes a title and a short description, and
// the learner starts it or asks for a change. Every situation is kept in
// "Mes situations" to practise again; the opening line appears when it starts.

import { api } from "./api.js";
import { micToggle } from "./recorder.js";
import { $, actionBtn, el, friendlyError, icon, player } from "./ui.js";

const DEFAULT_PLACEHOLDER = "Ex. : J'appelle un hôtel pour demander une place d'Ausbildung en cuisine.";
const BASE_PLACEHOLDER = "Ce que tu veux changer (facultatif) : ton métier, la ville, le ton…";

let mainMic = null;
let reviseMic = null; // the shown proposal's mic: replaced with the proposal
let base = null; // the catalogue scenario being personalised: { id, title }
let refresh = async () => {};
let personaliseFn = () => {};

export function stopCustom() {
  mainMic?.cancel();
  reviseMic?.cancel();
}

// Reload "Mes situations" (after a practice, the counts change).
export function refreshCustomScenarios() {
  return refresh();
}

// "Personnaliser" on a catalogue card: the next proposal starts from that scenario.
export function personalise(scenario) {
  personaliseFn(scenario);
}

export function initCustomScenarios(root, app) {
  const form = $("#custom-form", root);
  const input = $("#custom-input", root);
  const status = $("#custom-status", root);
  const proposalBox = $("#custom-proposal", root);
  const baseBox = $("#custom-base", root);
  const savedBox = $("#custom-saved", root);
  let busy = false;

  const setStatus = (text, isError = false) => {
    status.textContent = text;
    status.classList.toggle("error", isError);
  };

  // One request at a time for the whole card; the buttons show it.
  async function run(label, call) {
    if (busy) return null;
    busy = true;
    root.querySelectorAll("button").forEach((b) => { b.disabled = true; });
    setStatus(label);
    try {
      const res = await call();
      setStatus("");
      return res;
    } catch (err) {
      setStatus(friendlyError(err), true);
      return null;
    } finally {
      busy = false;
      root.querySelectorAll("button").forEach((b) => { b.disabled = false; });
    }
  }

  function setBase(scenario) {
    base = scenario ? { id: scenario.id, title: scenario.title } : null;
    input.placeholder = base ? BASE_PLACEHOLDER : DEFAULT_PLACEHOLDER;
    baseBox.hidden = !base;
    baseBox.replaceChildren();
    if (base) {
      baseBox.append(
        document.createTextNode("À partir de : "),
        el("b", { lang: "de", text: base.title }),
        document.createTextNode(" "),
        actionBtn("Retirer", "link-btn", () => setBase(null)));
    }
  }

  async function propose(payload) {
    const res = await run(payload.audio ? "J'écoute ta description…" : "Le coach prépare une proposition…",
      () => api.proposeScenario({
        ...payload, level: app.state.level, explainLang: app.state.lang, baseScenarioId: base?.id,
      }));
    if (!res) return;
    if (res.heard) input.value = res.heard;
    setBase(null);
    showProposal(res);
    refresh();
  }

  function showProposal(s) {
    proposalBox.replaceChildren(renderProposal(s));
    proposalBox.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  function renderProposal(s) {
    const card = el("article", { class: "proposal" },
      el("p", { class: "proposal-label", text: `Proposition · niveau ${s.level}` }),
      el("h3", { lang: "de", text: s.title }),
      el("p", { dir: "auto", lang: s.explain_lang, text: s.description }));

    const reviseForm = el("form", { class: "dict-form revise-form", autocomplete: "off", hidden: true });
    const reviseInput = el("input", {
      type: "text", dir: "auto", maxlength: "600", "aria-label": "Ce que tu veux changer",
      placeholder: "Ce que tu veux changer…",
    });
    const micBtn = micButton("Dire ce que tu veux changer");
    reviseForm.append(reviseInput, sendButton("Envoyer la modification"), micBtn);
    reviseForm.addEventListener("submit", (e) => {
      e.preventDefault();
      const instruction = reviseInput.value.trim();
      if (instruction) revise(s, { instruction });
    });
    reviseMic?.cancel();
    reviseMic = micToggle(micBtn, {
      onFile: (audio) => revise(s, { audio }),
      onStatus: setStatus,
      onStart: () => player.stop(),
      isBusy: () => busy,
      listening: "Dis ce que tu veux changer, puis appuie à nouveau.",
    });

    const left = s.revisions_left;
    const modify = actionBtn("Modifier", "text-btn", () => {
      reviseForm.hidden = !reviseForm.hidden;
      if (!reviseForm.hidden) reviseInput.focus();
    });
    modify.disabled = left === 0;
    card.append(
      el("div", { class: "actions" },
        actionBtn("Commencer", "primary-btn", () => start(s.id)),
        modify,
        el("span", { class: "hint", text: left ? `${left} modification(s) possible(s)` : "Plus de modification possible" })),
      reviseForm);
    return card;
  }

  async function revise(s, payload) {
    const res = await run(payload.audio ? "J'écoute ta modification…" : "Le coach modifie la proposition…",
      () => api.reviseScenario(s.id, payload));
    if (!res) return;
    showProposal(res);
    refresh();
  }

  async function start(id) {
    if (busy) return;
    busy = true;
    setStatus("Préparation de la situation…"); // the first practice writes the opening line
    try {
      if (await app.startCustom(id, { onError: (msg) => setStatus(msg, true) })) setStatus("");
    } finally {
      busy = false;
    }
  }

  refresh = async () => {
    let items;
    try {
      items = await api.customScenarios();
    } catch {
      savedBox.hidden = true;
      return;
    }
    savedBox.hidden = items.length === 0;
    const list = el("ul", { class: "saved-list" });
    for (const s of items) {
      const times = s.practice_count ? `pratiquée ${s.practice_count} fois` : "pas encore pratiquée";
      const del = actionBtn("Supprimer", "link-btn", async () => {
        if (!confirm(`Supprimer « ${s.title} » ? Tes conversations passées restent.`)) return;
        del.disabled = true;
        try {
          await api.deleteCustomScenario(s.id);
          refresh();
        } catch (err) {
          del.disabled = false;
          setStatus(friendlyError(err), true);
        }
      });
      list.append(el("li", {},
        el("div", { class: "saved-text" },
          el("b", { lang: "de", text: s.title }),
          el("span", { class: "hint", dir: "auto", lang: s.explain_lang, text: s.description }),
          el("span", { class: "hint", text: `${s.level} · ${times}` })),
        el("div", { class: "actions" },
          actionBtn("Pratiquer", "chip", () => start(s.id)),
          del)));
    }
    savedBox.replaceChildren(el("h3", { class: "saved-title", text: "Mes situations" }), list);
  };

  personaliseFn = (scenario) => {
    setBase(scenario);
    root.scrollIntoView({ behavior: "smooth", block: "start" });
    input.focus({ preventScroll: true });
  };

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const description = input.value.trim();
    if (!description && !base) {
      setStatus("Décris la situation que tu veux pratiquer.", true);
      return;
    }
    propose({ description });
  });
  mainMic = micToggle($("#custom-mic", root), {
    onFile: (audio) => propose({ audio }),
    onStatus: setStatus,
    onStart: () => player.stop(),
    isBusy: () => busy,
    listening: "Décris la situation, puis appuie à nouveau.",
  });

  setBase(null);
  refresh();
}

function micButton(label) {
  return el("button", { type: "button", class: "send-btn dict-mic", "aria-pressed": "false", "aria-label": label },
    icon("mic"));
}

function sendButton(label) {
  return el("button", { type: "submit", class: "send-btn", "aria-label": label }, icon("send"));
}
