// A version of a deck: overview, songs, photos, cards (which photo on which card),
// settings and prints. A draft can change; a committed version only prints.
import {
  add, API, attempt, closeModal, confirmBox, day, del, fileName, fill, get, h, openModal, patch,
  play, post, promptBox, put, settled, showError, size, songText, thumbUrl, toast,
} from "./core.js";
import { libraryBrowser, photoView, viewSwitch } from "./browser.js";
import { editTags, pickPhoto, previewCard, showPhoto } from "./dialogs.js";
import { t } from "./i18n.js";

const TABS = ["overview", "songs", "photos", "cards", "settings", "prints"];
const SETTINGS = [
  ["match", ["year", "random"]],
  ["year_fallback", ["nearest", "any", "none"]],
  ["crop", ["center", "smart"]],
  ["card_w_cm", { step: "0.1", min: "1", max: "100" }],
  ["card_h_cm", { step: "0.1", min: "1", max: "100" }],
  ["page", ["A4", "Letter", "grid"]],
  ["rows", { step: "1", min: "1", max: "20" }],
  ["cols", { step: "1", min: "1", max: "20" }],
  ["margin_mm", { step: "0.5", min: "0", max: "100" }],
  ["spacing_mm", { step: "0.5", min: "0", max: "100" }],
  ["corner_radius_mm", { step: "0.5", min: "0", max: "50" }],
  ["duplex", ["long-edge", "short-edge", "none"]],
  ["qr_error_correction", ["M", "H"]],
  ["output_format", ["pdf", "jpg", "both"]],
  ["jpg_dpi", { step: "1", min: "72", max: "1200" }],
];
const PRINTS = ["all", "changes", "selection", "test-sheet"];

function statusBadge(status) {
  return status === "same" ? null : h("span", { class: `badge ${status}` }, t(`status.${status}`));
}

function number(card) {
  return card.card_number ?? t("card.new_number");
}

