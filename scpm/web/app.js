/* SC Profile Manager web interface. Talks to scpm/webapi.py through pywebview
   (window.pywebview.api) or, with ?dev in the URL, through the dev server. */
"use strict";

// ------------------------------------------------------------------ bridge
const DEV = new URLSearchParams(location.search).has("dev");
class ApiError extends Error { constructor(msg, kind) { super(msg); this.kind = kind; } }
async function call(name, ...args) {
  let r;
  if (DEV) {
    const res = await fetch("/api/" + name, { method: "POST", body: JSON.stringify(args) });
    r = await res.json();
  } else {
    r = await window.pywebview.api[name](...args);
  }
  if (r && typeof r === "object" && r.error) throw new ApiError(r.error, r.kind);
  return r;
}
const api = new Proxy({}, { get: (_, name) => (...a) => call(name, ...a) });

// ------------------------------------------------------------------ helpers
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const SEP = "\x1f";
const shortName = (d) => d.replace(/^VKBsim Gladiator /, "").replace(/ \((half [A-Z])\)$/, " · $1");

function toast(msg, kind = "") {
  const t = document.createElement("div");
  t.className = "toast " + kind;
  t.textContent = msg;
  $("#toasts").appendChild(t);
  setTimeout(() => t.remove(), kind === "err" ? 9000 : 5000);
}
async function run(fn) {          // run an action, show errors as a message
  try { return await fn(); }
  catch (e) { await alertBox(e.kind === "game_running" ? "Star Citizen is running" : "Something went wrong", e.message); return null; }
}

// ------------------------------------------------------------------ modal
function modal({ title, body = "", buttons = [], wide = false, onOpen }) {
  return new Promise((resolve) => {
    const back = $("#modal-back");
    back.innerHTML = `<div class="modal ${wide ? "wide" : ""}" role="dialog" aria-modal="true" aria-label="${esc(title)}">
      <div class="modal-head"><h2>${esc(title)}</h2></div><div class="modal-body"></div><div class="modal-foot"></div></div>`;
    const m = $(".modal", back);
    const bodyEl = $(".modal-body", m);
    if (typeof body === "string") bodyEl.innerHTML = body; else bodyEl.appendChild(body);
    const close = (v) => { back.hidden = true; back.innerHTML = ""; document.removeEventListener("keydown", key); resolve(v); };
    const ctx = { close, el: m };
    for (const b of buttons) {
      const btn = document.createElement("button");
      btn.className = "btn " + (b.primary ? "primary" : "") + (b.danger ? " danger" : "");
      btn.textContent = b.label;
      btn.onclick = async () => { const v = b.value !== undefined ? b.value : await b.click?.(ctx); if (v !== undefined) close(v); };
      $(".modal-foot", m).appendChild(btn);
    }
    const key = (e) => {
      if (e.key === "Escape" && !ctx.capturing) close(null);
      if (e.key === "Enter" && !ctx.capturing && e.target.tagName === "INPUT") {
        const p = $$(".modal-foot .btn.primary", m)[0]; if (p) p.click();
      }
    };
    document.addEventListener("keydown", key);
    back.hidden = false;
    onOpen?.(ctx);
    const f = $("input, select, textarea", m) || $(".modal-foot .btn.primary", m);
    f?.focus();
  });
}
const alertBox = (title, text) => modal({ title, body: `<p>${esc(text)}</p>`, buttons: [{ label: "OK", primary: true, value: true }] });
const confirmBox = (title, text, ok = "OK") => modal({ title, body: `<p>${esc(text)}</p>`,
  buttons: [{ label: "Cancel", value: false }, { label: ok, primary: true, value: true }] });
function promptBox(title, label, value = "", list = []) {
  const id = "dl" + Math.random().toString(36).slice(2);
  return modal({ title, body: `<p>${esc(label)}</p><input class="field" value="${esc(value)}" ${list.length ? `list="${id}"` : ""}>
      ${list.length ? `<datalist id="${id}">${list.map((x) => `<option value="${esc(x)}">`).join("")}</datalist>` : ""}`,
    buttons: [{ label: "Cancel", value: null }, { label: "OK", primary: true, click: (c) => $("input", c.el).value }] });
}
function textBox(title, text, saveName = "") {
  const btns = [{ label: "Copy", click: () => { navigator.clipboard?.writeText(text); toast("Copied."); } }];
  if (saveName) btns.push({ label: "Save as…", click: () => run(async () => { const r = await api.save_text(text, saveName); if (r.message) toast(r.message, "ok"); }) });
  btns.push({ label: "Close", primary: true, value: true });
  return modal({ title, wide: true, body: `<pre>${esc(text)}</pre>`, buttons: btns });
}
function helpHtml(e) {
  if (!e) return "";
  const facts = (e.facts || []).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("");
  return `<h3>${esc(e.title)}</h3><p>${esc(e.summary)}</p>
    ${e.details ? `<div class="details-text">${esc(e.details)}</div>` : ""}
    ${facts ? `<dl class="facts">${facts}</dl>` : ""}`;
}

// ------------------------------------------------------------------ state
const S = {
  view: "bindings", app: null, rows: [], rowEls: new Map(), inputRows: new Map(), selKey: "",
  query: "", pressedOnly: false, jump: true, unbound: (() => { try { return localStorage.getItem("scpm.onlyChanged") !== "1"; } catch { return true; } })(), ids: false, filterInput: "", cat: "", dev: "",
  liveSeq: 0, active: new Set(), last: "", devices: [], testGuid: "", dirty: false,
  layout: (() => { try { return localStorage.getItem("scpm.layout") || "grouped"; } catch { return "grouped"; } })(),
};

// ------------------------------------------------------------------ navigation
function show(view) {
  S.view = view;
  $$(".nav-item[data-view]").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  $$(".view").forEach((v) => v.classList.toggle("active", v.id === "view-" + view));
  ({ backups: loadBackups, devices: loadDevicesView, vkb: loadVkb, tuning: loadTuning, test: () => drawTest(true),
     patch: loadPatch, mods: () => { loadVjoy(); loadMods(false); }, settings: loadSettings })[view]?.();
}
$$(".nav-item[data-view]").forEach((b) => (b.onclick = () => show(b.dataset.view)));

async function applyHelpTitles() {
  const els = $$("[data-help]");
  const keys = [...new Set(els.map((e) => e.dataset.help))];
  try {
    const t = await api.help_topics(keys);
    els.forEach((e) => { if (t[e.dataset.help]) e.title = t[e.dataset.help]; });
  } catch { /* hover text is optional */ }
}

// ------------------------------------------------------------------ channel & status
function renderChannels() {
  const seg = $("#channel-seg");
  seg.innerHTML = S.app.channels.map((c) => `<button class="${c === S.app.channel ? "on" : ""}" data-ch="${esc(c)}">${esc(c)}</button>`).join("");
  $$("button", seg).forEach((b) => (b.onclick = async () => {
    if (b.dataset.ch === S.app.channel) return;
    if (S.dirty && !(await confirmBox("Unsaved changes", "You have unsaved binding changes. Discard them?", "Discard"))) return;
    const r = await run(() => api.set_channel(b.dataset.ch));
    if (r) { S.app = r; renderChannels(); renderProfiles(); await loadBindings(); await refreshDeviceCards(); loadCopyNote(); }
  }));
  seg.title = S.app.client_dir;
}
async function pollStatus() {
  try {
    const r = await api.status();
    if (S.gameNames !== undefined && r.game_names !== S.gameNames && S.view === "bindings") loadBindings();   // game names arrived
    S.gameNames = r.game_names;
    if (r.file_reloaded) { toast(`${r.file_reloaded.trim()} changed on disk (the game saves it when it closes), so it was reloaded.`, "ok"); loadBindings(); }
    if (r.file_changed) toast(`${r.file_changed.trim()} changed on disk while you have unsaved edits. Revert to load the new version, or Save to keep yours.`, "err");
    const el = $("#game-status");
    el.style.color = r.game_running ? "var(--bad)" : "var(--ok)";
    $("b span:last-child", el).textContent = r.game_running ? "Star Citizen running" : "Game closed";
    $(".small", el).textContent = r.game_running ? "Close it to save changes" : "Safe to save changes";
    $(".small", el).style.color = "var(--dim)";
  } catch { /* ignore */ }
  setTimeout(pollStatus, 5000);
}

// ------------------------------------------------------------------ bindings
function renderProfiles() {
  const sel = $("#profile-select");
  sel.innerHTML = S.app.profiles.map((p) => `<option ${p === S.app.profile ? "selected" : ""}>${esc(p)}</option>`).join("")
    || "<option>No profiles found</option>";
}
$("#profile-select").onchange = async (e) => {
  if (S.dirty && !(await confirmBox("Unsaved changes", "You have unsaved binding changes. Discard them?", "Discard"))) {
    e.target.value = S.app.profile; return;
  }
  const r = await run(() => api.load_profile(e.target.value));
  if (r) { S.app = r; S.selKey = ""; await loadBindings(); }
};
$("#bind-search").oninput = (e) => { S.query = e.target.value; clearTimeout(S.qt); S.qt = setTimeout(loadBindings, 150); };
function chip(id, prop, after) {
  $(id).onclick = () => { S[prop] = !S[prop]; $(id).classList.toggle("on", S[prop]); after?.(); };
}
// "Only my changes" hides actions left on the game's defaults; off by default, remembered
function setOnlyChanged(on) {
  S.unbound = !on; $("#chip-unbound").classList.toggle("on", on);
  try { localStorage.setItem("scpm.onlyChanged", on ? "1" : "0"); } catch { /* ignore */ }
  loadBindings();
}
$("#chip-unbound").classList.toggle("on", !S.unbound);
$("#chip-unbound").onclick = () => setOnlyChanged(S.unbound);
chip("#chip-ids", "ids", () => loadBindings());
chip("#chip-jump", "jump");
chip("#chip-pressed", "pressedOnly", () => { if (!S.pressedOnly) S.filterInput = ""; else S.filterInput = S.last; loadBindings(); });

function setDirty(d) { S.dirty = d; $("#save-btn").disabled = !d; }

const DEV_NAMES = { kb1: "Keyboard", mo1: "Mouse", gp1: "Gamepad" };
function devLabel(c) {
  if (DEV_NAMES[c]) return DEV_NAMES[c];
  const d = (S.devices || []).find((x) => "js" + x.slot === c);
  return d?.role ? `${c} · ${d.role}` : c;
}
function drawDevFilter(cols) {
  const el = $("#bind-dev-filter");
  el.innerHTML = [["", "All devices"], ...cols.filter((c) => c !== "gp1").map((c) => [c, devLabel(c)])]
    .map(([c, t]) => `<button class="${S.dev === c ? "on" : ""}" data-dev="${c}">${esc(t)}</button>`).join("");
  $$("button", el).forEach((b) => (b.onclick = () => { S.dev = b.dataset.dev; loadBindings(); }));
}
function drawCats(cats) {
  const el = $("#bind-cats");
  const total = cats.reduce((a, c) => a + c.count, 0);
  el.innerHTML = [{ name: "", label: "All sections", count: total }, ...cats]
    .map((c) => `<button class="${S.cat === c.name ? "on" : ""} ${c.count ? "" : "empty"}" data-cat="${esc(c.name)}">
      <span>${esc(c.label || c.name)}</span><span class="n">${c.count}</span></button>`).join("");
  $$("button", el).forEach((b) => (b.onclick = () => { S.cat = b.dataset.cat; loadBindings(); }));
}
// collapsed group headers, remembered between runs
const COLLAPSED = new Set((() => { try { return JSON.parse(localStorage.getItem("scpm.collapsed") || "[]"); } catch { return []; } })());
function saveCollapsed() { try { localStorage.setItem("scpm.collapsed", JSON.stringify([...COLLAPSED])); } catch { /* ignore */ } }
function setSect(group, shut) {
  if (shut) COLLAPSED.add(group); else COLLAPSED.delete(group);
  saveCollapsed();
  $$(`#bind-table tr.sect, #bind-table .grp`).forEach((tr) => { if (tr.dataset.sect === group) tr.classList.toggle("shut", shut); });
  $$(`#bind-table tr[data-g]`).forEach((tr) => { if (tr.dataset.g === group) tr.classList.toggle("hide", shut); });
  $("#collapse-all").textContent = COLLAPSED.size ? "Expand all" : "Collapse all";
}
$("#collapse-all").onclick = () => {
  const tree = $$("#bind-table .grp").map((g) => g.dataset.sect);
  const groups = tree.length ? tree : [...new Set(S.rows.map((r) => r.group))];
  const shut = !COLLAPSED.size;
  if (!shut) COLLAPSED.clear(); else groups.forEach((g) => COLLAPSED.add(g));
  saveCollapsed(); loadBindings();
};
// ------------------------------------------------------------------ grouped list (sections > groups > settings > versions)
// How to use each kind of version; the server tells the kind (scpm/grouping.py)
const KIND_TAG = { stk: "axis", sld: "axis", rel: "axis", inv: "axis", mouse: "mouse" };
const VERB = { pitch: ["tip the nose up or down", "turns", "turning"], yaw: ["swing the nose left or right", "turns", "turning"],
  roll: ["roll the ship", "rolls", "rolling"], "strafe up / down": ["slide the ship up or down", "slides", "pushing"],
  "strafe left / right": ["slide the ship left or right", "slides", "pushing"], throttle: ["push the ship forward or back", "pushes", "pushing"] };
