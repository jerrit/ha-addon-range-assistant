const BASE = (document.querySelector('meta[name="ingress-base"]')?.content || "").replace(/\/$/, "");
const main = document.getElementById("main");
const titleEl = document.getElementById("title");
const backBtn = document.getElementById("back");
const topActions = document.getElementById("top-actions");
const sheetRoot = document.getElementById("sheet-root");

let actions = {};
let pageData = {};
let flushDraft = null;
let renderToken = 0;
let repeat = null;

function u(path) {
  const clean = String(path || "").replace(/^\//, "");
  return (BASE ? BASE + "/" : "") + clean;
}
function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
}
// Features page (1.8.0): every optional feature can be switched off. Off hides it everywhere;
// data is never deleted. Elements carry class "f-<id>" and the stylesheet hides them.
const FEATURE_IDS = ["wishlist", "price_watch", "ammo", "batteries", "trackers", "maintenance", "cleaning_guides", "recall_watch", "loaners", "malfunctions", "range_guide", "shot_timer", "weather", "share_card", "range_nudge", "privacy"];
let features = {};
function feat(id) { return features[id] !== false; }
function applyFeatures(map) {
  features = Object.assign({}, map || {});
  FEATURE_IDS.forEach((id) => document.body.classList.toggle("off-" + id, !feat(id)));
}
// Pages that belong to one feature. Opening one while it is off shows a short note instead.
const ROUTE_FEATURES = {
  wishlist: "wishlist", wish: "wishlist", "wish-form": "wishlist",
  ammo: "ammo", "ammo-detail": "ammo", "ammo-form": "ammo",
  recalls: "recall_watch", share: "share_card", loaner: "loaners",
  guide: "range_guide", plans: "range_guide", plan: "range_guide", "plan-form": "range_guide",
  timer: "shot_timer",
};
let privacyOn = false;
// Privacy mode: on-screen masking only. Reports, backups, and forms keep real values.
function sv(value) {
  if (value == null || value === "") return value;
  return privacyOn ? "••••••" : value;
}
function setPrivacy(on) {
  privacyOn = !!on;
  document.body.classList.toggle("privacy", privacyOn);
}
function unlockToken() {
  try { return sessionStorage.getItem("ra-unlock") || ""; } catch (err) { return ""; }
}
function authHeaders(extra) {
  const token = unlockToken();
  return token ? { ...(extra || {}), "X-RA-Unlock": token } : { ...(extra || {}) };
}
function money(value) {
  if (value == null || value === "") return "—";
  if (privacyOn) return "$•••";
  return new Intl.NumberFormat(undefined, { style: "currency", currency: "USD" }).format(Number(value));
}
function num(value) {
  return new Intl.NumberFormat().format(Number(value) || 0);
}
function prettyDate(iso) {
  if (!iso) return "—";
  const [y, m, d] = String(iso).slice(0, 10).split("-").map(Number);
  if (!y || !m || !d) return iso;
  return new Date(y, m - 1, d).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}
function nowTime() {
  const now = new Date();
  return `${String(now.getHours()).padStart(2, "0")}:${String(now.getMinutes()).padStart(2, "0")}`;
}
function whenLabel(day) {
  return prettyDate(day.shot_date) + (day.shot_time ? ` ${day.shot_time}` : "");
}
function todayISO() {
  const now = new Date();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const d = String(now.getDate()).padStart(2, "0");
  return `${now.getFullYear()}-${m}-${d}`;
}
function toast(message) {
  const el = document.getElementById("toast");
  el.textContent = message;
  el.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => { el.hidden = true; }, 1600);
}
async function api(path, options = {}) {
  let response;
  try {
    response = await fetch(u(path), { ...options, headers: authHeaders(options.headers) });
  } catch (cause) {
    // No signal, a dropped connection, or a request that timed out.
    throw Object.assign(new Error("No connection"), { network: true });
  }
  if (response.status === 401) {
    let body = {};
    try { body = await response.clone().json(); } catch (err) { /* not json */ }
    if (body.locked) { showLock(); throw Object.assign(new Error("Locked"), { status: 401, locked: true }); }
  }
  if (!response.ok) {
    let message = "Something went wrong";
    let fromApp = false;
    try {
      const body = await response.json();
      if (typeof body.detail === "string") { message = body.detail; fromApp = true; }
    } catch (err) { /* not json */ }
    throw Object.assign(new Error(message), { status: response.status, app: fromApp });
  }
  if (response.status === 204) return null;
  const type = response.headers.get("content-type") || "";
  if (type.includes("json")) return response.json();
  return response.blob();
}
function send(path, method, payload) {
  return api(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}
async function upload(path, file, fields) {
  const body = new FormData();
  body.append("file", file);
  Object.entries(fields || {}).forEach(([key, value]) => body.append(key, value));
  return api(path, { method: "POST", body });
}
async function download(path, filename) {
  const response = await fetch(u(path), { headers: authHeaders() });
  if (response.status === 401) { showLock(); throw new Error("Locked"); }
  if (!response.ok) {
    let message = "Download failed";
    try {
      const body = await response.json();
      if (typeof body.detail === "string") message = body.detail;
    } catch (err) { /* ignore */ }
    throw new Error(message);
  }
  const blob = await response.blob();
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(link.href), 1500);
}
const Drafts = {
  load(key) {
    try { return JSON.parse(localStorage.getItem("ra-draft:" + key) || "null"); }
    catch (err) { return null; }
  },
  save(key, values) {
    localStorage.setItem("ra-draft:" + key, JSON.stringify({ savedAt: Date.now(), values }));
  },
  clear(key) { localStorage.removeItem("ra-draft:" + key); },
};
function meaningful(values, defaults) {
  const skip = defaults || {};
  return Object.entries(values).some(([key, value]) => {
    if (Object.prototype.hasOwnProperty.call(skip, key) && value === skip[key]) return false;
    if (Array.isArray(value)) return value.length > 0;
    return String(value ?? "").trim() !== "";
  });
}
function readForm(form) {
  const values = {};
  new FormData(form).forEach((value, key) => { values[key] = value; });
  return values;
}
function writeForm(form, values) {
  Object.entries(values || {}).forEach(([key, value]) => {
    const field = form.elements[key];
    if (field && value != null) field.value = value;
  });
}
function armDraft(key, read, opts = {}) {
  flushDraft = () => {
    const values = read();
    if (!opts.always && !meaningful(values, opts.defaults)) Drafts.clear(key);
    else Drafts.save(key, values);
  };
  return flushDraft;
}
function fail(form, error) {
  const box = form && form.querySelector(".form-error");
  if (box) {
    box.hidden = false;
    box.textContent = error.message || "Couldn't save";
  } else toast(error.message || "Couldn't save");
}
function bar(opts) {
  titleEl.textContent = opts.title;
  backBtn.hidden = !opts.back;
  const brand = document.getElementById("brand-logo");
  if (brand) brand.hidden = !!opts.back;
  backBtn.onclick = () => { location.hash = opts.back; };
  topActions.innerHTML = opts.action || "";
  document.querySelectorAll(".tab").forEach((button) => {
    const on = button.dataset.tab === opts.tab;
    button.classList.toggle("active", on);
    if (on) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  });
}
function closeSheet() {
  if (flushDraft) flushDraft();
  if (pageData.savedSubmit) {
    actions.submit = pageData.savedSubmit;
    pageData.savedSubmit = null;
  }
  sheetRoot.hidden = true;
  sheetRoot.innerHTML = "";
}
function stashSubmit() {
  if (!pageData.savedSubmit) pageData.savedSubmit = actions.submit || null;
}
function openSheet(html) {
  sheetRoot.hidden = false;
  sheetRoot.innerHTML = `<div class="backdrop" data-action="close-sheet"></div><div class="sheet" role="dialog"><div class="grab"></div>${html}</div>`;
}
function openLightbox(url) {
  // Opening a photo shows it in full, even a serial close-up that is blurred in privacy mode.
  sheetRoot.hidden = false;
  sheetRoot.innerHTML = `<div class="lightbox" data-action="close-sheet"><img alt="" src="${esc(url)}"><button class="lightbox-close" type="button" data-action="close-sheet">Close</button></div>`;
}
function chipButtons(field, all, current) {
  const query = String(current || "").trim().toLowerCase();
  const matches = (query ? all.filter((item) => item.toLowerCase().includes(query)) : all).slice(0, 12);
  return matches.map((item) => {
    const active = item.toLowerCase() === query ? " active" : "";
    return `<button type="button" class="chip${active}" data-action="fill" data-field="${esc(field)}" data-value="${esc(item)}">${esc(item)}</button>`;
  }).join("");
}
function photoButtons(prefix) {
  const id = prefix || "photo";
  return `
    <div class="photo-actions">
      <button type="button" class="ghost" id="${id}-take">Take photo</button>
      <button type="button" class="ghost" id="${id}-pick">Choose from library</button>
      <input id="${id}-cam" type="file" accept="image/*" capture="environment" hidden>
      <input id="${id}-lib" type="file" accept="image/*,application/pdf" hidden>
    </div>`;
}
function bindFileInputs(prefix, onFile) {
  const cam = document.getElementById(prefix + "-cam");
  const lib = document.getElementById(prefix + "-lib");
  document.getElementById(prefix + "-take").onclick = () => cam.click();
  document.getElementById(prefix + "-pick").onclick = () => lib.click();
  const take = (event) => {
    const file = event.target.files && event.target.files[0];
    if (file) onFile(file);
    event.target.value = "";
  };
  cam.onchange = take;
  lib.onchange = take;
}
function stopRepeat() {
  if (!repeat) return;
  clearTimeout(repeat.arm);
  clearInterval(repeat.tick);
  repeat = null;
}
function stepValue(input, delta) {
  const next = Math.max(0, (parseInt(input.value, 10) || 0) + delta);
  input.value = String(next);
  input.dispatchEvent(new Event("change", { bubbles: true }));
}
function filters() {
  try { return JSON.parse(sessionStorage.getItem("ra-filters") || "{}"); }
  catch (err) { return {}; }
}
function saveFilters(value) {
  sessionStorage.setItem("ra-filters", JSON.stringify(value));
}
function markSave() {
  document.body.classList.toggle("has-save", Boolean(document.querySelector(".savebar")));
}
async function suggest(field) {
  pageData.suggest = pageData.suggest || {};
  if (!pageData.suggest[field]) pageData.suggest[field] = await api("api/suggestions?field=" + encodeURIComponent(field));
  return pageData.suggest[field];
}

function openCreateSheet() {
  openSheet(`
    <h2>Add</h2>
    <button class="sheet-action" type="button" data-href="#/session/start">Range Mode (live count)</button>
    <button class="sheet-action" type="button" data-href="#/range/new">Log range day</button>
    <button class="sheet-action" type="button" data-action="start-photo">Add photo</button>
    <button class="sheet-action" type="button" data-action="start-cleaning">Log cleaning</button>
  `);
}

async function openPhotoSheet(preset) {
  const guns = await api("api/firearms");
  const days = await api("api/range-days");
  if (!guns.length && !days.length) {
    toast("Add a firearm or a range day first");
    return;
  }
  const draft = Drafts.load("sheet:photo");
  const gunOptions = guns.map((gun) => `<option value="gun:${gun.id}">${esc(gun.make)} ${esc(gun.model)} ${gun.serial ? "· " + esc(sv(gun.serial)) : ""}</option>`).join("");
  const dayOptions = days.map((day) => `<option value="day:${day.id}">Target · ${esc(prettyDate(day.shot_date))} ${esc(day.location)}</option>`).join("");
  openSheet(`
    <h2>Add photo</h2>
    <form id="photo-form">
      <label>Add to
        <select name="attach_to">${gunOptions}${dayOptions}</select>
      </label>
      <label>Kind
        <select name="kind">
          <option value="gallery">Gallery photo</option>
          <option value="serial">Serial photo</option>
          <option value="receipt">Receipt</option>
          <option value="document">Document</option>
          <option value="target">Target photo</option>
        </select>
      </label>
      <label>Caption <input name="caption" maxlength="300"></label>
      ${photoButtons("add")}
      <p class="muted small" id="photo-name">No file chosen yet. Photos are saved when you upload.</p>
      <p class="form-error" hidden></p>
      <button class="primary" type="submit">Upload</button>
    </form>
  `);
  const form = document.getElementById("photo-form");
  if (preset && preset.gun) form.elements.attach_to.value = "gun:" + preset.gun;
  if (preset && preset.kind) form.elements.kind.value = preset.kind;
  if (draft && draft.values) writeForm(form, draft.values);
  let chosen = null;
  bindFileInputs("add", (file) => {
    chosen = file;
    document.getElementById("photo-name").textContent = file.name;
    Drafts.save("sheet:photo", readForm(form));
  });
  form.addEventListener("input", () => Drafts.save("sheet:photo", readForm(form)));
  stashSubmit();
  actions.submit = async (current) => {
    if (!chosen) return fail(current, new Error("Choose a photo first"));
    const target = current.elements.attach_to.value;
    const kind = current.elements.kind.value;
    const caption = current.elements.caption.value;
    const [type, id] = target.split(":");
    let path = `api/firearms/${id}/photos`;
    const fields = { caption };
    if (type === "day" || kind === "target") {
      if (type !== "day") return fail(current, new Error("Pick a range day for a target photo"));
      path = `api/range-days/${id}/photos`;
    } else fields.kind = kind === "target" ? "gallery" : kind;
    const button = current.querySelector("[type=submit]");
    button.disabled = true;
    try {
      await upload(path, chosen, fields);
      Drafts.clear("sheet:photo");
      flushDraft = null;
      closeSheet();
      toast("Photo saved");
      render();
    } catch (error) {
      fail(current, error);
      button.disabled = false;
    }
  };
}

async function openCleaningSheet(presetId) {
  const guns = await api("api/firearms");
  if (!guns.length) {
    toast("Add a firearm first");
    return;
  }
  const draft = Drafts.load("sheet:cleaning");
  openSheet(`
    <h2>Log cleaning</h2>
    <form id="clean-form">
      <label>Firearm
        <select name="firearm_id">
          ${guns.map((gun) => `<option value="${gun.id}">${esc(gun.make)} ${esc(gun.model)}${gun.serial ? " · " + esc(sv(gun.serial)) : ""}</option>`).join("")}
        </select>
      </label>
      <p class="muted small" id="clean-stat"></p>
      <div id="clean-guide" class="clean-guide"></div>
      <div class="pair">
        <label>Date <input type="date" name="cleaned_at" required value="${todayISO()}"></label>
        <label>Time <input type="time" name="cleaned_time" value="${nowTime()}"></label>
      </div>
      <label>Notes <textarea name="notes"></textarea></label>
      <p class="muted small">Rounds fired after this time count toward the next cleaning, including later the same day. Clear the time if you only know the date.</p>
      <p class="form-error" hidden></p>
      <button class="primary" type="submit">Save cleaning</button>
    </form>
  `);
  const form = document.getElementById("clean-form");
  if (presetId) form.elements.firearm_id.value = String(presetId);
  if (draft && draft.values) writeForm(form, draft.values);
  const showStat = () => {
    const gun = guns.find((item) => String(item.id) === form.elements.firearm_id.value);
    const stat = document.getElementById("clean-stat");
    if (!gun || !stat) return;
    stat.textContent = `${num(gun.rounds_since_cleaning)} rounds since cleaning` + (gun.cleaning_interval ? ` · interval ${num(gun.cleaning_interval)}` : "");
  };
  // 1.6.0: saved guide links (or a search) for the selected gun, handy while cleaning.
  const paintGuide = async () => {
    const gun = guns.find((item) => String(item.id) === form.elements.firearm_id.value);
    const box = document.getElementById("clean-guide");
    if (!gun || !box || !feat("cleaning_guides")) return;
    try {
      const info = await api(`api/firearms/${gun.id}/guides`);
      if (!document.getElementById("clean-guide") || String(gun.id) !== form.elements.firearm_id.value) return;
      box.innerHTML = info.guides.length
        ? `<p class="eyebrow">Cleaning guide</p>${info.guides.slice(0, 3).map((item) => guideRow(item, null)).join("")}`
        : findGuideLinks(gun);
    } catch (err) { box.innerHTML = ""; }
  };
  showStat();
  paintGuide();
  form.elements.firearm_id.addEventListener("change", () => { showStat(); paintGuide(); });
  form.addEventListener("input", () => Drafts.save("sheet:cleaning", readForm(form)));
  stashSubmit();
  actions.submit = async (current) => {
    const button = current.querySelector("[type=submit]");
    button.disabled = true;
    try {
      await send(`api/firearms/${current.elements.firearm_id.value}/cleanings`, "POST", {
        cleaned_at: current.elements.cleaned_at.value,
        cleaned_time: current.elements.cleaned_time.value,
        notes: current.elements.notes.value,
      });
      Drafts.clear("sheet:cleaning");
      flushDraft = null;
      closeSheet();
      toast("Cleaning logged");
      render();
    } catch (error) {
      fail(current, error);
      button.disabled = false;
    }
  };
}

// ===== 1.6.0: external links, cleaning guides, wish list =====
const WISH_KINDS = [["gun", "Gun"], ["optic", "Optic"], ["accessory", "Accessory"], ["ammo", "Ammo"], ["other", "Other"]];
const WISH_PRIORITIES = [["must", "Must have"], ["want", "Want"], ["someday", "Someday"]];
const WISH_CODES = { gun: "GUN", optic: "OPT", accessory: "ACC", ammo: "AMM", other: "OTH" };
const wishUi = { kind: "", showAcquired: false };
function labelOf(list, key) {
  const found = list.find((item) => item[0] === key);
  return found ? found[1] : key;
}
// Only http(s) links are ever rendered as anchors. target=_blank + rel=noopener so they open in the
// external browser from the Home Assistant iOS companion app instead of inside the iframe.
function safeHref(url) {
  try {
    const parsed = new URL(String(url || ""), location.href);
    return parsed.protocol === "http:" || parsed.protocol === "https:" ? parsed.href : "";
  } catch (err) { return ""; }
}
function extLink(url, inner, cls) {
  const href = safeHref(url);
  if (!href) return `<span class="${cls || ""}">${inner}</span>`;
  return `<a class="${cls || ""}" href="${esc(href)}" target="_blank" rel="noopener noreferrer">${inner}</a>`;
}
function linkKind(url) {
  const href = safeHref(url);
  if (/(^https?:\/\/(www\.|m\.)?(youtube\.com|youtu\.be))/i.test(href)) return "Video";
  if (/\.pdf($|\?)/i.test(href) || /pdf/i.test((href.split("?")[1] || ""))) return "PDF";
  return "Link";
}
function linkHost(url) {
  try { return new URL(url).hostname.replace(/^www\./, ""); } catch (err) { return ""; }
}
function guideRow(item, editable) {
  const kind = item.kind || linkKind(item.url);
  const kindLabel = kind === "video" ? "Video" : kind === "manual" ? "PDF" : kind;
  const main = extLink(item.url, `<span class="title">${esc(item.title || linkHost(item.url))}</span><span class="small muted"><span class="kind-tag">${esc(kindLabel)}</span> ${esc(linkHost(item.url))}</span>`, "grow guide-main");
  return `<div class="row guide-row">${main}${editable ? `<button type="button" class="ghost mini" data-action="${editable.action}" data-id="${editable.id ?? ""}" data-index="${editable.index ?? ""}">${editable.label}</button>` : ""}</div>`;
}
function findGuideLinks(gun) {
  const name = `${gun.make || ""} ${gun.model || ""}`.trim();
  const yt = `https://www.youtube.com/results?search_query=${encodeURIComponent(name + " field strip cleaning")}`;
  const web = `https://www.google.com/search?q=${encodeURIComponent(name + " owner's manual pdf")}`;
  return `<p class="eyebrow">Find a guide</p><div class="pair tight">${extLink(yt, "YouTube: field strip", "btn ghost")}${extLink(web, "Web: owner's manual PDF", "btn ghost")}</div>`;
}
function guideSection(gun) {
  if (!feat("cleaning_guides")) return "";
  const saved = gun.guides || [];
  const suggested = gun.suggestions || [];
  return `
    <h2 class="section-title">Cleaning guide${saved.length ? ` <span class="count-pill">${saved.length}</span>` : ""}</h2>
    ${saved.length ? saved.map((item) => guideRow(item, { action: "edit-guide", id: item.id, label: "Edit" })).join("") : `<p class="muted">Save a manual or a field-strip video here so it is one tap away when you clean.</p>`}
    <button class="ghost" type="button" data-action="add-guide">Add a link</button>
    ${suggested.length ? `<p class="eyebrow">Suggested for this model</p>${suggested.map((item, index) => guideRow(item, { action: "save-suggested", index, label: "Save" })).join("")}` : ""}
    ${findGuideLinks(gun)}
  `;
}
function bindGuideActions(gun) {
  const sheet = (guide) => {
    openSheet(`
      <h2>${guide ? "Edit guide link" : "Add guide link"}</h2>
      <form id="guide-form">
        <label>Title <input name="title" maxlength="120" placeholder="Field strip video" value="${esc(guide ? guide.title : "")}"></label>
        <label>Link <input name="url" type="url" inputmode="url" maxlength="1000" required placeholder="https://" value="${esc(guide ? guide.url : "")}"></label>
        <p class="form-error" hidden></p>
        <button class="primary" type="submit">Save link</button>
        ${guide ? `<button class="danger" type="button" data-action="delete-guide" data-id="${guide.id}">Delete this link</button>` : ""}
      </form>
    `);
    stashSubmit();
    actions.submit = async (form) => {
      try {
        const payload = { title: form.title.value, url: form.url.value };
        await send(guide ? `api/guides/${guide.id}` : `api/firearms/${gun.id}/guides`, guide ? "PATCH" : "POST", payload);
        closeSheet();
        toast("Saved");
        render();
      } catch (error) { fail(form, error); }
    };
  };
  actions["add-guide"] = () => sheet(null);
  actions["edit-guide"] = (button) => sheet((gun.guides || []).find((item) => String(item.id) === button.dataset.id));
  actions["delete-guide"] = async (button) => {
    if (!confirm("Delete this link?")) return;
    await api(`api/guides/${button.dataset.id}`, { method: "DELETE" });
    closeSheet();
    toast("Deleted");
    render();
  };
  actions["save-suggested"] = async (button) => {
    const item = (gun.suggestions || [])[Number(button.dataset.index)];
    if (!item) return;
    button.disabled = true;
    try {
      await send(`api/firearms/${gun.id}/guides`, "POST", { title: item.title, url: item.url });
      toast("Saved");
      render();
    } catch (error) { toast(error.message); button.disabled = false; }
  };
}

// --- wish list ---
function wishThumb(item) {
  return item.photo
    ? `<img class="thumb thumb-sm" alt="" src="${esc(u(item.photo.thumb_url))}">`
    : `<div class="ph thumb-sm ph-wish">${WISH_CODES[item.kind] || "—"}</div>`;
}
function wishPrices(item) {
  const bits = [];
  if (item.target_price != null) bits.push(`Target <span class="tnum wish-price">${money(item.target_price)}</span>`);
  if (item.seen_price != null) bits.push(`Seen <span class="tnum wish-price">${money(item.seen_price)}</span>`);
  return bits.join(" · ");
}
function wishRow(item) {
  const sub = [item.make, item.model].filter(Boolean).join(" ");
  const meta = [labelOf(WISH_KINDS, item.kind), item.caliber].filter(Boolean).join(" · ");
  const atTarget = item.target_price != null && item.seen_price != null && item.seen_price <= item.target_price;
  return `<button class="row list-button wish-row" type="button" data-href="#/more/wishlist/${item.id}">
    ${wishThumb(item)}
    <span class="grow">
      <span class="title">${esc(item.name)} ${trackerIcon(item)}</span>
      ${sub && sub !== item.name ? `<span class="small muted">${esc(sub)}</span>` : ""}
      <span class="small muted">${esc(meta)}${item.links.length ? ` · ${item.links.length} link${item.links.length === 1 ? "" : "s"}` : ""}</span>
      ${wishPrices(item) ? `<span class="small">${wishPrices(item)}</span>` : ""}
    </span>
    ${atTarget ? `<span class="badge ok">At target</span>` : ""}
  </button>`;
}
function acquiredRow(item) {
  const where = { firearm: "Firearm", accessory: "Accessory", ammo: "Ammo" }[item.acquired_as] || "";
  return `<div class="row wish-row done">
    <button class="grow wish-main" type="button" data-href="#/more/wishlist/${item.id}">
      <span class="title">${esc(item.name)}</span>
      <span class="small muted">Got it ${esc(prettyDate(item.acquired_on))}${where ? ` · added as ${esc(where.toLowerCase())}` : ""}</span>
    </button>
    <button type="button" class="ghost mini" data-action="wish-reopen" data-id="${item.id}">Reopen</button>
  </div>`;
}
const PRICE_ICON = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3.5 12.6V4.8c0-.7.6-1.3 1.3-1.3h7.8l8 8a1.3 1.3 0 0 1 0 1.8l-7.8 7.8a1.3 1.3 0 0 1-1.8 0z"/><circle cx="8" cy="8" r="1.6"/></svg>`;
function priceAlertRow(item) {
  const good = ["price_drop", "back_in_stock", "back"].includes(item.kind);
  // Privacy mode hides dollar amounts, including the ones in the alert text.
  const text = privacyOn ? String(item.message || "").replace(/\$[\d,]+(\.\d\d)?/g, "$•••") : item.message;
  const wish = `#/more/wishlist/${item.wish_id}`;
  // Swipes like the gun rows in Needs attention: Open, Store, Dismiss.
  return `<div class="swipe" data-swipe="price-${item.id}">
    <div class="swipe-actions">
      <button type="button" class="swipe-open" data-href="${wish}">Open</button>
      ${extLink(item.url, "Store", "swipe-store")}
      <button type="button" class="swipe-clear" data-action="price-dismiss" data-id="${item.id}">Dismiss</button>
    </div>
    <div class="swipe-front"><button class="row list-button attn attn-price ${good ? "good" : "bad"}" type="button" data-href="${wish}">
      <div class="ph thumb-sm ph-price">${PRICE_ICON}</div>
      <span class="grow">
        <span class="title">${esc(item.title)}</span>
        ${text ? `<span class="small">${esc(text)}</span>` : ""}
        <span class="small muted">${esc(item.host || "")}</span>
      </span>
      <span class="swipe-label" aria-hidden="true">‹ Swipe</span>
    </button><span class="swipe-desk">${extLink(item.url, "Store page", "btn ghost")}<button type="button" class="ghost" data-action="price-dismiss" data-id="${item.id}">Dismiss</button></span></div>
  </div>`;
}
async function renderWishlist(alive) {
  bar({ title: "Wish list", tab: "more", back: "#/more", action: `<button class="text-btn" type="button" data-href="#/more/wishlist/new">Add</button>` });
  const query = `acquired=${wishUi.showAcquired ? 1 : 0}${wishUi.kind ? "&kind=" + encodeURIComponent(wishUi.kind) : ""}`;
  const [data, alerts] = await Promise.all([
    api(`api/wishlist?${query}`),
    feat("price_watch") ? api("api/price-watch/alerts").catch(() => []) : Promise.resolve([]),
  ]);
  if (!alive()) return;
  const chips = [["", "All"]].concat(WISH_KINDS).map(([key, label]) => `<button type="button" class="chip${wishUi.kind === key ? " active" : ""}" data-action="wish-kind" data-value="${key}">${label}</button>`).join("");
  const groups = WISH_PRIORITIES.map(([key, label]) => {
    const list = data.items.filter((item) => item.priority === key);
    return list.length ? `<h2 class="section-title">${label} <span class="count-pill">${list.length}</span></h2>${list.map(wishRow).join("")}` : "";
  }).join("");
  main.innerHTML = `
    ${alerts.length ? `<h2 class="section-title f-price_watch">Price alerts <span class="count-pill">${alerts.length}</span></h2><div class="f-price_watch">${alerts.map(priceAlertRow).join("")}</div>` : ""}
    <div class="chips" id="wish-kinds">${chips}</div>
    ${groups || `<p class="empty">${data.open_count ? "Nothing of that type on the list." : "Nothing on the wish list yet. Add what you are after: links, a target price, how badly you want it."}</p>`}
    ${data.acquired_count || data.acquired.length ? `<button class="ghost" type="button" data-action="wish-toggle-acquired">${wishUi.showAcquired ? "Hide" : "Show"} acquired (${num(data.acquired_count)})</button>` : ""}
    ${wishUi.showAcquired && data.acquired.length ? `<h2 class="section-title">Acquired</h2>${data.acquired.map(acquiredRow).join("")}` : ""}
  `;
  actions["price-dismiss"] = async (button) => {
    try {
      await api(`api/price-watch/alerts/${button.dataset.id}/dismiss`, { method: "POST" });
      toast("Dismissed");
      render();
    } catch (error) { toast(error.message); }
  };
  actions["wish-kind"] = (button) => { wishUi.kind = button.dataset.value; render(); };
  actions["wish-toggle-acquired"] = () => { wishUi.showAcquired = !wishUi.showAcquired; render(); };
  actions["wish-reopen"] = async (button) => { await send(`api/wishlist/${button.dataset.id}/reopen`, "POST", {}); toast("Back on the list"); render(); };
}

// Price watch (1.12.0): a switch on each wish-list link, the last price found, and a short history.
function checkedLabel(iso) {
  if (!iso) return "";
  const when = new Date(iso);
  if (Number.isNaN(when.getTime())) return "";
  const today = new Date();
  if (when.toDateString() === today.toDateString()) return "today";
  return when.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}
function priceLinkRow(link, acquired) {
  const row = guideRow({ title: link.title, url: link.url }, null);
  if (acquired) return row;
  const checked = link.checked_at ? ` · checked ${esc(checkedLabel(link.checked_at))}` : "";
  let status = "";
  if (link.price_status === "ok") {
    const stock = link.in_stock === true ? " · In stock" : link.in_stock === false ? " · Out of stock" : "";
    const low = link.low_price != null && link.low_price < link.price ? ` · lowest <span class="wish-price">${money(link.low_price)}</span>` : "";
    status = `<p class="small price-status ok"><b class="wish-price">${money(link.price)}</b>${stock}${low}${checked}</p>`;
  } else if (link.price_status) {
    const note = link.price_note ? ` (${esc(link.price_note)})` : "";
    const streak = ["blocked", "down"].includes(link.price_status) && link.fail_count > 1 ? ` · ${num(link.fail_count)} checks in a row` : "";
    status = `<p class="small price-status bad">${esc(link.price_status_text)}${note}${streak}${checked}</p>`;
  }
  const history = (link.history || []).length > 1
    ? `<p class="small muted price-history">${link.history.slice(0, 6).map((entry) => `${esc(checkedLabel(entry.checked_at))} <span class="wish-price">${money(entry.price)}</span>`).join(" · ")}</p>`
    : "";
  return `<div class="price-link">${row}
    <div class="price-panel f-price_watch">
      <button type="button" class="price-toggle" data-action="price-watch" data-id="${link.id}" aria-pressed="${link.watch}"><span class="grow">Watch price</span><span class="switch${link.watch ? " on" : ""}" aria-hidden="true"><i></i></span></button>
      ${link.watch ? status + history + `<button type="button" class="ghost mini" data-action="price-check" data-id="${link.id}">Check now</button>` : ""}
    </div>
  </div>`;
}
async function renderWish(id, alive) {
  const item = await api("api/wishlist/" + id);
  if (!alive()) return;
  pageData.wish = item;
  bar({ title: item.name, tab: "more", back: "#/more/wishlist", action: `<button class="text-btn" type="button" data-href="#/more/wishlist/${id}/edit">Edit</button>` });
  const acquired = item.status === "acquired";
  const madeAs = { firearm: "Firearm", accessory: "Accessory", ammo: "Ammo" }[item.acquired_as] || "";
  const madePath = item.acquired_as === "firearm" ? `#/firearms/${item.acquired_id}` : item.acquired_as === "ammo" ? `#/more/ammo/${item.acquired_id}` : item.acquired_as === "accessory" ? `#/more/accessories/${item.acquired_id}` : "";
  main.innerHTML = `
    ${acquired ? `<div class="banner wish-done"><b>Got it ${esc(prettyDate(item.acquired_on))}</b><span>Added to your collection${madeAs ? " as " + esc(madeAs.toLowerCase()) : ""}.</span>${madePath ? `<button class="ghost" type="button" data-href="${madePath}">Open ${esc(madeAs.toLowerCase())}</button>` : ""}<button class="ghost" type="button" data-action="wish-undo">Reopen (undo)</button></div>` : ""}
    ${item.photo ? `<button class="slot wish-photo" type="button" data-action="zoom" data-url="${esc(u(item.photo.url))}"><img alt="" src="${esc(u(item.photo.thumb_url))}"></button>` : ""}
    <section class="card kv">
      <span>Type</span><b>${esc(labelOf(WISH_KINDS, item.kind))}</b>
      <span>Priority</span><b>${esc(labelOf(WISH_PRIORITIES, item.priority))}</b>
      ${item.make ? `<span>Make</span><b>${esc(item.make)}</b>` : ""}
      ${item.model ? `<span>Model</span><b>${esc(item.model)}</b>` : ""}
      ${item.caliber ? `<span>Caliber</span><b>${esc(item.caliber)}</b>` : ""}
      <span>Target price</span><b class="tnum wish-price">${money(item.target_price)}</b>
      <span>Seen at</span><b class="tnum wish-price">${money(item.seen_price)}</b>
    </section>
    <h2 class="section-title">Links${item.links.length ? ` <span class="count-pill">${item.links.length}</span>` : ""}</h2>
    ${item.links.length ? item.links.map((link) => priceLinkRow(link, acquired)).join("") : `<p class="muted">No links saved. Edit to add where to buy it or reviews.</p>`}
    ${item.tracker_name ? `<section class="card">${findMyButton(item)}</section>` : ""}
    ${item.notes ? `<h2 class="section-title">Notes</h2><section class="card"><p class="notes-body">${esc(item.notes)}</p></section>` : ""}
    ${acquired ? "" : `
      <button class="primary" type="button" data-action="wish-gotit">Got it!</button>
      <div class="pair tight">
        <button class="ghost" type="button" data-action="wish-move" data-dir="up">Move up</button>
        <button class="ghost" type="button" data-action="wish-move" data-dir="down">Move down</button>
      </div>`}
    <button class="ghost" type="button" data-action="wish-photo">${item.photo ? "Replace photo" : "Add photo"}</button>
    <button class="danger" type="button" data-action="wish-delete">Delete from wish list</button>
  `;
  const priceToast = (link) => link.price_status === "ok"
    ? `Found ${money(link.price)}${link.in_stock === false ? " · out of stock" : ""}`
    : link.price_status_text || "Checked";
  actions["price-watch"] = async (button) => {
    const on = button.getAttribute("aria-pressed") !== "true";
    button.disabled = true;
    if (on) toast("Checking the page…");
    try {
      const link = await send(`api/price-watch/links/${button.dataset.id}`, "POST", { watch: on });
      toast(on ? priceToast(link) : "Price watch off");
      render();
    } catch (error) { toast(error.message); button.disabled = false; }
  };
  actions["price-check"] = async (button) => {
    button.disabled = true;
    button.textContent = "Checking…";
    try {
      const link = await send(`api/price-watch/links/${button.dataset.id}/check`, "POST", {});
      toast(priceToast(link));
      render();
    } catch (error) { toast(error.message); button.disabled = false; button.textContent = "Check now"; }
  };
  actions["wish-undo"] = async () => { await send(`api/wishlist/${id}/reopen`, "POST", {}); toast("Back on the list"); render(); };
  actions["wish-move"] = async (button) => { await send(`api/wishlist/${id}/move`, "POST", { direction: button.dataset.dir }); toast(button.dataset.dir === "up" ? "Moved up" : "Moved down"); };
  actions["wish-delete"] = async () => {
    if (!confirm("Delete this wish list item?")) return;
    await api(`api/wishlist/${id}`, { method: "DELETE" });
    toast("Deleted");
    location.hash = "#/more/wishlist";
  };
  actions["wish-photo"] = () => {
    const input = document.createElement("input");
    input.type = "file";
    input.accept = "image/*";
    input.onchange = async () => {
      if (!input.files[0]) return;
      try { await upload(`api/wishlist/${id}/photo`, input.files[0], {}); toast("Photo saved"); render(); } catch (error) { toast(error.message); }
    };
    input.click();
  };
  actions["wish-gotit"] = () => {
    const what = item.kind === "gun" ? "a firearm" : item.kind === "ammo" ? "an ammo entry" : "an accessory";
    openSheet(`
      <h2>Got it!</h2>
      <p>This adds ${what} with the name, make, model, caliber, price and notes carried over, marks this wish as acquired, and opens the new entry so you can finish the details (serial, location, and the rest).</p>
      <p class="muted small">It stays in your acquired history. Reopen it any time to undo.</p>
      <button class="primary" type="button" data-action="wish-gotit-go">Add it and finish details</button>
      <button class="ghost" type="button" data-action="close-sheet">Not yet</button>
    `);
    actions["wish-gotit-go"] = async (button) => {
      button.disabled = true;
      try {
        const result = await send(`api/wishlist/${id}/got-it`, "POST", {});
        closeSheet();
        toast("Added. Finish the details.");
        location.hash = result.created.path;
      } catch (error) { toast(error.message); button.disabled = false; }
    };
  };
}

async function renderWishForm(id, alive) {
  const existing = id ? await api("api/wishlist/" + id) : null;
  if (!alive()) return;
  const source = existing || { kind: wishUi.kind || "gun", priority: "want", links: [] };
  bar({ title: id ? "Edit wish" : "Add to wish list", tab: "more", back: id ? `#/more/wishlist/${id}` : "#/more/wishlist" });
  const linkRow = (link) => `<div class="link-row"><input name="link_title" maxlength="120" placeholder="Title (optional)" value="${esc(link.title || "")}"><input name="link_url" type="url" inputmode="url" maxlength="1000" placeholder="https://" value="${esc(link.url || "")}"><button type="button" class="ghost mini" data-action="wish-link-remove" aria-label="Remove link">✕</button></div>`;
  main.innerHTML = `
    <form id="editor">
      <label>Name <input name="name" maxlength="160" required placeholder="What is it?" value="${esc(source.name || "")}"></label>
      <div class="pair">
        <label>Type <select name="kind">${WISH_KINDS.map(([key, label]) => `<option value="${key}"${source.kind === key ? " selected" : ""}>${label}</option>`).join("")}</select></label>
        <label>Priority <select name="priority">${WISH_PRIORITIES.map(([key, label]) => `<option value="${key}"${source.priority === key ? " selected" : ""}>${label}</option>`).join("")}</select></label>
      </div>
      <div class="pair">
        <label>Make <input name="make" maxlength="80" value="${esc(source.make || "")}"></label>
        <label>Model <input name="model" maxlength="120" value="${esc(source.model || "")}"></label>
      </div>
      <label>Caliber <input name="caliber" maxlength="80" value="${esc(source.caliber || "")}"></label>
      <div class="pair">
        <label>Target price <input name="target_price" inputmode="decimal" value="${source.target_price ?? ""}"></label>
        <label>Seen at <input name="seen_price" inputmode="decimal" value="${source.seen_price ?? ""}"></label>
      </div>
      <p class="eyebrow">Links</p>
      <div id="wish-links">${(source.links.length ? source.links : [{}]).map(linkRow).join("")}</div>
      <button class="ghost" type="button" data-action="wish-link-add">Add another link</button>
      ${trackerFields(source)}
      <label>Notes <textarea name="notes">${esc(source.notes || "")}</textarea></label>
      <label>Photo (optional) <input type="file" name="photo" accept="image/*"></label>
      <div class="savebar">
        <p class="form-error" hidden></p>
        <button class="primary" type="submit">Save</button>
      </div>
    </form>
  `;
  actions["wish-link-add"] = () => { document.getElementById("wish-links").insertAdjacentHTML("beforeend", linkRow({})); };
  actions["wish-link-remove"] = (button) => { button.closest(".link-row").remove(); };
  actions.submit = async (form) => {
    const button = form.querySelector("[type=submit]");
    button.disabled = true;
    const links = [...form.querySelectorAll(".link-row")].map((row) => ({ title: row.querySelector("[name=link_title]").value, url: row.querySelector("[name=link_url]").value })).filter((link) => link.url.trim());
    const payload = {
      name: form.name.value, kind: form.kind.value, priority: form.priority.value, make: form.make.value, model: form.model.value, caliber: form.caliber.value,
      target_price: form.target_price.value === "" ? null : form.target_price.value,
      seen_price: form.seen_price.value === "" ? null : form.seen_price.value,
      notes: form.notes.value, links,
      tracker_name: form.tracker_name.value, tracker_type: form.tracker_name.value.trim() ? form.tracker_type.value : "",
    };
    try {
      const saved = await send(id ? "api/wishlist/" + id : "api/wishlist", id ? "PATCH" : "POST", payload);
      const file = form.photo.files[0];
      if (file) { try { await upload(`api/wishlist/${saved.id}/photo`, file, {}); } catch (error) { toast("Saved, but the photo failed: " + error.message); } }
      else toast("Saved");
      location.hash = "#/more/wishlist/" + saved.id;
    } catch (error) {
      fail(form, error);
      button.disabled = false;
    }
  };
}

function route() {
  const hash = (location.hash || "#/").split("?")[0];
  const matchers = [
    [/^#\/loaners\/(\d+)$/, "loaner", "firearms"],
    [/^#\/firearms\/new$/, "firearm-form", null],
    [/^#\/firearms\/(\d+)\/edit$/, "firearm-form", "firearms"],
    [/^#\/firearms\/(\d+)$/, "firearm", "firearms"],
    [/^#\/firearms$/, "firearms", "firearms"],
    [/^#\/session\/start$/, "session-start", "range"],
    [/^#\/session$/, "session", "range"],
    [/^#\/timer$/, "timer", "range"],
    [/^#\/range\/new$/, "range-form", null],
    [/^#\/range\/(\d+)\/edit$/, "range-form", "range"],
    [/^#\/range\/(\d+)\/share$/, "share", "range"],
    [/^#\/range\/(\d+)$/, "range-detail", "range"],
    [/^#\/range$/, "range", "range"],
    [/^#\/more\/guide\/plans\/new$/, "plan-form", "more"],
    [/^#\/more\/guide\/plans\/(\d+)\/edit$/, "plan-form", "more"],
    [/^#\/more\/guide\/plans\/(\d+)$/, "plan", "more"],
    [/^#\/more\/guide\/plans$/, "plans", "more"],
    [/^#\/more\/guide$/, "guide", "more"],
    [/^#\/more\/wishlist\/new$/, "wish-form", "more"],
    [/^#\/more\/wishlist\/(\d+)\/edit$/, "wish-form", "more"],
    [/^#\/more\/wishlist\/(\d+)$/, "wish", "more"],
    [/^#\/more\/wishlist$/, "wishlist", "more"],
    [/^#\/more\/locations$/, "locations", "more"],
    [/^#\/more\/ammo\/new$/, "ammo-form", "more"],
    [/^#\/more\/ammo\/(\d+)\/edit$/, "ammo-form", "more"],
    [/^#\/more\/ammo\/(\d+)$/, "ammo-detail", "more"],
    [/^#\/more\/ammo$/, "ammo", "more"],
    [/^#\/more\/recalls$/, "recalls", "more"],
    [/^#\/more\/features$/, "features", "more"],
    [/^#\/more\/accessories\/new$/, "accessory-form", "more"],
    [/^#\/more\/accessories\/(\d+)\/edit$/, "accessory-form", "more"],
    [/^#\/more\/accessories\/(\d+)$/, "accessory-detail", "more"],
    [/^#\/more\/accessories$/, "accessories", "more"],
    [/^#\/more\/licenses\/new$/, "license-form", "more"],
    [/^#\/more\/licenses\/(\d+)\/edit$/, "license-form", "more"],
    [/^#\/more\/licenses\/(\d+)$/, "license", "more"],
    [/^#\/more\/licenses$/, "licenses", "more"],
    [/^#\/more\/backup$/, "backup", "more"],
    [/^#\/more\/security$/, "security", "more"],
    [/^#\/more\/import$/, "csv-import", "more"],
    [/^#\/more\/report$/, "report-builder", "more"],
    [/^#\/more$/, "more", "more"],
    [/^#\/$/, "home", "home"],
  ];
  for (const [pattern, name, tab] of matchers) {
    const found = hash.match(pattern);
    if (found) return { name, tab, id: found[1] || null };
  }
  return { name: "home", tab: "home", id: null };
}

async function render() {
  const token = ++renderToken;
  const alive = () => token === renderToken;
  const current = route();
  main.scrollTop = 0;
  actions = {};
  closeTimer();
  pageData = { suggest: pageData.suggest };
  flushDraft = null;
  try {
    document.body.classList.toggle("range-mode", current.name === "session" || current.name === "session-start" || current.name === "timer" || (current.name === "range-detail" && /[?&]done\b/.test(location.hash)) || current.name === "share");
    Awake.sync(current.name === "session");
    const viewer = document.getElementById("share-viewer");
    if (viewer) viewer.remove();
    ensureSvgDefs();
    if (ROUTE_FEATURES[current.name] && !feat(ROUTE_FEATURES[current.name])) renderFeatureOff(ROUTE_FEATURES[current.name], current.tab);
    else if (current.name === "home") await renderHome(alive);
    else if (current.name === "firearms") await renderFirearms(alive);
    else if (current.name === "loaner") await renderLoaner(current.id, alive);
    else if (current.name === "firearm") await renderFirearm(current.id, alive);
    else if (current.name === "firearm-form") await renderFirearmForm(current.id, alive);
    else if (current.name === "range") await renderRange(alive);
    else if (current.name === "range-detail") await renderRangeDetail(current.id, alive);
    else if (current.name === "share") await renderShare(current.id, alive);
    else if (current.name === "range-form") await renderRangeForm(current.id, alive);
    else if (current.name === "more") await renderMore(alive);
    else if (current.name === "locations") await renderLocations(alive);
    else if (current.name === "guide") await renderGuide(alive);
    else if (current.name === "plans") await renderPlans(alive);
    else if (current.name === "plan") await renderPlan(current.id, alive);
    else if (current.name === "plan-form") await renderPlanForm(current.id, alive);
    else if (current.name === "wishlist") await renderWishlist(alive);
    else if (current.name === "wish") await renderWish(current.id, alive);
    else if (current.name === "wish-form") await renderWishForm(current.id, alive);
    else if (current.name === "licenses") await renderLicenses(alive);
    else if (current.name === "license") await renderLicense(current.id, alive);
    else if (current.name === "license-form") await renderLicenseForm(current.id, alive);
    else if (current.name === "backup") await renderBackup(alive);
    else if (current.name === "security") await renderSecurity(alive);
    else if (current.name === "csv-import") await renderCsvImport(alive);
    else if (current.name === "report-builder") await renderReportBuilder(alive);
    else if (current.name === "ammo") await renderAmmo(alive);
    else if (current.name === "ammo-detail") await renderAmmoDetail(current.id, alive);
    else if (current.name === "ammo-form") await renderAmmoForm(current.id, alive);
    else if (current.name === "recalls") await renderRecalls(alive);
    else if (current.name === "features") await renderFeatures(alive);
    else if (current.name === "accessories") await renderAccessories(alive);
    else if (current.name === "session-start") await renderSessionStart(alive);
    else if (current.name === "session") await renderSession(alive);
    else if (current.name === "timer") await renderTimer(alive);
    else if (current.name === "accessory-detail") await renderAccessoryDetail(current.id, alive);
    else if (current.name === "accessory-form") await renderAccessoryForm(current.id, alive);
    if (!alive()) return;
    markSave();
  } catch (error) {
    if (!alive()) return;
    bar({ title: "Range Assistant", tab: current.tab || "home" });
    main.innerHTML = `<p class="empty">${esc(error.message)}</p>`;
    markSave();
  }
}

async function renderHome(alive) {
  bar({ title: "Range Assistant", tab: "home" });
  const [data, live, plans] = await Promise.all([api("api/dashboard"), api("api/sessions/active"), feat("range_guide") ? api("api/range-plans?when=upcoming").catch(() => []) : Promise.resolve([])]);
  if (!alive()) return;
  const since = data.days_since_range == null ? "—" : `${data.days_since_range}d`;
  main.innerHTML = `
    ${rangeModeButton(live.session)}
    ${feat("range_guide") ? guideShortcut(plans) : ""}
    <section class="stats">
      <article class="stat has-icon">${HOME_TILE_ICONS.gun}<b>${num(data.firearm_count)}</b><span>Firearms</span></article>
      <article class="stat has-icon">${HOME_TILE_ICONS.bullets}<b>${num(data.rounds_this_year)}</b><span>Rounds in ${new Date().getFullYear()}</span></article>
      <article class="stat has-icon">${HOME_TILE_ICONS.ammoBox}<b>${num(data.total_rounds)}</b><span>Lifetime rounds</span></article>
      <article class="stat has-icon">${HOME_TILE_ICONS.target}<b>${esc(since)}</b><span>Since the range</span></article>
    </section>
    <p class="muted small">${data.inactive_count ? `<button class="linkish" type="button" data-action="show-inactive">${num(data.inactive_count)} sold/lost/stolen</button> · ` : ""}${num(data.range_days_this_year)} range days this year${data.ammo_lot_count ? ` · <button class="linkish" type="button" data-href="#/more/ammo">${num(data.ammo_on_hand)} rounds of ammo on hand</button>` : ""}</p>
    <h2 class="section-title">Needs attention${data.needs_attention.length ? ` <span class="count-pill">${data.needs_attention.length}</span>` : ""}</h2>
    ${data.needs_attention.length ? data.needs_attention.map(attentionRow).join("") : `<p class="empty">All caught up. Nothing needs attention.</p>`}
    ${data.attention_hidden ? `<p class="muted small">${num(data.attention_hidden)} cleared or snoozed · <button class="linkish" type="button" data-action="attn-restore">Show again</button></p>` : ""}
    <h2 class="section-title">Recent range days</h2>
    ${data.recent_range_days.length ? rangeTiles(data.recent_range_days) : `<p class="empty">No range days yet.</p>`}
  `;
  bindRecallActions();
  actions["attn-dismiss"] = async (button) => {
    const id = button.dataset.id;
    const snooze = button.dataset.kind === "snooze";
    button.disabled = true;
    try {
      await send("api/attention/firearms/" + id, "POST", { action: button.dataset.kind });
      render();
      undoToast(snooze ? "Snoozed for 30 days" : "Cleared", async () => {
        await api("api/attention/firearms/" + id, { method: "DELETE" });
        render();
      });
    } catch (error) { toast(error.message); button.disabled = false; }
  };
  actions["attn-restore"] = async () => {
    try {
      await api("api/attention", { method: "DELETE" });
      toast("Back on the list");
      render();
    } catch (error) { toast(error.message); }
  };
  actions["show-inactive"] = () => {
    saveFilters(Object.assign({ q: "", location: "all", group: false }, filters(), { status: "inactive" }));
    location.hash = "#/firearms";
  };
}

function lifetimeLabel(gun) {
  if (!gun.prior_rounds) return `${num(gun.lifetime_rounds)} lifetime`;
  const t = gun.prior_rounds_estimated ? "~" : "";
  return `${t}${num(gun.lifetime_rounds)} lifetime <span class="small muted">(incl. ${t}${num(gun.prior_rounds)}${gun.prior_rounds_estimated ? " est." : ""} before tracking)</span>`;
}
function rangeModeButton(session) {
  if (session) {
    return `<button class="range-mode-btn live" type="button" data-href="#/session"><span class="pulse"></span><span class="grow"><b>Back to the line</b><span>${num(session.total_rounds)} rounds · ${session.guns.length} gun${session.guns.length === 1 ? "" : "s"} · session running</span></span><span class="chev">›</span></button>`;
  }
  return `<button class="range-mode-btn" type="button" data-href="#/session/start"><span class="grow"><b>Range Mode</b><span>Count every bullet</span></span><span class="go">Start</span></button>`;
}
// 1.5.2: placeholder for a firearm with no photo. Side-profile silhouettes by type.
const GUN_SHAPES = {
  pistol: `<g transform="translate(8 0)"><path fill-rule="evenodd" d="M5.2 4.8h15.6c.45 0 .8.35.8.8v3.2c0 .45-.35.8-.8.8h-1v1.1h-3.5l-.1.8c-.15 1.9-1.55 3-3.4 3h-2.05l-1.95 5.1a1 1 0 0 1-.95.65H4.3a.9.9 0 0 1-.85-1.2L5.3 13.1c.15-.4.05-.8-.2-1.15l-.7-1.05H3.3a.8.8 0 0 1-.8-.8V5.6c0-.45.35-.8.8-.8zM11.4 10.7h2.6c.7 0 1.15.5 1.15 1.15v.2c0 .8-.6 1.35-1.35 1.35h-1.15c-1.05 0-1.8-.8-1.8-1.75v-.4c0-.3.25-.55.55-.55z"/><path d="M12.35 11.3c.05.9.5 1.3 1.1 1.35" fill="none" stroke="currentColor" stroke-width=".9" stroke-linecap="round"/><path d="M16.6 9.3h3.2v.55h-3.2z" fill="currentColor" opacity=".0"/></g>`,
  revolver: `<g transform="translate(8 0)"><path fill-rule="evenodd" d="M2.4 6.2h19.9c.4 0 .7.3.7.7v2.6c0 .4-.3.7-.7.7h-5.6l-.3 1.1c-.5 1.8-1.9 2.7-3.6 2.7h-.9l-2 5.3a1 1 0 0 1-.95.65H5.1a.85.85 0 0 1-.8-1.1l1.5-5.6c-.9-.3-1.5-1-1.7-2H2.4a.6.6 0 0 1-.6-.6V6.8c0-.35.25-.6.6-.6zM12.2 14h1.6c.55 0 .95.42.95.95v.1c0 .65-.5 1.1-1.1 1.1h-.55c-.8 0-1.4-.6-1.4-1.35v-.3c0-.28.22-.5.5-.5z"/><circle cx="9.6" cy="9.6" r="3.3"/><path d="M8.6 7.4h2M7.2 9.6h2M9.9 9.6h2M8.6 11.8h2" stroke="#161b22" stroke-opacity=".6" stroke-width=".8" stroke-linecap="round"/><path d="M14.4 6.2v4" stroke="#161b22" stroke-opacity=".5" stroke-width=".7"/></g>`,
  rifle: `<path d="M0.8 11.4h2.4v-1h1.6v1h12l1.6-1.2h4.6l1.2 1.2h8.2l4.2 5.4c.4.5.1 1.2-.6 1.2h-2.6l-4-3.6h-5.2l-1.2 3.2a.8.8 0 0 1-.75.5h-2a.7.7 0 0 1-.68-.9l.6-2.75h-3.2l-1.1-1.45h-4.2l-.5.75h-2.2l-3.2 3.1a1 1 0 0 1-.7.28H1.4a.8.8 0 0 1-.8-.95l.7-4.1H0.8a.5.5 0 0 1-.5-.5v-1.25c0-.28.22-.5.5-.5z"/><path d="M16.6 6.9h6.6c.55 0 1 .45 1 1v1.1c0 .55-.45 1-1 1h-6.6c-.55 0-1-.45-1-1V7.9c0-.55.45-1 1-1z"/><path d="M17.4 10h1.2v1.3h-1.2zM21.2 10h1.2v1.3h-1.2z"/><path d="M15.6 7.6h1v1.6h-1zM23.2 7.6h1v1.6h-1z" opacity=".85"/>`,
  shotgun: `<path d="M0.6 10.4h25.2l1.2-1h1.8l.6 1h5.2l4.4 5.6c.35.5 0 1.2-.65 1.2h-2.7l-4.1-3.6h-5.2l-1.5 2.3h-3.2l-.9-1.2h-4.5v-2.3H0.6a.5.5 0 0 1-.5-.5v-1.55c0-.28.22-.5.5-.5z"/><path d="M0.6 12.6h13.6" stroke="currentColor" stroke-width="1.3"/><rect x="14.6" y="12.2" width="6.6" height="2.9" rx=".8"/><path d="M16 12.4v2.5M17.3 12.4v2.5M18.6 12.4v2.5M19.9 12.4v2.5" stroke="#161b22" stroke-opacity=".65" stroke-width=".6"/><path d="M26.4 10.4v2.9" stroke="#161b22" stroke-opacity=".45" stroke-width=".6"/>`,
};
function gunShapeKind(gun) {
  const t = `${(gun && (gun.firearm_type || gun.type_hint)) || ""} ${(gun && gun.make) || ""} ${(gun && gun.model) || ""}`.toLowerCase();
  if (/revolver|\bwheel\s?gun\b/.test(t)) return "revolver";
  if (/shotgun|gauge|\bga\b/.test(t) || /shotgun/i.test((gun && gun.caliber) || "")) return "shotgun";
  if (/rifle|carbine|\bar\b|ar-?15|lever|bolt/.test(t)) return "rifle";
  return "pistol";
}
// Home tiles: a pistol, a row of cartridges, an ammo box, a target.
const HOME_TILE_ICONS = {
  gun: `<svg class="stat-icon" viewBox="0 0 40 24" fill="currentColor" aria-hidden="true">${GUN_SHAPES.pistol}</svg>`,
  bullets: `<svg class="stat-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" aria-hidden="true">${[2, 9.5, 17].map((x) => `<path d="M${x} 10.5C${x} 6.5 ${x + 1.4} 3.8 ${x + 2.5} 2.6 ${x + 3.6} 3.8 ${x + 5} 6.5 ${x + 5} 10.5z"/><rect x="${x}" y="10.5" width="5" height="10.5" rx=".7"/>`).join("")}</svg>`,
  // Military ammo can: folding handle on the lid, lid lip, side latch, stencil lines.
  ammoBox: `<svg class="stat-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M8 6.2V4.4a.9.9 0 0 1 .9-.9h6.2a.9.9 0 0 1 .9.9v1.8"/><rect x="1.6" y="6.2" width="20.8" height="4.2" rx=".9" fill="currentColor"/><rect x="2.6" y="10.4" width="18.8" height="10.4" rx="1.1"/><path d="M2.6 13.4h18.8" stroke-width="1.1"/><path d="M6 16.6h5.5M6 18.6h3.2M15.2 16.2v2.8M17.2 16.2v2.8" stroke-width="1.3"/></svg>`,
  target: `<svg class="stat-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><circle cx="12" cy="12" r="9.2"/><circle cx="12" cy="12" r="5.6"/><circle cx="12" cy="12" r="2.1" fill="currentColor" stroke="none"/></svg>`,
};
function gunPlaceholder(gun, extra = "") {
  const kind = gunShapeKind(gun || {});
  return `<div class="ph gun-ph ${extra}" aria-hidden="true"><svg viewBox="0 0 40 24" fill="currentColor">${GUN_SHAPES[kind]}</svg></div>`;
}
function gunCard(gun) {
  const name = `${gun.make} ${gun.model}`.trim() || "Firearm";
  const thumb = gun.cover_photo_id
    ? `<img class="thumb" alt="" src="${esc(u("api/photos/" + gun.cover_photo_id + "/thumb"))}">`
    : gunPlaceholder(gun);
  return `<button class="row list-button" type="button" data-href="#/firearms/${gun.id}">
    ${thumb}
    <span class="grow">
      <span class="title">${esc(name)}</span>
      <span class="small muted">${esc(gun.caliber || "Caliber not set")}${gun.firearm_type ? " · " + esc(gun.firearm_type) : ""}</span>
      <span class="small mono">${gun.serial ? esc(sv(gun.serial)) : "No serial"}</span>
      <span class="small muted">${gun.location_name ? kindIcon(gun.location_kind) + " " + esc(gun.location_name) : "Unassigned"}${trackerIcon(gun)}<span class="f-maintenance"> · ${num(gun.rounds_since_cleaning)} since cleaning</span></span>
      ${gun.status && gun.status !== "owned" ? `<span class="badge status-${esc(gun.status)}">${esc(STATUS_LABELS[gun.status] || gun.status)}</span>` : gun.cleaning_due ? `<span class="badge">Cleaning due</span>` : ""}
    </span>
  </button>`;
}
const STATUS_LABELS = { owned: "Owned", sold: "Sold", transferred: "Transferred", lost: "Lost", stolen: "Stolen" };
const BATTERY_TYPES = ["CR2032", "CR123A", "18650", "AA", "AAA", "Other"];
const ACCESSORY_KINDS = ["Optic", "Red dot", "Light", "Magazine", "Suppressor", "Sling", "Holster", "Grip", "Laser", "Other"];
const BATTERY_ICON = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="8" width="16" height="8.5" rx="2"/><path d="M21 11v3M9.4 9.8 7.6 12.2h3.2L9 14.7" /></svg>`;
const ALERT_ICON = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3.6 21 19.2H3z"/><path d="M12 9.6v4.4M12 16.6v.1"/></svg>`;
function recallActions(hit) {
  return `<span class="recall-actions">
    ${extLink(hit.url, "View notice", "btn mini")}
    <button type="button" class="ghost mini" data-action="recall-dismiss" data-id="${hit.id}">Dismiss</button>
    <button type="button" class="ghost mini" data-action="recall-notmine" data-id="${hit.id}">Not my serial</button>
  </span>`;
}
function recallAttention(item) {
  return `<div class="row attn attn-recall">
    <div class="ph thumb-sm ph-recall">${ALERT_ICON}</div>
    <span class="grow">
      <span class="title">${esc(item.title)}</span>
      ${item.subtitle ? `<span class="small muted recall-title">${esc(item.subtitle)}</span>` : ""}
      <span class="small muted">${esc(item.source_name || "")}</span>
      <span class="badges"><span class="badge bad">Possible recall</span></span>
      ${recallActions({ id: item.id, url: item.url })}
    </span>
  </div>`;
}
function bindRecallActions() {
  const act = (status, message) => async (button) => {
    try {
      await send(`api/recalls/${button.dataset.id}/${status}`, "POST", {});
      toast(message);
      render();
    } catch (error) { toast(error.message); }
  };
  actions["recall-dismiss"] = act("dismiss", "Dismissed");
  actions["recall-notmine"] = act("not-mine", "Marked as not mine");
  actions["recall-restore"] = act("restore", "Back on the list");
}
function attentionRow(item) {
  if (item.type === "recall") return recallAttention(item);
  if (item.type === "battery") {
    return `<button class="row list-button attn" type="button" data-href="#/more/accessories/${item.id}">
      <div class="ph thumb-sm ph-batt">${BATTERY_ICON}</div>
      <span class="grow">
        <span class="title">${esc(item.title)}</span>
        ${item.subtitle ? `<span class="small muted">${esc(item.subtitle)}</span>` : ""}
        <span class="badges">${item.urgent.map((text) => `<span class="badge">${esc(text)}</span>`).join("")}</span>
      </span>
    </button>`;
  }
  const href = item.type === "firearm" ? `#/firearms/${item.id}` : item.type === "license" ? `#/more/licenses/${item.id}` : `#/more/ammo/${item.id}`;
  const icon = item.type === "firearm"
    ? (item.cover_photo_id ? `<img class="thumb thumb-sm" alt="" src="${esc(u("api/photos/" + item.cover_photo_id + "/thumb"))}">` : gunPlaceholder({ firearm_type: item.firearm_type, make: item.title }, "thumb-sm"))
    : `<div class="ph thumb-sm ${item.type === "license" ? "ph-license" : "ph-ammo"}">${item.type === "license" ? "ID" : "AM"}</div>`;
  const badges = item.urgent.map((text) => `<span class="badge">${esc(text)}</span>`)
    .concat(item.missing.map((text) => `<span class="badge info">${esc(text)}</span>`)).join("");
  const row = `<button class="row list-button attn" type="button" data-href="${href}">
    ${icon}
    <span class="grow">
      <span class="title">${esc(item.title)}</span>
      ${item.subtitle ? `<span class="small muted">${esc(item.subtitle)}</span>` : ""}
      <span class="badges">${badges}</span>
    </span>
  </button>`;
  if (item.type !== "firearm") return row;
  // A small label on the right of the row says it can be swiped.
  const labeled = row.replace(/<\/button>$/, `<span class="swipe-label" aria-hidden="true">‹ Swipe</span></button>`);
  // Swipe left on a gun to clear it (until something new comes up) or snooze it for 30 days.
  return `<div class="swipe" data-swipe="${item.id}">
    <div class="swipe-actions">
      <button type="button" class="swipe-open" data-href="${href}">Open</button>
      <button type="button" class="swipe-snooze" data-action="attn-dismiss" data-kind="snooze" data-id="${item.id}">Snooze<small>30 days</small></button>
      <button type="button" class="swipe-clear" data-action="attn-dismiss" data-kind="clear" data-id="${item.id}">Clear</button>
    </div>
    <div class="swipe-front">${labeled}<span class="swipe-desk"><button type="button" class="ghost" data-action="attn-dismiss" data-kind="snooze" data-id="${item.id}" title="Hide for 30 days">Snooze</button><button type="button" class="ghost" data-action="attn-dismiss" data-kind="clear" data-id="${item.id}" title="Hide until something new comes up">Clear</button></span></div>
  </div>`;
}
const SWIPE_OPEN = 240; // width of Open + Snooze + Clear
const SWIPE_SNAP = 84; // how far to swipe before it opens (unchanged since 1.11.4)
let swipeDrag = null;
let swipeSuppressClick = false;
function closeSwipes(except) {
  document.querySelectorAll(".swipe.open").forEach((el) => {
    if (el === except) return;
    el.classList.remove("open");
    el.querySelector(".swipe-front").style.transform = "";
  });
}
document.addEventListener("pointerdown", (event) => {
  const swipe = event.target.closest(".swipe");
  if (!swipe) { closeSwipes(); return; }
  if (event.target.closest(".swipe-actions, .swipe-desk")) return;
  closeSwipes(swipe);
  swipeDrag = { swipe, x: event.clientX, y: event.clientY, start: swipe.classList.contains("open") ? -SWIPE_OPEN : 0, dx: 0, moving: false };
});
document.addEventListener("pointermove", (event) => {
  if (!swipeDrag) return;
  const dx = event.clientX - swipeDrag.x;
  const dy = event.clientY - swipeDrag.y;
  if (!swipeDrag.moving) {
    if (Math.abs(dy) > 10 && Math.abs(dy) > Math.abs(dx)) { swipeDrag = null; return; } // scrolling
    if (Math.abs(dx) < 8) return;
    swipeDrag.moving = true;
    closeSwipes(swipeDrag.swipe);
    swipeDrag.swipe.classList.add("dragging");
  }
  swipeDrag.dx = dx;
  const offset = Math.max(-SWIPE_OPEN - 24, Math.min(0, swipeDrag.start + dx));
  swipeDrag.swipe.querySelector(".swipe-front").style.transform = `translateX(${offset}px)`;
});
function endSwipe() {
  if (!swipeDrag) return;
  const { swipe, moving, start, dx } = swipeDrag;
  swipeDrag = null;
  if (!moving) return;
  swipe.classList.remove("dragging");
  swipeSuppressClick = true;
  setTimeout(() => { swipeSuppressClick = false; }, 0);
  const open = start === 0 ? dx < -SWIPE_SNAP : dx < SWIPE_SNAP;
  swipe.classList.toggle("open", open);
  swipe.querySelector(".swipe-front").style.transform = open ? `translateX(${-SWIPE_OPEN}px)` : "";
}
document.addEventListener("pointerup", endSwipe);
document.addEventListener("pointercancel", endSwipe);
// A drag ends with a click on the row underneath; don't let it open the gun.
// A tap on an open row closes it instead of opening the gun.
document.addEventListener("click", (event) => {
  const swipe = event.target.closest(".swipe");
  if (!swipe || event.target.closest(".swipe-actions, .swipe-desk")) return;
  if (swipeSuppressClick || swipe.classList.contains("open")) {
    event.stopPropagation();
    event.preventDefault();
    if (!swipeSuppressClick) closeSwipes();
  }
}, true);
function undoToast(message, onUndo) {
  const el = document.getElementById("toast");
  el.innerHTML = `<span>${esc(message)}</span> <button type="button" class="toast-undo">Undo</button>`;
  el.hidden = false;
  el.querySelector(".toast-undo").onclick = async () => {
    el.hidden = true;
    try { await onUndo(); } catch (error) { toast(error.message); }
  };
  clearTimeout(toast._t);
  toast._t = setTimeout(() => { el.hidden = true; }, 5000);
}
function ammoRow(line) {
  return `<button class="row list-button" type="button" data-href="#/more/ammo/${line.id}">
    <div class="ph thumb-sm ph-ammo">${esc((line.caliber || "AM").slice(0, 4))}</div>
    <span class="grow">
      <span class="title">${esc(line.label)}</span>
      <span class="small muted">${line.location_name ? esc(line.location_name) + " · " : ""}${line.cost_per_round != null ? money(line.cost_per_round) + "/rd" : "No cost set"}</span>
      ${line.count_may_be_off ? `<span class="small muted">Count may be off</span>` : line.low_stock ? `<span class="badge">Low stock</span>` : ""}
    </span>
    <span class="qty ${line.low_stock ? "warn-text" : ""}">${num(line.on_hand)}<small>rds</small></span>
  </button>`;
}
// Range days as photo tiles, 3 to a row: a photo from the day with the stats on it.
function tileDate(iso) {
  const [y, m, d] = String(iso || "").slice(0, 10).split("-").map(Number);
  if (!y || !m || !d) return "";
  const opts = y === new Date().getFullYear() ? { month: "short", day: "numeric" } : { month: "short", day: "numeric", year: "2-digit" };
  return new Date(y, m - 1, d).toLocaleDateString(undefined, opts);
}
function rangeTile(day) {
  const photo = day.thumb_photo_id
    ? `<img alt="" loading="lazy" src="${esc(u("api/photos/" + day.thumb_photo_id + "/thumb"))}">`
    : `<span class="day-tile-ph" aria-hidden="true">${HOME_TILE_ICONS.target.replace('class="stat-icon"', 'class="day-tile-icon"')}</span>`;
  const guns = `${num(day.gun_count)} gun${day.gun_count === 1 ? "" : "s"}`;
  return `<button class="day-tile${day.thumb_photo_id ? "" : " no-photo"}" type="button" data-href="#/range/${day.id}" aria-label="${esc(whenLabel(day))}, ${num(day.total_rounds)} rounds, ${esc(guns)}${day.location ? ", " + esc(day.location) : ""}">
    ${photo}
    <span class="day-tile-date">${esc(tileDate(day.shot_date))}</span>
    <span class="day-tile-stats"><b>${num(day.total_rounds)}</b><small>rounds · ${esc(guns)}</small>${day.location ? `<small class="day-tile-place">${esc(day.location)}</small>` : ""}</span>
  </button>`;
}
function rangeTiles(days) {
  return `<div class="day-grid">${days.map(rangeTile).join("")}</div>`;
}
function licenseRow(item) {
  const when = item.expired ? "Expired" : `${item.days_until_expiration} days left`;
  return `<button class="row list-button" type="button" data-href="#/more/licenses/${item.id}">
    <span class="grow">
      <span class="title">${esc(item.doc_type)} ${esc(item.issuing_state)}</span>
      <span class="small warn-text">${esc(when)}${item.holder_name ? " · " + esc(item.holder_name) : ""}</span>
    </span>
  </button>`;
}

async function renderFirearms(alive) {
  bar({ title: "Firearms", tab: "firearms", action: `<button class="text-btn" type="button" data-href="#/firearms/new">Add</button>` });
  const state = Object.assign({ q: "", location: "all", group: false, status: "owned" }, filters());
  const [guns, locations] = await Promise.all([api("api/firearms?status=" + encodeURIComponent(state.status)), api("api/locations")]);
  if (!alive()) return;
  pageData.guns = guns;
  pageData.locations = locations;
  pageData.filter = state;
  const chips = [`<button type="button" class="chip${state.location === "all" ? " active" : ""}" data-action="filter-loc" data-value="all">All</button>`]
    .concat(LOCATION_KINDS.filter(([key]) => locations.filter((loc) => loc.kind === key).length > 1).map(([key, label, icon]) => `<button type="button" class="chip${state.location === "kind:" + key ? " active" : ""}" data-action="filter-loc" data-value="kind:${key}">${icon} All ${esc(KIND_PLURAL[key] || label.toLowerCase())}</button>`))
    .concat(locations.map((loc) => `<button type="button" class="chip${String(state.location) === String(loc.id) ? " active" : ""}" data-action="filter-loc" data-value="${loc.id}">${kindIcon(loc.kind)} ${esc(loc.name)}${trackerIcon(loc)}</button>`))
    .concat(`<button type="button" class="chip${state.location === "none" ? " active" : ""}" data-action="filter-loc" data-value="none">Unassigned</button>`);
  main.innerHTML = `
    <input class="search" id="gun-search" placeholder="Search make, model, serial, notes" value="${esc(state.q)}" aria-label="Search firearms">
    ${locations.length ? `<div class="chips">${chips.join("")}</div>` : ""}
    <div class="chips status-chips">${[["owned", "Owned"], ["inactive", "Sold, lost, stolen"], ["all", "All"]].map(([value, label]) => `<button type="button" class="chip${state.status === value ? " active" : ""}" data-action="filter-status" data-value="${value}">${label}</button>`).join("")}</div>
    <button type="button" class="chip" data-action="toggle-group">${state.group ? "Grouped by location" : "Group by location"}</button>
    <div id="gun-list"></div>
  `;
  const search = document.getElementById("gun-search");
  search.addEventListener("input", () => {
    pageData.filter.q = search.value;
    saveFilters(pageData.filter);
    paintGuns();
  });
  actions["filter-loc"] = (button) => {
    pageData.filter.location = button.dataset.value;
    saveFilters(pageData.filter);
    render();
  };
  actions["filter-status"] = (button) => {
    pageData.filter.status = button.dataset.value;
    saveFilters(pageData.filter);
    render();
  };
  actions["toggle-group"] = () => {
    pageData.filter.group = !pageData.filter.group;
    saveFilters(pageData.filter);
    render();
  };
  paintGuns();
  loanerSection().then((html) => {
    const host = document.getElementById("gun-list");
    if (html && host && alive() && !document.getElementById("loaner-section-host")) host.insertAdjacentHTML("afterend", `<div id="loaner-section-host">${html}</div>`);
  });
}
function paintGuns() {
  const state = pageData.filter;
  const query = state.q.trim().toLowerCase();
  let guns = pageData.guns.filter((gun) => {
    if (state.location === "none" && gun.location_id) return false;
    if (String(state.location).startsWith("kind:")) {
      if (gun.location_kind !== state.location.slice(5)) return false;
    } else if (state.location !== "all" && state.location !== "none" && String(gun.location_id) !== String(state.location)) return false;
    if (!query) return true;
    const hay = [gun.make, gun.model, gun.caliber, gun.serial, gun.firearm_type, gun.location_name, gun.notes_text].join(" ").toLowerCase();
    return hay.includes(query);
  });
  const host = document.getElementById("gun-list");
  if (!host) return;
  if (!guns.length) {
    const none = state.status === "inactive" ? "Nothing sold, transferred, lost, or stolen." : "No firearms yet. Add the first one, including its serial number.";
    host.innerHTML = `<p class="empty">${pageData.guns.length ? "No firearms match." : none}</p>`;
    return;
  }
  if (!state.group) {
    host.innerHTML = guns.map(gunCard).join("");
    return;
  }
  const groups = new Map();
  guns.forEach((gun) => {
    const name = gun.location_name ? `${kindIcon(gun.location_kind)} ${esc(gun.location_name)}` : "Unassigned";
    if (!groups.has(name)) groups.set(name, []);
    groups.get(name).push(gun);
  });
  host.innerHTML = Array.from(groups.entries()).map(([name, items]) => `
    <h2 class="section-title kind-title">${name}</h2>
    ${items.map(gunCard).join("")}
  `).join("");
}

async function renderFirearm(id, alive) {
  const gun = await api("api/firearms/" + id);
  if (!alive()) return;
  pageData.gun = gun;
  const name = `${gun.make} ${gun.model}`.trim() || "Firearm";
  bar({
    title: name,
    tab: "firearms",
    back: "#/firearms",
    action: `<button class="text-btn" type="button" data-href="#/firearms/${id}/edit">Edit</button>`,
  });
  const gallery = gun.photos.gallery;
  const slides = gallery.length
    ? `<div class="carousel" id="carousel">${gallery.map((photo) => `<button class="slide" type="button" data-action="zoom" data-url="${esc(u(photo.url))}"><img alt="${esc(photo.caption || "Firearm photo")}" src="${esc(u(photo.thumb_url))}"></button>`).join("")}</div><div class="dots" id="dots">${gallery.map((_, index) => `<span class="dot${index === 0 ? " on" : ""}"></span>`).join("")}</div>`
    : `<button class="empty-photo gun-empty" type="button" data-action="add-kind" data-kind="gallery">${gunPlaceholder(gun, "gun-ph-hero")}<span>Add a photo</span></button>`;
  const due = gun.cleaning_due ? `<span class="badge">Cleaning due${gun.cleaning_due_reason ? ` · ${esc(gun.cleaning_due_reason)}` : ""}</span>` : "";
  const every = [gun.cleaning_interval ? `${num(gun.cleaning_interval)} rounds` : "", gun.cleaning_interval_days ? `${num(gun.cleaning_interval_days)} days` : ""].filter(Boolean).join(" or ");
  const sinceDays = gun.days_since_cleaning != null ? `${num(gun.days_since_cleaning)} day${gun.days_since_cleaning === 1 ? "" : "s"} since ${gun.last_cleaned ? "cleaning" : "first logged fire"}` : "";
  // The interval is always shown on the page, not only in Edit.
  const interval = every
    ? `<p class="cleaning-interval"><span class="eyebrow">Cleaning interval</span><b>Every ${esc(every)}</b>${sinceDays ? `<span class="small muted">${esc(sinceDays)}</span>` : ""}</p>`
    : `<p class="cleaning-interval"><span class="eyebrow">Cleaning interval</span><span class="muted">Not set</span> <button class="linkish" type="button" data-href="#/firearms/${gun.id}/edit">Set one</button>${sinceDays ? `<span class="small muted">${esc(sinceDays)}</span>` : ""}</p>`;
  const serialPhoto = gun.photos.serial
    ? `<button class="slot" type="button" data-action="zoom" data-url="${esc(u(gun.photos.serial.url))}"><img class="serial-shot" alt="Serial photo" src="${esc(u(gun.photos.serial.thumb_url))}"></button>`
    : `<button class="slot" type="button" data-action="add-kind" data-kind="serial">Add a close-up of the stamped serial</button>`;
  const parts = gun.serials.map((item) => `
    <div class="card">
      <p class="eyebrow">${esc(item.label)}</p>
      <p class="serial-value" style="font-size:22px">${esc(sv(item.serial))}</p>
      ${item.photo ? `<button class="slot" type="button" data-action="zoom" data-url="${esc(u(item.photo.url))}"><img class="serial-shot" alt="" src="${esc(u(item.photo.thumb_url))}"></button>` : `<button class="ghost" type="button" data-action="part-photo" data-id="${item.id}">Add serial photo</button>`}
      <button class="danger" type="button" data-action="delete-part" data-id="${item.id}">Remove this serial</button>
    </div>
  `).join("");
  const docs = []
    .concat(gun.photos.receipts.map((photo) => fileRow(photo, "Receipt")))
    .concat(gun.photos.documents.map((photo) => fileRow(photo, "Document")));
  const detail = gun.status_detail || {};
  const statusBanner = gun.status && gun.status !== "owned"
    ? `<div class="banner status-banner status-${esc(gun.status)}"><b>${esc(STATUS_LABELS[gun.status])}${detail.changed_on ? " " + esc(prettyDate(detail.changed_on)) : ""}</b>${detail.counterparty ? `<span>${esc(detail.counterparty)}</span>` : ""}${detail.price != null ? `<span>${money(detail.price)}</span>` : ""}<span class="small">Hidden from the default list and not counted in collection value.</span></div>`
    : "";
  const accessoryRows = gun.accessories.map(accessoryRow).join("");
  const batteryDue = gun.accessories.filter((item) => item.battery && item.battery.due);
  const batteryBanner = batteryDue.map((item) => `<button type="button" class="banner battery-banner" data-href="#/more/accessories/${item.id}"><b>${esc(item.make || item.label)} battery due</b><span class="small">${esc(item.label)} · ${esc(item.battery.type)} · ${esc(item.battery.text)}</span></button>`).join("");
  main.innerHTML = `
    ${statusBanner}
    ${batteryBanner}
    ${slides}
    <section class="card">
      <p class="eyebrow">Rounds since cleaning</p>
      <p class="rounds-value ${gun.cleaning_due ? "warn-text" : ""}">${num(gun.rounds_since_cleaning)}${gun.cleaning_interval ? `<span class="rounds-of"> / ${num(gun.cleaning_interval)}</span>` : ""}</p>
      <div class="f-maintenance">${meter(gun.rounds_since_cleaning, gun.cleaning_interval)}</div>
      <p class="lifetime-line">${lifetimeLabel(gun)}</p>
      <div class="pair tight">
        <button type="button" class="ghost" data-action="adjust-count">Adjust count</button>
        <button type="button" class="ghost" data-action="edit-prior">Before tracking</button>
      </div>
      ${interval}
      ${due}
      ${gun.cleaning_due && gun.guides && gun.guides.length ? `<p class="small guide-nudge">Cleaning guide: ${extLink(gun.guides[0].url, esc(gun.guides[0].title || linkHost(gun.guides[0].url)), "")}</p>` : ""}
      <p class="small muted">Last cleaned ${esc(prettyDate(gun.last_cleaned))}${gun.last_cleaned_time ? " " + esc(gun.last_cleaned_time) : ""} · Last fired ${esc(prettyDate(gun.last_fired))}${gun.last_fired_time ? " " + esc(gun.last_fired_time) : ""}</p>
      <p class="small muted">Rounds after the latest cleaning count, including later the same day.</p>
    </section>
    ${gun.serial ? "" : `<div class="banner">No serial number recorded. Add one before you need it for a report.</div>`}
    <section class="serial-card">
      <p class="serial-label">Serial number</p>
      <p class="serial-value" id="primary-serial">${gun.serial ? esc(sv(gun.serial)) : "Not recorded"}</p>
      ${gun.serial && privacyOn ? `<button class="ghost" type="button" data-action="reveal-serial">Show for 10 seconds</button>` : ""}
      ${gun.serial ? `<button class="ghost" type="button" data-action="copy-serial">Copy serial</button>` : ""}
      <p class="eyebrow">Serial photo</p>
      ${serialPhoto}
    </section>
    <h2 class="section-title">Other serialized parts</h2>
    ${parts || `<p class="muted">Frame, slide, barrel, or any other stamped part.</p>`}
    <button class="ghost" type="button" data-action="add-part">Add a serial</button>
    ${magSection(gun)}
    <h2 class="section-title">Location</h2>
    <button class="row list-button" type="button" data-href="#/firearms/${id}/edit">
      <span class="grow"><span class="title">${gun.location_name ? kindIcon(gun.location_kind) + " " : ""}${esc(gun.location_name || "Unassigned")}</span><span class="small muted">Change location</span></span>
    </button>
    ${findMyButton(gun)}
    <h2 class="section-title">Details</h2>
    <section class="card kv">
      <span>Type</span><b>${esc(gun.firearm_type || "—")}</b>
      <span>Caliber</span><b>${esc(gun.caliber || "—")}</b>
      <span>Purchased</span><b>${esc(prettyDate(gun.purchase_date))}</b>
      <span>Price</span><b>${money(gun.purchase_price)}</b>
      <span>From</span><b>${esc(gun.purchased_from || "—")}</b>
      <span>Value</span><b>${money(gun.current_value)}</b>
      ${gun.accessory_value ? `<span>Accessories</span><b>${money(gun.accessory_value)}</b><span>Total</span><b class="accent-text">${money(gun.total_value)}</b>` : ""}
    </section>
    <h2 class="section-title">Notes</h2>
    <div id="gun-notes">${gunNotesView(gun)}</div>
    <div id="gun-drills" class="f-shot_timer"></div>
    <h2 class="section-title">Notes log${gun.note_log.length ? ` <span class="count-pill">${gun.note_log.length}</span>` : ""}</h2>
    ${gun.note_log.length ? gun.note_log.map(noteEntry).join("") : `<p class="muted">Dated notes: parts swapped, zero changes, odd behavior, who knows what.</p>`}
    <button class="ghost" type="button" data-action="add-note">Add note</button>
    <h2 class="section-title">Accessories${gun.accessories.length ? ` <span class="count-pill">${gun.accessories.length}</span>` : ""}</h2>
    ${accessoryRows || `<p class="muted">Optics, lights, magazines. Their value adds to this firearm and the collection.</p>`}
    <div class="pair">
      <button class="ghost" type="button" data-href="#/more/accessories/new?firearm=${id}">Add accessory</button>
      <button class="ghost" type="button" data-action="attach-accessory">Attach existing</button>
    </div>
    <h2 class="section-title">Receipts and documents</h2>
    ${docs.join("") || `<p class="muted">No receipts yet.</p>`}
    <button class="ghost" type="button" data-action="add-kind" data-kind="receipt">Add receipt or document</button>
    <h2 class="section-title">Cleaning</h2>
    ${gun.cleanings.length ? gun.cleanings.map((item) => `<button type="button" class="row list-button" data-action="edit-cleaning" data-id="${item.id}"><span class="grow"><span class="title">${esc(prettyDate(item.cleaned_at))}${item.cleaned_time ? " " + esc(item.cleaned_time) : ""}</span>${item.notes ? `<span class="small muted">${esc(item.notes)}</span>` : ""}</span><span class="chev">›</span></button>`).join("") : `<p class="muted">No cleanings logged.</p>`}
    <button class="ghost" type="button" data-action="clean-this">Log cleaning</button>
    ${guideSection(gun)}
    <div class="f-maintenance">
    <h2 class="section-title">Parts</h2>
    ${gun.parts.length ? gun.parts.map(partRow).join("") : `<p class="muted">Track springs, extractors, and other wear parts. Counts use lifetime rounds, including rounds before tracking.</p>`}
    <button class="ghost" type="button" data-action="add-maint-part">Add part</button>
    </div>
    <h2 class="section-title">Round count adjustments</h2>
    ${gun.round_adjustments.length ? gun.round_adjustments.map((item) => `<button type="button" class="row list-button" data-action="edit-adjust" data-id="${item.id}"><span class="grow"><span class="title"><span class="tnum">${item.rounds > 0 ? "+" : "−"}${num(Math.abs(item.rounds))}</span> rounds</span><span class="small muted">${esc(prettyDate(item.happened_on))}${item.reason ? " · " + esc(item.reason) : ""}</span></span><span class="chev">›</span></button>`).join("") : `<p class="muted">Missed a range day? Use Adjust count. Each change is kept here.</p>`}
    <h2 class="section-title">Location history</h2>
    ${gun.location_history.length ? gun.location_history.map((item) => `<p class="small">${esc(prettyDate(item.moved_at))}: ${esc(item.from_name || "Unassigned")} → ${esc(item.to_name || "Unassigned")}${item.notes ? " · " + esc(item.notes) : ""}</p>`).join("") : `<p class="muted">No moves recorded.</p>`}
    <h2 class="section-title">Ownership</h2>
    <section class="card">
      <p class="eyebrow">Status</p>
      <p class="title">${esc(STATUS_LABELS[gun.status || "owned"])}</p>
      ${gun.status_history.length ? gun.status_history.map((item) => `<p class="small">${esc(prettyDate(item.changed_on))}: ${esc(STATUS_LABELS[item.status] || item.status)}${item.counterparty ? " · " + esc(item.counterparty) : ""}${item.price != null ? " · " + money(item.price) : ""}${item.notes ? " · " + esc(item.notes) : ""}</p>`).join("") : `<p class="small muted">No status changes recorded.</p>`}
      <button class="ghost" type="button" data-action="change-status">Change status</button>
    </section>
    <button class="ghost" type="button" data-action="theft-report">Theft / loss report (PDF)</button>
    <p class="small muted">Serials, photos, description, purchase proof, and accessories, ready for police or your insurer.</p>
    <button class="danger" type="button" data-action="delete-gun">Delete firearm</button>
  `;
  gunBestsSection(gun.id);
  const carousel = document.getElementById("carousel");
  if (carousel) {
    carousel.addEventListener("scroll", () => {
      const index = Math.round(carousel.scrollLeft / Math.max(carousel.clientWidth, 1));
      document.querySelectorAll("#dots .dot").forEach((dot, dotIndex) => dot.classList.toggle("on", dotIndex === index));
    });
  }
  actions["reveal-serial"] = (button) => {
    const el = document.getElementById("primary-serial");
    if (!el) return;
    el.textContent = gun.serial;
    button.disabled = true;
    setTimeout(() => { if (el.isConnected) { el.textContent = sv(gun.serial); button.disabled = false; } }, 10000);
  };
  actions["copy-serial"] = async () => {
    try {
      await navigator.clipboard.writeText(gun.serial);
      toast("Serial copied");
    } catch (err) {
      // No clipboard (common in the Home Assistant app): show it, unless privacy mode hides serials.
      toast(privacyOn ? "Couldn't copy. Use \u201cShow for 10 seconds\u201d to read the serial." : gun.serial);
    }
  };
  actions["add-kind"] = (button) => openPhotoSheet({ gun: gun.id, kind: button.dataset.kind });
  actions["clean-this"] = () => openCleaningSheet(gun.id);
  actions["add-part"] = () => openSerialSheet(gun.id);
  actions["part-photo"] = (button) => uploadPartPhoto(button.dataset.id);
  actions["delete-part"] = async (button) => {
    if (!confirm("Remove this serial entry and its photo?")) return;
    await api("api/serials/" + button.dataset.id, { method: "DELETE" });
    toast("Removed");
    render();
  };
  bindMagActions(gun);
  bindMaintenanceActions(gun);
  bindGuideActions(gun);
  bindNoteActions(gun);
  const adjustSheet = (item) => {
    openSheet(`
      <h2>${item ? "Edit adjustment" : "Adjust count"}</h2>
      <p class="muted">Lifetime now: ${lifetimeLabel(gun)}</p>
      ${item ? "" : `<div class="seg-row"><button type="button" class="seg active" data-action="adj-mode" data-mode="add">Add rounds</button><button type="button" class="seg" data-action="adj-mode" data-mode="set">Set total to…</button></div>`}
      <form id="adjust-form">
        <input type="hidden" name="mode" value="add">
        <label id="adj-amount-label">Rounds <span class="muted">(negative to remove)</span> <input name="amount" inputmode="numeric" required value="${item ? item.rounds : ""}" placeholder="100"></label>
        <label>Date <input type="date" name="happened_on" value="${esc(item ? item.happened_on : todayISO())}"></label>
        <label>Note <input name="reason" maxlength="500" value="${esc(item ? item.reason : "")}" placeholder="Missed range day"></label>
        <p class="form-error" hidden></p>
        <button class="primary" type="submit">Save</button>
        ${item ? `<button class="danger" type="button" data-action="delete-adjust" data-id="${item.id}">Delete adjustment</button>` : ""}
      </form>
    `);
    stashSubmit();
    actions["adj-mode"] = (button) => {
      const form = document.getElementById("adjust-form");
      form.mode.value = button.dataset.mode;
      document.querySelectorAll("[data-action=adj-mode]").forEach((chip) => chip.classList.toggle("active", chip === button));
      document.getElementById("adj-amount-label").firstChild.textContent = button.dataset.mode === "set" ? "New lifetime total " : "Rounds ";
      form.amount.placeholder = button.dataset.mode === "set" ? String(gun.lifetime_rounds) : "100";
    };
    const previous = actions.submit;
    actions.submit = async (form) => {
      if (form.id !== "adjust-form") return previous && previous(form);
      const payload = { happened_on: form.happened_on.value, reason: form.reason.value };
      if (item) payload.rounds = form.amount.value;
      else if (form.mode.value === "set") payload.set_total = form.amount.value;
      else payload.rounds = form.amount.value;
      try {
        await send(item ? `api/round-adjustments/${item.id}` : `api/firearms/${gun.id}/round-adjustments`, item ? "PATCH" : "POST", payload);
        closeSheet();
        toast("Count updated");
        render();
      } catch (error) { fail(form, error); }
    };
  };
  actions["adjust-count"] = () => adjustSheet(null);
  actions["edit-adjust"] = (button) => adjustSheet(gun.round_adjustments.find((item) => String(item.id) === button.dataset.id));
  actions["delete-adjust"] = async (button) => {
    if (!confirm("Delete this adjustment?")) return;
    try {
      await api(`api/round-adjustments/${button.dataset.id}`, { method: "DELETE" });
      closeSheet();
      toast("Deleted");
      render();
    } catch (error) { toast(error.message); }
  };
  actions["edit-prior"] = () => {
    openSheet(`
      <h2>Lifetime rounds</h2>
      <p class="muted">${num(gun.logged_rounds)} logged in Range Assistant. Add what was fired before you started tracking.</p>
      <form id="prior-form">
        <label>Rounds fired before tracking <input name="prior_rounds" inputmode="numeric" value="${gun.prior_rounds || ""}" placeholder="2000"></label>
        <div class="chips">${[500, 1000, 2000, 5000].map((n) => `<button type="button" class="chip" data-action="fill" data-field="prior_rounds" data-value="${n}">${num(n)}</button>`).join("")}</div>
        <label>As of <input type="date" name="prior_rounds_as_of" value="${esc(gun.prior_rounds_as_of || todayISO())}"></label>
        <label class="small"><input type="checkbox" name="exact" style="width:auto"${gun.prior_rounds && !gun.prior_rounds_estimated ? " checked" : ""}> This is an exact count, not an estimate</label>
        <p class="form-error" hidden></p>
        <button class="primary" type="submit">Save</button>
      </form>
    `);
    stashSubmit();
    const previous = actions.submit;
    actions.submit = async (form) => {
      if (form.id !== "prior-form") return previous && previous(form);
      try {
        await send(`api/firearms/${gun.id}`, "PATCH", { prior_rounds: form.prior_rounds.value || 0, prior_rounds_as_of: form.prior_rounds_as_of.value || null, prior_rounds_estimated: !form.exact.checked });
        closeSheet();
        toast("Saved");
        render();
      } catch (error) { fail(form, error); }
    };
  };
  actions["change-status"] = () => {
    openSheet(`
      <h2>Change status</h2>
      <form id="status-form">
        <div class="chips">${Object.entries(STATUS_LABELS).map(([value, label]) => `<button type="button" class="chip${value === (gun.status || "owned") ? " active" : ""}" data-action="pick-status" data-value="${value}">${label}</button>`).join("")}</div>
        <input type="hidden" name="status" value="${esc(gun.status || "owned")}">
        <label>Date <input type="date" name="changed_on" value="${todayISO()}"></label>
        <label><span id="party-label">Buyer, recipient, or report details</span> <input name="counterparty" maxlength="200" placeholder="Name, FFL, or police report #"></label>
        <label>Price <input name="price" inputmode="decimal" placeholder="Sale price, if any"></label>
        <label>Notes <textarea name="notes"></textarea></label>
        <p class="form-error" hidden></p>
        <button class="primary" type="submit">Save status</button>
      </form>
    `);
    stashSubmit();
    actions["pick-status"] = (button) => {
      const form = document.getElementById("status-form");
      form.status.value = button.dataset.value;
      form.querySelectorAll("[data-action=pick-status]").forEach((chip) => chip.classList.toggle("active", chip === button));
    };
    actions.submit = async (form) => {
      try {
        await send(`api/firearms/${gun.id}/status`, "POST", {
          status: form.status.value,
          changed_on: form.changed_on.value,
          counterparty: form.counterparty.value,
          price: form.price.value === "" ? null : form.price.value,
          notes: form.notes.value,
        });
        closeSheet();
        toast("Status saved");
        render();
      } catch (error) { fail(form, error); }
    };
  };
  actions["theft-report"] = async () => {
    try {
      await download(`api/firearms/${gun.id}/theft-report.pdf`, `theft-report-${(gun.make + "-" + gun.model).replace(/[^A-Za-z0-9-]+/g, "-")}.pdf`);
      toast("Report downloaded");
    } catch (error) { toast(error.message); }
  };
  actions["attach-accessory"] = async () => {
    const all = await api("api/accessories");
    const choices = all.filter((item) => item.firearm_id !== gun.id);
    if (!choices.length) return toast("No other accessories. Add one first.");
    openSheet(`<h2>Attach to ${esc(name)}</h2>${choices.map((item) => `<button class="sheet-action" type="button" data-action="attach-pick" data-id="${item.id}">${esc(item.kind)} · ${esc(item.label)}<br><span class="small muted">${esc(item.firearm_label || "Not attached")}</span></button>`).join("")}`);
    actions["attach-pick"] = async (button) => {
      try {
        await send("api/accessories/" + button.dataset.id, "PATCH", { firearm_id: gun.id });
        closeSheet();
        toast("Attached");
        render();
      } catch (error) { toast(error.message); }
    };
  };
  actions["delete-gun"] = async () => {
    if (!confirm("Delete this firearm, its photos, and its serials? If you sold or transferred it, change its status instead to keep the record.")) return;
    try {
      await api("api/firearms/" + gun.id, { method: "DELETE" });
    } catch (error) {
      if (error.status === 409) alert(error.message); else toast(error.message);
      return;
    }
    toast("Deleted");
    location.hash = "#/firearms";
  };
}
function meter(since, interval) {
  if (!interval) return "";
  const pct = Math.min(100, Math.round((since / interval) * 100));
  return `<div class="meter ${since >= interval ? "over" : ""}"><span style="width:${pct}%"></span></div>`;
}
function fileRow(photo, label) {
  const preview = photo.content_type === "application/pdf"
    ? `<span class="ph">PDF</span>`
    : `<img class="thumb" alt="" src="${esc(u(photo.thumb_url))}">`;
  return `<a class="row" href="${esc(u(photo.url))}">${preview}<span class="grow"><span class="title">${esc(label)}</span><span class="small muted">${esc(photo.original_name || photo.caption || "File")}</span></span></a>`;
}
function openSerialSheet(firearmId) {
  const labels = ["Frame", "Receiver", "Slide", "Barrel", "Cylinder", "Bolt", "Upper", "Lower"];
  openSheet(`
    <h2>Add a serial</h2>
    <form id="serial-form">
      <label>Part <input name="label" required maxlength="80" placeholder="Slide"></label>
      <div class="chips">${labels.map((label) => `<button type="button" class="chip" data-action="fill" data-field="label" data-value="${esc(label)}">${esc(label)}</button>`).join("")}</div>
      <label>Serial number <input class="serial-input" name="serial" required maxlength="120" autocomplete="off"></label>
      ${photoButtons("part")}
      <p class="muted small" id="part-file">Optional close-up of this part's stamp.</p>
      <p class="form-error" hidden></p>
      <button class="primary" type="submit">Save serial</button>
    </form>
  `);
  let chosen = null;
  bindFileInputs("part", (file) => {
    chosen = file;
    document.getElementById("part-file").textContent = file.name;
  });
  stashSubmit();
  actions.submit = async (form) => {
    const button = form.querySelector("[type=submit]");
    button.disabled = true;
    try {
      const created = await send(`api/firearms/${firearmId}/serials`, "POST", {
        label: form.elements.label.value,
        serial: form.elements.serial.value,
      });
      if (chosen) await upload(`api/serials/${created.id}/photo`, chosen, { caption: "" });
      flushDraft = null;
      closeSheet();
      toast("Serial saved");
      render();
    } catch (error) {
      fail(form, error);
      button.disabled = false;
    }
  };
}
function uploadPartPhoto(serialId) {
  openSheet(`<h2>Serial photo</h2>${photoButtons("one")}<p class="form-error" hidden></p>`);
  bindFileInputs("one", async (file) => {
    try {
      await upload(`api/serials/${serialId}/photo`, file, { caption: "" });
      closeSheet();
      toast("Photo saved");
      render();
    } catch (error) {
      toast(error.message);
    }
  });
}

async function renderFirearmForm(id, alive) {
  const [locations, makes, calibers, types, existing] = await Promise.all([
    api("api/locations"),
    suggest("make"),
    suggest("caliber"),
    suggest("type"),
    id ? api("api/firearms/" + id) : Promise.resolve(null),
  ]);
  if (!alive()) return;
  const key = id ? "firearm:" + id : "firearm:new";
  const draft = Drafts.load(key);
  const useDraft = draft && (!existing || draft.savedAt >= Date.parse(existing.updated_at || 0));
  pageData.originalLocation = existing ? String(existing.location_id || "") : "";
  pageData.draftKey = key;
  pageData.lists = { makes, calibers, types };
  bar({ title: id ? "Edit firearm" : "Add firearm", tab: "firearms", back: id ? `#/firearms/${id}` : "#/firearms" });
  const source = existing || {};
  main.innerHTML = `
    <form id="editor">
      <div class="banner" id="draft-banner" hidden>Draft restored <button type="button" data-action="discard-draft">Discard</button></div>
      <label>Make <input name="make" maxlength="80" value="${esc(source.make || "")}"></label>
      <div class="chips" id="make-chips"></div>
      <label>Model <input name="model" maxlength="80" value="${esc(source.model || "")}"></label>
      <label class="eyebrow">Serial number
        <input class="serial-input" name="serial" maxlength="120" autocomplete="off" value="${esc(source.serial || "")}" placeholder="Stamped serial">
      </label>
      <label>Caliber <input name="caliber" maxlength="80" value="${esc(source.caliber || "")}"></label>
      <div class="chips" id="caliber-chips"></div>
      <label>Type <input name="firearm_type" maxlength="40" value="${esc(source.firearm_type || "")}"></label>
      <div class="chips" id="type-chips"></div>
      <label>Storage location
        <select name="location_id">
          <option value="">Unassigned</option>
          ${locations.map((loc) => `<option value="${loc.id}"${String(source.location_id) === String(loc.id) ? " selected" : ""}>${esc(loc.name)}</option>`).join("")}
        </select>
      </label>
      <p class="small"><button class="linkish" type="button" data-href="#/more/locations">Manage locations</button></p>
      <div id="move-extra" hidden>
        <label>Date moved <input type="date" name="moved_at" value="${todayISO()}"></label>
        <label>Move note <input name="location_note" maxlength="500"></label>
      </div>
      ${trackerFields(source)}
      <label>Purchase date <input type="date" name="purchase_date" value="${esc(source.purchase_date || "")}"></label>
      <label>Purchase price <input name="purchase_price" inputmode="decimal" value="${source.purchase_price ?? ""}"></label>
      <label>Purchased from <input name="purchased_from" maxlength="160" value="${esc(source.purchased_from || "")}"></label>
      <label>Current value <input name="current_value" inputmode="decimal" value="${source.current_value ?? ""}"></label>
      <div class="pair">
        <label>Clean every (rounds)
          <input name="cleaning_interval" inputmode="numeric" placeholder="500" value="${source.cleaning_interval ?? ""}">
        </label>
        <label>or every (days)
          <input name="cleaning_interval_days" inputmode="numeric" placeholder="90" value="${source.cleaning_interval_days ?? ""}">
        </label>
      </div>
      <p class="eyebrow">Before tracking</p>
      <div class="pair">
        <label>Rounds fired before tracking (estimate) <input name="prior_rounds" inputmode="numeric" placeholder="0" value="${source.prior_rounds || ""}"></label>
        <label>As of <input type="date" name="prior_rounds_as_of" value="${esc(source.prior_rounds_as_of || "")}"></label>
      </div>
      <label>Rounds since last cleaning (estimate) <span class="muted">(optional, used until you log a cleaning)</span>
        <input name="prior_since_cleaning" inputmode="numeric" placeholder="Leave blank if unsure" value="${source.prior_since_cleaning ?? ""}">
      </label>
      <label>Notes <textarea name="notes">${esc(source.notes || "")}</textarea></label>
      <div class="savebar">
        <p class="form-error" hidden></p>
        <button class="primary" type="submit">Save firearm</button>
      </div>
    </form>
  `;
  const form = document.getElementById("editor");
  if (useDraft) {
    writeForm(form, draft.values);
    document.getElementById("draft-banner").hidden = false;
  }
  const paintChips = () => {
    document.getElementById("make-chips").innerHTML = chipButtons("make", makes, form.make.value);
    document.getElementById("caliber-chips").innerHTML = chipButtons("caliber", calibers, form.caliber.value);
    document.getElementById("type-chips").innerHTML = chipButtons("firearm_type", types, form.firearm_type.value);
  };
  const syncMove = () => {
    const extra = document.getElementById("move-extra");
    if (!id) { extra.hidden = true; return; }
    extra.hidden = String(form.location_id.value || "") === String(pageData.originalLocation || "");
  };
  paintChips();
  syncMove();
  const readFirearm = () => {
    const values = readForm(form);
    if (document.getElementById("move-extra")?.hidden) {
      delete values.moved_at;
      delete values.location_note;
    }
    return values;
  };
  armDraft(key, readFirearm);
  form.addEventListener("input", () => { paintChips(); syncMove(); flushDraft(); });
  form.addEventListener("change", () => { syncMove(); flushDraft(); });
  actions["discard-draft"] = () => { Drafts.clear(key); flushDraft = null; render(); };
  actions.submit = async (current) => {
    const button = current.querySelector("[type=submit]");
    button.disabled = true;
    const payload = {
      make: current.make.value,
      model: current.model.value,
      serial: current.serial.value,
      caliber: current.caliber.value,
      firearm_type: current.firearm_type.value,
      location_id: current.location_id.value || null,
      tracker_name: current.tracker_name.value,
      tracker_type: current.tracker_name.value.trim() ? current.tracker_type.value : "",
      purchase_date: current.purchase_date.value || null,
      purchase_price: current.purchase_price.value === "" ? null : current.purchase_price.value,
      purchased_from: current.purchased_from.value,
      current_value: current.current_value.value === "" ? null : current.current_value.value,
      cleaning_interval: current.cleaning_interval.value === "" ? null : current.cleaning_interval.value,
      cleaning_interval_days: current.cleaning_interval_days.value === "" ? null : current.cleaning_interval_days.value,
      prior_rounds: current.prior_rounds.value || 0,
      prior_rounds_as_of: current.prior_rounds_as_of.value || null,
      prior_since_cleaning: current.prior_since_cleaning.value === "" ? null : current.prior_since_cleaning.value,
      notes: current.notes.value,
    };
    if (id && current.moved_at) {
      payload.moved_at = current.moved_at.value || null;
      payload.location_note = current.location_note.value;
    }
    try {
      const saved = await send(id ? "api/firearms/" + id : "api/firearms", id ? "PATCH" : "POST", payload);
      Drafts.clear(key);
      flushDraft = null;
      toast("Saved");
      location.hash = "#/firearms/" + saved.id;
    } catch (error) {
      fail(current, error);
      button.disabled = false;
    }
  };
}

/* Range page: two mirrored tiles. Left starts (or resumes) Range Mode behind a bullseye, right plans a range day. */
const BULLSEYE_SVG = `<svg class="bullseye" viewBox="0 0 100 100" aria-hidden="true">
  <circle cx="50" cy="50" r="47" class="be-outer"/><circle cx="50" cy="50" r="36" class="be-ring"/>
  <circle cx="50" cy="50" r="25" class="be-mid"/><circle cx="50" cy="50" r="14" class="be-core"/>
  <path class="be-cross" d="M50 0v14M50 86v14M0 50h14M86 50h14"/>
</svg>`;
const PLAN_ICON_SVG = `<svg class="plan-icon" viewBox="0 0 100 100" aria-hidden="true">
  <rect x="20" y="12" width="60" height="80" rx="8" class="pi-board"/>
  <rect x="38" y="6" width="24" height="12" rx="4" class="pi-clip"/>
  <circle cx="50" cy="54" r="20" class="pi-ring"/><circle cx="50" cy="54" r="8" class="pi-core"/>
  <path class="pi-cross" d="M50 26v10M50 72v10M22 54h10M68 54h10"/>
  <path class="pi-lines" d="M32 84h36"/>
</svg>`;
function rangeLaunchTiles(session, plans) {
  const start = session
    ? `<button class="range-tile start live" type="button" data-href="#/session" aria-label="Back to the line">
        <span class="tile-art">${BULLSEYE_SVG}<span class="tile-word">LIVE</span></span>
        <b>Back to the line</b><span class="tile-sub">${num(session.total_rounds)} rounds · session running</span></button>`
    : `<button class="range-tile start" type="button" data-href="#/session/start" aria-label="Start a range day">
        <span class="tile-art">${BULLSEYE_SVG}<span class="tile-word">START</span></span>
        <b>Start a range day</b><span class="tile-sub">Count every bullet</span></button>`;
  if (!feat("range_guide")) return `<div class="range-tiles single">${start}</div>`;
  const next = plans && plans[0];
  const plan = `<button class="range-tile plan" type="button" data-href="${next ? "#/more/guide/plans" : "#/more/guide/plans/new"}" aria-label="Plan your range day">
      <span class="tile-art">${PLAN_ICON_SVG}</span>
      <b>Plan your range day</b><span class="tile-sub">${next ? "Next: " + esc(planDateLabel(next.plan_date)) : "Goals, drills, checklist"}</span></button>`;
  return `<div class="range-tiles">${start}${plan}</div>`;
}

async function renderRange(alive) {
  bar({ title: "Range days", tab: "range", action: `<button class="text-btn" type="button" data-href="#/range/new">Log</button>` });
  const [days, live, ammo, plans] = await Promise.all([api("api/range-days"), api("api/sessions/active"), api("api/ammo"), feat("range_guide") ? api("api/range-plans?when=upcoming").catch(() => []) : Promise.resolve([])]);
  if (!alive()) return;
  main.innerHTML = rangeLaunchTiles(live.session, plans) + (ammo.length ? `<button class="row list-button shortcut" type="button" data-href="#/more/ammo"><span class="grow"><span class="title">Ammo inventory</span><span class="small muted">Rounds on hand, low stock, what each range day used</span></span><span class="chev">›</span></button>` : "")
    + (days.length ? rangeTiles(days) : `<p class="empty">No range days yet. Use the + button to log one.</p>`);
}

async function renderRangeDetail(id, alive) {
  const day = await api("api/range-days/" + id);
  if (!alive()) return;
  pageData.day = day;
  pageData.detailEditing = false;
  pageData.guns = day.guns.map((gun) => ({ ...gun }));
  bar({
    title: whenLabel(day),
    tab: "range",
    back: "#/range",
    action: `<button class="text-btn" type="button" data-href="#/range/${id}/edit">Edit</button>`,
  });
  const done = /[?&]done\b/.test(location.hash);
  const malfTotal = day.guns.reduce((sum, gun) => sum + (gun.malfunctions || []).length, 0);
  if (done) {
    main.innerHTML = summaryView(day, malfTotal);
  } else {
  main.innerHTML = `
    <section class="card">
      <p class="title">${esc(day.location || "Location not set")}</p>
      <p class="muted"><span class="f-weather">${esc(day.weather || "Weather not set")} · </span><span id="day-total">${num(day.total_rounds)} rounds</span></p>
      ${day.notes ? `<p>${esc(day.notes)}</p>` : ""}
    </section>
    <div class="rounds-head"><h2 class="section-title">Rounds</h2><div class="rounds-tools" id="rounds-tools"></div></div>
    <div id="detail-guns"></div>
    <div id="day-drills" class="f-shot_timer"></div>
    <h2 class="section-title">Target photos</h2>
    <div class="photo-grid">
      ${day.photos.map((photo) => `<button type="button" data-action="zoom" data-url="${esc(u(photo.url))}"><img alt="${esc(photo.caption || "Target")}" src="${esc(u(photo.thumb_url))}"></button>`).join("")}
    </div>
    <button class="ghost" type="button" data-action="add-target">Add target photo</button>
    <button class="primary f-share_card" type="button" data-href="#/range/${id}/share">Share range day</button>
    <button class="danger" type="button" data-action="delete-day">Delete range day</button>
  `;
  }
  paintDetailGuns();
  if (!done) drillRunsSection("day-drills", `api/drill-runs?range_day_id=${id}`, { title: "Drills" });
  actions["rounds-edit"] = () => {
    pageData.detailOriginal = pageData.guns.map((gun) => gun.rounds);
    pageData.detailEditing = true;
    paintDetailGuns();
  };
  actions["rounds-cancel"] = () => {
    clearTimeout(roundTimer);
    (pageData.detailOriginal || []).forEach((rounds, index) => { if (pageData.guns[index]) pageData.guns[index].rounds = rounds; });
    pageData.detailEditing = false;
    paintDetailGuns();
    detailTotal();
  };
  actions["rounds-save"] = async (button) => {
    clearTimeout(roundTimer);
    button.disabled = true;
    try {
      const saved = await send("api/range-days/" + id, "PATCH", {
        guns: pageData.guns.map((gun) => ({ firearm_id: gun.firearm_id, rounds: Number(gun.rounds) || 0 })),
      });
      pageData.day = saved;
      pageData.guns = saved.guns.map((gun) => ({ ...gun }));
      pageData.detailEditing = false;
      paintDetailGuns();
      detailTotal();
      toast("Rounds saved");
    } catch (error) { toast(error.message); button.disabled = false; }
  };
  actions.submit = async (form) => {
    try {
      await send("api/range-days/" + id, "PATCH", { notes: form.notes.value });
      toast("Notes saved");
    } catch (error) { toast(error.message); }
  };
  actions["add-target"] = () => {
    openSheet(`<h2>Target photo</h2>${photoButtons("target")}`);
    bindFileInputs("target", async (file) => {
      try {
        await upload(`api/range-days/${id}/photos`, file, { caption: "" });
        closeSheet();
        toast("Photo saved");
        render();
      } catch (error) { toast(error.message); }
    });
  };
  actions["delete-day"] = async () => {
    if (!confirm("Delete this range day and its target photos?")) return;
    await api("api/range-days/" + id, { method: "DELETE" });
    toast("Deleted");
    location.hash = "#/range";
  };
}
function sessionDuration(session) {
  if (!session || !session.started_at || !session.ended_at) return "";
  const ms = new Date(session.ended_at) - new Date(session.started_at);
  if (!(ms > 0)) return "";
  const mins = Math.round(ms / 60000);
  return mins < 1 ? "<1 min" : mins < 60 ? `${mins} min` : `${Math.floor(mins / 60)}h ${String(mins % 60).padStart(2, "0")}m`;
}
function summaryView(day, malfTotal) {
  const dur = sessionDuration(day.session);
  const stat = (value, label, cls = "") => `<div class="sum-stat ${cls}"><b>${value}</b><span>${label}</span></div>`;
  const guns = day.guns.map((gun) => {
    const m = gun.malfunctions || [];
    return `<div class="sum-gun">
      <div class="sum-gun-head">
        <div class="grow"><p class="sum-gun-name">${esc(gun.make)} ${esc(gun.model)}${gun.is_loaner ? ` <span class="loaner-chip">${esc(gun.loaner_label)}</span> ${notOwnedTag()}` : ""}</p>
          <p class="sum-gun-line f-ammo">${gun.ammo_label ? esc(gun.ammo_label) : "Ammo not tracked"}</p></div>
        <div class="sum-gun-count"><b>${num(gun.rounds)}</b><span>Rounds</span></div>
      </div>
      <div class="sum-gun-foot">
        <span class="malf-line f-malfunctions${m.length ? " has" : ""}">${JAM_SVG} ${m.length ? `${m.length} malfunction${m.length === 1 ? "" : "s"}: ${m.map((x) => esc(MALF_ICONS[x.type] || x.type) + (x.notes ? ` (${esc(x.notes)})` : "")).join(", ")}` : "No malfunctions"}</span>
        ${gun.lifetime_rounds != null ? `<span class="sum-life">${num(gun.lifetime_rounds)} lifetime</span>` : ""}
      </div>
    </div>`;
  }).join("");
  return `
    <section class="sum-hero">
      <p class="sum-eyebrow"><span class="cf-tag">Cease fire</span><span>Range day saved</span></p>
      <div class="sum-hero-row">
        <div class="grow"><p class="hero-line">${esc(day.location || "Range day")}</p>
        <p class="sum-sub">${esc(whenLabel(day))}${dur ? ` · ${dur}` : ""}</p></div>
        <div class="hero-total"><b>${num(day.total_rounds)}</b><span>Rounds</span></div>
      </div>
    </section>
    <div class="sum-stats">
      ${stat(day.guns.length, day.guns.length === 1 ? "Gun" : "Guns")}
      ${stat(malfTotal, malfTotal === 1 ? "Malfunction" : "Malfunctions", (malfTotal ? "warn " : "") + "f-malfunctions")}
      ${stat(dur || "—", "Time on line")}
    </div>
    <p class="sum-label">By gun</p>
    ${guns || `<p class="muted">No firearms on this day.</p>`}
    <p class="sum-label">Targets</p>
    <div class="photo-grid sum-photos">
      ${day.photos.map((photo) => `<button type="button" data-action="zoom" data-url="${esc(u(photo.url))}"><img alt="${esc(photo.caption || "Target")}" src="${esc(u(photo.thumb_url))}"></button>`).join("")}
      <button class="add-tile" type="button" data-action="add-target"><span>＋</span>Target photo</button>
    </div>
    <p class="sum-label">Notes</p>
    <form id="day-notes" class="sum-card">
      <textarea name="notes" aria-label="Notes" placeholder="How did it go? Groups, drills, what to work on.">${esc(day.notes || "")}</textarea>
      <button class="ghost" type="submit">Save notes</button>
    </form>
    <button class="share-btn f-share_card" type="button" data-href="#/range/${day.id}/share">Share range day</button>
    <div class="sum-actions">
      <button class="primary" type="button" data-href="#/">Done</button>
      <button class="ghost" type="button" data-href="#/range/${day.id}">Edit counts</button>
    </div>
  `;
}
function bulletStepper(gun, index) {
  // Shared brass cartridge counter (1.11.2 past-day edit mode, 1.11.3 range day form).
  return `<div class="bullet-stepper">
        <button type="button" class="bs-btn" data-step="-1" data-index="${index}" aria-label="Fewer rounds">−</button>
        <span class="bs-bullet">${roundSvg(1)}<input class="bs-count" data-rounds="${index}" data-count-label="${index}" inputmode="numeric" value="${gun.rounds}" aria-label="Rounds for ${esc(gun.make)} ${esc(gun.model)}"></span>
        <button type="button" class="bs-btn" data-step="1" data-index="${index}" aria-label="More rounds">+</button>
      </div>`;
}
function gunThumb(gun) {
  if (gun.cover_photo_id) {
    return `<img class="gun-thumb" alt="" loading="lazy" src="${esc(u("api/photos/" + gun.cover_photo_id + "/thumb"))}">`;
  }
  return gunPlaceholder(gun, "gun-thumb");
}
function paintDetailGuns() {
  const host = document.getElementById("detail-guns");
  if (!host) return;
  const editing = !!pageData.detailEditing;
  host.innerHTML = pageData.guns.map((gun, index) => `
    <div class="card">
      <div class="gun-head">${gunThumb(gun)}<div class="gun-head-text">
        <p class="title">${esc(gun.make)} ${esc(gun.model)}${gun.is_loaner ? ` <span class="loaner-chip">${esc(gun.loaner_label)}</span> ${notOwnedTag()}` : ""}</p>
        <p class="small mono">${gun.is_loaner ? "" : esc(sv(gun.serial) || "")}</p>
      </div></div>
      ${gun.ammo_label ? `<p class="small f-ammo"><span class="badge info">Ammo</span> ${esc(gun.ammo_label)}</p>` : ""}
      ${(gun.malfunctions || []).length ? `<p class="small f-malfunctions"><span class="badge">${gun.malfunctions.length} malfunction${gun.malfunctions.length === 1 ? "" : "s"}</span> ${gun.malfunctions.map((m) => esc(MALF_ICONS[m.type] || m.type) + (m.notes ? ` (${esc(m.notes)})` : "")).join(", ")}</p>` : ""}
      ${editing ? bulletStepper(gun, index) : `<div class="bullet-stepper ro"><span class="bs-bullet">${roundSvg(1)}<b class="bs-count">${num(gun.rounds)}</b></span><span class="bs-unit">rounds</span></div>`}
    </div>
  `).join("") || `<p class="muted">No firearms on this day.</p>`;
  const tools = document.getElementById("rounds-tools");
  if (tools) {
    tools.innerHTML = !pageData.guns.length ? "" : editing
      ? `<button class="ghost" type="button" data-action="rounds-cancel">Cancel</button><button class="primary" type="button" data-action="rounds-save">Save</button>`
      : `<button class="ghost" type="button" data-action="rounds-edit">Edit</button>`;
  }
}
function detailTotal() {
  const total = document.getElementById("day-total");
  if (total) total.textContent = `${num(pageData.guns.reduce((sum, gun) => sum + (Number(gun.rounds) || 0), 0))} rounds`;
}
let roundTimer = null;
function queueRoundSave() {
  // Counts on a past range day are only saved by the Save button.
  if (pageData.day && !pageData.detailEditing) return;
  if (pageData.day) { detailTotal(); return; }
}

async function renderRangeForm(id, alive) {
  pageData.day = null; // the form keeps its own draft; the past-day detail page sets this again
  const [guns, places, weather, ammo] = await Promise.all([
    api("api/firearms?status=all"),
    suggest("range_location"),
    suggest("weather"),
    api("api/ammo"),
  ]);
  pageData.ammo = ammo;
  if (!alive()) return;
  const existing = id ? await api("api/range-days/" + id) : null;
  if (!alive()) return;
  const key = id ? "range:" + id : "range:new";
  const draft = Drafts.load(key);
  const useDraft = draft && (!existing || draft.savedAt >= Date.parse(existing.updated_at || 0));
  pageData.allGuns = guns;
  pageData.places = places;
  pageData.weather = weather;
  pageData.draftKey = key;
  pageData.guns = existing ? existing.guns.map((gun) => ({ ...gun })) : [];
  bar({ title: id ? "Edit range day" : "Log range day", tab: "range", back: id ? `#/range/${id}` : "#/range" });
  const defaultTime = nowTime();
  const source = existing || { shot_date: todayISO(), shot_time: defaultTime, location: "", weather: "", notes: "" };
  main.innerHTML = `
    <form id="editor">
      <div class="banner" id="draft-banner" hidden>Draft restored <button type="button" data-action="discard-draft">Discard</button></div>
      <div class="pair">
        <label>Date <input type="date" name="shot_date" required value="${esc(source.shot_date || "")}"></label>
        <label>Time <input type="time" name="shot_time" value="${esc(source.shot_time || "")}"></label>
      </div>
      <label>Range <input name="location" maxlength="200" value="${esc(source.location || "")}"></label>
      <div class="chips" id="place-chips"></div>
      <div class="f-weather">
      <label>Weather <input name="weather" maxlength="80" value="${esc(source.weather || "")}"></label>
      <div class="chips"><button type="button" class="chip" id="weather-now" hidden data-action="weather-now">☁ Fill from Home Assistant</button></div>
      <div class="chips" id="weather-chips"></div>
      </div>
      <label>Notes <textarea name="notes">${esc(source.notes || "")}</textarea></label>
      <h2 class="section-title">Firearms and rounds</h2>
      <div id="gun-rows"></div>
      <button class="ghost" type="button" data-action="pick-gun">Add a firearm</button>
      <div class="savebar">
        <p class="form-error" hidden></p>
        <button class="primary" type="submit">Save range day</button>
      </div>
    </form>
  `;
  const form = document.getElementById("editor");
  if (useDraft) {
    writeForm(form, draft.values);
    if (Array.isArray(draft.values.guns)) {
      pageData.guns = draft.values.guns.map((gun) => {
        const known = guns.find((item) => item.id === gun.firearm_id);
        return known ? { ...known, firearm_id: known.id, rounds: gun.rounds, ammo_id: gun.ammo_id ?? null } : null;
      }).filter(Boolean);
    }
    document.getElementById("draft-banner").hidden = false;
  }
  const paintChips = () => {
    document.getElementById("place-chips").innerHTML = chipButtons("location", places, form.location.value);
    document.getElementById("weather-chips").innerHTML = chipButtons("weather", weather, form.weather.value);
  };
  const read = () => ({ ...readForm(form), guns: pageData.guns.map((gun) => ({ firearm_id: gun.firearm_id, rounds: Number(gun.rounds) || 0, ammo_id: gun.ammo_id ?? null })) });
  armDraft(key, read, id ? {} : { defaults: { shot_date: todayISO(), shot_time: defaultTime } });
  form.addEventListener("input", () => { paintChips(); flushDraft(); });
  paintChips();
  paintFormGuns();
  api("api/weather").then((info) => {
    const btn = document.getElementById("weather-now");
    if (btn && info.configured) btn.hidden = false;
  }).catch(() => {});
  actions["weather-now"] = async () => {
    try {
      const info = await api("api/weather");
      if (info.weather) { form.weather.value = info.weather; paintChips(); flushDraft(); toast("Weather filled"); }
      else toast(`No weather right now (${info.status})`);
    } catch (error) { toast(error.message); }
  };
  actions["discard-draft"] = () => { Drafts.clear(key); flushDraft = null; render(); };
  actions["pick-gun"] = () => {
    const taken = new Set(pageData.guns.map((gun) => gun.firearm_id));
    const choices = guns.filter((gun) => !taken.has(gun.id) && (gun.status || "owned") === "owned");
    if (!choices.length) return toast(guns.length ? "Every firearm is already on this day" : "Add a firearm first");
    openSheet(`<h2>Add a firearm</h2>${choices.map((gun) => `<button class="sheet-action" type="button" data-action="add-gun" data-id="${gun.id}">${esc(gun.make)} ${esc(gun.model)}<br><span class="small mono">${esc(sv(gun.serial) || "")}</span></button>`).join("")}`);
  };
  actions["add-gun"] = (button) => {
    const gun = guns.find((item) => String(item.id) === button.dataset.id);
    if (!gun) return;
    const match = (pageData.ammo || []).filter((line) => line.caliber && gun.caliber && line.caliber.toLowerCase() === gun.caliber.toLowerCase());
    pageData.guns.push({ firearm_id: gun.id, rounds: 0, make: gun.make, model: gun.model, serial: gun.serial, caliber: gun.caliber, cover_photo_id: gun.cover_photo_id ?? null, firearm_type: gun.firearm_type || "", ammo_id: match.length === 1 ? match[0].id : null });
    closeSheet();
    paintFormGuns();
    flushDraft();
  };
  actions["remove-gun"] = (button) => {
    pageData.guns.splice(Number(button.dataset.index), 1);
    paintFormGuns();
    flushDraft();
  };
  actions.submit = async (current) => {
    const button = current.querySelector("[type=submit]");
    button.disabled = true;
    const payload = {
      shot_date: current.shot_date.value,
      shot_time: current.shot_time.value,
      location: current.location.value,
      weather: current.weather.value,
      notes: current.notes.value,
      guns: pageData.guns.map((gun) => ({ firearm_id: gun.firearm_id, rounds: Number(gun.rounds) || 0, ammo_id: gun.ammo_id ? Number(gun.ammo_id) : null })),
    };
    try {
      const saved = await send(id ? "api/range-days/" + id : "api/range-days", id ? "PATCH" : "POST", payload);
      Drafts.clear(key);
      flushDraft = null;
      toast("Saved");
      location.hash = "#/range/" + saved.id;
    } catch (error) {
      fail(current, error);
      button.disabled = false;
    }
  };
}
function ammoPicker(gun, index) {
  const lines = pageData.ammo || [];
  if (!lines.length) return "";
  const caliber = String(gun.caliber || "").toLowerCase();
  const sorted = lines.slice().sort((a, b) => Number(String(b.caliber).toLowerCase() === caliber) - Number(String(a.caliber).toLowerCase() === caliber));
  return `<label class="small">Ammo used <span class="muted">(deducts from inventory)</span>
    <select data-ammo="${index}">
      <option value="">Don't deduct</option>
      ${sorted.map((line) => `<option value="${line.id}"${String(gun.ammo_id || "") === String(line.id) ? " selected" : ""}>${esc(line.label)} · ${num(line.on_hand)} on hand</option>`).join("")}
    </select>
  </label>`;
}
function paintFormGuns() {
  const host = document.getElementById("gun-rows");
  if (!host) return;
  host.innerHTML = pageData.guns.map((gun, index) => `
    <div class="card">
      <div class="gun-head">${gunThumb(gun)}<div class="gun-head-text">
        <p class="title">${esc(gun.make)} ${esc(gun.model)}${gun.is_loaner ? ` <span class="loaner-chip">${esc(gun.loaner_label)}</span> ${notOwnedTag()}` : ""}</p>
        <p class="small mono">${gun.is_loaner ? "" : esc(sv(gun.serial) || "")}</p>
      </div></div>
      ${ammoPicker(gun, index)}
      ${bulletStepper(gun, index)}
      <button class="danger" type="button" data-action="remove-gun" data-index="${index}">Remove</button>
    </div>
  `).join("") || `<p class="muted">Add each firearm you shot and tap + for rounds.</p>`;
}

// Appearance: System follows the phone; Light and Dark override it on this device.
const THEMES = [["system", "System"], ["light", "Light"], ["dark", "Dark"]];
function currentTheme() {
  try { const saved = localStorage.getItem("ra_theme"); return saved === "light" || saved === "dark" ? saved : "system"; } catch (err) { return "system"; }
}
function applyTheme(theme) {
  const root = document.documentElement;
  if (theme === "light" || theme === "dark") root.setAttribute("data-theme", theme); else root.removeAttribute("data-theme");
  // The phone's status bar colour follows the chosen theme too.
  document.querySelectorAll("meta[data-theme-color]").forEach((meta) => {
    const which = meta.getAttribute("data-theme-color");
    meta.setAttribute("media", theme === "system" ? `(prefers-color-scheme: ${which})` : which === theme ? "all" : "not all");
  });
}
function setTheme(theme) {
  try { if (theme === "system") localStorage.removeItem("ra_theme"); else localStorage.setItem("ra_theme", theme); } catch (err) { /* private mode */ }
  applyTheme(theme);
}
applyTheme(currentTheme());

/* ===== Range Guide and planned range days (feature: range_guide) ===== */
function planDateLabel(iso) {
  const d = new Date(`${iso}T12:00:00`);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric", year: "numeric" });
}
function planSummary(plan) {
  const bits = [];
  if (plan.gun_count) bits.push(`${plan.gun_count} gun${plan.gun_count === 1 ? "" : "s"}`);
  if (plan.todo_count) bits.push(`${plan.todo_done}/${plan.todo_count} to-dos`);
  if (plan.check_count) bits.push(`${plan.check_done}/${plan.check_count} packed`);
  return bits.join(" · ") || "No details yet";
}
function planRow(plan) {
  return `<button class="row list-button plan-row-link" type="button" data-href="#/more/guide/plans/${plan.id}">
    <span class="grow">
      <span class="title">${esc(planDateLabel(plan.plan_date))}</span>
      <span class="small muted">${esc(plan.location || "Range not set")}</span>
      <span class="small muted">${esc(planSummary(plan))}${plan.range_day_id ? " · shot" : ""}</span>
    </span><span class="chev">›</span>
  </button>`;
}
function guideShortcut(plans) {
  const next = plans && plans[0];
  return `<button class="row list-button shortcut f-range_guide" type="button" data-href="${next ? "#/more/guide/plans/" + next.id : "#/more/guide"}">
    <span class="grow"><span class="title">${next ? "Next plan: " + esc(planDateLabel(next.plan_date)) : "Range Guide"}</span>
    <span class="small muted">${next ? esc(next.location || "Range not set") + " · " + esc(planSummary(next)) : "Tips, drills, and a packing checklist for your next trip"}</span></span><span class="chev">›</span></button>`;
}
function guideItemHtml(item) {
  return `<article class="guide-item${item.kind === "drill" ? " drill" : ""}">
    <h3>${esc(item.title)}</h3>
    <p>${esc(item.text)}</p>
    ${item.steps.length ? `<ol class="guide-steps">${item.steps.map((step) => `<li>${esc(step)}</li>`).join("")}</ol>` : ""}
    ${item.log ? `<p class="small guide-log"><b>Log:</b> ${esc(item.log)}</p>` : ""}
    ${item.app.map((call) => `<button class="app-callout" type="button" data-href="${esc(call.href)}"><span class="ac-tag">In the app</span><span>${esc(call.text)}</span><span class="chev">›</span></button>`).join("")}
    ${item.plan ? `<button class="ghost mini add-plan" type="button" data-action="guide-add" data-key="${esc(item.id)}">＋ Add to plan</button>` : ""}
  </article>`;
}
async function renderGuide(alive) {
  bar({ title: "Range Guide", tab: "more", back: "#/more", action: `<button class="text-btn" type="button" data-href="#/more/guide/plans">Plans</button>` });
  const [guide, plans] = await Promise.all([api("api/range-guide"), api("api/range-plans?when=upcoming").catch(() => [])]);
  if (!alive()) return;
  main.innerHTML = `
    <section class="guide-hero">
      <p class="eyebrow">RANGE GUIDE</p>
      <p class="hero-line">Plan it. Shoot it. Learn from it.</p>
      <p class="small muted">Practical habits for a good range trip. Tap <b>Add to plan</b> on any tip or drill to put it on your next range day.</p>
      <div class="guide-hero-actions">
        <button class="primary" type="button" data-href="#/more/guide/plans/new">Plan a range day</button>
        <button class="ghost" type="button" data-href="#/more/guide/plans">${plans.length ? `Plans (${plans.length} upcoming)` : "Plans"}</button>
      </div>
    </section>
    ${guide.sections.map((section, index) => `
      <details class="guide-sec"${index === 0 ? " open" : ""}>
        <summary><span class="gs-title">${esc(section.title)}</span><span class="gs-count">${section.items.length}</span></summary>
        <p class="small muted gs-sum">${esc(section.summary)}</p>
        ${section.items.map(guideItemHtml).join("")}
      </details>`).join("")}
  `;
  actions["guide-add"] = async (button) => {
    const key = button.dataset.key;
    let upcoming = plans;
    try { upcoming = await api("api/range-plans?when=upcoming"); } catch (error) { /* use the list we have */ }
    if (!upcoming.length) {
      openSheet(`<h2>Add to a plan</h2><p class="muted">You have no upcoming range day yet. Make one and this goes on it.</p>
        <button class="primary" type="button" data-href="#/more/guide/plans/new?add=${encodeURIComponent(key)}">Plan a range day</button>`);
      return;
    }
    openSheet(`<h2>Add to which plan?</h2>
      ${upcoming.map((plan) => `<button class="sheet-action" type="button" data-action="guide-add-to" data-plan="${plan.id}" data-key="${esc(key)}">${esc(planDateLabel(plan.plan_date))}<br><span class="small muted">${esc(plan.location || "Range not set")}</span></button>`).join("")}
      <button class="sheet-action" type="button" data-href="#/more/guide/plans/new?add=${encodeURIComponent(key)}">＋ New plan</button>`);
  };
  actions["guide-add-to"] = async (button) => {
    try {
      const todo = await send(`api/range-plans/${button.dataset.plan}/todos`, "POST", { source_key: button.dataset.key });
      closeSheet();
      toast(todo.already ? "Already on that plan" : "Added to plan");
    } catch (error) { toast(error.message); }
  };
}

/* ===== Shot timer and drills (feature: shot_timer) ===== */
const TIMER_PREFS = "ra-timer-prefs-v1";
const DRILLS_CACHE = "ra-drills-cache-v1";
const TimerRuns = typeof ShotTimer !== "undefined" ? ShotTimer.createPending(localStorage) : null;
let timerEngine = null;
let timerTick = null;
function closeTimer() {
  if (timerTick) { clearInterval(timerTick); timerTick = null; }
  // Drop the engine first, so its stop hook can't touch the next page.
  const engine = timerEngine;
  timerEngine = null;
  if (engine) engine.close();
}
function timerPrefs() {
  const base = { drill: "drill.bill", minDelay: 2, maxDelay: 5, par: "", mic: true, sensitivity: 5, autoStop: true, firearm_id: "" };
  try { return Object.assign(base, JSON.parse(localStorage.getItem(TIMER_PREFS) || "{}")); } catch (err) { return base; }
}
function saveTimerPrefs(prefs) {
  try { localStorage.setItem(TIMER_PREFS, JSON.stringify(prefs)); } catch (err) { /* private mode */ }
}
function localStamp() {
  const now = new Date();
  const pad = (n) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}T${pad(now.getHours())}:${pad(now.getMinutes())}:${pad(now.getSeconds())}`;
}
function secs(ms) { return ms == null ? "" : `${ShotTimer.fmt(ms)}s`; }
function bestLine(drill, best) {
  if (!best) return "";
  if (drill.best_by === "score") return `${num(best.score)}${drill.max_score ? "/" + num(drill.max_score) : ""}${best.time_ms != null ? " in " + secs(best.time_ms) : ""}`;
  if (drill.best_by === "hit_factor") return `HF ${Number(best.hit_factor).toFixed(2)} (${num(best.score)} in ${secs(best.time_ms)})`;
  return `${secs(best.time_ms)}${best.score != null && drill.max_score ? ` · ${num(best.score)}/${num(drill.max_score)}` : ""}`;
}
function runLine(run) {
  const bits = [];
  if (run.time_ms != null) bits.push(secs(run.time_ms));
  if (run.score != null) bits.push(`${num(run.score)}${run.max_score ? "/" + num(run.max_score) : ""}`);
  if (run.best_by === "hit_factor" && run.hit_factor != null) bits.push(`HF ${Number(run.hit_factor).toFixed(2)}`);
  if (run.shot_count) bits.push(`${num(run.shot_count)} shot${run.shot_count === 1 ? "" : "s"}`);
  return bits.join(" · ") || "No time or score";
}
function drillRunRow(run, opts) {
  const show = opts || {};
  return `<button class="row list-button drill-run" type="button" data-action="drill-run-open" data-id="${run.id}">
    <span class="grow"><span class="title">${esc(show.gun ? run.firearm_label || "No gun picked" : run.drill_name)}</span>
    <span class="small muted tnum">${esc(runLine(run))}</span>
    <span class="small muted">${esc(prettyDate(run.run_at))}${show.gun || !run.firearm_label ? "" : " · " + esc(run.firearm_label)}</span></span><span class="chev">›</span></button>`;
}
// Runs on a range day or a gun page: tap one to fix the score or delete it.
function bindDrillRunRows(runs, after) {
  actions["drill-run-open"] = (button) => {
    const run = runs.find((item) => String(item.id) === button.dataset.id);
    if (!run) return;
    openSheet(`<h2>${esc(run.drill_name)}</h2>
      <p class="muted small">${esc(prettyDate(run.run_at))}${run.firearm_label ? " · " + esc(run.firearm_label) : ""}</p>
      ${run.shots_ms.length ? `<p class="small tnum">First shot ${esc(secs(run.first_shot_ms))}${run.splits_ms.length ? " · splits " + run.splits_ms.map((ms) => esc(ShotTimer.fmt(ms))).join(", ") : ""}</p>` : ""}
      <form id="run-edit">
        <label>Score <span class="muted">${run.max_score ? "out of " + num(run.max_score) : "(optional)"}</span><input name="score" inputmode="numeric" value="${run.score ?? ""}"></label>
        <label>Notes <input name="notes" maxlength="1000" value="${esc(run.notes || "")}"></label>
        <button class="primary" type="submit">Save</button>
      </form>
      <button class="danger" type="button" data-action="drill-run-delete" data-id="${run.id}">Delete run</button>`);
    stashSubmit();
    actions.submit = async (form) => {
      try {
        await send(`api/drill-runs/${run.id}`, "PATCH", { score: form.score.value.trim(), notes: form.notes.value });
        closeSheet(); toast("Run saved"); if (after) after();
      } catch (error) { toast(error.message); }
    };
  };
  actions["drill-run-delete"] = async (button) => {
    if (!confirm("Delete this drill run?")) return;
    try { await api(`api/drill-runs/${button.dataset.id}`, { method: "DELETE" }); closeSheet(); toast("Run deleted"); if (after) after(); } catch (error) { toast(error.message); }
  };
}
async function drillRunsSection(hostId, path, opts) {
  if (!feat("shot_timer")) return;
  const host = document.getElementById(hostId);
  if (!host) return;
  let runs = [];
  try { runs = await api(path); } catch (error) { return; }
  if (!document.getElementById(hostId)) return;
  host.innerHTML = runs.length
    ? `<h2 class="section-title">${esc(opts.title)} <span class="count-pill">${runs.length}</span></h2>${runs.map((run) => drillRunRow(run, opts)).join("")}`
    : (opts.empty ? `<h2 class="section-title">${esc(opts.title)}</h2><p class="muted small">${opts.empty}</p>` : "");
  bindDrillRunRows(runs, () => drillRunsSection(hostId, path, opts));
}
async function gunBestsSection(gunId) {
  if (!feat("shot_timer")) return;
  const host = document.getElementById("gun-drills");
  if (!host) return;
  let bests = [];
  try { bests = await api(`api/firearms/${gunId}/drill-bests`); } catch (error) { return; }
  if (!document.getElementById("gun-drills") || !bests.length) return;
  host.innerHTML = `<h2 class="section-title">Drill bests</h2>
    <section class="card drill-bests">${bests.map((item) => `<p class="kv-line"><span>${esc(item.drill_name)}</span><b class="tnum">${esc(bestLine(item, item.best))}</b></p>`).join("")}</section>
    <button class="ghost" type="button" data-href="#/timer?gun=${gunId}">Shot timer</button>`;
}
async function flushTimerRuns() {
  if (!TimerRuns || !TimerRuns.count()) return null;
  const result = await TimerRuns.flush((run) => send("api/drill-runs", "POST", run));
  if (result.dropped.length) toast(`${result.dropped.length} saved run${result.dropped.length === 1 ? "" : "s"} could not be sent and was removed`);
  return result;
}
window.addEventListener("online", () => { flushTimerRuns().catch(() => {}); });

async function renderTimer(alive) {
  closeTimer();
  const params = new URLSearchParams((location.hash.split("?")[1]) || "");
  const prefs = timerPrefs();
  if (params.get("drill")) prefs.drill = params.get("drill");
  if (params.get("gun")) prefs.firearm_id = params.get("gun");
  // Work from the local Range Mode copy when there is one, so the timer works with no signal.
  let session = Live.state() ? Live.view() : null;
  let library = null;
  let guns = [];
  try { library = await api("api/drills"); localStorage.setItem(DRILLS_CACHE, JSON.stringify(library)); } catch (error) {
    if (!(error.network || error.status >= 500)) throw error;
    try { library = JSON.parse(localStorage.getItem(DRILLS_CACHE) || "null"); } catch (err) { library = null; }
  }
  if (!library) library = { drills: [], free: { key: "free", name: "Free timer", summary: "", best_by: "time", score_label: "Hits", max_score: null, shots: null, par_ms: null } };
  try {
    if (!session) { const reply = await api("api/sessions/active"); session = reply.session || null; }
  } catch (error) { /* offline with no local session */ }
  if (session && session.status && session.status !== "active") session = null;
  if (session) guns = session.guns.map((gun) => ({ id: gun.firearm_id, label: gun.label }));
  else {
    try { guns = (await api("api/firearms")).map((gun) => ({ id: gun.id, label: `${gun.make} ${gun.model}`.trim() || "Firearm" })); } catch (error) { guns = []; }
  }
  flushTimerRuns().catch(() => {});
  if (!alive()) return;
  const all = [...library.drills, library.free];
  const find = (key) => all.find((drill) => drill.key === key) || library.free;
  let drill = find(prefs.drill);
  if (prefs.firearm_id && !guns.some((gun) => String(gun.id) === String(prefs.firearm_id))) prefs.firearm_id = "";
  if (!prefs.firearm_id && guns.length === 1) prefs.firearm_id = String(guns[0].id);
  const back = session ? "#/session" : feat("range_guide") ? "#/more/guide" : "#/more";
  bar({ title: "Shot timer", tab: session ? "range" : "more", back, action: `<button class="text-btn" type="button" data-action="timer-drills">Drills</button>` });
  pageData.timer = { result: null, drill, prefs };
  main.innerHTML = `
    <section class="timer-card" id="timer-card">
      <label class="timer-pick">Drill
        <select id="t-drill">${library.drills.map((item) => `<option value="${esc(item.key)}"${item.key === drill.key ? " selected" : ""}>${esc(item.name)}</option>`).join("")}<option value="free"${drill.key === "free" ? " selected" : ""}>Free timer</option></select>
      </label>
      <p class="small muted timer-sum" id="t-sum"></p>
      <div class="timer-display" aria-live="polite"><b class="tnum" id="t-clock">0.00</b><span id="t-state">Ready</span></div>
      <div class="timer-shots tnum" id="t-shots"></div>
      <button class="timer-go" type="button" id="t-go" data-action="timer-go">Start</button>
      <button class="ghost timer-tap" type="button" id="t-tap" data-action="timer-tap" hidden>Mark a shot</button>
      <button class="linkish timer-score-only" type="button" data-action="timer-score-only">Log a score without the timer</button>
    </section>
    <div id="t-result"></div>
    <details class="card timer-settings">
      <summary>Timer settings</summary>
      <div class="timer-grid">
        <label>Delay from <span class="muted">(s)</span><input id="t-min" inputmode="decimal" value="${esc(prefs.minDelay)}"></label>
        <label>to <span class="muted">(s)</span><input id="t-max" inputmode="decimal" value="${esc(prefs.maxDelay)}"></label>
      </div>
      <label>Par times <span class="muted">(seconds, for example 2.5 or 2, 4)</span><input id="t-par" value="${esc(prefs.par)}" placeholder="None"></label>
      <label class="timer-check"><input type="checkbox" id="t-mic"${prefs.mic ? " checked" : ""}> Hear shots with the microphone</label>
      <label>Sensitivity <span class="muted" id="t-sens-label">${esc(prefs.sensitivity)}</span><input type="range" id="t-sens" min="1" max="10" step="1" value="${esc(prefs.sensitivity)}"></label>
      <div class="timer-meter" aria-hidden="true"><i id="t-meter"></i></div>
      <button class="ghost mini" type="button" data-action="timer-test-mic">Test the microphone</button>
      <label class="timer-check"><input type="checkbox" id="t-auto"${prefs.autoStop ? " checked" : ""}> Stop after the drill's last shot</label>
      <p class="small muted">The microphone hears your shots and the guns next to you, so check the shot list before you save. Wear your hearing protection: the beep is loud enough to hear through it. On iPhone, the beep stays quiet while silent mode is on.</p>
    </details>
    <div id="t-drill-info"></div>
  `;
  const $ = (id) => document.getElementById(id);
  Awake.sync(true);
  const persist = () => {
    prefs.drill = drill.key;
    prefs.minDelay = Number($("t-min").value) || 0;
    prefs.maxDelay = Number($("t-max").value) || 0;
    prefs.par = $("t-par").value;
    prefs.mic = $("t-mic").checked;
    prefs.sensitivity = Number($("t-sens").value) || 5;
    prefs.autoStop = $("t-auto").checked;
    saveTimerPrefs(prefs);
  };
  const paintShots = (shots) => {
    const host = $("t-shots");
    if (!host) return;
    const splits = ShotTimer.splits(shots);
    host.innerHTML = shots.length
      ? shots.map((ms, index) => `<span class="t-shot"><b>${index + 1}</b> ${esc(ShotTimer.fmt(ms))}${index ? `<small>+${esc(ShotTimer.fmt(splits[index - 1]))}</small>` : ""}</span>`).join("")
      : "";
    host.scrollLeft = host.scrollWidth;
  };
  const paintInfo = async () => {
    $("t-sum").textContent = drill.summary || "";
    const host = $("t-drill-info");
    if (drill.key === "free") { host.innerHTML = ""; return; }
    let runs = [];
    try { runs = await api(`api/drill-runs?drill=${encodeURIComponent(drill.key)}&limit=10`); } catch (error) { runs = []; }
    if (!alive() || !$("t-drill-info")) return;
    const guide = drill.key.startsWith("drill.") && feat("range_guide") ? `<button class="linkish" type="button" data-href="#/more/guide">How to shoot it</button>` : "";
    host.innerHTML = `
      <section class="card">
        <p class="eyebrow">${esc(drill.name)}</p>
        <p class="small">${[drill.shots ? `${num(drill.shots)} shots` : "", drill.distance || "", drill.par_ms ? `par ${secs(drill.par_ms)}` : "", drill.max_score ? `${esc(drill.score_label)} out of ${num(drill.max_score)}` : ""].filter(Boolean).join(" · ")}</p>
        <p class="kv-line"><span>Best</span><b class="tnum">${drill.best ? esc(bestLine(drill, drill.best)) + (drill.best.firearm_label ? ` <span class="small muted">${esc(drill.best.firearm_label)}</span>` : "") : "No runs yet"}</b></p>
        ${guide}
      </section>
      ${runs.length ? `<h2 class="section-title">Recent runs</h2>${runs.map((run) => drillRunRow(run)).join("")}` : ""}`;
    bindDrillRunRows(runs, () => refreshLibrary());
  };
  const refreshLibrary = async () => {
    try { library = await api("api/drills"); localStorage.setItem(DRILLS_CACHE, JSON.stringify(library)); } catch (error) { return; }
    const keep = drill.key;
    const select = $("t-drill");
    if (!select) return;
    select.innerHTML = `${library.drills.map((item) => `<option value="${esc(item.key)}">${esc(item.name)}</option>`).join("")}<option value="free">Free timer</option>`;
    drill = [...library.drills, library.free].find((item) => item.key === keep) || library.free;
    select.value = drill.key;
    pageData.timer.drill = drill;
    paintInfo();
  };
  $("t-drill").addEventListener("change", (event) => {
    drill = find(event.target.value);
    pageData.timer.drill = drill;
    if (drill.par_ms && !$("t-par").value) $("t-par").value = String(drill.par_ms / 1000);
    persist();
    paintInfo();
  });
  ["t-min", "t-max", "t-par", "t-mic", "t-auto"].forEach((id) => $(id).addEventListener("change", persist));
  $("t-sens").addEventListener("input", () => { $("t-sens-label").textContent = $("t-sens").value; persist(); });
  paintInfo();

  const setState = (label, running) => {
    const card = $("timer-card");
    if (!card) return;
    $("t-state").textContent = label;
    card.dataset.state = running || "idle";
    $("t-go").textContent = running === "running" ? "Stop" : running === "armed" ? "Cancel" : "Start";
  };
  timerEngine = ShotTimer.createEngine({
    onArmed: () => { setState("Stand by", "armed"); paintShots([]); $("t-clock").textContent = "0.00"; },
    onStart: () => {
      buzz(30);
      setState(timerEngine.micOn() ? "Listening for shots" : "Running", "running");
      $("t-tap").hidden = false;
      timerTick = setInterval(() => {
        const clock = $("t-clock");
        if (!clock || !timerEngine || timerEngine.state() !== "running") return;
        clock.textContent = ShotTimer.fmt(timerEngine.elapsed());
      }, 50);
    },
    onShot: (_ms, shots) => { paintShots(shots); },
    onPar: () => { buzz(15); },
    onMicError: (error) => timerEngine && toast(error.message && /denied|allowed|permission/i.test(error.message) ? "Microphone blocked, so tap Stop at the end" : (error.message || "No microphone, so tap Stop at the end")),
    onStop: (result) => {
      if (!timerEngine) return;
      if (timerTick) { clearInterval(timerTick); timerTick = null; }
      const tap = $("t-tap");
      if (tap) tap.hidden = true;
      if (!result) { setState("Cancelled", "idle"); return; }
      setState("Done", "idle");
      $("t-clock").textContent = ShotTimer.fmt(result.timeMs);
      showResult({ shots: result.shots, timeMs: result.timeMs });
    },
  });
  actions["timer-go"] = async () => {
    const state = timerEngine.state();
    if (state !== "idle") { timerEngine.stop(); return; }
    persist();
    $("t-result").innerHTML = "";
    try {
      await timerEngine.arm({
        minDelayMs: prefs.minDelay * 1000,
        maxDelayMs: prefs.maxDelay * 1000,
        parMs: ShotTimer.parseParList(prefs.par),
        mic: prefs.mic,
        sensitivity: prefs.sensitivity,
        autoStopAt: prefs.autoStop && drill.shots ? drill.shots : 0,
      });
    } catch (error) { toast(error.message); setState("Ready", "idle"); }
  };
  actions["timer-tap"] = () => { buzz(10); timerEngine.tap(); };
  actions["timer-score-only"] = () => {
    if (timerEngine.state() !== "idle") return;
    showResult({ shots: [], timeMs: null });
  };
  actions["timer-test-mic"] = async () => {
    try {
      await timerEngine.testMic();
      const meter = $("t-meter");
      const started = Date.now();
      const step = () => {
        const bar2 = $("t-meter");
        if (!bar2 || !timerEngine || Date.now() - started > 8000) { if (bar2) bar2.style.width = "0"; return; }
        const level = timerEngine.level();
        bar2.style.width = `${Math.min(100, Math.round(level * 100))}%`;
        bar2.classList.toggle("hit", level >= ShotTimer.thresholdFor($("t-sens").value));
        requestAnimationFrame(step);
      };
      if (meter) step();
      toast("Clap or snap: the bar turns green when it would count as a shot");
    } catch (error) { toast(error.message || "No microphone"); }
  };

  function showResult(result) {
    pageData.timer.result = { shots: result.shots.slice(), timeMs: result.timeMs };
    const host = $("t-result");
    const current = pageData.timer.result;
    const paint = () => {
      const shots = current.shots;
      const splits = ShotTimer.splits(shots);
      const hf = drill.best_by === "hit_factor" ? `<p class="kv-line"><span>Hit factor</span><b class="tnum" id="t-hf">–</b></p>` : "";
      host.innerHTML = `
        <section class="card timer-result">
          <div class="timer-result-head">
            <p><span class="eyebrow">Time</span><b class="tnum">${current.timeMs != null ? esc(ShotTimer.fmt(current.timeMs)) : "–"}</b></p>
            <p><span class="eyebrow">First shot</span><b class="tnum">${shots.length ? esc(ShotTimer.fmt(shots[0])) : "–"}</b></p>
            <p><span class="eyebrow">Shots</span><b class="tnum">${num(shots.length)}${drill.shots ? "/" + num(drill.shots) : ""}</b></p>
          </div>
          ${shots.length ? `<div class="split-list">${shots.map((ms, index) => `<button type="button" class="split" data-action="timer-drop-shot" data-index="${index}" aria-label="Remove shot ${index + 1}"><b>${index + 1}</b><span class="tnum">${esc(ShotTimer.fmt(ms))}</span><small class="tnum">${index ? "+" + esc(ShotTimer.fmt(splits[index - 1])) : "draw"}</small><i>✕</i></button>`).join("")}</div>
          <p class="small muted">Tap a shot to remove it, for example a neighbour's shot or an echo.</p>` : ""}
          <form id="t-save">
            <label>${esc(drill.score_label || "Hits")} <span class="muted">${drill.max_score ? "out of " + num(drill.max_score) : "(optional)"}</span><input name="score" inputmode="numeric" autocomplete="off"></label>
            ${current.timeMs == null ? `<label>Time <span class="muted">(seconds, optional)</span><input name="time" inputmode="decimal" autocomplete="off"></label>` : ""}
            ${hf}
            <label>Gun <select name="firearm_id"><option value="">No gun</option>${guns.map((gun) => `<option value="${gun.id}"${String(gun.id) === String(prefs.firearm_id) ? " selected" : ""}>${esc(gun.label)}</option>`).join("")}</select></label>
            <label>Distance <input name="distance" maxlength="30" placeholder="${esc(drill.distance || "7 yd")}"></label>
            <label>Notes <input name="notes" maxlength="1000" placeholder="Grip, misses, what to fix"></label>
            <p class="small muted">${session ? "Saved to today's range session. It joins the range day when you cease fire." : "Not in Range Mode, so this run is saved on its own, not on a range day."}</p>
            <div class="timer-actions"><button class="primary" type="submit">Save run</button><button class="ghost" type="button" data-action="timer-discard">Discard</button></div>
          </form>
        </section>`;
      const form = $("t-save");
      const syncHf = () => {
        const out = $("t-hf");
        if (!out) return;
        const ms = current.timeMs != null ? current.timeMs : Math.round((Number(form.time && form.time.value) || 0) * 1000);
        const value = ShotTimer.hitFactor(form.score.value.trim(), ms);
        out.textContent = value == null ? "–" : value.toFixed(2);
      };
      form.addEventListener("input", syncHf);
    };
    paint();
    actions["timer-drop-shot"] = (button) => {
      const index = Number(button.dataset.index);
      const form = $("t-save");
      const keep = form ? { score: form.score.value, firearm_id: form.firearm_id.value, distance: form.distance.value, notes: form.notes.value } : null;
      current.shots.splice(index, 1);
      if (current.shots.length) current.timeMs = current.shots[current.shots.length - 1];
      $("t-clock").textContent = ShotTimer.fmt(current.timeMs);
      paintShots(current.shots);
      paint();
      if (keep) writeForm($("t-save"), keep);
    };
    actions["timer-discard"] = () => { pageData.timer.result = null; host.innerHTML = ""; $("t-clock").textContent = "0.00"; paintShots([]); setState("Ready", "idle"); };
    actions.submit = async (form) => {
      const timeMs = current.timeMs != null ? current.timeMs : (form.time && form.time.value.trim() ? Math.round(Number(form.time.value) * 1000) : null);
      const run = {
        client_id: ShotTimer.makeId(),
        drill_key: drill.key,
        time_ms: timeMs,
        shots_ms: current.shots,
        par_ms: ShotTimer.parseParList(prefs.par)[0] || null,
        score: form.score.value.trim(),
        firearm_id: form.firearm_id.value ? Number(form.firearm_id.value) : null,
        distance: form.distance.value,
        notes: form.notes.value,
        session_id: session ? session.id : null,
        run_at: localStamp(),
      };
      prefs.firearm_id = form.firearm_id.value;
      saveTimerPrefs(prefs);
      const button = form.querySelector("button[type=submit]");
      if (button) button.disabled = true;
      try {
        const saved = await send("api/drill-runs", "POST", run);
        pageData.timer.result = null;
        host.innerHTML = saved.personal_best
          ? `<section class="card pb-card"><p class="eyebrow">Personal best</p><p class="title">${esc(drill.name)} · ${esc(runLine(saved))}</p><p class="small muted">${saved.personal_best.overall ? "Your best on any gun" : "Your best with " + esc(saved.firearm_label || "this gun")}${saved.personal_best.previous ? ". Before: " + esc(bestLine(drill, saved.personal_best.previous)) : ""}.</p></section>`
          : "";
        toast(saved.personal_best ? "New personal best" : "Run saved");
        if (saved.personal_best) buzz(60);
        setState("Ready", "idle");
        paintShots([]);
        $("t-clock").textContent = "0.00";
        refreshLibrary();
      } catch (error) {
        if (ShotTimer.classify(error) === "retry" && !error.locked) {
          TimerRuns.add(run);
          pageData.timer.result = null;
          host.innerHTML = "";
          toast("No connection. The run is kept on this phone and sent later.");
          setState("Ready", "idle");
        } else {
          if (button) button.disabled = false;
          fail(form, error);
        }
      }
    };
  }

  actions["timer-drills"] = () => {
    const custom = library.drills.filter((item) => item.custom);
    openSheet(`<h2>Drills</h2>
      <p class="small muted">Bill Drill, El Presidente and Dot Torture are built in. Add your own with a shot count, a par time and how a best is judged.</p>
      ${custom.map((item) => `<button class="sheet-action" type="button" data-action="drill-edit" data-id="${item.id}">${esc(item.name)}<br><span class="small muted">${esc([item.shots ? item.shots + " shots" : "", item.par_ms ? "par " + secs(item.par_ms) : "", item.runs ? item.runs + " runs" : ""].filter(Boolean).join(" · ") || "No details")}</span></button>`).join("")}
      <button class="sheet-action" type="button" data-action="drill-edit" data-id="">＋ New drill</button>`);
  };
  actions["drill-edit"] = (button) => {
    const item = library.drills.find((entry) => entry.custom && String(entry.id) === button.dataset.id) || null;
    openSheet(`<h2>${item ? "Edit drill" : "New drill"}</h2>
      <form id="drill-form">
        <label>Name <input name="name" maxlength="80" required value="${esc(item ? item.name : "")}" placeholder="Failure drill"></label>
        <div class="timer-grid">
          <label>Shots <input name="shots" inputmode="numeric" value="${item && item.shots ? item.shots : ""}"></label>
          <label>Par <span class="muted">(s)</span><input name="par" inputmode="decimal" value="${item && item.par_ms ? item.par_ms / 1000 : ""}"></label>
        </div>
        <div class="timer-grid">
          <label>Top score <input name="max_score" inputmode="numeric" value="${item && item.max_score ? item.max_score : ""}"></label>
          <label>Score is <input name="score_label" maxlength="40" value="${esc(item ? item.score_label : "Hits")}"></label>
        </div>
        <label>Best is
          <select name="best_by">
            ${[["time", "Fastest time (with a top score, only clean runs count)"], ["score", "Highest score"], ["hit_factor", "Highest hit factor (score per second)"]].map(([key, label]) => `<option value="${key}"${(item ? item.best_by : "time") === key ? " selected" : ""}>${label}</option>`).join("")}
          </select>
        </label>
        <label>How to shoot it <input name="notes" maxlength="1000" value="${esc(item ? item.notes : "")}" placeholder="Two to the body, one to the head, 7 yd"></label>
        <p class="form-error" hidden></p>
        <button class="primary" type="submit">${item ? "Save drill" : "Add drill"}</button>
      </form>
      ${item ? `<button class="danger" type="button" data-action="drill-delete" data-id="${item.id}">Delete drill</button><p class="small muted">Its saved runs stay, but they stop counting toward a best.</p>` : ""}`);
    stashSubmit();
    actions.submit = async (form) => {
      const body = {
        name: form.elements.name.value,
        shots: form.shots.value.trim(),
        par_ms: form.par.value.trim() ? Math.round(Number(form.par.value) * 1000) : null,
        max_score: form.max_score.value.trim(),
        score_label: form.score_label.value,
        best_by: form.best_by.value,
        notes: form.notes.value,
      };
      try {
        const saved = item ? await send(`api/drills/${item.id}`, "PATCH", body) : await send("api/drills", "POST", body);
        closeSheet();
        toast(item ? "Drill saved" : "Drill added");
        drill = saved;
        prefs.drill = saved.key;
        saveTimerPrefs(prefs);
        await refreshLibrary();
      } catch (error) { fail(form, error); }
    };
  };
  actions["drill-delete"] = async (button) => {
    if (!confirm("Delete this drill? Its runs stay.")) return;
    try {
      await api(`api/drills/${button.dataset.id}`, { method: "DELETE" });
      closeSheet();
      toast("Drill deleted");
      if (drill.key === `custom:${button.dataset.id}`) { drill = library.free; prefs.drill = "free"; saveTimerPrefs(prefs); }
      await refreshLibrary();
    } catch (error) { toast(error.message); }
  };
}

async function renderPlans(alive) {
  bar({ title: "Range plans", tab: "more", back: "#/more/guide", action: `<button class="text-btn" type="button" data-href="#/more/guide/plans/new">Plan</button>` });
  const [upcoming, past] = await Promise.all([api("api/range-plans?when=upcoming"), api("api/range-plans?when=past")]);
  if (!alive()) return;
  main.innerHTML = `
    <h2 class="section-title">Upcoming</h2>
    ${upcoming.length ? upcoming.map(planRow).join("") : `<p class="empty">No upcoming range days. <button class="linkish" type="button" data-href="#/more/guide/plans/new">Plan one</button> or browse the <button class="linkish" type="button" data-href="#/more/guide">guide</button>.</p>`}
    <h2 class="section-title">Past</h2>
    ${past.length ? past.map(planRow).join("") : `<p class="empty">Past plans show up here.</p>`}
  `;
}

async function renderPlanForm(id, alive) {
  const [guns, places, existing] = await Promise.all([api("api/firearms"), suggest("range_location"), id ? api("api/range-plans/" + id) : Promise.resolve(null)]);
  if (!alive()) return;
  const addKey = (location.hash.match(/[?&]add=([^&]+)/) || [])[1];
  const source = existing || { plan_date: todayISO(), location: places[0] || "", goals: "", notes: "", guns: [] };
  const chosen = new Set(source.guns.map((gun) => gun.firearm_id));
  bar({ title: id ? "Edit plan" : "Plan a range day", tab: "more", back: id ? `#/more/guide/plans/${id}` : "#/more/guide/plans" });
  main.innerHTML = `
    <form id="editor">
      <label>Date <input type="date" name="plan_date" required value="${esc(source.plan_date)}"></label>
      <label>Range <input name="location" maxlength="200" value="${esc(source.location)}" placeholder="Where are you going?"></label>
      <div class="chips">${chipButtons("location", places, source.location)}</div>
      <h2 class="section-title">Guns to bring</h2>
      ${guns.length ? guns.map((gun) => `<label class="pick-card plan-gun"><input type="checkbox" name="gun" value="${gun.id}"${chosen.has(gun.id) ? " checked" : ""}>
        ${gun.cover_photo_id ? `<img class="thumb thumb-sm" alt="" src="${esc(u("api/photos/" + gun.cover_photo_id + "/thumb"))}">` : gunPlaceholder(gun, "thumb-sm")}
        <span class="grow"><span class="title">${esc(gun.make)} ${esc(gun.model)}</span><span class="small muted">${esc(gun.caliber || "")}</span></span></label>`).join("") : `<p class="empty">Add a firearm first.</p>`}
      <label>Goals <textarea name="goals" maxlength="2000" placeholder="One or two things to work on">${esc(source.goals)}</textarea></label>
      <label>Notes <textarea name="notes" maxlength="5000">${esc(source.notes)}</textarea></label>
      <div class="savebar"><p class="form-error" hidden></p><button class="primary" type="submit">${id ? "Save plan" : "Create plan"}</button></div>
    </form>`;
  actions.submit = async (form) => {
    const button = form.querySelector("[type=submit]");
    button.disabled = true;
    const payload = {
      plan_date: form.plan_date.value,
      location: form.location.value,
      goals: form.goals.value,
      notes: form.notes.value,
      firearm_ids: [...form.querySelectorAll("input[name=gun]:checked")].map((box) => Number(box.value)),
    };
    try {
      const saved = await send(id ? "api/range-plans/" + id : "api/range-plans", id ? "PATCH" : "POST", payload);
      if (!id && addKey) await send(`api/range-plans/${saved.id}/todos`, "POST", { source_key: decodeURIComponent(addKey) }).catch(() => {});
      toast("Saved");
      location.hash = "#/more/guide/plans/" + saved.id;
    } catch (error) {
      fail(form, error);
      button.disabled = false;
    }
  };
}

function planNearToday(plan) {
  const days = Math.round((new Date(`${plan.plan_date}T12:00:00`) - new Date(`${todayISO()}T12:00:00`)) / 86400000);
  return days >= 0 && days <= 1 && !plan.range_day_id;
}
async function renderPlan(id, alive) {
  const plan = await api("api/range-plans/" + id);
  if (!alive()) return;
  bar({ title: planDateLabel(plan.plan_date), tab: "more", back: "#/more/guide/plans", action: `<button class="text-btn" type="button" data-href="#/more/guide/plans/${id}/edit">Edit</button>` });
  const paint = () => {
    const packed = plan.checks.filter((item) => item.checked).length;
    main.innerHTML = `
      <section class="card plan-head">
        <p class="title">${esc(plan.location || "Range not set")}</p>
        ${plan.guns.length ? `<div class="plan-guns">${plan.guns.map((gun) => `<span class="plan-gun-chip">${gun.cover_photo_id ? `<img class="gun-thumb sm" alt="" src="${esc(u("api/photos/" + gun.cover_photo_id + "/thumb"))}">` : gunPlaceholder(gun, "gun-thumb sm")}${esc(gun.label)}</span>`).join("")}</div>` : `<p class="small muted">No guns picked yet.</p>`}
        ${plan.goals ? `<p class="eyebrow">Goals</p><p class="notes-body">${esc(plan.goals)}</p>` : ""}
        ${plan.notes ? `<p class="eyebrow">Notes</p><p class="notes-body">${esc(plan.notes)}</p>` : ""}
        ${plan.range_day_id ? `<button class="ghost" type="button" data-href="#/range/${plan.range_day_id}">View the range day</button>` : planNearToday(plan) ? `<button class="primary" type="button" data-href="#/session/start">Start Range Mode</button>` : ""}
      </section>
      <h2 class="section-title">Drills and to-dos <span class="count-pill">${plan.todos.filter((t) => t.done).length}/${plan.todos.length}</span></h2>
      ${plan.todos.length ? plan.todos.map((todo) => `<div class="plan-row${todo.done ? " done" : ""}">
          <button class="plan-box" type="button" data-action="todo-toggle" data-id="${todo.id}" aria-pressed="${todo.done}" aria-label="Done">${todo.done ? "✓" : ""}</button>
          <button class="plan-text" type="button" data-action="todo-edit" data-id="${todo.id}"><b>${esc(todo.title)}</b>${todo.kind !== "todo" ? ` <span class="badge">${esc(todo.kind)}</span>` : ""}${todo.detail ? `<span class="small muted">${esc(todo.detail)}</span>` : ""}</button>
        </div>`).join("") : `<p class="empty">Nothing yet. Add drills from the <button class="linkish" type="button" data-href="#/more/guide">guide</button> or type your own.</p>`}
      <div class="plan-add"><input id="todo-new" maxlength="200" placeholder="Add a to-do"><button class="ghost" type="button" data-action="todo-add">Add</button></div>
      <h2 class="section-title">Packing checklist <span class="count-pill">${packed}/${plan.checks.length}</span></h2>
      ${plan.checks.map((item) => `<div class="plan-row${item.checked ? " done" : ""}">
          <button class="plan-box" type="button" data-action="check-toggle" data-id="${item.id}" aria-pressed="${item.checked}" aria-label="Packed">${item.checked ? "✓" : ""}</button>
          <span class="plan-text static">${esc(item.label)}</span>
          <button class="plan-x" type="button" data-action="check-remove" data-id="${item.id}" aria-label="Remove">✕</button>
        </div>`).join("")}
      <div class="plan-add"><input id="check-new" maxlength="200" placeholder="Add an item"><button class="ghost" type="button" data-action="check-add">Add</button></div>
      <button class="danger" type="button" data-action="plan-delete">Delete plan</button>
    `;
  };
  const base = `api/range-plans/${id}`;
  const fail2 = (error) => toast(error.message || "Couldn't save");
  actions["todo-toggle"] = async (button) => {
    const todo = plan.todos.find((item) => String(item.id) === button.dataset.id);
    if (!todo) return;
    try { Object.assign(todo, await send(`${base}/todos/${todo.id}`, "PATCH", { done: !todo.done })); paint(); } catch (error) { fail2(error); }
  };
  actions["check-toggle"] = async (button) => {
    const item = plan.checks.find((entry) => String(entry.id) === button.dataset.id);
    if (!item) return;
    try { Object.assign(item, await send(`${base}/checks/${item.id}`, "PATCH", { checked: !item.checked })); buzz(8); paint(); } catch (error) { fail2(error); }
  };
  actions["check-remove"] = async (button) => {
    try { await api(`${base}/checks/${button.dataset.id}`, { method: "DELETE" }); plan.checks = plan.checks.filter((item) => String(item.id) !== button.dataset.id); paint(); } catch (error) { fail2(error); }
  };
  actions["check-add"] = async () => {
    const input = document.getElementById("check-new");
    if (!input.value.trim()) return;
    try { plan.checks.push(await send(`${base}/checks`, "POST", { label: input.value })); paint(); } catch (error) { fail2(error); }
  };
  actions["todo-add"] = async () => {
    const input = document.getElementById("todo-new");
    if (!input.value.trim()) return;
    try { plan.todos.push(await send(`${base}/todos`, "POST", { title: input.value })); paint(); } catch (error) { fail2(error); }
  };
  actions["todo-edit"] = (button) => {
    const todo = plan.todos.find((item) => String(item.id) === button.dataset.id);
    if (!todo) return;
    openSheet(`<h2>Edit to-do</h2>
      <label>To-do <input id="todo-title" maxlength="200" value="${esc(todo.title)}"></label>
      <label>Details <textarea id="todo-detail" maxlength="2000">${esc(todo.detail)}</textarea></label>
      <button class="primary" type="button" data-action="todo-save" data-id="${todo.id}">Save</button>
      <button class="danger" type="button" data-action="todo-delete" data-id="${todo.id}">Delete</button>`);
  };
  actions["todo-save"] = async (button) => {
    const todo = plan.todos.find((item) => String(item.id) === button.dataset.id);
    if (!todo) return;
    try {
      Object.assign(todo, await send(`${base}/todos/${todo.id}`, "PATCH", { title: document.getElementById("todo-title").value, detail: document.getElementById("todo-detail").value }));
      closeSheet();
      paint();
    } catch (error) { fail2(error); }
  };
  actions["todo-delete"] = async (button) => {
    try { await api(`${base}/todos/${button.dataset.id}`, { method: "DELETE" }); plan.todos = plan.todos.filter((item) => String(item.id) !== button.dataset.id); closeSheet(); paint(); } catch (error) { fail2(error); }
  };
  actions["plan-delete"] = () => {
    openSheet(`<h2>Delete this plan?</h2><p class="muted">Its to-dos and checklist go with it. Range days you already logged stay.</p>
      <button class="danger" type="button" data-action="plan-delete-yes">Delete plan</button>
      <button class="ghost" type="button" data-action="close-sheet">Keep it</button>`);
  };
  actions["plan-delete-yes"] = async () => {
    try { await api(base, { method: "DELETE" }); closeSheet(); toast("Plan deleted"); location.hash = "#/more/guide/plans"; } catch (error) { fail2(error); }
  };
  paint();
}

async function renderMore(alive) {
  bar({ title: "More", tab: "more" });
  const [health, home] = await Promise.all([api("api/health"), api("api/dashboard")]);
  if (!alive()) return;
  main.innerHTML = `
    <section class="card kv"><span>Collection value</span><b>${money(home.total_value)}</b><span>Owned firearms</span><b>${num(home.firearm_count)}</b></section>
    <p class="muted">Serials, photos, and documents stay in this add-on's data folder. Version ${esc(health.version)}.</p>
    <section class="card appearance"><p class="eyebrow">Appearance</p><div class="chips" role="radiogroup" aria-label="Appearance">${THEMES.map(([key, label]) => `<button type="button" class="chip${currentTheme() === key ? " active" : ""}" role="radio" aria-checked="${currentTheme() === key}" data-action="set-theme" data-value="${key}">${label}</button>`).join("")}</div><p class="small muted">System follows your phone. Saved on this device.</p></section>
    <button class="primary" type="button" id="quick-export">Download full backup</button>
    <button class="row list-button f-ammo" type="button" data-href="#/more/ammo"><span class="grow"><span class="title">Ammo</span><span class="small muted">Inventory, low-stock alerts, range-day usage</span></span></button>
    <button class="row list-button" type="button" data-action="default-quick"><span class="grow"><span class="title">Range Mode quick buttons</span><span class="small muted">Default +1 / +5 / +10 / −1 buttons for every gun</span></span></button>
    <button class="row list-button f-range_guide" type="button" data-href="#/more/guide"><span class="grow"><span class="title">Range Guide</span><span class="small muted">Best practices, drills, and planned range days with a packing checklist</span></span></button>
    <button class="row list-button f-shot_timer" type="button" data-href="#/timer"><span class="grow"><span class="title">Shot timer</span><span class="small muted">Random start beep, par times, splits, drill scores and personal bests</span></span></button>
    <button class="row list-button f-wishlist" type="button" data-href="#/more/wishlist"><span class="grow"><span class="title">Wish list${home.wishlist_count ? ` <span class="count-pill">${num(home.wishlist_count)}</span>` : ""}</span><span class="small muted">Guns, optics, and gear you want, with links and target prices</span></span></button>
    <button class="row list-button" type="button" data-href="#/more/accessories"><span class="grow"><span class="title">Accessories</span><span class="small muted">Optics, lights, magazines, moved between guns</span></span></button>
    <button class="row list-button" type="button" data-href="#/more/locations"><span class="grow"><span class="title">Locations</span><span class="small muted">Safes, vehicles, loaned out</span></span></button>
    <button class="row list-button" type="button" data-href="#/more/licenses"><span class="grow"><span class="title">Licenses & documents</span><span class="small muted">Carry licenses, stamps, expiration</span></span></button>
    <button class="row list-button f-recall_watch" type="button" data-href="#/more/recalls"><span class="grow"><span class="title">Recall watch${home.recalls_new ? ` <span class="count-pill">${num(home.recalls_new)}</span>` : ""}</span><span class="small muted">Daily check of maker recall pages against the guns you own</span></span></button>
    <button class="row list-button" type="button" data-href="#/more/features"><span class="grow"><span class="title">Features</span><span class="small muted">Switch off what you do not use. Your data stays.</span></span></button>
    <button class="row list-button" type="button" data-href="#/more/security"><span class="grow"><span class="title">Privacy & PIN ${privacyOn ? `<span class="badge info">Privacy on</span>` : ""}</span><span class="small muted">Hide serials and values on screen, lock the app with a PIN</span></span></button>
    <button class="row list-button" type="button" data-href="#/more/report"><span class="grow"><span class="title">Insurance report</span><span class="small muted">Pick the guns and what to include, then download a PDF</span></span></button>
    <button class="row list-button" type="button" data-href="#/more/import"><span class="grow"><span class="title">Import from a spreadsheet</span><span class="small muted">CSV of firearms, with a preview before anything is saved</span></span></button>
    <button class="row list-button" type="button" data-href="#/more/backup"><span class="grow"><span class="title">Backup and restore</span><span class="small muted">Zip download and restore, printable HTML</span></span></button>
    <section class="card">
      <p>Home Assistant backups include everything under <span class="mono">/data</span>. The in-app zip is the copy you can keep somewhere else: the database plus every photo.</p>
    </section>
  `;
  actions["set-theme"] = (button) => {
    setTheme(button.dataset.value);
    document.querySelectorAll('[data-action="set-theme"]').forEach((chip) => {
      const on = chip === button;
      chip.classList.toggle("active", on);
      chip.setAttribute("aria-checked", String(on));
    });
  };
  actions["default-quick"] = async () => {
    const { buttons } = await api("api/settings/quick-buttons");
    quickButtonsSheet("api/settings/quick-buttons", buttons, true);
  };
  document.getElementById("quick-export").onclick = async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    button.textContent = "Preparing backup…";
    try {
      await download("api/export", `range-assistant-${todayISO()}.zip`);
      toast("Backup downloaded");
    } catch (error) { toast(error.message); }
    button.disabled = false;
    button.textContent = "Download full backup";
  };
}

async function renderAmmo(alive) {
  bar({ title: "Ammo", tab: "more", back: "#/more", action: `<button class="text-btn" type="button" data-href="#/more/ammo/new">Add</button>` });
  const lines = await api("api/ammo");
  if (!alive()) return;
  const total = lines.reduce((sum, line) => sum + Math.max(0, line.on_hand), 0);
  const value = lines.reduce((sum, line) => sum + (line.value || 0), 0);
  const low = lines.filter((line) => line.low_stock).length;
  main.innerHTML = `
    <section class="stats">
      <article class="stat"><b>${num(total)}</b><span>Rounds on hand</span></article>
      <article class="stat"><b>${low ? num(low) : "0"}</b><span>Low stock</span></article>
    </section>
    ${value ? `<p class="muted small">Inventory value ${money(value)}</p>` : ""}
    ${lines.length ? lines.map(ammoRow).join("") : `<p class="empty">No ammo yet. Add each caliber and load you keep, with a low-stock level if you want an alert.</p>`}
  `;
}

async function renderAmmoDetail(id, alive) {
  const line = await api("api/ammo/" + id);
  if (!alive()) return;
  bar({ title: line.label, tab: "more", back: "#/more/ammo", action: `<button class="text-btn" type="button" data-href="#/more/ammo/${id}/edit">Edit</button>` });
  const reasons = { initial: "Starting count", purchase: "Added", count: "Counted", adjust: "Adjusted", import: "Imported" };
  main.innerHTML = `
    <section class="card">
      <p class="eyebrow">On hand</p>
      <p class="rounds-value ${line.low_stock ? "warn-text" : ""}">${num(line.on_hand)}</p>
      ${line.low_stock_threshold != null ? meter(Math.min(line.on_hand, line.low_stock_threshold * 2), line.low_stock_threshold * 2) : ""}
      ${line.count_may_be_off ? `<p class="small muted">Count may be off: more rounds were logged than were added. Record a count to fix it.</p>` : ""}
      <p class="muted">${line.low_stock_threshold != null ? `Low-stock alert at ${num(line.low_stock_threshold)}` : "No low-stock alert set"} · ${num(line.rounds_used)} used at the range</p>
      ${line.low_stock ? `<span class="badge">Low stock</span>` : ""}
    </section>
    <div class="pair">
      <button class="primary" type="button" data-action="ammo-add">Add rounds</button>
      <button class="ghost" type="button" data-action="ammo-count" style="margin-bottom:12px">Record a count</button>
    </div>
    <section class="card kv">
      <span>Caliber</span><b>${esc(line.caliber || "—")}</b>
      <span>Brand</span><b>${esc(line.brand || "—")}</b>
      <span>Load</span><b>${esc(line.load || "—")}</b>
      <span>Cost</span><b>${line.cost_per_round != null ? money(line.cost_per_round) + " per round" : "—"}</b>
      <span>Value</span><b>${money(line.value)}</b>
      <span>Stored</span><b>${esc(line.location_name || "Unassigned")}</b>
    </section>
    ${line.notes ? `<section class="card notes">${esc(line.notes)}</section>` : ""}
    <h2 class="section-title">Used on range days</h2>
    ${line.range_days.length ? line.range_days.map((item) => `<button class="row list-button" type="button" data-href="#/range/${item.range_day_id}"><span class="grow"><span class="title">${esc(prettyDate(item.shot_date))} · ${num(item.rounds)} rounds</span><span class="small muted">${esc(item.firearm)}${item.location ? " · " + esc(item.location) : ""}</span></span></button>`).join("") : `<p class="muted">Pick this ammo on a range day and those rounds come off the count automatically. Edit or delete the range day and they go back.</p>`}
    <h2 class="section-title">History</h2>
    ${line.adjustments.length ? line.adjustments.map((item) => `<p class="small">${esc(prettyDate(item.created_at))}: ${esc(reasons[item.reason] || item.reason)} <b class="${item.delta < 0 ? "warn-text" : ""}">${item.delta > 0 ? "+" : ""}${num(item.delta)}</b>${item.notes ? " · " + esc(item.notes) : ""}</p>`).join("") : `<p class="muted">No changes yet.</p>`}
    <button class="danger" type="button" data-action="ammo-delete">Delete this ammo</button>
  `;
  const sheet = (mode) => {
    openSheet(`
      <h2>${mode === "add" ? "Add rounds" : "Record a count"}</h2>
      <form id="ammo-adjust">
        ${mode === "add"
          ? `<label>Rounds <input name="delta" inputmode="numeric" required placeholder="50"></label>
             <div class="chips">${[20, 50, 100, 250, 500, 1000].map((n) => `<button type="button" class="chip" data-action="fill" data-field="delta" data-value="${n}">+${n}</button>`).join("")}</div>
             <label class="small"><input type="checkbox" name="remove" style="width:auto"> Remove these rounds instead (gave away, lost, damaged)</label>`
          : `<label>Rounds you counted <input name="count" inputmode="numeric" required value="${line.on_hand}"></label>`}
        <label>Note <input name="notes" maxlength="500"></label>
        <p class="form-error" hidden></p>
        <button class="primary" type="submit">Save</button>
      </form>
    `);
    stashSubmit();
    actions.submit = async (form) => {
      const payload = { notes: form.notes.value };
      if (mode === "add") {
        const amount = parseInt(form.delta.value, 10);
        if (!amount || amount < 0) return fail(form, new Error("Enter a number of rounds"));
        payload.delta = form.remove.checked ? -amount : amount;
        payload.reason = form.remove.checked ? "adjust" : "purchase";
      } else payload.count = form.count.value;
      try {
        await send(`api/ammo/${id}/adjust`, "POST", payload);
        closeSheet();
        toast("Saved");
        render();
      } catch (error) { fail(form, error); }
    };
  };
  actions["ammo-add"] = () => sheet("add");
  actions["ammo-count"] = () => sheet("count");
  actions["ammo-delete"] = async () => {
    if (!confirm("Delete this ammo line and its history?")) return;
    try {
      await api("api/ammo/" + id, { method: "DELETE" });
      toast("Deleted");
      location.hash = "#/more/ammo";
    } catch (error) { toast(error.message); }
  };
}

async function renderAmmoForm(id, alive) {
  const [calibers, brands, loads, locations, existing] = await Promise.all([
    suggest("caliber"), suggest("ammo_brand"), suggest("ammo_load"), api("api/locations"),
    id ? api("api/ammo/" + id) : Promise.resolve(null),
  ]);
  if (!alive()) return;
  const key = id ? "ammo:" + id : "ammo:new";
  const draft = Drafts.load(key);
  const useDraft = draft && (!existing || draft.savedAt >= Date.parse(existing.updated_at || 0));
  const source = existing || {};
  bar({ title: id ? "Edit ammo" : "Add ammo", tab: "more", back: id ? `#/more/ammo/${id}` : "#/more/ammo" });
  main.innerHTML = `
    <form id="editor">
      <div class="banner" id="draft-banner" hidden>Draft restored <button type="button" data-action="discard-draft">Discard</button></div>
      <label>Caliber <input name="caliber" maxlength="80" value="${esc(source.caliber || "")}"></label>
      <div class="chips" id="caliber-chips"></div>
      <label>Brand <input name="brand" maxlength="80" value="${esc(source.brand || "")}"></label>
      <div class="chips" id="brand-chips"></div>
      <label>Load <input name="load" maxlength="120" placeholder="115gr FMJ" value="${esc(source.load || "")}"></label>
      <div class="chips" id="load-chips"></div>
      ${id ? "" : `<label>Rounds on hand now <input name="quantity" inputmode="numeric" placeholder="500"></label>`}
      <div class="pair">
        <label>Cost per round <input name="cost_per_round" inputmode="decimal" placeholder="0.30" value="${source.cost_per_round ?? ""}"></label>
        <label>Low-stock alert at <input name="low_stock_threshold" inputmode="numeric" placeholder="200" value="${source.low_stock_threshold ?? ""}"></label>
      </div>
      <label>Stored in
        <select name="location_id">
          <option value="">Unassigned</option>
          ${locations.map((loc) => `<option value="${loc.id}"${String(source.location_id) === String(loc.id) ? " selected" : ""}>${esc(loc.name)}</option>`).join("")}
        </select>
      </label>
      <label>Notes <textarea name="notes">${esc(source.notes || "")}</textarea></label>
      <div class="savebar">
        <p class="form-error" hidden></p>
        <button class="primary" type="submit">Save ammo</button>
      </div>
    </form>
  `;
  const form = document.getElementById("editor");
  if (useDraft) { writeForm(form, draft.values); document.getElementById("draft-banner").hidden = false; }
  const paint = () => {
    document.getElementById("caliber-chips").innerHTML = chipButtons("caliber", calibers, form.caliber.value);
    document.getElementById("brand-chips").innerHTML = chipButtons("brand", brands, form.brand.value);
    document.getElementById("load-chips").innerHTML = chipButtons("load", loads, form.load.value);
  };
  paint();
  armDraft(key, () => readForm(form));
  form.addEventListener("input", () => { paint(); flushDraft(); });
  actions["discard-draft"] = () => { Drafts.clear(key); flushDraft = null; render(); };
  actions.submit = async (current) => {
    const button = current.querySelector("[type=submit]");
    button.disabled = true;
    const payload = {
      caliber: current.caliber.value,
      brand: current.brand.value,
      load: current.load.value,
      cost_per_round: current.cost_per_round.value === "" ? null : current.cost_per_round.value,
      low_stock_threshold: current.low_stock_threshold.value === "" ? null : current.low_stock_threshold.value,
      location_id: current.location_id.value || null,
      notes: current.notes.value,
    };
    if (!id) payload.quantity = current.quantity.value || 0;
    try {
      const saved = await send(id ? "api/ammo/" + id : "api/ammo", id ? "PATCH" : "POST", payload);
      Drafts.clear(key);
      flushDraft = null;
      toast("Saved");
      location.hash = "#/more/ammo/" + saved.id;
    } catch (error) {
      fail(current, error);
      button.disabled = false;
    }
  };
}

function batteryBadge(item) {
  const state = item.battery;
  if (!state) return "";
  if (state.due) return `<span class="badge bad">Battery due</span>`;
  if (state.state === "soon") return `<span class="badge">Battery ${esc(state.text.toLowerCase())}</span>`;
  if (state.state === "unknown") return `<span class="badge info">Set battery date</span>`;
  return `<span class="badge ok">${esc(state.type)} ok</span>`;
}
function accessoryRow(item) {
  return `<button class="row list-button" type="button" data-href="#/more/accessories/${item.id}">
    <div class="ph thumb-sm ph-acc">${esc((item.kind || "AC").slice(0, 2).toUpperCase())}</div>
    <span class="grow">
      <span class="title">${esc(item.label)}${item.quantity > 1 ? ` <span class="muted">×${num(item.quantity)}</span>` : ""}</span>
      <span class="small muted">${esc(item.kind || "Accessory")} · ${esc(item.firearm_label || "Not attached")}</span>
      ${item.battery ? `<span class="badges">${batteryBadge(item)}</span>` : ""}
      ${item.serial ? `<span class="small mono">${esc(sv(item.serial))}</span>` : ""}
    </span>
    <span class="qty">${item.current_value != null ? money(item.current_value) : "—"}</span>
  </button>`;
}

async function renderAccessories(alive) {
  bar({ title: "Accessories", tab: "more", back: "#/more", action: `<button class="text-btn" type="button" data-href="#/more/accessories/new">Add</button>` });
  const items = await api("api/accessories");
  if (!alive()) return;
  const value = items.reduce((sum, item) => sum + (item.current_value || 0), 0);
  const loose = items.filter((item) => !item.firearm_id).length;
  const groups = new Map();
  items.forEach((item) => {
    const key = item.kind || "Other";
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(item);
  });
  main.innerHTML = `
    <section class="stats">
      <article class="stat"><b>${num(items.length)}</b><span>Items</span></article>
      <article class="stat"><b>${money(value)}</b><span>Value</span></article>
    </section>
    ${loose ? `<p class="muted small">${num(loose)} not attached to a firearm.</p>` : ""}
    ${items.length ? Array.from(groups.entries()).map(([kind, list]) => `<h2 class="section-title">${esc(kind)}</h2>${list.map(accessoryRow).join("")}`).join("") : `<p class="empty">No accessories yet. Add optics, lights, and magazines so their value and serials are on record.</p>`}
  `;
}

function batteryCard(item) {
  if (!feat("batteries")) return "";
  const state = item.battery;
  if (!state) {
    return `<section class="card battery-card"><p class="eyebrow">Battery</p><p class="muted">Not tracking a battery. Edit to add the type and when you last changed it.</p></section>`;
  }
  const tone = state.due ? "bad" : state.state === "soon" ? "" : state.state === "unknown" ? "info" : "ok";
  return `<section class="card battery-card${state.due ? " due" : ""}">
    <p class="eyebrow">Battery</p>
    <p class="title battery-line">${BATTERY_ICON}<span>${esc(state.type)} · every ${num(state.interval_months)} month${state.interval_months === 1 ? "" : "s"}</span> <span class="badge ${tone}">${esc(state.state === "unknown" ? "No date yet" : state.text)}</span></p>
    <p class="small muted">${state.changed_on ? `Last changed ${esc(prettyDate(state.changed_on))}` : "No change date yet"}${state.next_due ? ` · next ${esc(prettyDate(state.next_due))}` : ""}</p>
    <button class="primary" type="button" data-action="battery-changed">Changed battery today</button>
    <button class="ghost" type="button" data-action="battery-changed-on">Changed on another date</button>
    ${item.battery_history.length ? `<p class="eyebrow">Battery history</p>${item.battery_history.map((entry) => `<div class="row batt-hist"><span class="grow"><span class="title small">${esc(prettyDate(entry.changed_on))}${entry.battery_type ? " · " + esc(entry.battery_type) : ""}</span>${entry.notes ? `<span class="small muted">${esc(entry.notes)}</span>` : ""}</span><button type="button" class="ghost mini" data-action="battery-undo" data-id="${entry.id}" aria-label="Remove this entry">✕</button></div>`).join("")}` : ""}
  </section>`;
}

async function renderAccessoryDetail(id, alive) {
  const [item, guns] = await Promise.all([api("api/accessories/" + id), api("api/firearms")]);
  if (!alive()) return;
  bar({ title: item.label, tab: "more", back: "#/more/accessories", action: `<button class="text-btn" type="button" data-href="#/more/accessories/${id}/edit">Edit</button>` });
  main.innerHTML = `
    <section class="card">
      <p class="eyebrow">${esc(item.kind || "Accessory")}</p>
      <p class="title" style="font-size:20px">${esc(item.label)}${item.quantity > 1 ? ` ×${num(item.quantity)}` : ""}</p>
      <p class="muted">${item.firearm_id ? `On <button class="linkish" type="button" data-href="#/firearms/${item.firearm_id}">${esc(item.firearm_label)}</button>` : "Not attached to a firearm"}</p>
      <button class="primary" type="button" data-action="move-acc">${item.firearm_id ? "Move to another firearm" : "Attach to a firearm"}</button>
    </section>
    <section class="card kv">
      <span>Serial</span><b class="mono">${esc(sv(item.serial) || "—")}</b>
      <span>Quantity</span><b>${num(item.quantity)}</b>
      <span>Purchased</span><b>${esc(prettyDate(item.purchase_date))}</b>
      <span>Price</span><b>${money(item.purchase_price)}</b>
      <span>Value</span><b>${money(item.current_value)}</b>
    </section>
    ${batteryCard(item)}
    ${item.notes ? `<section class="card notes">${esc(item.notes)}</section>` : ""}
    <h2 class="section-title">History</h2>
    ${item.moves.length ? item.moves.map((move) => `<p class="small">${esc(prettyDate(move.moved_at))}: ${esc(move.from_label || "Not attached")} → ${esc(move.to_label || "Not attached")}${move.notes ? " · " + esc(move.notes) : ""}</p>`).join("") : `<p class="muted">No moves recorded.</p>`}
    <button class="danger" type="button" data-action="delete-acc">Delete accessory</button>
  `;
  actions["move-acc"] = () => {
    openSheet(`
      <h2>Move ${esc(item.label)}</h2>
      <form id="move-form">
        <label>To
          <select name="firearm_id">
            <option value="">Not attached (in storage)</option>
            ${guns.map((gun) => `<option value="${gun.id}"${gun.id === item.firearm_id ? " selected" : ""}>${esc(gun.make)} ${esc(gun.model)}</option>`).join("")}
          </select>
        </label>
        <label>Date <input type="date" name="moved_at" value="${todayISO()}"></label>
        <label>Note <input name="move_note" maxlength="200" placeholder="Swapped for the carry gun"></label>
        <p class="form-error" hidden></p>
        <button class="primary" type="submit">Move</button>
      </form>
    `);
    stashSubmit();
    actions.submit = async (form) => {
      try {
        await send("api/accessories/" + id, "PATCH", { firearm_id: form.firearm_id.value ? Number(form.firearm_id.value) : null, moved_at: form.moved_at.value, move_note: form.move_note.value });
        closeSheet();
        toast("Moved");
        render();
      } catch (error) { fail(form, error); }
    };
  };
  actions["battery-changed"] = async () => {
    try {
      await send(`api/accessories/${id}/battery-changed`, "POST", {});
      toast("Battery change logged");
      render();
    } catch (error) { toast(error.message); }
  };
  actions["battery-changed-on"] = () => {
    openSheet(`
      <h2>Battery changed</h2>
      <form id="batt-form">
        <label>Date <input type="date" name="changed_on" value="${todayISO()}"></label>
        <label>Note <input name="notes" maxlength="200" placeholder="New Duracell, torque stripe re-marked"></label>
        <p class="form-error" hidden></p>
        <button class="primary" type="submit">Log it</button>
      </form>
    `);
    stashSubmit();
    actions.submit = async (form) => {
      try {
        await send(`api/accessories/${id}/battery-changed`, "POST", { changed_on: form.changed_on.value, notes: form.notes.value });
        closeSheet();
        toast("Battery change logged");
        render();
      } catch (error) { fail(form, error); }
    };
  };
  actions["battery-undo"] = async (button) => {
    if (!confirm("Remove this battery entry?")) return;
    try {
      await api("api/battery-changes/" + button.dataset.id, { method: "DELETE" });
      toast("Removed");
      render();
    } catch (error) { toast(error.message); }
  };
  actions["delete-acc"] = async () => {
    if (!confirm("Delete this accessory and its history?")) return;
    await api("api/accessories/" + id, { method: "DELETE" });
    toast("Deleted");
    location.hash = "#/more/accessories";
  };
}

async function renderAccessoryForm(id, alive) {
  const preset = new URLSearchParams((location.hash.split("?")[1]) || "").get("firearm");
  const [guns, existing] = await Promise.all([api("api/firearms"), id ? api("api/accessories/" + id) : Promise.resolve(null)]);
  if (!alive()) return;
  const source = existing || { kind: "Optic", quantity: 1, firearm_id: preset ? Number(preset) : null };
  const back = id ? `#/more/accessories/${id}` : preset ? `#/firearms/${preset}` : "#/more/accessories";
  bar({ title: id ? "Edit accessory" : "Add accessory", tab: "more", back });
  main.innerHTML = `
    <form id="editor">
      <label>Kind <input name="kind" maxlength="40" value="${esc(source.kind || "")}"></label>
      <div class="chips" id="kind-chips"></div>
      <div class="pair">
        <label>Make <input name="make" maxlength="80" value="${esc(source.make || "")}"></label>
        <label>Model <input name="model" maxlength="80" value="${esc(source.model || "")}"></label>
      </div>
      <div class="pair">
        <label>Serial <input name="serial" maxlength="80" class="mono" value="${esc(source.serial || "")}"></label>
        <label>Quantity <input name="quantity" inputmode="numeric" value="${source.quantity ?? 1}"></label>
      </div>
      <label>On firearm
        <select name="firearm_id">
          <option value="">Not attached</option>
          ${guns.map((gun) => `<option value="${gun.id}"${String(source.firearm_id) === String(gun.id) ? " selected" : ""}>${esc(gun.make)} ${esc(gun.model)}</option>`).join("")}
        </select>
      </label>
      <div class="pair">
        <label>Purchased <input type="date" name="purchase_date" value="${esc(source.purchase_date || "")}"></label>
        <label>Price <input name="purchase_price" inputmode="decimal" value="${source.purchase_price ?? ""}"></label>
      </div>
      <label>Current value (total for the quantity) <input name="current_value" inputmode="decimal" value="${source.current_value ?? ""}"></label>
      <div class="f-batteries">
      <p class="eyebrow">Battery <span class="muted">(optics and lights)</span></p>
      <div class="pair">
        <label>Battery type
          <select name="battery_type">
            <option value="">No battery</option>
            ${BATTERY_TYPES.map((type) => `<option value="${type}"${source.battery_type === type ? " selected" : ""}>${type}</option>`).join("")}
          </select>
        </label>
        <label>Change every (months) <input name="battery_interval_months" inputmode="numeric" placeholder="12" value="${source.battery_interval_months ?? ""}"></label>
      </div>
      <label>Battery last changed <input type="date" name="battery_changed_on" value="${esc(source.battery_changed_on || "")}"></label>
      <p class="small muted" id="battery-hint"></p>
      </div>
      <label>Notes <textarea name="notes">${esc(source.notes || "")}</textarea></label>
      <div class="savebar">
        <p class="form-error" hidden></p>
        <button class="primary" type="submit">Save accessory</button>
      </div>
    </form>
  `;
  const form = document.getElementById("editor");
  const paint = () => { document.getElementById("kind-chips").innerHTML = chipButtons("kind", ACCESSORY_KINDS, form.kind.value); };
  const hint = () => {
    const wants = /optic|dot|sight|reflex|light|wml|laser/i.test(form.kind.value);
    document.getElementById("battery-hint").textContent = wants && !form.battery_type.value ? "Optics and lights usually run on a battery. Pick one to get a reminder (default every 12 months)." : "";
  };
  paint();
  hint();
  form.addEventListener("input", () => { paint(); hint(); });
  actions.submit = async (current) => {
    const button = current.querySelector("[type=submit]");
    button.disabled = true;
    const payload = {
      battery_type: current.battery_type.value,
      battery_changed_on: current.battery_changed_on.value || null,
      battery_interval_months: current.battery_interval_months.value === "" ? null : current.battery_interval_months.value,
      kind: current.kind.value,
      make: current.make.value,
      model: current.model.value,
      serial: current.serial.value,
      quantity: current.quantity.value || 1,
      firearm_id: current.firearm_id.value ? Number(current.firearm_id.value) : null,
      purchase_date: current.purchase_date.value || null,
      purchase_price: current.purchase_price.value === "" ? null : current.purchase_price.value,
      current_value: current.current_value.value === "" ? null : current.current_value.value,
      notes: current.notes.value,
    };
    try {
      const saved = await send(id ? "api/accessories/" + id : "api/accessories", id ? "PATCH" : "POST", payload);
      toast("Saved");
      location.hash = preset && !id ? "#/firearms/" + preset : "#/more/accessories/" + saved.id;
    } catch (error) {
      fail(current, error);
      button.disabled = false;
    }
  };
}

function whenText(iso) {
  if (!iso) return "Not yet";
  const date = new Date(iso);
  return isNaN(date) ? "Not yet" : date.toLocaleString([], { month: "short", day: "numeric", year: "numeric", hour: "numeric", minute: "2-digit" });
}
function sourceReason(error) {
  const code = /^HTTP (\d+)$/.exec(error || "");
  return code ? `the fetch got a ${code[1]}` : (error || "could not be read");
}
async function renderRecalls(alive) {
  bar({ title: "Recall watch", tab: "more", back: "#/more" });
  const data = await api("api/recalls");
  if (!alive()) return;
  const { status, hits } = data;
  const open = hits.filter((hit) => hit.status === "new");
  const closed = hits.filter((hit) => hit.status !== "new");
  const hitRow = (hit, resolved) => `<div class="row recall-row">
    <span class="grow">
      <span class="title">${esc(hit.firearm)}</span>
      <span class="small recall-title">${esc(hit.title)}</span>
      <span class="small muted">${esc(hit.source_name)} · first seen ${esc(prettyDate((hit.first_seen || "").slice(0, 10)))}${resolved ? ` · ${hit.status === "not_mine" ? "not my serial" : "dismissed"}` : ""}</span>
      ${resolved
        ? `<span class="recall-actions">${extLink(hit.url, "View notice", "btn mini")}<button type="button" class="ghost mini" data-action="recall-restore" data-id="${hit.id}">Restore</button></span>`
        : recallActions(hit)}
    </span>
  </div>`;
  main.innerHTML = `
    <section class="card">
      <p class="eyebrow">Last checked</p>
      <p class="title" id="recall-when">${esc(whenText(status.checked_at))}</p>
      <p class="small muted" id="recall-count">${status.checked_at ? `${num(status.ok_count)} of ${num(status.sources.length)} pages read${status.failed_count ? `, ${num(status.failed_count)} could not be read` : ""}.` : "Checked once a day, a couple of minutes after the add-on starts."}</p>
      <button class="primary" type="button" data-action="recall-check" id="recall-check">${status.running ? "Checking…" : "Check now"}</button>
      <p class="form-error" hidden></p>
    </section>
    <p class="small muted">Best effort. Firearms have no central recall list, so this reads each maker's own recall or safety page and looks for your make and model. A match only means the model is named on a notice, not that your serial is affected. The page is the authority; use <b>Not my serial</b> after you check it. Serial numbers never leave this add-on.</p>
    <h2 class="section-title">Possible recalls${open.length ? ` <span class="count-pill">${open.length}</span>` : ""}</h2>
    ${open.length ? open.map((hit) => hitRow(hit, false)).join("") : `<p class="empty">Nothing found for the guns you own.</p>`}
    ${closed.length ? `<h2 class="section-title">Dismissed</h2>${closed.map((hit) => hitRow(hit, true)).join("")}` : ""}
    <h2 class="section-title">Pages checked</h2>
    ${status.sources.map((source) => `<div class="row src-row"><span class="src-dot ${source.ok === true ? "ok" : source.ok === false ? "bad" : ""}" aria-hidden="true"></span><span class="grow">${extLink(source.url, `<span class="title small">${esc(source.name)}</span>`, "src-link")}<span class="small muted">${esc(source.host)}${source.ok === false ? " · " + esc(sourceReason(source.error)) : source.ok === true ? " · read" : " · not checked yet"}</span></span></div>`).join("")}
    ${data.no_page && data.no_page.length ? `<p class="small muted">No public recall page was found for: ${esc(data.no_page.join(", "))}. Their guns are only covered where the roundup pages above list them.</p>` : ""}
    <p class="small muted">Home Assistant notifications: set <span class="mono">recall_notify</span> in the add-on options, for example <span class="mono">notify.mobile_app_your_phone</span>. The message names the make, model and notice only.</p>
  `;
  bindRecallActions();
  const watch = async () => {
    for (let attempt = 0; attempt < 60; attempt++) {
      await new Promise((resolve) => setTimeout(resolve, 2000));
      if (!alive()) return;
      const next = await api("api/recalls");
      if (!next.status.running) { toast("Recall check finished"); render(); return; }
    }
    render();
  };
  actions["recall-check"] = async (button) => {
    button.disabled = true;
    button.textContent = "Checking…";
    try {
      await send("api/recalls/check", "POST", {});
      watch();
    } catch (error) { fail(button.closest("section"), error); button.disabled = false; button.textContent = "Check now"; }
  };
  if (status.running) watch();
}

function renderFeatureOff(id, tab) {
  const info = (FEATURE_INFO.find((item) => item.id === id) || { name: "This feature" });
  bar({ title: info.name, tab: tab || "more", back: "#/more" });
  main.innerHTML = `
    <section class="card feature-off">
      <p class="eyebrow">Turned off</p>
      <p class="title">${esc(info.name)} is off</p>
      <p class="muted">Nothing was deleted. Turn it back on and everything returns as you left it.</p>
      <button class="primary" type="button" data-href="#/more/features">Open Features</button>
    </section>`;
}

// Names and descriptions come from the server (api/features); this list only covers the "off" notice before they load.
let FEATURE_INFO = [
  { id: "wishlist", name: "Wish list" }, { id: "ammo", name: "Ammo tracking" }, { id: "recall_watch", name: "Recall watch" }, { id: "share_card", name: "Share card" },
];

async function renderFeatures(alive) {
  bar({ title: "Features", tab: "more", back: "#/more" });
  const data = await api("api/features");
  if (!alive()) return;
  FEATURE_INFO = data.features;
  applyFeatures(Object.fromEntries(data.features.map((item) => [item.id, item.enabled])));
  const offCount = data.features.filter((item) => !item.enabled).length;
  const row = (item) => `
    <button type="button" class="row list-button toggle-row feature-row${item.enabled ? "" : " is-off"}" role="switch" aria-checked="${item.enabled}" data-action="feature-toggle" data-id="${esc(item.id)}">
      <span class="grow">
        <span class="title">${esc(item.name)}</span>
        <span class="small muted">${esc(item.description)}</span>
        ${item.id === "recall_watch" && !data.recall_daily_check ? `<span class="small muted">The daily check is also off in the add-on options. Check now still works.</span>` : ""}
      </span>
      <span class="switch ${item.enabled ? "on" : ""}" aria-hidden="true"><i></i></span>
    </button>`;
  main.innerHTML = `
    <p class="muted feature-intro">Turn off what you do not use. A feature that is off disappears from the app and stops its background work. <b>Nothing is deleted</b>, and turning it back on restores everything.</p>
    <p class="small muted feature-count" id="feature-count">${offCount ? `${offCount} of ${data.features.length} off` : "Everything is on"}</p>
    ${data.groups.map((group) => `
      <h2 class="section-title">${esc(group)}</h2>
      ${data.features.filter((item) => item.group === group).map(row).join("")}`).join("")}
    <p class="small muted">The app PIN and your backups are not affected by these switches.</p>
  `;
  actions["feature-toggle"] = async (button) => {
    const id = button.dataset.id;
    const next = !feat(id);
    button.disabled = true;
    try {
      const result = await send("api/features", "PATCH", { [id]: next });
      applyFeatures(Object.fromEntries(result.features.map((item) => [item.id, item.enabled])));
      if (id === "privacy") await loadPrefs();
      button.classList.toggle("is-off", !next);
      button.setAttribute("aria-checked", String(next));
      button.querySelector(".switch").classList.toggle("on", next);
      const off = result.features.filter((item) => !item.enabled).length;
      document.getElementById("feature-count").textContent = off ? `${off} of ${result.features.length} off` : "Everything is on";
      toast(`${result.features.find((item) => item.id === id).name} ${next ? "on" : "off"}`);
    } catch (error) { toast(error.message); }
    button.disabled = false;
  };
}

// 1.7.0: one set of line icons for location kinds, drawn at the weight of the navigation icons.
const KIND_PATHS = {
  safe: `<rect x="3.5" y="4" width="17" height="14.5" rx="2"/><rect x="6.5" y="7" width="11" height="8.5" rx="1"/><circle cx="12" cy="11.25" r="2"/><path d="M12 9.25v-.9M12 13.25v.9M10 11.25h-.9M14 11.25h.9"/><path d="M7 18.5v1.5M17 18.5v1.5"/>`,
  lockbox: `<path d="M9 7.5V5.8A1.8 1.8 0 0 1 10.8 4h2.4A1.8 1.8 0 0 1 15 5.8v1.7"/><rect x="3" y="7.5" width="18" height="12" rx="2.4"/><path d="M3 12.5h18"/><rect x="9.8" y="10.4" width="4.4" height="4.2" rx="1.1" fill="currentColor" stroke="none"/><path d="M5.6 7.5v12M18.4 7.5v12" opacity=".4"/>`,
  cabinet: `<rect x="5" y="3.5" width="14" height="17" rx="1.8"/><path d="M12 3.5v17M9.6 10.5v3M14.4 10.5v3"/>`,
  vehicle: `<path d="M3 16v-3.4l2.1-4.7A1.6 1.6 0 0 1 6.6 7h10.8a1.6 1.6 0 0 1 1.5.9l2.1 4.7V16a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1z"/><path d="M5.2 12.4h13.6"/><circle cx="7.6" cy="17.4" r="1.9" fill="var(--card, #fff)"/><circle cx="16.4" cy="17.4" r="1.9" fill="var(--card, #fff)"/>`,
  bag: `<path d="M8.6 7.6V6a2 2 0 0 1 2-2h2.8a2 2 0 0 1 2 2v1.6"/><path d="M5.2 8h13.6l1.6 10.3a1.7 1.7 0 0 1-1.7 1.9H5.3a1.7 1.7 0 0 1-1.7-1.9z"/><path d="M4.4 12.6h15.2M10.4 12.6v1.8h3.2v-1.8"/>`,
  holster: `<path d="M7.8 4h6.6A1.6 1.6 0 0 1 16 5.6V9l-1.7 1.3v8.2a2 2 0 0 1-2 2h-.6a2 2 0 0 1-2-2v-8.2L8 9z"/><path d="M16 7h2.6M16 11h2.6"/><circle cx="12" cy="7.2" r=".9" fill="currentColor" stroke="none"/>`,
  other: `<path d="M12 21s6.6-5.5 6.6-11.1a6.6 6.6 0 1 0-13.2 0C5.4 15.5 12 21 12 21z"/><circle cx="12" cy="9.9" r="2.4"/>`,
};
function svgIcon(paths, cls) {
  return `<svg class="${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${paths}</svg>`;
}
const LOCATION_KINDS = [
  ["safe", "Safe", svgIcon(KIND_PATHS.safe, "kind-svg")],
  ["lockbox", "Lock box", svgIcon(KIND_PATHS.lockbox, "kind-svg")],
  ["cabinet", "Cabinet / closet", svgIcon(KIND_PATHS.cabinet, "kind-svg")],
  ["vehicle", "Vehicle", svgIcon(KIND_PATHS.vehicle, "kind-svg")],
  ["bag", "Bag", svgIcon(KIND_PATHS.bag, "kind-svg")],
  ["holster", "Holster / on-body", svgIcon(KIND_PATHS.holster, "kind-svg")],
  ["other", "Other", svgIcon(KIND_PATHS.other, "kind-svg")],
];
const KIND_PLURAL = { safe: "safes", lockbox: "lock boxes", cabinet: "cabinets", vehicle: "vehicles", bag: "bags", holster: "holsters", other: "other places" };
function kindIcon(kind) {
  const found = LOCATION_KINDS.find(([key]) => key === kind);
  return found ? found[2] : LOCATION_KINDS[LOCATION_KINDS.length - 1][2];
}
function kindLabel(kind) {
  const found = LOCATION_KINDS.find(([key]) => key === kind);
  return found ? found[1] : "Other";
}
// Containers that can carry a tracker tag in the location sheet.
const TRACKABLE_KINDS = ["bag", "lockbox", "safe"];
const TRACKER_TYPES = [["airtag", "AirTag"], ["tile", "Tile"], ["other", "Other tracker"]];
const TAG_PATHS = `<circle cx="12" cy="12" r="8.4"/><circle cx="12" cy="12" r="2.1" fill="currentColor" stroke="none"/><path d="M12 6.2v1.4"/>`;
function trackerIcon(item) {
  if (!feat("trackers") || !item || !item.tracker_name) return "";
  return `<span class="tracker-ico" title="${esc(labelOf(TRACKER_TYPES, item.tracker_type || "airtag"))}: ${esc(item.tracker_name)}">${svgIcon(TAG_PATHS, "tag-svg")}</span>`;
}
function trackerFields(source) {
  const kind = source.tracker_type || "airtag";
  // Hidden (not removed) when Trackers is off, so saving the form keeps the stored tag.
  return `
    <div class="f-trackers">
    <p class="eyebrow">Tracker <span class="muted">(optional)</span></p>
    <div class="pair">
      <label>Tag name <input name="tracker_name" maxlength="60" placeholder="Range bag" value="${esc(source.tracker_name || "")}"></label>
      <label>Type <select name="tracker_type">${TRACKER_TYPES.map(([key, label]) => `<option value="${key}"${kind === key ? " selected" : ""}>${label}</option>`).join("")}</select></label>
    </div>
    </div>`;
}
function findMyButton(item) {
  if (!feat("trackers") || !item || !item.tracker_name) return "";
  const kind = item.tracker_type || "airtag";
  if (kind === "tile") return `<p class="small muted tracker-note">${trackerIcon(item)} Tile “${esc(item.tracker_name)}”. Open the Tile app to find it.</p>`;
  return `
    <div class="findmy">
      <p class="small muted tracker-note">${trackerIcon(item)} ${esc(labelOf(TRACKER_TYPES, kind))} “${esc(item.tracker_name)}”</p>
      <a class="btn findmy-btn" href="findmy://" target="_blank" rel="noopener noreferrer" data-findmy>Open Find My</a>
      <a class="small findmy-alt" href="https://www.icloud.com/find" target="_blank" rel="noopener noreferrer">or open iCloud Find</a>
    </div>`;
}
function locationSheet(loc, locations) {
  const kind = loc ? loc.kind : "safe";
  const parents = locations.filter((item) => !loc || item.id !== loc.id);
  const trackerSource = loc || {};
  openSheet(`
    <h2>${loc ? "Edit location" : "Add location"}</h2>
    <form id="loc-form">
      <label>Name <input name="name" maxlength="100" required value="${esc(loc ? loc.name : "")}" placeholder="Range bag"></label>
      <input type="hidden" name="kind" value="${esc(kind)}">
      <p class="eyebrow">Kind</p>
      <div class="kind-grid">${LOCATION_KINDS.map(([key, label, icon]) => `<button type="button" class="kind-btn${key === kind ? " active" : ""}" data-action="pick-kind" data-value="${key}"><span class="kind-icon">${icon}</span>${esc(label)}</button>`).join("")}</div>
      <label>Inside <span class="muted">(optional, e.g. a bag in the truck)</span>
        <select name="parent_location_id">
          <option value="">Not inside anything</option>
          ${parents.map((item) => `<option value="${item.id}"${loc && loc.parent_location_id === item.id ? " selected" : ""}>${esc(item.name)} (${esc(kindLabel(item.kind))})</option>`).join("")}
        </select>
      </label>
      <div id="loc-tracker" class="f-trackers"${TRACKABLE_KINDS.includes(kind) ? "" : " hidden"}>
        ${trackerFields(trackerSource)}
        ${loc ? findMyButton(loc) : ""}
        <p class="small muted">Apple does not share AirTag locations with Home Assistant, so this only stores the tag's name. The button opens the Find My app.</p>
      </div>
      <p class="form-error" hidden></p>
      <button class="primary" type="submit">Save location</button>
    </form>
  `);
  stashSubmit();
  actions["pick-kind"] = (button) => {
    const form = document.getElementById("loc-form");
    form.kind.value = button.dataset.value;
    form.querySelectorAll(".kind-btn").forEach((chip) => chip.classList.toggle("active", chip === button));
    document.getElementById("loc-tracker").hidden = !TRACKABLE_KINDS.includes(button.dataset.value);
  };
  actions.submit = async (form) => {
    try {
      await send(loc ? "api/locations/" + loc.id : "api/locations", loc ? "PATCH" : "POST", {
        name: form.elements.name.value,
        kind: form.kind.value,
        parent_location_id: form.parent_location_id.value ? Number(form.parent_location_id.value) : null,
        tracker_name: TRACKABLE_KINDS.includes(form.kind.value) ? form.tracker_name.value : "",
        tracker_type: TRACKABLE_KINDS.includes(form.kind.value) ? form.tracker_type.value : "",
      });
      closeSheet();
      toast("Saved");
      render();
    } catch (error) { fail(form, error); }
  };
}

async function renderLocations(alive) {
  bar({ title: "Locations", tab: "more", back: "#/more", action: `<button class="text-btn" type="button" data-action="add-loc">Add</button>` });
  const locations = await api("api/locations");
  if (!alive()) return;
  const groups = LOCATION_KINDS.map(([key, label, icon]) => [key, label, icon, locations.filter((loc) => (loc.kind || "other") === key)]).filter((group) => group[3].length);
  main.innerHTML = `
    ${locations.length ? groups.map(([key, label, icon, items]) => `
      <h2 class="section-title kind-title">${icon} ${esc(label)}</h2>
      ${items.map((loc) => `
        <button class="row list-button" type="button" data-action="edit-loc" data-id="${loc.id}">
          <div class="ph thumb-sm kind-ph">${kindIcon(loc.kind)}</div>
          <span class="grow">
            <span class="title">${esc(loc.name)} ${trackerIcon(loc)}</span>
            <span class="small muted">${num(loc.gun_count)} ${loc.gun_count === 1 ? "firearm" : "firearms"}${loc.ammo_count && feat("ammo") ? ` · ${num(loc.ammo_count)} ammo` : ""}${loc.parent_name ? ` · inside ${esc(loc.parent_name)}` : ""}</span>
          </span>
          <span class="chev">›</span>
        </button>`).join("")}
    `).join("") : `<p class="empty">No locations yet. Add safes, vehicles, and bags.</p>`}
    <button class="primary" type="button" data-action="add-loc">Add location</button>
  `;
  actions["add-loc"] = () => locationSheet(null, locations);
  actions["edit-loc"] = (button) => {
    const loc = locations.find((item) => String(item.id) === button.dataset.id);
    locationSheet(loc, locations);
    const form = document.getElementById("loc-form");
    form.insertAdjacentHTML("beforeend", `<button class="danger" type="button" data-action="delete-loc" data-id="${loc.id}">Delete location</button>`);
  };
  actions["delete-loc"] = async (button) => {
    if (!confirm("Delete this location? It has to be empty.")) return;
    try {
      await api("api/locations/" + button.dataset.id, { method: "DELETE" });
      closeSheet();
      toast("Deleted");
      render();
    } catch (error) { toast(error.message); }
  };
}

async function renderLicenses(alive) {
  bar({ title: "Licenses", tab: "more", back: "#/more", action: `<button class="text-btn" type="button" data-href="#/more/licenses/new">Add</button>` });
  const items = await api("api/licenses");
  if (!alive()) return;
  main.innerHTML = items.length ? items.map((item) => {
    const when = !item.expiration_date ? "No expiration" : item.expired ? "Expired" : `${item.days_until_expiration} days left`;
    return `<button class="row list-button" type="button" data-href="#/more/licenses/${item.id}">
      <span class="grow">
        <span class="title">${esc(item.doc_type)} ${esc(item.issuing_state)}</span>
        <span class="small ${item.expiring_soon ? "warn-text" : "muted"}">${esc(when)}${item.holder_name ? " · " + esc(item.holder_name) : ""}</span>
        ${item.firearm_label ? `<span class="small muted">Linked to ${esc(item.firearm_label)}</span>` : ""}
      </span>
    </button>`;
  }).join("") : `<p class="empty">No licenses yet. Add a carry license, C&R, FFL, or tax stamp.</p>`;
}

async function renderLicense(id, alive) {
  const item = await api("api/licenses/" + id);
  if (!alive()) return;
  bar({
    title: `${item.doc_type} ${item.issuing_state}`.trim(),
    tab: "more",
    back: "#/more/licenses",
    action: `<button class="text-btn" type="button" data-href="#/more/licenses/${id}/edit">Edit</button>`,
  });
  const photo = (kind, label) => item.photos[kind]
    ? `<button type="button" data-action="zoom" data-url="${esc(u(item.photos[kind].url))}"><img alt="${esc(label)}" src="${esc(u(item.photos[kind].thumb_url))}"></button>`
    : `<button class="slot" type="button" data-action="lic-photo" data-kind="${kind}">Add ${esc(label)} photo</button>`;
  const when = !item.expiration_date ? "No expiration date" : item.expired ? `Expired ${prettyDate(item.expiration_date)}` : `Expires ${prettyDate(item.expiration_date)} · ${item.days_until_expiration} days`;
  main.innerHTML = `
    <section class="serial-card">
      <p class="serial-label">License number</p>
      <p class="serial-value">${item.license_number ? esc(sv(item.license_number)) : "Not recorded"}</p>
      <p class="${item.expiring_soon ? "warn-text" : "muted"}">${esc(when)}</p>
    </section>
    <section class="card kv">
      <span>Type</span><b>${esc(item.doc_type)}</b>
      <span>State</span><b>${esc(item.issuing_state || "—")}</b>
      <span>Holder</span><b>${esc(item.holder_name || "—")}</b>
      <span>Issued</span><b>${esc(prettyDate(item.issue_date))}</b>
      <span>Firearm</span><b>${item.firearm_id ? `<button class="linkish" type="button" data-href="#/firearms/${item.firearm_id}">${esc(item.firearm_label)}</button>` : "—"}</b>
    </section>
    ${item.notes ? `<section class="card">${esc(item.notes)}</section>` : ""}
    <div class="photo-grid">${photo("front", "front")}${photo("back", "back")}</div>
    <button class="danger" type="button" data-action="delete-lic">Delete</button>
  `;
  actions["lic-photo"] = (button) => {
    const kind = button.dataset.kind;
    openSheet(`<h2>${kind === "front" ? "Front" : "Back"} photo</h2>${photoButtons("lic")}`);
    bindFileInputs("lic", async (file) => {
      try {
        await upload(`api/licenses/${id}/photos`, file, { kind, caption: "" });
        closeSheet();
        toast("Photo saved");
        render();
      } catch (error) { toast(error.message); }
    });
  };
  actions["delete-lic"] = async () => {
    if (!confirm("Delete this license and its photos?")) return;
    await api("api/licenses/" + id, { method: "DELETE" });
    location.hash = "#/more/licenses";
  };
}

async function renderLicenseForm(id, alive) {
  const [types, guns, existing] = await Promise.all([
    suggest("license_type"),
    api("api/firearms"),
    id ? api("api/licenses/" + id) : Promise.resolve(null),
  ]);
  if (!alive()) return;
  const key = id ? "license:" + id : "license:new";
  const draft = Drafts.load(key);
  const useDraft = draft && (!existing || draft.savedAt >= Date.parse(existing.updated_at || 0));
  const source = existing || {};
  bar({ title: id ? "Edit license" : "Add license", tab: "more", back: id ? `#/more/licenses/${id}` : "#/more/licenses" });
  main.innerHTML = `
    <form id="editor">
      <div class="banner" id="draft-banner" hidden>Draft restored <button type="button" data-action="discard-draft">Discard</button></div>
      <label>Type <input name="doc_type" required maxlength="80" value="${esc(source.doc_type || "")}" placeholder="CCW"></label>
      <div class="chips" id="type-chips"></div>
      <label>Issuing state <input name="issuing_state" maxlength="40" value="${esc(source.issuing_state || "")}" placeholder="TX"></label>
      <label class="eyebrow">License number
        <input class="serial-input" name="license_number" maxlength="120" autocomplete="off" value="${esc(source.license_number || "")}">
      </label>
      <label>Holder <input name="holder_name" maxlength="120" value="${esc(source.holder_name || "")}"></label>
      <label>Issue date <input type="date" name="issue_date" value="${esc(source.issue_date || "")}"></label>
      <label>Expiration <input type="date" name="expiration_date" value="${esc(source.expiration_date || "")}"></label>
      <label>Linked firearm
        <select name="firearm_id">
          <option value="">None</option>
          ${guns.map((gun) => `<option value="${gun.id}"${String(source.firearm_id) === String(gun.id) ? " selected" : ""}>${esc(gun.make)} ${esc(gun.model)}${gun.serial ? " · " + esc(sv(gun.serial)) : ""}</option>`).join("")}
        </select>
      </label>
      <p class="small muted">Use this for a tax stamp or Form 4 that belongs to one firearm. The license number stays out of Home Assistant.</p>
      <label>Notes <textarea name="notes">${esc(source.notes || "")}</textarea></label>
      <div class="savebar">
        <p class="form-error" hidden></p>
        <button class="primary" type="submit">Save license</button>
      </div>
    </form>
  `;
  const form = document.getElementById("editor");
  if (useDraft) {
    writeForm(form, draft.values);
    document.getElementById("draft-banner").hidden = false;
  }
  const paint = () => { document.getElementById("type-chips").innerHTML = chipButtons("doc_type", types, form.doc_type.value); };
  paint();
  armDraft(key, () => readForm(form));
  form.addEventListener("input", () => { paint(); flushDraft(); });
  actions["discard-draft"] = () => { Drafts.clear(key); flushDraft = null; render(); };
  actions.submit = async (current) => {
    const button = current.querySelector("[type=submit]");
    button.disabled = true;
    const payload = {
      doc_type: current.doc_type.value,
      issuing_state: current.issuing_state.value,
      license_number: current.license_number.value,
      holder_name: current.holder_name.value,
      issue_date: current.issue_date.value || null,
      expiration_date: current.expiration_date.value || null,
      firearm_id: current.firearm_id.value || null,
      notes: current.notes.value,
    };
    try {
      const saved = await send(id ? "api/licenses/" + id : "api/licenses", id ? "PATCH" : "POST", payload);
      Drafts.clear(key);
      flushDraft = null;
      toast("Saved");
      location.hash = "#/more/licenses/" + saved.id;
    } catch (error) {
      fail(current, error);
      button.disabled = false;
    }
  };
}

function backupWhen(iso) {
  if (!iso) return "";
  const date = new Date(iso);
  return isNaN(date) ? "" : date.toLocaleString([], { month: "short", day: "numeric", year: "numeric", hour: "numeric", minute: "2-digit" });
}
const CAPTURE_SOURCES = { "pre-hook": "just before a Home Assistant backup", startup: "when the add-on started", shutdown: "when the add-on stopped", periodic: "by the regular refresh" };
const DOCS_BACKUPS_URL = "https://github.com/jerrit/ha-addon-range-assistant/blob/main/range_assistant/DOCS.md#keep-a-copy-off-this-machine";
function backupsCard(status) {
  const captured = backupWhen(status.last_captured_at);
  const exported = backupWhen(status.last_export_at);
  return `<section class="card backups-card">
    <p class="eyebrow">Backups</p>
    <p class="title backups-line"><span class="src-dot ${captured ? "ok" : ""}" aria-hidden="true"></span> Included in Home Assistant backups. Last captured: ${captured ? esc(captured) : "never"}</p>
    ${captured ? "" : `<p class="small muted">Tip: this fills in after the next Home Assistant backup that includes this add-on.</p>`}
    ${status.last_capture_stale ? `<p class="small warn-text">The last capture could not refresh its database copy, so the backup holds the copy from the time before.</p>` : ""}
    ${captured && CAPTURE_SOURCES[status.last_capture_source] ? `<p class="small muted backups-source">Copy made ${esc(CAPTURE_SOURCES[status.last_capture_source])}</p>` : ""}
    <p class="small muted">Last manual export: ${exported ? esc(exported) : "never"}</p>
    <p class="small backups-offsite">Tip: send Home Assistant backups to Google Drive or a NAS so a copy lives off this machine. ${extLink(DOCS_BACKUPS_URL, "How to set it up", "")}</p>
  </section>`;
}
async function renderBackup(alive) {
  bar({ title: "Backup", tab: "more", back: "#/more" });
  let status = null;
  try { status = await api("api/backups/status"); } catch (err) { status = null; }
  if (!alive()) return;
  main.innerHTML = `
    ${status ? backupsCard(status) : ""}
    <section class="card">
      <p>A full backup is a zip of the database and every photo, serial, license, and range day. Restoring replaces what is in the add-on now. A safety copy is written to <span class="mono">/data/backups</span> first.</p>
      <p>Home Assistant backups already include <span class="mono">/data</span>. Download a zip when you want a copy you can hold onto yourself.</p>
    </section>
    <button class="primary" type="button" id="export-again">Download full backup</button>
    <h2 class="section-title">Insurance / theft report</h2>
    <p class="muted">Includes photos, serials, locations, and license numbers. It is not sent to MQTT.</p>
    <button class="ghost" type="button" data-href="#/more/report">Choose guns and fields for a PDF</button>
    <button class="ghost" type="button" id="get-pdf">Download full PDF</button>
    <button class="ghost" type="button" id="get-html">Download printable HTML</button>
    <h2 class="section-title">Restore</h2>
    <form id="restore-form">
      <label>Backup zip <input name="file" type="file" accept=".zip,application/zip" required></label>
      <label class="small"><input type="checkbox" name="sure" style="width:auto"> I understand this replaces the current collection</label>
      <p class="form-error" hidden></p>
      <button class="danger" type="submit">Restore backup</button>
    </form>
  `;
  document.getElementById("export-again").onclick = () => download("api/export", `range-assistant-${todayISO()}.zip`).catch((error) => toast(error.message));
  document.getElementById("get-pdf").onclick = () => download("api/report.pdf", `range-assistant-${todayISO()}.pdf`).catch((error) => toast(error.message));
  document.getElementById("get-html").onclick = () => download("api/report.html", `range-assistant-${todayISO()}.html`).catch((error) => toast(error.message));
  actions.submit = async (form) => {
    if (!form.sure.checked) return fail(form, new Error("Confirm that restore replaces the current collection"));
    const file = form.file.files[0];
    if (!file) return fail(form, new Error("Choose a zip file"));
    const button = form.querySelector("[type=submit]");
    button.disabled = true;
    try {
      const result = await upload("api/import", file, {});
      toast(`Restored ${result.firearms} firearms`);
      location.hash = "#/";
    } catch (error) {
      fail(form, error);
      button.disabled = false;
    }
  };
}

/* ---------- Range Mode ---------- */
// Keep the screen awake in Range Mode (Screen Wake Lock). The choice is saved on this device.
// Browsers only allow it over HTTPS, and they drop the lock when the app is in the background,
// so it is asked for again whenever Range Mode is visible.
const Awake = {
  KEY: "ra_keep_awake",
  lock: null,
  active: false,
  supported: typeof navigator !== "undefined" && "wakeLock" in navigator && window.isSecureContext,
  wanted() { try { return localStorage.getItem(this.KEY) === "1"; } catch (err) { return false; } },
  set(on) {
    try { localStorage.setItem(this.KEY, on ? "1" : "0"); } catch (err) { /* private mode */ }
    this.sync(this.active);
  },
  async sync(active) {
    this.active = active;
    if (active && this.wanted() && this.supported && document.visibilityState === "visible") {
      if (!this.lock) {
        try {
          const lock = await navigator.wakeLock.request("screen");
          if (!this.active || !this.wanted()) { lock.release(); } else {
            this.lock = lock;
            lock.addEventListener("release", () => { if (this.lock === lock) this.lock = null; paintAwake(); });
          }
        } catch (err) { this.lock = null; }
      }
    } else if (this.lock) {
      const lock = this.lock;
      this.lock = null;
      try { await lock.release(); } catch (err) { /* already gone */ }
    }
    paintAwake();
  },
};
document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") Awake.sync(Awake.active); });
function paintAwake() {
  const button = document.getElementById("awake-toggle");
  if (!button) return;
  const on = Awake.wanted();
  button.setAttribute("aria-pressed", String(on));
  button.classList.toggle("on", on && !!Awake.lock);
  button.disabled = !Awake.supported;
  button.querySelector(".awake-text").textContent = !Awake.supported
    ? "Keep screen on isn't available here (needs HTTPS)"
    : on ? (Awake.lock ? "Screen stays on" : "Screen stays on (waiting)") : "Keep screen on";
}
const REDUCED_MOTION = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const SESSION_MILESTONES = [100, 250, 500, 1000];
const MALF_ICONS = { ftf: "FTF", fte: "FTE", double_feed: "DBL", light_strike: "LS", other: "?" };

const SVG_DEFS = `<svg width="0" height="0" style="position:absolute" aria-hidden="true"><defs>
  <linearGradient id="steel" x1="0" x2="1"><stop offset="0" stop-color="#2b313a"/><stop offset="0.45" stop-color="#4a5361"/><stop offset="0.55" stop-color="#3d4551"/><stop offset="1" stop-color="#20252c"/></linearGradient>
  <linearGradient id="brass" x1="0" x2="1"><stop offset="0" stop-color="#9c7424"/><stop offset="0.35" stop-color="#e6c56c"/><stop offset="0.6" stop-color="#c9a046"/><stop offset="1" stop-color="#8a6420"/></linearGradient>
  <linearGradient id="copper" x1="0" x2="1"><stop offset="0" stop-color="#7a3e1d"/><stop offset="0.4" stop-color="#d0875a"/><stop offset="0.65" stop-color="#b06a3d"/><stop offset="1" stop-color="#6b3418"/></linearGradient>
  <linearGradient id="brassH" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#8a6420"/><stop offset="0.3" stop-color="#ecd07a"/><stop offset="0.6" stop-color="#c9a046"/><stop offset="1" stop-color="#7d5a1c"/></linearGradient>
  <linearGradient id="copperH" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#6b3418"/><stop offset="0.3" stop-color="#d89064"/><stop offset="0.65" stop-color="#b06a3d"/><stop offset="1" stop-color="#5e2d14"/></linearGradient>
  <linearGradient id="polymer" x1="0" x2="1"><stop offset="0" stop-color="#202328"/><stop offset="0.55" stop-color="#363b42"/><stop offset="1" stop-color="#1c1f23"/></linearGradient>
  <linearGradient id="hull" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#7a1d17"/><stop offset="0.35" stop-color="#c2392c"/><stop offset="1" stop-color="#6a1712"/></linearGradient>
</defs></svg>`;
function ensureSvgDefs() {
  if (!document.getElementById("ra-svg-defs")) {
    const holder = document.createElement("div");
    holder.id = "ra-svg-defs";
    holder.innerHTML = SVG_DEFS;
    document.body.appendChild(holder);
  }
}

// Magazine silhouettes. Every icon shares one viewBox (64 × 132, bottom at
// y = 130), so mags in a row are drawn to the same scale: a 6 is visibly
// shorter than a 15, a 33-round stick nearly fills the tile. Side profile,
// front of the gun to the left. `render` comes from the server's resolver.
const MAG_VB_W = 56;
const MAG_VB_H = 112;
const MAG_FLOOR = 110;
const MAG_STYLE_LABELS = {
  auto: "Auto", double_stack: "Double-stack pistol", single_stack: "Single-stack / slim", extended: "Extended pistol",
  rifle_ar: "Rifle (AR, curved)", rifle_straight: "Rifle (straight)", drum: "Drum", shotgun: "Shotgun shells", revolver: "Revolver / speedloader",
};
const MAG_BASE_LABELS = { auto: "Auto", flush: "Flush", pinky: "Pinky extension", plus: "+ extension" };

function rowMagScale(mags) {
  // One scale per row, so a 15 is visibly shorter than a 17 and a 33 in the same row.
  return Math.max(MAG_VB_H, ...mags.map((m) => magHeight(m.render || fallbackRender(m.capacity)) + 4));
}
function magTile(gun, mag, vbH) {
  const r = mag.render || fallbackRender(mag.capacity);
  const tag = mag.label ? mag.label : r.extended ? (r.baseplate === "plus" ? `+${r.extra || 2}` : "EXT") : "";
  return `<button type="button" class="mag-btn" data-action="mag" data-gun="${gun.firearm_id}" data-n="${mag.capacity}" aria-label="Add a full ${mag.capacity}-round magazine${mag.label ? ` (${esc(mag.label)})` : ""}">${tag ? `<span class="mag-tag">${esc(tag)}</span>` : ""}<span class="mag-icon">${magSvg(mag, { vbH })}</span><span class="mag-cap">+${mag.capacity}</span></button>`;
}

function fallbackRender(capacity) {
  const cap = Math.max(1, Number(capacity) || 1);
  const style = cap >= 50 ? "drum" : cap >= 20 ? "rifle_ar" : cap <= 8 ? "single_stack" : "double_stack";
  return { style, slim: style === "single_stack", glock: false, extended: false, extra: 0, baseplate: "flush", body_rounds: cap, capacity: cap };
}

function topRound(cx, y, w, slim) {
  // A cartridge lying on the feed lips, bullet forward (left).
  const len = w - 2;
  const x = cx - len / 2;
  const h = slim ? 4.2 : 4.6;
  const nose = len * 0.34;
  return `<g class="m-top">
    <path d="M ${x + nose} ${y - h} L ${x + len - 1} ${y - h} Q ${x + len} ${y - h} ${x + len} ${y - h + 1} L ${x + len} ${y - 1} Q ${x + len} ${y} ${x + len - 1} ${y} L ${x + nose} ${y} Z" fill="url(#brassH)"/>
    <path d="M ${x + nose + 0.4} ${y - h} C ${x + nose * 0.35} ${y - h} ${x} ${y - h * 0.62} ${x} ${y - h / 2} C ${x} ${y - h * 0.38} ${x + nose * 0.35} ${y} ${x + nose + 0.4} ${y} Z" fill="url(#copperH)"/>
    <path d="M ${x + len - 2.2} ${y - h + 0.3} L ${x + len - 2.2} ${y - 0.3}" stroke="#6d521b" stroke-width="0.5"/>
  </g>`;
}

function witness(xBack, yTop, length, rounds, step, numbered) {
  // Numbered witness holes up the back edge, counted from the bottom.
  const marks = [];
  const pitch = length / Math.max(rounds, 1);
  for (let n = step; n <= rounds; n += step) marks.push(n);
  if (!marks.includes(rounds) && rounds - (marks[marks.length - 1] || 0) >= step / 2) marks.push(rounds);
  return marks.map((n) => {
    const cy = yTop + length - n * pitch + pitch * 0.5;
    return `<circle cx="${xBack}" cy="${cy.toFixed(1)}" r="1.25" class="m-hole"/>${numbered ? `<text x="${xBack - 2.6}" y="${(cy + 1.5).toFixed(1)}" text-anchor="end" class="m-wnum">${n}</text>` : ""}`;
  }).join("");
}

function pistolMag(r) {
  const slim = r.slim || r.style === "single_stack";
  const glock = r.glock;
  const w = slim ? 19 : 24;
  const perRound = slim ? 6.4 : 4.4;
  const baseH = r.baseplate === "plus" ? 6 + Math.min(4, Math.max(1, r.extra)) * 2.6 : r.baseplate === "pinky" ? 8.5 : 5.5;
  const body = (slim ? 22 : 22) + r.capacity * perRound;
  const cx = 33;
  const yBot = MAG_FLOOR - baseH;
  const yTop = yBot - body;
  const xb = cx + w / 2; // back edge (right)
  const xf = cx - w / 2; // front edge at the top
  const taper = glock ? 2.2 : 1.2; // front edge leans forward toward the bottom
  const rb = glock ? 3.4 : 1.6; // rounded back corner
  const bodyPath = `M ${xf + 2} ${yTop} L ${xb - rb} ${yTop} Q ${xb} ${yTop} ${xb} ${yTop + rb} L ${xb} ${yBot} L ${xf - taper} ${yBot} L ${xf} ${yTop + 3} Z`;
  const lips = `<path d="M ${xf + 1.2} ${yTop + 0.5} L ${xf + 3.2} ${yTop - 2.6} L ${xf + 6.5} ${yTop - 2.6} L ${xf + 6} ${yTop + 0.5} Z M ${xb - 1.4} ${yTop + 0.5} L ${xb - 3.4} ${yTop - 2.6} L ${xb - 7} ${yTop - 2.6} L ${xb - 6.5} ${yTop + 0.5} Z" class="m-lip"/>`;
  const seam = glock ? `<path d="M ${cx - 0.6} ${yTop + 3} L ${cx - 1.4} ${yBot - 0.5}" class="m-seam"/>` : `<path d="M ${cx - 3} ${yTop + 6} L ${cx - 3.6} ${yBot - 4}" class="m-rib"/>`;
  const step = slim ? (r.capacity > 8 ? 2 : 1) : r.capacity > 20 ? 5 : r.capacity > 12 ? 3 : 2;
  const holes = witness(xb - 2.8, yTop + 2, body - 4, r.capacity, step, true);
  // Baseplates: flush (Glock: flared with a forward lip), pinky hook, or a +N extension.
  const bx0 = xf - taper - (glock ? 2.6 : 1.2);
  const bx1 = xb + (glock ? 1.2 : 0.8);
  let base;
  if (r.baseplate === "plus") {
    const ext = baseH - 3.5;
    base = `<path d="M ${bx0 + 0.6} ${yBot} L ${bx1} ${yBot} L ${bx1} ${yBot + ext} Q ${bx1} ${yBot + ext + 1.2} ${bx1 - 1.2} ${yBot + ext + 1.2} L ${bx0 + 1.8} ${yBot + ext + 1.2} Q ${bx0 + 0.6} ${yBot + ext + 1.2} ${bx0 + 0.6} ${yBot + ext} Z" class="m-ext"/>
      ${Array.from({ length: Math.max(2, Math.round(ext / 2.2)) }, (_, i) => `<path d="M ${bx0 + 3} ${(yBot + 1.6 + i * 2.1).toFixed(1)} L ${bx1 - 2.5} ${(yBot + 1.6 + i * 2.1).toFixed(1)}" class="m-grip"/>`).join("")}
      <path d="M ${bx0 - 1.2} ${yBot + ext + 1.2} L ${bx1 + 0.4} ${yBot + ext + 1.2} L ${bx1 + 0.4} ${MAG_FLOOR - 0.4} L ${bx0 + 0.4} ${MAG_FLOOR - 0.4} Q ${bx0 - 1.6} ${MAG_FLOOR - 0.6} ${bx0 - 1.2} ${yBot + ext + 1.2} Z" class="m-base"/>
      <text x="${(bx0 + bx1) / 2}" y="${(yBot + ext * 0.62 + 1.4).toFixed(1)}" text-anchor="middle" class="m-extnum">+${r.extra || 2}</text>`;
  } else if (r.baseplate === "pinky") {
    base = `<path d="M ${bx0} ${yBot} L ${bx1} ${yBot} L ${bx1} ${yBot + 3.2} L ${bx0 + 7} ${yBot + 3.2} Q ${bx0 + 3} ${MAG_FLOOR + 0.4} ${bx0 - 2.2} ${MAG_FLOOR - 0.6} Q ${bx0 - 3.2} ${yBot + 5} ${bx0} ${yBot} Z" class="m-base"/>`;
  } else if (glock) {
    base = `<path d="M ${bx0 + 1.6} ${yBot} L ${bx1} ${yBot} L ${bx1} ${MAG_FLOOR - 0.6} Q ${bx1} ${MAG_FLOOR} ${bx1 - 0.8} ${MAG_FLOOR} L ${bx0 - 0.6} ${MAG_FLOOR} Q ${bx0 - 1.6} ${MAG_FLOOR} ${bx0 - 1.2} ${MAG_FLOOR - 1.6} L ${bx0} ${yBot + 1.6} Z" class="m-base"/>
      <path d="M ${bx0 + 1.6} ${yBot + 2.2} L ${bx1 - 1.2} ${yBot + 2.2}" class="m-grip"/>`;
  } else {
    base = `<rect x="${bx0}" y="${yBot}" width="${bx1 - bx0}" height="${baseH - 0.4}" rx="1" class="m-base"/>`;
  }
  const cls = glock ? "m-poly" : "m-body";
  return `${topRound(cx + 0.5, yTop - 1.6, w, slim)}<path d="${bodyPath}" class="${cls}"/>${glock ? `<path d="M ${xb - 1.1} ${yTop + rb} L ${xb - 1.1} ${yBot}" class="m-sheen"/>` : `<path d="M ${xf + 1.6} ${yTop + 4} L ${xf + 0.4 - taper * 0.8} ${yBot - 1}" class="m-sheen"/>`}${lips}${seam}${holes}${base}`;
}

function arMag(r) {
  const cap = r.capacity;
  const w = 25;
  const body = 34 + cap * 2.9;
  const yBot = MAG_FLOOR - 6;
  const yTop = yBot - body;
  const curve = Math.min(13, Math.max(0, (cap - 10) * 0.6));
  const xf = 22;
  const xb = xf + w;
  const midY = yTop + body * 0.42;
  const d = `M ${xf} ${yTop} L ${xb} ${yTop} L ${xb} ${midY} Q ${xb - curve * 0.25} ${yBot - body * 0.2} ${xb - curve} ${yBot} L ${xf - curve} ${yBot} Q ${xf - curve * 0.25} ${yBot - body * 0.2} ${xf} ${midY} Z`;
  const ribs = [];
  const ribCount = Math.max(2, Math.round(body / 16));
  for (let i = 0; i < ribCount; i++) {
    const y = yTop + body * 0.5 + i * ((body * 0.42) / ribCount);
    const t = (y - midY) / (yBot - midY);
    const shift = t > 0 ? curve * t * t : 0;
    ribs.push(`<path d="M ${(xf + 2 - shift).toFixed(1)} ${y.toFixed(1)} L ${(xb - 2 - shift).toFixed(1)} ${y.toFixed(1)}" class="m-pmag-rib"/>`);
  }
  const win = `<rect x="${xb - 6}" y="${yTop + 8}" width="3" height="${(body * 0.34).toFixed(1)}" rx="1.2" class="m-window"/>`;
  const texture = `<path d="M ${xf + 3} ${yTop + 6} L ${xb - 9} ${yTop + 6} M ${xf + 3} ${yTop + 9} L ${xb - 9} ${yTop + 9} M ${xf + 3} ${yTop + 12} L ${xb - 9} ${yTop + 12}" class="m-pmag-rib"/>`;
  const base = `<path d="M ${xf - curve - 2.5} ${yBot} L ${xb - curve + 1.5} ${yBot} L ${xb - curve + 1.5} ${MAG_FLOOR - 0.5} L ${xf - curve - 1.5} ${MAG_FLOOR - 0.5} Q ${xf - curve - 3.5} ${MAG_FLOOR - 1} ${xf - curve - 2.5} ${yBot} Z" class="m-base"/>`;
  const lips = `<path d="M ${xf + 1} ${yTop + 0.5} L ${xf + 3} ${yTop - 2.4} L ${xf + 7} ${yTop - 2.4} L ${xf + 6.5} ${yTop + 0.5} Z M ${xb - 1} ${yTop + 0.5} L ${xb - 3} ${yTop - 2.4} L ${xb - 7} ${yTop - 2.4} L ${xb - 6.5} ${yTop + 0.5} Z" class="m-lip"/>`;
  return `${topRound(xf + w / 2 + 1, yTop - 1.5, w + 4, false)}<path d="${d}" class="m-poly"/>${texture}${win}${ribs.join("")}${lips}${base}`;
}

function straightRifleMag(r) {
  const cap = r.capacity;
  const w = 24;
  const body = 28 + cap * 3.4;
  const yBot = MAG_FLOOR - 5;
  const yTop = yBot - body;
  const xf = 20;
  const xb = xf + w;
  return `${topRound(xf + w / 2, yTop - 1.5, w, false)}<rect x="${xf}" y="${yTop}" width="${w}" height="${body}" rx="1.2" class="m-body"/>
    <path d="M ${xf + 5} ${yTop + 5} L ${xf + 5} ${yBot - 4} M ${xf + 9} ${yTop + 5} L ${xf + 9} ${yBot - 4}" class="m-rib"/>
    ${witness(xb - 3, yTop + 2, body - 4, cap, cap > 20 ? 5 : cap > 10 ? 2 : 1, true)}
    <path d="M ${xf + 1.2} ${yTop + 0.5} L ${xf + 3.2} ${yTop - 2.4} L ${xf + 7} ${yTop - 2.4} L ${xf + 6.5} ${yTop + 0.5} Z M ${xb - 1.2} ${yTop + 0.5} L ${xb - 3.2} ${yTop - 2.4} L ${xb - 7} ${yTop - 2.4} L ${xb - 6.5} ${yTop + 0.5} Z" class="m-lip"/>
    <rect x="${xf - 1.5}" y="${yBot}" width="${w + 3}" height="${MAG_FLOOR - yBot - 0.5}" rx="1" class="m-base"/>`;
}

function drumMag(r) {
  const cap = r.capacity;
  const rad = Math.min(29, 15 + Math.min(cap, 100) * 0.14);
  const cx = 32;
  const cy = MAG_FLOOR - rad - 0.5;
  const tower = Math.max(14, 34 - rad * 0.5);
  const tx = cx - 6;
  const rings = [0.72, 0.46].map((k) => `<circle cx="${cx}" cy="${cy}" r="${(rad * k).toFixed(1)}" class="m-ring"/>`).join("");
  return `${topRound(tx + 6, cy - rad - tower + 2.5, 15, false)}
    <path d="M ${tx} ${cy - rad - tower + 4} L ${tx + 12} ${cy - rad - tower + 4} L ${tx + 13} ${cy - rad + 4} L ${tx - 1} ${cy - rad + 4} Z" class="m-poly"/>
    <circle cx="${cx}" cy="${cy}" r="${rad}" class="m-poly"/>
    <circle cx="${cx}" cy="${cy}" r="${rad - 2}" class="m-drumface"/>
    ${rings}
    <circle cx="${cx}" cy="${cy}" r="${(rad * 0.18).toFixed(1)}" class="m-base"/>
    <path d="M ${cx - rad * 0.18} ${cy} L ${cx + rad * 0.18} ${cy}" class="m-grip"/>`;
}

function shotgunShells(r) {
  const n = Math.min(r.capacity, 9);
  const h = 9.6;
  const w = 40;
  const x = 12;
  let out = "";
  for (let i = 0; i < n; i++) {
    const y = MAG_FLOOR - (i + 1) * (h + 0.8);
    out += `<g><rect x="${x}" y="${y}" width="${w * 0.72}" height="${h}" rx="1.6" class="m-hull"/>
      <rect x="${x + w * 0.72 - 0.5}" y="${y - 0.4}" width="${w * 0.28}" height="${h + 0.8}" rx="0.8" fill="url(#brassH)"/>
      <path d="M ${x + w * 0.72 + 2.5} ${y} L ${x + w * 0.72 + 2.5} ${y + h}" stroke="#6d521b" stroke-width="0.5"/>
      <path d="M ${x + 2} ${y + 2.4} L ${x + w * 0.66} ${y + 2.4}" class="m-hullsheen"/></g>`;
  }
  return out;
}

function revolverCylinder(r) {
  const n = Math.max(5, Math.min(r.capacity, 10));
  const rad = 25;
  const cx = 32;
  const cy = MAG_FLOOR - rad - 1;
  const ring = rad * 0.6;
  const cr = Math.min(6.4, (Math.PI * ring) / n - 1.4);
  let chambers = "";
  for (let i = 0; i < n; i++) {
    const a = (Math.PI * 2 * i) / n - Math.PI / 2;
    const x = cx + ring * Math.cos(a);
    const y = cy + ring * Math.sin(a);
    chambers += `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="${(cr + 1).toFixed(1)}" fill="url(#brass)"/><circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="${(cr * 0.42).toFixed(1)}" class="m-primer"/>`;
  }
  return `<circle cx="${cx}" cy="${cy}" r="${rad}" class="m-body"/><circle cx="${cx}" cy="${cy}" r="${rad - 2.5}" class="m-drumface"/>${chambers}<circle cx="${cx}" cy="${cy}" r="4" class="m-base"/>`;
}

function magHeight(r) {
  // Drawing height from the floor up, matching the geometry in the drawers.
  if (r.style === "rifle_ar") return 34 + r.capacity * 2.9 + 6 + 8;
  if (r.style === "rifle_straight") return 28 + r.capacity * 3.4 + 5 + 8;
  if (["drum", "shotgun", "revolver"].includes(r.style)) return MAG_VB_H - 4;
  const slim = r.slim || r.style === "single_stack";
  const baseH = r.baseplate === "plus" ? 6 + Math.min(4, Math.max(1, r.extra)) * 2.6 : r.baseplate === "pinky" ? 8.5 : 5.5;
  return 22 + r.capacity * (slim ? 6.4 : 4.4) + baseH + 8;
}

function magSvg(mag, opts = {}) {
  const r = typeof mag === "object" && mag && mag.render ? mag.render : typeof mag === "object" && mag && mag.style && mag.body_rounds ? mag : fallbackRender(typeof mag === "object" && mag ? mag.capacity : mag);
  const draw = r.style === "rifle_ar" ? arMag(r)
    : r.style === "rifle_straight" ? straightRifleMag(r)
    : r.style === "drum" ? drumMag(r)
    : r.style === "shotgun" ? shotgunShells(r)
    : r.style === "revolver" ? revolverCylinder(r)
    : pistolMag(r);
  const need = magHeight(r);
  const vbH = Math.max(MAG_VB_H, need + 4, opts.vbH || 0);
  const vbW = MAG_VB_W * (vbH / MAG_VB_H);
  const vb = `${(MAG_VB_W - vbW) / 2} ${MAG_VB_H - vbH} ${vbW} ${vbH}`;
  return `<svg class="mag-svg${r.glock ? " glock" : ""}" viewBox="${vb}" preserveAspectRatio="xMidYMax meet"${opts.size ? ` width="${opts.size * (MAG_VB_W / MAG_VB_H)}" height="${opts.size}"` : ""} aria-hidden="true" data-style="${r.style}"><g transform="translate(-4 0)">${draw}</g></svg>`;
}

function roundSvg(value) {
  // Proportioned cartridge: copper FMJ ogive, brass case with shading,
  // extractor groove and rim. The number sits under the icon, not on it.
  const neg = value < 0;
  return `<svg class="cart${neg ? " neg" : ""}" viewBox="0 0 20 62" width="20" height="62" aria-hidden="true">
    <path d="M 4 24 C 4 12 7.5 4 10 2 C 12.5 4 16 12 16 24 Z" class="c-bullet"/>
    <rect x="3.5" y="23.5" width="13" height="30" rx="0.8" class="c-case"/>
    <path d="M 3.5 24.5 L 16.5 24.5" class="c-line"/>
    <rect x="4.5" y="53.5" width="11" height="2.6" class="c-groove"/>
    <rect x="3" y="56" width="14" height="4.5" rx="0.6" class="c-rim"/>
  </svg>`;
}

const JAM_SVG = `<svg viewBox="0 0 24 24" width="28" height="28" fill="none" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
  <path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3.6 17.4a1.6 1.6 0 0 0 2.3 2.3l5.7-5.7a4 4 0 0 0 5.4-5.4l-2.5 2.5-2.1-.4-.4-2.1z"/>
</svg>`;

function buzz(ms = 12) {
  try { if (navigator.vibrate) navigator.vibrate(ms); } catch (err) { /* not supported */ }
}

function floatFx(button, text, negative) {
  if (REDUCED_MOTION || !button) return;
  const rect = button.getBoundingClientRect();
  const tag = document.createElement("div");
  tag.className = "fx-float" + (negative ? " neg" : "");
  tag.textContent = text;
  tag.style.left = `${rect.left + rect.width / 2}px`;
  tag.style.top = `${rect.top}px`;
  document.body.appendChild(tag);
  setTimeout(() => tag.remove(), 900);
  if (negative) return;
  const brass = document.createElement("div");
  brass.className = "fx-brass";
  brass.style.left = `${rect.left + rect.width / 2}px`;
  brass.style.top = `${rect.top + rect.height / 3}px`;
  brass.style.setProperty("--dx", `${(Math.random() > 0.5 ? 1 : -1) * (40 + Math.random() * 40)}px`);
  document.body.appendChild(brass);
  setTimeout(() => brass.remove(), 1000);
}

function rollCounter(el, value) {
  if (!el) return;
  const text = num(value);
  if (el.dataset.value === String(value)) return;
  const up = Number(value) >= Number(el.dataset.value || 0);
  el.dataset.value = String(value);
  if (REDUCED_MOTION) { el.textContent = text; return; }
  el.innerHTML = `<span class="odo ${up ? "up" : "down"}">${text}</span>`;
}

function elapsedLabel(startedAt) {
  const started = new Date(startedAt.replace(" ", "T"));
  const minutes = Math.max(0, Math.round((Date.now() - started.getTime()) / 60000));
  return minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
}

async function renderSessionStart(alive) {
  bar({ title: "Range Mode", tab: "range", back: "#/range" });
  const [active, guns, ammo, places, locations, loaners, planReply] = await Promise.all([api("api/sessions/active"), api("api/firearms"), api("api/ammo"), suggest("range_location"), api("api/locations"), feat("loaners") ? api("api/loaners").catch(() => []) : Promise.resolve([]), feat("range_guide") ? api("api/range-plans/today?today=" + todayISO()).catch(() => ({ plan: null })) : Promise.resolve({ plan: null })]);
  if (!alive()) return;
  if (active.session) { location.hash = "#/session"; return; }
  pageData.pick = pageData.pick || { chosen: {}, location: places[0] || "" };
  const pick = pageData.pick;
  const ammoFor = (gun) => ammo.filter((line) => line.caliber && gun.caliber && line.caliber.trim().toLowerCase() === gun.caliber.trim().toLowerCase());
  // Today's plan (or tomorrow's): preselect its guns once and show a compact card. Skipping it clears the link.
  const plan = pick.skipPlan ? null : planReply.plan;
  if (plan && pick.planId !== plan.id) {
    pick.planId = plan.id;
    if (plan.location) pick.location = plan.location;
    plan.guns.forEach((planGun) => {
      const known = guns.concat(loaners).find((gun) => gun.id === planGun.firearm_id);
      if (known && pick.chosen[known.id] === undefined) {
        const lots = ammoFor(known);
        pick.chosen[known.id] = lots.length === 1 ? lots[0].id : null;
      }
    });
  }
  const planCard = () => !plan ? "" : `<section class="plan-card">
      <p class="eyebrow">${plan.plan_date === todayISO() ? "Today's plan" : "Plan for " + esc(planDateLabel(plan.plan_date))}</p>
      ${plan.goals ? `<p class="plan-goals">${esc(plan.goals)}</p>` : ""}
      ${plan.todos.length ? plan.todos.map((todo) => `<div class="plan-row compact${todo.done ? " done" : ""}"><button class="plan-box" type="button" data-action="plan-todo" data-id="${todo.id}" aria-pressed="${todo.done}" aria-label="Done">${todo.done ? "✓" : ""}</button><span class="plan-text static"><b>${esc(todo.title)}</b></span></div>`).join("") : ""}
      <div class="plan-card-foot"><button class="linkish" type="button" data-href="#/more/guide/plans/${plan.id}">Checklist ${plan.checks.filter((item) => item.checked).length}/${plan.checks.length} packed ›</button><button class="linkish muted" type="button" data-action="plan-skip">Skip plan</button></div>
    </section>`;
  const paint = () => {
    const count = Object.keys(pick.chosen).length;
    main.innerHTML = `
      <section class="session-hero cold">
        <p class="eyebrow"><span class="cold-tag">COLD</span></p>
        <p class="hero-line">${count ? `${count} gun${count === 1 ? "" : "s"} on the line` : "Cold range. Pick your guns."}</p>
      </section>
      ${planCard()}
      <label>Range <input id="session-place" maxlength="200" value="${esc(pick.location)}" placeholder="Where are you shooting?"></label>
      <div class="chips">${places.slice(0, 6).map((place) => `<button type="button" class="chip${place === pick.location ? " active" : ""}" data-action="session-place" data-value="${esc(place)}">${esc(place)}</button>`).join("")}</div>
      <h2 class="section-title">Guns you brought</h2>
      ${(() => {
        const bags = locations.filter((loc) => loc.kind === "bag" && guns.some((gun) => gun.location_id === loc.id));
        return bags.length ? `<div class="chips bag-chips">${bags.map((bag) => `<button type="button" class="chip bag-chip" data-action="session-bag" data-id="${bag.id}">${kindIcon("bag")} ${esc(bag.name)} (${guns.filter((gun) => gun.location_id === bag.id).length})</button>`).join("")}</div>` : "";
      })()}
      ${guns.length ? guns.map((gun) => {
        const on = pick.chosen[gun.id] !== undefined;
        const lots = ammoFor(gun);
        return `<div class="pick-card${on ? " on" : ""}">
          <button type="button" class="pick-toggle" data-action="session-toggle" data-id="${gun.id}" aria-pressed="${on}">
            <span class="pick-check">${on ? "✓" : ""}</span>
            ${gun.cover_photo_id ? `<img class="thumb thumb-sm pick-thumb" alt="" src="${esc(u("api/photos/" + gun.cover_photo_id + "/thumb"))}">` : gunPlaceholder(gun, "thumb-sm pick-thumb")}
            <span class="grow"><span class="title">${esc(gun.make)} ${esc(gun.model)}</span><span class="small muted">${esc(gun.caliber || "Caliber not set")}</span></span>
          </button>
          ${on && ammo.length ? `<label class="small">Ammo lot <span class="muted">(optional)</span>
            <select data-session-ammo="${gun.id}">
              <option value="">Skip · not tracking</option>
              ${lots.map((line) => `<option value="${line.id}"${String(pick.chosen[gun.id] || "") === String(line.id) ? " selected" : ""}>${esc(line.label)} · ${num(line.on_hand)} on hand</option>`).join("")}
            </select>
            ${lots.length ? "" : `<span class="small muted">No ${esc(gun.caliber || "matching")} ammo in inventory.</span>`}
          </label>` : ""}
        </div>`;
      }).join("") : `<p class="empty">Add a firearm first.</p>`}
      ${loanerPickerBlock(loaners, (loaner) => pick.chosen[loaner.id] !== undefined, "session-toggle")}
      <div class="savebar"><p class="form-error" hidden></p><button class="primary hot-btn" type="button" data-action="session-go"${count ? "" : " disabled"}>Hot range! 🔥</button></div>
    `;
    markSave();
    document.getElementById("session-place").addEventListener("input", (event) => { pick.location = event.target.value; });
    main.querySelectorAll("[data-session-ammo]").forEach((select) => select.addEventListener("change", () => {
      pick.chosen[select.dataset.sessionAmmo] = select.value ? Number(select.value) : null;
    }));
  };
  actions["plan-todo"] = async (button) => {
    const todo = plan && plan.todos.find((item) => String(item.id) === button.dataset.id);
    if (!todo) return;
    try { Object.assign(todo, await send(`api/range-plans/${plan.id}/todos/${todo.id}`, "PATCH", { done: !todo.done })); paint(); } catch (error) { toast(error.message); }
  };
  actions["plan-skip"] = () => { pick.skipPlan = true; render(); };
  actions["session-place"] = (button) => { pick.location = button.dataset.value; paint(); };
  actions["session-bag"] = (button) => {
    guns.filter((gun) => String(gun.location_id) === button.dataset.id).forEach((gun) => {
      if (pick.chosen[gun.id] === undefined) {
        const lots = ammoFor(gun);
        pick.chosen[gun.id] = lots.length === 1 ? lots[0].id : null;
      }
    });
    buzz(15);
    paint();
  };
  actions["session-toggle"] = (button) => {
    const id = button.dataset.id;
    if (pick.chosen[id] !== undefined) delete pick.chosen[id];
    else {
      const gun = guns.find((item) => String(item.id) === id);
      const lots = gun ? ammoFor(gun) : [];
      pick.chosen[id] = lots.length === 1 ? lots[0].id : null;
    }
    buzz(8);
    paint();
  };
  actions["session-go"] = async (button) => {
    button.disabled = true;
    try {
      await send("api/sessions", "POST", {
        location: pick.location,
        plan_id: plan ? plan.id : undefined,
        guns: guns.concat(loaners).filter((gun) => pick.chosen[gun.id] !== undefined).map((gun) => ({ firearm_id: gun.id, ammo_id: pick.chosen[gun.id] })),
      });
      pageData.pick = null;
      buzz(30);
      location.hash = "#/session";
    } catch (error) {
      toast(error.message);
      button.disabled = false;
    }
  };
  paint();
}

/* Range Mode keeps every tap on this device first (offline.js), then syncs it. */
function liveStorage() {
  try {
    const probe = "ra-probe";
    window.localStorage.setItem(probe, "1");
    window.localStorage.removeItem(probe);
    return window.localStorage;
  } catch (err) {
    const mem = {};
    return { getItem: (k) => (k in mem ? mem[k] : null), setItem: (k, v) => { mem[k] = String(v); }, removeItem: (k) => { delete mem[k]; } };
  }
}
async function liveRequest(method, path, body) {
  const controller = typeof AbortController === "function" ? new AbortController() : null;
  const timer = controller ? setTimeout(() => controller.abort(), 12000) : null;
  try {
    const options = { method };
    if (controller) options.signal = controller.signal;
    if (body !== undefined) { options.headers = { "Content-Type": "application/json" }; options.body = JSON.stringify(body); }
    return await api(path, options);
  } finally {
    if (timer) clearTimeout(timer);
  }
}
const Live = RangeLive.create({ storage: liveStorage(), request: liveRequest, isOnline: () => navigator.onLine !== false });
const PlanQ = PlanTicks.create({ storage: liveStorage(), request: liveRequest, isOnline: () => navigator.onLine !== false });
const onSessionPage = () => /^#\/session\/?$/.test(location.hash);
Live.hooks.onEnded = (day) => {
  buzz(40);
  if (onSessionPage()) location.hash = `#/range/${day.id}?done`;
  else toast("Range day saved");
};
Live.hooks.onReject = (message) => toast(message);
Live.hooks.onGone = () => {
  toast("That session was already ended elsewhere");
  if (onSessionPage()) location.hash = "#/range";
};
window.addEventListener("online", () => { Live.onlineAgain(); PlanQ.onlineAgain(); });
window.addEventListener("offline", () => Live.reload());
window.addEventListener("storage", (event) => { if (event.key === Live.key) Live.reload(); });
document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") { if (Live.hasPending()) Live.onlineAgain(); if (PlanQ.pending()) PlanQ.onlineAgain(); } });
window.addEventListener("pageshow", () => { if (Live.hasPending()) Live.onlineAgain(); });

function syncLabel(st) {
  if (st.state === "saved") return "Saved";
  if (st.state === "saving") return "Saving…";
  if (!st.waiting) return "Offline: changes waiting";
  return `Offline: ${num(st.waiting)} tap${st.waiting === 1 ? "" : "s"} waiting`;
}
function combinedStatus() {
  // Ticks on the plan checklist count too: the pill says Offline while any of them waits for signal.
  const st = Live.status();
  const ticks = PlanQ.status();
  if (st.state === "saved" && ticks !== "saved") return { ...st, state: ticks, waiting: PlanQ.pending() };
  return st;
}
function paintSync() {
  const el = document.getElementById("sync-status");
  if (!el) return;
  const st = combinedStatus();
  let shown = st.state;
  // "Saving…" only shows if it lasts; a normal tap round-trips in a blink.
  if (st.state === "saving") {
    if (!paintSync.since) paintSync.since = Date.now();
    if (Date.now() - paintSync.since < 450) {
      shown = "saved";
      clearTimeout(paintSync.t);
      paintSync.t = setTimeout(paintSync, 470);
    }
  } else paintSync.since = 0;
  el.dataset.state = shown;
  el.querySelector("span").textContent = shown === "saved" && st.state !== "saved" ? "Saved" : syncLabel(st);
  const hint = document.getElementById("sync-hint");
  if (hint) {
    hint.hidden = !(st.state === "offline" && (st.ending || st.auth));
    hint.textContent = st.ending
      ? "Cease fire is recorded. The range day saves itself when you're back online."
      : "Sign-in expired. Reopen Range Assistant and your taps will sync.";
  }
  document.body.classList.toggle("session-ending", !!st.ending);
  const undo = document.getElementById("undo-btn");
  const end = document.querySelector('[data-action="session-end"]');
  if (st.ending) {
    if (undo) undo.disabled = true;
    if (end) { end.disabled = true; end.textContent = st.state === "offline" ? "Waiting for signal…" : "Saving…"; }
  }
}

/* The linked plan in live Range Mode: below the gun tiles, compact, so it is reached by scrolling. */
function paintSessionPlan() {
  const host = document.getElementById("session-plan");
  if (!host) return;
  const session = pageData.session;
  const plan = session && feat("range_guide") && session.plan ? PlanQ.apply(session.plan) : null;
  if (!plan) { host.innerHTML = ""; return; }
  const packed = plan.checks.filter((item) => item.checked).length;
  const done = plan.todos.filter((item) => item.done).length;
  const row = (kind, item, on) => `<button class="plan-row compact live-plan-row${on ? " done" : ""}" type="button" data-action="live-plan-tick" data-kind="${kind}" data-id="${item.id}" data-on="${on ? 1 : 0}" aria-pressed="${on}">
      <span class="plan-box">${on ? "✓" : ""}</span><span class="plan-text static">${esc(kind === "check" ? item.label : item.title)}</span></button>`;
  const signature = JSON.stringify([plan.id, plan.goals, plan.todos.map((t) => [t.id, t.done, t.title]), plan.checks.map((c) => [c.id, c.checked, c.label])]);
  if (host.dataset.sig === signature) return;
  const wasOpen = host.querySelector("details") ? host.querySelector("details").open : true;
  host.dataset.sig = signature;
  host.innerHTML = `<details class="live-plan"${wasOpen ? " open" : ""}>
    <summary><span class="gs-title">Plan${plan.location ? " · " + esc(plan.location) : ""}</span><span class="gs-count">${packed}/${plan.checks.length} packed${plan.todos.length ? ` · ${done}/${plan.todos.length} to-dos` : ""}</span></summary>
    ${plan.goals ? `<p class="live-plan-goals"><b>Goals:</b> ${esc(plan.goals)}</p>` : ""}
    ${plan.todos.length ? `<p class="eyebrow">Drills and to-dos</p>${plan.todos.map((todo) => row("todo", todo, todo.done)).join("")}` : ""}
    <p class="eyebrow">Packing checklist</p>
    ${plan.checks.length ? plan.checks.map((item) => row("check", item, item.checked)).join("") : `<p class="small muted">Nothing on the checklist.</p>`}
  </details>`;
}

async function renderSession(alive) {
  // The screen is drawn from the local copy. The server copy refreshes it when reachable.
  let session = null;
  let offline = false;
  if (Live.hasPending() && Live.state()) {
    session = Live.view();
    Live.flush();
  } else {
    try {
      const reply = await Live.serial(() => api("api/sessions/active"));
      if (!alive()) return;
      if (reply.session) { Live.adopt(reply.session); session = Live.view(); }
    } catch (error) {
      if (!(error.network || error.status >= 500) || !Live.state()) throw error;
      offline = true;
      session = Live.view();
    }
    if (!session && !offline) { Live.clear(); location.hash = "#/session/start"; return; }
  }
  if (!alive()) return;
  pageData.session = session;
  const sid = session.id;
  bar({ title: "Range Mode", tab: "range", back: "#/", action: `<button class="text-btn" type="button" data-action="session-menu">More</button>` });
  main.innerHTML = `
    <section class="session-hero hot">
      <div><p class="eyebrow"><span class="hot-tag">HOT</span><span id="session-elapsed" class="tnum">${esc(elapsedLabel(session.started_at))}</span></p>
      <p class="hero-line">${esc(session.location || "Range session")}</p>
      <p class="sync-pill" id="sync-status" data-state="saved" role="status" aria-live="polite"><i></i><span>Saved</span></p></div>
      <div class="hero-total"><b id="session-total" data-value="${session.total_rounds}">${num(session.total_rounds)}</b><span>rounds</span></div>
    </section>
    <p class="small muted sync-hint" id="sync-hint" hidden></p>
    <button class="awake-toggle" type="button" id="awake-toggle" data-action="session-awake" aria-pressed="false"><span class="switch" aria-hidden="true"><i></i></span><span class="awake-text">Keep screen on</span></button>
    <div id="session-guns"></div>
    <button class="ghost" type="button" data-action="session-add-gun">Add a gun</button>
    <button class="ghost f-shot_timer" type="button" data-href="#/timer">Shot timer</button>
    <div id="session-plan"></div>
    <div class="savebar session-bar">
      <button class="undo-btn" type="button" data-action="session-undo" id="undo-btn">↶ Undo</button>
      <button class="cease-btn" type="button" data-action="session-end">Cease fire</button>
    </div>
  `;
  markSave();
  PlanQ.use(sid);
  if (PlanQ.pending()) PlanQ.flush();
  paintSession(session, null);
  paintSessionPlan();
  paintSync();
  PlanQ.subscribe(() => { if (alive()) { paintSessionPlan(); paintSync(); } });
  const repaint = () => {
    const next = Live.view();
    if (!next) return;
    const prev = pageData.session;
    pageData.session = next;
    paintSession(next, prev);
    paintSessionPlan();
    paintSync();
  };
  const unsubscribe = Live.subscribe(() => {
    if (!alive()) { unsubscribe(); document.body.classList.remove("session-ending"); return; }
    repaint();
  });
  const timer = setInterval(() => {
    const el = document.getElementById("session-elapsed");
    if (!el || !alive()) { clearInterval(timer); return; }
    el.textContent = elapsedLabel(pageData.session.started_at);
  }, 30000);

  const tap = (button, payload, label) => {
    if (Live.status().ending) return;
    const gunId = Number(button.dataset.gun);
    const gun = pageData.session.guns.find((item) => item.firearm_id === gunId);
    if (payload.delta && gun && gun.rounds + payload.delta < 0) { toast("Already at zero"); return; }
    buzz(payload.delta < 0 ? 25 : 12);
    floatFx(button, label, payload.delta < 0);
    const before = pageData.session;
    // Saved on this device first; the screen updates from that copy, then the queue syncs it.
    Live.tap(pageData.session, { firearm_id: gunId, ...payload });
    celebrate(before, pageData.session);
  };
  actions["live-plan-tick"] = (button) => {
    const plan = pageData.session && pageData.session.plan;
    if (!plan) return;
    buzz(8);
    PlanQ.tick(plan.id, button.dataset.kind, Number(button.dataset.id), button.dataset.on !== "1");
  };
  actions["mag"] = (button) => tap(button, { delta: Number(button.dataset.n), source: "mag" }, `+${button.dataset.n}`);
  actions["quick"] = (button) => {
    const n = Number(button.dataset.n);
    tap(button, { delta: n }, `${n > 0 ? "+" : "−"}${Math.abs(n)}`);
  };
  actions["malf"] = (button) => {
    const gunId = Number(button.dataset.gun);
    const gun = pageData.session.guns.find((item) => item.firearm_id === gunId);
    openSheet(`
      <h2>Malfunction · ${esc(gun ? gun.label : "")}</h2>
      <form id="malf-form">
        <label>Note <span class="muted">(optional)</span> <input name="notes" maxlength="500" placeholder="Mag 3, cold weather, new ammo…"></label>
        <div class="malf-grid">
          ${Object.entries(session.malfunction_types).map(([key, label]) => `<button type="button" class="malf-type" data-action="malf-pick" data-type="${key}" data-gun="${gunId}"><b>${MALF_ICONS[key]}</b><span>${esc(label)}</span></button>`).join("")}
        </div>
      </form>
    `);
  };
  actions["malf-pick"] = (button) => {
    const form = document.getElementById("malf-form");
    const notes = form ? form.notes.value : "";
    closeSheet();
    const host = document.querySelector(`[data-action="malf"][data-gun="${button.dataset.gun}"]`);
    tap(host || button, { kind: "malfunction", type: button.dataset.type, notes }, MALF_ICONS[button.dataset.type]);
    toast("Malfunction logged");
  };
  actions["session-undo"] = () => {
    if (Live.status().ending) return;
    if (!Live.undo()) { toast("Nothing to undo"); return; }
    buzz(20);
    toast("Undone");
  };
  actions["session-ammo"] = (button) => {
    const gunId = Number(button.dataset.gun);
    const gun = pageData.session.guns.find((item) => item.firearm_id === gunId);
    api("api/ammo").then((lines) => {
      const lots = lines.filter((line) => line.caliber && gun.caliber && line.caliber.trim().toLowerCase() === gun.caliber.trim().toLowerCase());
      openSheet(`<h2>Ammo for ${esc(gun.label)}</h2>
        <button class="sheet-action" type="button" data-action="session-ammo-pick" data-gun="${gunId}" data-id="">Skip · not tracking</button>
        ${lots.map((line) => `<button class="sheet-action${line.id === gun.ammo_id ? " active" : ""}" type="button" data-action="session-ammo-pick" data-gun="${gunId}" data-id="${line.id}">${esc(line.label)}<br><span class="small muted">${num(line.on_hand)} on hand</span></button>`).join("") || `<p class="muted">No ${esc(gun.caliber || "")} ammo in inventory.</p>`}
        <p class="small muted">Optional. Switching applies to every round on this gun this session.</p>`);
    }).catch((error) => toast(error.network ? "Needs a connection. Try again when you're back online." : error.message));
  };
  actions["session-ammo-pick"] = (button) => {
    closeSheet();
    Live.serial(async () => {
      try {
        Live.adopt(await send(`api/sessions/${sid}/guns/${button.dataset.gun}`, "PATCH", { ammo_id: button.dataset.id ? Number(button.dataset.id) : null }));
      } catch (error) { toast(error.network ? "Needs a connection. Try again when you're back online." : error.message); }
    });
  };
  actions["session-add-gun"] = async () => {
    let guns, loaners = [];
    try {
      guns = await api("api/firearms");
      if (feat("loaners")) loaners = await api("api/loaners").catch(() => []);
    } catch (error) { toast(error.network ? "Needs a connection. Try again when you're back online." : error.message); return; }
    const taken = new Set(pageData.session.guns.map((gun) => gun.firearm_id));
    const choices = guns.filter((gun) => !taken.has(gun.id));
    const spare = loaners.filter((gun) => !taken.has(gun.id));
    if (!choices.length && !feat("loaners")) { toast("Every gun is already on the line"); return; }
    openSheet(`<h2>Add a gun</h2>${choices.map((gun) => `<button class="sheet-action" type="button" data-action="session-add-pick" data-id="${gun.id}">${esc(gun.make)} ${esc(gun.model)}<br><span class="small muted">${esc(gun.caliber || "")}</span></button>`).join("") || `<p class="muted">Every gun is already on the line.</p>`}${
      feat("loaners") ? `${spare.length ? `<h2 class="section-title loaner-title">Loaners</h2>${spare.map((gun) => `<button class="sheet-action" type="button" data-action="session-add-pick" data-id="${gun.id}">${esc(loanerName(gun))} ${notOwnedTag()}<br><span class="small muted">${esc(loanerOwnerLabel(gun))}${gun.caliber ? " · " + esc(gun.caliber) : ""}</span></button>`).join("")}` : ""}<button class="sheet-action loaner-add" type="button" data-action="loaner-quick" data-where="session">+ Loaner <span class="muted">· a buddy's gun</span></button>` : ""}`);
  };
  actions["session-add-pick"] = (button) => {
    closeSheet();
    Live.serial(async () => {
      try {
        Live.adopt(await send(`api/sessions/${sid}/guns`, "POST", { firearm_id: Number(button.dataset.id) }));
      } catch (error) { toast(error.network ? "Needs a connection. Try again when you're back online." : error.message); }
    });
  };
  actions["session-note"] = (button) => {
    const gunId = Number(button.dataset.gun);
    const gun = pageData.session.guns.find((item) => item.firearm_id === gunId);
    noteSheet(gunId, null, `Note · ${gun ? gun.label : ""}`, () => toast("Note saved to the gun"));
  };
  actions["session-awake"] = () => Awake.set(!Awake.wanted());
  paintAwake();
  actions["session-menu"] = () => {
    openSheet(`<h2>Session</h2>
      <button class="sheet-action" type="button" data-action="session-add-gun">Add a gun</button>
      <button class="sheet-action danger-text" type="button" data-action="session-discard">Discard session (nothing is saved)</button>`);
  };
  actions["session-discard"] = async () => {
    if (!confirm("Discard this session? Its taps are deleted and no range day is saved.")) return;
    try {
      await Live.serial(() => api(`api/sessions/${sid}`, { method: "DELETE" }));
    } catch (error) {
      toast(error.network ? "Discarding needs a connection. Your taps are safe on this device." : error.message);
      return;
    }
    Live.clear();
    closeSheet();
    toast("Session discarded");
    location.hash = "#/";
  };
  actions["session-end"] = async (button) => {
    const current = pageData.session;
    if (!current.total_rounds && !current.total_malfunctions) {
      toast("No rounds yet. Log some, or discard the session from More.");
      return;
    }
    if (!confirm(`Cease fire? Save ${num(current.total_rounds)} rounds as today's range day?`)) return;
    button.disabled = true;
    // Marks the session as ending on this device, then finishes as soon as every tap has synced.
    try { await Live.requestEnd(); } catch (error) { toast(error.message); button.disabled = false; }
    paintSync();
  };
}

function ammoLeft(gun) {
  return gun.ammo_count_off ? "0 left · count may be off" : `${num(gun.ammo_on_hand)} left`;
}
function paintSession(session, prev) {
  const host = document.getElementById("session-guns");
  if (!host) return;
  const undo = document.getElementById("undo-btn");
  if (undo) {
    const last = session.last_tap;
    undo.disabled = !last;
    undo.innerHTML = last
      ? `↶ Undo <small>${last.kind === "malfunction" ? "malfunction" : (last.delta > 0 ? "+" : "−") + Math.abs(last.delta)} · ${esc(last.label)}</small>`
      : "↶ Undo";
  }
  rollCounter(document.getElementById("session-total"), session.total_rounds);
  const sameShape = prev && prev.guns.length === session.guns.length && prev.guns.every((gun, index) => gun.firearm_id === session.guns[index].firearm_id && gun.ammo_id === session.guns[index].ammo_id && gun.magazines.length === session.guns[index].magazines.length);
  if (sameShape && host.children.length) {
    session.guns.forEach((gun) => {
      rollCounter(document.querySelector(`[data-counter="${gun.firearm_id}"]`), gun.rounds);
      const malf = document.querySelector(`[data-malf-count="${gun.firearm_id}"]`);
      if (malf) {
        malf.textContent = String(gun.malfunction_count);
        const host = malf.closest(".malf-btn");
        if (host) host.classList.toggle("has", gun.malfunction_count > 0);
      }
      const left = document.querySelector(`[data-ammo-left="${gun.firearm_id}"]`);
      if (left && gun.ammo_on_hand != null) left.textContent = ammoLeft(gun);
    });
    return;
  }
  host.innerHTML = session.guns.map((gun) => `
    <section class="gun-live">
      <header class="gun-live-head">
        <div class="grow">
          <p class="title">${esc(gun.label)}${gun.is_loaner ? ` <span class="loaner-chip">${esc(gun.loaner_label)}</span> ${notOwnedTag()}` : ""} <button type="button" class="note-mini" data-action="session-note" data-gun="${gun.firearm_id}" aria-label="Add a note to ${esc(gun.label)}">✎ note</button></p>
          <button type="button" class="ammo-line f-ammo" data-action="session-ammo" data-gun="${gun.firearm_id}">${gun.ammo_id ? `${esc(gun.ammo_label)} · <span data-ammo-left="${gun.firearm_id}">${ammoLeft(gun)}</span>` : `${esc(gun.caliber || "")}${gun.caliber ? " · " : ""}ammo not tracked`}</button>
        </div>
        <div class="live-count"><b data-counter="${gun.firearm_id}" data-value="${gun.rounds}">${num(gun.rounds)}</b><span>rounds</span></div>
      </header>
      ${gun.magazines.length ? `<div class="mag-row">${gun.magazines.map((mag) => magTile(gun, mag, rowMagScale(gun.magazines))).join("")}</div>`
        : `<p class="small muted">Add magazines on the gun's page to get one-tap mag buttons.</p>`}
      <div class="quick-row">
        ${gun.quick_buttons.map((n) => `<button type="button" class="quick-btn${n < 0 ? " neg" : ""}" data-action="quick" data-gun="${gun.firearm_id}" data-n="${n}" aria-label="${n > 0 ? "Add" : "Remove"} ${Math.abs(n)} round${Math.abs(n) === 1 ? "" : "s"}">${roundSvg(n)}<span class="q-num">${n > 0 ? "+" : "−"}${Math.abs(n)}</span></button>`).join("")}
        <button type="button" class="malf-btn f-malfunctions${gun.malfunction_count ? " has" : ""}" data-action="malf" data-gun="${gun.firearm_id}" aria-label="Log a malfunction">${JAM_SVG}<span><b class="q-num" data-malf-count="${gun.firearm_id}">${gun.malfunction_count}</b> malf</span></button>
      </div>
    </section>
  `).join("");
}

function celebrate(prev, next) {
  if (!prev) return;
  const hit = SESSION_MILESTONES.filter((mark) => prev.total_rounds < mark && next.total_rounds >= mark).pop();
  if (hit) { toast(hit >= 500 ? `🏆 ${num(hit)} rounds this session. Absolute unit.` : hit >= 250 ? `🔥 ${num(hit)} rounds this session!` : `🎯 ${num(hit)} rounds this session!`); buzz([20, 40, 20]); return; }
  next.guns.forEach((gun) => {
    const before = prev.guns.find((item) => item.firearm_id === gun.firearm_id);
    if (!before) return;
    const step = gun.lifetime_rounds >= 5000 ? 1000 : 500;
    const crossed = Math.floor(gun.lifetime_rounds / step) > Math.floor(before.lifetime_rounds / step) && gun.lifetime_rounds > before.lifetime_rounds;
    if (crossed) {
      toast(`🏅 ${gun.label} just passed ${num(Math.floor(gun.lifetime_rounds / step) * step)} lifetime rounds!`);
      buzz([20, 40, 20]);
    }
  });
}

/* Magazines and quick buttons on the firearm page */
function magSection(gun) {
  return `
    <h2 class="section-title">Magazines</h2>
    ${gun.magazines.length ? `<div class="mag-list">${gun.magazines.map((mag) => `<button type="button" class="mag-chip" data-action="edit-mag" data-id="${mag.id}"><span class="mag-chip-icon">${magSvg(mag, { vbH: rowMagScale(gun.magazines) })}</span><span><b>${mag.capacity}rd ×${num(mag.count)}</b><small>${esc(mag.label || (MAG_STYLE_LABELS[(mag.render || {}).style] || ""))}</small></span></button>`).join("")}</div>`
      : `<p class="muted">Add each mag type (capacity and how many you own). Range Mode turns them into one-tap +${"15"} buttons.</p>`}
    <div class="pair">
      <button class="ghost" type="button" data-action="add-mag">Add magazine</button>
      <button class="ghost" type="button" data-action="edit-quick">Quick buttons: ${gun.quick_buttons.map((n) => (n > 0 ? "+" : "−") + Math.abs(n)).join(" ")}</button>
    </div>
    ${gun.malfunction_count ? `<p class="small muted f-malfunctions">${num(gun.malfunction_count)} malfunction${gun.malfunction_count === 1 ? "" : "s"} logged in Range Mode.</p>` : ""}
  `;
}

function partRow(part) {
  const pct = part.interval_rounds ? Math.min(100, Math.round((part.rounds_on_part / part.interval_rounds) * 100)) : 0;
  return `<button type="button" class="row list-button part-row" data-action="edit-part" data-id="${part.id}">
    <span class="grow"><span class="title">${esc(part.name)} ${part.due ? `<span class="badge">Replace</span>` : ""}</span>
      <span class="small muted"><span class="tnum">${num(part.rounds_on_part)}</span>${part.interval_rounds ? ` of ${num(part.interval_rounds)}` : ""} rounds · since ${esc(prettyDate(part.installed_on))}${part.history.length > 1 ? ` · ${part.history.length - 1} replacement${part.history.length === 2 ? "" : "s"}` : ""}</span>
      ${part.interval_rounds ? `<span class="meter ${part.due ? "over" : ""}"><span style="width:${pct}%"></span></span>` : ""}
    </span><span class="chev">›</span></button>`;
}
function bindMaintenanceActions(gun) {
  actions["edit-cleaning"] = (button) => {
    const item = gun.cleanings.find((c) => String(c.id) === button.dataset.id);
    if (!item) return;
    openSheet(`
      <h2>Edit cleaning</h2>
      <form id="cleaning-form">
        <div class="pair">
          <label>Date <input type="date" name="cleaned_at" required value="${esc(item.cleaned_at.slice(0, 10))}"></label>
          <label>Time <input type="time" name="cleaned_time" value="${item.time_explicit ? esc(item.cleaned_at.slice(11, 16)) : ""}"></label>
        </div>
        <label>Notes <textarea name="notes">${esc(item.notes || "")}</textarea></label>
        <p class="form-error" hidden></p>
        <button class="primary" type="submit">Save cleaning</button>
        <button class="danger" type="button" data-action="delete-cleaning" data-id="${item.id}">Delete this cleaning</button>
      </form>`);
    stashSubmit();
    actions.submit = async (form) => {
      try {
        await send(`api/cleanings/${item.id}`, "PATCH", { cleaned_at: form.cleaned_at.value, cleaned_time: form.cleaned_time.value, notes: form.notes.value });
        closeSheet(); toast("Saved"); render();
      } catch (error) { fail(form, error); }
    };
  };
  actions["delete-cleaning"] = async (button) => {
    if (!confirm("Delete this cleaning? Rounds since cleaning will be recounted.")) return;
    await api(`api/cleanings/${button.dataset.id}`, { method: "DELETE" });
    closeSheet(); toast("Deleted"); render();
  };
  const partSheet = (part) => {
    openSheet(`
      <h2>${part ? esc(part.name) : "Add part"}</h2>
      <form id="part-form">
        <label>Part <input name="name" maxlength="80" required value="${esc(part ? part.name : "")}" placeholder="Recoil spring"></label>
        <div class="chips">${["Recoil spring", "Extractor", "Firing pin spring", "Magazine springs", "Barrel"].map((n) => `<button type="button" class="chip" data-action="fill" data-field="name" data-value="${n}">${n}</button>`).join("")}</div>
        <label>Replace every (rounds) <input name="interval_rounds" inputmode="numeric" placeholder="5000" value="${part && part.interval_rounds ? part.interval_rounds : ""}"></label>
        ${part ? "" : `<label>Rounds already on this part <input name="rounds_on_part" inputmode="numeric" placeholder="0 if it's new" value=""></label>
        <label>Installed on <input type="date" name="installed_on" value="${todayISO()}"></label>
        <p class="small muted">The gun is at ${num(gun.lifetime_rounds)} lifetime rounds${gun.lifetime_estimated ? " (est.)" : ""}. A new part starts at 0.</p>`}
        <label>Notes <textarea name="notes">${esc(part ? part.notes : "")}</textarea></label>
        <p class="form-error" hidden></p>
        <button class="primary" type="submit">${part ? "Save part" : "Add part"}</button>
        ${part ? `<button class="ghost" type="button" data-action="replace-part" data-id="${part.id}">Replaced it today</button>
          <p class="sum-label">History</p>
          ${part.history.map((h) => `<button type="button" class="row list-button" data-action="edit-install" data-id="${h.id}"><span class="grow"><span class="title">${h.current ? "Current · " : ""}${esc(prettyDate(h.installed_on))}</span><span class="small muted">At ${num(h.installed_at_rounds)} lifetime rounds · ${num(h.rounds_used)} rounds${h.current ? " so far" : " used"}${h.notes ? " · " + esc(h.notes) : ""}</span></span><span class="chev">›</span></button>`).join("")}
          <button class="danger" type="button" data-action="delete-maint-part" data-id="${part.id}">Delete this part and its history</button>` : ""}
      </form>`);
    stashSubmit();
    actions.submit = async (form) => {
      const payload = { name: form.name.value, interval_rounds: form.interval_rounds.value, notes: form.notes.value };
      if (!part) { payload.rounds_on_part = form.rounds_on_part.value; payload.installed_on = form.installed_on.value; }
      try {
        await send(part ? `api/parts/${part.id}` : `api/firearms/${gun.id}/parts`, part ? "PATCH" : "POST", payload);
        closeSheet(); toast("Saved"); render();
      } catch (error) { fail(form, error); }
    };
  };
  actions["add-maint-part"] = () => partSheet(null);
  actions["edit-part"] = (button) => partSheet(gun.parts.find((p) => String(p.id) === button.dataset.id));
  actions["replace-part"] = async (button) => {
    const note = prompt("Replaced. Add a note? (optional)", "") ;
    if (note === null) return;
    try { await send(`api/parts/${button.dataset.id}/replace`, "POST", { notes: note }); closeSheet(); toast("Replacement logged"); render(); }
    catch (error) { toast(error.message); }
  };
  actions["delete-maint-part"] = async (button) => {
    if (!confirm("Delete this part and its replacement history?")) return;
    await api(`api/parts/${button.dataset.id}`, { method: "DELETE" });
    closeSheet(); toast("Deleted"); render();
  };
  actions["edit-install"] = (button) => {
    const part = gun.parts.find((p) => p.history.some((h) => String(h.id) === button.dataset.id));
    const h = part && part.history.find((x) => String(x.id) === button.dataset.id);
    if (!h) return;
    openSheet(`
      <h2>${esc(part.name)}: install</h2>
      <form id="install-form">
        <div class="pair">
          <label>Date <input type="date" name="installed_on" required value="${esc(h.installed_on)}"></label>
          <label>At lifetime rounds <input name="installed_at_rounds" inputmode="numeric" value="${h.installed_at_rounds}"></label>
        </div>
        <label>Notes <input name="notes" maxlength="2000" value="${esc(h.notes || "")}"></label>
        <p class="form-error" hidden></p>
        <button class="primary" type="submit">Save</button>
        ${part.history.length > 1 ? `<button class="danger" type="button" data-action="delete-install" data-id="${h.id}">Delete this entry</button>` : ""}
      </form>`);
    stashSubmit();
    actions.submit = async (form) => {
      try { await send(`api/part-installs/${h.id}`, "PATCH", { installed_on: form.installed_on.value, installed_at_rounds: form.installed_at_rounds.value, notes: form.notes.value }); closeSheet(); toast("Saved"); render(); }
      catch (error) { fail(form, error); }
    };
  };
  actions["delete-install"] = async (button) => {
    if (!confirm("Delete this history entry?")) return;
    try { await api(`api/part-installs/${button.dataset.id}`, { method: "DELETE" }); closeSheet(); toast("Deleted"); render(); }
    catch (error) { toast(error.message); }
  };
}
function bindMagActions(gun) {
  const sheet = (mag) => {
    openSheet(`
      <h2>${mag ? "Edit magazine" : "Add magazine"}</h2>
      <form id="mag-form">
        <div class="chips">${[6, 7, 8, 10, 12, 15, 17, 20, 30].map((n) => `<button type="button" class="chip" data-action="fill" data-field="capacity" data-value="${n}">${n}rd</button>`).join("")}</div>
        <div class="pair">
          <label>Capacity <input name="capacity" inputmode="numeric" required value="${mag ? mag.capacity : ""}" placeholder="15"></label>
          <label>How many <input name="count" inputmode="numeric" value="${mag ? mag.count : 1}"></label>
        </div>
        <label>Label <span class="muted">(optional)</span> <input name="label" maxlength="60" value="${esc(mag ? mag.label : "")}" placeholder="OEM, extended, +2 base pad"></label>
        <div class="mag-style-row">
          <div class="mag-preview" id="mag-preview" aria-label="Icon preview">${magSvg(mag || 15)}</div>
          <div class="grow">
            <label>Style <select name="style">${Object.entries(MAG_STYLE_LABELS).map(([key, label]) => `<option value="${key}"${(mag ? mag.style : "auto") === key ? " selected" : ""}>${label}</option>`).join("")}</select></label>
            <label>Baseplate <select name="baseplate">${Object.entries(MAG_BASE_LABELS).map(([key, label]) => `<option value="${key}"${(mag ? mag.baseplate : "auto") === key ? " selected" : ""}>${label}</option>`).join("")}</select></label>
            <p class="small muted" id="mag-preview-note">${mag && mag.render ? esc(MAG_STYLE_LABELS[mag.render.style] || "") : "Auto picks from the gun and capacity."}</p>
          </div>
        </div>
        <p class="form-error" hidden></p>
        <button class="primary" type="submit">Save magazine</button>
        ${mag ? `<button class="danger" type="button" data-action="delete-mag" data-id="${mag.id}">Delete this magazine type</button>` : ""}
      </form>
    `);
    stashSubmit();
    const form = document.getElementById("mag-form");
    let previewTimer = null;
    let previewSeq = 0;
    const refresh = () => {
      clearTimeout(previewTimer);
      previewTimer = setTimeout(async () => {
        const seq = ++previewSeq;
        const capacity = parseInt(form.capacity.value, 10);
        if (!(capacity > 0)) return;
        try {
          const r = await api(`api/firearms/${gun.id}/magazine-preview?capacity=${capacity}&style=${encodeURIComponent(form.style.value)}&baseplate=${encodeURIComponent(form.baseplate.value)}`);
          if (seq !== previewSeq) return;
          document.getElementById("mag-preview").innerHTML = magSvg(r);
          document.getElementById("mag-preview-note").textContent = `${MAG_STYLE_LABELS[r.style] || r.style}${r.extended ? ` · extended${r.extra ? ` +${r.extra}` : ""}` : ""}`;
        } catch (error) { /* keep the last preview */ }
      }, 120);
    };
    form.addEventListener("input", refresh);
    form.addEventListener("change", refresh);
    form.addEventListener("click", (event) => { if (event.target.closest("[data-field]")) setTimeout(refresh, 0); });
    refresh();
    actions.submit = async (form) => {
      const payload = { capacity: form.capacity.value, count: form.count.value || 1, label: form.label.value, style: form.style.value, baseplate: form.baseplate.value };
      try {
        await send(mag ? `api/magazines/${mag.id}` : `api/firearms/${gun.id}/magazines`, mag ? "PATCH" : "POST", payload);
        closeSheet();
        toast("Saved");
        render();
      } catch (error) { fail(form, error); }
    };
  };
  actions["add-mag"] = () => sheet(null);
  actions["edit-mag"] = (button) => sheet(gun.magazines.find((mag) => String(mag.id) === button.dataset.id));
  actions["delete-mag"] = async (button) => {
    if (!confirm("Delete this magazine type?")) return;
    await api(`api/magazines/${button.dataset.id}`, { method: "DELETE" });
    closeSheet();
    toast("Deleted");
    render();
  };
  actions["edit-quick"] = () => quickButtonsSheet(`api/firearms/${gun.id}/quick-buttons`, gun.quick_buttons, gun.quick_buttons_custom);
}

function quickButtonsSheet(path, current, custom) {
  const global = path.includes("settings");
  openSheet(`
    <h2>${global ? "Default quick buttons" : "Quick buttons for this gun"}</h2>
    <form id="quick-form">
      <label>Buttons <input name="buttons" value="${esc(current.join(", "))}" placeholder="1, 5, 10, -1"></label>
      <p class="small muted">Whole numbers separated by commas, up to 8. Negative numbers take rounds back.${global ? " Guns without their own list use these." : ""}</p>
      <p class="form-error" hidden></p>
      <button class="primary" type="submit">Save</button>
      ${!global && custom ? `<button class="ghost" type="button" data-action="quick-reset">Use the default buttons</button>` : ""}
    </form>
  `);
  stashSubmit();
  actions.submit = async (form) => {
    const buttons = form.buttons.value.split(/[,\s]+/).filter(Boolean);
    try {
      await send(path, "PUT", { buttons });
      closeSheet();
      toast("Saved");
      render();
    } catch (error) { fail(form, error); }
  };
  actions["quick-reset"] = async () => {
    await send(path, "PUT", { buttons: null });
    closeSheet();
    toast("Using the default buttons");
    render();
  };
}

/* Notes on the firearm page */
function gunNotesView(gun) {
  return `<button type="button" class="card notes notes-tap${gun.notes ? "" : " empty-note"}" data-action="edit-gun-notes">${gun.notes ? esc(gun.notes) : "Tap to add notes"}</button>`;
}
function noteEntry(note) {
  return `<section class="card note-entry">
    <div class="note-head"><span class="eyebrow">${esc(prettyDate(note.noted_on))}</span>
      <span><button type="button" class="text-btn small" data-action="edit-note" data-id="${note.id}">Edit</button>
      <button type="button" class="text-btn small" data-action="note-photo" data-id="${note.id}">Photo</button></span></div>
    <p class="note-body">${esc(note.body)}</p>
    ${note.photos.length ? `<div class="photo-grid">${note.photos.map((photo) => `<button type="button" data-action="zoom" data-url="${esc(u(photo.url))}"><img alt="Note photo" src="${esc(u(photo.thumb_url))}"></button>`).join("")}</div>` : ""}
  </section>`;
}
function noteSheet(firearmId, note, title, after) {
  openSheet(`
    <h2>${esc(title)}</h2>
    <form id="note-form">
      <label>Date <input type="date" name="noted_on" value="${esc(note ? note.noted_on : todayISO())}"></label>
      <label>Note <textarea name="body" rows="5" required placeholder="Swapped the recoil spring, groups opened up at 15 yd…">${esc(note ? note.body : "")}</textarea></label>
      <p class="form-error" hidden></p>
      <button class="primary" type="submit">Save note</button>
      ${note ? `<button class="danger" type="button" data-action="delete-note" data-id="${note.id}">Delete note</button>` : ""}
    </form>
  `);
  stashSubmit();
  setTimeout(() => { const area = document.querySelector("#note-form textarea"); if (area) area.focus(); }, 50);
  const previous = actions.submit;
  actions.submit = async (form) => {
    if (form.id !== "note-form") return previous && previous(form);
    try {
      await send(note ? `api/notes/${note.id}` : `api/firearms/${firearmId}/notes`, note ? "PATCH" : "POST", { noted_on: form.noted_on.value, body: form.body.value });
      closeSheet();
      actions.submit = previous;
      if (after) after(); else { toast("Saved"); render(); }
    } catch (error) { fail(form, error); }
  };
}
function bindNoteActions(gun) {
  actions["edit-gun-notes"] = () => {
    const host = document.getElementById("gun-notes");
    host.innerHTML = `<form id="gun-notes-form" class="card">
      <textarea name="notes" rows="5" placeholder="Anything about this gun">${esc(gun.notes || "")}</textarea>
      <div class="pair"><button class="primary" type="submit">Save</button><button class="ghost" type="button" data-action="cancel-gun-notes">Cancel</button></div>
    </form>`;
    const area = host.querySelector("textarea");
    area.focus();
    const previous = actions.submit;
    actions.submit = async (form) => {
      if (form.id !== "gun-notes-form") return previous && previous(form);
      try {
        const saved = await send(`api/firearms/${gun.id}`, "PATCH", { notes: form.notes.value });
        gun.notes = saved.notes;
        host.innerHTML = gunNotesView(gun);
        actions.submit = previous;
        toast("Notes saved");
      } catch (error) { toast(error.message); }
    };
  };
  actions["cancel-gun-notes"] = () => { document.getElementById("gun-notes").innerHTML = gunNotesView(gun); };
  actions["add-note"] = () => noteSheet(gun.id, null, "Add note");
  actions["edit-note"] = (button) => noteSheet(gun.id, gun.note_log.find((note) => String(note.id) === button.dataset.id), "Edit note");
  actions["delete-note"] = async (button) => {
    if (!confirm("Delete this note and its photos?")) return;
    await api(`api/notes/${button.dataset.id}`, { method: "DELETE" });
    closeSheet();
    toast("Deleted");
    render();
  };
  actions["note-photo"] = (button) => {
    openSheet(`<h2>Photo for this note</h2>${photoButtons("note")}`);
    bindFileInputs("note", async (file) => {
      try {
        await upload(`api/notes/${button.dataset.id}/photos`, file, { caption: "" });
        closeSheet();
        toast("Photo saved");
        render();
      } catch (error) { toast(error.message); }
    });
  };
}

document.body.addEventListener("click", (event) => {
  const link = event.target.closest("[data-href]");
  if (link) {
    event.preventDefault();
    if (flushDraft) flushDraft();
    closeSheet();
    location.hash = link.dataset.href;
    return;
  }
  const button = event.target.closest("[data-action]");
  if (!button) return;
  const name = button.dataset.action;
  if (name === "close-sheet") {
    if (event.target.closest("img")) return;
    closeSheet();
    return;
  }
  if (name === "open-create") { openCreateSheet(); return; }
  if (name === "start-photo") { openPhotoSheet(); return; }
  if (name === "start-cleaning") { openCleaningSheet(); return; }
  if (name === "zoom") { openLightbox(button.dataset.url); return; }
  if (name === "fill") {
    const form = button.closest("form") || document.getElementById("editor");
    const field = form && form.elements[button.dataset.field];
    if (field) {
      field.value = button.dataset.value;
      field.dispatchEvent(new Event("input", { bubbles: true }));
    }
    return;
  }
  if (actions[name]) {
    event.preventDefault();
    actions[name](button, event);
  }
});
// "Open Find My": the findmy:// link opens the app on iOS and macOS. Where nothing opens, fall back to iCloud Find.
document.body.addEventListener("click", (event) => {
  if (!event.target.closest("[data-findmy]")) return;
  let left = false;
  const mark = () => { left = true; };
  window.addEventListener("pagehide", mark, { once: true });
  window.addEventListener("blur", mark, { once: true });
  document.addEventListener("visibilitychange", () => { if (document.hidden) left = true; }, { once: true });
  setTimeout(() => {
    if (left || document.hidden) return;
    toast("Find My did not open. Opening iCloud Find…");
    window.open("https://www.icloud.com/find", "_blank", "noopener,noreferrer");
  }, 1800);
});
document.body.addEventListener("submit", (event) => {
  if (!(event.target instanceof HTMLFormElement)) return;
  event.preventDefault();
  if (actions.submit) actions.submit(event.target);
});
document.body.addEventListener("pointerdown", (event) => {
  const button = event.target.closest("[data-step]");
  if (!button) return;
  event.preventDefault();
  const delta = Number(button.dataset.step);
  const index = Number(button.dataset.index);
  const apply = () => {
    const input = document.querySelector(`[data-rounds="${index}"]`);
    if (!input || !pageData.guns || !pageData.guns[index]) return;
    const next = Math.max(0, (parseInt(input.value, 10) || 0) + delta);
    input.value = String(next);
    pageData.guns[index].rounds = next;
    if (pageData.day) queueRoundSave();
    else if (flushDraft) flushDraft();
  };
  apply();
  stopRepeat();
  repeat = { arm: setTimeout(() => { repeat.tick = setInterval(apply, 80); }, 350) };
});
document.addEventListener("pointerup", stopRepeat);
document.addEventListener("pointercancel", stopRepeat);
document.body.addEventListener("change", (event) => {
  const picker = event.target.closest("[data-ammo]");
  if (picker && pageData.guns) {
    const gun = pageData.guns[Number(picker.dataset.ammo)];
    if (gun) gun.ammo_id = picker.value ? Number(picker.value) : null;
    if (flushDraft) flushDraft();
    return;
  }
  const input = event.target.closest("[data-rounds]");
  if (!input || !pageData.guns) return;
  const index = Number(input.dataset.rounds);
  const next = Math.max(0, parseInt(input.value, 10) || 0);
  input.value = String(next);
  if (!pageData.guns[index]) return;
  pageData.guns[index].rounds = next;
  if (pageData.day) queueRoundSave();
  else if (flushDraft) flushDraft();
});
window.addEventListener("hashchange", () => {
  if (flushDraft) flushDraft();
  closeSheet();
  render();
});
window.addEventListener("pagehide", () => { if (flushDraft) flushDraft(); });
async function loadPrefs() {
  try {
    const prefs = await api("api/prefs");
    applyFeatures(prefs.features);
    setPrivacy(prefs.privacy_mode);
  } catch (err) { /* keep current */ }
}
async function start() {
  try {
    const response = await fetch(u("api/pin/status"), { headers: authHeaders() });
    const status = await response.json();
    if (status.enabled && !status.unlocked) { showLock(status.wait_seconds); return; }
  } catch (err) { /* older server or offline: carry on */ }
  await loadPrefs();
  if (!location.hash) location.hash = "#/";
  else render();
  // Taps saved on this device but not yet delivered (the app was closed or offline) go out now.
  if (Live.hasPending()) Live.flush();
}
if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
else start();

// --- Share range day (1.3.2) ------------------------------------------------
// Everything renders client-side on a <canvas>: no server round trip, and a
// canvas export carries no EXIF (no GPS, no camera serial). Serial numbers,
// values, and license details are never drawn; the range name is off by default.
const SHARE_SIZES = { "1:1": [1080, 1080], "4:5": [1080, 1350], "9:16": [1080, 1920] };
const SHARE_TEMPLATES = { bar: "Bottom bar", corner: "Corner", big: "Big count" };
const SHARE_TOGGLES = [
  ["date", "Date", true], ["place", "Range name", false], ["total", "Total rounds", true],
  ["guns", "Rounds per gun", true], ["counts", "Mags · malfunctions", true], ["notes", "Notes line", false], ["logo", "Logo", true],
];
let share = null;
let shareLogo = null;

function shareFont(weight, size, condensed) {
  return `${weight} ${size}px ${condensed ? '"Roboto Condensed", "Arial Narrow", ' : ""}system-ui, -apple-system, "Segoe UI", Roboto, sans-serif`;
}
function spaced(ctx, px) { if ("letterSpacing" in ctx) ctx.letterSpacing = `${px}px`; }
function fitText(ctx, text, max) {
  if (ctx.measureText(text).width <= max) return text;
  let out = text;
  while (out.length > 1 && ctx.measureText(out + "…").width > max) out = out.slice(0, -1);
  return out + "…";
}
function fitLines(ctx, text, maxW, weight, size, minSize, condensed, maxLines = 2) {
  // Shrink toward minSize; if it still doesn't fit, wrap onto up to maxLines.
  // Names are never cut off with an ellipsis.
  let s = size;
  for (; s >= minSize; s -= 2) {
    ctx.font = shareFont(weight, s, condensed);
    if (ctx.measureText(text).width <= maxW) return { size: s, lines: [text] };
  }
  s = Math.max(minSize, Math.round(size * 0.86));
  for (; s >= minSize; s -= 2) {
    ctx.font = shareFont(weight, s, condensed);
    const lines = wrapWords(ctx, text, maxW);
    if (lines.length <= maxLines && lines.every((l) => ctx.measureText(l).width <= maxW)) return { size: s, lines };
  }
  ctx.font = shareFont(weight, minSize, condensed);
  return { size: minSize, lines: wrapWords(ctx, text, maxW) };
}
function wrapWords(ctx, text, maxW) {
  const words = String(text).split(/\s+/).filter(Boolean);
  const lines = [];
  let line = "";
  words.forEach((w) => {
    const next = line ? `${line} ${w}` : w;
    if (line && ctx.measureText(next).width > maxW) { lines.push(line); line = w; } else line = next;
  });
  if (line) lines.push(line);
  return lines;
}
function loadImage(src) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.decoding = "async";
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error("Couldn't load that photo"));
    img.src = src;
  });
}
function shareDateText(day) {
  const d = new Date((day.shot_date || "") + "T12:00:00");
  return Number.isNaN(d.getTime()) ? (day.shot_date || "") : d.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}
function shareCountsText(day) {
  const parts = [];
  const guns = day.guns.length;
  parts.push(`${guns} gun${guns === 1 ? "" : "s"}`);
  if (day.total_mags) parts.push(`${day.total_mags} mag${day.total_mags === 1 ? "" : "s"}`);
  const m = day.total_malfunctions || 0;
  parts.push(m ? `${m} malfunction${m === 1 ? "" : "s"}` : "zero malfunctions");
  return parts.join(" · ");
}

function drawPhoto(ctx, W, H) {
  const img = share.image;
  if (!img) {
    const g = ctx.createLinearGradient(0, 0, W, H);
    g.addColorStop(0, "#22272e"); g.addColorStop(1, "#0f1215");
    ctx.fillStyle = g; ctx.fillRect(0, 0, W, H);
    ctx.strokeStyle = "rgba(255,255,255,0.035)"; ctx.lineWidth = 2;
    for (let x = -H; x < W; x += 36) { ctx.beginPath(); ctx.moveTo(x, H); ctx.lineTo(x + H, 0); ctx.stroke(); }
    return;
  }
  const cover = Math.max(W / img.naturalWidth, H / img.naturalHeight) * share.zoom;
  const dw = img.naturalWidth * cover;
  const dh = img.naturalHeight * cover;
  const maxX = Math.max(0, (dw - W) / 2);
  const maxY = Math.max(0, (dh - H) / 2);
  share.offX = Math.max(-maxX, Math.min(maxX, share.offX));
  share.offY = Math.max(-maxY, Math.min(maxY, share.offY));
  ctx.drawImage(img, (W - dw) / 2 + share.offX, (H - dh) / 2 + share.offY, dw, dh);
}

function drawLogo(ctx, x, y, size, align) {
  ctx.save();
  ctx.globalAlpha = 0.9;
  ctx.font = shareFont(800, size * 0.42, false);
  spaced(ctx, size * 0.06);
  const label = "RANGE ASSISTANT";
  const tw = ctx.measureText(label).width;
  const total = size + 12 + tw;
  const x0 = align === "right" ? x - total : x;
  if (shareLogo) ctx.drawImage(shareLogo, x0, y - size, size, size);
  ctx.fillStyle = "rgba(255,255,255,0.82)";
  ctx.textBaseline = "middle";
  ctx.textAlign = "left";
  ctx.fillText(label, x0 + size + 12, y - size / 2);
  ctx.restore();
}

function gunLines(day) {
  return day.guns.filter((g) => g.rounds > 0).map((g) => [`${g.make} ${g.model}`.trim() + (g.is_loaner ? ` · ${g.loaner_label}` : ""), g.rounds]);
}

function drawBar(ctx, W, H, day, t) {
  const pad = 64;
  const lines = t.guns ? gunLines(day).slice(0, 5) : [];
  const blockH = 160 + (t.total ? 150 : 0) + lines.length * 80 + (t.counts ? 56 : 0) + (t.notes && day.notes ? 56 : 0) + (t.logo ? 70 : 0);
  const top = Math.max(H * 0.25, H - blockH - pad * 1.4);
  const g = ctx.createLinearGradient(0, top - 240, 0, H);
  g.addColorStop(0, "rgba(10,12,15,0)"); g.addColorStop(0.22, "rgba(10,12,15,0.72)"); g.addColorStop(0.45, "rgba(10,12,15,0.86)"); g.addColorStop(1, "rgba(10,12,15,0.95)");
  ctx.fillStyle = g; ctx.fillRect(0, top - 240, W, H - top + 240);
  let y = top;
  ctx.textAlign = "left"; ctx.textBaseline = "alphabetic";
  const eyebrow = ["RANGE DAY", t.date ? shareDateText(day).toUpperCase() : "", t.place && day.location ? day.location.toUpperCase() : ""].filter(Boolean).join("  ·  ");
  ctx.fillStyle = "#e5483b"; ctx.fillRect(pad, y - 22, 14, 14);
  spaced(ctx, 4); ctx.fillStyle = "#aeb7c2";
  const eb = fitLines(ctx, eyebrow, W - pad * 2 - 30, 800, 28, 20, false);
  eb.lines.forEach((line, i) => { ctx.font = shareFont(800, eb.size, false); ctx.fillText(line, pad + 28, y - 8 + i * eb.size * 1.3); });
  y += (eb.lines.length - 1) * eb.size * 1.3;
  y += 30;
  if (t.total) {
    ctx.font = shareFont(800, 168, true); spaced(ctx, -3); ctx.fillStyle = "#ffffff";
    const n = num(day.total_rounds);
    ctx.fillText(n, pad - 6, y + 138);
    const nw = ctx.measureText(n).width;
    ctx.font = shareFont(800, 34, false); spaced(ctx, 6); ctx.fillStyle = "#aeb7c2";
    ctx.fillText("ROUNDS", pad + nw + 18, y + 136);
    y += 170;
  }
  ctx.strokeStyle = "rgba(255,255,255,0.14)"; ctx.lineWidth = 2;
  if (lines.length) { ctx.beginPath(); ctx.moveTo(pad, y); ctx.lineTo(W - pad, y); ctx.stroke(); y += 12; }
  lines.forEach(([name, rounds]) => {
    const fit = fitLines(ctx, name, W - pad * 2 - 170, 600, 38, 28, false);
    fit.lines.forEach((line, i) => {
      y += i ? fit.size * 1.15 : 50;
      ctx.font = shareFont(600, fit.size, false); spaced(ctx, 0); ctx.fillStyle = "#e8ebef";
      ctx.fillText(line, pad, y);
      if (i === 0) { ctx.font = shareFont(800, 44, true); ctx.textAlign = "right"; ctx.fillStyle = "#ffffff"; ctx.fillText(num(rounds), W - pad, y); ctx.textAlign = "left"; }
    });
    y += 8;
  });
  if (t.counts) { y += 52; ctx.font = shareFont(700, 30, false); spaced(ctx, 3); ctx.fillStyle = "#f0b545"; ctx.fillText(shareCountsText(day).toUpperCase(), pad, y); }
  if (t.notes && day.notes) {
    spaced(ctx, 0); ctx.fillStyle = "#d7dde5";
    const nf = fitLines(ctx, `“${day.notes.split("\n")[0]}”`, W - pad * 2, 500, 34, 24, false, 3);
    nf.lines.forEach((line, i) => { y += i ? nf.size * 1.3 : 54; ctx.font = `italic ${shareFont(500, nf.size, false)}`; ctx.fillText(line, pad, y); });
  }
  if (t.logo) drawLogo(ctx, W - pad, H - pad + 14, 46, "right");
}

function drawCorner(ctx, W, H, day, t) {
  const pad = 56;
  const lines = t.guns ? gunLines(day).slice(0, 4) : [];
  const bw = W - pad * 2 > 760 ? 760 : W - pad * 2;
  const inner = bw - 64;
  const sub = [t.date ? shareDateText(day) : "", t.place ? day.location || "" : ""].filter(Boolean).join(" · ");
  spaced(ctx, 1);
  const subFit = sub ? fitLines(ctx, sub, inner, 600, 30, 22, false) : { size: 0, lines: [] };
  spaced(ctx, 0);
  const gunFits = lines.map(([name, rounds]) => ({ fit: fitLines(ctx, name, inner - 120, 600, 32, 24, false), rounds }));
  const notes = t.notes && day.notes ? fitLines(ctx, `“${day.notes.split("\n")[0]}”`, inner, 500, 28, 22, false, 3) : null;
  const bh = 70 + subFit.lines.length * subFit.size * 1.35 + (t.total ? 150 : 0)
    + gunFits.reduce((sum, g) => sum + 20 + g.fit.lines.length * g.fit.size * 1.2, 0)
    + (t.counts ? 56 : 0) + (notes ? 18 + notes.lines.length * notes.size * 1.3 : 0) + 10;
  const x = pad;
  const y = pad;
  ctx.save();
  ctx.fillStyle = "rgba(20,23,28,0.86)";
  ctx.strokeStyle = "rgba(255,255,255,0.12)"; ctx.lineWidth = 2;
  ctx.beginPath(); (ctx.roundRect ? ctx.roundRect(x, y, bw, bh, 14) : ctx.rect(x, y, bw, bh)); ctx.fill(); ctx.stroke();
  ctx.fillStyle = "#e5483b"; ctx.fillRect(x, y + 24, 6, 40);
  ctx.restore();
  let cy = y + 58;
  ctx.textAlign = "left";
  ctx.font = shareFont(800, 28, false); spaced(ctx, 5); ctx.fillStyle = "#e8ebef";
  ctx.fillText("RANGE DAY", x + 32, cy);
  spaced(ctx, 1); ctx.fillStyle = "#aeb7c2";
  subFit.lines.forEach((line, i) => { cy += i ? subFit.size * 1.3 : 48; ctx.font = shareFont(600, subFit.size, false); ctx.fillText(line, x + 32, cy); });
  if (t.total) {
    cy += 140;
    ctx.font = shareFont(800, 132, true); spaced(ctx, -2); ctx.fillStyle = "#fff";
    const n = num(day.total_rounds);
    ctx.fillText(n, x + 28, cy);
    const nw = ctx.measureText(n).width;
    ctx.font = shareFont(800, 28, false); spaced(ctx, 5); ctx.fillStyle = "#aeb7c2";
    ctx.fillText("ROUNDS", x + 28 + nw + 16, cy - 6);
  }
  spaced(ctx, 0);
  gunFits.forEach(({ fit, rounds }) => {
    fit.lines.forEach((line, i) => {
      cy += i ? fit.size * 1.2 : 20 + fit.size * 1.2;
      ctx.font = shareFont(600, fit.size, false); ctx.fillStyle = "#e8ebef";
      ctx.fillText(line, x + 32, cy);
      if (i === 0) { ctx.font = shareFont(800, 36, true); ctx.textAlign = "right"; ctx.fillText(num(rounds), x + bw - 32, cy); ctx.textAlign = "left"; }
    });
  });
  if (t.counts) {
    cy += 54; spaced(ctx, 3); ctx.fillStyle = "#f0b545";
    const c = fitLines(ctx, shareCountsText(day).toUpperCase(), inner, 700, 26, 18, false, 1);
    ctx.font = shareFont(700, c.size, false); ctx.fillText(c.lines.join(" "), x + 32, cy);
  }
  if (notes) {
    spaced(ctx, 0); ctx.fillStyle = "#d7dde5"; cy += 18;
    notes.lines.forEach((line) => { cy += notes.size * 1.3; ctx.font = `italic ${shareFont(500, notes.size, false)}`; ctx.fillText(line, x + 32, cy); });
  }
  if (t.logo) drawLogo(ctx, W - pad, H - pad + 10, 44, "right");
}

function drawBig(ctx, W, H, day, t) {
  // Keep the photo visible: darken the top and bottom, leave the middle lighter.
  const g = ctx.createLinearGradient(0, 0, 0, H);
  g.addColorStop(0, "rgba(10,12,15,0.62)"); g.addColorStop(0.3, "rgba(10,12,15,0.18)");
  g.addColorStop(0.5, "rgba(10,12,15,0.38)"); g.addColorStop(1, "rgba(10,12,15,0.9)");
  ctx.fillStyle = g; ctx.fillRect(0, 0, W, H);
  ctx.textAlign = "center";
  ctx.shadowColor = "rgba(0,0,0,0.55)"; ctx.shadowBlur = 18;
  const head = [t.date ? shareDateText(day).toUpperCase() : "", t.place && day.location ? day.location.toUpperCase() : ""].filter(Boolean).join("  ·  ");
  if (head) {
    spaced(ctx, 6); ctx.fillStyle = "#d7dde5";
    const hf = fitLines(ctx, head, W - 120, 800, 30, 22, false);
    hf.lines.forEach((line, i) => { ctx.font = shareFont(800, hf.size, false); ctx.fillText(line, W / 2, 110 + i * hf.size * 1.35); });
  }
  const lines = t.guns ? gunLines(day).slice(0, 4) : [];
  const below = (t.total ? 120 : 0) + lines.length * 56 + (t.counts ? 60 : 0) + (t.notes && day.notes ? 110 : 0) + 140;
  const mid = Math.min(H * 0.62, H - below);
  if (t.total) {
    const n = num(day.total_rounds);
    let size = Math.min(W * 0.5, 460);
    ctx.font = shareFont(800, size, true); spaced(ctx, -6);
    while (ctx.measureText(n).width > W - 120 && size > 120) { size -= 10; ctx.font = shareFont(800, size, true); }
    ctx.fillStyle = "#ffffff";
    ctx.fillText(n, W / 2, mid);
    ctx.font = shareFont(800, 40, false); spaced(ctx, 16); ctx.fillStyle = "#ff6b5e";
    ctx.fillText("ROUNDS DOWNRANGE", W / 2, mid + 76);
  }
  let y = mid + (t.total ? 150 : 40);
  spaced(ctx, 0);
  lines.forEach(([name, rounds]) => {
    const fit = fitLines(ctx, `${name}  ${num(rounds)}`, W - 140, 600, 38, 26, false);
    fit.lines.forEach((line) => { ctx.font = shareFont(600, fit.size, false); ctx.fillStyle = "#f1f3f5"; ctx.fillText(line, W / 2, y); y += fit.size * 1.3; });
    y += 10;
  });
  if (t.counts) { y += 14; spaced(ctx, 4); ctx.fillStyle = "#f0b545"; const c = fitLines(ctx, shareCountsText(day).toUpperCase(), W - 120, 700, 28, 20, false, 1); ctx.font = shareFont(700, c.size, false); ctx.fillText(c.lines.join(" "), W / 2, y); y += 56; }
  if (t.notes && day.notes) {
    spaced(ctx, 0); ctx.fillStyle = "#e8ebef";
    const nf = fitLines(ctx, `“${day.notes.split("\n")[0]}”`, W - 160, 500, 32, 24, false, 3);
    nf.lines.forEach((line) => { ctx.font = `italic ${shareFont(500, nf.size, false)}`; ctx.fillText(line, W / 2, y); y += nf.size * 1.3; });
  }
  ctx.shadowBlur = 0; ctx.shadowColor = "transparent";
  ctx.textAlign = "left";
  if (t.logo) drawLogo(ctx, W / 2 + 190, H - 64, 44, "right");
}

function paintShare() {
  const canvas = document.getElementById("share-canvas");
  if (!canvas || !share) return;
  const [W, H] = SHARE_SIZES[share.aspect];
  if (canvas.width !== W || canvas.height !== H) { canvas.width = W; canvas.height = H; }
  const ctx = canvas.getContext("2d");
  ctx.save();
  ctx.clearRect(0, 0, W, H);
  drawPhoto(ctx, W, H);
  const t = share.toggles;
  if (share.template === "corner") drawCorner(ctx, W, H, share.day, t);
  else if (share.template === "big") drawBig(ctx, W, H, share.day, t);
  else drawBar(ctx, W, H, share.day, t);
  ctx.restore();
}

function shareSourceTiles() {
  const tiles = share.sources.map((src, i) => `<button type="button" class="share-src${share.sourceIndex === i ? " on" : ""}" data-action="share-src" data-i="${i}" aria-label="${esc(src.label)}"><img alt="" src="${esc(u(src.thumb))}"><span>${esc(src.kind)}</span></button>`).join("");
  return `${tiles}
    <button type="button" class="share-src add${share.sourceIndex === "upload" ? " on" : ""}" data-action="share-upload"><b>＋</b><span>Photo</span></button>
    <input id="share-file" type="file" accept="image/*" hidden>
    <button type="button" class="share-src plain${share.sourceIndex === null ? " on" : ""}" data-action="share-src" data-i="none"><b>▦</b><span>No photo</span></button>`;
}

async function renderShare(id, alive) {
  bar({ title: "Share range day", tab: "range", back: `#/range/${id}` });
  const day = await api("api/range-days/" + id);
  if (!alive()) return;
  // Photo sources: this day's target photos, then each gun's gallery photos.
  // Serial and receipt photos are never offered.
  const sources = day.photos.map((p) => ({ url: p.url, thumb: p.thumb_url, kind: "Target", label: "Target photo" }));
  const guns = await Promise.all(day.guns.map((g) => api("api/firearms/" + g.firearm_id).catch(() => null)));
  if (!alive()) return;
  guns.filter(Boolean).forEach((gun) => ((gun.photos && gun.photos.gallery) || []).forEach((p) => sources.push({ url: p.url, thumb: p.thumb_url, kind: gun.model || "Gun", label: `${gun.make} ${gun.model} photo` })));
  share = {
    day, sources, aspect: "4:5", template: "bar", zoom: 1, offX: 0, offY: 0, image: null, sourceIndex: null,
    toggles: Object.fromEntries(SHARE_TOGGLES.map(([key, , on]) => [key, on])),
    blob: null, saved: false,
  };
  if (!shareLogo) loadImage(u("static/logo-mark.png")).then((img) => { shareLogo = img; paintShare(); }).catch(() => {});
  main.innerHTML = `
    <div class="share-stage"><canvas id="share-canvas" aria-label="Share image preview"></canvas></div>
    <p class="share-hint">Drag to move the photo. Pinch or use the slider to zoom.</p>
    <input type="range" id="share-zoom" min="1" max="3" step="0.01" value="1" aria-label="Zoom">
    <p class="sum-label">Photo</p>
    <div class="share-sources" id="share-sources">${shareSourceTiles()}</div>
    <p class="sum-label">Style</p>
    <div class="seg-row share-seg">${Object.entries(SHARE_TEMPLATES).map(([key, label]) => `<button type="button" class="seg${key === share.template ? " on" : ""}" data-action="share-template" data-key="${key}">${label}</button>`).join("")}</div>
    <div class="seg-row share-seg">${Object.keys(SHARE_SIZES).map((key) => `<button type="button" class="seg${key === share.aspect ? " on" : ""}" data-action="share-aspect" data-key="${key}">${key === "9:16" ? "9:16 story" : key}</button>`).join("")}</div>
    <p class="sum-label">Show</p>
    <div class="share-toggles">${SHARE_TOGGLES.map(([key, label]) => `<label class="share-toggle"><input type="checkbox" data-toggle="${key}"${share.toggles[key] ? " checked" : ""}> <span>${label}</span></label>`).join("")}</div>
    <p class="small muted">Serial numbers, values, and license details are never included. The image is made on this phone and carries no location data.</p>
    <div class="share-actions" id="share-actions">
      <button class="primary" type="button" data-action="share-go" id="share-go">Share</button>
      <button class="ghost" type="button" data-action="share-save">Save image</button>
      <button class="ghost" type="button" data-action="share-open">Open full-screen</button>
      <button class="ghost" type="button" data-action="share-keep">Add to this range day's photos</button>
    </div>
  `;
  // Default photo: the first target photo, else the first gun photo.
  if (sources.length) await pickShareSource(0);
  paintShare();
  bindShareGestures();
  document.getElementById("share-zoom").oninput = (event) => { share.zoom = Number(event.target.value); share.blob = null; paintShare(); };
  main.querySelectorAll("[data-toggle]").forEach((box) => { box.onchange = () => { share.toggles[box.dataset.toggle] = box.checked; share.blob = null; paintShare(); }; });
  const fileInput = document.getElementById("share-file");
  fileInput.onchange = async (event) => {
    const file = event.target.files && event.target.files[0];
    event.target.value = "";
    if (!file) return;
    const url = URL.createObjectURL(file);
    try {
      share.image = await loadImage(url);
      share.sourceIndex = "upload"; share.zoom = 1; share.offX = 0; share.offY = 0; share.blob = null;
      document.getElementById("share-zoom").value = "1";
      document.getElementById("share-sources").innerHTML = shareSourceTiles();
      paintShare();
    } catch (error) { toast(error.message); }
  };
  actions["share-upload"] = () => fileInput.click();
  actions["share-src"] = async (button) => { await pickShareSource(button.dataset.i === "none" ? null : Number(button.dataset.i)); paintShare(); };
  actions["share-template"] = (button) => { share.template = button.dataset.key; share.blob = null; segOn(button); paintShare(); };
  actions["share-aspect"] = (button) => { share.aspect = button.dataset.key; share.blob = null; segOn(button); paintShare(); };
  actions["share-go"] = () => shareOut("share");
  actions["share-save"] = () => shareOut("save");
  actions["share-open"] = () => shareOut("open");
  actions["share-keep"] = () => shareOut("keep");
  if (!canShareFiles()) {
    const go = document.getElementById("share-go");
    go.textContent = "Save image";
    go.dataset.action = "share-save";
    main.querySelector('.share-actions [data-action="share-save"]:not(#share-go)').remove();
  }
}
function segOn(button) {
  button.parentElement.querySelectorAll(".seg").forEach((b) => b.classList.toggle("on", b === button));
}
async function pickShareSource(index) {
  share.blob = null; share.zoom = 1; share.offX = 0; share.offY = 0;
  const zoom = document.getElementById("share-zoom");
  if (zoom) zoom.value = "1";
  if (index === null) { share.image = null; share.sourceIndex = null; }
  else {
    try { share.image = await loadImage(u(share.sources[index].url)); share.sourceIndex = index; }
    catch (error) { toast(error.message); }
  }
  const host = document.getElementById("share-sources");
  if (host) host.innerHTML = shareSourceTiles();
}
function bindShareGestures() {
  const canvas = document.getElementById("share-canvas");
  const pts = new Map();
  let start = null;
  const scale = () => canvas.width / canvas.getBoundingClientRect().width;
  canvas.style.touchAction = "none";
  canvas.addEventListener("pointerdown", (e) => {
    canvas.setPointerCapture(e.pointerId);
    pts.set(e.pointerId, { x: e.clientX, y: e.clientY });
    start = { pts: new Map([...pts].map(([k, v]) => [k, { ...v }])), offX: share.offX, offY: share.offY, zoom: share.zoom };
  });
  canvas.addEventListener("pointermove", (e) => {
    if (!pts.has(e.pointerId) || !start || !share.image) return;
    pts.set(e.pointerId, { x: e.clientX, y: e.clientY });
    const k = scale();
    const now = [...pts.values()];
    const was = [...start.pts.values()];
    if (now.length >= 2 && was.length >= 2) {
      const d = (a, b) => Math.hypot(a.x - b.x, a.y - b.y);
      share.zoom = Math.max(1, Math.min(3, start.zoom * (d(now[0], now[1]) / Math.max(1, d(was[0], was[1])))));
      document.getElementById("share-zoom").value = String(share.zoom);
    } else {
      const p0 = start.pts.get(e.pointerId);
      if (!p0) return;
      share.offX = start.offX + (e.clientX - p0.x) * k;
      share.offY = start.offY + (e.clientY - p0.y) * k;
    }
    share.blob = null;
    paintShare();
  });
  const end = (e) => { pts.delete(e.pointerId); start = pts.size ? { pts: new Map([...pts].map(([k, v]) => [k, { ...v }])), offX: share.offX, offY: share.offY, zoom: share.zoom } : null; };
  canvas.addEventListener("pointerup", end);
  canvas.addEventListener("pointercancel", end);
  canvas.addEventListener("wheel", (e) => { if (!share.image) return; e.preventDefault(); share.zoom = Math.max(1, Math.min(3, share.zoom * (e.deltaY < 0 ? 1.06 : 0.94))); document.getElementById("share-zoom").value = String(share.zoom); share.blob = null; paintShare(); }, { passive: false });
}
function canShareFiles() {
  try {
    const probe = new File([new Uint8Array([0])], "probe.jpg", { type: "image/jpeg" });
    return !!(navigator.canShare && navigator.share && navigator.canShare({ files: [probe] }));
  } catch (error) { return false; }
}
function shareFileName() {
  return `range-day-${share.day.shot_date || share.day.id}.jpg`;
}
async function shareBlob() {
  if (share.blob) return share.blob;
  paintShare();
  const canvas = document.getElementById("share-canvas");
  share.blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.92));
  return share.blob;
}
async function shareOut(mode) {
  let blob;
  try { blob = await shareBlob(); } catch (error) { blob = null; }
  if (!blob) {
    // A photo from another origin can taint the canvas; ours are same-origin, but stay safe.
    toast("Couldn't make the image. Try another photo.");
    return;
  }
  const file = new File([blob], shareFileName(), { type: "image/jpeg" });
  if (mode === "share") {
    if (canShareFiles()) {
      try { await navigator.share({ files: [file], title: "Range day" }); return; }
      catch (error) { if (error && error.name === "AbortError") return; }
    }
    mode = "save";
  }
  if (mode === "keep") {
    try {
      await upload(`api/range-days/${share.day.id}/photos`, file, { caption: "Share card" });
      toast("Added to the range day's photos");
    } catch (error) { toast(error.message); }
    return;
  }
  if (mode === "save") {
    try {
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url; a.download = shareFileName(); a.rel = "noopener";
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 60000);
      toast("Saved. If nothing downloaded, use Open full-screen and long-press the image.");
    } catch (error) { mode = "open"; }
    if (mode === "save") return;
  }
  openShareViewer(blob);
}
function openShareViewer(blob) {
  // Last-resort path for webviews without Web Share or downloads (the HA
  // companion app): a plain full-screen <img> the user can long-press to save.
  const reader = new FileReader();
  reader.onload = () => {
    const view = document.createElement("div");
    view.className = "share-viewer";
    view.id = "share-viewer";
    view.innerHTML = `<img alt="Range day image" src="${reader.result}"><p>Long-press the image to save or share it.</p><button type="button" class="ghost" id="share-viewer-close">Close</button>`;
    document.body.appendChild(view);
    document.getElementById("share-viewer-close").onclick = () => view.remove();
  };
  reader.readAsDataURL(blob);
}

// --- 1.5.0: lock screen, privacy & PIN, CSV import, insurance report builder ---
function showLock(waitSeconds) {
  if (document.getElementById("lock-screen")) return;
  closeSheet();
  const el = document.createElement("div");
  el.id = "lock-screen";
  el.className = "lock-screen";
  el.setAttribute("role", "dialog");
  el.setAttribute("aria-label", "Enter PIN");
  const keys = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "", "0", "del"];
  el.innerHTML = `
    <div class="lock-box">
      <img class="lock-logo" src="${esc(u("static/logo-mark.png"))}" alt="" onerror="this.remove()">
      <h1>Range Assistant</h1>
      <p class="muted">Enter your PIN</p>
      <div class="pin-dots" aria-live="polite"></div>
      <p class="form-error lock-error" hidden></p>
      <div class="keypad">${keys.map((k) => k === "" ? `<span></span>` : `<button type="button" class="key" data-key="${k}" aria-label="${k === "del" ? "Delete" : k}">${k === "del" ? "⌫" : k}</button>`).join("")}</div>
      <button type="button" class="primary" id="pin-go">Unlock</button>
      <p class="small muted">Forgot it? In Home Assistant, turn on <b>Reset app PIN</b> in this add-on's options and restart it.</p>
    </div>`;
  document.body.appendChild(el);
  document.body.classList.add("locked");
  let pin = "";
  const dots = el.querySelector(".pin-dots");
  const error = el.querySelector(".lock-error");
  const paint = () => { dots.innerHTML = Array.from({ length: Math.max(4, pin.length) }, (_, i) => `<i class="${i < pin.length ? "on" : ""}"></i>`).join(""); };
  const say = (text) => { error.textContent = text; error.hidden = !text; };
  const go = async () => {
    if (pin.length < 4) return say("At least 4 digits");
    const button = el.querySelector("#pin-go");
    button.disabled = true;
    try {
      const response = await fetch(u("api/pin/unlock"), { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ pin }) });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) { pin = ""; paint(); say(body.detail || "Wrong PIN"); button.disabled = false; return; }
      try { if (body.token) sessionStorage.setItem("ra-unlock", body.token); } catch (err) { /* cookie still works */ }
      el.remove();
      document.body.classList.remove("locked");
      await loadPrefs();
      if (!location.hash) location.hash = "#/"; else render();
      if (Live.hasPending()) Live.onlineAgain();
    } catch (err) { say("Could not reach the add-on"); button.disabled = false; }
  };
  const press = (key) => {
    say("");
    if (key === "del") pin = pin.slice(0, -1);
    else if (/^\d$/.test(key) && pin.length < 8) pin += key;
    paint();
  };
  el.addEventListener("click", (event) => {
    const key = event.target.closest("[data-key]");
    if (key) press(key.dataset.key);
    if (event.target.closest("#pin-go")) go();
  });
  el.tabIndex = -1;
  el.addEventListener("keydown", (event) => {
    if (/^\d$/.test(event.key)) press(event.key);
    else if (event.key === "Backspace") press("del");
    else if (event.key === "Enter") go();
  });
  paint();
  el.focus();
  if (waitSeconds) say(`Too many tries. Wait ${waitSeconds} seconds.`);
}

async function renderSecurity(alive) {
  bar({ title: "Privacy & PIN", tab: "more", back: "#/more" });
  const [status, prefs] = await Promise.all([api("api/pin/status"), api("api/prefs")]);
  if (!alive()) return;
  setPrivacy(prefs.privacy_mode);
  main.innerHTML = `
    <h2 class="section-title f-privacy">Privacy mode</h2>
    <button type="button" class="row list-button toggle-row f-privacy" data-action="toggle-privacy" aria-pressed="${privacyOn}">
      <span class="grow"><span class="title">Hide serials and values</span>
      <span class="small muted">Serial numbers, license numbers, and dollar amounts show as dots, and serial photos are blurred. Good for screenshots or showing the app to someone. Reports, backups, and edit forms are not changed.</span></span>
      <span class="switch ${privacyOn ? "on" : ""}" aria-hidden="true"><i></i></span>
    </button>
    <h2 class="section-title">App PIN</h2>
    <section class="card">
      <p>${status.enabled ? "A PIN is set. The app asks for it on each device, then stays unlocked for 12 hours or until you lock it." : "No PIN. Anyone who can open Home Assistant can open Range Assistant."}</p>
      <p class="small muted">The PIN is an extra lock inside Home Assistant, which still requires its own login. It is stored as a salted hash in <span class="mono">/data/security.json</span> and is not part of backup zips.</p>
      ${status.reset_pin_on ? `<div class="banner">Reset app PIN is on in the add-on options, so the PIN is removed at every start. Turn it off and restart before setting a PIN.</div>` : ""}
    </section>
    ${status.enabled ? `
      <button class="primary" type="button" data-action="lock-now">Lock now</button>
      <button class="ghost" type="button" data-action="pin-sheet" data-mode="change">Change PIN</button>
      <button class="danger" type="button" data-action="pin-sheet" data-mode="remove">Remove PIN</button>`
    : `<button class="primary" type="button" data-action="pin-sheet" data-mode="set" ${status.reset_pin_on ? "disabled" : ""}>Set a PIN</button>`}
  `;
  actions["toggle-privacy"] = async () => {
    const next = await send("api/prefs", "PATCH", { privacy_mode: !privacyOn });
    setPrivacy(next.privacy_mode);
    toast(privacyOn ? "Privacy mode on" : "Privacy mode off");
    render();
  };
  actions["lock-now"] = async () => {
    try { sessionStorage.removeItem("ra-unlock"); } catch (err) { /* ignore */ }
    await fetch(u("api/pin/lock"), { method: "POST" });
    showLock();
  };
  actions["pin-sheet"] = (button) => {
    const mode = button.dataset.mode;
    const title = { set: "Set a PIN", change: "Change PIN", remove: "Remove PIN" }[mode];
    const field = (name, label) => `<label>${label}<input name="${name}" type="password" inputmode="numeric" pattern="[0-9]*" minlength="4" maxlength="8" autocomplete="off" required></label>`;
    openSheet(`
      <h2>${title}</h2>
      <form id="pin-form">
        ${mode !== "set" ? field("current_pin", "Current PIN") : ""}
        ${mode !== "remove" ? field("pin", "New PIN (4–8 digits)") + field("again", "New PIN again") : ""}
        <p class="form-error" hidden></p>
        <button class="${mode === "remove" ? "danger" : "primary"}" type="submit">${title}</button>
      </form>`);
    stashSubmit();
    actions.submit = async (form) => {
      try {
        if (mode !== "remove" && form.pin.value !== form.again.value) throw new Error("The two PINs don't match");
        if (mode === "remove") {
          await api("api/pin", { method: "DELETE", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ current_pin: form.current_pin.value }) });
          try { sessionStorage.removeItem("ra-unlock"); } catch (err) { /* ignore */ }
          toast("PIN removed");
        } else {
          const body = await send("api/pin", "PUT", { pin: form.pin.value, current_pin: form.current_pin ? form.current_pin.value : null });
          try { if (body.token) sessionStorage.setItem("ra-unlock", body.token); } catch (err) { /* ignore */ }
          toast(mode === "set" ? "PIN set" : "PIN changed");
        }
        closeSheet();
        render();
      } catch (error) { fail(form, error); }
    };
  };
}

function csvStatusBadge(status) {
  return { create: `<span class="badge ok">Add</span>`, skip: `<span class="badge">Skip</span>`, error: `<span class="badge bad">Problem</span>` }[status] || "";
}
async function renderCsvImport(alive) {
  bar({ title: "Import from a spreadsheet", tab: "more", back: "#/more" });
  if (!alive()) return;
  const state = { file: null, plan: null, mapping: null };
  main.innerHTML = `
    <section class="card">
      <p>Export your spreadsheet as <b>CSV</b> with a header row, one firearm per row. You'll match its columns to Range Assistant fields and see exactly what will happen before anything is saved.</p>
      <p class="small muted">Rows whose serial number is already in your collection, or repeats an earlier row, are skipped. Locations that don't exist yet are created. A copy of the database is saved to <span class="mono">/data/backups</span> before the import.</p>
    </section>
    <label>CSV file <input id="csv-file" type="file" accept=".csv,text/csv,text/plain"></label>
    <div id="csv-work"></div>`;
  const work = document.getElementById("csv-work");
  const preview = async () => {
    work.innerHTML = `<p class="muted">Reading…</p>`;
    try {
      const fields = { dry_run: "true" };
      if (state.mapping) fields.mapping = JSON.stringify(state.mapping);
      state.plan = await upload("api/import/csv", state.file, fields);
      state.mapping = state.plan.mapping;
      paint();
    } catch (error) { work.innerHTML = `<p class="form-error">${esc(error.message)}</p>`; }
  };
  const paint = () => {
    const plan = state.plan;
    const options = (current) => `<option value="">— not imported —</option>` + plan.headers.map((h) => `<option value="${esc(h)}"${h === current ? " selected" : ""}>${esc(h)}</option>`).join("");
    const shown = (row) => {
      const v = row.values;
      const bits = [v.caliber, v.serial ? sv(v.serial) : "", v.location, v.current_value ? (privacyOn ? "$•••" : v.current_value) : ""].filter(Boolean);
      return bits.map(esc).join(" · ");
    };
    work.innerHTML = `
      <h2 class="section-title">Match columns</h2>
      <section class="card csv-map">
        ${plan.fields.map((f) => `<label><span>${esc(f.label)}</span><select data-map="${f.key}">${options(plan.mapping[f.key])}</select></label>`).join("")}
      </section>
      <h2 class="section-title">Preview (nothing saved yet)</h2>
      <div class="chips csv-counts">
        <span class="chip static">${plan.counts.create} to add</span>
        <span class="chip static">${plan.counts.skip} skipped</span>
        <span class="chip static ${plan.counts.error ? "warn" : ""}">${plan.counts.error} with problems</span>
        ${plan.new_locations.length ? `<span class="chip static">New locations: ${esc(plan.new_locations.join(", "))}</span>` : ""}
      </div>
      <div class="csv-rows">
        ${plan.rows.map((row) => `<div class="row csv-row ${row.status}">
          <span class="grow"><span class="title">${csvStatusBadge(row.status)} ${esc(row.label)}</span>
          <span class="small muted">Row ${row.line}${shown(row) ? " · " + shown(row) : ""}</span>
          ${row.messages.length ? `<span class="small ${row.status === "error" ? "warn-text" : "muted"}">${row.messages.map(esc).join(" · ")}</span>` : ""}</span>
        </div>`).join("")}
      </div>
      <button class="primary" type="button" id="csv-go" ${plan.counts.create ? "" : "disabled"}>Import ${plan.counts.create} firearm${plan.counts.create === 1 ? "" : "s"}</button>`;
    work.querySelectorAll("[data-map]").forEach((select) => {
      select.onchange = () => { state.mapping = { ...state.mapping, [select.dataset.map]: select.value || null }; preview(); };
    });
    document.getElementById("csv-go").onclick = async (event) => {
      const button = event.currentTarget;
      if (!confirm(`Add ${plan.counts.create} firearms to your collection?`)) return;
      button.disabled = true;
      try {
        const result = await upload("api/import/csv", state.file, { dry_run: "false", mapping: JSON.stringify(state.mapping) });
        toast(`Imported ${result.applied.created} firearms`);
        location.hash = "#/firearms";
      } catch (error) { toast(error.message); button.disabled = false; }
    };
  };
  document.getElementById("csv-file").onchange = (event) => {
    state.file = event.target.files[0] || null;
    state.mapping = null;
    if (state.file) preview(); else work.innerHTML = "";
  };
}

async function renderReportBuilder(alive) {
  bar({ title: "Insurance report", tab: "more", back: "#/more" });
  const [guns, fields] = await Promise.all([api("api/firearms"), api("api/report/fields")]);
  if (!alive()) return;
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem("ra-report-choice") || "{}"); } catch (err) { saved = {}; }
  const savedFields = Array.isArray(saved.fields) ? new Set(saved.fields) : new Set(fields.map((f) => f.key));
  main.innerHTML = `
    <section class="card"><p>Pick the firearms and what the PDF should show. An insurer usually wants make, model, serial, value, and photos. Leave out storage locations or licenses if you don't want them in the file.</p></section>
    <h2 class="section-title">Include</h2>
    <section class="card check-list" id="report-fields">
      ${fields.map((f) => `<label class="check"><input type="checkbox" value="${f.key}" ${savedFields.has(f.key) ? "checked" : ""}> ${esc(f.label)}</label>`).join("")}
    </section>
    <h2 class="section-title">Firearms <span class="small muted" id="report-count"></span></h2>
    <div class="chips"><button type="button" class="chip" data-action="report-all">All</button><button type="button" class="chip" data-action="report-none">None</button></div>
    <section class="card check-list" id="report-guns">
      ${guns.map((g) => `<label class="check"><input type="checkbox" value="${g.id}" checked> ${esc(g.make)} ${esc(g.model)} <span class="small muted">${esc(g.caliber || "")}</span></label>`).join("") || `<p class="muted">No owned firearms yet.</p>`}
    </section>
    <p class="form-error" id="report-error" hidden></p>
    <button class="primary" type="button" id="report-go">Download PDF</button>`;
  const count = () => {
    const n = main.querySelectorAll("#report-guns input:checked").length;
    document.getElementById("report-count").textContent = `${n} of ${guns.length}`;
  };
  main.querySelector("#report-guns").addEventListener("change", count);
  count();
  actions["report-all"] = () => { main.querySelectorAll("#report-guns input").forEach((i) => { i.checked = true; }); count(); };
  actions["report-none"] = () => { main.querySelectorAll("#report-guns input").forEach((i) => { i.checked = false; }); count(); };
  document.getElementById("report-go").onclick = async (event) => {
    const ids = [...main.querySelectorAll("#report-guns input:checked")].map((i) => i.value);
    const chosen = [...main.querySelectorAll("#report-fields input:checked")].map((i) => i.value);
    const error = document.getElementById("report-error");
    error.hidden = true;
    if (!ids.length) { error.textContent = "Pick at least one firearm"; error.hidden = false; return; }
    localStorage.setItem("ra-report-choice", JSON.stringify({ fields: chosen }));
    const button = event.currentTarget;
    button.disabled = true;
    button.textContent = "Building PDF…";
    try {
      await download(`api/report.pdf?ids=${ids.join(",")}&fields=${chosen.length ? chosen.join(",") : "none"}`, `insurance-report-${todayISO()}.pdf`);
      toast("Report downloaded");
    } catch (err) { error.textContent = err.message; error.hidden = false; }
    button.disabled = false;
    button.textContent = "Download PDF";
  };
}

/* ===== 1.11.0: Loaner guns ===== */
const notOwnedTag = () => `<span class="not-owned f-loaners">Not owned</span>`;
function loanerName(loaner) {
  return `${loaner.make || ""} ${loaner.model || ""}`.trim() || "Loaner";
}
function loanerOwnerLabel(loaner) {
  const owner = (loaner.owner_name || "").trim();
  return owner ? `Loaner (${owner})` : "Loaner";
}

/** The "Loaners" group under the gun picker, plus the small quick-add link. */
function loanerPickerBlock(loaners, isOn, toggleAction, extra = "") {
  if (!feat("loaners")) return "";
  return `
    <div class="loaner-pick f-loaners">
      ${loaners.length ? `<h2 class="section-title loaner-title">Loaners</h2>` : ""}
      ${loaners.map((loaner) => {
        const on = isOn(loaner);
        return `<div class="pick-card loaner-card${on ? " on" : ""}">
          <button type="button" class="pick-toggle" data-action="${toggleAction}" data-id="${loaner.id}" aria-pressed="${on}">
            <span class="pick-check">${on ? "✓" : ""}</span>
            ${gunPlaceholder(loaner, "thumb-sm pick-thumb")}
            <span class="grow"><span class="title">${esc(loanerName(loaner))} ${notOwnedTag()}</span><span class="small muted">${esc(loanerOwnerLabel(loaner))}${loaner.caliber ? " · " + esc(loaner.caliber) : ""}</span></span>
          </button>
        </div>`;
      }).join("")}
      <button type="button" class="loaner-add" data-action="loaner-quick" data-where="${extra}">+ Loaner <span class="muted">· a buddy's gun</span></button>
    </div>`;
}

function loanerSheet(where) {
  pageData.loanerWhere = where;
  openSheet(`
    <h2>Loaner</h2>
    <p class="small muted">A buddy's gun. No serial or other details needed. It is saved under Loaners so next time it is one tap.</p>
    <form id="loaner-form">
      <div class="seg loaner-types" role="radiogroup" aria-label="Type">
        ${["Pistol", "Rifle", "Shotgun"].map((kind, index) => `<button type="button" class="seg-btn${index === 0 ? " active" : ""}" data-action="loaner-type" data-value="${kind}" aria-pressed="${index === 0}">${kind}</button>`).join("")}
      </div>
      <input type="hidden" name="firearm_type" value="Pistol">
      <label>Make and model <input name="name" maxlength="120" required placeholder="Glock 17" autocomplete="off"></label>
      <label>Caliber <input name="caliber" maxlength="80" list="loaner-calibers" placeholder="9mm" autocomplete="off"></label>
      <datalist id="loaner-calibers"></datalist>
      <label>Owner <span class="muted">(optional)</span> <input name="owner_name" maxlength="80" placeholder="Mike" autocomplete="off"></label>
      <p class="form-error" hidden></p>
      <button class="primary" type="submit">Add to session</button>
    </form>`);
  suggest("caliber").then((list) => {
    const dl = document.getElementById("loaner-calibers");
    if (dl) dl.innerHTML = list.map((item) => `<option value="${esc(item)}"></option>`).join("");
  }).catch(() => {});
  const form = document.getElementById("loaner-form");
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = form.querySelector("button[type=submit]");
    button.disabled = true;
    try {
      const loaner = await send("api/loaners", "POST", {
        name: form.name.value, caliber: form.caliber.value, owner_name: form.owner_name.value, firearm_type: form.firearm_type.value,
      });
      if (pageData.loanerWhere === "session") {
        const sid = pageData.session.id;
        await Live.serial(async () => { Live.adopt(await send(`api/sessions/${sid}/guns`, "POST", { firearm_id: loaner.id })); });
        closeSheet();
        toast("Loaner added");
      } else {
        pageData.pick = pageData.pick || { chosen: {}, location: "" };
        pageData.pick.chosen[loaner.id] = null;
        closeSheet();
        toast("Loaner added");
        render();
      }
    } catch (error) {
      fail(form, error.network ? { message: "Adding a loaner needs a connection." } : error);
      button.disabled = false;
    }
  });
}
actions["loaner-quick"] = (button) => loanerSheet(button.dataset.where === "session" ? "session" : "start");
actions["loaner-type"] = (button) => {
  const form = button.closest("form");
  form.firearm_type.value = button.dataset.value;
  form.querySelectorAll(".loaner-types .seg-btn").forEach((item) => {
    item.classList.toggle("active", item === button);
    item.setAttribute("aria-pressed", String(item === button));
  });
};

/* Loaners section in the Firearms list */
async function loanerSection() {
  if (!feat("loaners")) return "";
  let loaners = [];
  try { loaners = await api("api/loaners"); } catch (err) { return ""; }
  if (!loaners.length) return "";
  return `
    <section class="loaner-section f-loaners">
      <h2 class="section-title loaner-title">Loaners <span class="count-pill">${loaners.length}</span></h2>
      ${loaners.map((loaner) => `
        <button class="row list-button loaner-row" type="button" data-href="#/loaners/${loaner.id}">
          ${gunPlaceholder(loaner, "thumb-sm")}
          <span class="grow">
            <span class="title">${esc(loanerName(loaner))} ${notOwnedTag()}</span>
            <span class="small muted">${esc(loanerOwnerLabel(loaner))}${loaner.caliber ? " · " + esc(loaner.caliber) : ""} · ${num(loaner.rounds_fired)} rounds${loaner.last_shot ? " · last " + esc(prettyDate(loaner.last_shot)) : ""}</span>
          </span>
        </button>`).join("")}
    </section>`;
}

async function renderLoaner(id, alive) {
  const loaner = await api("api/loaners/" + id);
  if (!alive()) return;
  const name = loanerName(loaner);
  bar({ title: "Loaner", tab: "firearms", back: "#/firearms" });
  const wish = !feat("wishlist") ? "" : loaner.wish_id
    ? `<button class="ghost" type="button" data-href="#/wishlist/${loaner.wish_id}">✓ On wish list</button>`
    : `<button class="ghost" type="button" data-action="loaner-wish" data-id="${loaner.id}">Add to wish list</button>`;
  main.innerHTML = `
    <section class="card loaner-detail">
      <div class="loaner-detail-head">
        ${gunPlaceholder(loaner, "thumb-sm")}
        <div class="grow">
          <p class="title">${esc(name)} ${notOwnedTag()}</p>
          <p class="small muted">${esc(loanerOwnerLabel(loaner))}${loaner.caliber ? " · " + esc(loaner.caliber) : ""}${loaner.firearm_type ? " · " + esc(loaner.firearm_type) : ""}</p>
        </div>
      </div>
      <div class="loaner-stats">
        <div><b>${num(loaner.rounds_fired)}</b><span>rounds you fired</span></div>
        <div><b>${num(loaner.range_day_count)}</b><span>range day${loaner.range_day_count === 1 ? "" : "s"}</span></div>
      </div>
      ${loaner.live_rounds ? `<p class="small muted">${num(loaner.live_rounds)} rounds so far in the running session.</p>` : ""}
    </section>
    <div class="pair loaner-actions">
      <button class="ghost" type="button" data-action="loaner-edit" data-id="${loaner.id}">Edit</button>
      <button class="ghost" type="button" data-action="loaner-convert" data-id="${loaner.id}">I bought it</button>
    </div>
    ${wish ? `<div class="pair loaner-actions">${wish}</div>` : ""}
    <h2 class="section-title">Range history</h2>
    ${loaner.history.length ? loaner.history.map((item) => `
      <button class="row list-button" type="button" data-href="#/range/${item.range_day_id}">
        <span class="grow"><span class="title">${esc(prettyDate(item.shot_date))}</span><span class="small muted">${esc(item.location || "Location not set")}</span></span>
        <span class="small muted">${num(item.rounds)} rounds</span>
      </button>`).join("") : `<p class="empty">No range days yet.</p>`}
    <button class="danger" type="button" data-action="loaner-remove" data-id="${loaner.id}"${loaner.range_day_count || loaner.live_rounds ? " disabled" : ""}>Remove loaner</button>
    ${loaner.range_day_count ? `<p class="small muted">A loaner with range history stays, so no logged rounds are lost.</p>` : ""}
  `;
  actions["loaner-wish"] = async (button) => {
    button.disabled = true;
    try {
      const result = await send(`api/loaners/${loaner.id}/wishlist`, "POST", {});
      toast(result.created ? "Added to wish list" : "Already on wish list");
      render();
    } catch (error) { toast(error.message); button.disabled = false; }
  };
  actions["loaner-edit"] = () => {
    openSheet(`
      <h2>Edit loaner</h2>
      <form id="loaner-edit-form">
        <label>Make and model <input name="name" maxlength="120" required value="${esc(name)}"></label>
        <label>Caliber <input name="caliber" maxlength="80" value="${esc(loaner.caliber || "")}"></label>
        <label>Owner <span class="muted">(optional)</span> <input name="owner_name" maxlength="80" value="${esc(loaner.owner_name || "")}"></label>
        <label>Type <select name="firearm_type">${["Pistol", "Rifle", "Shotgun"].map((kind) => `<option${kind === loaner.firearm_type ? " selected" : ""}>${kind}</option>`).join("")}</select></label>
        <p class="form-error" hidden></p>
        <button class="primary" type="submit">Save</button>
      </form>`);
    document.getElementById("loaner-edit-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const form = event.target;
      try {
        await send(`api/loaners/${loaner.id}`, "PATCH", { name: form.name.value, caliber: form.caliber.value, owner_name: form.owner_name.value, firearm_type: form.firearm_type.value });
        closeSheet();
        toast("Saved");
        render();
      } catch (error) { fail(form, error); }
    });
  };
  actions["loaner-convert"] = async () => {
    if (!confirm(`Bought ${name}? It becomes one of your firearms, and its range history stays.`)) return;
    try {
      await send(`api/loaners/${loaner.id}/convert`, "POST", {});
      toast("Now one of your firearms. Add the serial and other details.");
      location.hash = `#/firearms/${loaner.id}/edit`;
    } catch (error) { toast(error.message); }
  };
  actions["loaner-remove"] = async () => {
    if (!confirm(`Remove ${name} from your loaners?`)) return;
    try {
      await api(`api/loaners/${loaner.id}`, { method: "DELETE" });
      toast("Loaner removed");
      location.hash = "#/firearms";
    } catch (error) { toast(error.message); }
  };
}
