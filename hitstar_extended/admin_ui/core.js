// What every view uses: building elements, talking to the server, messages, dialogs,
// the tasks box and the music player.
import { t, errorText } from "./i18n.js";

export const API = "/admin/api";
const PROPS = new Set(["checked", "value", "disabled", "selected", "indeterminate", "hidden"]);

// Children as nodes: lists are flattened; null, undefined and false are left out.
function nodes(children) {
  return children.flat(Infinity)
    .filter((child) => child !== null && child !== undefined && child !== false)
    .map((child) => (child instanceof Node ? child : document.createTextNode(String(child))));
}

// Like fill(el, ...) and add(el, ...), with children as h() takes them.
export function fill(el, ...children) {
  el.replaceChildren(...nodes(children));
  return el;
}

export function add(el, ...children) {
  el.append(...nodes(children));
  return el;
}

// h("button", {class: "primary", onclick: f}, "Text", child, [more], maybeNull)
export function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") el.className = value;
    else if (key === "dataset") Object.assign(el.dataset, value);
    else if (key === "style") Object.assign(el.style, value);
    else if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (PROPS.has(key)) el[key] = value;
    else el.setAttribute(key, value === true ? "" : value);
  }
  return add(el, children);
}

export class ApiError extends Error {
  constructor(status, data) {
    super(data?.message || `HTTP ${status}`);
    this.status = status;
    this.code = data?.code || "http";
    this.params = data?.params || {};
  }
}

let onLoggedOut = () => {};
export function whenLoggedOut(callback) { onLoggedOut = callback; }

export async function api(method, path, body) {
  const options = { method, headers: {}, credentials: "same-origin" };
  if (method !== "GET") options.headers["X-Hitstar"] = "1";
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(API + path, options);
  } catch {
    throw new ApiError(0, { code: "network", message: "network" });
  }
  let data = null;
  try { data = await response.json(); } catch { data = null; }
  if (response.status === 401 && data?.code === "auth.required") {
    onLoggedOut();
  }
  if (!response.ok) throw new ApiError(response.status, data);
  return data;
}

export const get = (path) => api("GET", path);
export const post = (path, body = {}) => api("POST", path, body);
export const put = (path, body = {}) => api("PUT", path, body);
export const patch = (path, body = {}) => api("PATCH", path, body);
export const del = (path, body) => api("DELETE", path, body);

export function query(params) {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== null && value !== undefined && value !== "") search.set(key, value);
  }
  return search.toString();
}

// --- messages -------------------------------------------------------------------------

export function toast(text, kind = "") {
  const box = h("div", { class: `toast ${kind}`, role: kind === "bad" ? "alert" : "status" }, text);
  add(document.getElementById("toasts"), box);
  setTimeout(() => box.remove(), kind === "bad" ? 9000 : 4000);
}

export function showError(error) {
  toast(errorText(error), "bad");
}

// Run a change; on failure say why. Returns the answer, or null after a failure.
export async function attempt(action) {
  try {
    return await action();
  } catch (error) {
    showError(error);
    return null;
  }
}

// --- dialogs --------------------------------------------------------------------------

let closeHandler = null;

export function openModal(title, body, { narrow = false, onClose = null } = {}) {
  const modal = document.getElementById("modal");
  const close = h("button", { type: "button", class: "icon", "aria-label": t("close"), onclick: closeModal }, "×");
  const dialog = h("div", { class: `dialog${narrow ? " narrow" : ""}`, role: "dialog", "aria-modal": "true" },
    h("header", {}, h("h2", {}, title), close), body);
  fill(modal, dialog);
  modal.hidden = false;
  closeHandler = onClose;
  const focus = dialog.querySelector("input, select, textarea");
  (focus || close).focus();
  return dialog;
}

export function closeModal() {
  const modal = document.getElementById("modal");
  if (modal.hidden) return;
  modal.hidden = true;
  fill(modal);
  const handler = closeHandler;
  closeHandler = null;
  if (handler) handler();
}

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") closeModal();
});
document.addEventListener("click", (event) => {
  if (event.target.id === "modal") closeModal();
});

// A question with OK / Cancel; resolves true or false. With typeToConfirm, OK needs that text.
export function confirmBox(title, text, { ok = t("ok"), danger = false, typeToConfirm = null } = {}) {
  return new Promise((resolve) => {
    let done = false;
    const finish = (value) => { if (!done) { done = true; resolve(value); } closeModal(); };
    const typed = typeToConfirm ? h("input", { type: "text", "aria-label": t("type_to_confirm"), autocomplete: "off" }) : null;
    const okButton = h("button", { type: "submit", class: danger ? "danger solid" : "primary", disabled: !!typeToConfirm }, ok);
    if (typed) typed.addEventListener("input", () => { okButton.disabled = typed.value !== typeToConfirm; });
    const form = h("form", { class: "form", onsubmit: (event) => { event.preventDefault(); finish(true); } },
      h("p", {}, text),
      typed ? h("label", { class: "field" }, t("type_to_confirm_name", { name: typeToConfirm }), typed) : null,
      h("div", { class: "row end" },
        h("button", { type: "button", onclick: () => finish(false) }, t("cancel")), okButton));
    openModal(title, form, { narrow: true, onClose: () => { if (!done) { done = true; resolve(false); } } });
  });
}