function howText(kind, setting) {
  const n = esc(setting.toLowerCase()), v = VERB[setting.toLowerCase()];
  switch (kind) {
    case "stk": return v ? `<b>For a stick axis.</b> Tilt the stick to ${v[0]}. The further you tilt it, the faster it ${v[1]}. Let go and it stops ${v[2]}.`
      : `<b>For a stick axis.</b> Move the stick or axis to control ${n}. The further you move it, the stronger it acts. Let it go back to centre and it stops.`;
    case "sld": return `<b>For a slider or throttle lever.</b> Where you leave the slider sets the ${n}. All the way down is the lowest, and all the way up is full.`;
    case "rel": return `<b>For a twist or wheel.</b> Turning it nudges the ${n} up or down from where it is now. When you stop turning, it stays put.`;
    case "mouse": return "<b>For the mouse.</b> Moving the mouse controls this. You only need it if you fly with a mouse.";
    case "inv": return "<b>For an axis, reversed.</b> The same as the normal version but backwards, so pushing forward acts like pulling back. Use it instead of the normal one if your axis feels upside-down.";
    case "hold": return "<b>For a button.</b> Hold the button and it keeps working until you let go.";
    case "tap": return "<b>For a button.</b> Each press moves it one step.";
    case "long": return "<b>For a button, long press.</b> Press and hold for about a second. This lets one button do two jobs: a quick press does one thing and a long press does another.";
    case "short": return "<b>For a button, quick press.</b> A quick press and release. It often shares a button with a long-press version.";
    case "dbl": return "<b>For a button, double press.</b> Press it twice quickly.";
    case "tog": return "<b>For a button.</b> Press once to turn it on, and press again to turn it off.";
    case "on": return "<b>For a button or switch.</b> Always turns it on, never off. Handy for a flip switch: put this on one position and the \"off\" version on the other.";
    case "off": return "<b>For a button or switch.</b> Always turns it off, never on. Pair it with the \"on\" version on a flip switch.";
    default: return "<b>For a button.</b> Press it once to do this.";
  }
}
// short device names on the chips, one colour per stick
function chipDev(c) {
  if (c === "kb1") return "Key";
  if (c === "mo1") return "Mouse";
  if (c === "gp1") return "Pad";
  const d = (S.devices || []).find((x) => "js" + x.slot === c);
  return d?.role || c;            // the stick's role (Devices page) or its slot; colour matches the card above
}
const devClass = (c) => (c.startsWith("js") ? "d" + Math.min(+c.slice(2) || 1, 6) : "dk");
function rowChips(row, cols) {
  const out = [];
  cols.forEach((c) => {
    const v = row.cells[c], dv = (row.defaults || {})[c];
    if (v && v !== "(unbound)") out.push({ c, v, mine: true });
    else if (!v && dv && c !== "gp1") out.push({ c, v: dv, mine: false });   // gamepad defaults only add noise
  });
  return out;
}
const chipHtml = (x) => `<span class="bchip inp ${devClass(x.c)} ${x.mine ? "" : "dflt"}" data-in="${x.mine ? esc(x.c + "_" + x.v) : ""}"
  title="${esc(x.mine ? "Your binding" : "Game default (you have not changed it)")} · ${esc(x.c)}">${esc(chipDev(x.c))} · ${esc(x.v)}</span>`;
function chipsHtml(list, max = 0) {
  if (!list.length) return `<span class="nb">Not bound</span>`;
  const shown = max ? list.slice(0, max) : list;
  return shown.map(chipHtml).join("") + (max && list.length > max ? `<span class="nb">+${list.length - max} more</span>` : "");
}
const ibtn = (id, label) => `<button class="ib" data-info="${id}" aria-expanded="false" aria-label="What is ${esc(label)}?">i</button>`;
const OPEN = new Set((() => { try { return JSON.parse(localStorage.getItem("scpm.open") || "[]"); } catch { return []; } })());
function saveOpen() { try { localStorage.setItem("scpm.open", JSON.stringify([...OPEN].slice(-300))); } catch { /* ignore */ } }
function drawTree(r, wrap) {
  const rows = r.rows, cols = r.columns;
  const searching = !!(S.query || (S.pressedOnly && S.filterInput) || S.dev);
  let uid = 0;
  const allRows = (st) => st.rows.concat(...st.subs.map(allRows));
  const varRow = (i, setting) => {
    const row = rows[i], id = "v" + (uid++);
    return `<div class="vr ${row.changed ? "changed" : ""}" data-i="${i}">
      <span class="vn"><span title="${esc(row.id)}">${esc(row.action)}</span><span class="tag">${KIND_TAG[row.kind] || "button"}</span>${ibtn(id, row.action)}</span>
      <span class="chips">${chipsHtml(rowChips(row, cols))}</span></div>
      <div class="info" id="${id}" hidden><p>${howText(row.kind, setting)}</p>${row.desc ? `<p class="gs">The game says: ${esc(row.desc)}</p>` : ""}</div>`;
  };
  const setting = (st, path, sub) => {
    const id = "s" + (uid++), all = allRows(st), key = path + "/" + st.name;
    if (st.rows.length === 1 && !st.subs.length) {       // one version: a plain row, no drop-down
      const i = st.rows[0], row = rows[i];
      return `<div class="st one ${sub ? "sub" : ""}"><div class="sh vr ${row.changed ? "changed" : ""}" data-i="${i}"><span class="chev"></span>
        <span class="sn"><span title="${esc(row.id)}">${esc(st.name)}</span><span class="tag">${KIND_TAG[row.kind] || "button"}</span>${ibtn(id, st.name)}</span>
        <span class="chips">${chipsHtml(rowChips(row, cols))}</span></div>
        <div class="info" id="${id}" hidden>${st.info ? `<p>${esc(st.info)}</p>` : ""}<p>${howText(row.kind, st.name)}</p>${row.desc && row.desc !== st.info ? `<p class="gs">The game says: ${esc(row.desc)}</p>` : ""}</div></div>`;
    }
    const mine = all.flatMap((i) => rowChips(rows[i], cols).filter((x) => x.mine));
    const summary = mine.length ? mine : all.flatMap((i) => rowChips(rows[i], cols));
    const open = searching || OPEN.has(key);
    const nSub = st.subs.length;
    return `<div class="st ${open ? "open" : ""} ${sub ? "sub" : ""}" data-key="${esc(key)}">
      <div class="sh"><span class="chev" aria-hidden="true">▸</span>
        <span class="sn"><span>${esc(st.name)}</span>${ibtn(id, st.name)}<span class="n">${nSub ? `${nSub} group${nSub > 1 ? "s" : ""} · ` : ""}${all.length} version${all.length > 1 ? "s" : ""}</span></span>
        <span class="chips">${chipsHtml(summary, 3)}</span></div>
      <div class="info" id="${id}" hidden><p>${st.info ? esc(st.info) : `The game gives no description for this one yet. Open it to see the ${all.length} ways to control it.`}</p></div>
      <div class="sv">${st.rows.map((i) => varRow(i, st.name)).join("")}${st.subs.map((x) => setting(x, key, true)).join("")}</div></div>`;
  };
  const body = r.tree.map((sec) => {
    let h = S.cat ? "" : `<div class="tsec">${esc(sec.name)}</div>`;
    h += sec.groups.map((g) => {
      const gk = sec.name + "/" + g.name, shut = !searching && COLLAPSED.has(gk), id = "g" + (uid++);
      const n = g.settings.length;
      return `<div class="grp ${shut ? "shut" : ""}" data-sect="${esc(gk)}">
        <div class="gh"><span class="chev" aria-hidden="true">▾</span><span class="gn">${esc(g.name)}</span>${ibtn(id, g.name)}<span class="n">${n} setting${n > 1 ? "s" : ""}</span></div>
        <div class="info ginfo" id="${id}" hidden><p>${esc(g.info)}</p></div>
        <div class="gb">${g.settings.map((st) => setting(st, gk)).join("")}</div></div>`;
    }).join("");
    return h;
  }).join("");
  wrap.innerHTML = rows.length
    ? `<div class="tree">${body}</div>`
      + (!S.unbound && !S.query && r.have_defaults ? `<p class="small muted" style="margin:12px 16px">Only actions you have changed are listed. Actions left on the game's defaults are hidden: <button class="btn sm" id="show-all-inline">Show all actions</button></p>` : "")
    : `<div class="empty">Nothing here${S.dev ? ` is bound on ${esc(devLabel(S.dev))}` : ""}${S.query ? ` matches "${esc(S.query)}"` : ""}. Try All sections${S.dev ? " or All devices" : ""}.</div>`;
  $("#show-all-inline")?.addEventListener("click", () => setOnlyChanged(false));
  $("#collapse-all").textContent = COLLAPSED.size ? "Expand all" : "Collapse all";
  $$(".layout-seg button").forEach((b) => b.classList.toggle("on", b.dataset.layout === (S.ids ? "game" : S.layout)));
  S.rowEls = new Map(); S.inputRows = new Map();
  $$(".vr[data-i]", wrap).forEach((el) => {
    const row = rows[+el.dataset.i];
    S.rowEls.set(row.key, el);
    row.inputs.forEach((inp) => { if (!S.inputRows.has(inp)) S.inputRows.set(inp, []); S.inputRows.get(inp).push(el); });
  });
}
// one click handler for the whole list
$("#bind-table").addEventListener("click", (e) => {
  const ib = e.target.closest(".ib");
  if (ib) {
    e.stopPropagation();
    const box = document.getElementById(ib.dataset.info);
    if (box) { box.hidden = !box.hidden; ib.setAttribute("aria-expanded", String(!box.hidden)); }
    return;
  }
  const gh = e.target.closest(".gh");
  if (gh) { const g = gh.parentElement; setSect(g.dataset.sect, !g.classList.contains("shut")); return; }
  const vr = e.target.closest(".vr[data-i]");
  if (vr) { selectRow(S.rows[+vr.dataset.i].key); return; }
  const sh = e.target.closest(".sh");
  if (sh) {
    const st = sh.parentElement, open = !st.classList.contains("open");
    st.classList.toggle("open", open);
    if (open) OPEN.add(st.dataset.key); else OPEN.delete(st.dataset.key);
    saveOpen();
  }
});
$("#bind-table").addEventListener("dblclick", (e) => {
  const vr = e.target.closest(".vr[data-i]");
  if (vr) editBinding(S.rows[+vr.dataset.i].key);
});
// show a row that sits in a closed setting or group
function reveal(el) {
  for (let p = el.parentElement; p && p.id !== "bind-table"; p = p.parentElement) {
    if (p.classList.contains("st") && !p.classList.contains("open") && !p.classList.contains("one")) p.classList.add("open");
    if (p.classList.contains("grp") && p.classList.contains("shut")) setSect(p.dataset.sect, false);
  }
}
$$(".layout-seg button").forEach((b) => (b.onclick = () => {
  S.layout = b.dataset.layout; if (S.ids) { S.ids = false; $("#chip-ids").classList.remove("on"); }
  try { localStorage.setItem("scpm.layout", S.layout); } catch { /* ignore */ }
  loadBindings();
}));
async function loadBindings() {
  let r = await run(() => api.bindings(S.query, S.unbound, S.ids, S.pressedOnly ? S.filterInput : "", S.cat, S.dev, S.ids ? "game" : S.layout));
  if (!r) return;
  if (S.cat && !r.categories.some((c) => c.name === S.cat)) {   // section gone (other profile)
    S.cat = ""; r = await run(() => api.bindings(S.query, S.unbound, S.ids, S.pressedOnly ? S.filterInput : "", "", S.dev, S.ids ? "game" : S.layout));
    if (!r) return;
  }
  S.rows = r.rows;
  setDirty(!!r.dirty);
  const wrap = $("#bind-table");
  drawCats(r.categories || []);
  S.cols = r.columns; drawDevFilter(r.columns);
  if (!r.columns.length) { wrap.innerHTML = `<div class="empty">${esc(r.empty)}</div>`; $("#bind-count").textContent = ""; renderDetail(); return; }
  if (r.tree) { drawTree(r, wrap); finishBindings(r); return; }
  const head = r.columns.map((c) => `<th class="${c === S.dev ? "devcol" : ""}" title="${esc(r.devices[c] || "")}">${esc(DEV_NAMES[c] || c)}</th>`).join("");
  const span = r.columns.length + 1;
  let lastCat = "", lastSect = "";
  const dupes = new Set(), seen = new Set();          // same name twice in one group: show the game ID too
  r.rows.forEach((row) => { const k = row.group + "\x1f" + row.action; if (seen.has(k)) dupes.add(k); seen.add(k); });
  const searching = !!(S.query || (S.pressedOnly && S.filterInput));
  const body = r.rows.map((row, i) => {
    let h = "";
    if (!S.cat && row.category !== lastCat) { h += `<tr class="cat"><td colspan="${span}">${esc(row.category)}</td></tr>`; lastSect = ""; }
    const shut = !searching && COLLAPSED.has(row.group);
    if (row.group !== lastSect) h += `<tr class="sect ${shut ? "shut" : ""}" data-sect="${esc(row.group)}"><td colspan="${span}"><span class="chev" aria-hidden="true">▾</span>${esc(row.group)}<span class="n">${r.rows.filter((x) => x.group === row.group).length}</span></td></tr>`;
    lastCat = row.category; lastSect = row.group;
    const dup = dupes.has(row.group + "\x1f" + row.action);
    return h + `<tr data-i="${i}" data-g="${esc(row.group)}" class="${row.changed ? "changed" : ""} ${shut ? "hide" : ""}">
      <td class="two" title="${esc(row.id)}"><b>${esc(row.action)}</b>${dup ? `<span class="mono">${esc(row.id)}</span>` : ""}</td>
      ${r.columns.map((c) => { const v = row.cells[c], dv = (row.defaults || {})[c];
        if (!v && dv) return `<td class="inp dflt ${c === S.dev ? "devcol" : ""}" title="Game default (you have not changed it)">${esc(dv)}</td>`;
        return `<td class="inp ${c === S.dev ? "devcol" : ""} ${v === "(unbound)" ? "unbound" : ""}" data-in="${v && v !== "(unbound)" ? esc(c + "_" + v) : ""}">${esc(v || "")}</td>`; }).join("")}
    </tr>`;
  }).join("");
  wrap.innerHTML = r.rows.length
    ? `<table class="tbl"><thead><tr><th>Action</th>${head}</tr></thead><tbody>${body}</tbody></table>`
      + (!S.unbound && !S.query && r.have_defaults ? `<p class="small muted" style="margin:12px 16px">Only actions you have changed are listed. Actions left on the game's defaults are hidden: <button class="btn sm" id="show-all-inline">Show all actions</button></p>` : "")
    : `<div class="empty">Nothing here${S.dev ? ` is bound on ${esc(devLabel(S.dev))}` : ""}${S.query ? ` matches "${esc(S.query)}"` : ""}. Try All sections${S.dev ? " or All devices" : ""}.</div>`;
  $("#show-all-inline")?.addEventListener("click", () => setOnlyChanged(false));
  $$("tr.sect", wrap).forEach((tr) => (tr.onclick = () => setSect(tr.dataset.sect, !tr.classList.contains("shut"))));
  $("#collapse-all").textContent = COLLAPSED.size ? "Expand all" : "Collapse all";
  S.rowEls = new Map(); S.inputRows = new Map();
  $$("tbody tr[data-i]", wrap).forEach((tr) => {
    const row = S.rows[+tr.dataset.i];
    S.rowEls.set(row.key, tr);
    row.inputs.forEach((inp) => { if (!S.inputRows.has(inp)) S.inputRows.set(inp, []); S.inputRows.get(inp).push(tr); });
    tr.onclick = () => selectRow(row.key);
    tr.ondblclick = () => editBinding(row.key);
  });
  finishBindings(r);
}
function finishBindings(r) {
  const devs = Object.entries(r.devices).map(([k, v]) => `${k} = ${v}`).join(", ");
  $("#bind-count").textContent = `${r.rows.length} of ${r.total} actions · ${r.file}` + (S.pressedOnly && S.filterInput ? ` · only ${S.filterInput.replace("_", " ")}` : "");
  $("#bind-count").title = devs;
  S.gameNames = r.game_names;
  const note = $("#names-note");
  note.hidden = !!r.game_names;
  $("#names-note-text").textContent = r.game_names ? "" : (S.patchError
    ? `Could not load the game's names: ${S.patchError.split("\n")[0]}`
    : "Action names are the app's own guesses until the game's names are loaded.");
  lightRows();
  if (S.selKey && S.rowEls.has(S.selKey)) selectRow(S.selKey, false); else renderDetail();
}
async function selectRow(key, scroll = false) {
  S.selKey = key;
  S.rowEls.forEach((tr, k) => tr.classList.toggle("sel", k === key));
  if (scroll && S.rowEls.get(key)) { reveal(S.rowEls.get(key)); S.rowEls.get(key).scrollIntoView({ block: "nearest" }); }
  const e = await run(() => api.action_info(key));
  renderDetail(e);
}
function renderDetail(e) {
  const d = $("#bind-detail");
  if (!e) { d.innerHTML = `<p class="muted">Select an action to see what it does. Double-click a row to change it. Rows light up while you press their button.</p>`; return; }
  d.innerHTML = helpHtml(e) + `<div><button class="btn primary" id="edit-btn">Change binding…</button></div>`;
  $("#edit-btn").onclick = () => editBinding(S.selKey);
}
$("#save-btn").onclick = () => run(async () => {
  const r = await api.save_profile();
  toast(r.message, "ok"); await loadBindings();
});
$("#revert-btn").onclick = async () => {
  if (S.dirty && !(await confirmBox("Revert", "Throw away your unsaved changes and reload the file?", "Revert"))) return;
  const r = await run(() => api.revert()); if (r) { S.app = r; await loadBindings(); }
};

