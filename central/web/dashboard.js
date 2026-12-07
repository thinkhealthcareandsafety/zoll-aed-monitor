"use strict";
// Dashboard: the whole fleet at a glance. Counts, open alerts, trends across all sites, per-site roll-up,
// sensor health, expiry due soon, recent events. The cabinet cards moved to /fleet.
let D = null, HOURS = 48;
const PERIODS = [[24, "24 hours"], [48, "2 days"], [168, "7 days"], [720, "30 days"]];
const SENSORS = [["camera", "Status light (camera)"], ["audio", "Microphone and beeps"], ["door", "Door"],
  ["climate", "Cabinet climate"], ["call", "Call button"], ["pi", "Pi health"]];

function countRow(c) {
  return h("div", { class: "counts" }, [["ok", "OK"], ["warning", "Warning"], ["critical", "Critical"], ["unknown", "Unknown"]].map(([k, t]) =>
    c[k] ? badge(k, c[k] + " " + t) : null));
}

function sensorCard([key, label]) {
  const c = D.sensors[key], total = c.ok + c.warning + c.critical + c.unknown;
  const worst = c.critical ? "critical" : c.warning ? "warning" : c.ok ? "ok" : "unknown";
  return h("div", { class: "card sens h-" + worst }, h("h3", {}, label),
    total ? countRow(c) : h("span", { class: "mut" }, "No cabinets"),
    key === "call" && c.unknown === total && total ? h("div", { class: "small mut" }, "The call button is reported only in the live view.") : null);
}

function siteTable() {
  if (!D.sites.length) return h("div", { class: "empty" }, "No sites yet. Add them under Configuration.");
  return h("table", {}, h("thead", {}, h("tr", {}, ["Site", "Health", "Cabinets", "Online", "Late / offline", "AED ready", "Open alerts", "Warmest cabinet"].map((t) => h("th", {}, t)))),
    h("tbody", {}, D.sites.map((s) => h("tr", {}, h("td", {}, h("a", { href: "/site?id=" + s.id }, s.name)),
      h("td", {}, s.cabinets ? badge(s.health, { ok: "OK", warning: "Warning", critical: "Critical", unknown: "Unknown" }[s.health]) : "–"),
      h("td", {}, s.cabinets), h("td", {}, s.online), h("td", {}, s.late + s.offline), h("td", {}, s.ready + " of " + s.cabinets),
      h("td", {}, s.open_alerts || "0"), h("td", {}, s.temp_max == null ? "–" : num(s.temp_max) + " °C")))));
}

function render() {
  const c = D.counts, a = D.alerts, t = D.trends;
  clear($("#main")).append(
    h("h1", {}, "Dashboard"),
    h("p", { class: "sub" }, c.total + " cabinets at " + D.sites.length + " sites · updated " + fmtTime(D.now) + " · ",
      h("a", { href: "/fleet" }, "All cabinets"), " · ", h("a", { href: "/live" }, "Live sensor feed")),
    h("div", { class: "grid tiles" }, tile(c.online, "Online", "ok"), tile(c.late + c.offline, "Late or offline", c.late + c.offline ? "warning" : ""),
      tile(c.ready, "AED ready", "ok"), tile(c.problem, "Need attention", c.problem ? "critical" : ""),
      tile(a.critical + a.warning, "Open alerts (" + a.critical + " critical, " + a.warning + " warning)", a.critical ? "critical" : a.warning ? "warning" : ""),
      tile(c.pending, "Not yet reporting")),
    h("h2", {}, "Trends across all cabinets"),
    periodTabs(PERIODS, HOURS, async (hr) => { HOURS = hr; await load(); }),
    h("div", { class: "grid two" },
      trendCard("AED ready (% of the time, average of all cabinets)", t.ready, { unit: "%", dec: 0, min: 0, max: 100 }),
      trendCard("Cabinet temperature (°C, average with lowest–highest)", t.temp, { lo: "lo", hi: "hi", unit: "°", dec: 1, limit: 50 }),
      trendCard("Cabinet humidity (%, average)", t.hum, { unit: "%", dec: 0, min: 0, max: 100, limit: 95 }),
      trendCard("Beeps heard per hour (all cabinets)", t.beeps, { dec: 0, min: 0, bars: true }),
      trendCard("Cabinets reporting per hour", t.reporting, { dec: 0, min: 0, bars: true })),
    h("h2", {}, "Sites"), h("div", { class: "card" }, siteTable()),
    h("h2", {}, "Sensor health"), h("p", { class: "sub" }, "How many cabinets have each kind of sensor in each state. Offline cabinets count as unknown."),
    h("div", { class: "grid tiles wide" }, SENSORS.map(sensorCard)),
    h("h2", {}, "Pads and batteries due soon (60 days)"),
    h("div", { class: "card" }, D.expiry.length ? h("table", {}, h("thead", {}, h("tr", {}, ["Cabinet", "Site", "Item", "When"].map((x) => h("th", {}, x)))),
      h("tbody", {}, D.expiry.map((e) => h("tr", {}, h("td", {}, h("a", { href: "/cabinet?id=" + e.cabinet_id }, e.cabinet)), h("td", {}, h("a", { href: "/site?id=" + e.site_id }, e.site)),
        h("td", {}, e.item), h("td", {}, badge(e.days <= 0 ? "critical" : e.days <= 30 ? "warning" : "info", e.days <= 0 ? "expired" : "in " + e.days + " days")))))) :
      h("div", { class: "empty" }, "Nothing is due in the next 60 days.")),
    h("h2", {}, "Recent events"),
    h("div", { class: "card" }, D.events.length ? h("table", {}, h("tbody", {}, D.events.map((e) => h("tr", {}, h("td", {}, fmtTime(e.ts)),
      h("td", {}, badge(e.level === "ok" ? "ok" : SEV(e.level), e.level)), h("td", {}, h("a", { href: "/cabinet?id=" + e.cabinet_id }, e.cabinet), " · ", e.site), h("td", {}, e.message))))) :
      h("div", { class: "empty" }, "No events yet")));
}

async function load() { D = await api("GET", "/api/dashboard?hours=" + HOURS); render(); }
(async () => { await boot("dashboard"); await load(); setInterval(() => { if (!document.hidden) load().catch(() => {}); }, 60000); })();
