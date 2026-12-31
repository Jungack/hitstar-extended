// The admin page: logging in, the decks, a deck's versions, tag changes; a version's own
// page is in version.js.
import {
  attempt, confirmBox, day, del, fill, get, h, patch, post, promptBox, stopPlayer, toast,
  watchJobs, when, whenLoggedOut,
} from "./core.js";
import { errorText, language, setLanguage, t } from "./i18n.js";
import { versionView } from "./version.js";

const main = document.getElementById("main");
let session = null;
// Each page draws in a box of its own and shows only if no newer page was asked for
// since: a slow answer to an older click never replaces the page clicked last.
let latest = 0;

function renderTop() {
  document.title = t("title");
  const route = location.hash || "#/";
  const link = (href, label, active) => h("a", { href, class: active ? "active" : "" }, label);
  fill(document.getElementById("nav"),
    link("#/", t("nav.decks"), !route.startsWith("#/tags")),
    link("#/tags", t("nav.tags"), route.startsWith("#/tags")));
  fill(document.getElementById("lang"), ...["en", "fr"].map((code) => h("button", {
    type: "button", "aria-pressed": String(language() === code), lang: code,
    onclick: () => { setLanguage(code); renderTop(); route_(); },
  }, code.toUpperCase())));
  const logout = document.getElementById("logout");
  logout.textContent = t("logout");
  logout.hidden = !(session?.login && session?.logged_in);
  document.getElementById("player-close").onclick = stopPlayer;
}

// --- logging in -------------------------------------------------------------------------

function loginView() {
  latest += 1;
  const password = h("input", { type: "password", autocomplete: "current-password", "aria-label": t("login.password"), required: true });
  const message = h("p", { class: "muted", role: "status" });
  const button = h("button", { type: "submit", class: "primary" }, t("login.go"));
  const form = h("form", {
    onsubmit: async (event) => {
      event.preventDefault();
      button.disabled = true;
      try {
        await post("/login", { password: password.value });
        session = await get("/session");
        renderTop();
        route_();
      } catch (error) {
        message.textContent = errorText(error);
        message.className = "notice bad";
        password.select();
      } finally {
        button.disabled = false;
      }
    },
  }, h("label", { class: "field" }, t("login.password"), password), button, message);
  const noPassword = session && !session.password_set;
  fill(main, h("div", { class: "panel login" }, h("h1", {}, t("login.title")),
    noPassword ? h("div", { class: "notice warn" }, t("login.no_password"), " ", h("code", {}, "hitstar-extended password")) : null,
    form));
  password.focus();
}

whenLoggedOut(() => {
  if (session) session.logged_in = false;
  renderTop();
  loginView();
});

document.getElementById("logout").addEventListener("click", async () => {
  await attempt(() => post("/logout"));
  session = await get("/session");
  renderTop();
  loginView();
});

// --- decks ------------------------------------------------------------------------------

async function decksView(main) {
  const data = await attempt(() => get("/decks"));
  if (!data) return;
  const name = h("input", { type: "text", maxlength: "100", placeholder: t("decks.new_name"), "aria-label": t("decks.new_name"), required: true });
  const form = h("form", {
    class: "row",
    onsubmit: async (event) => {
      event.preventDefault();
      const answer = await attempt(() => post("/decks", { name: name.value }));
      if (answer) {
        toast(t("decks.created"), "ok");
        location.hash = `#/deck/${answer.deck.deck_id}`;
      }
    },
  }, name, h("button", { type: "submit", class: "primary" }, t("decks.create")));
  fill(main,
    h("h1", {}, t("decks.title")),
    data.decks.length ? null : h("div", { class: "notice" }, t("decks.empty")),
    data.decks.map((deck) => h("div", { class: "panel" },
      h("div", { class: "row" },
        h("h2", { class: "spacer" }, h("a", { href: `#/deck/${deck.deck_id}` }, deck.name)),
        deck.draft ? h("a", { class: "btn", href: `#/version/${deck.draft.version_id}/overview` }, t("decks.open_draft"))
          : deck.latest ? h("a", { class: "btn", href: `#/version/${deck.latest.version_id}/overview` }, t("decks.open_latest")) : null),
      h("p", { class: "muted" },
        deck.latest ? t("decks.latest", { label: deck.latest.label, cards: deck.latest.cards, date: day(deck.latest.committed_at) }) : t("decks.nothing_committed"),
        " · ",
        deck.draft ? t("decks.draft", { cards: deck.draft.cards }) : t("decks.no_draft")))),
    h("div", { class: "panel" }, h("h2", {}, t("decks.new")), h("p", { class: "muted small-text" }, t("decks.new_help")), form));
}