// keyboard -> Star Citizen key names
const KEYS = { Space: "space", Enter: "enter", Escape: "escape", Tab: "tab", Backspace: "backspace", ArrowUp: "up",
  ArrowDown: "down", ArrowLeft: "left", ArrowRight: "right", Insert: "insert", Delete: "delete", Home: "home", End: "end",
  PageUp: "pgup", PageDown: "pgdn", ShiftLeft: "lshift", ShiftRight: "rshift", ControlLeft: "lctrl", ControlRight: "rctrl",
  AltLeft: "lalt", AltRight: "ralt", CapsLock: "capslock", Minus: "minus", Equal: "equals", BracketLeft: "lbracket",
  BracketRight: "rbracket", Semicolon: "semicolon", Quote: "apostrophe", Comma: "comma", Period: "period", Slash: "slash",
  Backslash: "backslash", Backquote: "grave", PrintScreen: "print", Pause: "pause", ScrollLock: "scrolllock",
  NumLock: "numlock", NumpadAdd: "np_add", NumpadSubtract: "np_subtract", NumpadMultiply: "np_multiply",
  NumpadDivide: "np_divide", NumpadEnter: "np_enter", NumpadDecimal: "np_period" };
const MODS = new Set(["lshift", "rshift", "lctrl", "rctrl", "lalt", "ralt"]);
function scKey(code) {
  if (KEYS[code]) return KEYS[code];
  let m = code.match(/^Key([A-Z])$/); if (m) return m[1].toLowerCase();
  m = code.match(/^Digit(\d)$/); if (m) return m[1];
  m = code.match(/^F(\d+)$/); if (m) return "f" + m[1];
  m = code.match(/^Numpad(\d)$/); if (m) return "np_" + m[1];
  return null;
}

async function editBinding(key) {
  if (!key) return;
  const info = await run(() => api.edit_info(key));
  if (!info) return;
  const rows = info.rows.map((r) => ({ ...r }));
  const body = document.createElement("div");
  body.style.cssText = "display:flex;flex-direction:column;gap:12px";
  body.innerHTML = `<p>${esc(info.help.summary)}</p>
    <p class="small">Type an input (button5, x, rotz, lalt+f). <b>Unbind</b> clears the game default, <b>Default</b> removes your override.</p>
    <div class="edit-rows">${rows.map((r, i) => `
      <span class="dev" title="${esc(r.name)}">${esc(r.dev)}</span>
      <input class="field mono" data-i="${i}" value="${esc(r.value)}" placeholder="${r.default ? "game default: " + esc(r.default) : "not bound by default"}" aria-label="${esc(r.dev)} input">
      <span class="state" data-s="${i}"></span>
      <button class="btn sm" data-unbind="${i}">Unbind</button>
      <span style="display:flex;gap:6px"><button class="btn sm" data-default="${i}">Default</button>${r.dev === "kb1" ? `<button class="btn sm" data-capture="${i}">Capture</button>` : ""}</span>
`).join("")}
    </div>
    <div class="toolbar"><button class="btn" id="detect-btn" data-help="edit.detect">Detect: press a stick button or move an axis</button><span class="small muted" id="detect-msg"></span></div>`;
  const state = (i) => { $(`[data-s="${i}"]`, body).textContent = { set: "", unbind: "(unbound)", default: "(game default)" }[rows[i].mode]; };
  rows.forEach((_, i) => state(i));
  $$("input[data-i]", body).forEach((inp) => (inp.oninput = () => { const i = +inp.dataset.i; rows[i].value = inp.value; if (inp.value.trim()) rows[i].mode = "set"; state(i); }));
  const setMode = (i, mode) => { rows[i].mode = mode; rows[i].value = ""; $(`input[data-i="${i}"]`, body).value = ""; state(i); };
  $$("[data-unbind]", body).forEach((b) => (b.onclick = () => setMode(+b.dataset.unbind, "unbind")));
  $$("[data-default]", body).forEach((b) => (b.onclick = () => setMode(+b.dataset.default, "default")));
  let ctxRef = null;
  $$("[data-capture]", body).forEach((b) => (b.onclick = () => {
    const i = +b.dataset.capture, inp = $(`input[data-i="${i}"]`, body);
    const held = []; inp.value = "press a key…"; inp.focus(); ctxRef.capturing = true;
    const down = (e) => {
      e.preventDefault(); e.stopPropagation();
      const k = scKey(e.code); if (!k) return;
      if (MODS.has(k)) { if (!held.includes(k)) held.push(k); return; }
      inp.value = [...held, k].join("+"); rows[i].value = inp.value; rows[i].mode = "set"; state(i);
      inp.removeEventListener("keydown", down, true); setTimeout(() => (ctxRef.capturing = false), 0);
    };
    inp.addEventListener("keydown", down, true);
  }));
  $("#detect-btn", body).onclick = () => {
    if (!S.liveOk) { $("#detect-msg", body).textContent = S.liveError || "Live input is not available (needs Windows and connected sticks)."; return; }
    $("#detect-msg", body).textContent = "Waiting… press the button (or move the axis) you want for this action.";
    S.detect = (inp) => {
      const [dev, val] = [inp.slice(0, inp.indexOf("_")), inp.slice(inp.indexOf("_") + 1)];
      const i = rows.findIndex((r) => r.dev === dev);
      if (i < 0) { $("#detect-msg", body).textContent = `${dev} ${val} pressed, but ${dev} has no row here.`; return; }
      rows[i].value = val; rows[i].mode = "set"; $(`input[data-i="${i}"]`, body).value = val; state(i);
      $("#detect-msg", body).textContent = `Got ${dev} ${val}. Press Detect again to change it.`; S.detect = null;
    };
  };
  const res = await modal({ title: `Change ${info.help.title}`, body, wide: true, onOpen: (c) => (ctxRef = c),
    buttons: [{ label: "Cancel", value: null }, { label: "OK", primary: true, click: () => {
      const out = {};
      rows.forEach((r) => (out[r.dev] = r.mode === "set" ? r.value.trim() : r.mode === "unbind" ? "" : null));
      return out;
    } }] });
  S.detect = null;
  if (!res) return;
  const r = await run(() => api.set_binding(key, res));
  if (r && r.changed) { await loadBindings(); selectRow(key, true); }
}

// device cards on Bindings
async function refreshDeviceCards() {
  const r = await run(() => api.devices());
  if (!r) return;
  S.devices = r.items;
  S.liveError = r.live_error;
  drawDeviceCards();
  if (S.cols) drawDevFilter(S.cols);
}
function drawDeviceCards() {
  const lastSlot = S.last ? S.last.split("_")[0] : "";
  $("#bind-devices").innerHTML = S.devices.filter((d) => d.slot).map((d) => {
    const slot = "js" + d.slot, lit = slot === lastSlot && [...S.active].some((a) => a.startsWith(slot + "_"));
    const sub = lit ? `${S.last.slice(S.last.indexOf("_") + 1)} pressed` : (d.role || d.layout);
    return `<div class="dev-card ${lit ? "lit" : ""}"><span class="slot ${devClass(slot)}">${slot}</span><div class="t"><b title="${esc(d.display)}">${esc(shortName(d.display))}</b><span>${esc(sub)}</span></div></div>`;
  }).join("") || `<div class="muted small">${esc(S.liveError || "No controllers found.")}</div>`;
}

// ------------------------------------------------------------------ live input
function lightRows() {
  const want = new Set();
  S.active.forEach((inp) => (S.inputRows.get(inp) || []).forEach((tr) => want.add(tr)));
  S.rowEls.forEach((tr) => {
    const on = want.has(tr);
    tr.classList.toggle("lit", on);
    if (on) $$(".inp", tr).forEach((td) => td.classList.toggle("hot", S.active.has(td.dataset.in)));
  });
}
async function pollLive() {
  try {
    const r = await api.live(S.liveSeq);
    S.liveSeq = r.seq; S.liveOk = r.ok; S.liveError = r.error;
    const changed = r.new.length || r.active.length !== S.active.size || r.active.some((a) => !S.active.has(a));
    S.active = new Set(r.active);
    if (r.new.length) r.new.forEach((inp) => S.detect?.(inp));
    if (r.last) {
      S.last = r.last;
      const n = (r.bound[r.last] || []).length;
      $("#live-info").innerHTML = `Last pressed <b class="mono" style="color:var(--accent-text)">${esc(r.last.replace("_", " "))}</b> · ${n} binding${n === 1 ? "" : "s"} use it`;
      if (S.pressedOnly && S.filterInput !== r.last) { S.filterInput = r.last; loadBindings(); }
      else if (S.jump && S.view === "bindings") {
        const tr = S.inputRows.get(r.last)?.[0];
        if (tr && tr.classList.contains("hide")) setSect(tr.dataset.g, false);
        if (tr && tr.classList.contains("vr")) reveal(tr);
        if (tr) tr.scrollIntoView({ block: "nearest" });
        else if (n && r.new.length && (S.cat || S.dev)) {   // bound, but in another section: show all
          S.cat = ""; if (S.dev && !r.last.startsWith(S.dev + "_")) S.dev = "";
          loadBindings().then(() => S.inputRows.get(r.last)?.[0]?.scrollIntoView({ block: "nearest" }));
        }
      }
    } else if (!r.ok && r.error) {
      $("#live-info").textContent = r.error;
    } else if (!S.last && r.ok) {
      $("#live-info").textContent = "Live: press any stick button to find its bindings.";
    }
    if (changed) { lightRows(); drawDeviceCards(); }
    if (S.view === "test") drawTest(false, r);
  } catch { /* window closing */ }
  setTimeout(pollLive, document.hidden ? 500 : 50);
}

