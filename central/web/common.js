// Shared helpers. No inline scripts or styles anywhere (strict CSP); all text goes in through textContent.
"use strict";
const S = { csrf: "", me: null };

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

async function api(method, path, body) {
  const opt = { method, headers: {}, credentials: "same-origin" };
  if (method !== "GET") { opt.headers["X-CSRF-Token"] = S.csrf; opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body || {}); }
  const r = await fetch(path, opt);
  let data = {};
  try { data = await r.json(); } catch (e) { /* not json */ }
  if (r.status === 401 && !path.startsWith("/api/login")) { location.href = "/login"; throw new Error("login"); }
  if (!r.ok) throw new Error(data.error || ("Error " + r.status));
  return data;
}

const pad = (n) => String(n).padStart(2, "0");
function fmtTime(ts) {
  if (!ts) return "never";
  const d = new Date(ts * 1000);
  return d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate()) + " " + pad(d.getHours()) + ":" + pad(d.getMinutes());
}
function ago(ts, now) {
  if (!ts) return "never";
  const s = Math.max(0, (now || Date.now() / 1000) - ts);
  if (s < 90) return "just now";
  if (s < 5400) return Math.round(s / 60) + " min ago";
  if (s < 172800) return Math.round(s / 3600) + " h ago";
  return Math.round(s / 86400) + " days ago";
}
const nz = (a, b) => (a == null ? b : a);
const num = (v, d) => (v == null ? "–" : Number(v).toFixed(d == null ? 1 : d));

const ICON = { ok: "✓", warning: "▲", critical: "✕", unknown: "?", info: "i" };
function badge(level, text) {
  return h("span", { class: "badge b-" + level }, h("span", { "aria-hidden": "true" }, ICON[level] || "?"), text);
}
const CONN = { online: ["ok", "Online"], late: ["warning", "Report late"], offline: ["critical", "Offline"], pending: ["unknown", "Waiting for first report"] };
const connBadge = (c) => badge(CONN[c][0], CONN[c][1]);
const STATUS_TEXT = { READY: "Ready", ATTENTION: "AED needs attention", SERVICE: "Service required", IN_USE: "AED switched on", DARK: "No status flash",
  IRREGULAR: "Irregular flashing", UNCLEAR: "Flash colour unclear", OVEREXPOSED: "Picture too bright", BEEPING: "AED beeping",
  CAMERA_ERROR: "Camera error", NO_ROI: "Light not located", STARTING: "Starting", FINDING: "Locating light" };
const SEV = (s) => (s === "critical" ? "critical" : s === "warning" ? "warning" : "info");

function flash(box, text, kind) {
  clear(box).append(h("div", { class: "msg " + (kind || "ok"), role: kind === "err" ? "alert" : "status" }, text));
  if (kind !== "err") setTimeout(() => clear(box), 6000);
}
function guard(box, fn) {           // run a button action and show errors in the page
  return async (ev) => {
    const b = ev && ev.currentTarget; if (b) b.disabled = true;
    try { await fn(ev); } catch (e) { if (e.message !== "login") flash(box, e.message, "err"); } finally { if (b) b.disabled = false; }
  };
}

async function boot(page, needRole) {
  const me = await api("GET", "/api/me");
  S.me = me; S.csrf = me.csrf;
  const rank = { viewer: 1, operator: 2, admin: 3 };
  if (needRole && rank[me.role] < rank[needRole]) { location.href = "/"; throw new Error("role"); }
  const links = [["/", "Dashboard", "dashboard"], ["/fleet", "Cabinets", "fleet"], ["/live", "Live sensors", "live"], ["/alerts", "Alerts", "alerts"], ["/config", "Configuration", "config"]];
  if (me.role === "admin") links.push(["/admin", "Administration", "admin"]);
  const nav = h("nav", { "aria-label": "Main" }, links.map(([href, label, key]) =>
    h("a", { href, "aria-current": key === page ? "page" : false }, label, key === "alerts" && me.open_alerts ? h("span", { class: "count", "aria-label": me.open_alerts + " open" }, me.open_alerts) : null)));
  const out = h("button", { onclick: async () => { await api("POST", "/api/logout"); location.href = "/login"; } }, "Log out");
  document.body.prepend(h("header", { class: "top" }, h("span", { class: "brand" }, "AED Central"), nav,
    h("span", { class: "who" }, me.org + " · " + me.email + " (" + me.role + ")", out)));
  return me;
}
const can = (role) => ({ viewer: 1, operator: 2, admin: 3 }[S.me.role] >= { viewer: 1, operator: 2, admin: 3 }[role]);

// ---- small SVG line chart: one measure per chart, optional min/max band, optional limit line, hover read-out ----
function lineChart(rows, o) {
  const W = 560, H = 170, L = 40, R = 8, T = 8, B = 22, NS = "http://www.w3.org/2000/svg";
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
    const ts = x0 + f * (x1 - x0); const d = new Date(ts * 1000);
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
  const cross = el("line", { y1: T, y2: H - B, class: "cross" }), dot = el("circle", { r: 4, class: "dot" });
  cross.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); svg.append(cross, dot);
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

// ---- small helpers shared by the dashboard, site and live pages ----
function tile(n, label, level) {
  return h("div", { class: "card tile" + (level ? " t-" + level : "") }, h("div", { class: "n" }, n), h("div", { class: "l" }, label));
}
function secAgo(s) {
  if (s == null) return "never";
  if (s < 5) return "just now";
  if (s < 90) return Math.round(s) + " s ago";
  if (s < 5400) return Math.round(s / 60) + " min ago";
  return Math.round(s / 3600) + " h ago";
}
// one measure per chart (small multiples); rows: [{ts, v, lo?, hi?}]
function trendCard(title, rows, o) {
  return h("div", { class: "card" }, h("h3", {}, title), lineChart(rows, Object.assign({ title, key: "v" }, o)));
}
function periodTabs(list, current, onpick) {
  return h("div", { class: "tabs", role: "group", "aria-label": "Period" }, list.map(([hr, t]) =>
    h("button", { "aria-pressed": String(hr === current), onclick: () => onpick(hr) }, t)));
}
// tiny line chart for the live cards; points: [[seconds before now, value], ...]
function sparkline(points, level) {
  const NS = "http://www.w3.org/2000/svg", W = 120, H = 28;
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", "0 0 " + W + " " + H); svg.setAttribute("class", "spark s-" + level); svg.setAttribute("aria-hidden", "true");
  if (!points || points.length < 2) return svg;
  const xs = points.map((p) => p[0]), ys = points.map((p) => p[1]);
  const x0 = Math.min(...xs), x1 = Math.max(...xs, x0 + 1); let lo = Math.min(...ys), hi = Math.max(...ys);
  if (hi - lo < 0.5) { hi += 0.25; lo -= 0.25; }
  const pl = document.createElementNS(NS, "polyline");
  pl.setAttribute("points", points.map((p) => (2 + ((p[0] - x0) / (x1 - x0)) * (W - 4)).toFixed(1) + "," + (2 + (1 - (p[1] - lo) / (hi - lo)) * (H - 4)).toFixed(1)).join(" "));
  svg.append(pl);
  return svg;
}
