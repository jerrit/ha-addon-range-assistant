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
function money(value) {
  if (value == null || value === "") return "—";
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
  const response = await fetch(u(path), options);
  if (!response.ok) {
    let message = "Something went wrong";
    try {
      const body = await response.json();
      if (typeof body.detail === "string") message = body.detail;
    } catch (err) { /* not json */ }
    throw new Error(message);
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
  const response = await fetch(u(path));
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
  const gunOptions = guns.map((gun) => `<option value="gun:${gun.id}">${esc(gun.make)} ${esc(gun.model)} ${gun.serial ? "· " + esc(gun.serial) : ""}</option>`).join("");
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
          ${guns.map((gun) => `<option value="${gun.id}">${esc(gun.make)} ${esc(gun.model)}${gun.serial ? " · " + esc(gun.serial) : ""}</option>`).join("")}
        </select>
      </label>
      <p class="muted small" id="clean-stat"></p>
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
  showStat();
  form.elements.firearm_id.addEventListener("change", showStat);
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

function route() {
  const hash = (location.hash || "#/").split("?")[0];
  const matchers = [
    [/^#\/firearms\/new$/, "firearm-form", null],
    [/^#\/firearms\/(\d+)\/edit$/, "firearm-form", "firearms"],
    [/^#\/firearms\/(\d+)$/, "firearm", "firearms"],
    [/^#\/firearms$/, "firearms", "firearms"],
    [/^#\/range\/new$/, "range-form", null],
    [/^#\/range\/(\d+)\/edit$/, "range-form", "range"],
    [/^#\/range\/(\d+)$/, "range-detail", "range"],
    [/^#\/range$/, "range", "range"],
    [/^#\/more\/locations$/, "locations", "more"],
    [/^#\/more\/ammo\/new$/, "ammo-form", "more"],
    [/^#\/more\/ammo\/(\d+)\/edit$/, "ammo-form", "more"],
    [/^#\/more\/ammo\/(\d+)$/, "ammo-detail", "more"],
    [/^#\/more\/ammo$/, "ammo", "more"],
    [/^#\/more\/photos$/, "photo-cleanup", "more"],
    [/^#\/more\/accessories\/new$/, "accessory-form", "more"],
    [/^#\/more\/accessories\/(\d+)\/edit$/, "accessory-form", "more"],
    [/^#\/more\/accessories\/(\d+)$/, "accessory-detail", "more"],
    [/^#\/more\/accessories$/, "accessories", "more"],
    [/^#\/more\/licenses\/new$/, "license-form", "more"],
    [/^#\/more\/licenses\/(\d+)\/edit$/, "license-form", "more"],
    [/^#\/more\/licenses\/(\d+)$/, "license", "more"],
    [/^#\/more\/licenses$/, "licenses", "more"],
    [/^#\/more\/backup$/, "backup", "more"],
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
  pageData = { suggest: pageData.suggest };
  flushDraft = null;
  try {
    if (current.name === "home") await renderHome(alive);
    else if (current.name === "firearms") await renderFirearms(alive);
    else if (current.name === "firearm") await renderFirearm(current.id, alive);
    else if (current.name === "firearm-form") await renderFirearmForm(current.id, alive);
    else if (current.name === "range") await renderRange(alive);
    else if (current.name === "range-detail") await renderRangeDetail(current.id, alive);
    else if (current.name === "range-form") await renderRangeForm(current.id, alive);
    else if (current.name === "more") await renderMore(alive);
    else if (current.name === "locations") await renderLocations(alive);
    else if (current.name === "licenses") await renderLicenses(alive);
    else if (current.name === "license") await renderLicense(current.id, alive);
    else if (current.name === "license-form") await renderLicenseForm(current.id, alive);
    else if (current.name === "backup") await renderBackup(alive);
    else if (current.name === "ammo") await renderAmmo(alive);
    else if (current.name === "ammo-detail") await renderAmmoDetail(current.id, alive);
    else if (current.name === "ammo-form") await renderAmmoForm(current.id, alive);
    else if (current.name === "photo-cleanup") await renderPhotoCleanup(alive);
    else if (current.name === "accessories") await renderAccessories(alive);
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
  const data = await api("api/dashboard");
  if (!alive()) return;
  const since = data.days_since_range == null ? "—" : `${data.days_since_range}d`;
  main.innerHTML = `
    <section class="stats">
      <article class="stat"><b>${num(data.firearm_count)}</b><span>Firearms</span></article>
      <article class="stat"><b>${money(data.total_value)}</b><span>Value</span></article>
      <article class="stat"><b>${num(data.total_rounds)}</b><span>Lifetime rounds</span></article>
      <article class="stat"><b>${esc(since)}</b><span>Since the range</span></article>
    </section>
    <p class="muted small">${data.inactive_count ? `<button class="linkish" type="button" data-action="show-inactive">${num(data.inactive_count)} sold/lost/stolen not counted</button> · ` : ""}${num(data.range_days_this_year)} range days this year · <button class="linkish" type="button" data-href="#/more/ammo">${num(data.ammo_on_hand)} rounds of ammo on hand</button></p>
    <h2 class="section-title">Needs attention${data.needs_attention.length ? ` <span class="count-pill">${data.needs_attention.length}</span>` : ""}</h2>
    ${data.needs_attention.length ? data.needs_attention.map(attentionRow).join("") : `<p class="empty">All caught up. Nothing needs attention.</p>`}
    <h2 class="section-title">Recent range days</h2>
    ${data.recent_range_days.length ? data.recent_range_days.map(rangeRow).join("") : `<p class="empty">No range days yet.</p>`}
  `;
  actions["show-inactive"] = () => {
    saveFilters(Object.assign({ q: "", location: "all", group: false }, filters(), { status: "inactive" }));
    location.hash = "#/firearms";
  };
}

function gunCard(gun) {
  const name = `${gun.make} ${gun.model}`.trim() || "Firearm";
  const thumb = gun.cover_photo_id
    ? `<img class="thumb" alt="" src="${esc(u("api/photos/" + gun.cover_photo_id + "/thumb"))}">`
    : `<div class="ph">${esc((gun.make || "RA").slice(0, 1))}</div>`;
  return `<button class="row list-button" type="button" data-href="#/firearms/${gun.id}">
    ${thumb}
    <span class="grow">
      <span class="title">${esc(name)}</span>
      <span class="small muted">${esc(gun.caliber || "Caliber not set")}${gun.firearm_type ? " · " + esc(gun.firearm_type) : ""}</span>
      <span class="small mono">${gun.serial ? esc(gun.serial) : "No serial"}</span>
      <span class="small muted">${esc(gun.location_name || "Unassigned")} · ${num(gun.rounds_since_cleaning)} since cleaning</span>
      ${gun.status && gun.status !== "owned" ? `<span class="badge status-${esc(gun.status)}">${esc(STATUS_LABELS[gun.status] || gun.status)}</span>` : gun.cleaning_due ? `<span class="badge">Cleaning due</span>` : ""}
    </span>
  </button>`;
}
const STATUS_LABELS = { owned: "Owned", sold: "Sold", transferred: "Transferred", lost: "Lost", stolen: "Stolen" };
const ACCESSORY_KINDS = ["Optic", "Light", "Magazine", "Suppressor", "Sling", "Holster", "Grip", "Laser", "Other"];
function attentionRow(item) {
  const href = item.type === "firearm" ? `#/firearms/${item.id}` : item.type === "license" ? `#/more/licenses/${item.id}` : `#/more/ammo/${item.id}`;
  const icon = item.type === "firearm"
    ? (item.cover_photo_id ? `<img class="thumb thumb-sm" alt="" src="${esc(u("api/photos/" + item.cover_photo_id + "/thumb"))}">` : `<div class="ph thumb-sm">${esc((item.title || "F").slice(0, 1))}</div>`)
    : `<div class="ph thumb-sm ${item.type === "license" ? "ph-license" : "ph-ammo"}">${item.type === "license" ? "ID" : "AM"}</div>`;
  const badges = item.urgent.map((text) => `<span class="badge">${esc(text)}</span>`)
    .concat(item.missing.map((text) => `<span class="badge info">${esc(text)}</span>`)).join("");
  return `<button class="row list-button attn" type="button" data-href="${href}">
    ${icon}
    <span class="grow">
      <span class="title">${esc(item.title)}</span>
      ${item.subtitle ? `<span class="small muted">${esc(item.subtitle)}</span>` : ""}
      <span class="badges">${badges}</span>
    </span>
  </button>`;
}
function ammoRow(line) {
  return `<button class="row list-button" type="button" data-href="#/more/ammo/${line.id}">
    <div class="ph thumb-sm ph-ammo">${esc((line.caliber || "AM").slice(0, 4))}</div>
    <span class="grow">
      <span class="title">${esc(line.label)}</span>
      <span class="small muted">${line.location_name ? esc(line.location_name) + " · " : ""}${line.cost_per_round != null ? money(line.cost_per_round) + "/rd" : "No cost set"}</span>
      ${line.low_stock ? `<span class="badge">Low stock</span>` : ""}
    </span>
    <span class="qty ${line.low_stock ? "warn-text" : ""}">${num(line.on_hand)}<small>rds</small></span>
  </button>`;
}
function rangeRow(day) {
  return `<button class="row list-button" type="button" data-href="#/range/${day.id}">
    <span class="grow">
      <span class="title">${esc(whenLabel(day))}</span>
      <span class="small muted">${esc(day.location || "Location not set")} · ${num(day.gun_count)} guns · ${num(day.total_rounds)} rounds</span>
    </span>
  </button>`;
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
    .concat(locations.map((loc) => `<button type="button" class="chip${String(state.location) === String(loc.id) ? " active" : ""}" data-action="filter-loc" data-value="${loc.id}">${esc(loc.name)}</button>`))
    .concat(`<button type="button" class="chip${state.location === "none" ? " active" : ""}" data-action="filter-loc" data-value="none">Unassigned</button>`);
  main.innerHTML = `
    <input class="search" id="gun-search" placeholder="Search make, model, serial" value="${esc(state.q)}" aria-label="Search firearms">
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
}
function paintGuns() {
  const state = pageData.filter;
  const query = state.q.trim().toLowerCase();
  let guns = pageData.guns.filter((gun) => {
    if (state.location === "none" && gun.location_id) return false;
    if (state.location !== "all" && state.location !== "none" && String(gun.location_id) !== String(state.location)) return false;
    if (!query) return true;
    const hay = [gun.make, gun.model, gun.caliber, gun.serial, gun.firearm_type, gun.location_name].join(" ").toLowerCase();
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
    const name = gun.location_name || "Unassigned";
    if (!groups.has(name)) groups.set(name, []);
    groups.get(name).push(gun);
  });
  host.innerHTML = Array.from(groups.entries()).map(([name, items]) => `
    <h2 class="section-title">${esc(name)}</h2>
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
    : `<button class="empty-photo" type="button" data-action="add-kind" data-kind="gallery">Add a photo</button>`;
  const due = gun.cleaning_due ? `<span class="badge">Cleaning due</span>` : "";
  const interval = gun.cleaning_interval ? `Every ${num(gun.cleaning_interval)} rounds` : "No cleaning interval set";
  const serialPhoto = gun.photos.serial
    ? `<button class="slot" type="button" data-action="zoom" data-url="${esc(u(gun.photos.serial.url))}"><img class="serial-shot" alt="Serial photo" src="${esc(u(gun.photos.serial.thumb_url))}"></button>`
    : `<button class="slot" type="button" data-action="add-kind" data-kind="serial">Add a close-up of the stamped serial</button>`;
  const parts = gun.serials.map((item) => `
    <div class="card">
      <p class="eyebrow">${esc(item.label)}</p>
      <p class="serial-value" style="font-size:22px">${esc(item.serial)}</p>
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
  main.innerHTML = `
    ${statusBanner}
    ${slides}
    <section class="card">
      <p class="eyebrow">Rounds since cleaning</p>
      <p class="rounds-value ${gun.cleaning_due ? "warn-text" : ""}">${num(gun.rounds_since_cleaning)}</p>
      ${meter(gun.rounds_since_cleaning, gun.cleaning_interval)}
      <p class="muted">${num(gun.lifetime_rounds)} lifetime · ${esc(interval)}</p>
      ${due}
      <p class="small muted">Last cleaned ${esc(prettyDate(gun.last_cleaned))}${gun.last_cleaned_time ? " " + esc(gun.last_cleaned_time) : ""} · Last fired ${esc(prettyDate(gun.last_fired))}${gun.last_fired_time ? " " + esc(gun.last_fired_time) : ""}</p>
      <p class="small muted">Rounds after the latest cleaning count, including later the same day.</p>
    </section>
    ${gun.serial ? "" : `<div class="banner">No serial number recorded. Add one before you need it for a report.</div>`}
    <section class="serial-card">
      <p class="serial-label">Serial number</p>
      <p class="serial-value" id="primary-serial">${gun.serial ? esc(gun.serial) : "Not recorded"}</p>
      ${gun.serial ? `<button class="ghost" type="button" data-action="copy-serial">Copy serial</button>` : ""}
      <p class="eyebrow">Serial photo</p>
      ${serialPhoto}
    </section>
    <h2 class="section-title">Other serialized parts</h2>
    ${parts || `<p class="muted">Frame, slide, barrel, or any other stamped part.</p>`}
    <button class="ghost" type="button" data-action="add-part">Add a serial</button>
    <h2 class="section-title">Location</h2>
    <button class="row list-button" type="button" data-href="#/firearms/${id}/edit">
      <span class="grow"><span class="title">${esc(gun.location_name || "Unassigned")}</span><span class="small muted">Change location</span></span>
    </button>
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
    ${gun.notes ? `<section class="card notes">${esc(gun.notes)}</section>` : ""}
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
    ${gun.cleanings.length ? gun.cleanings.map((item) => `<p class="small">${esc(prettyDate(item.cleaned_at))}${item.cleaned_time ? " " + esc(item.cleaned_time) : ""}${item.notes ? " · " + esc(item.notes) : ""}</p>`).join("") : `<p class="muted">No cleanings logged.</p>`}
    <button class="ghost" type="button" data-action="clean-this">Log cleaning</button>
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
  const carousel = document.getElementById("carousel");
  if (carousel) {
    carousel.addEventListener("scroll", () => {
      const index = Math.round(carousel.scrollLeft / Math.max(carousel.clientWidth, 1));
      document.querySelectorAll("#dots .dot").forEach((dot, dotIndex) => dot.classList.toggle("on", dotIndex === index));
    });
  }
  actions["copy-serial"] = async () => {
    try {
      await navigator.clipboard.writeText(gun.serial);
      toast("Serial copied");
    } catch (err) {
      toast(gun.serial);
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
    if (!confirm("Delete this firearm, its photos, and its serials? Range-day totals will drop. If you sold or transferred it, change its status instead to keep the record.")) return;
    await api("api/firearms/" + gun.id, { method: "DELETE" });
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
      <label>Purchase date <input type="date" name="purchase_date" value="${esc(source.purchase_date || "")}"></label>
      <label>Purchase price <input name="purchase_price" inputmode="decimal" value="${source.purchase_price ?? ""}"></label>
      <label>Purchased from <input name="purchased_from" maxlength="160" value="${esc(source.purchased_from || "")}"></label>
      <label>Current value <input name="current_value" inputmode="decimal" value="${source.current_value ?? ""}"></label>
      <label>Cleaning interval (rounds)
        <input name="cleaning_interval" inputmode="numeric" placeholder="500" value="${source.cleaning_interval ?? ""}">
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
      purchase_date: current.purchase_date.value || null,
      purchase_price: current.purchase_price.value === "" ? null : current.purchase_price.value,
      purchased_from: current.purchased_from.value,
      current_value: current.current_value.value === "" ? null : current.current_value.value,
      cleaning_interval: current.cleaning_interval.value === "" ? null : current.cleaning_interval.value,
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

async function renderRange(alive) {
  bar({ title: "Range days", tab: "range", action: `<button class="text-btn" type="button" data-href="#/range/new">Log</button>` });
  const days = await api("api/range-days");
  if (!alive()) return;
  main.innerHTML = `<button class="row list-button shortcut" type="button" data-href="#/more/ammo"><span class="grow"><span class="title">Ammo inventory</span><span class="small muted">Rounds on hand, low stock, what each range day used</span></span><span class="chev">›</span></button>`
    + (days.length ? days.map(rangeRow).join("") : `<p class="empty">No range days yet. Use the + button to log one.</p>`);
}

async function renderRangeDetail(id, alive) {
  const day = await api("api/range-days/" + id);
  if (!alive()) return;
  pageData.day = day;
  pageData.guns = day.guns.map((gun) => ({ ...gun }));
  bar({
    title: whenLabel(day),
    tab: "range",
    back: "#/range",
    action: `<button class="text-btn" type="button" data-href="#/range/${id}/edit">Edit</button>`,
  });
  main.innerHTML = `
    <section class="card">
      <p class="title">${esc(day.location || "Location not set")}</p>
      <p class="muted">${esc(day.weather || "Weather not set")} · <span id="day-total">${num(day.total_rounds)} rounds</span></p>
      ${day.notes ? `<p>${esc(day.notes)}</p>` : ""}
    </section>
    <h2 class="section-title">Rounds</h2>
    <div id="detail-guns"></div>
    <h2 class="section-title">Target photos</h2>
    <div class="photo-grid">
      ${day.photos.map((photo) => `<button type="button" data-action="zoom" data-url="${esc(u(photo.url))}"><img alt="${esc(photo.caption || "Target")}" src="${esc(u(photo.thumb_url))}"></button>`).join("")}
    </div>
    <button class="ghost" type="button" data-action="add-target">Add target photo</button>
    <button class="danger" type="button" data-action="delete-day">Delete range day</button>
  `;
  paintDetailGuns();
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
function paintDetailGuns() {
  const host = document.getElementById("detail-guns");
  if (!host) return;
  host.innerHTML = pageData.guns.map((gun, index) => `
    <div class="card">
      <p class="title">${esc(gun.make)} ${esc(gun.model)}</p>
      <p class="small mono">${esc(gun.serial || "")}</p>
      ${gun.ammo_label ? `<p class="small"><span class="badge info">Ammo</span> ${esc(gun.ammo_label)}</p>` : ""}
      <div class="stepper">
        <button type="button" data-step="-1" data-index="${index}" aria-label="Fewer rounds">−</button>
        <input data-rounds="${index}" inputmode="numeric" value="${gun.rounds}" aria-label="Rounds">
        <button type="button" data-step="1" data-index="${index}" aria-label="More rounds">+</button>
      </div>
    </div>
  `).join("") || `<p class="muted">No firearms on this day.</p>`;
}
let roundTimer = null;
function queueRoundSave() {
  clearTimeout(roundTimer);
  roundTimer = setTimeout(async () => {
    const day = pageData.day;
    if (!day) return;
    try {
      const saved = await send("api/range-days/" + day.id, "PATCH", {
        guns: pageData.guns.map((gun) => ({ firearm_id: gun.firearm_id, rounds: Number(gun.rounds) || 0 })),
      });
      pageData.day = saved;
      const total = document.getElementById("day-total");
      if (total) total.textContent = `${num(saved.total_rounds)} rounds`;
      toast("Rounds saved");
    } catch (error) { toast(error.message); }
  }, 450);
}

async function renderRangeForm(id, alive) {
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
      <label>Weather <input name="weather" maxlength="80" value="${esc(source.weather || "")}"></label>
      <div class="chips" id="weather-chips"></div>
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
  actions["discard-draft"] = () => { Drafts.clear(key); flushDraft = null; render(); };
  actions["pick-gun"] = () => {
    const taken = new Set(pageData.guns.map((gun) => gun.firearm_id));
    const choices = guns.filter((gun) => !taken.has(gun.id) && (gun.status || "owned") === "owned");
    if (!choices.length) return toast(guns.length ? "Every firearm is already on this day" : "Add a firearm first");
    openSheet(`<h2>Add a firearm</h2>${choices.map((gun) => `<button class="sheet-action" type="button" data-action="add-gun" data-id="${gun.id}">${esc(gun.make)} ${esc(gun.model)}<br><span class="small mono">${esc(gun.serial || "")}</span></button>`).join("")}`);
  };
  actions["add-gun"] = (button) => {
    const gun = guns.find((item) => String(item.id) === button.dataset.id);
    if (!gun) return;
    const match = (pageData.ammo || []).filter((line) => line.caliber && gun.caliber && line.caliber.toLowerCase() === gun.caliber.toLowerCase());
    pageData.guns.push({ firearm_id: gun.id, rounds: 0, make: gun.make, model: gun.model, serial: gun.serial, caliber: gun.caliber, ammo_id: match.length === 1 ? match[0].id : null });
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
      <p class="title">${esc(gun.make)} ${esc(gun.model)}</p>
      <p class="small mono">${esc(gun.serial || "")}</p>
      ${ammoPicker(gun, index)}
      <div class="stepper">
        <button type="button" data-step="-1" data-index="${index}" aria-label="Fewer rounds">−</button>
        <input data-rounds="${index}" inputmode="numeric" value="${gun.rounds}" aria-label="Rounds for ${esc(gun.make)} ${esc(gun.model)}">
        <button type="button" data-step="1" data-index="${index}" aria-label="More rounds">+</button>
      </div>
      <button class="danger" type="button" data-action="remove-gun" data-index="${index}">Remove</button>
    </div>
  `).join("") || `<p class="muted">Add each firearm you shot and tap + for rounds.</p>`;
}

async function renderMore(alive) {
  bar({ title: "More", tab: "more" });
  const health = await api("api/health");
  if (!alive()) return;
  main.innerHTML = `
    <p class="muted">Serials, photos, and documents stay in this add-on's data folder. Version ${esc(health.version)}.</p>
    <button class="primary" type="button" id="quick-export">Download full backup</button>
    <button class="row list-button" type="button" data-href="#/more/ammo"><span class="grow"><span class="title">Ammo</span><span class="small muted">Inventory, low-stock alerts, range-day usage</span></span></button>
    <button class="row list-button" type="button" data-href="#/more/accessories"><span class="grow"><span class="title">Accessories</span><span class="small muted">Optics, lights, magazines, moved between guns</span></span></button>
    <button class="row list-button" type="button" data-href="#/more/locations"><span class="grow"><span class="title">Locations</span><span class="small muted">Safes, vehicles, loaned out</span></span></button>
    <button class="row list-button" type="button" data-href="#/more/licenses"><span class="grow"><span class="title">Licenses & documents</span><span class="small muted">Carry licenses, stamps, expiration</span></span></button>
    <button class="row list-button" type="button" data-href="#/more/photos"><span class="grow"><span class="title">Photo location data</span><span class="small muted">Remove GPS from photos saved before 1.1.0</span></span></button>
    <button class="row list-button" type="button" data-href="#/more/backup"><span class="grow"><span class="title">Restore and insurance report</span><span class="small muted">Zip import, printable collection</span></span></button>
    <section class="card">
      <p>Home Assistant backups include everything under <span class="mono">/data</span>. The in-app zip is the copy you can keep somewhere else: the database plus every photo.</p>
    </section>
  `;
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

function accessoryRow(item) {
  return `<button class="row list-button" type="button" data-href="#/more/accessories/${item.id}">
    <div class="ph thumb-sm ph-acc">${esc((item.kind || "AC").slice(0, 2).toUpperCase())}</div>
    <span class="grow">
      <span class="title">${esc(item.label)}${item.quantity > 1 ? ` <span class="muted">×${num(item.quantity)}</span>` : ""}</span>
      <span class="small muted">${esc(item.kind || "Accessory")} · ${esc(item.firearm_label || "Not attached")}</span>
      ${item.serial ? `<span class="small mono">${esc(item.serial)}</span>` : ""}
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
      <span>Serial</span><b class="mono">${esc(item.serial || "—")}</b>
      <span>Quantity</span><b>${num(item.quantity)}</b>
      <span>Purchased</span><b>${esc(prettyDate(item.purchase_date))}</b>
      <span>Price</span><b>${money(item.purchase_price)}</b>
      <span>Value</span><b>${money(item.current_value)}</b>
    </section>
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
      <label>Notes <textarea name="notes">${esc(source.notes || "")}</textarea></label>
      <div class="savebar">
        <p class="form-error" hidden></p>
        <button class="primary" type="submit">Save accessory</button>
      </div>
    </form>
  `;
  const form = document.getElementById("editor");
  const paint = () => { document.getElementById("kind-chips").innerHTML = chipButtons("kind", ACCESSORY_KINDS, form.kind.value); };
  paint();
  form.addEventListener("input", paint);
  actions.submit = async (current) => {
    const button = current.querySelector("[type=submit]");
    button.disabled = true;
    const payload = {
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

async function renderPhotoCleanup(alive) {
  bar({ title: "Photo location data", tab: "more", back: "#/more" });
  const status = await api("api/photo-cleanup");
  if (!alive()) return;
  const last = status.last_run && status.last_run.ran_at;
  main.innerHTML = `
    <section class="card">
      <p>Since 1.1.0, new photos have their GPS location and camera details removed when they are saved. The picture itself is not changed.</p>
      <p>Photos saved before that may still carry location data.</p>
    </section>
    <section class="stats">
      <article class="stat"><b>${num(status.photos_with_location)}</b><span>With GPS location</span></article>
      <article class="stat"><b>${num(status.photos_with_metadata)}</b><span>With any camera data</span></article>
    </section>
    ${last ? `<p class="muted small">Last run ${esc(prettyDate(last))}: ${num(status.last_run.changed)} photos cleaned. Originals are in <span class="mono">${esc(status.last_run.backup_folder || "")}</span>.</p>` : ""}
    ${status.photos_with_metadata ? `
      <form id="cleanup-form">
        <p class="muted">Before anything changes, each original is copied to <span class="mono">/data/backups/location-originals-…</span>, and the copies are checked. Home Assistant backups include that folder, so you can undo it.</p>
        <label class="small"><input type="checkbox" name="sure" style="width:auto"> Copy the originals to the backup folder, then remove location data</label>
        <p class="form-error" hidden></p>
        <button class="primary" type="submit">Remove location from ${num(status.photos_with_metadata)} photos</button>
      </form>` : `<p class="empty">No photos carry location or camera data.</p>`}
  `;
  actions.submit = async (form) => {
    if (!form.sure.checked) return fail(form, new Error("Tick the box to confirm"));
    const button = form.querySelector("[type=submit]");
    button.disabled = true;
    button.textContent = "Working…";
    try {
      const result = await send("api/photo-cleanup", "POST", { confirm: true });
      toast(`Cleaned ${result.changed} photos`);
      render();
    } catch (error) { fail(form, error); button.disabled = false; }
  };
}

async function renderLocations(alive) {
  bar({ title: "Locations", tab: "more", back: "#/more" });
  const locations = await api("api/locations");
  if (!alive()) return;
  main.innerHTML = `
    <form id="editor">
      <label>New location <input name="name" maxlength="100" placeholder="Main safe" required></label>
      <button class="primary" type="submit">Add location</button>
      <p class="form-error" hidden></p>
    </form>
    ${locations.map((loc) => `
      <div class="card">
        <p class="title">${esc(loc.name)}</p>
        <p class="muted small">${num(loc.gun_count)} ${loc.gun_count === 1 ? "firearm" : "firearms"}</p>
        <button class="ghost" type="button" data-action="rename-loc" data-id="${loc.id}" data-name="${esc(loc.name)}">Rename</button>
        <button class="danger" type="button" data-action="delete-loc" data-id="${loc.id}">Delete</button>
      </div>
    `).join("") || `<p class="empty">No locations yet. Add the places you keep firearms.</p>`}
  `;
  actions.submit = async (form) => {
    try {
      await send("api/locations", "POST", { name: form.elements.name.value });
      toast("Location added");
      render();
    } catch (error) { fail(form, error); }
  };
  actions["rename-loc"] = (button) => {
    openSheet(`<h2>Rename</h2><form id="rename-form"><label>Name <input name="name" value="${esc(button.dataset.name)}" required></label><button class="primary" type="button" data-action="rename-save" data-id="${button.dataset.id}">Save</button></form>`);
  };
  actions["rename-save"] = async (button) => {
    const name = document.querySelector("#rename-form [name=name]").value;
    try {
      await send("api/locations/" + button.dataset.id, "PATCH", { name });
      closeSheet();
      toast("Saved");
      render();
    } catch (error) { toast(error.message); }
  };
  actions["delete-loc"] = async (button) => {
    if (!confirm("Delete this location? It has to be empty.")) return;
    try {
      await api("api/locations/" + button.dataset.id, { method: "DELETE" });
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
      <p class="serial-value">${item.license_number ? esc(item.license_number) : "Not recorded"}</p>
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
          ${guns.map((gun) => `<option value="${gun.id}"${String(source.firearm_id) === String(gun.id) ? " selected" : ""}>${esc(gun.make)} ${esc(gun.model)}${gun.serial ? " · " + esc(gun.serial) : ""}</option>`).join("")}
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

async function renderBackup(alive) {
  bar({ title: "Backup", tab: "more", back: "#/more" });
  if (!alive()) return;
  main.innerHTML = `
    <section class="card">
      <p>A full backup is a zip of the database and every photo, serial, license, and range day. Restoring replaces what is in the add-on now. A safety copy is written to <span class="mono">/data/backups</span> first.</p>
      <p>Home Assistant backups already include <span class="mono">/data</span>. Download a zip when you want a copy you can hold onto yourself.</p>
    </section>
    <button class="primary" type="button" id="export-again">Download full backup</button>
    <h2 class="section-title">Insurance / theft report</h2>
    <p class="muted">Includes photos, serials, locations, and license numbers. It is not sent to MQTT.</p>
    <button class="ghost" type="button" id="get-pdf">Download PDF</button>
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
function start() {
  if (!location.hash) location.hash = "#/";
  else render();
}
if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
else start();