// ------------------------------------------------------------------ backups
let backupSel = "";
$("#backup-auto").onchange = loadBackups;
async function loadBackups() {
  const r = await run(() => api.backups($("#backup-auto").checked));
  if (!r) return;
  $("#backup-folder").textContent = r.folder;
  backupSel = "";
  $("#restore-btn").disabled = true;
  $("#backup-table").innerHTML = r.items.length ? `<table class="tbl"><thead><tr><th>Created</th><th>Label</th><th>Game build</th><th>What's in it</th></tr></thead><tbody>
    ${r.items.map((b) => `<tr data-p="${esc(b.path)}"><td class="mono">${esc(b.created)}</td><td>${esc(b.label)} ${b.auto ? '<span class="pill">safety copy</span>' : ""}</td>
      <td class="mono small">${esc(b.build)}</td><td class="small muted" title="${esc(b.files.join(", "))}">${esc(b.summary)}</td></tr>`).join("")}</tbody></table>`
    : `<div class="empty">No backups yet. Press Back up now.</div>`;
  $$("#backup-table tbody tr").forEach((tr) => (tr.onclick = () => {
    backupSel = tr.dataset.p; $$("#backup-table tbody tr").forEach((x) => x.classList.toggle("sel", x === tr)); $("#restore-btn").disabled = false;
  }));
}
$("#backup-btn").onclick = async () => {
  const label = await promptBox("Back up now", "Label for this backup (optional), e.g. 'before 4.5':");
  if (label === null) return;
  const r = await run(() => api.backup_now(label)); if (r) { toast(r.message, "ok"); loadBackups(); }
};
const plural = (n, one, many = one + "s") => `${n} ${n === 1 ? one : many}`;
const SET_STATUS = { changed: ["acc", "differs"], removed: ["bad", "not in game now"], mismatch: ["bad", "different kind"] };
// graphics/game settings rows (backup or other channel vs the game's own file); `missing` is shown when
// the game has no settings file yet
function settingsSection(st, missing, from = "Your backup") {
  if (!st) return `<p class="muted small">No graphics or game settings here.</p>`;
  if (!st.current_exists) return `<p class="warn-box">${missing}</p>`;
  const n = (k) => st.rows.filter((r) => r.status === k).length;
  const shown = st.rows.filter((r) => SET_STATUS[r.status]);
  const counts = [n("changed") && `${n("changed")} differ from the game now (ticked)`,
    n("removed") && `${n("removed")} the game no longer has (not ticked)`,
    n("mismatch") && `${n("mismatch")} where the game now wants a different kind of value (not ticked)`,
    `${n("same")} already the same`, n("new") && `${n("new")} new in this game version (kept as they are)`].filter(Boolean);
  return `<p class="small">${esc(counts.join(" · "))}</p>` + (shown.length
    ? `<div class="toolbar"><button class="btn sm" id="rs-rec">Tick recommended</button><button class="btn sm" id="rs-none">Untick all</button></div>
       <div class="table-wrap" style="max-height:260px"><table class="tbl settings"><colgroup><col style="width:34px"><col><col style="width:22%"><col style="width:22%"><col style="width:120px"></colgroup><thead><tr><th class="check"></th><th>Setting</th><th>${esc(from)}</th><th>Game now</th><th></th></tr></thead><tbody>
       ${shown.map((r) => `<tr title="${esc(r.note)}"><td class="check"><input type="checkbox" data-set="${esc(r.name)}" data-rec="${r.recommended ? 1 : ""}" ${r.recommended ? "checked" : ""}></td>
         <td class="two"><b>${esc(r.label)}</b><span class="mono">${esc(r.name)}</span></td><td class="mono">${esc(r.backup ?? "")}</td>
         <td class="mono">${r.current == null ? '<span class="muted">(none)</span>' : esc(r.current)}</td>
         <td><span class="pill ${SET_STATUS[r.status][0]}">${SET_STATUS[r.status][1]}</span></td></tr>`).join("")}</tbody></table></div>
       <p class="muted small">Only ticked values are changed, inside the file the game wrote itself. Hover a row to see why it is or isn't ticked.</p>`
    : `<p class="muted small">These settings already match the game. Nothing to change here.</p>`);
}
const CH = { missing: ["acc", "not in game now"], different: ["", "the game has a different version"], same: ["ok", "already there"] };
function charsSection(list) {
  return list.length
    ? list.map((c) => `<label class="switch"><input type="checkbox" data-chr="${esc(c.rel)}" ${c.recommended ? "checked" : ""} ${c.status === "same" ? "disabled" : ""}>
        ${esc(c.name)} <span class="pill ${CH[c.status][0]}">${CH[c.status][1]}</span></label>`).join("")
    : `<p class="muted small">No custom characters here.</p>`;
}
function bindSettingButtons(el) {
  const boxes = () => $$("[data-set]", el);
  const rec = $("#rs-rec", el), none = $("#rs-none", el);
  if (rec) rec.onclick = () => boxes().forEach((b) => (b.checked = !!b.dataset.rec));
  if (none) none.onclick = () => boxes().forEach((b) => (b.checked = false));
}
function restoreBody(pv) {
  const build = pv.same_build
    ? `<span class="pill ok">Same game version as this backup</span>`
    : `<p class="warn-box">This backup was made on game version <b>${esc(pv.build_backup || "unknown")}</b>; you are now on <b>${esc(pv.build_now)}</b>.
       Controls and characters are copied as they are. Graphics and game settings are checked one by one against what the game has now, below.</p>`;
  const ctl = pv.controls.length
    ? `<label class="switch"><input type="checkbox" id="rs-controls" checked>Bindings and exported profiles (${plural(pv.controls.length, "file")})</label>`
    : `<p class="muted small">No controls files in this backup.</p>`;
  const set = settingsSection(pv.settings, `The game has no settings file right now (normal after a USER folder wipe), so there is nothing to check your backup against.
      Start Star Citizen once, get to the main menu, quit, then come back and restore. The game will have written this version's defaults, and the app will compare your old values with them.`);
  return `${build}<h3>Controls</h3>${ctl}<h3>Graphics and game settings</h3>${set}<h3>Custom characters</h3>${charsSection(pv.characters)}
    <p class="muted small">Everything that is about to be replaced is copied aside first, so a restore can be undone. Close the game before restoring.</p>`;
}
$("#restore-btn").onclick = async () => {
  if (!backupSel) return;
  const pv = await run(() => api.restore_preview(backupSel));
  if (!pv) return;
  const choice = await modal({ title: "Restore backup", wide: true, body: restoreBody(pv),
    onOpen: (c) => bindSettingButtons(c.el),
    buttons: [{ label: "Cancel", value: null }, { label: "Restore ticked", primary: true, click: (c) => ({
      controls: !!$("#rs-controls", c.el)?.checked,
      settings: $$("[data-set]", c.el).filter((b) => b.checked).map((b) => b.dataset.set),
      characters: $$("[data-chr]", c.el).filter((b) => b.checked).map((b) => b.dataset.chr) }) }] });
  if (!choice) return;
  const r = await run(() => api.restore(backupSel, choice));
  if (r) { await alertBox("Restored", r.message); S.app = await api.load_profile(S.app.profile); renderProfiles(); loadBindings(); loadBackups(); }
};
$("#backup-folder-btn").onclick = () => run(() => api.open_folder("backups"));

// ------------------------------------------------------------------ copy from another channel
const fmtDate = (iso) => (iso ? iso.replace("T", " ") : "");
function ago(iso) {
  if (!iso) return "";
  const d = Math.floor((Date.now() - new Date(iso).getTime()) / 864e5);
  if (d <= 0) return "today";
  if (d === 1) return "yesterday";
  if (d < 60) return `${d} days ago`;
  if (d < 730) return `${Math.round(d / 30.4)} months ago`;
  return `${(d / 365).toFixed(1)} years ago`;
}
const verText = (i) => (i.version ? `${i.version}${i.change ? ` · ${i.change}` : ""}` : i.build || "unknown");
function copyHidden(ch) { try { return sessionStorage.getItem("scpm.copyHide." + ch) === "1"; } catch { return false; } }
async function loadCopyNote() {
  const el = $("#copy-note");
  let r;
  try { r = await api.copy_sources(); } catch { el.hidden = true; return; }
  const t = r.target;
  if (!r.sources.length || copyHidden(t.name)) { el.hidden = true; return; }
  const newest = [...r.sources].sort((a, b) => (b.bindings_changed || "").localeCompare(a.bindings_changed || ""))[0];
  const behind = !t.has_bindings || (newest.bindings_changed && newest.bindings_changed > t.bindings_changed);
  el.className = "copy-note" + (behind ? " hot" : "");
  const what = !t.has_bindings
    ? `<b>${esc(t.name)}</b> has no bindings yet.`
    : `<b>${esc(t.name)}</b> bindings saved ${esc(ago(t.bindings_changed))}` +
      (behind ? `, ${esc(newest.name)}'s ${esc(ago(newest.bindings_changed))}.` : ".");
  el.innerHTML = `<span>${what}</span>` + r.sources.map((s) =>
    `<button class="btn sm ${behind && s === newest ? "primary" : ""}" data-copy="${esc(s.name)}" title="Game ${esc(verText(s))}, bindings changed ${esc(fmtDate(s.bindings_changed) || "never")}">Copy from ${esc(s.name)}…</button>`).join("")
    + `<button class="x" title="Hide until the app restarts" aria-label="Hide">×</button>`;
  el.hidden = false;
  $$("[data-copy]", el).forEach((b) => (b.onclick = () => copyFrom(b.dataset.copy)));
  $(".x", el).onclick = () => { try { sessionStorage.setItem("scpm.copyHide." + t.name, "1"); } catch { /* ignore */ } el.hidden = true; };
}
const CTL = { missing: ["acc", "not there yet"], different: ["", "differs"], same: ["ok", "already the same"] };
function copyBody(pv) {
  const s = pv.source, t = pv.target;
  const when = (iso) => (iso ? `${esc(fmtDate(iso))} <span class="muted small">(${esc(ago(iso))})</span>` : `<span class="muted">none</span>`);
  const row = (label, a, b) => `<tr><td>${label}</td><td>${a}</td><td>${b}</td></tr>`;
  const table = `<table class="tbl compare"><thead><tr><th></th><th>From ${esc(s.name)}</th><th>Into ${esc(t.name)}</th></tr></thead><tbody>
    ${row("Game version", esc(verText(s)), esc(verText(t)))}
    ${row("Game files updated", when(s.updated), when(t.updated))}
    ${row("Bindings file saved", when(s.bindings_changed), when(t.bindings_changed))}
    ${row("Exported profiles", s.exports.length, t.exports.length)}
    ${row("Custom characters", s.characters, t.characters)}
    ${row("Graphics settings saved", when(s.settings_changed), when(t.settings_changed))}</tbody></table>`;
  let warn = "";
  if (pv.target_game_older) warn += `<p class="warn-box">${esc(t.name)}'s game files are older than ${esc(s.name)}'s. If the launcher has an update for ${esc(t.name)}, install it first and then copy, so your bindings are checked against the new version.</p>`;
  else if (!pv.same_build) warn += `<p class="small muted">The two channels are on different game versions. Bindings are checked against the actions ${esc(t.name)} has, below.</p>`;
  const ctl = pv.controls.length ? `<div class="copy-files">${pv.controls.map((c) => `<label class="switch"><input type="checkbox" data-ctl="${esc(c.rel)}" ${c.recommended ? "checked" : ""} ${c.status === "same" ? "disabled" : ""}>
      ${esc(c.name)}${c.active ? ` <span class="muted small nowrap">(the one the game uses)</span>` : ""} <span class="pill ${CTL[c.status][0]}">${CTL[c.status][1]}</span>
      ${c.status === "different" ? `<span class="muted small nowrap">${esc(s.name)} ${plural(c.src_bound, "binding")}, ${esc(t.name)} ${c.dst_bound}</span>` : ""}
      ${c.target_sparse && c.dst_bound < c.src_bound ? `<span class="pill acc" title="${esc(t.name)}'s file has far fewer bindings, so it is probably the near-default file the game wrote when ${esc(t.name)} was first started">${esc(t.name)}'s looks like defaults</span>` : ""}
      ${c.target_newer ? `<span class="pill warn" title="${esc(t.name)}: ${esc(fmtDate(c.dst_changed))} · ${esc(s.name)}: ${esc(fmtDate(c.src_changed))}">${esc(t.name)}'s copy is newer</span>` : ""}</label>`).join("")}</div>`
    : `<p class="muted small">${esc(s.name)} has no controls files.</p>`;
  const ck = pv.check || { ready: true, missing: [] };
  let check;
  const scanBtn = (label) => `<button class="btn sm" id="cp-scan">${label}</button>`;
  if (!ck.ready) {
    check = `<p class="warn-box">Not checked yet against the actions ${esc(t.name)}'s game version has. Bindings on actions it doesn't have would do nothing there. ${scanBtn(`Check ${esc(t.name)}'s game files`)} <span class="muted small">(reads Data.p4k, up to a minute)</span></p>`;
  } else {
    const sug = ck.missing.filter((m) => m.suggest).length;
    check = !ck.current ? `<p class="small" style="color:var(--warn)">Checked against an older snapshot of ${esc(t.name)} (${esc(ck.target_build)}); its game was updated since. ${scanBtn("Check again")}</p>` : "";
    check += !ck.missing.length
      ? `<span class="pill ok">Every bound action in ${esc(s.name)}'s actionmaps.xml exists in ${esc(t.name)}</span>`
      : `<p class="small">${plural(ck.missing.length, "binding")} from ${esc(s.name)} ${ck.missing.length === 1 ? "is" : "are"} on actions ${esc(t.name)}'s game doesn't have${sug ? `; ${sug === ck.missing.length ? (sug === 1 ? "it has" : "all of them have") : `${sug} of them ${sug === 1 ? "has" : "have"}`} a likely new name there` : ""}.</p>
         ${sug ? `<label class="switch"><input type="checkbox" id="cp-fix" checked>${sug === 1 ? "Move it to its new name" : `Move those ${sug} to their new names`} while copying</label>` : ""}
         <details class="missing"><summary>Show them</summary><div class="table-wrap" style="max-height:200px"><table class="tbl"><thead><tr><th>Action in ${esc(s.name)}</th><th>On</th><th>In ${esc(t.name)}</th></tr></thead><tbody>
         ${ck.missing.map((m) => `<tr><td class="mono small">${esc(m.key)}</td><td class="mono small">${esc(m.inputs)}</td><td class="small">${m.suggest ? `<span class="mono">${esc(m.suggest)}</span> <span class="muted">(${esc(m.why)})</span>` : `<span class="muted">no match; the game ignores it</span>`}</td></tr>`).join("")}
         </tbody></table></div></details>
         <p class="muted small">The rest are copied as they are and listed on the Patch check page afterwards, where you can move or delete them.</p>`;
  }
  const set = settingsSection(pv.settings, `${esc(t.name)} has no graphics settings file yet, so there is nothing to merge into (the app never copies that file whole).
      Start ${esc(t.name)} once, get to the main menu, quit, then come back to copy the settings.`, `From ${s.name}`);
  return `${table}${warn}<h3>Bindings and exported profiles</h3>${ctl}<h3>Check against ${esc(t.name)}'s game version</h3>${check}
    <h3>Graphics and game settings</h3>${set}<h3>Custom characters</h3>${charsSection(pv.characters)}
    <p class="muted small">Everything in ${esc(t.name)} that is about to be replaced is copied aside first (Backups page, Show safety copies), so this can be undone. Close the game before copying.</p>`;
}
async function copyFrom(src) {
  if (S.dirty) { await alertBox("Unsaved changes", "Save or revert your binding changes first."); return; }
  let pv = await run(() => api.copy_preview(src));
  if (!pv) return;
  const tgt = pv.target.name;
  const wire = (c) => {
    bindSettingButtons(c.el);
    const scan = $("#cp-scan", c.el);
    if (scan) scan.onclick = async () => {
      scan.disabled = true; scan.textContent = "Reading the game files… (up to a minute)";
      const r = await run(() => api.copy_scan_target(src));
      if (r) { pv = r; $(".modal-body", c.el).innerHTML = copyBody(pv); wire(c); }
      else { scan.disabled = false; scan.textContent = `Check ${tgt}'s game files`; }
    };
  };
  const choice = await modal({ title: `Copy ${src} into ${tgt}`, wide: true, body: copyBody(pv), onOpen: wire,
    buttons: [{ label: "Cancel", value: null }, { label: "Copy ticked", primary: true, click: (c) => ({
      controls: $$("[data-ctl]", c.el).filter((b) => b.checked && !b.disabled).map((b) => b.dataset.ctl),
      settings: $$("[data-set]", c.el).filter((b) => b.checked).map((b) => b.dataset.set),
      characters: $$("[data-chr]", c.el).filter((b) => b.checked && !b.disabled).map((b) => b.dataset.chr),
      fix_renamed: $("#cp-fix", c.el) ? $("#cp-fix", c.el).checked : true }) }] });
  if (!choice) return;
  const r = await run(() => api.copy_from(src, choice));
  if (!r) return;
  S.app = r; renderProfiles(); await loadBindings(); await refreshDeviceCards(); loadCopyNote();
  await alertBox(`Copied into ${tgt}`, r.message);
}

