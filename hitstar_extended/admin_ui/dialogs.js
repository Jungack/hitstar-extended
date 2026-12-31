// Dialogs: song tags, a photo and its year, choosing a card's photo, card previews.
import {
  add, API, attempt, closeModal, fileName, fill, get, h, openModal, post, put, query, thumbUrl,
  toast, when,
} from "./core.js";
import { t } from "./i18n.js";

const TAG_FIELDS = ["artist", "title", "album", "year"];

// The tags of a song file, to read and correct. onSaved() runs after a change.
export async function editTags(path, onSaved = () => {}) {
  const data = await attempt(() => get(`/tags?${query({ path })}`));
  if (!data) return;
  const tags = data.tags;
  const inputs = {};
  const form = h("form", { class: "form" });
  add(form, h("p", { class: "path" }, path));
  if (tags.problem) {
    add(form, h("div", { class: "notice bad" }, t(`song.problem.${tags.problem}`)));
  }
  for (const name of TAG_FIELDS) {
    const value = name === "year" ? (tags.year ?? "") : (tags[name] ?? "");
    inputs[name] = h("input", {
      type: "text", name, value: String(value), disabled: !!tags.problem,
      inputmode: name === "year" ? "numeric" : null, maxlength: name === "year" ? "4" : "500",
    });
    const note = name === "year" && tags.year_text && String(tags.year) !== tags.year_text
      ? h("small", {}, t("tags.year_text", { text: tags.year_text })) : null;
    add(form, h("label", { class: "field" }, t(`tag.${name}`), inputs[name], note));
  }
  const save = h("button", { type: "submit", class: "primary", disabled: !!tags.problem }, t("tags.save"));
  add(form, h("p", { class: "muted small-text" }, t("tags.explain")),
    h("div", { class: "row end" }, h("button", { type: "button", onclick: closeModal }, t("cancel")), save));
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const changes = {};
    for (const name of TAG_FIELDS) {
      const before = name === "year" ? String(tags.year ?? "") : (tags[name] ?? "");
      const now = inputs[name].value.trim();
      if (now !== before) changes[name] = now;
    }
    if (!Object.keys(changes).length) { closeModal(); return; }
    save.disabled = true;
    const answer = await attempt(() => put("/tags", { path, changes }));
    save.disabled = false;
    if (answer) {
      toast(t("tags.saved"), "ok");
      closeModal();
      onSaved(answer.tags);
    }
  });
  const history = data.edits.length ? h("div", {},
    h("h3", {}, t("tags.history")),
    data.edits.map((edit) => h("div", { class: "list-item small-text" },
      h("span", { class: "spacer" }, `${when(edit.created_at)} – `,
        Object.entries(edit.new_tags).map(([name, value]) =>
          `${t(`tag.${name}`)}: ${edit.old_tags[name] ?? "∅"} → ${value ?? "∅"}`).join(", ")),
      edit.undone_at ? h("span", { class: "badge" }, t("tags.undone"))
        : h("button", { type: "button", class: "small", onclick: async () => {
          const done = await attempt(() => post(`/tag-edits/${edit.edit_id}/undo`));
          if (done) { toast(t("tags.undone_ok"), "ok"); closeModal(); onSaved(done.tags); }
        } }, t("tags.undo"))))) : null;
  openModal(t("tags.title", { name: fileName(path) }), h("div", {}, form, history), { narrow: true });
}

