"use strict";
// Live sensor feed: one card per sensor per cabinet. Opening this page asks the cabinets (through a short lease) to push
// their sensor values every few seconds; the page polls the server and redraws. Leaving the page lets the lease run out.
const F = { site: "", q: "", problems: false };
let DATA = null, FAILS = 0;
const ORDER = ["camera", "audio", "door", "climate", "call", "pi", "expiry"];
const LEVEL_TEXT = { ok: "OK", warning: "Warning", critical: "Problem", unknown: "No fresh data" };

function card(c, blk) {
  const val = c.value == null ? "–" : String(c.value);
  return h("div", { class: "card lc h-" + c.level, role: "group", "aria-label": c.label + ": " + (c.text || val) }, h("div", { class: "lc-top" },
    h("span", { class: "lc-label" }, c.label), badge(c.level, c.level === "unknown" && c.text !== "No data" && c.text !== "No sensor" && c.text !== "Not set up" ? "Stale" : c.text)),
    h("div", { class: "lc-val" }, val, c.unit ? h("span", { class: "unit" }, " " + c.unit) : null),
    h("div", { class: "lc-det small mut" }, c.detail || " "),
    c.spark && c.spark.length > 1 ? sparkline(c.spark, c.level) : h("div", { class: "spark-gap" }),
    h("div", { class: "small mut" }, blk.source === "live" ? "updated " + secAgo(blk.age) : "from the last report " + secAgo(blk.age)));
}

function picCard(b) {
  const p = b.picture || {};
  if (!p.enabled) return null;
  const fresh = p.age != null && p.age <= 30;
  return h("div", { class: "card lc pic h-" + (fresh ? "ok" : "unknown"), role: "group", "aria-label": "Camera picture of " + b.name },
    h("div", { class: "lc-top" }, h("span", { class: "lc-label" }, "Camera picture"), badge(fresh ? "ok" : "unknown", fresh ? "Live" : "Waiting")),
    p.age != null ? h("img", { class: "livepic", alt: "Live picture from " + b.name + ", " + secAgo(p.age), src: "/api/cabinets/" + b.id + "/live.jpg?v=" + p.v }) :
      h("div", { class: "empty" }, "Waiting for the first picture…"),
    h("div", { class: "small mut" }, p.age != null ? "updated " + secAgo(p.age) : "A picture arrives within about a minute of opening this page."));
}

function block(b) {
  const worst = b.cards.reduce((m, c) => ({ critical: 3, warning: 2, ok: 1, unknown: 0 }[c.level] > m[1] ? [c.level, { critical: 3, warning: 2, ok: 1, unknown: 0 }[c.level]] : m), ["unknown", -1])[0];
  return h("section", { class: "lblock", "aria-label": b.name }, h("div", { class: "row" },
    h("h2", {}, h("a", { href: "/cabinet?id=" + b.id }, b.name), h("span", { class: "mut small" }, " " + b.site + (b.location ? " · " + b.location : ""))),
    h("div", {}, connBadge(b.connection), " ", b.source === "live" && !b.stale ? badge("ok", "Live") : badge("info", b.stale ? "Not live · values may be old" : "Not live · last report"))),
    h("div", { class: "grid lcards" }, picCard(b), ORDER.map((k) => b.cards.find((c) => c.key === k)).filter(Boolean).map((c) => card(c, b))));
}

function visible() {
  const q = F.q.toLowerCase();
  return DATA.cabinets.filter((b) => (!F.q || (b.name + " " + b.site + " " + (b.location || "")).toLowerCase().includes(q)) &&
    (!F.problems || b.cards.some((c) => c.level === "warning" || c.level === "critical") || b.connection === "offline" || b.connection === "late"));
}

function draw() {
  const box = clear($("#feed")), l = visible();
  if (!l.length) box.append(h("div", { class: "empty" }, DATA.cabinets.length ? "No cabinets match the filter." : "No cabinets yet."));
  l.forEach((b) => box.append(block(b)));
  const liveN = DATA.cabinets.filter((b) => b.source === "live" && !b.stale).length;
  $("#status").textContent = liveN + " of " + DATA.cabinets.length + " cabinets are sending live data (every " + DATA.push_interval + " s). A cabinet joins within about a minute of opening this page.";
}

async function lease() { try { await api("POST", "/api/live/lease", F.site ? { site_id: Number(F.site) } : {}); } catch (e) { if (e.message === "login") throw e; } }
async function poll() {
  if (document.hidden) return;
  try {
    DATA = await api("GET", "/api/live" + (F.site ? "?site_id=" + F.site : "")); FAILS = 0; draw();
  } catch (e) { if (e.message !== "login" && ++FAILS > 2) $("#status").textContent = "Connection to the platform lost: " + e.message; }
}

(async () => {
  await boot("live");
  const sites = (await api("GET", "/api/sites")).sites;
  clear($("#main")).append(h("h1", {}, "Live sensors"),
    h("p", { class: "sub", id: "status", role: "status" }, "Asking the cabinets to send live data…"),
    h("div", { class: "toolbar" },
      h("input", { type: "search", placeholder: "Search cabinets", "aria-label": "Search cabinets", oninput: (e) => { F.q = e.target.value; if (DATA) draw(); } }),
      h("select", { "aria-label": "Site", onchange: async (e) => { F.site = e.target.value; await lease(); await poll(); } }, h("option", { value: "" }, "All sites"), sites.map((s) => h("option", { value: s.id }, s.name))),
      h("label", { class: "inline" }, h("input", { type: "checkbox", onchange: (e) => { F.problems = e.target.checked; if (DATA) draw(); } }), " Only cabinets with a problem")),
    h("div", { id: "feed" }));
  await lease(); await poll();
  setInterval(poll, 3000);
  setInterval(() => { if (!document.hidden) lease(); }, 30000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) { lease(); poll(); } });
})().catch((e) => { if (e.message !== "login") clear($("#main")).append(h("div", { class: "msg err", role: "alert" }, e.message)); });
