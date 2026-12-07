// Shared helpers, the application shell and the components used by several pages.
// Strict CSP: no inline scripts or style attributes; all text goes in through textContent.
"use strict";
const S = { csrf: "", me: null };

// ---------------------------------------------------------------- DOM helpers
function h(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === false || v == null) continue;
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "text") e.textContent = v;
    else e.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids.flat(Infinity)) if (k != null && k !== false) e.append(k.nodeType ? k : document.createTextNode(String(k)));
  return e;
}
const $ = (s, r) => (r || document).querySelector(s);
const clear = (e) => { while (e.firstChild) e.removeChild(e.firstChild); return e; };
const NS = "http://www.w3.org/2000/svg";
const ICONS = {
  menu: "M3 6h18M3 12h18M3 18h18", overview: "M3 3h7v9H3zM14 3h7v5h-7zM14 12h7v9h-7zM3 16h7v5H3z",
  cabinet: "M5 3h14v18H5zM9 8h6M12 12v5M9.5 14.5h5", events: "M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01",
  bell: "M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9M13.7 21a2 2 0 0 1-3.4 0", config: "M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6",
  admin: "M12 2l8 4v6c0 5-3.5 9-8 10-4.5-1-8-5-8-10V6zM9 12l2 2 4-4", camera: "M23 7l-7 5 7 5zM1 5h15v14H1z",
  down: "M6 9l6 6 6-6", x: "M18 6L6 18M6 6l12 12", logout: "M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9",
  key: "M21 2l-2 2m-7.6 7.6a5.5 5.5 0 1 1-7.8 7.8 5.5 5.5 0 0 1 7.8-7.8zm0 0L15.5 7.5m0 0l3 3L22 7l-3-3m-3.5 3.5L19 4",
  image: "M3 3h18v18H3zM8.5 10a1.5 1.5 0 1 0 0-3 1.5 1.5 0 0 0 0 3zM21 15l-5-5L5 21", more: "M12 5h.01M12 12h.01M12 19h.01",
  pulse: "M20.8 4.6a5.5 5.5 0 0 0-7.8 0L12 5.7l-1-1.1a5.5 5.5 0 0 0-7.8 7.8l1 1.1L12 21l7.8-7.5 1-1.1a5.5 5.5 0 0 0 0-7.8zM3.5 12h5l1.5-3 3 6 1.5-3h6",
  sun: "M12 17a5 5 0 1 0 0-10 5 5 0 0 0 0 10zM12 1v2M12 21v2M4.2 4.2l1.4 1.4M18.4 18.4l1.4 1.4M1 12h2M21 12h2M4.2 19.8l1.4-1.4M18.4 5.6l1.4-1.4",
  moon: "M21 12.8A9 9 0 1 1 11.2 3 7 7 0 0 0 21 12.8z", map: "M9 4L3 6v14l6-2 6 2 6-2V4l-6 2-6-2zM9 4v14M15 6v14",
  stop: "M6 6h12v12H6z", play: "M6 4l14 8-14 8z", download: "M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M7 10l5 5 5-5M12 15V3", plus: "M12 5v14M5 12h14",
};
function icon(name, cls) {
  const s = document.createElementNS(NS, "svg");
  s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("class", "ico" + (cls ? " " + cls : "")); s.setAttribute("aria-hidden", "true"); s.setAttribute("focusable", "false");
  const p = document.createElementNS(NS, "path"); p.setAttribute("d", ICONS[name] || ""); s.append(p);
  return s;
}
// ---------------------------------------------------------------- light / dark theme (the choice is saved; theme.js applies it before paint)
const THEME_KEY = "aedc.theme";
const SYS_DARK = window.matchMedia("(prefers-color-scheme: dark)");
const theme = () => document.documentElement.getAttribute("data-theme") || (SYS_DARK.matches ? "dark" : "light");
const logoSrc = () => (theme() === "dark" ? "/static/img/logo-ondark.png" : "/static/img/logo-onlight.png");
function syncTheme() {
  document.querySelectorAll("img[data-logo]").forEach((i) => { i.src = logoSrc(); });
  document.querySelectorAll(".themebtn").forEach((b) => b.setAttribute("aria-label", theme() === "dark" ? "Switch to light theme" : "Switch to dark theme"));
}
function setTheme(t) {
  document.documentElement.setAttribute("data-theme", t);
  try { localStorage.setItem(THEME_KEY, t); } catch (e) { /* not saved; still applies to this page */ }
  syncTheme();
}
SYS_DARK.addEventListener("change", syncTheme);
function themeButton() {
  const b = h("button", { class: "iconbtn themebtn", type: "button", title: "Light or dark theme", onclick: () => setTheme(theme() === "dark" ? "light" : "dark") },
    icon("moon", "ico-moon"), icon("sun", "ico-sun"));
  b.setAttribute("aria-label", theme() === "dark" ? "Switch to light theme" : "Switch to dark theme");
  return b;
}
function logo(cls) {
  return h("img", { src: logoSrc(), alt: "Think Health", class: cls || "", width: "102", height: "30", "data-logo": true });
}
syncTheme();

// ---------------------------------------------------------------- data
async function api(method, path, body) {
  const opt = { method, headers: {}, credentials: "same-origin" };
  if (method !== "GET") { opt.headers["X-CSRF-Token"] = S.csrf; opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body || {}); }
  const r = await fetch(path, opt);
  let data = {};
  try { data = await r.json(); } catch (e) { /* not json */ }
  if (r.status === 401 && !path.startsWith("/api/login")) { location.href = "/login"; throw new Error("login"); }
  if (!r.ok) { const e = new Error(data.error || ("Error " + r.status)); e.status = r.status; throw e; }
  return data;
}

