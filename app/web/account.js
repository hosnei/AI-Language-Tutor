// "Mon compte" (login, sign-up, logout) and "Mon profil" (what the coach adapts to).

import { api, resetLearnerId, setLearnerId } from "./api.js";
import { actionBtn, el, friendlyError } from "./ui.js";

const FIELDS = [
  "Pflegefachmann / Pflegefachfrau",
  "Medizinische/r Fachangestellte/r",
  "Mechatroniker/in",
  "Kfz-Mechatroniker/in",
  "Elektroniker/in",
  "Anlagenmechaniker/in SHK",
  "Fachinformatiker/in",
  "Fachkraft für Lagerlogistik",
  "Koch / Köchin",
  "Hotelfachmann / Hotelfachfrau",
  "Bäcker/in",
  "Erzieher/in",
];

function field(label, input, hint) {
  const id = input.id;
  return el("div", { class: "field" },
    el("label", { for: id, text: label }),
    input,
    hint ? el("p", { class: "hint", text: hint }) : null);
}

function segmented(name, legend, options, value) {
  const set = el("fieldset", { class: "segmented" }, el("legend", { text: legend }));
  for (const [v, label] of options) {
    set.append(el("label", {},
      el("input", { type: "radio", name, value: v, checked: v === value }),
      el("span", { text: label })));
  }
  return set;
}

// ---------- Mon compte ----------

export function renderAccountPage(body, app) {
  const me = app.state.me;
  if (me.authenticated) {
    body.replaceChildren(
      el("p", {}, document.createTextNode("Connecté en tant que "), el("b", { text: me.email })),
      el("p", { class: "intro", text: "Ton parcours (profil, évaluations, révisions, conversations) est enregistré sur ton compte : tu le retrouves sur tous tes appareils." }),
      el("div", { class: "actions" },
        actionBtn("Se déconnecter", "text-btn", async () => {
          try { await api.logout(); } catch { /* the cookie is cleared anyway on next login */ }
          resetLearnerId(); // this browser continues as a new anonymous learner
          app.state.me = { authenticated: false };
          app.go("#/");
        })),
    );
    return;
  }

  let mode = "signup";
  const status = el("p", { class: "status", role: "status" });
  const tabs = el("div", { class: "tabs", role: "tablist" });
  const formHost = el("div");

  function renderForm() {
    for (const t of tabs.children) t.setAttribute("aria-selected", String(t.dataset.mode === mode));
    const email = el("input", { id: "auth-email", type: "email", required: true, autocomplete: "email", maxlength: "254" });
    const password = el("input", {
      id: "auth-password", type: "password", required: true, minlength: "8", maxlength: "256",
      autocomplete: mode === "signup" ? "new-password" : "current-password",
    });
    const name = el("input", { id: "auth-name", type: "text", maxlength: "80", autocomplete: "given-name" });
    const submit = el("button", { type: "submit", class: "primary-btn", text: mode === "signup" ? "Créer mon compte" : "Se connecter" });
    const form = el("form", { class: "form" },
      mode === "signup" ? field("Prénom (facultatif)", name) : null,
      field("E-mail", email),
      field("Mot de passe", password, mode === "signup" ? "Au moins 8 caractères." : null),
      el("p", { class: "hint", text: mode === "signup"
        ? "Ce que tu as déjà fait sur cet appareil sera rattaché à ton compte."
        : "Ce que tu as fait sur cet appareil sans compte ne sera pas ajouté à ce compte." }),
      submit);
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      submit.disabled = true;
      status.textContent = "";
      status.classList.remove("error");
      try {
        const payload = { email: email.value, password: password.value };
        const me = mode === "signup"
          ? await api.signup({ ...payload, display_name: name.value })
          : await api.login(payload);
        app.state.me = me;
        app.state.authExpired = false;
        setLearnerId(me.learner_id);
        app.go("#/");
      } catch (err) {
        status.textContent = friendlyError(err);
        status.classList.add("error");
        submit.disabled = false;
      }
    });
    formHost.replaceChildren(form);
  }

  for (const [m, label] of [["signup", "Créer un compte"], ["login", "Se connecter"]]) {
    tabs.append(actionBtn(label, "chip tab", () => { mode = m; renderForm(); }, { role: "tab", "data-mode": m }));
  }
  const parts = [];
  if (app.state.authExpired) {
    parts.push(el("p", { class: "notice", text: "Ce parcours appartient à un compte : connecte-toi pour le retrouver." }),
      actionBtn("Continuer sans compte (nouveau parcours)", "link-btn", () => {
        resetLearnerId();
        app.state.authExpired = false;
        app.go("#/");
      }));
  } else {
    parts.push(el("p", { class: "intro", text: "Un compte garde ton parcours en sécurité et te permet de le retrouver sur ton téléphone comme sur ton ordinateur." }));
  }
  body.replaceChildren(...parts, tabs, formHost, status);
  renderForm();
}

