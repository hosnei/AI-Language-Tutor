// "Mon parcours" (home card) and "Mon dossier" (the context files the coach uses).

import { api } from "./api.js";
import { actionBtn, downloadText, el, fmtDateTime, renderMarkdown, whenText } from "./ui.js";

const LEVEL_INDEX = { A1: 1, A2: 2, B1: 3, B2: 4 };
const EXAMS = { goethe: "Goethe", telc: "telc", osd: "ÖSD" };
const CRITERIA = {
  task: "Tâche",
  coherence: "Cohérence",
  vocabulary: "Vocabulaire",
  grammar: "Grammaire",
  fluency: "Fluidité",
};
const SVG = "http://www.w3.org/2000/svg";

function meter(pct, label) {
  const bar = el("span", { class: "meter", role: "img", "aria-label": label });
  bar.append(el("i", { style: `width:${Math.max(0, Math.min(100, pct))}%` }));
  return bar;
}

function etaText(eta) {
  if (!eta) return null;
  if (eta.basis === "reached") return "Objectif atteint selon ton coach. Prépare l'examen blanc !";
  const lo = Math.round(eta.weeks_min);
  const hi = Math.round(eta.weeks_max);
  const span = lo === hi ? `${lo} semaines` : `${lo} à ${hi} semaines`;
  return eta.basis === "measured"
    ? `Temps estimé : ${span} (mesuré sur tes progrès)`
    : `Temps estimé : ${span} (estimation du coach, pas encore mesurée)`;
}

// Level over time as a tiny line chart, with the target as a dashed line.
function sparkline(points, target) {
  const goal = LEVEL_INDEX[target] ?? 3;
  const values = points.map((p) => p.theta);
  const lo = Math.min(...values, goal - 1) - 0.1;
  const hi = Math.max(...values, goal) + 0.1;
  const w = 220;
  const h = 46;
  const x = (i) => (points.length === 1 ? w / 2 : (i / (points.length - 1)) * (w - 8) + 4);
  const y = (v) => h - 4 - ((v - lo) / (hi - lo)) * (h - 8);
  const svg = document.createElementNS(SVG, "svg");
  svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
  svg.setAttribute("class", "sparkline");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", `Évolution du niveau sur ${points.length} évaluations`);
  const goalLine = document.createElementNS(SVG, "line");
  for (const [k, v] of Object.entries({ x1: 0, x2: w, y1: y(goal), y2: y(goal), class: "spark-target" })) {
    goalLine.setAttribute(k, v);
  }
  const line = document.createElementNS(SVG, "polyline");
  line.setAttribute("points", points.map((p, i) => `${x(i)},${y(p.theta)}`).join(" "));
  line.setAttribute("class", "spark-line");
  const dot = document.createElementNS(SVG, "circle");
  dot.setAttribute("cx", x(points.length - 1));
  dot.setAttribute("cy", y(values.at(-1)));
  dot.setAttribute("r", 3.5);
  dot.setAttribute("class", "spark-dot");
  svg.append(goalLine, line, dot);
  return svg;
}

function statusLine(j) {
  if (j.evaluating) return "Ton coach analyse tes réponses…";
  if (j.pending_answers > 0 && j.next_evaluation_at) {
    return `${j.pending_answers} réponse(s) en attente · prochaine évaluation ${whenText(j.next_evaluation_at)}`;
  }
  if (j.evaluation) return `Évalué le ${fmtDateTime(j.evaluation.date)} · réponds pour la prochaine évaluation`;
  return "Ton coach évalue tes réponses une fois par jour.";
}