// ---------------------------------------------------------------- formatting
const pad = (n) => String(n).padStart(2, "0");
function fmtTime(ts) {
  if (!ts) return "never";
  const d = new Date(ts * 1000);
  return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate()) + " " + pad(d.getHours()) + ":" + pad(d.getMinutes());
}
const fmtClock = (ts) => { const d = new Date(ts * 1000); return pad(d.getHours()) + ":" + pad(d.getMinutes()) + ":" + pad(d.getSeconds()); };
function ago(ts, now) {
  if (!ts) return "never";
  const s = Math.max(0, (now || Date.now() / 1000) - ts);
  if (s < 90) return "just now";
  if (s < 5400) return Math.round(s / 60) + " min ago";
  if (s < 172800) return Math.round(s / 3600) + " h ago";
  return Math.round(s / 86400) + " days ago";
}
function secAgo(s) {
  if (s == null) return "never";
  if (s < 5) return "just now";
  if (s < 90) return Math.round(s) + " s ago";
  if (s < 5400) return Math.round(s / 60) + " min ago";
  return Math.round(s / 3600) + " h ago";
}
const nz = (a, b) => (a == null ? b : a);
const num = (v, d) => (v == null ? "–" : Number(v).toFixed(d == null ? 1 : d));

// ---------------------------------------------------------------- status (never colour alone: icon + word)
const ICON = { ok: "✓", warning: "▲", critical: "✕", unknown: "?", info: "i", offline: "○" };
function badge(level, text) {
  return h("span", { class: "badge b-" + level }, h("span", { class: "bi", "aria-hidden": "true" }, ICON[level] || "?"), text);
}
const CONN = { online: ["ok", "Online"], late: ["warning", "Report late"], offline: ["offline", "Offline"], pending: ["unknown", "Not reporting yet"] };
const connBadge = (c) => badge(CONN[c][0], CONN[c][1]);
const HEALTH = { ok: "Normal", warning: "Warning", critical: "Critical", unknown: "Unknown", offline: "Offline" };
const STATUS_TEXT = { READY: "Ready", ATTENTION: "AED needs attention", SERVICE: "Service required", IN_USE: "AED switched on", DARK: "No status flash",
  IRREGULAR: "Irregular flashing", UNCLEAR: "Flash colour unclear", OVEREXPOSED: "Picture too bright", BEEPING: "AED beeping",
  CAMERA_ERROR: "Camera error", NO_ROI: "Light not located", STARTING: "Starting", FINDING: "Locating light" };
const SEV = (s) => (s === "critical" ? "critical" : s === "warning" ? "warning" : s === "ok" ? "ok" : "info");
const LEVEL_WORD = { critical: "Critical", warning: "Warning", info: "Info", ok: "Normal" };
function cabHealth(c) { return c.connection === "offline" ? "offline" : c.health; }
const statusBadge = (c) => c.status ? badge(c.status_level === "ok" ? "ok" : c.status_level || "unknown", STATUS_TEXT[c.status] || c.status) : badge("unknown", "No status yet");

// ---------------------------------------------------------------- feedback
function toast(text, kind) {
  let box = $("#toasts");
  if (!box) { box = h("div", { id: "toasts", class: "toasts", role: "status", "aria-live": "polite" }); document.body.append(box); }
  const t = h("div", { class: "toast" + (kind === "err" ? " err" : "") }, text);
  box.append(t); setTimeout(() => t.remove(), kind === "err" ? 8000 : 4500);
}
function flash(box, text, kind) { toast(text, kind); }
function guard(box, fn) {               // run a button action; errors are shown as a toast
  return async (ev) => {
    const b = ev && ev.currentTarget; if (b && b.tagName === "BUTTON") b.disabled = true;
    try { await fn(ev); } catch (e) { if (e.message !== "login") toast(e.message, "err"); } finally { if (b && b.tagName === "BUTTON") b.disabled = false; }
  };
}

// ---------------------------------------------------------------- dialogs
function openDialog(o) {
  const d = h("dialog", { class: o.wide ? "wide" : "", "aria-labelledby": "dlgt" });
  const close = () => { d.close(); };
  const foot = (o.actions || []).length ? h("div", { class: "dlg-f" }, o.actions.map((a) => h("button", { class: a.kind || "", type: "button", onclick: guard(null, async () => {
    const keep = a.onClick ? await a.onClick(d) : undefined; if (keep !== false) close(); }) }, a.label))) : null;
  d.append(h("div", { class: "dlg-h" }, h("h3", { id: "dlgt" }, o.title), h("button", { class: "iconbtn", type: "button", "aria-label": "Close", onclick: close }, icon("x"))),
    h("div", { class: "dlg-b" }, o.body)); if (foot) d.append(foot);
  d.addEventListener("close", () => { if (o.onClose) o.onClose(); d.remove(); });
  document.body.append(d); d.showModal();
  return d;
}
function confirmDlg(text, o) {
  o = o || {};
  return new Promise((res) => {
    let ok = false;
    openDialog({ title: o.title || "Please confirm", body: h("p", {}, text), onClose: () => res(ok),
      actions: [{ label: "Cancel" }, { label: o.ok || "Confirm", kind: o.danger ? "danger" : "primary", onClick: () => { ok = true; } }] });
  });
}
function promptDlg(title, label, o) {
  o = o || {};
  return new Promise((res) => {
    let val = null;
    const inp = h(o.multiline ? "textarea" : "input", { id: "dlginp", type: o.type || "text", placeholder: o.placeholder || "", autocomplete: o.autocomplete || "off" });
    const d = openDialog({ title, body: h("div", { class: "field" }, h("label", { for: "dlginp" }, label), inp, o.hint ? h("div", { class: "hint" }, o.hint) : null),
      onClose: () => res(val), actions: [{ label: "Cancel" }, { label: o.ok || "Save", kind: "primary", onClick: () => {
        if (o.required && !inp.value.trim()) { inp.focus(); return false; } val = inp.value; } }] });
    inp.addEventListener("keydown", (e) => { if (e.key === "Enter" && !o.multiline) { e.preventDefault(); d.querySelector(".dlg-f .primary").click(); } });
    inp.focus();
  });
}