// A photo, large, with its year. photo: {path, photo_id?, year, year_source, mtime}.
export function showPhoto(photo, { editable = true, onChanged = () => {} } = {}) {
  const year = h("input", { type: "text", inputmode: "numeric", maxlength: "4", value: photo.year ? String(photo.year) : "" });
  const source = photo.year_source ? t(`year_source.${photo.year_source}`) : t("year_source.none");
  async function setYear(value) {
    const body = photo.photo_id ? { ids: [photo.photo_id], year: value } : { paths: [photo.path], year: value };
    const answer = await attempt(() => put("/photos/year", body));
    if (answer) {
      toast(t("photo.year_saved"), "ok");
      closeModal();
      onChanged(answer.photos[0]);
    }
  }
  const form = h("form", { class: "row", onsubmit: (event) => { event.preventDefault(); setYear(year.value.trim() || null); } },
    h("label", { class: "row" }, t("photo.year"), year),
    h("button", { type: "submit", class: "primary" }, t("save")),
    h("button", { type: "button", onclick: () => setYear(null), title: t("photo.year_auto_help") }, t("photo.year_auto")));
  openModal(fileName(photo.path), h("div", { class: "lightbox" },
    h("img", { src: `${API}/photo?${query({ path: photo.path, m: photo.mtime || "" })}`, alt: fileName(photo.path) }),
    h("p", { class: "path" }, photo.path),
    h("p", { class: "muted small-text" }, t("photo.year_from", { source })),
    editable ? form : null));
}

// Choose the photo of a card among the version's photos.
export function pickPhoto(state, card, onPicked) {
  const photos = [...state.data.report.photos];
  const distance = (photo) => (card.year && photo.year ? Math.abs(photo.year - card.year) : 9999);
  photos.sort((a, b) => distance(a) - distance(b) || (a.year ?? 9999) - (b.year ?? 9999));
  const grid = h("div", { class: "thumbs" });
  const filter = h("select", {},
    h("option", { value: "near" }, t("pick.near")),
    h("option", { value: "all" }, t("pick.all")));
  async function choose(photoId) {
    const answer = await attempt(() => put(`/versions/${state.vid}/cards/${card.card_id}/photo`, { photo_id: photoId }));
    if (answer) {
      closeModal();
      onPicked();
    }
  }
  function render() {
    const best = Math.min(...photos.map(distance));
    const shown = filter.value === "near" && card.year ? photos.filter((p) => distance(p) <= best + 1) : photos;
    fill(grid, ...shown.map((photo) => h("div", { class: `thumb${photo.photo_id === card.photo_id ? " in-version" : ""}` },
      h("button", { type: "button", class: "pic", title: t("pick.this"), onclick: () => choose(photo.photo_id) },
        h("img", { src: thumbUrl(photo.path, "", 320), alt: fileName(photo.path), loading: "lazy" })),
      h("div", { class: "meta" }, h("span", { class: "name" }, fileName(photo.path)),
        h("span", {}, photo.year || "—", " · ", t("photo.used", { n: photo.used }))))));
    if (!shown.length) add(grid, h("p", { class: "muted" }, t("pick.none")));
  }
  filter.addEventListener("change", render);
  render();
  openModal(t("pick.title", { song: `${card.artist || "?"} – ${card.title || "?"}`, year: card.year || "?" }), h("div", {},
    h("div", { class: "row" }, filter, h("span", { class: "spacer" }),
      card.pinned ? h("button", { type: "button", onclick: () => choose(null) }, t("card.auto")) : null),
    h("p", { class: "muted small-text" }, t("pick.explain")),
    grid));
}

// Both sides of a card, as they print.
export function previewCard(state, card) {
  const stamp = Date.now();
  const base = `${API}/versions/${state.vid}/cards/${card.card_id}`;
  openModal(t("preview.title", { song: `${card.artist || "?"} – ${card.title || "?"}` }), h("div", {},
    h("div", { class: "previews" },
      h("figure", {}, h("img", { src: `${base}/front.png?k=${stamp}`, alt: t("preview.front") }), h("figcaption", { class: "muted small-text" }, t("preview.front"))),
      h("figure", {}, h("img", { src: `${base}/back.png?k=${stamp}`, alt: t("preview.back") }), h("figcaption", { class: "muted small-text" }, t("preview.back")))),
    card.token ? null : h("p", { class: "muted small-text" }, t("preview.new"))));
}