export async function versionView(main, vid, tab) {
  const state = {
    vid,
    tab: TABS.includes(tab) ? tab : "overview",
    data: null,
    selection: new Set(),
    songsMode: sessionStorage.getItem("hitstar.songsMode") || "version",
    photosMode: sessionStorage.getItem("hitstar.photosMode") || "version",
    songSearch: "",
    cardFilter: "all",
    cardSearch: "",
    photoFilter: "all",
    photoSelection: new Set(),
    songSelection: new Set(),
    content: null,
    stale: false,
  };
  const editable = () => state.data.version.status === "draft" && !state.data.busy;

  async function reload() {
    try {
      state.data = await get(`/versions/${vid}`);
    } catch (error) {
      showError(error);
      fill(main, h("p", {}, h("a", { href: "#/" }, t("nav.decks"))));
      return false;
    }
    return true;
  }

  let refreshTimer = null;
  // After changes in the library browser: the counts, a moment later.
  function refreshSoon() {
    clearTimeout(refreshTimer);
    refreshTimer = setTimeout(async () => {
      if (await reload()) renderHeader();
    }, 1200);
  }

  async function change(action, { message = null } = {}) {
    const result = await attempt(async () => settled(await action()));
    if (result !== null) {
      if (message) toast(typeof message === "function" ? message(result) : message, "ok");
      if (await reload()) render();
    }
    return result;
  }

  // --- the frame -------------------------------------------------------------------------

  const header = h("div");
  const tabs = h("nav", { class: "tabs" });
  const body = h("div");

  function renderHeader() {
    const { deck, version, versions, busy } = state.data;
    const pick = h("select", { "aria-label": t("version.switch"), onchange: () => { location.hash = `#/version/${pick.value}/${state.tab}`; } },
      versions.map((v) => h("option", { value: String(v.version_id), selected: v.version_id === version.version_id },
        `${v.label}${v.name ? ` – ${v.name}` : ""}`)));
    const counts = state.data.report.counts;
    fill(header,
      h("nav", { class: "crumbs" }, h("a", { href: "#/" }, t("nav.decks")), h("span", { class: "sep" }, "›"),
        h("a", { href: `#/deck/${deck.deck_id}` }, deck.name), h("span", { class: "sep" }, "›"), pick),
      h("div", { class: "row" },
        h("h1", {}, version.status === "draft" ? t("version.draft_title") : version.name ? `${version.label} – ${version.name}` : version.label),
        h("span", { class: `badge ${version.status}` }, t(`version.${version.status}`)),
        h("span", { class: "muted" }, t("version.counts", { cards: counts.cards, photos: counts.photos }))),
      busy ? h("div", { class: "notice" }, t("version.busy")) : null);
    fill(tabs, ...TABS.map((name) => h("a", {
      href: `#/version/${vid}/${name}`, class: name === state.tab ? "active" : "",
      "aria-current": name === state.tab ? "page" : null,
    }, t(`tab.${name}`))));
  }

  function render() {
    renderHeader();
    const view = { overview, songs, photos, cards, settings, prints }[state.tab];
    fill(body, view());
  }

  // --- overview --------------------------------------------------------------------------

  function problemLine(item, cards) {
    const card = cards.get(item.card_id);
    const who = card ? `${number(card)} · ${songText(card)}` : "";
    const actions = [];
    if (item.code === "card.missing_tags" && item.path) {
      actions.push(h("button", { type: "button", class: "small", onclick: () => editTags(item.path, async () => { if (await reload()) render(); }) }, t("tags.edit")));
    }
    if (["card.song_missing", "card.song_changed"].includes(item.code) && editable()) {
      actions.push(h("button", { type: "button", class: "small danger", onclick: () => change(() => post(`/versions/${vid}/remove`, { kind: "music", ids: [item.card_id] })) }, t("card.take_out")));
    }
    return h("li", { class: "list-item" }, h("span", { class: "spacer" },
      t(`problem.${item.code}`, { ...item, who, tags: (item.tags || []).map((name) => t(`tag.${name}`)).join(", ") }),
      item.path ? h("div", { class: "path" }, item.path) : null), actions);
  }

  function overview() {
    const { version, report, versions } = state.data;
    const counts = report.counts;
    const cards = new Map(report.cards.map((card) => [card.card_id, card]));
    const base = versions.find((v) => v.version_id === version.based_on);
    const hasDraft = versions.some((v) => v.status === "draft");
    const missingFiles = report.cards.some((card) => card.song_problem) || report.counts.photos_missing > 0;
    const stat = (value, label) => h("div", { class: "stat" }, h("b", {}, String(value)), h("span", {}, label));
    const box = h("div", {},
      h("div", { class: "panel" },
        h("p", { class: "muted" }, version.status === "draft"
          ? t(base ? "version.draft_from" : "version.draft_new", { date: day(version.created_at), base: base?.label })
          : t("version.committed_on", { date: day(version.committed_at) })),
        h("div", { class: "stats" },
          stat(counts.cards, t("count.cards")),
          stat(counts.new, t("count.new")),
          stat(counts.changed, t("count.changed")),
          stat(counts.back, t("count.back")),
          stat(counts.removed, t("count.removed")),
          stat(`${counts.photos_used} / ${counts.photos}`, t("count.photos"))),
        report.base ? h("p", { class: "muted small-text" }, t("version.compared", { base: report.base })) : null));
    if (report.needs.length) {
      add(box, h("div", { class: "panel" }, h("h2", {}, t("version.needs")),
        h("p", { class: "muted small-text" }, t("version.needs_help")),
        h("ul", { class: "plain" }, report.needs.map((item) => problemLine(item, cards)))));
    }
    if (report.warnings.length) {
      add(box, h("div", { class: "panel" }, h("h2", {}, t("version.warnings")),
        h("ul", { class: "plain" }, report.warnings.map((item) => problemLine(item, cards)))));
    }
    const actions = h("div", { class: "panel" }, h("h2", {}, t("version.actions")));
    if (version.status === "draft") {
      add(actions,
        h("p", {}, t("version.commit_help")),
        h("div", { class: "row" },
          h("button", { type: "button", class: "primary", disabled: !editable() || report.needs.length > 0, onclick: commit }, t("version.commit")),
          missingFiles ? h("button", { type: "button", onclick: relink, disabled: !!state.data.busy }, t("version.relink")) : null,
          h("span", { class: "spacer" }),
          h("button", { type: "button", class: "danger", disabled: !editable(), onclick: discard }, t("version.discard"))));
    } else {
      add(actions,
        h("p", {}, t("version.committed_help")),
        h("div", { class: "row" },
          hasDraft ? h("a", { class: "btn primary", href: `#/version/${versions.find((v) => v.status === "draft").version_id}/overview` }, t("version.open_draft"))
            : h("button", { type: "button", class: "primary", onclick: newDraft }, t("version.new_from", { label: version.label })),
          h("button", { type: "button", onclick: rename }, t("version.rename")),
          missingFiles ? h("button", { type: "button", onclick: relink }, t("version.relink")) : null,
          h("a", { class: "btn", href: `#/version/${vid}/prints` }, t("tab.prints"))));
    }
    add(box, actions);
    if (state.data.base_url_unusable) {
      add(box, h("div", { class: "notice warn" }, t("version.base_url", { url: state.data.base_url })));
    }
    return box;
  }

  async function commit() {
    const name = await promptBox(t("version.commit"), t("version.commit_name"), "", { help: t("version.commit_name_help"), ok: t("version.commit"), allowEmpty: true });
    if (name === null) return;
    await change(() => post(`/versions/${vid}/commit`, { name: name || null }), {
      message: (result) => t("version.committed_ok", { label: result.version.label, n: result.counts.new }),
    });
  }

  async function discard() {
    if (!(await confirmBox(t("version.discard"), t("version.discard_q"), { ok: t("version.discard"), danger: true }))) return;
    const done = await attempt(() => del(`/versions/${vid}`));
    if (done) {
      toast(t("version.discarded"), "ok");
      location.hash = `#/deck/${state.data.deck.deck_id}`;
    }
  }

  async function newDraft() {
    const answer = await attempt(() => post(`/decks/${state.data.deck.deck_id}/drafts`, { base: vid }));
    if (answer) location.hash = `#/version/${answer.version.version_id}/overview`;
  }

  async function rename() {
    const name = await promptBox(t("version.rename"), t("version.name"), state.data.version.name || "", { help: t("version.rename_help"), allowEmpty: true });
    if (name === null) return;
    await change(() => patch(`/versions/${vid}`, { name: name || null }), { message: t("saved") });
  }

  async function relink() {
    await change(() => post(`/versions/${vid}/relink`, { folders: [] }), {
      message: (result) => t("version.relinked", { songs: result.songs.found.length, photos: result.photos.found.length, missing: result.songs.missing + result.photos.missing }),
    });
  }

  // --- songs -----------------------------------------------------------------------------

  // "In this version" or the library: switching shows the version as it is now.
  function modeSwitch(key) {
    const current = state[key];
    const pick = async (mode) => {
      state[key] = mode;
      sessionStorage.setItem(`hitstar.${key}`, mode);
      clearTimeout(refreshTimer);
      if (await reload()) render();
    };
    const make = (mode, label) => h("button", { type: "button", "aria-pressed": String(current === mode), onclick: () => pick(mode) }, label);
    return h("div", { class: "switch", role: "group" }, make("version", t("mode.version")), make("library", editable() ? t("mode.library_add") : t("mode.library")));
  }

  function songs() {
    const box = h("div");
    const switcher = modeSwitch("songsMode");
    if (state.songsMode === "library") {
      add(box, h("div", { class: "row" }, switcher),
        h("p", { class: "muted small-text" }, editable() ? t("songs.library_help") : t("songs.library_readonly")),
        libraryBrowser({ kind: "music", versionId: vid, editable: editable(), onChanged: refreshSoon }));
      return box;
    }
    const search = h("input", { type: "search", placeholder: t("search"), value: state.songSearch, "aria-label": t("search") });
    const table = h("div");
    const words = () => state.songSearch.toLowerCase().split(/\s+/).filter(Boolean);
    const matches = (card) => words().every((word) => `${card.artist} ${card.title} ${card.album} ${card.year} ${card.card_number ?? ""} ${card.song_path}`.toLowerCase().includes(word));
    function renderTable() {
      const cards = state.data.report.cards.filter(matches);
      const canEdit = editable();
      const selected = state.songSelection;
      const removeSelected = h("button", {
        type: "button", class: "small danger", disabled: !selected.size,
        onclick: () => change(() => post(`/versions/${vid}/remove`, { kind: "music", ids: [...selected] }), { message: (r) => t("browse.removed_songs", { n: r.removed }) }).then(() => selected.clear()),
      }, t("songs.remove_selected", { n: selected.size }));
      fill(table,
        canEdit ? h("div", { class: "row" }, removeSelected) : null,
        h("div", { class: "table-wrap" }, h("table", {},
          h("thead", {}, h("tr", {},
            canEdit ? h("th", {}, h("input", { type: "checkbox", "aria-label": t("select_all"), checked: cards.length > 0 && cards.every((c) => selected.has(c.card_id)), onchange: (event) => { for (const c of cards) { if (event.target.checked) selected.add(c.card_id); else selected.delete(c.card_id); } renderTable(); } })) : null,
            h("th", {}, t("card.number")), h("th", {}, t("tag.year")), h("th", {}, t("tag.artist")), h("th", {}, t("tag.title")),
            h("th", { class: "optional" }, t("tag.album")), h("th", { class: "optional" }, t("browse.file")), h("th", {}))),
          h("tbody", {}, cards.map((card) => h("tr", {},
            canEdit ? h("td", {}, h("input", { type: "checkbox", checked: selected.has(card.card_id), "aria-label": songText(card), onchange: (event) => { if (event.target.checked) selected.add(card.card_id); else selected.delete(card.card_id); renderTable(); } })) : null,
            h("td", { class: "nowrap" }, number(card), " ", statusBadge(card.status)),
            h("td", {}, card.year || h("span", { class: "badge problem" }, t("browse.no_year"))),
            h("td", {}, card.artist || h("span", { class: "badge problem" }, t("tags.missing"))),
            h("td", {}, card.title || h("span", { class: "badge problem" }, t("tags.missing"))),
            h("td", { class: "optional" }, card.album || ""),
            h("td", { class: "optional" }, h("span", { class: "path" }, fileName(card.song_path)),
              card.song_problem ? h("span", { class: "badge problem" }, t(`song.${card.song_problem}`)) : null),
            h("td", { class: "actions" },
              card.song_path && !card.song_problem ? h("button", { type: "button", class: "icon small", title: t("play"), "aria-label": t("play"), onclick: () => play(card.song_path, songText(card)) }, "▶") : null,
              card.song_path && !card.song_problem ? h("button", { type: "button", class: "icon small", title: t("tags.edit"), "aria-label": t("tags.edit"), onclick: () => editTags(card.song_path, async () => { if (await reload()) render(); }) }, "✎") : null,
              canEdit ? h("button", { type: "button", class: "icon small", title: t("songs.replace"), "aria-label": t("songs.replace"), onclick: () => replaceSong(card) }, "⇄") : null)))))),
        cards.length ? null : h("p", { class: "muted" }, state.data.report.cards.length ? t("search.none") : t("songs.none")));
    }
    search.addEventListener("input", () => { state.songSearch = search.value; renderTable(); });
    renderTable();
    add(box, h("div", { class: "row" }, switcher, h("span", { class: "spacer" }), search),
      h("p", { class: "muted small-text" }, t("songs.version_help")), table);
    const removed = state.data.report.removed;
    if (removed.length) {
      add(box, h("div", { class: "panel" }, h("h2", {}, t("songs.removed", { n: removed.length, base: state.data.report.base })),
        removed.map((card) => h("div", { class: "list-item" },
          h("span", { class: "spacer" }, `${number(card)} · ${songText(card)} (${card.year || "?"})`),
          editable() && card.song_path ? h("button", { type: "button", class: "small", onclick: () => change(() => post(`/versions/${vid}/add`, { kind: "music", paths: [card.song_path] }), { message: t("songs.put_back_ok") }) }, t("songs.put_back")) : null))));
    }
    return box;
  }

  async function replaceSong(card) {
    const picker = libraryBrowser({
      kind: "music",
      pick: async (file) => {
        closeModal();
        if (!(await confirmBox(t("songs.replace"), t("songs.replace_q", { song: songText(card), file: file.name })))) return;
        await change(() => put(`/versions/${vid}/cards/${card.card_id}/song`, { path: file.path }), { message: t("saved") });
      },
    });
    openModal(t("songs.replace_title", { song: songText(card) }), h("div", {}, h("p", { class: "muted small-text" }, t("songs.replace_help")), picker));
  }

  // --- photos ----------------------------------------------------------------------------

  function photos() {
    const box = h("div");
    const switcher = modeSwitch("photosMode");
    if (state.photosMode === "library") {
      add(box, h("div", { class: "row" }, switcher),
        h("p", { class: "muted small-text" }, editable() ? t("photos.library_help") : t("songs.library_readonly")),
        libraryBrowser({ kind: "photos", versionId: vid, editable: editable(), onChanged: refreshSoon }));
      return box;
    }
    const pool = state.data.report.photos;
    const years = [...new Set(pool.map((p) => p.year).filter(Boolean))].sort();
    const filter = h("select", { "aria-label": t("photos.filter") },
      h("option", { value: "all" }, t("photos.all")),
      h("option", { value: "unused" }, t("photos.unused")),
      h("option", { value: "noyear" }, t("photos.no_year")),
      years.map((year) => h("option", { value: String(year) }, String(year))));
    filter.value = state.photoFilter;
    const list = h("div");
    const selected = state.photoSelection;
    function shownPhotos() {
      return pool.filter((p) => state.photoFilter === "all" || (state.photoFilter === "unused" && !p.used)
        || (state.photoFilter === "noyear" && !p.year) || String(p.year) === state.photoFilter);
    }
    function toggle(photo, on) {
      if (on) selected.add(photo.photo_id); else selected.delete(photo.photo_id);
      renderList();
    }
    function renderList() {
      const shown = shownPhotos();
      const canEdit = editable();
      const bar = h("div", { class: "row" },
        h("span", { class: "muted small-text" }, t("photos.selected", { n: selected.size })),
        h("button", { type: "button", class: "small", onclick: () => { for (const p of shown) selected.add(p.photo_id); renderList(); } }, t("select_all")),
        h("button", { type: "button", class: "small", disabled: !selected.size, onclick: () => { selected.clear(); renderList(); } }, t("select_none")),
        h("button", { type: "button", class: "small", disabled: !selected.size, onclick: setYears }, t("photos.set_year")),
        canEdit ? h("button", { type: "button", class: "small danger", disabled: !selected.size, onclick: removeSelected }, t("photos.remove_selected")) : null);
      const open = (photo) => showPhoto(photo, { onChanged: async () => { if (await reload()) render(); } });
      let items;
      if (photoView() === "list") {
        items = h("div", { class: "table-wrap" }, h("table", {},
          h("thead", {}, h("tr", {}, h("th", {}, "✓"), h("th", {}), h("th", {}, t("browse.file")), h("th", {}, t("photo.year")), h("th", {}, t("photo.cards")))),
          h("tbody", {}, shown.map((p) => h("tr", {},
            h("td", {}, h("input", { type: "checkbox", checked: selected.has(p.photo_id), "aria-label": fileName(p.path), onchange: (e) => toggle(p, e.target.checked) })),
            h("td", {}, h("img", { class: "icon-img", src: thumbUrl(p.path, "", 160), alt: "", loading: "lazy" })),
            h("td", {}, h("button", { type: "button", class: "link", onclick: () => open(p) }, fileName(p.path)), h("div", { class: "path" }, p.path)),
            h("td", {}, p.year || h("span", { class: "muted" }, "—"), p.year_source === "manual" ? " ✎" : ""),
            h("td", {}, String(p.used)))))));
      } else {
        items = h("div", { class: "thumbs" }, shown.map((p) => h("div", { class: `thumb${selected.has(p.photo_id) ? " in-version" : ""}` },
          h("button", { type: "button", class: "pic", title: fileName(p.path), onclick: () => open(p) },
            h("img", { src: thumbUrl(p.path, "", 320), alt: fileName(p.path), loading: "lazy" })),
          h("span", { class: "tick" }, h("input", { type: "checkbox", checked: selected.has(p.photo_id), "aria-label": fileName(p.path), onchange: (e) => toggle(p, e.target.checked) })),
          h("div", { class: "meta" }, h("span", { class: "name" }, p.year || "—"), h("span", {}, t("photo.used", { n: p.used }))))));
      }
      fill(list, bar, shown.length ? items : h("p", { class: "muted" }, pool.length ? t("search.none") : t("photos.none")));
    }
    async function setYears() {
      const year = await promptBox(t("photos.set_year"), t("photo.year"), "", { help: t("photos.set_year_help"), allowEmpty: true });
      if (year === null) return;
      await change(() => put("/photos/year", { ids: [...selected], year: year || null }), { message: t("photo.year_saved") });
    }
    async function removeSelected() {
      if (!(await confirmBox(t("photos.remove_selected"), t("photos.remove_q", { n: selected.size })))) return;
      const ids = [...selected];
      selected.clear();
      await change(() => post(`/versions/${vid}/remove`, { kind: "photos", ids }), { message: (r) => t("browse.removed_photos", { n: r.removed }) });
    }
    filter.addEventListener("change", () => { state.photoFilter = filter.value; renderList(); });
    renderList();
    add(box, h("div", { class: "row" }, switcher, h("span", { class: "spacer" }), filter, viewSwitch(render)),
      h("p", { class: "muted small-text" }, t("photos.version_help")), list);
    return box;
  }

  // --- cards (matching) ------------------------------------------------------------------

  function cards() {
    const { report, version } = state.data;
    const settingsNow = version.settings;
    const canEdit = editable();
    const committed = version.status === "committed";
    const filter = h("select", { "aria-label": t("cards.filter") },
      ["all", "new", "changed", "back", "same", "pinned", "borrowed", "nophoto"].map((name) =>
        h("option", { value: name }, t(`cards.filter.${name}`))));
    filter.value = state.cardFilter;
    const search = h("input", { type: "search", placeholder: t("search"), value: state.cardSearch, "aria-label": t("search") });
    const grid = h("div");
    const keep = (card) => {
      const f = state.cardFilter;
      const ok = f === "all" || card.status === f || (f === "pinned" && card.pinned) || (f === "borrowed" && card.borrowed) || (f === "nophoto" && !card.photo_id);
      const words = state.cardSearch.toLowerCase().split(/\s+/).filter(Boolean);
      return ok && words.every((word) => `${card.artist} ${card.title} ${card.year} ${card.card_number ?? ""}`.toLowerCase().includes(word));
    };
    function tile(card) {
      const selected = state.selection.has(card.card_id);
      const photo = card.photo_path
        ? h("img", { src: thumbUrl(card.photo_path, "", 640), alt: fileName(card.photo_path), loading: "lazy" })
        : h("span", { class: "none" }, t("card.no_photo"));
      return h("div", { class: `tile${selected ? " selected" : ""}` },
        h("button", { type: "button", class: "pic", title: canEdit ? t("card.change_photo") : t("card.preview"), onclick: () => (canEdit ? pickPhoto(state, card, after) : previewCard(state, card)) }, photo),
        h("div", { class: "body" },
          h("div", { class: "song" }, h("span", { class: "year" }, card.year || "?"), songText(card)),
          h("div", { class: "row small-text" },
            h("span", { class: "muted" }, `${t("card.number")} ${number(card)}`),
            statusBadge(card.status),
            card.as_in ? h("span", { class: "badge back" }, t("card.as_in", { label: card.as_in })) : null,
            card.pinned ? h("span", { class: "badge pinned" }, t("card.pinned")) : null,
            card.borrowed ? h("span", { class: "badge changed", title: t("card.borrowed_help") }, t("card.borrowed", { year: card.photo_year || "?" })) : null,
            card.photo_problem ? h("span", { class: "badge problem" }, t("card.photo_missing")) : null)),
        h("div", { class: "foot" },
          committed ? h("label", { class: "row small-text" }, h("input", { type: "checkbox", checked: selected, onchange: (e) => { if (e.target.checked) state.selection.add(card.card_id); else state.selection.delete(card.card_id); renderGrid(); } }), t("cards.select")) : null,
          h("button", { type: "button", class: "small", onclick: () => previewCard(state, card) }, t("card.preview")),
          canEdit ? h("button", { type: "button", class: "small", onclick: () => pickPhoto(state, card, after) }, t("card.change_photo")) : null,
          canEdit && card.pinned ? h("button", { type: "button", class: "small", onclick: () => change(() => put(`/versions/${vid}/cards/${card.card_id}/photo`, { photo_id: null })) }, t("card.auto")) : null,
          card.token && state.data.base_url ? h("a", { class: "btn small", href: `${state.data.base_url}/c/${card.token}`, target: "_blank", rel: "noopener" }, t("card.player")) : null));
    }
    function renderGrid() {
      const shown = report.cards.filter(keep);
      fill(grid,
        committed ? h("div", { class: "row" },
          h("span", { class: "muted small-text" }, t("cards.selected", { n: state.selection.size })),
          h("button", { type: "button", class: "small", onclick: () => { for (const c of shown) state.selection.add(c.card_id); renderGrid(); } }, t("select_all")),
          h("button", { type: "button", class: "small", disabled: !state.selection.size, onclick: () => { state.selection.clear(); renderGrid(); } }, t("select_none")),
          h("a", { class: "btn small primary", href: `#/version/${vid}/prints` }, t("cards.to_prints"))) : null,
        shown.length ? h("div", { class: "tiles" }, shown.map(tile)) : h("p", { class: "muted" }, report.cards.length ? t("search.none") : t("songs.none")));
    }
    async function after() {
      if (await reload()) render();
    }
    filter.addEventListener("change", () => { state.cardFilter = filter.value; renderGrid(); });
    search.addEventListener("input", () => { state.cardSearch = search.value; renderGrid(); });
    renderGrid();
    const how = settingsNow.match === "year" ? t(`match.year.${settingsNow.year_fallback}`) : t("match.random");
    return h("div", {},
      h("div", { class: "panel" },
        h("p", {}, t("cards.how", { how }), " ", h("a", { href: `#/version/${vid}/settings` }, t("cards.change_how"))),
        h("p", { class: "muted small-text" }, canEdit ? t("cards.help_draft") : t("cards.help_committed")),
        canEdit ? h("div", { class: "row" },
          h("button", { type: "button", onclick: async () => {
            if (await confirmBox(t("cards.shuffle"), t("cards.shuffle_q"))) await change(() => post(`/versions/${vid}/shuffle`), { message: (r) => t("cards.shuffled", { n: r.changes }) });
          } }, t("cards.shuffle"))) : null),
      h("div", { class: "row" }, filter, search), grid);
  }

  // --- settings --------------------------------------------------------------------------

  function settings() {
    const current = state.data.version.settings;
    const canEdit = editable();
    const fields = {};
    const form = h("form", { class: "panel" });
    const grid = h("div", { class: "settings" });
    for (const [name, spec] of SETTINGS) {
      let input;
      if (Array.isArray(spec)) {
        input = h("select", { name, disabled: !canEdit }, spec.map((value) => h("option", { value, selected: String(current[name]) === value }, t(`option.${name}.${value}`))));
      } else {
        input = h("input", { type: "number", name, value: String(current[name]), disabled: !canEdit, ...spec });
      }
      fields[name] = input;
      add(grid, h("label", { class: "field" }, t(`setting.${name}`), input, h("small", {}, t(`setting.${name}.help`))));
    }
    const fallback = () => { fields.year_fallback.disabled = !canEdit || fields.match.value !== "year"; };
    fields.match.addEventListener("change", fallback);
    fallback();
    add(form, h("h2", {}, t("settings.title")),
      h("p", { class: "muted small-text" }, canEdit ? t("settings.help_draft") : t("settings.help_committed")),
      grid,
      canEdit ? h("div", { class: "row end" }, h("button", { type: "submit", class: "primary" }, t("save"))) : null);
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const changes = {};
      for (const [name] of SETTINGS) {
        const value = fields[name].value;
        if (String(current[name]) !== value) changes[name] = value;
      }
      if (!Object.keys(changes).length) { toast(t("settings.unchanged")); return; }
      await change(() => put(`/versions/${vid}/settings`, { changes }), { message: t("settings.saved") });
    });
    return form;
  }

  // --- prints ----------------------------------------------------------------------------

  function prints() {
    const { version, runs } = state.data;
    if (version.status !== "committed") {
      return h("div", { class: "notice" }, t("prints.draft"));
    }
    const box = h("div");
    if (state.data.base_url_unusable) {
      add(box, h("div", { class: "notice warn" }, t("version.base_url", { url: state.data.base_url })));
    }
    const start = (what) => change(() => post(`/versions/${vid}/print`, { what, card_ids: what === "selection" ? [...state.selection] : [] }), {
      message: (result) => t("prints.done", { n: result.cards }),
    });
    add(box, h("div", { class: "panel" }, h("h2", {}, t("prints.make")),
      h("p", { class: "muted small-text" }, t("prints.help", { folder: version.folder })),
      h("div", { class: "row" },
        h("button", { type: "button", class: "primary", onclick: () => start("all"), disabled: !!state.data.busy }, t("prints.all", { n: state.data.report.counts.cards })),
        h("button", { type: "button", onclick: () => start("changes"), disabled: !!state.data.busy || !(state.data.report.counts.new + state.data.report.counts.changed) }, t("prints.changes", { n: state.data.report.counts.new + state.data.report.counts.changed })),
        h("button", { type: "button", onclick: () => start("selection"), disabled: !!state.data.busy || !state.selection.size }, t("prints.selection", { n: state.selection.size })),
        h("button", { type: "button", onclick: () => start("test-sheet"), disabled: !!state.data.busy }, t("prints.test_sheet"))),
      state.selection.size ? null : h("p", { class: "muted small-text" }, t("prints.select_help"), " ", h("a", { href: `#/version/${vid}/cards` }, t("tab.cards")))));
    const done = PRINTS.map((what) => runs.find((run) => run.what === what)).filter(Boolean);
    add(box, h("div", { class: "panel" }, h("h2", {}, t("prints.files")),
      done.length ? done.map((run) => h("div", {},
        h("h3", {}, t(`prints.run.${run.what}`)),
        h("p", { class: "path" }, run.folder),
        h("div", { class: "row" },
          h("a", { class: "btn small primary", href: `${API}/versions/${vid}/zip/${run.what}` }, t("prints.zip")),
          run.files.map((file) => h("span", { class: "row" },
            h("a", { class: "btn small", href: `${API}/versions/${vid}/files/${run.what}/${encodeURIComponent(file.name)}` }, `${file.name} (${size(file.size)})`),
            file.name.endsWith(".pdf") ? h("a", { class: "small-text", href: `${API}/versions/${vid}/files/${run.what}/${encodeURIComponent(file.name)}?inline=1`, target: "_blank", rel: "noopener" }, t("prints.open")) : null))))) : h("p", { class: "muted" }, t("prints.none"))));
    return box;
  }

  // --- start -----------------------------------------------------------------------------

  fill(main, h("p", { class: "loading" }, "…"));
  if (!(await reload())) return;
  fill(main, header, tabs, body);
  render();
}