// ---------------------------------------------------------------- tabs (hash-linked, arrow keys)
function tabbar(items, onSelect, o) {
  o = o || {};
  const keys = items.map((x) => x[0]);
  const fromHash = () => { const k = location.hash.slice(1); return keys.includes(k) ? k : o.initial || keys[0]; };
  let cur = o.hash === false ? (o.initial || keys[0]) : fromHash();
  const bar = h("div", { class: "tabs", role: "tablist", "aria-label": o.label || "Sections" });
  const btns = items.map(([k, label]) => h("button", { class: "tab", role: "tab", id: "tab-" + k, type: "button", "aria-selected": String(k === cur), tabindex: k === cur ? "0" : "-1",
    onclick: () => select(k, true) }, label));
  btns.forEach((b) => bar.append(b));
  bar.addEventListener("keydown", (e) => {
    const i = keys.indexOf(cur); let j = null;
    if (e.key === "ArrowRight") j = (i + 1) % keys.length; else if (e.key === "ArrowLeft") j = (i - 1 + keys.length) % keys.length;
    else if (e.key === "Home") j = 0; else if (e.key === "End") j = keys.length - 1;
    if (j != null) { e.preventDefault(); select(keys[j], true); btns[j].focus(); }
  });
  function select(k, user) {
    cur = k;
    btns.forEach((b, i) => { b.setAttribute("aria-selected", String(keys[i] === k)); b.tabIndex = keys[i] === k ? 0 : -1; });
    if (user && o.hash !== false) history.replaceState(null, "", "#" + k);
    const pn = bar.nextElementSibling; if (pn && pn.getAttribute("role") === "tabpanel") pn.setAttribute("aria-labelledby", "tab-" + k);
    onSelect(k);
  }
  if (o.hash !== false) window.addEventListener("hashchange", () => { const k = fromHash(); if (k !== cur) select(k, false); });
  return { el: bar, current: () => cur, select, start: () => onSelect(cur) };
}
function tabpanel(k) { return h("div", { role: "tabpanel", "aria-labelledby": "tab-" + k, id: "panel" }); }

