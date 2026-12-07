"use strict";
// Overview: summary figures at the top, then one focused view at a time: cabinet status, site trends or user activity.
// No live sensor readings here; those are on each cabinet's own page.
let D = null, FL = null, SITES = [], HOURS = 48, SITE = "";
const PERIODS = [[24, "24 h"], [48, "2 days"], [168, "7 days"], [720, "30 days"]];
const SENSORS = [["camera", "Status light"], ["audio", "Microphone"], ["door", "Door"], ["climate", "Cabinet climate"], ["call", "Call button"], ["pi", "Pi health"]];

function kpis() {
  const c = D.counts, a = D.alerts, off = c.late + c.offline;
  return h("div", { class: "kpis" },
    kpi("Cabinets", c.total, null, SITES.length + " site" + (SITES.length === 1 ? "" : "s")),
    kpi("AED ready", c.ready, c.ready === c.total && c.total ? "ok" : null, c.total ? Math.round((c.ready / c.total) * 100) + " % of cabinets" : "–"),
    kpi("Need attention", c.problem, c.problem ? "critical" : "ok", c.problem ? "AED or sensor problem" : "Nothing to do"),
    kpi("Late or offline", off, off ? "offline" : "ok", c.pending ? c.pending + " not reporting yet" : "All reporting"),
    kpi("Open alerts", a.critical + a.warning, a.critical ? "critical" : a.warning ? "warning" : "ok", a.critical + " critical · " + a.warning + " warning"));
}

// ---- map of sites (OpenStreetMap tiles through Leaflet; a site appears once it has a map position)
let MAP = null, MARKERS = null;
const MAPHEALTH = { ok: "Normal", warning: "Warning", critical: "Critical", unknown: "Not reporting yet" };
const placedSites = () => D.sites.filter((s) => s.lat != null && s.lon != null);
const plural = (n, w) => n + " " + w + (n === 1 ? "" : "s");
function mapBlock() {
  const placed = placedSites(), missing = D.sites.length - placed.length;
  const legend = h("div", { class: "legend" }, [["ok", "Normal"], ["warning", "Warning"], ["critical", "Critical"], ["unknown", "Not reporting"]].map(([k, t]) =>
    h("span", {}, h("span", { class: "ldot " + k, "aria-hidden": "true" }), t)));
  const card = h("section", { class: "card mapcard", "aria-labelledby": "maph" }, h("div", { class: "maphead" }, h("h2", { id: "maph" }, "Map"), legend));
  const addLink = can("admin") ? h("a", { href: "/config#sites" }, "Add map positions in Configuration") : null;
  if (!placed.length) {
    card.append(h("div", { class: "mapempty" }, h("p", {}, D.sites.length ? "No site has a map position yet." : "No sites yet."),
      addLink || h("p", { class: "small" }, "An administrator can add map positions under Configuration.")));
    return card;
  }
  card.append(h("div", { class: "amap", id: "amap", role: "region", "aria-label": "Map of " + plural(placed.length, "site") + ". The same information is in the tables below." }));
  if (missing) card.append(h("div", { class: "mapnote" }, plural(missing, "site") + " not on the map yet. ", addLink));
  return card;
}
function sitePopup(s) {
  return h("div", { class: "mpop" }, h("h3", {}, s.name), s.address ? h("p", {}, s.address) : null,
    h("div", { class: "badges" }, badge(s.health, MAPHEALTH[s.health] || "Unknown")),
    h("p", {}, plural(s.cabinets, "cabinet") + " · " + s.online + " online · " + plural(s.open_alerts, "open alert")),
    h("a", { class: "btn sm primary", href: "/site?id=" + s.id }, "Open site"));
}
function drawMap() {
  const el = $("#amap");
  if (!el || typeof L === "undefined") return;
  const placed = placedSites(), first = !MAP;
  if (first) {
    MAP = L.map(el, { scrollWheelZoom: false, worldCopyJump: true });
    MAP.attributionControl.setPrefix('<a href="https://leafletjs.com">Leaflet</a>');
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, referrerPolicy: "strict-origin-when-cross-origin",
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors' }).addTo(MAP);
    MARKERS = L.layerGroup().addTo(MAP);
    if (window.ResizeObserver) new ResizeObserver(() => MAP.invalidateSize()).observe(el);
  }
  MARKERS.clearLayers();
  placed.forEach((s) => MARKERS.addLayer(L.marker([s.lat, s.lon], { title: s.name + ": " + (MAPHEALTH[s.health] || "Unknown"), riseOnHover: true,
    icon: L.divIcon({ className: "mk mk-" + s.health, iconSize: [22, 22] }) }).bindPopup(() => sitePopup(s))));
  if (first) {
    if (placed.length === 1) MAP.setView([placed[0].lat, placed[0].lon], 15);
    else MAP.fitBounds(placed.map((s) => [s.lat, s.lon]), { padding: [40, 40], maxZoom: 15 });
  }
}