export function renderJourney(root, j, app) {
  const target = j.target_level;
  const exam = EXAMS[j.profile?.target_exam] ?? "Goethe";
  const parts = [
    el("div", { class: "card-head" },
      el("h2", { id: "journey-title", class: "card-title", text: "Mon parcours" }),
      actionBtn("Mon dossier", "link-btn", () => app.go("#/dossier"))),
  ];

  if (!j.profile) {
    parts.push(
      el("p", { text: "Dis à ton coach ce que tu vises (examen, niveau, Ausbildung) : il adaptera chaque conversation à toi." }),
      actionBtn("Créer mon profil", "primary-btn", () => app.go("#/profil")),
    );
  } else if (!j.evaluation) {
    parts.push(j.placement_done
      ? el("p", { text: "Ton coach prépare ta première évaluation. Reviens dans un instant." })
      : el("p", { text: "Passe le test de niveau (6 questions, environ 5 minutes) pour que ton coach connaisse ton point de départ." }));
    if (!j.placement_done) {
      parts.push(actionBtn("Passer le test de niveau", "primary-btn", () => app.startSession("einstufung", "A2")));
    }
  }

  const ev = j.evaluation;
  if (ev) {
    const pct = ev.readiness_pct ?? 0;
    parts.push(
      el("div", { class: "level-row" },
        el("span", { class: "level-big", text: ev.level_label }),
        el("span", { class: "level-goal" },
          document.createTextNode(`niveau estimé · objectif ${exam} ${target}`),
          ev.confidence === "low" ? el("small", { text: " (estimation encore incertaine)" }) : null)),
      el("div", { class: "readiness" },
        meter(pct, `${pct} % du chemin vers ${target}`),
        el("span", { text: `${pct} % du chemin vers ${target}` })),
    );
    if (ev.interview_pct !== null && ev.interview_pct !== undefined) {
      parts.push(el("div", { class: "readiness small" },
        meter(ev.interview_pct, `Entretien : ${ev.interview_pct} %`),
        el("span", { text: `Entretien d'Ausbildung : ${ev.interview_pct} %` })));
    }
    const eta = etaText(ev.eta);
    if (eta) parts.push(el("p", { class: "eta", text: eta }));

    const crit = el("ul", { class: "criteria" });
    for (const [key, label] of Object.entries(CRITERIA)) {
      const c = ev.criteria[key];
      if (!c || c.level === null) continue;
      const width = (c.level / (LEVEL_INDEX[target] ?? 3)) * 100;
      crit.append(el("li", { class: key === ev.weakest ? "weakest" : null, title: c.comment || null },
        el("span", { class: "crit-name", text: label }),
        meter(width, `${label} : ${c.label}`),
        el("span", { class: "crit-level", text: c.label })));
    }
    parts.push(crit);
    if (j.timeline.length >= 2) parts.push(sparkline(j.timeline, target));
    if (ev.message) parts.push(el("blockquote", { class: "coach-quote", dir: "auto", text: ev.message }));
    if (ev.recommended) {
      const r = ev.recommended;
      parts.push(el("div", { class: "next-step" },
        el("p", { class: "next-label", text: "Prochaine étape conseillée" }),
        actionBtn(`${r.title} (${r.level})`, "primary-btn", () => app.startSession(r.id, r.level), { lang: "de" }),
        r.why ? el("p", { class: "next-why", dir: "auto", text: r.why }) : null));
    }
  }

  parts.push(
    el("p", { class: "journey-status", role: "status", text: statusLine(j) }),
    el("ul", { class: "stats" },
      el("li", { text: `${j.stats.streak_days} jour(s) d'affilée` }),
      el("li", { text: `${Math.round(j.stats.minutes_7d)} min cette semaine` }),
      el("li", { text: `${j.stats.answers_7d} réponses en 7 jours` })),
    el("div", { class: "actions" },
      actionBtn(j.due_reviews ? `Réviser (${j.due_reviews})` : "Réviser", j.due_reviews ? "primary-btn" : "text-btn", () => app.go("#/reviser")),
      actionBtn("Mon profil", "text-btn", () => app.go("#/profil"))),
  );
  root.replaceChildren(...parts);
  root.hidden = false;
}

// ---------- Mon dossier ----------

export async function renderDossierPage(body, app) {
  const { files } = await api.context();
  let current = app.state.dossierFile && files.some((f) => f.name === app.state.dossierFile)
    ? app.state.dossierFile
    : files[0].name;

  const tabs = el("div", { class: "tabs", role: "tablist", "aria-label": "Fichiers" });
  const panel = el("article", { class: "file", role: "tabpanel", tabindex: "0" });

  function show(name) {
    current = name;
    app.state.dossierFile = name;
    const file = files.find((f) => f.name === name);
    for (const t of tabs.children) t.setAttribute("aria-selected", String(t.dataset.name === name));
    panel.replaceChildren(
      el("p", { class: "file-meta" },
        el("code", { text: file.name }),
        document.createTextNode(file.updated_at ? ` · mis à jour le ${fmtDateTime(file.updated_at)}` : "")),
      renderMarkdown(file.content),
      el("div", { class: "actions" },
        actionBtn("Télécharger ce fichier", "text-btn", () => downloadText(file.name, file.content)),
        actionBtn("Tout télécharger", "text-btn", () => downloadText(
          "mon-dossier-sprechstunde.md",
          files.map((f) => f.content).join("\n---\n\n"),
        ))),
    );
  }

  for (const f of files) {
    const t = actionBtn(f.title, "chip tab", () => show(f.name), { role: "tab", "data-name": f.name });
    tabs.append(t);
  }
  body.replaceChildren(
    el("p", { class: "intro", text: "Voici tout ce que ton coach sait de toi et utilise pour t'accompagner. Il met ce dossier à jour une fois par jour à partir de tes réponses." }),
    tabs,
    panel,
  );
  show(current);
}