// ---------- Mon profil ----------

export async function renderProfilePage(body, app) {
  const p = await api.profile();
  const examDate = el("input", { id: "pf-date", type: "date", value: p.exam_date ?? "" });
  const fieldInput = el("input", {
    id: "pf-field", type: "text", maxlength: "120", list: "pf-fields", value: p.ausbildung_field,
    placeholder: "par ex. Pflegefachmann", lang: "de",
  });
  const fieldList = el("datalist", { id: "pf-fields" }, ...FIELDS.map((f) => el("option", { value: f })));
  const interests = el("input", {
    id: "pf-interests", type: "text", maxlength: "300", value: p.interests, placeholder: "football, cuisine, informatique…",
  });
  // Always offer the saved value, or the browser would silently select the first option.
  const choices = [...new Set([60, 90, 120, 150, 180, 240, 300, 420, p.weekly_goal_min])].sort((a, b) => a - b);
  const weekly = el("select", { id: "pf-weekly" },
    ...choices.map((m) =>
      el("option", { value: String(m), selected: m === p.weekly_goal_min, text: `${m} minutes (${Math.round(m / 7)} min par jour)` })));

  const status = el("p", { class: "status", role: "status" });
  const submit = el("button", { type: "submit", class: "primary-btn", text: "Enregistrer" });
  const form = el("form", { class: "form" },
    segmented("pf-level", "Niveau visé", [["A2", "A2"], ["B1", "B1"], ["B2", "B2"]], p.target_level),
    segmented("pf-exam", "Examen", [["goethe", "Goethe"], ["telc", "telc"], ["osd", "ÖSD"]], p.target_exam),
    field("Date de l'examen (si tu la connais)", examDate),
    field("Ausbildung visée", fieldInput, "Le tuteur s'en sert pour les entretiens et les exemples."),
    fieldList,
    field("Centres d'intérêt", interests, "Pour des conversations qui te parlent."),
    segmented("pf-lang", "Explications en", [["fr", "Français"], ["ar", "العربية"], ["en", "English"]], p.explain_lang),
    field("Temps de pratique visé par semaine", weekly),
    submit,
    status);

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    submit.disabled = true;
    const value = (name) => form.querySelector(`input[name=${name}]:checked`)?.value;
    try {
      const saved = await api.saveProfile({
        target_level: value("pf-level"),
        target_exam: value("pf-exam"),
        exam_date: examDate.value || null,
        ausbildung_field: fieldInput.value,
        interests: interests.value,
        explain_lang: value("pf-lang"),
        weekly_goal_min: Number(weekly.value),
      });
      app.setLang(saved.explain_lang);
      if (saved.placement_done_at) {
        app.go("#/");
        return;
      }
      body.replaceChildren(
        el("p", { class: "ok-line", text: "Profil enregistré." }),
        el("p", { text: "Dernière étape : le test de niveau. 6 questions qui deviennent plus difficiles, environ 5 minutes. Ton coach saura d'où tu pars." }),
        el("div", { class: "actions" },
          actionBtn("Passer le test de niveau", "primary-btn", () => app.startSession("einstufung", "A2")),
          actionBtn("Plus tard", "text-btn", () => app.go("#/"))),
      );
    } catch (err) {
      status.textContent = friendlyError(err);
      status.classList.add("error");
      submit.disabled = false;
    }
  });

  body.replaceChildren(
    p.exists ? el("p", { class: "intro", text: "Ton coach adapte les conversations et ses conseils à ces informations." })
      : el("p", { class: "intro", text: "Quelques questions pour que ton coach s'adapte à toi. Tu pourras tout modifier plus tard." }),
    form,
  );
}