// ------------------------------------------------------------------ devices view
$("#dev-refresh").onclick = async () => { const r = await run(() => api.refresh_devices()); if (r) { S.devices = r.items; drawDevices(r); drawDeviceCards(); } };
async function loadDevicesView() {
  const r = await run(() => api.devices()); if (!r) return;
  S.devices = r.items; drawDevices(r); loadSlotRoles(); loadGameLog();
}
function drawDevices(r) {
  const dl = `<datalist id="role-list">${r.roles.map((x) => `<option value="${esc(x)}">`).join("")}</datalist>`;
  $("#dev-msg").textContent = r.message || (r.same_name.length ? `Same name on several controllers: ${r.same_name.join(", ")}. They are told apart by their layout and Windows instance ID.` : "");
  $("#dev-table").innerHTML = r.items.length ? `${dl}<table class="tbl"><thead><tr><th>Slot</th><th>Controller</th><th>Layout</th><th>Role</th><th></th></tr></thead><tbody>
    ${r.items.map((d) => `<tr><td><span class="slot">js${d.slot ?? d.order}</span></td><td class="two"><b>${esc(d.display)}</b><span class="mono">${esc(d.guid)}</span></td>
      <td class="small">${esc(d.layout)}</td><td><input class="field" list="role-list" value="${esc(d.role)}" data-g="${esc(d.guid)}" placeholder="Pick or type a role" style="width:170px"></td>
      <td><button class="btn sm" data-assign="${esc(d.guid)}">Assign</button></td></tr>`).join("")}</tbody></table>`
    : `<div class="empty">${esc(r.message)}</div>`;
  $$("[data-assign]").forEach((b) => (b.onclick = async () => {
    const role = $(`input[data-g="${CSS.escape(b.dataset.assign)}"]`).value;
    const res = await run(() => api.assign_role(b.dataset.assign, role)); if (res) { drawDevices(res); loadSlotRoles(); toast("Role saved.", "ok"); }
  }));
}
async function loadSlotRoles() {
  const r = await run(() => api.slot_roles()); if (!r) return;
  $("#slot-profile").textContent = r.profile ? `Profile: ${r.profile}` : "";
  const dl = `<datalist id="slot-role-list">${r.roles.map((x) => `<option value="${esc(x)}">`).join("")}</datalist>`;
  $("#slot-rows").innerHTML = !r.profile ? `<p class="muted" style="margin:0">Pick a profile on Bindings first.</p>` : `${dl}
    <p class="muted small" style="margin:0 0 12px">Say which physical device each js slot was bound for when you made this profile (e.g. the slot with your trigger on button1 for firing is the right stick).</p>
    <div style="display:grid;grid-template-columns:60px 200px 1fr;gap:8px 12px;align-items:center">
    ${(fillSwap(r.slots), "")}${r.slots.map((s) => `<span class="slot" style="justify-self:start">js${s.slot}</span><input class="field" list="slot-role-list" data-slot="${s.slot}" value="${esc(s.role)}"><span class="muted small">${esc(s.product)}</span>`).join("")}</div>`;
}
function fillSwap(slots) {
  const opts = slots.map((x) => `<option value="${x.slot}">js${x.slot}${x.role ? " · " + esc(x.role) : ""}</option>`).join("");
  $("#swap-a").innerHTML = opts; $("#swap-b").innerHTML = opts;
  if (slots.length > 1) $("#swap-b").value = slots[1].slot;
}
$("#swap-btn").onclick = async () => {
  const a = +$("#swap-a").value, b = +$("#swap-b").value;
  if (!a || !b || a === b) { toast("Pick two different js slots.", "err"); return; }
  const r = await run(() => api.swap_preview(a, b)); if (!r) return;
  const list = (k) => (r.lists[k].length ? r.lists[k].slice(0, 40).map((x) => "  " + x).join("\n") + (r.lists[k].length > 40 ? `\n  … and ${r.lists[k].length - 40} more` : "") : "  (nothing)");
  const txt = `Now on js${a} (${r.names["js" + a] || "?"}), will move to js${b}:\n${list("js" + a)}\n\nNow on js${b} (${r.names["js" + b] || "?"}), will move to js${a}:\n${list("js" + b)}`;
  if (r.dirty && !(await confirmBox("Unsaved edits", "This also saves your unsaved binding edits. Continue?"))) return;
  const ok = await modal({ title: `Swap js${a} and js${b} in ${r.file.trim()}?`,
    body: `<p>Each slot keeps its device. Only the bindings move. The file is backed up first.</p><pre>${esc(txt)}</pre>`,
    buttons: [{ label: "Cancel", value: false }, { label: "Swap and save", primary: true, value: true }] });
  if (!ok) return;
  const x = await run(() => api.swap_sticks(a, b)); if (!x) return;
  toast(x.message, "ok"); loadBindings();
};
// ------------------------------------------------------------------ Game.log check (devices view)
async function loadGameLog() {
  const f = await run(() => api.gamelog_files()); if (!f) return;
  const sel = $("#glog-file"), keep = sel.value;
  sel.innerHTML = f.items.length ? f.items.map((x) => `<option value="${esc(x.path)}">${esc(f.channel)} · ${esc(x.name)} · ${esc(x.modified)}</option>`).join("")
    : `<option value="">${esc(f.channel)} · Game.log (not there yet)</option>`;
  if (keep && f.items.some((x) => x.path === keep)) sel.value = keep;
  await readGameLog();
}
async function readGameLog() {
  const r = await run(() => api.gamelog_check($("#glog-file").value)); if (!r) return;
  S.glog = r; drawGameLog(r);
}
function drawGameLog(r) {
  const pill = { ok: `<span class="pill ok">Halves on the right slots</span>`, flipped: `<span class="pill bad">L THQ halves flipped</span>`,
    unknown: `<span class="pill">Can't tell yet</span>` }[r.status] || "";
  const rows = r.rows.length ? `<table class="tbl" style="margin-top:12px"><thead><tr><th>Slot in game</th><th>Device the game put there</th><th>Which half</th><th>Bindings expect</th><th>Pinned in actionmaps.xml</th></tr></thead><tbody>
    ${r.rows.map((x) => `<tr><td><span class="slot">js${x.slot}</span></td><td class="two"><b>${esc(x.name)}</b><span class="mono" title="${esc(x.raw)}">log line ${x.line}</span></td>
      <td class="two">${x.half ? `<b>${esc(x.half)}</b>` : "<span class='muted'>–</span>"}<span>${esc(x.how)}</span></td>
      <td>${x.expected ? (x.half && x.half !== x.expected ? `<span class="pill bad">${esc(x.expected)}</span>` : esc(x.expected)) : "<span class='muted'>–</span>"}</td>
      <td class="small">${x.pin ? esc(x.pin) : /vjoy/i.test(x.name) ? "<span class='muted'>not pinned (vJoy takes the next free slot)</span>" : "<span class='muted'>not pinned</span>"}</td></tr>`).join("")}</tbody></table>` : "";
  const fix = r.fix ? `<div class="warn-box" style="margin-top:12px">
      <p style="margin:0 0 8px"><b>Fix it in game:</b> open the console with the <b>~</b> key, paste this, press Enter. It lasts until the halves flip again.</p>
      <div class="toolbar"><code class="mono" style="font-size:14px;padding:6px 10px;background:var(--bg);border-radius:6px">${esc(r.fix.command)}</code>
        <button class="btn sm" id="glog-copy-cmd">Copy command</button>
        <button class="btn sm" id="glog-swap" data-help="app.gamelog_swap">Or swap js${r.fix.a}/js${r.fix.b} bindings in actionmaps.xml…</button></div>
      <p class="small muted" style="margin:8px 0 0">Use the console command when it happens now and then. Swap the bindings only if the game picks this order every session (close the game first).</p></div>` : "";
  $("#glog-body").innerHTML = `<div class="toolbar">${pill}<span>${esc(r.message)}</span></div>
    ${r.game_running ? `<p class="small muted" style="margin:6px 0 0">Star Citizen is running: the log is still being written, so read it again after you reach the main menu.</p>` : ""}
    ${fix}${rows}
    <p class="small muted" style="margin:10px 0 0">${esc(r.how || "")} Expected halves: ${esc(r.expected_source)}. ${r.lines} joystick line(s) in the log${r.dump ? ", device dump found" : ""}. Use Copy report to share exactly what the log says.</p>`;
  const cc = $("#glog-copy-cmd"); if (cc) cc.onclick = () => { navigator.clipboard?.writeText(r.fix.command); toast("Copied. Paste it in the game console.", "ok"); };
  const sw = $("#glog-swap"); if (sw) sw.onclick = () => glogSwap(r.fix.a, r.fix.b);
}
async function glogSwap(a, b) {
  const am = (S.app.profiles || []).find((p) => p.startsWith("actionmaps.xml"));
  if (!am) { toast("No actionmaps.xml in this channel yet.", "err"); return; }
  if (S.app.profile !== am) {
    if (S.dirty && !(await confirmBox("Unsaved changes", "You have unsaved binding changes in another profile. Discard them?", "Discard"))) return;
    const r = await run(() => api.load_profile(am)); if (!r) return;
    S.app = r; renderProfiles(); await loadBindings(); await loadSlotRoles();
  }
  $("#swap-a").value = a; $("#swap-b").value = b; $("#swap-btn").click();
}
$("#glog-file").onchange = readGameLog;
$("#glog-read").onclick = loadGameLog;
$("#glog-report").onclick = () => { if (S.glog) textBox("Game.log report", S.glog.report, "gamelog_report.txt"); };
$("#glog-watch").onchange = (e) => {
  clearInterval(S.glogTimer);
  if (e.target.checked) S.glogTimer = setInterval(() => { if (S.view === "devices") readGameLog(); }, 10000);
};
function slotValues() { const o = {}; $$("[data-slot]").forEach((i) => (o[i.dataset.slot] = i.value)); return o; }
$("#slot-save").onclick = async () => { const r = await run(() => api.save_slot_roles(slotValues())); if (r) $("#order-msg").textContent = r.message; };
$("#check-order").onclick = async () => {
  if (!(await run(() => api.save_slot_roles(slotValues())))) return;
  const r = await run(() => api.check_order()); if (!r) return;
  if (!Object.keys(r.mapping).length) { $("#order-msg").textContent = r.message; return; }
  if (r.dirty && !(await confirmBox("Unsaved edits", "This also saves your unsaved binding edits. Continue?"))) return;
  const ok = await confirmBox("Fix device order", `Your devices are in a different order than this profile expects.\n\nRenumber ${r.describe} in ${r.file}? The file is backed up first.` + (r.problems.length ? "\n\n" + r.problems.join("\n") : ""), "Renumber");
  if (!ok) return;
  const a = await run(() => api.apply_order(r.mapping));
  if (a) { $("#order-msg").textContent = `${a.message} (${r.describe})`; loadBindings(); }
};