// One line of text; resolves the text, or null when cancelled.
export function promptBox(title, label, value = "", { help = "", ok = t("save"), allowEmpty = false } = {}) {
  return new Promise((resolve) => {
    let done = false;
    const input = h("input", { type: "text", value, maxlength: "100" });
    const finish = (result) => { if (!done) { done = true; resolve(result); } closeModal(); };
    const form = h("form", {
      class: "form",
      onsubmit: (event) => {
        event.preventDefault();
        if (!allowEmpty && !input.value.trim()) { input.focus(); return; }
        finish(input.value.trim());
      },
    },
    h("label", { class: "field" }, label, input, help ? h("small", {}, help) : null),
    h("div", { class: "row end" },
      h("button", { type: "button", onclick: () => finish(null) }, t("cancel")),
      h("button", { type: "submit", class: "primary" }, ok)));
    openModal(title, form, { narrow: true, onClose: () => { if (!done) { done = true; resolve(null); } } });
  });
}

// --- tasks ----------------------------------------------------------------------------

// Job id -> { resolve, reject, known }, where known counts the questions about the tasks
// asked before the page knew of this one.
const waiting = new Map();
let polling = null;
let lastJobs = [];
let questions = 0;

function jobText(job) {
  const kind = t(`job.${job.kind}`);
  if (job.state === "failed") return `${kind}: ${errorText(new ApiError(500, job.error))}`;
  if (job.state === "cancelled") return `${kind}: ${t("job.cancelled")}`;
  if (job.state === "done") return `${kind}: ${t("job.done")}`;
  const step = job.step ? t(`step.${job.step}`) : t("job.waiting");
  const count = job.total ? ` ${job.done} / ${job.total}` : job.done ? ` ${job.done}` : "";
  return `${kind} – ${step}${count}`;
}

function renderJobs() {
  const box = document.getElementById("jobs");
  const shown = lastJobs.filter((job) => ["queued", "running"].includes(job.state)
    || (job.finished && Date.now() / 1000 - job.finished < 8));
  box.hidden = shown.length === 0;
  fill(box, h("h3", {}, t("tasks")), shown.map((job) => {
    const active = ["queued", "running"].includes(job.state);
    return h("div", { class: `job ${job.state}` },
      h("div", { class: "row" }, h("span", { class: "spacer" }, jobText(job)),
        active ? h("button", { type: "button", class: "small", onclick: () => attempt(() => post(`/jobs/${job.id}/cancel`)) }, t("stop")) : null),
      active ? h("progress", job.total ? { max: job.total, value: job.done } : {}) : null);
  }));
}

async function poll() {
  const question = ++questions;
  let jobs = null;
  try {
    jobs = (await get("/jobs")).jobs;
  } catch {
    // No answer (the server restarts, say): ask again, and take no task for gone.
  }
  if (jobs) {
    lastJobs = jobs;
    for (const job of jobs) {
      const waiter = waiting.get(job.id);
      if (waiter && !["queued", "running"].includes(job.state)) {
        waiting.delete(job.id);
        if (job.state === "done") waiter.resolve(job.result);
        else waiter.reject(job.state === "cancelled" ? new ApiError(409, { code: "job.cancelled", message: "cancelled" }) : new ApiError(500, job.error));
      }
    }
    // A task the answer doesn't list is gone (the server restarted), unless the question
    // was asked before the page knew of the task: the task may have started after it.
    for (const [id, waiter] of waiting) {
      if (question > waiter.known && !jobs.some((job) => job.id === id)) {
        waiting.delete(id);
        waiter.reject(new ApiError(404, { code: "job.not_found", message: "task gone" }));
      }
    }
  }
  renderJobs();
  const active = lastJobs.some((job) => ["queued", "running"].includes(job.state)) || waiting.size;
  const recent = lastJobs.some((job) => job.finished && Date.now() / 1000 - job.finished < 8);
  polling = active || recent ? setTimeout(poll, !jobs ? 3000 : active ? 700 : 2000) : null;
}

export function watchJobs() {
  if (!polling) polling = setTimeout(poll, 50);
}

// The answer of a change: at once, or when its task is done.
export function settled(answer) {
  if (!answer || !answer.job) return Promise.resolve(answer?.report ?? answer);
  return new Promise((resolve, reject) => {
    waiting.set(answer.job.id, { resolve, reject, known: questions });
    watchJobs();
  });
}

// --- the music player -----------------------------------------------------------------

export function play(path, title) {
  const bar = document.getElementById("player");
  const audio = document.getElementById("audio");
  document.getElementById("player-title").textContent = title || path.split("/").pop();
  audio.src = `${API}/audio?${query({ path })}`;
  bar.hidden = false;
  document.body.classList.add("has-player");
  audio.play().catch(() => {});
}

export function stopPlayer() {
  const audio = document.getElementById("audio");
  audio.pause();
  audio.removeAttribute("src");
  document.getElementById("player").hidden = true;
  document.body.classList.remove("has-player");
}

// --- small formatting helpers ---------------------------------------------------------

export function fileName(path) {
  return (path || "").split("/").pop();
}

export function folderOf(path) {
  const parts = (path || "").split("/");
  parts.pop();
  return parts.join("/");
}

export function songText(card) {
  return `${card.artist || "?"} – ${card.title || "?"}`;
}

export function day(stamp) {
  if (!stamp) return "";
  return new Date(stamp).toLocaleDateString(document.documentElement.lang, { year: "numeric", month: "short", day: "numeric" });
}

export function when(stamp) {
  if (!stamp) return "";
  return new Date(stamp).toLocaleString(document.documentElement.lang, { dateStyle: "medium", timeStyle: "short" });
}

export function size(bytes) {
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

export function thumbUrl(path, mtime, px = 320) {
  return `${API}/thumb?${query({ path, size: px, m: mtime || "" })}`;
}
