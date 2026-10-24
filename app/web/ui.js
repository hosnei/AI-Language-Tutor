// Shared UI helpers. Everything is built with DOM nodes and textContent, never
// innerHTML: tutor, coach and dictionary texts come from an LLM and are untrusted.

import { api, ApiError } from "./api.js";

export const $ = (sel, root = document) => root.querySelector(sel);

export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children) if (c != null && c !== false) node.append(c);
  return node;
}

// The app's line icons (same drawings as in index.html), as SVG nodes.
const ICONS = {
  mic: [
    ["rect", { x: "9", y: "3", width: "6", height: "11", rx: "3", fill: "currentColor" }],
    ["path", { d: "M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21" }],
  ],
  send: [["path", { d: "M4 12h14M13 6l6 6-6 6" }]],
};

export function icon(name, size = 20) {
  const ns = "http://www.w3.org/2000/svg";
  const make = (tag, attrs) => {
    const node = document.createElementNS(ns, tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    return node;
  };
  const root = make("svg", { viewBox: "0 0 24 24", width: size, height: size, "aria-hidden": "true" });
  const stroke = {
    fill: "none", stroke: "currentColor", "stroke-width": "2",
    "stroke-linecap": "round", "stroke-linejoin": "round",
  };
  for (const [tag, attrs] of ICONS[name]) root.append(make(tag, tag === "path" ? { ...stroke, ...attrs } : attrs));
  return root;
}

export function tpl(id) {
  return document.getElementById(id).content.firstElementChild.cloneNode(true);
}

export function actionBtn(label, cls, onClick, attrs = {}) {
  const b = el("button", { type: "button", class: cls, text: label, ...attrs });
  b.addEventListener("click", onClick);
  return b;
}

// Wrap each fragment's first occurrence in <mark>, using text nodes only.
export function highlight(text, fragments) {
  const frag = document.createDocumentFragment();
  const lower = text.toLowerCase();
  const ranges = [];
  for (const f of fragments.filter(Boolean)) {
    const i = lower.indexOf(f.toLowerCase());
    if (i >= 0 && !ranges.some(([s, e]) => i < e && i + f.length > s)) ranges.push([i, i + f.length]);
  }
  ranges.sort((a, b) => a[0] - b[0]);
  let pos = 0;
  for (const [s, e] of ranges) {
    frag.append(text.slice(pos, s), el("mark", { text: text.slice(s, e) }));
    pos = e;
  }
  frag.append(text.slice(pos));
  return frag;
}

export const ERROR_TYPES = {
  grammar: "grammaire", word_order: "ordre des mots", vocabulary: "vocabulaire", verb: "verbe",
  article: "article", case: "cas", preposition: "préposition", register: "Sie / du",
  spelling: "orthographe", expression: "expression", style: "style",
};

// One mistake: wrong → right, with its type and explanation underneath.
export function errorItem({ original, fix, explanation, type }, lang) {
  const label = ERROR_TYPES[type] ? `${ERROR_TYPES[type]} : ` : "";
  return el("li", {},
    el("span", { class: "pair", lang: "de" },
      el("del", { text: original }), document.createTextNode(" → "), el("mark", { text: fix })),
    el("span", { class: "explain", dir: "auto", lang, text: `${label}${explanation || ""}` }));
}

export function friendlyError(err) {
  if (!(err instanceof ApiError)) return "Une erreur inattendue est survenue.";
  switch (err.code) {
    case "network": return "Connexion perdue. Vérifie internet puis réessaie.";
    case "empty_transcript": return "Je n'ai rien entendu. Appuie sur le micro, parle, puis appuie à nouveau.";
    case "rate_limited": return "Doucement ! Attends quelques secondes avant de réessayer.";
    case "provider_error": return `Le service IA ne répond pas (${err.message}).`;
    case "provider_busy": return "Le service IA gratuit est saturé pour cette minute. Réessaie dans quelques secondes.";
    case "unsupported_media": return "Ce navigateur enregistre dans un format non pris en charge. Écris plutôt.";
    default: return err.message || "La requête a échoué.";
  }
}

// ---------- dates ----------

const timeFmt = new Intl.DateTimeFormat("fr-FR", { hour: "2-digit", minute: "2-digit" });
const dateFmt = new Intl.DateTimeFormat("fr-FR", { dateStyle: "short" });

export function fmtDateTime(iso) {
  const d = new Date(iso);
  return `${dateFmt.format(d)} à ${timeFmt.format(d)}`;
}

export function whenText(iso) {
  const d = new Date(iso);
  const now = new Date();
  if (d <= now) return "dès maintenant";
  const midnight = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const days = Math.round((midnight(d) - midnight(now)) / 86_400_000);
  if (days === 0) return `aujourd'hui vers ${timeFmt.format(d)}`;
  if (days === 1) return `demain vers ${timeFmt.format(d)}`;
  return `le ${dateFmt.format(d)} vers ${timeFmt.format(d)}`;
}

// ---------- Markdown (the context files) ----------

// Bold, strike-through and italics; `_x_` only between word boundaries, so a
// snake_case word is left alone. No look-behind: older Safari would reject it.
const INLINE = /(\*\*[^*\n]+\*\*|~~[^~\n]+~~|\b_[^_\n]+_\b)/;

function inline(text) {
  const frag = document.createDocumentFragment();
  for (const part of text.split(INLINE)) {
    if (!part) continue;
    if (part.length > 4 && part.startsWith("**") && part.endsWith("**")) frag.append(el("strong", { text: part.slice(2, -2) }));
    else if (part.length > 4 && part.startsWith("~~") && part.endsWith("~~")) frag.append(el("del", { text: part.slice(2, -2) }));
    else if (part.length > 2 && part.startsWith("_") && part.endsWith("_")) frag.append(el("em", { text: part.slice(1, -1) }));
    else frag.append(part);
  }
  return frag;
}

// The small subset the context files use: headings, lists, quotes, paragraphs.
export function renderMarkdown(src) {
  const root = el("div", { class: "md" });
  let list = null;
  let para = [];
  const flush = () => {
    if (para.length) root.append(el("p", { dir: "auto" }, inline(para.join(" "))));
    para = [];
  };
  for (const raw of src.split("\n")) {
    const line = raw.trimEnd();
    let m;
    if (!line.trim()) { flush(); list = null; continue; }
    if ((m = line.match(/^(#{1,3})\s+(.*)$/))) {
      flush(); list = null;
      root.append(el(`h${m[1].length + 1}`, { dir: "auto" }, inline(m[2])));
    } else if ((m = line.match(/^[-*]\s+(.*)$/))) {
      flush();
      if (!list) root.append((list = el("ul")));
      list.append(el("li", { dir: "auto" }, inline(m[1])));
    } else if ((m = line.match(/^>\s?(.*)$/))) {
      flush(); list = null;
      root.append(el("blockquote", { dir: "auto" }, inline(m[1])));
    } else {
      list = null;
      para.push(line.trim());
    }
  }
  flush();
  return root;
}

export function downloadText(filename, text) {
  const url = URL.createObjectURL(new Blob([text], { type: "text/markdown;charset=utf-8" }));
  const a = el("a", { href: url, download: filename });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

// ---------- audio ----------

// One player for the whole app: starting a sound stops the previous one.
const blobUrls = new Map();

export const player = {
  current: null,

  stop() {
    this.current?.pause();
    this.current = null;
    if ("speechSynthesis" in window) speechSynthesis.cancel();
  },

  // Server TTS: <audio src> cannot send headers, so the MP3 is fetched once as a blob.
  async play(path) {
    this.stop();
    let url = blobUrls.get(path);
    if (!url) {
      url = await api.audioUrl(path);
      blobUrls.set(path, url);
    }
    this.current = new Audio(url);
    await this.current.play();
  },

  // Fallback when the server does not synthesize speech (TTS_PROVIDER=browser).
  say(text, rate = 1) {
    this.stop();
    if (!("speechSynthesis" in window)) return;
    const u = new SpeechSynthesisUtterance(text);
    u.lang = "de-DE";
    u.rate = rate;
    const voice = speechSynthesis.getVoices().find((v) => v.lang?.startsWith("de"));
    if (voice) u.voice = voice;
    speechSynthesis.speak(u);
  },
};

export function playButton(label, { url, text, rate = 0.95, cls = "chip play" }) {
  const btn = actionBtn(label, cls, async () => {
    try {
      if (url) await player.play(url);
      else player.say(text, rate);
    } catch (err) {
      if (err?.name !== "NotAllowedError") btn.title = "Lecture audio impossible";
    }
  }, { "aria-label": `Écouter : ${text}` });
  return btn;
}