// ------------------------------------------------------------------ VKB
let vkbSel = [];
async function loadVkb() {
  const d = await run(() => api.devices()); if (!d) return;
  S.devices = d.items;
  const sticks = d.items.filter((x) => x.vkb);
  $("#vkb-devices").innerHTML = sticks.map((s) => `<div class="card card-pad" style="display:flex;flex-direction:column;gap:10px">
      <div style="display:flex;align-items:center;gap:10px"><span class="slot">${s.slot ? "js" + s.slot : "?"}</span><b style="flex-grow:1" title="${esc(s.display)}">${esc(shortName(s.display))}</b></div>
      <div style="display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px">
        <div><div class="muted small">Firmware</div><b>${esc(s.firmware || "?")}</b></div>
        <div><div class="muted small">PID</div><b class="mono">${esc(s.pid)}</b></div>
        <div><div class="muted small">Role</div><b>${esc(s.role || "-")}</b></div></div>
      <span class="muted small">${esc(s.layout)}</span>
      <div class="toolbar"><label class="switch small"><input type="checkbox" data-vsel="${esc(s.guid)}">Include in stick backup</label><span class="spacer"></span><button class="btn sm" data-vtest="${esc(s.guid)}">Test live</button></div>
    </div>`).join("") || `<div class="muted">No VKB controllers found.</div>`;
  $$("[data-vtest]").forEach((b) => (b.onclick = () => { S.testGuid = b.dataset.vtest; $("#test-auto").checked = false; show("test"); }));
  const lib = await run(() => api.vkb_library()); if (!lib) return;
  S.vkbLib = lib;
  $("#vkb-read").disabled = !lib.stick_read;
  $("#vkb-read").title = lib.stick_read ? $("#vkb-read").title : "Turn on 'Back up from stick' in Settings first (read-only, experimental).";
  $("#vkb-foot").textContent = `Kept in ${lib.folder}. To restore, copy a file out and use Load, then Set in VKBDevCfg.`;
  vkbSel = [];
  $("#vkb-table").innerHTML = lib.items.length ? `<table class="tbl"><thead><tr><th class="check"></th><th>Device</th><th>Saved</th><th>Label</th><th>Saved under fw</th><th>Check</th><th>Note</th></tr></thead><tbody>
    ${lib.items.map((e) => `<tr data-p="${esc(e.path)}"><td class="check"><input type="checkbox" aria-label="Select"></td><td><b>${esc(e.device)}</b></td><td class="mono small">${esc(e.saved)}</td>
      <td>${esc(e.label)}</td><td class="mono">${esc(e.firmware)}</td><td><span class="pill ${e.check === "OK" ? "ok" : e.check === "FAILED" ? "bad" : ""}" title="${esc(e.problem)}">${esc(e.check)}</span></td><td class="muted">${esc(e.note)}</td></tr>`).join("")}</tbody></table>`
    : `<div class="empty">No VKB backups yet. In VKBDevCfg pick each stick, press Get, then Save, and import the file here.</div>`;
  $$("#vkb-table tbody tr").forEach((tr) => {
    const cb = $("input", tr);
    const sync = () => { vkbSel = $$("#vkb-table tbody tr").filter((x) => $("input", x).checked).map((x) => x.dataset.p);
      $$("#vkb-table tbody tr").forEach((x) => x.classList.toggle("sel", $("input", x).checked)); };
    cb.onchange = sync;
    tr.onclick = (e) => { if (e.target !== cb) { cb.checked = !cb.checked; sync(); } };
  });
}
const needSel = (n = 1) => { if (vkbSel.length < n) { toast(n === 2 ? "Tick two backups first." : "Tick a backup first."); return false; } return true; };
$("#vkb-refresh").onclick = async () => { await run(() => api.refresh_devices()); loadVkb(); };
$("#vkb-report").onclick = async () => { const r = await run(() => api.vkb_report()); if (r) textBox(r.title, r.text, r.save_name); };
$("#vkb-folder").onclick = () => run(() => api.open_folder("vkb"));
$("#vkb-devcfg").onclick = async () => {
  let r = await run(() => api.vkb_open_devcfg()); if (!r) return;
  if (r.not_found) {
    if (!(await confirmBox("VKBDevCfg not found", "VKBDevCfg was not found in Downloads, Desktop, Documents or Program Files. Point to VKBDevCfg-C.exe now?", "Browse…"))) return;
    const p = await run(() => api.vkb_pick_devcfg()); if (!p || !p.path) return;
    r = await run(() => api.vkb_open_devcfg(p.path)); if (!r) return;
  }
  toast(r.message);
};
$("#vkb-import").onclick = async () => {
  const f = await run(() => api.vkb_pick_files()); if (!f || !f.paths.length) return;
  const names = S.vkbLib?.stick_names || [];
  const dev = await promptBox("Import VKB files", "Which stick are these from?", names[0] || "VKBsim Gladiator NXT R", names);
  if (!dev) return;
  const label = await promptBox("Import VKB files", "Label (optional), e.g. 'before firmware update':");
  if (label === null) return;
  const r = await run(() => api.vkb_import(f.paths, dev, label));
  if (r) { r.problems.length ? alertBox("Imported, with problems", r.message + "\n\nThese did not pass the check:\n" + r.problems.join("\n")) : toast(r.message, "ok"); loadVkb(); }
};
$("#vkb-compare").onclick = async () => { if (!needSel()) return; const r = await run(() => api.vkb_compare(vkbSel[0])); if (r) textBox(r.title, r.text); };
$("#vkb-compare2").onclick = async () => { if (!needSel(2)) return; const r = await run(() => api.vkb_compare(vkbSel[0], vkbSel[1])); if (r) textBox(r.title, r.text); };
$("#vkb-copy").onclick = async () => { if (!needSel()) return; const r = await run(() => api.vkb_copy_out(vkbSel[0])); if (r?.message) alertBox("Copied", r.message); };
$("#vkb-note").onclick = async () => {
  if (!needSel()) return;
  const e = S.vkbLib.items.find((x) => x.path === vkbSel[0]);
  const note = await promptBox("Edit note", "Note for this backup:", e?.note || ""); if (note === null) return;
  if (await run(() => api.vkb_note(vkbSel[0], note))) loadVkb();
};
$("#vkb-remove").onclick = async () => {
  if (!needSel()) return;
  if (!(await confirmBox("Remove backup", "Remove the ticked backup from the library? It is moved to the _removed folder, not deleted.", "Remove"))) return;
  if (await run(() => api.vkb_remove(vkbSel[0]))) loadVkb();
};
$("#vkb-read").onclick = async () => {
  const guids = $$("[data-vsel]").filter((c) => c.checked).map((c) => c.dataset.vsel);
  const plan = await run(() => api.vkb_read_plan(guids)); if (!plan) return;
  const ok = await confirmBox("Back up from stick (experimental)", `Read the settings stored on ${plan.names.join(", ")}.\n\nThis only reads, like VKBDevCfg's Get button. It sends no write, reset or calibration command. It has been verified on a Gladiator EVO R, not yet on your sticks; if a read fails nothing is saved.\n\nClose VKBDevCfg first.`, "Read");
  if (!ok) return;
  const r = await run(() => api.vkb_read_sticks(plan.pids)); if (!r) return;
  let msg = "";
  if (r.done.length) msg += "Backed up:\n" + r.done.join("\n") + "\n\nThe files load in VKBDevCfg with Load.";
  if (r.failed.length) msg += (msg ? "\n\n" : "") + "Could not read:\n" + r.failed.join("\n") + "\n\nUse Get, then Save in VKBDevCfg, and import the file instead." + (r.diagnostics ? `\n\nDetails were written to:\n${r.diagnostics}` : "");
  await alertBox(r.failed.length ? "Stick backup: some reads failed" : "Stick backup done", msg);
  loadVkb();
};

// ------------------------------------------------------------------ tuning
async function loadTuning() {
  const r = await run(() => api.tuning()); if (!r) return;
  $("#tuning-sub").textContent = (r.rows.length ? `${r.rows.length} tuning settings in ${r.file}. ` : `No axis tuning saved in ${r.file || "this profile"} (the game's defaults apply). `)
    + "Set in game under Options > Keybindings > Advanced Controls Customization. Read-only here.";
  $("#tuning-table").innerHTML = r.rows.length ? `<table class="tbl"><thead><tr><th>Device</th><th>Applies to</th><th>Setting</th><th>Value</th></tr></thead><tbody>
    ${r.rows.map((x, i) => `<tr data-i="${i}" title="${esc(x.help.summary)}"><td>${esc(x.device)}</td><td>${esc(x.target)}</td><td><b>${esc(x.setting)}</b></td><td class="mono">${esc(x.value)}</td></tr>`).join("")}</tbody></table>`
    : `<div class="empty">Nothing to show.</div>`;
  $("#tuning-detail").innerHTML = `<p class="muted">Select a row to see what the setting does.</p>`;
  $$("#tuning-table tbody tr").forEach((tr) => (tr.onclick = () => {
    $$("#tuning-table tbody tr").forEach((x) => x.classList.toggle("sel", x === tr));
    $("#tuning-detail").innerHTML = helpHtml(r.rows[+tr.dataset.i].help);
  }));
}

// ------------------------------------------------------------------ controller test
let testBusy = false;
async function drawTest(full, live) {
  if (testBusy) return;
  if (live && $("#test-auto").checked) {
    const press = live.new.find((i) => i.includes("_button"));
    if (press) {
      const slot = press.split("_")[0];
      const d = S.devices.find((x) => "js" + x.slot === slot);
      if (d && d.guid !== S.testGuid) { S.testGuid = d.guid; full = true; }
    }
  }
  testBusy = true;
  try {
    if (full || !S.devices.length) { const d = await api.devices(); S.devices = d.items; }
    const r = await api.test_state(S.testGuid);
    if (!r.device) { $("#test-msg").textContent = r.message; $("#test-axes").innerHTML = ""; $("#test-buttons").innerHTML = ""; return; }
    S.testGuid = r.device.guid;
    $("#test-msg").textContent = r.ok ? "" : (r.error || "");
    if (full || $("#test-devices").dataset.g !== r.device.guid) {
      $("#test-devices").dataset.g = r.device.guid;
      $("#test-devices").innerHTML = S.devices.map((d) => `<button class="${d.guid === r.device.guid ? "on" : ""}" data-g="${esc(d.guid)}">js${d.slot ?? d.order} · ${esc(shortName(d.display))}</button>`).join("");
      $$("#test-devices button").forEach((b) => (b.onclick = () => { S.testGuid = b.dataset.g; $("#test-auto").checked = false; drawTest(true); }));
      $("#test-buttons").innerHTML = Array.from({ length: r.device.buttons }, (_, i) => `<span class="bcell" data-b="${i + 1}">${i + 1}</span>`).join("");
      $("#test-btn-count").textContent = `${r.device.buttons} buttons`;
    }
    $("#test-axes").innerHTML = r.axes.map((a) => {
      const pct = Math.abs(a.value) * 50, left = a.value >= 0 ? 50 : 50 - pct;
      const acts = a.actions.length ? esc(a.actions.join(", ")) : "Not bound";
      return `<div class="axis-row ${a.active ? "active" : ""}"><div class="t"><b>${esc(r.device.slot)} ${esc(a.name)}</b><span class="${a.actions.length ? "" : "none"}" title="${acts}">${acts}</span></div>
        <div class="bar"><div class="mid"></div><div class="fill" style="left:${left}%;width:${pct}%"></div></div><span class="v">${a.value >= 0 ? "+" : ""}${a.value.toFixed(2)}</span></div>`;
    }).join("");
    const arrows = { up: [27, 4], down: [27, 50], left: [4, 27], right: [50, 27] };
    $("#test-hats").innerHTML = r.hats.map((d, i) => {
      let x = 27, y = 27; d.forEach((k) => { if (k === "up") y = 4; if (k === "down") y = 50; if (k === "left") x = 4; if (k === "right") x = 50; });
      return `<div class="hat"><div class="ring"><i style="left:${x}px;top:${y}px;${d.length ? "" : "background:var(--line-2)"}"></i></div>Hat ${i + 1}${d.length ? " · " + d.join("+") : ""}</div>`;
    }).join("") || `<span class="muted small">No hats on this controller.</span>`;
    void arrows;
    const pressed = new Set(r.pressed);
    $$("#test-buttons .bcell").forEach((c) => {
      const b = +c.dataset.b; c.classList.toggle("on", pressed.has(b)); c.classList.toggle("bound", !!r.bound[b]);
      c.title = r.bound[b] ? `button${b}: ${r.bound[b]}` : `button${b}: not bound`;
    });
    $("#test-held").innerHTML = r.held.length ? r.held.map((h) => `<div class="callout"><b class="mono">${esc(r.device.slot)} ${esc(h.input)}</b>
        <span>${h.actions.length ? h.actions.map((a) => esc(a.title)).join(", ") : "Not bound in this profile"}</span></div>`).join("")
      : `<p class="muted small" style="margin:0">Press a button to see what it does in this profile. Dots mark bound buttons.</p>`;
  } catch (e) { $("#test-msg").textContent = e.message; }
  finally { testBusy = false; }
}