// segmented control for periods etc.
function seg(list, current, onpick, label) {
  const box = h("div", { class: "seg", role: "group", "aria-label": label || "Period" });
  list.forEach(([v, t]) => box.append(h("button", { type: "button", "aria-pressed": String(v === current), onclick: (e) => {
    box.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", "false")); e.currentTarget.setAttribute("aria-pressed", "true"); onpick(v); } }, t)));
  return box;
}
const periodTabs = (list, current, onpick) => seg(list, current, onpick, "Period");

// ---------------------------------------------------------------- dropdown menus
function dropdown(button, items) {
  const menu = h("div", { class: "menu", role: "menu", hidden: true });
  items.filter(Boolean).forEach((it) => menu.append(it.header ? h("div", { class: "mh" }, it.header) :
    h("button", { class: "mi" + (it.danger ? " danger" : ""), role: "menuitem", type: "button", onclick: (e) => { hide(); it.onClick(e); } }, it.icon ? icon(it.icon) : null, it.label)));
  const wrap = h("div", { class: "menuwrap" }, button, menu);
  button.setAttribute("aria-haspopup", "menu"); button.setAttribute("aria-expanded", "false");
  const show = () => { menu.hidden = false; button.setAttribute("aria-expanded", "true"); const f = menu.querySelector(".mi"); if (f) f.focus(); document.addEventListener("click", outside, true); };
  const hide = () => { menu.hidden = true; button.setAttribute("aria-expanded", "false"); document.removeEventListener("click", outside, true); };
  const outside = (e) => { if (!wrap.contains(e.target)) hide(); };
  button.addEventListener("click", () => (menu.hidden ? show() : hide()));
  menu.addEventListener("keydown", (e) => {
    const its = [...menu.querySelectorAll(".mi")], i = its.indexOf(document.activeElement);
    if (e.key === "Escape") { hide(); button.focus(); } else if (e.key === "ArrowDown") { e.preventDefault(); its[(i + 1) % its.length].focus(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); its[(i - 1 + its.length) % its.length].focus(); }
  });
  return wrap;
}

// ---------------------------------------------------------------- application shell
const SIDEBAR_KEY = "aedc.sidebar";
function changePassword() {
  const cur = h("input", { id: "pw_cur", type: "password", autocomplete: "current-password" }), nw = h("input", { id: "pw_new", type: "password", autocomplete: "new-password" });
  openDialog({ title: "Change password", body: [h("div", { class: "field" }, h("label", { for: "pw_cur" }, "Current password"), cur),
    h("div", { class: "field" }, h("label", { for: "pw_new" }, "New password"), nw, h("div", { class: "hint" }, "At least 12 characters."))],
    actions: [{ label: "Cancel" }, { label: "Change password", kind: "primary", onClick: async () => { await api("POST", "/api/password", { current: cur.value, new: nw.value }); toast("Password changed."); } }] });
}
async function boot(page, needRole) {
  const me = await api("GET", "/api/me");
  S.me = me; S.csrf = me.csrf;
  document.body.classList.add("anim"); setTimeout(() => document.body.classList.remove("anim"), 2500);
  const rank = { viewer: 1, operator: 2, admin: 3 };
  if (needRole && rank[me.role] < rank[needRole]) { location.href = "/"; throw new Error("role"); }
  const main = $("#main");
  const links = [["/", "Overview", "dashboard", "overview"], ["/fleet", "Cabinets", "fleet", "cabinet"], ["/events", "Events", "events", "events"],
    ["/alerts", "Alerts", "alerts", "bell"], ["/config", "Configuration", "config", "config"]];
  if (me.role === "admin") links.push(["/admin", "Administration", "admin", "admin"]);
  const nav = h("nav", { "aria-label": "Main" }, h("div", { class: "navlabel" }, "Monitoring"),
    links.slice(0, 4).map(link), h("div", { class: "navlabel" }, "Manage"), links.slice(4).map(link));
  function link([href, label, key, ic]) {
    return h("a", { class: "navlink", href, title: label, "aria-current": key === page ? "page" : false }, icon(ic), h("span", { class: "lbl" }, label),
      key === "alerts" && me.open_alerts ? h("span", { class: "count", "aria-label": me.open_alerts + " open alerts" }, me.open_alerts) : null);
  }
  const side = h("aside", { class: "sidebar", id: "sidebar", "aria-label": "Navigation" },
    h("div", { class: "sidelogo" }, logo(), h("span", { class: "mark", "aria-hidden": "true" }, icon("pulse"))), nav,
    h("div", { class: "sidefoot" }, "AED Central · " + me.org));
  const burger = h("button", { class: "iconbtn", id: "burger", type: "button", "aria-controls": "sidebar", "aria-label": "Show or hide the navigation" }, icon("menu"));
  const narrow = () => window.matchMedia("(max-width: 1023px)").matches;
  const sync = () => burger.setAttribute("aria-expanded", String(narrow() ? document.body.classList.contains("drawer") : !document.body.classList.contains("rail")));
  if (localStorage.getItem(SIDEBAR_KEY) === "collapsed") document.body.classList.add("rail");
  burger.addEventListener("click", () => {
    if (narrow()) document.body.classList.toggle("drawer");
    else { const r = document.body.classList.toggle("rail"); localStorage.setItem(SIDEBAR_KEY, r ? "collapsed" : "expanded"); }
    sync();
  });
  window.matchMedia("(max-width: 1023px)").addEventListener("change", () => { document.body.classList.remove("drawer"); sync(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && document.body.classList.contains("drawer")) { document.body.classList.remove("drawer"); sync(); burger.focus(); } });
  sync();
  const initials = (me.name || me.email).split(/[\s@.]/).filter(Boolean).slice(0, 2).map((x) => x[0].toUpperCase()).join("");
  const ub = h("button", { class: "userbtn", type: "button", "aria-label": "Account menu for " + me.email }, h("span", { class: "avatar", "aria-hidden": "true" }, initials),
    h("span", { class: "who" }, h("b", {}, me.name && me.name !== "Administrator" ? me.name : me.email), h("span", {}, me.role[0].toUpperCase() + me.role.slice(1) + " · " + me.org)), icon("down"));
  const um = dropdown(ub, [{ header: h("div", {}, h("div", { class: "strong" }, me.email), h("div", { class: "mut" }, me.org + " · " + me.role)) },
    { label: "Change password", icon: "key", onClick: changePassword },
    { label: "Log out", icon: "logout", danger: true, onClick: async () => { await api("POST", "/api/logout"); location.href = "/login"; } }]);
  um.classList.add("usermenu");
  const top = h("header", { class: "topbar" }, burger, h("a", { class: "brand", href: "/", "aria-label": "AED Central home" }, logo(), h("span", { class: "pname" }, "AED Central")),
    h("span", { class: "grow" }), themeButton(), um);
  const content = h("div", { class: "content" });
  main.parentNode.insertBefore(content, main); content.append(main);
  document.body.prepend(top, side, h("div", { class: "backdrop", onclick: () => { document.body.classList.remove("drawer"); sync(); } }));
  return me;
}
const can = (role) => ({ viewer: 1, operator: 2, admin: 3 }[S.me.role] >= { viewer: 1, operator: 2, admin: 3 }[role]);

function pageHead(title, o) {
  o = o || {};
  return h("div", { class: "pagehead" }, h("div", {}, o.crumbs ? h("div", { class: "crumbs" }, o.crumbs) : null, h("h1", {}, title),
    o.sub ? h("p", { class: "sub" }, o.sub) : null, o.badges ? h("div", { class: "badges" }, o.badges) : null),
    o.actions ? h("div", { class: "actions" }, o.actions) : null);
}
function block(title, body, o) {
  o = o || {};
  return h("section", { class: "block" }, h("div", { class: "bh" }, h("h2", {}, title), o.side || null), o.sub ? h("p", { class: "mut small" }, o.sub) : null, body);
}
function kpi(label, n, level, detail) {
  return h("div", { class: "kpi" + (level ? " k-" + level : "") }, h("div", { class: "l" }, label), h("div", { class: "n" }, n), detail ? h("div", { class: "d" }, detail) : null);
}
const tile = (n, label, level) => kpi(label, n, level);
function table(headers, rows, o) {
  o = o || {};
  return h("div", { class: "tablewrap" }, h("table", { class: o.resp === false ? "" : "resp" },
    h("thead", {}, h("tr", {}, headers.map((t) => h("th", { scope: "col", class: t === "" ? "act" : "" }, t)))),
    h("tbody", {}, rows.map((cells) => h("tr", {}, cells.map((c, i) => h("td", { "data-label": headers[i], class: headers[i] === "" ? "act" : "" }, c)))))));
}

// ---------------------------------------------------------------- charts (one measure per chart, hover read-out)
function lineChart(rows, o) {
  const W = 560, H = 170, L = 40, R = 8, T = 8, B = 22;
  const el = (n, a) => { const e = document.createElementNS(NS, n); for (const k in a) e.setAttribute(k, a[k]); return e; };
  const pts = rows.filter((r) => r[o.key] != null);
  const box = h("div", { class: "chartbox" });
  if (!pts.length) return box.appendChild(h("div", { class: "empty" }, "No data in this period")) && box;
  const x0 = pts[0].ts, x1 = Math.max(pts[pts.length - 1].ts, x0 + 60);
  let lo = Math.min(...pts.map((r) => (o.lo ? nz(r[o.lo], r[o.key]) : r[o.key])));
  let hi = Math.max(...pts.map((r) => (o.hi ? nz(r[o.hi], r[o.key]) : r[o.key])));
  if (o.min != null) lo = Math.min(lo, o.min); if (o.max != null) hi = Math.max(hi, o.max);
  if (hi - lo < 1) { hi += 0.5; lo -= 0.5; }
  const X = (t) => L + ((t - x0) / (x1 - x0)) * (W - L - R), Y = (v) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
  const Ynz = (v, fb) => Y(v == null ? fb : v);
  const svg = el("svg", { viewBox: "0 0 " + W + " " + H, class: "chart", role: "img", "aria-label": o.title + ", " + pts.length + " points" });
  for (let i = 0; i <= 3; i++) {
    const v = lo + ((hi - lo) * i) / 3, y = Y(v);
    svg.append(el("line", { x1: L, x2: W - R, y1: y, y2: y, class: "gr" }));
    const t = el("text", { x: L - 5, y: y + 4, "text-anchor": "end", class: "ax" }); t.textContent = v.toFixed(nz(o.dec, 0)) + (o.unit || ""); svg.append(t);
  }
  const days = (x1 - x0) > 2 * 86400;
  [0, 0.5, 1].forEach((f) => {
    const t = el("text", { x: L + f * (W - L - R), y: H - 5, "text-anchor": f === 0 ? "start" : f === 1 ? "end" : "middle", class: "ax" });
    const d = new Date((x0 + f * (x1 - x0)) * 1000);
    t.textContent = days ? pad(d.getMonth() + 1) + "-" + pad(d.getDate()) : pad(d.getHours()) + ":" + pad(d.getMinutes()); svg.append(t);
  });
  if (o.lo && o.hi) {
    const top = pts.map((r) => X(r.ts) + "," + Ynz(r[o.hi], r[o.key])), bot = pts.slice().reverse().map((r) => X(r.ts) + "," + Ynz(r[o.lo], r[o.key]));
    svg.append(el("polygon", { points: top.concat(bot).join(" "), class: "bd" }));
  }
  if (o.limit != null && o.limit >= lo && o.limit <= hi) svg.append(el("line", { x1: L, x2: W - R, y1: Y(o.limit), y2: Y(o.limit), class: "lim" }));
  if (o.bars) {
    const bw = Math.max(2, (W - L - R) / pts.length - 2);
    pts.forEach((r) => svg.append(el("rect", { x: X(r.ts) - bw / 2, y: Y(r[o.key]), width: bw, height: Math.max(1, Y(lo) - Y(r[o.key])), rx: 2, class: "bar" })));
  } else svg.append(el("polyline", { points: pts.map((r) => X(r.ts) + "," + Y(r[o.key])).join(" "), class: "ln" }));
  const cross = el("line", { y1: T, y2: H - B, class: "cross", visibility: "hidden" }), dot = el("circle", { r: 4, class: "dot", visibility: "hidden" });
  svg.append(cross, dot);
  const tip = h("div", { class: "tip" });
  svg.addEventListener("pointermove", (ev) => {
    const rc = svg.getBoundingClientRect(), px = ((ev.clientX - rc.left) / rc.width) * W;
    let best = pts[0]; for (const r of pts) if (Math.abs(X(r.ts) - px) < Math.abs(X(best.ts) - px)) best = r;
    cross.setAttribute("x1", X(best.ts)); cross.setAttribute("x2", X(best.ts)); dot.setAttribute("cx", X(best.ts)); dot.setAttribute("cy", Y(best[o.key]));
    cross.setAttribute("visibility", "visible"); dot.setAttribute("visibility", "visible");
    tip.textContent = fmtTime(best.ts) + " · " + best[o.key].toFixed(nz(o.dec, 0)) + (o.unit || ""); tip.style.display = "block";
    tip.style.left = Math.min(rc.width - 150, Math.max(0, (X(best.ts) / W) * rc.width - 60)) + "px"; tip.style.top = "0px";
  });
  svg.addEventListener("pointerleave", () => { tip.style.display = "none"; cross.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); });
  box.append(svg, tip);
  return box;
}
function trendCard(title, rows, o) {
  return h("div", { class: "card chartcard" }, h("h4", {}, title), lineChart(rows, Object.assign({ title, key: "v" }, o)));
}
function sparkline(points, level) {
  const W = 120, H = 30, svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", "0 0 " + W + " " + H); svg.setAttribute("class", "spark s-" + level); svg.setAttribute("aria-hidden", "true"); svg.setAttribute("preserveAspectRatio", "none");
  if (!points || points.length < 2) return svg;
  const xs = points.map((p) => p[0]), ys = points.map((p) => p[1]);
  const x0 = Math.min(...xs), x1 = Math.max(...xs, x0 + 1); let lo = Math.min(...ys), hi = Math.max(...ys);
  if (hi - lo < 0.5) { hi += 0.25; lo -= 0.25; }
  const pl = document.createElementNS(NS, "polyline");
  pl.setAttribute("points", points.map((p) => (2 + ((p[0] - x0) / (x1 - x0)) * (W - 4)).toFixed(1) + "," + (2 + (1 - (p[1] - lo) / (hi - lo)) * (H - 4)).toFixed(1)).join(" "));
  svg.append(pl);
  return svg;
}
function pctClass(n, total) { const p = total ? Math.round((n / total) * 20) * 5 : 0; return "w" + p; }

// ---------------------------------------------------------------- picture viewer (gallery lightbox)
function openLightbox(list, i) {
  const s = list[i];
  const body = h("div", {}, h("img", { class: "lbimg", alt: "Picture from " + s.cabinet + " taken " + fmtTime(s.ts), src: "/api/snapshots/" + s.id + "/image" }),
    h("div", {}, h("strong", {}, s.cabinet), " · " + fmtTime(s.ts)), s.message ? h("div", { class: "small mut" }, s.level ? badge(SEV(s.level), LEVEL_WORD[SEV(s.level)]) : null, " ", s.message) : null);
  const d = openDialog({ title: "Picture " + (i + 1) + " of " + list.length, wide: true, body, actions: [
    { label: "← Newer", onClick: () => { if (i > 0) setTimeout(() => openLightbox(list, i - 1)); else return false; } },
    { label: "Older →", onClick: () => { if (i < list.length - 1) setTimeout(() => openLightbox(list, i + 1)); else return false; } },
    { label: "Download", onClick: () => { const a = h("a", { href: "/api/snapshots/" + s.id + "/image", download: s.name || "picture.jpg" }); document.body.append(a); a.click(); a.remove(); return false; } },
    { label: "Close", kind: "primary" }] });
  const btns = d.querySelectorAll(".dlg-f button"); btns[0].disabled = i === 0; btns[1].disabled = i === list.length - 1;
  d.addEventListener("keydown", (e) => { if (e.key === "ArrowLeft" && i > 0) btns[0].click(); if (e.key === "ArrowRight" && i < list.length - 1) btns[1].click(); });
}
function gallery(list, empty) {
  if (!list.length) return h("div", { class: "empty" }, empty);
  return h("div", { class: "gallery" }, list.map((s, i) => h("button", { class: "thumb", type: "button", onclick: () => openLightbox(list, i), "aria-label": "Open picture of " + s.cabinet + ", " + fmtTime(s.ts) },
    h("img", { loading: "lazy", alt: "", src: "/api/snapshots/" + s.id + "/image" }), h("span", { class: "cap" }, s.cabinet + " · " + fmtTime(s.ts)))));
}

// ---------------------------------------------------------------- "View Live Camera": one cabinet at a time, 30 s, countdown, stop early
const CAM = { cab: null, timer: null, dialog: null };
async function stopCamera(keepDialog) {
  const cab = CAM.cab;
  clearInterval(CAM.timer); CAM.timer = null; CAM.cab = null;
  if (cab) { try { await api("POST", "/api/cabinets/" + cab.id + "/camera/stop"); } catch (e) { /* the session ends by itself after 30 s anyway */ } }
  if (!keepDialog && CAM.dialog) { const d = CAM.dialog; CAM.dialog = null; d.close(); }
}
window.addEventListener("pagehide", () => {
  if (CAM.cab) fetch("/api/cabinets/" + CAM.cab.id + "/camera/stop", { method: "POST", keepalive: true, credentials: "same-origin", headers: { "X-CSRF-Token": S.csrf, "Content-Type": "application/json" }, body: "{}" });
});
async function openCamera(cab) {
  if (CAM.cab || CAM.dialog) await stopCamera();              // never two feeds at once
  const frame = h("div", { class: "camframe" }), status = h("p", { class: "small mut", role: "status", "aria-live": "polite" });
  const time = h("div", { class: "time", "aria-hidden": "true" }, "0:30"), fill = h("div", { class: "fill w100" });
  const timer = h("div", { class: "countdown", role: "timer", "aria-label": "Time left" }, time, h("div", { class: "track" }, fill));
  const stopBtn = h("button", { class: "danger", type: "button" }, icon("stop"), "Stop camera"), againBtn = h("button", { class: "primary", type: "button", hidden: true }, icon("play"), "Start again");
  const body = h("div", {}, frame, timer, status, h("div", { class: "toolbar" }, stopBtn, againBtn));
  CAM.dialog = openDialog({ title: "Live camera · " + cab.name, body, wide: true, onClose: () => { CAM.dialog = null; stopCamera(true); } });
  const showState = (text, spin) => clear(frame).append(h("div", { class: "camstate" }, spin ? h("div", { class: "spinner", "aria-hidden": "true" }) : null, text));
  let img = null, lastV = null, announced = 0, left = 30;
  const setTime = (s) => { left = s; time.textContent = "0:" + pad(Math.max(0, s)); fill.className = "fill " + pctClass(Math.max(0, s), 30);
    if (s <= 0 || s === 30 || s % 10 === 0) { if (announced !== s) { announced = s; timer.setAttribute("aria-label", s + " seconds left"); } } };
  const ended = (why) => {
    clearInterval(CAM.timer); CAM.timer = null; CAM.cab = null; setTime(0);
    showState(why); stopBtn.hidden = true; againBtn.hidden = false; status.textContent = why;
  };
  async function poll() {
    let st;
    try { st = await api("GET", "/api/cabinets/" + cab.id + "/camera"); } catch (e) { if (e.message !== "login") status.textContent = "Connection problem: " + e.message; return; }
    if (st.state === "connecting") { showState("Connecting to the cabinet… " + st.waited + " s", true); status.textContent = "Waiting for the first picture. The cabinet answers within about a minute."; setTime(30); }
    else if (st.state === "live") {
      setTime(st.seconds_left);
      status.textContent = st.picture ? "Live · new picture every 2 seconds · last " + secAgo(st.picture.age) : "Live · waiting for a picture";
      if (st.picture && st.picture.v !== lastV) {
        lastV = st.picture.v;
        if (!img) { clear(frame).append(img = h("img", { alt: "Live camera picture of " + cab.name }), h("span", { class: "livetag" }, "LIVE")); }
        img.src = "/api/cabinets/" + cab.id + "/live.jpg?v=" + st.picture.v;
      }
    } else if (st.state === "ended") ended(st.reason === "no_answer" ? "The cabinet did not answer. It may be offline." : "Camera stopped after 30 seconds.");
    else if (st.state === "off") ended("Camera stopped.");
  }
  async function start() {
    stopBtn.hidden = false; againBtn.hidden = true; img = null; lastV = null; setTime(30);
    showState("Starting…", true);
    try { await api("POST", "/api/cabinets/" + cab.id + "/camera/start"); }
    catch (e) {
      if (e.message === "login") return;
      stopBtn.hidden = true; setTime(0);
      clear(frame).append(h("div", { class: "camstate" }, e.message));
      if (e.status === 409 && can("admin")) {
        status.textContent = "";
        againBtn.hidden = false; againBtn.textContent = "Allow live camera for this cabinet and start";
        againBtn.onclick = guard(null, async () => {
          const d = await api("GET", "/api/cabinets/" + cab.id), cfg = d.config_override || {};
          cfg.live_picture = Object.assign({}, cfg.live_picture, { enabled: true });
          await api("PUT", "/api/cabinets/" + cab.id, { config: cfg }); toast("Live camera allowed for " + cab.name + ".");
          againBtn.onclick = start; againBtn.textContent = "Start again"; await start();
        });
      } else status.textContent = e.status === 403 ? "Only operators and administrators can view the camera." : e.status === 409 ? "Ask an administrator to allow the live camera for this cabinet." : "";
      return;
    }
    CAM.cab = cab; await poll();
    CAM.timer = setInterval(() => { if (CAM.cab) poll(); }, 1000);
  }
  stopBtn.addEventListener("click", guard(null, async () => { await stopCamera(true); ended("Camera stopped."); }));
  againBtn.onclick = start;
  await start();
}
function cameraButton(cab, o) {
  o = o || {};
  return h("button", { class: o.primary ? "primary" + (o.sm ? " sm" : "") : (o.sm ? "sm" : ""), type: "button", onclick: () => openCamera(cab),
    "aria-label": "View live camera of " + cab.name }, icon("camera"), o.short ? "Camera" : "View Live Camera");
}

// ---------------------------------------------------------------- events browser (used by the Events page, cabinet and site pages)
function eventsBrowser(o) {
  o = o || {};
  const st = { q: "", levels: new Set(), since: o.since || 7, sort: "time", order: "desc", site: "", offset: 0, rows: [] };
  const root = h("div"), list = h("div"), more = h("button", { type: "button", hidden: true }, "Show more");
  const counts = {}, chips = {};
  const chipBox = h("div", { class: "toolbar", role: "group", "aria-label": "Severity" });
  ["critical", "warning", "info", "ok"].forEach((lv) => {
    chips[lv] = h("button", { class: "chip", type: "button", "aria-pressed": "false", onclick: () => { st.levels.has(lv) ? st.levels.delete(lv) : st.levels.add(lv); chips[lv].setAttribute("aria-pressed", String(st.levels.has(lv))); load(false); } },
      h("span", { "aria-hidden": "true" }, ICON[SEV(lv)] + " "), LEVEL_WORD[lv], h("span", { class: "cnt" }, ""));
    chipBox.append(chips[lv]);
  });
  let deb = null;
  const search = h("input", { type: "search", placeholder: "Search messages or cabinets", "aria-label": "Search events", oninput: (e) => { clearTimeout(deb); deb = setTimeout(() => { st.q = e.target.value.trim(); load(false); }, 300); } });
  const range = h("select", { "aria-label": "Time range", onchange: (e) => { st.since = Number(e.target.value); load(false); } },
    [[1, "Last 24 hours"], [7, "Last 7 days"], [30, "Last 30 days"], [0, "All time"]].map(([v, t]) => h("option", { value: v, selected: v === st.since }, t)));
  const sort = h("select", { "aria-label": "Sort", onchange: (e) => { const [s, d] = e.target.value.split(":"); st.sort = s; st.order = d; load(false); } },
    [["time:desc", "Newest first"], ["time:asc", "Oldest first"], ["severity:desc", "Most severe first"]].map(([v, t]) => h("option", { value: v }, t)));
  const tools = h("div", { class: "toolbar" }, search, range, sort);
  if (o.sites) tools.append(h("select", { "aria-label": "Site", onchange: (e) => { st.site = e.target.value; load(false); } }, h("option", { value: "" }, "All sites"), o.sites.map((s) => h("option", { value: s.id }, s.name))));
  root.append(tools, chipBox, list, h("p", {}, more));
  more.addEventListener("click", guard(null, () => load(true)));

  function dayLabel(ts) {
    const d = new Date(ts * 1000), t = new Date(); const y = new Date(); y.setDate(t.getDate() - 1);
    if (d.toDateString() === t.toDateString()) return "Today"; if (d.toDateString() === y.toDateString()) return "Yesterday";
    return d.toLocaleDateString(undefined, { weekday: "long", year: "numeric", month: "long", day: "numeric" });
  }
  function row(e) {
    const lv = SEV(e.level);
    return h("li", {}, h("button", { class: "evrow", type: "button", onclick: () => detail(e), "aria-label": LEVEL_WORD[lv] + ", " + e.message + ", " + fmtTime(e.ts) },
      h("span", { class: "t" }, st.sort === "severity" ? fmtTime(e.ts) : fmtClock(e.ts)), h("span", {}, badge(lv, LEVEL_WORD[lv])),
      h("span", { class: "m" }, h("b", {}, e.message || e.code || "Event"), o.cabinetId ? (e.code ? h("span", {}, e.code) : null) : h("span", {}, e.cabinet + " · " + e.site)),
      e.snapshot_id ? h("span", { class: "pic" }, icon("image"), "Picture") : h("span", {})));
  }
  function detail(e) {
    const lv = SEV(e.level);
    openDialog({ title: "Event details", wide: !!e.snapshot_id, body: h("div", {},
      h("div", { class: "badges" }, badge(lv, LEVEL_WORD[lv])), h("h3", {}, e.message || "Event"),
      h("dl", { class: "kv" }, [["Time", fmtTime(e.ts) + ":" + pad(new Date(e.ts * 1000).getSeconds())], ["Cabinet", h("a", { href: "/cabinet?id=" + e.cabinet_id }, e.cabinet)],
        ["Site", h("a", { href: "/site?id=" + e.site_id }, e.site)], ["Code", e.code || "–"], ["Severity", LEVEL_WORD[lv]]].map(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
      e.snapshot_id ? h("img", { class: "lbimg", alt: "Picture taken at this event", src: "/api/snapshots/" + e.snapshot_id + "/image" }) : null),
      actions: [o.cabinetId ? null : { label: "Open cabinet", onClick: () => { location.href = "/cabinet?id=" + e.cabinet_id; } }, { label: "Close", kind: "primary" }].filter(Boolean) });
  }
  function draw() {
    clear(list);
    if (!st.rows.length) { list.append(h("div", { class: "card" }, h("div", { class: "empty" }, "No events match these filters."))); return; }
    const groups = new Map();
    st.rows.forEach((e) => { const k = st.sort === "severity" ? LEVEL_WORD[SEV(e.level)] : dayLabel(e.ts); if (!groups.has(k)) groups.set(k, []); groups.get(k).push(e); });
    groups.forEach((rows, k) => list.append(h("div", { class: "evgroup" }, h("h4", {}, k + " · " + rows.length), h("ul", { class: "evlist" }, rows.map(row)))));
  }
  async function load(append) {
    if (!append) st.offset = 0;
    const p = new URLSearchParams({ sort: st.sort, order: st.order, limit: "100", offset: String(st.offset) });
    if (o.cabinetId) p.set("cabinet_id", o.cabinetId); if (o.siteId) p.set("site_id", o.siteId); else if (st.site) p.set("site_id", st.site);
    if (st.levels.size) p.set("level", [...st.levels].join(",")); if (st.q) p.set("q", st.q);
    if (st.since) p.set("since", String(Math.floor(Date.now() / 1000 - st.since * 86400)));
    const r = await api("GET", "/api/events?" + p);
    st.rows = append ? st.rows.concat(r.events) : r.events; st.offset += r.events.length;
    Object.keys(chips).forEach((lv) => { chips[lv].querySelector(".cnt").textContent = " " + (r.counts[lv] || 0); });
    more.hidden = st.rows.length >= r.total; draw();
  }
  load(false).catch((e) => toast(e.message, "err"));
  return root;
}