// ---- view 1: cabinet status
function statusBars() {
  const cabs = FL.cabinets, n = cabs.length, by = { ok: 0, warning: 0, critical: 0, offline: 0, unknown: 0 };
  cabs.forEach((c) => { by[cabHealth(c)] = (by[cabHealth(c)] || 0) + 1; });
  return h("div", { class: "card" }, h("div", { class: "bars" }, [["ok", "Normal"], ["warning", "Warning"], ["critical", "Critical"], ["offline", "Offline"], ["unknown", "Unknown"]].map(([k, t]) =>
    h("div", { class: "row" }, h("span", {}, badge(k, t)), h("div", { class: "track", role: "img", "aria-label": t + ": " + by[k] + " of " + n },
      h("div", { class: "fill " + (k === "unknown" ? "" : k) + " " + pctClass(by[k], n) })), h("span", { class: "n" }, by[k])))));
}
function attention() {
  const rank = { critical: 0, warning: 1, offline: 2 };
  const l = FL.cabinets.filter((c) => cabHealth(c) in rank).sort((a, b) => rank[cabHealth(a)] - rank[cabHealth(b)]);
  if (!l.length) return h("div", { class: "card" }, h("div", { class: "empty" }, badge("ok", "All clear"), " Every cabinet is reporting and ready."));
  return table(["Cabinet", "Site", "State", "AED status", "Last report", ""], l.map((c) => [
    h("a", { href: "/cabinet?id=" + c.id }, c.name), c.site, badge(cabHealth(c), HEALTH[cabHealth(c)]), statusBadge(c), ago(c.last_report_at, FL.now),
    h("a", { class: "btn sm", href: "/cabinet?id=" + c.id }, "Open")]));
}
function sensorTable() {
  return table(["Sensor", "Normal", "Warning", "Critical", "Unknown"], SENSORS.map(([k, label]) => {
    const s = D.sensors[k];
    return [label, s.ok, s.warning ? badge("warning", String(s.warning)) : "0", s.critical ? badge("critical", String(s.critical)) : "0", s.unknown];
  }), { resp: false });
}
function expiry() {
  if (!D.expiry.length) return h("div", { class: "card" }, h("div", { class: "empty" }, "No pads or batteries are due in the next 60 days."));
  return table(["Cabinet", "Site", "Item", "Due"], D.expiry.map((e) => [h("a", { href: "/cabinet?id=" + e.cabinet_id }, e.cabinet), e.site, e.item,
    badge(e.days <= 0 ? "critical" : e.days <= 30 ? "warning" : "info", e.days <= 0 ? "Expired" : "In " + e.days + " days")]));
}
function viewStatus(p) {
  p.append(h("div", { class: "grid two" }, block("Cabinets by state", statusBars()), block("Sensors", h("div", { class: "card flush" }, sensorTable()), { sub: "Offline cabinets count as unknown." })),
    block("Cabinets that need attention", attention(), { side: h("a", { href: "/fleet" }, "All cabinets →") }),
    block("Pads and batteries due within 60 days", expiry()));
}

// ---- view 2: site trends
async function viewTrends(p) {
  const pick = h("select", { "aria-label": "Site", onchange: (e) => { SITE = e.target.value; show(); } }, h("option", { value: "" }, "All sites"),
    SITES.map((s) => h("option", { value: s.id, selected: String(s.id) === SITE }, s.name)));
  const tools = h("div", { class: "toolbar" }, pick, seg(PERIODS, HOURS, (v) => { HOURS = v; show(); }, "Period"));
  const t = SITE ? (await api("GET", "/api/sites/" + SITE + "?hours=" + HOURS)).trends : (await api("GET", "/api/dashboard?hours=" + HOURS)).trends;
  p.append(tools, h("div", { class: "grid two" },
    trendCard("AED ready (% of the time)", t.ready, { unit: "%", dec: 0, min: 0, max: 100 }),
    trendCard("Cabinet temperature (°C, average and range)", t.temp, { lo: "lo", hi: "hi", unit: "°", dec: 1, limit: 50 }),
    trendCard("Cabinet humidity (%)", t.hum, { unit: "%", dec: 0, min: 0, max: 100, limit: 95 }),
    trendCard("Beeps heard per hour", t.beeps, { dec: 0, min: 0, bars: true })),
    block("Sites", D.sites.length ? table(["Site", "State", "Cabinets", "Online", "AED ready", "Open alerts", "Warmest"], D.sites.map((s) => [
      h("a", { href: "/site?id=" + s.id }, s.name), s.cabinets ? badge(s.health, HEALTH[s.health]) : "–", s.cabinets, s.online, s.ready + " of " + s.cabinets,
      s.open_alerts || "0", s.temp_max == null ? "–" : num(s.temp_max) + " °C"])) : h("div", { class: "card" }, h("div", { class: "empty" }, "No sites yet. Add them under Configuration."))));
}

