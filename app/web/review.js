// "Réviser": the rules and words due today, one card at a time (spaced repetition).

import { api } from "./api.js";
import { actionBtn, el, friendlyError, playButton } from "./ui.js";

const GRADES = [
  ["again", "Encore", "Je ne savais pas : revoir dans 10 minutes"],
  ["good", "Bien", "Je savais"],
  ["easy", "Facile", "Trop facile : revoir beaucoup plus tard"],
];

export async function renderReviewPage(body, app) {
  const { cards, due } = await api.reviewDue();
  if (!cards.length) {
    await renderEmpty(body, app);
    return;
  }
  let index = 0;
  let done = 0;

  function show() {
    const card = cards[index];
    if (!card) {
      body.replaceChildren(
        el("p", { class: "ok-line", text: `Bravo, ${done} carte(s) révisée(s) !` }),
        el("p", { text: due > cards.length ? "Il en reste d'autres : continue quand tu veux." : "Tout est à jour pour aujourd'hui." }),
        el("div", { class: "actions" },
          due > cards.length ? actionBtn("Continuer", "primary-btn", () => renderReviewPage(body, app)) : null,
          actionBtn("Retour au parcours", "text-btn", () => app.go("#/"))),
      );
      app.refreshJourney();
      return;
    }
    const isRule = card.kind === "rule";
    // A rule card's audio would give the answer away, so it is only offered after the reveal.
    const listen = playButton("▶ Écouter", { url: null, text: isRule ? card.back : card.front });
    const answer = el("div", { class: "flash-answer", hidden: true },
      el("p", { class: "flash-back", lang: isRule ? "de" : null, dir: "auto" },
        isRule ? el("mark", { text: card.back }) : document.createTextNode(card.back)),
      card.example ? el("p", { class: "flash-example", dir: "auto", text: card.example }) : null,
      isRule ? listen : null,
      el("div", { class: "grades" },
        ...GRADES.map(([grade, label, title]) => actionBtn(label, grade === "good" ? "primary-btn" : "text-btn", async (e) => {
          e.currentTarget.disabled = true;
          try {
            await api.grade(card.id, grade);
            done += 1;
            index += 1;
            show();
          } catch (err) {
            e.currentTarget.disabled = false;
            e.currentTarget.title = friendlyError(err);
          }
        }, { title }))));
    const reveal = actionBtn("Voir la réponse", "primary-btn", () => {
      answer.hidden = false;
      reveal.hidden = true;
      answer.querySelector(".grades button.primary-btn")?.focus();
    });

    body.replaceChildren(
      el("p", { class: "flash-progress", text: `${index + 1} / ${cards.length}` }),
      el("article", { class: "flashcard" },
        el("p", { class: "flash-kind", text: isRule ? "Corrige cette phrase" : "Que veut dire… ?" }),
        el("p", { class: "flash-front", lang: "de" },
          isRule ? el("del", { text: card.front }) : document.createTextNode(card.front)),
        isRule ? null : listen,
        reveal,
        answer),
    );
    reveal.focus();
  }
  show();
}

async function renderEmpty(body, app) {
  const { cards } = await api.reviewCards();
  const words = cards.filter((c) => c.kind === "word");
  body.replaceChildren(
    el("p", { class: "ok-line", text: "Rien à réviser pour l'instant." }),
    el("p", { text: "Tes cartes arrivent de deux façons : les règles et les mots que ton coach repère chaque jour dans tes réponses, et les mots que tu ajoutes depuis le dictionnaire." }),
    words.length ? el("h2", { class: "section-title", text: `Mes mots (${words.length})` }) : null,
    words.length ? el("ul", { class: "word-list" }, ...words.map((w) => el("li", {},
      el("b", { lang: "de", text: w.front }),
      el("span", { dir: "auto", text: w.back }),
      el("span", { class: "when", text: `révision ${new Date(w.due_at).toLocaleDateString("fr-FR")}` })))) : null,
    el("div", { class: "actions" }, actionBtn("Retour au parcours", "text-btn", () => app.go("#/"))),
  );
}