async function deckView(main, deckId) {
  const data = await attempt(() => get(`/decks/${deckId}`));
  if (!data) return;
  const { deck, versions, logs } = data;
  const draft = versions.find((v) => v.status === "draft");
  const labels = new Map(versions.map((v) => [v.version_id, v.label]));
  async function rename() {
    const name = await promptBox(t("deck.rename"), t("deck.name"), deck.name, { help: t("deck.rename_help") });
    if (!name || name === deck.name) return;
    if (await attempt(() => patch(`/decks/${deckId}`, { name }))) { toast(t("saved"), "ok"); route_(); }
  }
  async function remove() {
    const ok = await confirmBox(t("deck.delete"), t("deck.delete_q"), { ok: t("deck.delete"), danger: true, typeToConfirm: deck.name });
    if (!ok) return;
    if (await attempt(() => del(`/decks/${deckId}`, { confirm: deck.name }))) { toast(t("deck.deleted"), "ok"); location.hash = "#/"; }
  }
  async function newDraft(base) {
    const answer = await attempt(() => post(`/decks/${deckId}/drafts`, { base }));
    if (answer) location.hash = `#/version/${answer.version.version_id}/overview`;
  }
  fill(main,
    h("nav", { class: "crumbs" }, h("a", { href: "#/" }, t("nav.decks")), h("span", { class: "sep" }, "›"), deck.name),
    h("div", { class: "row" }, h("h1", { class: "spacer" }, deck.name),
      h("button", { type: "button", onclick: rename }, t("deck.rename")),
      h("button", { type: "button", class: "danger", onclick: remove }, t("deck.delete"))),
    h("div", { class: "panel" },
      h("h2", {}, t("deck.versions")),
      h("p", { class: "muted small-text" }, t("deck.versions_help")),
      h("div", { class: "table-wrap" }, h("table", {},
        h("thead", {}, h("tr", {}, h("th", {}, t("deck.version")), h("th", {}, t("deck.state")), h("th", {}, t("count.cards")),
          h("th", { class: "optional" }, t("count.photos")), h("th", { class: "optional" }, t("deck.based_on")), h("th", {}))),
        h("tbody", {}, versions.map((v) => h("tr", {},
          h("td", {}, h("a", { href: `#/version/${v.version_id}/overview` }, v.status === "draft" ? t("version.draft_title") : v.name ? `${v.label} – ${v.name}` : v.label)),
          h("td", {}, h("span", { class: `badge ${v.status}` }, t(`version.${v.status}`)), " ", h("span", { class: "muted small-text" }, day(v.committed_at || v.created_at))),
          h("td", {}, String(v.cards)),
          h("td", { class: "optional" }, String(v.photos)),
          h("td", { class: "optional" }, v.based_on ? labels.get(v.based_on) || "" : ""),
          h("td", { class: "actions" },
            v.status === "committed" && !draft ? h("button", { type: "button", class: "small", onclick: () => newDraft(v.version_id) }, t("deck.draft_from")) : null)))))),
      draft ? null : h("div", { class: "row" }, h("button", { type: "button", class: "primary", onclick: () => newDraft(null) }, t("deck.new_draft")))),
    h("div", { class: "panel" }, h("h2", {}, t("deck.history")),
      logs.length ? logs.map((entry) => h("div", { class: "list-item small-text" },
        h("span", { class: "muted nowrap" }, when(entry.created_at)), h("span", {}, entry.summary))) : h("p", { class: "muted" }, "—")));
}

// --- tag changes ------------------------------------------------------------------------

async function tagsView(main) {
  const data = await attempt(() => get("/tag-edits"));
  if (!data) return;
  fill(main, h("h1", {}, t("tags.page")), h("p", { class: "muted" }, t("tags.page_help")),
    data.edits.length ? h("div", { class: "panel table-wrap" }, h("table", {},
      h("thead", {}, h("tr", {}, h("th", {}, t("tags.when")), h("th", {}, t("browse.file")), h("th", {}, t("tags.change")), h("th", {}))),
      h("tbody", {}, data.edits.map((edit) => h("tr", {},
        h("td", { class: "nowrap" }, when(edit.created_at)),
        h("td", {}, h("span", { class: "path" }, edit.path)),
        h("td", {}, Object.entries(edit.new_tags).map(([name, value]) => h("div", {}, `${t(`tag.${name}`)}: ${edit.old_tags[name] ?? "∅"} → ${value ?? "∅"}`))),
        h("td", { class: "actions" }, edit.undone_at ? h("span", { class: "badge" }, t("tags.undone"))
          : h("button", { type: "button", class: "small", onclick: async () => {
            if (await attempt(() => post(`/tag-edits/${edit.edit_id}/undo`))) { toast(t("tags.undone_ok"), "ok"); route_(); }
          } }, t("tags.undo")))))))) : h("p", { class: "muted" }, t("tags.none")));
}

// --- routes -----------------------------------------------------------------------------

async function route_() {
  const mine = ++latest;
  renderTop();
  if (!session) {
    const answer = await attempt(() => get("/session"));
    if (mine !== latest) return;
    if (!answer) { fill(main, h("div", { class: "notice bad" }, t("errors.network"))); return; }
    session = answer;
    renderTop();
  }
  if (session.login && !session.logged_in) { loginView(); return; }
  const parts = (location.hash || "#/").slice(2).split("/");
  window.scrollTo(0, 0);
  fill(main, h("p", { class: "loading" }, "…"));
  const view = h("div");
  if (parts[0] === "deck" && parts[1]) await deckView(view, Number(parts[1]));
  else if (parts[0] === "version" && parts[1]) await versionView(view, Number(parts[1]), parts[2]);
  else if (parts[0] === "tags") await tagsView(view);
  else await decksView(view);
  if (mine !== latest) return;
  fill(main, view);
  watchJobs();
}

window.addEventListener("hashchange", route_);
document.documentElement.lang = language();
route_();
