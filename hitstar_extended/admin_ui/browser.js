// A file explorer of the library folders, for songs ("music") or photos ("photos").
// Ticked files are in the version: ticking adds, unticking takes out. Folders add or take
// out everything in them. With pick, files get a "Choose" button instead.
import {
  add, attempt, confirmBox, fileName, fill, get, h, play, post, query, settled, showError, size,
  thumbUrl, toast,
} from "./core.js";
import { editTags, showPhoto } from "./dialogs.js";
import { t } from "./i18n.js";

const PAGE = 200;
let roots = null;
let queue = Promise.resolve();

// Changes go one after the other, in the order they were asked for.
function enqueue(action) {
  const next = queue.then(action, action);
  queue = next.catch(() => {});
  return next;
}

export function photoView() {
  return localStorage.getItem("hitstar.photoView") || "thumbs";
}

export function viewSwitch(onChange) {
  const make = (view) => h("button", {
    type: "button", "aria-pressed": String(photoView() === view),
    onclick: () => { localStorage.setItem("hitstar.photoView", view); onChange(); },
  }, t(`view.${view}`));
  return h("div", { class: "switch", role: "group", "aria-label": t("view.label") }, make("thumbs"), make("list"));
}

export function libraryBrowser({ kind, versionId = null, editable = false, pick = null, onChanged = () => {} }) {
  const root = h("div", { class: "browser" });
  const key = `hitstar.browse.${kind}`;
  const state = { path: sessionStorage.getItem(key) || "", listing: null, shown: PAGE, pending: new Set() };

  async function load(path = state.path, keep = false) {
    if (!roots) roots = (await attempt(() => get("/library")))?.folders || [];
    const params = { kind, path, version: versionId, offset: 0, limit: keep ? Math.max(state.shown, PAGE) : PAGE };
    let listing;
    try {
      listing = await get(`/browse?${query(params)}`);
    } catch (error) {
      if (path) { // the folder is gone: back to the top
        sessionStorage.removeItem(key);
        return load("", false);
      }
      fill(root, h("div", { class: "notice bad" }, t("browse.failed")));
      return;
    }
    state.path = path;
    state.listing = listing;
    state.shown = listing.files.length;
    sessionStorage.setItem(key, path);
    render();
  }

  async function more() {
    const params = { kind, path: state.path, version: versionId, offset: state.listing.files.length, limit: PAGE };
    const page = await attempt(() => get(`/browse?${query(params)}`));
    if (!page) return;
    state.listing.files.push(...page.files);
    state.shown = state.listing.files.length;
    render();
  }

  async function change(action, paths, { quiet = false } = {}) {
    for (const path of paths) state.pending.add(path);
    render();
    const result = await enqueue(async () => {
      try {
        const body = { kind, paths };
        const answer = await post(`/versions/${versionId}/${action}`, body);
        return await settled(answer);
      } catch (error) {
        return { error };
      }
    });
    for (const path of paths) state.pending.delete(path);
    if (result?.error) {
      showError(result.error);
    } else if (!quiet && result) {
      sayResult(action, result);
    }
    await load(state.path, true);
    onChanged();
  }

  function sayResult(action, result) {
    if (action === "remove") {
      const n = result.removed ?? 0;
      toast(t(kind === "music" ? "browse.removed_songs" : "browse.removed_photos", { n }), "ok");
      return;
    }
    const parts = [t(kind === "music" ? "browse.added_songs" : "browse.added_photos", { n: result.added ?? 0 })];
    if (result.back) parts.push(t("browse.back", { n: result.back }));
    if (result.already) parts.push(t("browse.already", { n: result.already }));
    const problems = result.problems_count ?? result.problems?.length ?? 0;
    if (problems) parts.push(t("browse.problems", { n: problems }));
    toast(parts.join(" · "), problems ? "bad" : "ok");
  }

  async function folderAction(folder, action) {
    const question = action === "add" ? t("browse.add_all_q", { name: folder.name }) : t("browse.remove_all_q", { name: folder.name });
    if (!(await confirmBox(action === "add" ? t("browse.add_all") : t("browse.remove_all"), question))) return;
    await change(action, [folder.path]);
  }

  function crumbs() {
    const parts = [h("button", { type: "button", onclick: () => load("") }, t("browse.library"))];
    const path = state.listing.path;
    if (!path) return h("nav", { class: "crumbs" }, parts);
    const top = (roots || []).map((r) => r.path).filter((r) => path === r || path.startsWith(`${r}/`))
      .sort((a, b) => b.length - a.length)[0] || "/";
    parts.push(h("span", { class: "sep" }, "›"), h("button", { type: "button", onclick: () => load(top) }, top));
    let current = top;
    for (const piece of path.slice(top.length).split("/").filter(Boolean)) {
      current = `${current.replace(/\/$/, "")}/${piece}`;
      const target = current;
      parts.push(h("span", { class: "sep" }, "›"), h("button", { type: "button", onclick: () => load(target) }, piece));
    }
    return h("nav", { class: "crumbs", "aria-label": t("browse.where") }, parts);
  }

  function folderBox(folder) {
    return h("div", { class: `folder${folder.missing ? " missing" : ""}` },
      h("button", { type: "button", class: "open", onclick: () => load(folder.path), disabled: !!folder.missing }, folder.name),
      folder.missing ? h("span", { class: "muted small-text" }, t("browse.missing")) : null,
      versionId && folder.in_version ? h("span", { class: "badge pinned" }, t("browse.in_version", { n: folder.in_version })) : null,
      editable && !pick && !folder.missing ? h("div", { class: "row" },
        h("button", { type: "button", class: "small", onclick: () => folderAction(folder, "add") }, t("browse.add_all")),
        folder.in_version ? h("button", { type: "button", class: "small danger", onclick: () => folderAction(folder, "remove") }, t("browse.remove_all")) : null) : null);
  }

  function inVersion(file) {
    return kind === "music" ? !!file.card : !!file.in_version;
  }

  function tick(file) {
    if (pick) {
      return h("button", { type: "button", class: "small primary", onclick: () => pick(file) }, t("browse.choose"));
    }
    if (!versionId) return null;
    const box = h("input", {
      type: "checkbox", checked: inVersion(file), disabled: !editable || !file.usable && kind === "music" || state.pending.has(file.path),
      "aria-label": t("browse.in_this_version", { name: file.name }),
      onchange: () => change(box.checked ? "add" : "remove", [file.path], { quiet: true }),
    });
    return box;
  }

  function songRows(files) {
    return h("div", { class: "table-wrap" }, h("table", {},
      h("thead", {}, h("tr", {}, h("th", {}, versionId && !pick ? "✓" : ""), h("th", {}, t("tag.artist")), h("th", {}, t("tag.title")),
        h("th", {}, t("tag.year")), h("th", { class: "optional" }, t("tag.album")), h("th", { class: "optional" }, t("browse.file")), h("th", {}))),
      h("tbody", {}, files.map((file) => {
        const tags = file.tags || {};
        const missing = file.usable && !tags.problem && ["artist", "title", "year"].filter((name) => !tags[name]);
        return h("tr", { class: `${inVersion(file) ? "in-version" : ""}${state.pending.has(file.path) ? " pending" : ""}` },
          h("td", {}, tick(file)),
          h("td", {}, tags.artist || h("span", { class: "muted" }, "—")),
          h("td", {}, tags.title || h("span", { class: "muted" }, fileName(file.path))),
          h("td", {}, tags.year || h("span", { class: "badge problem" }, t("browse.no_year"))),
          h("td", { class: "optional" }, tags.album || ""),
          h("td", { class: "optional" }, h("span", { class: "path" }, file.name),
            !file.usable ? h("span", { class: "badge problem" }, t("browse.unplayable")) : null,
            tags.problem ? h("span", { class: "badge problem" }, t(`song.problem.${tags.problem}`)) : null,
            missing && missing.length && !missing.includes("year") ? h("span", { class: "badge problem" }, t("browse.missing_tags")) : null),
          h("td", { class: "actions" },
            file.usable ? h("button", { type: "button", class: "icon small", title: t("play"), "aria-label": t("play"), onclick: () => play(file.path, `${tags.artist || ""} – ${tags.title || file.name}`) }, "▶") : null,
            file.usable && !tags.problem ? h("button", { type: "button", class: "icon small", title: t("tags.edit"), "aria-label": t("tags.edit"), onclick: () => editTags(file.path, () => { load(state.path, true); onChanged(); }) }, "✎") : null));
      }))));
  }

  function photoItems(files) {
    const open = (file) => showPhoto(file, { onChanged: () => { load(state.path, true); onChanged(); } });
    if (photoView() === "list") {
      return h("div", { class: "table-wrap" }, h("table", {},
        h("thead", {}, h("tr", {}, h("th", {}, versionId && !pick ? "✓" : ""), h("th", {}), h("th", {}, t("browse.file")), h("th", {}, t("photo.year")),
          h("th", { class: "optional" }, t("browse.size")), h("th", { class: "optional" }, versionId ? t("photo.cards") : ""))),
        h("tbody", {}, files.map((file) => h("tr", { class: `${inVersion(file) ? "in-version" : ""}${state.pending.has(file.path) ? " pending" : ""}` },
          h("td", {}, tick(file)),
          h("td", {}, h("img", { class: "icon-img", src: thumbUrl(file.path, file.mtime, 160), alt: "", loading: "lazy" })),
          h("td", {}, h("button", { type: "button", class: "link", onclick: () => open(file) }, file.name)),
          h("td", {}, file.year || h("span", { class: "muted" }, "—")),
          h("td", { class: "optional" }, size(file.size)),
          h("td", { class: "optional" }, inVersion(file) ? String(file.used) : ""))))));
    }
    return h("div", { class: "thumbs" }, files.map((file) => h("div", {
      class: `thumb${inVersion(file) ? " in-version" : ""}${state.pending.has(file.path) ? " pending" : ""}`,
    },
    h("button", { type: "button", class: "pic", title: file.name, onclick: () => open(file) },
      h("img", { src: thumbUrl(file.path, file.mtime, 320), alt: file.name, loading: "lazy" })),
    ((box) => (box ? h("span", { class: "tick" }, box) : null))(tick(file)),
    h("div", { class: "meta" }, h("span", { class: "name" }, file.name),
      h("span", {}, file.year || "—")))));
  }

  function render() {
    const listing = state.listing;
    if (!listing) return;
    const files = listing.files;
    const usable = files.filter((file) => kind !== "music" || file.usable);
    const toolbar = h("div", { class: "row" },
      crumbs(), h("span", { class: "spacer" }),
      kind === "photos" ? viewSwitch(render) : null);
    const bulk = editable && !pick && usable.length ? h("div", { class: "row" },
      h("button", { type: "button", class: "small", onclick: () => change("add", usable.filter((f) => !inVersion(f)).map((f) => f.path)), disabled: usable.every(inVersion) }, t("browse.tick_all")),
      h("button", { type: "button", class: "small", onclick: () => change("remove", usable.filter(inVersion).map((f) => f.path)), disabled: !usable.some(inVersion) }, t("browse.untick_all")),
      listing.total > files.length ? h("span", { class: "muted small-text" }, t("browse.shown_only", { n: files.length })) : null) : null;
    fill(root,
      toolbar,
      listing.folders.length ? h("div", { class: "folders" }, listing.folders.map(folderBox)) : null,
      !listing.path && !listing.folders.length ? h("div", { class: "notice warn" }, t("browse.no_library")) : null,
      bulk,
      files.length ? (kind === "music" ? songRows(files) : photoItems(files)) : listing.path ? h("p", { class: "muted" }, t(kind === "music" ? "browse.no_songs" : "browse.no_photos")) : null,
      listing.total > files.length ? h("p", {}, h("button", { type: "button", onclick: more }, t("browse.more", { n: listing.total - files.length }))) : null,
      listing.others ? h("p", { class: "muted small-text" }, t("browse.others", { n: listing.others })) : null,
    );
  }

  add(root, h("p", { class: "loading" }, "…"));
  load();
  return root;
}