// ------------------------------------------------------------------ patch check
async function loadPatch(r) {
  r = r || (await run(() => api.patch_info())); if (!r) return;
  $("#patch-sub").textContent = `Installed build ${r.build || "?"} · last snapshot ${r.snapshot ? `${r.snapshot} (${r.actions} actions)` : "none yet"} · runs at start-up when the build changes`;
  if (r.report) $("#patch-report").textContent = r.report;
  else if (!$("#patch-report").textContent) $("#patch-report").textContent = "No report yet. Press Check now after a game update.";
  $("#patch-renames").disabled = !r.renamed;
  loadStale();
}
async function loadStale() {
  const r = await run(() => api.stale()); if (!r) return;
  S.stale = r.items;
  const others = (r.profiles || []).filter((p) => p.count);
  $("#stale-card").hidden = !others.length && !r.items.length;
  if ($("#stale-card").hidden) return;
  $("#stale-files").innerHTML = `<span class="small muted">Files:</span>` + (r.profiles || []).map((p) =>
    `<button class="chip ${p.open ? "on" : ""}" data-prof="${esc(p.label)}" title="${p.active ? "The profile the game uses now" : "An exported profile, only used if you load it in game"}">${esc(p.file)}${p.active ? " (in use)" : ""} · ${p.count ? `${p.count} old` : "all fine"}</button>`).join("");
  $$("#stale-files [data-prof]").forEach((b) => (b.onclick = async () => {
    if (S.dirty && !(await confirmBox("Unsaved changes", "You have unsaved binding changes. Discard them?", "Discard"))) return;
    const x = await run(() => api.load_profile(b.dataset.prof));
    if (x) { S.app = x; renderProfiles(); await loadBindings(); await loadStale(); }
  }));
  $("#stale-title").textContent = r.items.length
    ? `${r.items.length} binding${r.items.length === 1 ? "" : "s"} in ${r.file.trim()} the game no longer uses`
    : (r.active ? `Your current profile (${r.file.trim()}) is fine. Nothing to fix.` : `${r.file.trim()} is fine.`);
  $("#stale-apply").hidden = !r.items.length;
  if (!r.items.length) { $("#stale-table").innerHTML = ""; return; }
  $("#stale-table").innerHTML = `<table class="tbl"><thead><tr><th>Your old binding</th><th>On</th><th>What to do</th></tr></thead><tbody>${r.items.map((it, i) => `
    <tr><td class="two" title="${esc(it.key)}"><b>${esc(it.title)}</b><span>${esc(it.group)} · <span class="mono">${esc(it.key.split("/")[1])}</span></span></td>
      <td class="mono small">${esc(it.inputs)}</td>
      <td><select class="field" data-stale="${i}" style="max-width:440px">
        ${it.suggest ? `<option value="move" selected>Move to "${esc(it.suggest_title)}" (${esc(it.suggest_group)})${it.suggest_has ? `, replacing ${esc(it.suggest_has)}` : ""}</option>` : ""}
        <option value="keep" ${it.suggest ? "" : "selected"}>Leave it for now</option>
        <option value="drop">Delete it</option>
      </select>${it.suggest ? `<div class="small muted">Guess: ${esc(it.why)}</div>` : `<div class="small muted">No match found in the current game</div>`}</td></tr>`).join("")}</tbody></table>`;
}
$("#stale-apply").onclick = () => run(async () => {
  const moves = {}, drop = [];
  $$("[data-stale]").forEach((sel) => {
    const it = S.stale[+sel.dataset.stale];
    if (sel.value === "move") moves[it.key] = it.suggest;
    else if (sel.value === "drop") drop.push(it.key);
  });
  const r = await api.fix_stale(moves, drop);
  toast(r.message, "ok"); setDirty(!!r.dirty);
  await loadBindings(); await loadStale();
});
async function startPatch(fn, auto = false) {
  $("#patch-report").textContent = "Reading default bindings from Data.p4k… (can take a minute)";
  try {
    const r = await fn();
    S.patchError = "";
    if (r.cancelled) { loadPatch(); return; }
    await loadPatch(r);
    if (r.changes || r.broken) {
      show("patch");
      const old = (r.old_broken || []).map((p) => p.file).join(", ");
      if (r.active_broken) alertBox("Some of your bindings no longer work", `${r.active_broken} binding${r.active_broken === 1 ? "" : "s"} in the profile the game uses (actionmaps.xml) point at actions the game no longer has, so they do nothing. The Patch check page lists them with a suggested fix for each.`
        + (old ? ` Older exported profiles have some too: ${old}.` : ""));
      else if (old) toast(`Your active profile is fine. Older exported profiles have bindings from earlier game versions that no longer work: ${old}. They only matter if you load them in game.`, "ok");
      else alertBox("Game update", "The game update changed default bindings. See Patch check.");
    }
    loadBindings();
  } catch (e) {
    $("#patch-report").textContent = e.message;
    S.patchError = e.message;
    if (!auto) alertBox("Patch check", e.message);
    loadBindings();
  }
}
$("#names-load").onclick = async () => {
  const b = $("#names-load"); b.disabled = true; b.textContent = "Reading the game files… (up to a minute)";
  S.patchError = "";
  await startPatch(() => call("patch_check", true));
  b.disabled = false; b.textContent = "Load game names";
};
$("#patch-run").onclick = () => startPatch(() => call("patch_check", true));
$("#patch-file").onclick = () => startPatch(() => call("patch_from_file"));
$("#patch-snapshots").onclick = () => run(() => api.open_folder("snapshots"));
$("#patch-renames").onclick = async () => {
  if (!(await confirmBox("Move renamed actions", `Move bindings of renamed actions in ${S.app.profile} to their new names?`, "Move"))) return;
  const r = await run(() => api.apply_renames()); if (!r) return;
  toast(r.message, "ok"); if (r.moved) { await loadBindings(); show("bindings"); }
};

// ------------------------------------------------------------------ add-ons: vJoy
const VJ_STATE = {
  none: ["", "Not installed"], ok: ["ok", "Installed"], old: ["warn", "Old version"], several: ["warn", "More than one installed"],
  broken: ["bad", "Installed, not working"], not_windows: ["", "Needs Windows"],
};
function vjStep(n, title, text, state, btn = "") {
  return `<div class="vj-step ${state}"><span class="n">${state === "done" ? "✓ " : ""}Step ${n}</span><b>${esc(title)}</b><p>${text}</p>${btn}</div>`;
}
async function loadVjoy() {
  const r = await run(() => api.vjoy_status()); if (!r) return;
  S.vjoy = r;
  const [cls, label] = VJ_STATE[r.state] || ["", r.state];
  const pin = r.pinned, inst = r.installs || [], devs = r.devices || [];
  const old = inst.find((i) => i.outdated);
  const installed = ["ok", "broken", "several", "old"].includes(r.state) && !old;
  const notes = [];
  const btn = (act, text, primary = false, extra = "") => `<button class="btn sm ${primary ? "primary" : ""}" data-vact="${act}" ${extra}>${esc(text)}</button>`;

  // step 1: install
  let s1;
  if (r.state === "not_windows") s1 = vjStep(1, "Install vJoy", "vJoy is a Windows driver. Run the app on your gaming PC.", "");
  else if (r.state === "none") s1 = vjStep(1, "Install vJoy " + pin.version, "Downloads the signed Windows 10/11 build from GitHub, checks it is the exact file expected, and runs it. Windows asks you to allow it once.", "now", btn("install", "Install vJoy", true, 'data-help="vjoy.install"'));
  else if (old) s1 = vjStep(1, `Replace old vJoy ${old.version}`, `Old builds often fail on Windows 11. Remove it, restart Windows, then come back and install ${pin.version}.`, "now",
    btn("uninstall", "Remove old vJoy", true, `data-ver="${esc(old.version)}" data-help="vjoy.uninstall"`));
  else s1 = vjStep(1, "vJoy " + (r.version || ""), `Installed${inst[0] && inst[0].publisher ? " (" + esc(inst[0].publisher) + ")" : ""}.`, "done");

  // step 2: device
  let s2;
  if (!installed) s2 = vjStep(2, "Make a virtual joystick", "After the install: one vJoy device with 8 axes and 64 buttons.", "");
  else if (!devs.length) s2 = vjStep(2, "Make a virtual joystick", "vJoy has no device yet. This makes device 1 with 8 axes (room for sliders) and 64 buttons. Windows asks you to allow it.", r.dll_error ? "" : "now", btn("setup", "Make device 1", !r.dll_error, 'data-help="vjoy.setup"'));
  else s2 = vjStep(2, plural(devs.length, "virtual joystick"), devs.map((d) => `Device ${d.id}: ${d.axes.length} axes, ${d.buttons} buttons, ${esc(d.status)}`).join("<br>"), "done");

  // step 3: test
  const dev1 = devs[0];
  const s3 = vjStep(3, "Test it", dev1 ? `Sweeps each axis of device ${dev1.id} and presses button 1, then puts it back to rest. Opens Controller test so you can watch.` : "Needs a vJoy device first.",
    dev1 ? "now" : "", dev1 ? btn("test", "Test device " + dev1.id, false, `data-id="${dev1.id}" data-help="vjoy.test"`) : "");

  // step 4: Star Citizen slot
  const seen = (r.slots && r.slots.seen) || [];
  const warn = r.slots && r.slots.warning;
  const s4 = vjStep(4, "Star Citizen slot", seen.length
    ? seen.map((x) => `Windows sees <b>${esc(x.name)}</b>; Star Citizen should make it <b>js${esc(x.slot == null ? "?" : x.slot)}</b>.`).join("<br>") +
      (warn ? `<br><span style="color:var(--warn)">${esc(warn)}</span>` : " Your own sticks keep their js numbers.")
    : "Once a device exists, this shows which js number the game should give it, so your sticks keep theirs.", seen.length && !warn ? "done" : "");

  if (r.dll_error) notes.push(`<p class="mod-note bad">${esc(r.dll_error)}</p>`);
  if (r.enabled === false) notes.push(`<p class="mod-note bad">vJoy is installed but switched off. Open Configure vJoy from the Start menu and tick Enable vJoy.</p>`);
  if (r.versions && !r.versions.match) notes.push(`<p class="mod-note">vJoy's driver (${esc(r.versions.driver)}) and DLL (${esc(r.versions.dll)}) are different versions. Reinstalling vJoy usually fixes this.</p>`);
  if (r.state === "broken" && !r.dll_error && r.enabled !== false) notes.push(`<p class="mod-note bad">The vJoy driver is not loaded. Restart Windows; if that does not help, remove vJoy in Settings &gt; Apps and install it again here.</p>`);
  if (r.state === "several") notes.push(`<p class="mod-note">Windows lists more than one vJoy: ${inst.map((i) => esc(i.name + " " + i.version)).join(", ")}. Keep one.</p>`);
  if (r.game_running) notes.push(`<p class="mod-note">Star Citizen is running. Close it before installing or testing.</p>`);

  $("#vjoy-card").innerHTML = `
    <div class="mod-top"><h2>vJoy</h2><span class="muted small">by Shaul Eizikovich, Windows 10/11 build signed by BrunnerInnovation</span>
      <span class="pill ${cls}">${esc(label)}</span><button class="linkish" data-url="${esc(pin.page)}">GitHub page</button></div>
    <p class="mod-about">Lets a program act as a joystick. Star Citizen sees it like a real stick, so you can bind its buttons and sliders in game. Joystick Gremlin, or later a touch panel from this app, feeds it. The app never changes your VKB sticks.</p>
    <div class="vj-steps">${s1}${s2}${s3}${s4}</div>
    ${notes.join("")}`;
  $$("#vjoy-card [data-url]").forEach((b) => (b.onclick = () => run(() => api.open_url(b.dataset.url))));
  $$("#vjoy-card [data-vact]").forEach((b) => (b.onclick = () => vjoyAction(b.dataset.vact, b)));
  applyHelpTitles();
}
async function vjoyAction(act, btn) {
  const pin = S.vjoy.pinned;
  if (act === "install" && !(await confirmBox(`Install vJoy ${pin.version}`,
    `Downloads ${pin.name} from GitHub (about 5 MB), checks it byte for byte against the copy this app was made with, and runs it. ` +
    "Windows will ask whether to allow it: press Yes. A small progress window shows while the driver goes in. Close Star Citizen first.", "Install"))) return;
  if (act === "uninstall" && !(await confirmBox("Remove old vJoy", `Runs the uninstaller of vJoy ${btn.dataset.ver}. Windows asks whether to allow it. ` +
    "Anything that uses vJoy (Joystick Gremlin profiles) stops working until the new one is in. Restart Windows afterwards.", "Remove"))) return;
  if (act === "setup" && !(await confirmBox("Make vJoy device 1", "Runs vJoy's own vJoyConfig to make device 1 with 8 axes and 64 buttons. Windows asks whether to allow it.", "Make device"))) return;
  btn.disabled = true;
  const label = btn.textContent;
  btn.textContent = { install: "Installing…", uninstall: "Removing…", setup: "Working…", test: "Moving…" }[act] || label;
  let r;
  if (act === "test") {
    const p = run(() => api.vjoy_test(+btn.dataset.id));
    setTimeout(async () => {              // watch it move on Controller test
      try {
        const d = await api.devices(); S.devices = d.items;
        const v = d.items.find((x) => x.name.toLowerCase().includes("vjoy")); if (v) S.testGuid = v.guid;
      } catch { /* ignore */ }
      $("#test-auto").checked = false; show("test");
    }, 400);
    r = await p;
  } else {
    const calls = { install: () => api.vjoy_install(), uninstall: () => api.vjoy_uninstall(btn.dataset.ver), setup: () => api.vjoy_setup(1) };
    r = await run(calls[act]);
  }
  btn.disabled = false; btn.textContent = label;
  if (r) toast(r.message, "ok");
  if (act !== "test") loadVjoy();
}
$("#vjoy-refresh").onclick = () => loadVjoy();