// ---- view 3: user activity
const ACTION = { "login": "Signed in", "password.change": "Changed password", "alert.acknowledge": "Acknowledged an alert", "alert.resolve": "Resolved an alert",
  "alert.false_alarm": "Marked a false alarm", "camera.view": "Viewed a live camera", "cabinet.update": "Changed a cabinet", "cabinet.create": "Added a cabinet",
  "cabinet.delete": "Deleted a cabinet", "site.create": "Added a site", "site.update": "Changed a site", "site.delete": "Deleted a site", "site.image": "Uploaded a site picture",
  "site.image_delete": "Removed a site picture", "user.create": "Added a user", "user.update": "Changed a user", "alert_rules.update": "Changed alert rules",
  "org.settings": "Changed organisation settings", "device.enrollment_token": "Created an enrolment code", "device.revoke": "Revoked a device", "group.create": "Added a group",
  "group.update": "Changed a group", "group.delete": "Deleted a group", "maintenance.add": "Logged maintenance", "snapshot.delete": "Deleted a picture",
  "call_contacts.update": "Changed call contacts", "platform.backup": "Made a database backup" };
const actionText = (a) => ACTION[a] || (a.startsWith("command.") ? "Sent command: " + a.slice(8).replace(/_/g, " ") : a);
async function viewActivity(p) {
  if (can("admin")) {
    const box = h("div"), more = h("button", { type: "button" }, "Show older");
    let rows = [], who = "";
    const actor = h("select", { "aria-label": "Person", onchange: (e) => { who = e.target.value; draw(); } }, h("option", { value: "" }, "Everyone"));
    const draw = () => {
      const l = rows.filter((r) => !who || r.actor === who);
      clear(box).append(l.length ? table(["Time", "Person", "Action", "Item", "Address"], l.map((r) => [fmtTime(r.ts), r.actor || "system", actionText(r.action),
        r.target_type ? r.target_type + (r.target_id ? " #" + r.target_id : "") : "–", r.ip || "–"])) : h("div", { class: "card" }, h("div", { class: "empty" }, "No activity recorded.")));
    };
    const load = async () => {
      const r = await api("GET", "/api/audit?limit=100" + (rows.length ? "&before=" + rows[rows.length - 1].id : ""));
      rows = rows.concat(r.entries); more.hidden = r.entries.length < 100;
      const people = [...new Set(rows.map((x) => x.actor).filter(Boolean))].sort();
      clear(actor).append(h("option", { value: "" }, "Everyone"), people.map((x) => h("option", { value: x, selected: x === who }, x)));
      draw();
    };
    more.addEventListener("click", guard(null, load));
    await load();
    p.append(block("What people did", h("div", {}, h("div", { class: "toolbar" }, actor), box, h("p", {}, more)), { sub: "Sign-ins, changes, commands and camera views, newest first." }));
  } else {
    const r = await api("GET", "/api/alerts?state=resolved");
    const l = r.alerts.filter((a) => a.ack_by || a.resolved_by_email).slice(0, 100);
    p.append(block("Alert handling", l.length ? table(["Opened", "Alert", "Cabinet", "Handled by", "Outcome"], l.map((a) => [fmtTime(a.opened_at), a.title,
      h("a", { href: "/cabinet?id=" + a.cabinet_id }, a.cabinet), a.resolved_by_email || a.ack_by || "–", a.resolved_how === "auto" ? "Cleared by itself" : "Resolved " + fmtTime(a.resolved_at)]))
      : h("div", { class: "card" }, h("div", { class: "empty" }, "Nobody has handled an alert yet.")), { sub: "Who acknowledged and resolved alerts." }));
  }
}

let TABS = null;
async function show() {
  const p = clear($("#panel"));
  const k = TABS.current();
  try {
    if (k === "status") viewStatus(p); else if (k === "trends") await viewTrends(p); else await viewActivity(p);
  } catch (e) { if (e.message !== "login") p.append(h("div", { class: "msg err", role: "alert" }, e.message)); }
}
async function load() {
  [D, FL, SITES] = await Promise.all([api("GET", "/api/dashboard?hours=" + HOURS), api("GET", "/api/fleet"), api("GET", "/api/sites").then((r) => r.sites)]);
}
(async () => {
  await boot("dashboard");
  await load();
  TABS = tabbar([["status", "Cabinet status"], ["trends", "Site trends"], ["activity", "User activity"]], show, { label: "Overview views" });
  clear($("#main")).append(pageHead("Overview", { sub: "Updated " + fmtTime(D.now) }), h("div", { id: "kpis" }, kpis()), mapBlock(), h("div", { class: "gap" }), TABS.el, tabpanel("x"));
  $("#panel").setAttribute("aria-labelledby", "tab-" + TABS.current());
  drawMap();
  await show();
  setInterval(async () => {
    if (document.hidden) return;
    try {
      await load(); clear($("#kpis")).append(kpis()); drawMap(); $(".pagehead .sub").textContent = "Updated " + fmtTime(D.now);
      if (TABS.current() === "status") await show();
    } catch (e) { /* try again next minute */ }
  }, 60000);
})().catch((e) => { if (e.message !== "login" && e.message !== "role") clear($("#main")).append(h("div", { class: "msg err", role: "alert" }, e.message)); });