// ------------------------------------------------------------------ mods
const MOD_STATE = {
  not_installed: ["", "Not installed"], ok: ["ok", "Installed"], missing: ["bad", "Files missing"], changed: ["warn", "Changed outside the app"],
};
function modCard(m, gb) {
  const inst = m.installed;
  let [cls, label] = MOD_STATE[m.state] || ["", m.state];
  if (m.update) [cls, label] = ["acc", "Update available"];
  const fact = (k, v, title = "") => `<div><div class="muted small">${esc(k)}</div><b class="${title ? "mono" : ""}" title="${esc(title)}">${esc(v || "-")}</b></div>`;
  const gameB = gb.change ? `${gb.branch} · ${gb.change}` : (gb.version || "");
  const notes = [];
  if (m.ptu && m.ptu_note) notes.push(`<p class="mod-note">${esc(m.ptu_note)}</p>`);
  if (inst && m.build_match === false) notes.push(`<p class="mod-note">Made for a different game build than the one installed. If text is blank in game, check for updates.</p>`);
  for (const p of m.problems || []) notes.push(`<p class="mod-note bad">${esc(p)}</p>`);
  if (m.error) notes.push(`<p class="mod-note bad">${esc(m.error)}</p>`);
  const canInstall = !inst || m.update || m.state === "missing" || m.state === "changed";
  return `<div class="card card-pad mod-card" data-mod="${esc(m.id)}">
    <div class="mod-top"><h2>${esc(m.name)}</h2><span class="muted small">by ${esc(m.author || "?")}</span>
      <span class="pill ${cls}">${esc(label)}</span><button class="linkish" data-url="${esc(m.url)}">GitHub page</button><span class="spacer" style="flex-grow:1"></span>
      ${m.user && !inst ? `<button class="btn sm" data-mact="forget">Take off list</button>` : ""}
      ${inst ? `<button class="btn sm danger" data-mact="remove" data-help="mods.remove">Remove</button>` : ""}
      ${m.cached && (m.state === "missing" || m.state === "changed" || !inst) ? `<button class="btn sm" data-mact="reinstall" data-help="mods.reinstall">Reinstall</button>` : ""}
      ${canInstall ? `<button class="btn sm primary" data-mact="install" data-help="mods.install">${inst ? (m.update ? "Update" : "Download again") : "Install"}</button>` : ""}
    </div>
    <p class="mod-about">${esc(m.about)}</p>
    <div class="mod-facts">
      ${fact("Installed", inst ? inst.label : "")}
      ${fact("Newest on GitHub", m.latest ? m.latest.label : "Press Check for updates")}
      ${fact("Made for game build", m.made_for, m.made_for)}
      ${fact("Your game build", gameB, gameB)}
    </div>
    ${notes.join("")}
  </div>`;
}
async function loadMods(check) {
  if (check) $("#mods-check").disabled = true;
  const r = await run(() => api.mods_list(!!check));
  $("#mods-check").disabled = false;
  if (!r) return;
  S.mods = r;
  $("#mods-sub").textContent = `Community text packs for ${r.channel}, kept up to date after every patch`;
  const left = r.leftovers || [];
  const leftHtml = left.length ? `<div class="card card-pad mod-card" id="mods-leftovers">
      <div class="mod-top"><h2>Text files this app did not install</h2><span class="pill warn">${esc(r.channel)}</span><span class="spacer" style="flex-grow:1"></span>
        <button class="btn sm danger" id="mods-clear" data-help="mods.clear_leftovers">Take them out</button></div>
      <p class="mod-about">The game is reading these instead of its own text. If ship or item names look wrong or blank, this is usually an old text pack copied in by hand.
        Taking them out puts the game back to its own text; copies are kept in the Mods folder.</p>
      <div>${left.map((f) => `<div><b class="mono">${esc(f.path.replace(/\//g, "\\"))}</b> <span class="muted small">${esc(f.modified)} · ${(f.size / 1048576).toFixed(1)} MB</span></div>`).join("")}</div>
    </div>` : "";
  $("#mods-list").innerHTML = leftHtml + (r.items.map((m) => modCard(m, r.game_build)).join("") || `<div class="empty">No packs on the list.</div>`);
  const clr = $("#mods-clear");
  if (clr) clr.onclick = async () => {
    if (!(await confirmBox(`Take old text files out of ${r.channel}`, `Moves ${left.map((f) => f.path).join(", ")} out of the game folder into the Mods folder. Close the game first.`, "Take them out"))) return;
    const x = await run(() => api.mods_clear_leftovers()); if (x) { toast(x.message, "ok"); loadMods(false); }
  };
  $$("#mods-list [data-url]").forEach((b) => (b.onclick = () => run(() => api.open_url(b.dataset.url))));
  $$("#mods-list [data-mact]").forEach((b) => (b.onclick = () => modAction(b.closest("[data-mod]").dataset.mod, b.dataset.mact, b)));
  applyHelpTitles();
  if (check) {
    const ups = r.items.filter((m) => m.update).length, errs = r.items.filter((m) => m.error).length;
    toast(errs ? "Could not check every pack. See the red notes." : ups ? `${plural(ups, "update")} available.` : "Everything installed is up to date.", errs ? "err" : "ok");
  }
}
async function modAction(id, act, btn) {
  const m = S.mods.items.find((x) => x.id === id); if (!m) return;
  const ch = S.mods.channel;
  if (act === "install") {
    const extra = m.ptu && m.ptu_note ? " " + m.ptu_note : "";
    const ok = await confirmBox(`${m.installed ? "Update" : "Install"} ${m.name} in ${ch}`,
      `Downloads the newest ${m.name} from GitHub and puts its text files into ${S.mods.channel_dir}\\data\\Localization. ` +
      `If the pack sets a language, that one line is added to user.cfg; the rest of your user.cfg stays as it is. ` +
      `Anything already there that this app did not put there is copied aside first. Close the game before you go on.${extra}`, m.installed ? "Update" : "Install");
    if (!ok) return;
  }
  let restore = false;
  if (act === "remove") {
    const had = Object.keys((m.installed && m.installed.replaced) || {});
    const body = `<p>Takes ${esc(m.name)}'s files out of the ${esc(ch)} folder and undoes its user.cfg line, so the game uses its own text again.</p>` +
      (had.length ? `<p>Before the app installed it, there was already a text file there (${esc(had.join(", "))}). That is often an older copy of a pack,
        which shows wrong or missing names after a patch, so it is not put back unless you ask. A copy stays in the Mods folder.</p>` : "");
    const btns = [{ label: "Cancel", value: null }];
    if (had.length) btns.push({ label: "Remove and put the old file back", value: "restore" });
    btns.push({ label: "Remove", primary: true, value: "remove" });
    const v = await modal({ title: `Remove ${m.name} from ${ch}`, body, buttons: btns });
    if (!v) return;
    restore = v === "restore";
  }
  btn.disabled = true;
  const call = { install: api.mods_install, reinstall: api.mods_reinstall, remove: (x) => api.mods_remove(x, restore), forget: api.mods_forget }[act];
  const r = await run(() => call(id));
  btn.disabled = false;
  if (r) { toast(r.message, "ok"); loadMods(false); }
}
$("#mods-check").onclick = () => loadMods(true);
$("#mods-folder").onclick = () => run(() => api.open_folder("mods"));
$("#mods-add").onclick = async () => {
  const url = await promptBox("Add a text pack from GitHub", "Its GitHub page, e.g. https://github.com/MrKraken/StarStrings. It must publish a zip release with Data\\Localization inside.");
  if (!url) return;
  const r = await run(() => api.mods_add(url)); if (r) { toast(r.message, "ok"); loadMods(false); }
};
async function modsStartup() {
  try { const r = await api.mods_startup(); for (const n of r.notes || []) toast(n, "ok"); } catch { /* optional */ }
}

// ------------------------------------------------------------------ settings
async function loadSettings() {
  const r = await run(() => api.get_settings()); if (!r) return;
  const f = $("#settings-form");
  f.innerHTML = r.paths.map((p) => `<div class="form-row"><label for="set-${p.key}"><b>${esc(p.title)}</b></label>
      <input class="field mono" id="set-${p.key}" data-k="${p.key}" value="${esc(p.value)}"><button class="btn" data-browse="${p.key}" data-kind="${p.kind}">Browse…</button>
      <span class="desc">${esc(p.summary)}</span></div>`).join("")
    + r.toggles.map((t) => `<div class="form-row"><span></span><label class="switch"><input type="checkbox" data-t="${t.key}" ${t.value ? "checked" : ""}><b>${esc(t.title)}</b></label><span></span>
      <span class="desc">${esc(t.summary)}</span></div>`).join("")
    + `<div class="form-row"><label for="set-keep"><b>${esc(r.keep.title)}</b></label><input class="field" type="number" min="1" max="500" id="set-keep" value="${r.keep.value}" style="width:110px"><span></span>
      <span class="desc">${esc(r.keep.summary)}</span></div>`;
  $("#game-text-status").textContent = r.game_text;
  $$("[data-browse]", f).forEach((b) => (b.onclick = async () => {
    const p = await run(() => api.browse(b.dataset.kind)); if (p && p.path) $(`#set-${b.dataset.browse}`).value = p.path;
  }));
}
$("#settings-save").onclick = async () => {
  const v = {};
  $$("[data-k]").forEach((i) => (v[i.dataset.k] = i.value));
  $$("[data-t]").forEach((i) => (v[i.dataset.t] = i.checked));
  v.keep_auto_backups = $("#set-keep").value;
  const r = await run(() => api.save_settings(v)); if (!r) return;
  S.app = r; renderChannels(); renderProfiles(); loadBindings(); toast(r.message, "ok");
};
$("#reload-text").onclick = async () => { const r = await run(() => api.reload_game_text()); if (r) $("#game-text-status").textContent = r.status; };
$("#edit-notes").onclick = async () => { const r = await run(() => api.edit_notes()); if (r) alertBox("Your own notes", r.message); };
$("#data-folder").onclick = () => run(() => api.open_folder("data"));

// ------------------------------------------------------------------ help
$("#help-btn").onclick = async () => {
  const r = await run(() => api.help_overview()); if (!r) return;
  modal({ title: r.title, wide: true, body: `<p>${esc(r.summary)}</p>${r.details ? `<div class="details-text">${esc(r.details)}</div>` : ""}
      <dl class="facts">${r.tabs.map(([k, v]) => `<dt><b>${esc(k)}</b></dt><dd>${esc(v)}</dd>`).join("")}</dl>`,
    buttons: [{ label: "Close", primary: true, value: true }] });
};

// ------------------------------------------------------------------ start
async function start() {
  let r;
  try { r = await api.init(); }
  catch (e) { await alertBox("Could not start", e.message); return; }
  S.app = r;
  renderChannels(); renderProfiles();
  show("bindings");
  await loadBindings();
  await refreshDeviceCards();
  loadCopyNote();
  applyHelpTitles();
  pollStatus();
  pollLive();
  if (!r.install_found) {
    show("settings");
    alertBox("Star Citizen not found", "Set the install folder in Settings (the folder that contains LIVE and PTU).");
    return;
  }
  if (r.backed_up) toast("Your profiles changed since the last backup, so a new backup was made.", "ok");
  modsStartup();
  if (r.patch_needed) startPatch(() => call("patch_check", false), true);
}
let started = false;
const go = () => { if (!started) { started = true; start(); } };
if (DEV) go();
else if (window.pywebview && window.pywebview.api) go();
else window.addEventListener("pywebviewready", go);
