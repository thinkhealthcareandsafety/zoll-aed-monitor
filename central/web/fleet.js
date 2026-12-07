"use strict";
// Fleet overview: every cabinet of the organisation on one page.
let DATA = null;
const FILTER = { site: "", health: "", q: "" };

const tile = (n, label) => h("div", { class: "card tile" }, h("div", { class: "n" }, n), h("div", { class: "l" }, label));

function cabCard(c) {
  const rows = [["Last report", c.last_report_at ? ago(c.last_report_at, DATA.now) + " (" + fmtTime(c.last_report_at) + ")" : "never"]];
  if (c.temp != null) rows.push(["Cabinet air", num(c.temp) + " °C · " + num(c.humidity, 0) + " % humidity"]);
  if (c.door) rows.push(["Door", c.door]);
  if (c.pads_days != null) rows.push(["Pads", c.pads_days >= 0 ? c.pads_days + " days left" : "expired"]);
  if (c.battery_days != null) rows.push(["Battery", c.battery_days >= 0 ? c.battery_days + " days left" : "expired"]);
  const lvl = c.status_level === "ok" ? "ok" : c.status_level || "unknown";
  return h("a", { class: "card cab h-" + c.health, href: "/cabinet?id=" + c.id },
    h("div", { class: "row" }, h("span", { class: "name" }, c.name), connBadge(c.connection)),
    h("div", { class: "where" }, c.site + (c.location ? " · " + c.location : "")),
    h("div", {}, c.status ? badge(lvl, STATUS_TEXT[c.status] || c.status) : null, " ",
      c.open_alerts ? badge("critical", c.open_alerts + " open alert" + (c.open_alerts > 1 ? "s" : "")) : null,
      c.maintenance ? badge("info", "Maintenance") : null),
    h("dl", { class: "kv" }, rows.map(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])));
}

function visible() {
  const q = FILTER.q.toLowerCase();
  return DATA.cabinets.filter((x) => (!FILTER.site || String(x.site_id) === FILTER.site) && (!FILTER.health || x.health === FILTER.health) &&
    (!q || (x.name + " " + x.site + " " + x.location).toLowerCase().includes(q)));
}

function renderList() {
  const box = clear($("#list")), l = visible();
  if (!l.length) box.append(h("div", { class: "empty" }, DATA.cabinets.length ? "No cabinets match the filter." : "No cabinets yet. Add sites and cabinets under Configuration."));
  l.forEach((x) => box.append(cabCard(x)));
}

function render() {
  const c = DATA.counts, sites = [...new Map(DATA.cabinets.map((x) => [x.site_id, x.site])).entries()];
  const focus = document.activeElement && document.activeElement.id;
  clear($("#main")).append(h("h1", {}, "Fleet overview"),
    h("p", { class: "sub" }, DATA.cabinets.length + " cabinets · updated " + fmtTime(DATA.now)),
    h("div", { class: "grid tiles" }, tile(c.online, "Online"), tile(c.late + c.offline, "Late or offline"), tile(c.problem, "Need attention"), tile(c.pending, "Not yet reporting")),
    h("h2", {}, "Cabinets"),
    h("div", { class: "toolbar" },
      h("input", { id: "q", type: "search", placeholder: "Search cabinets", "aria-label": "Search cabinets", value: FILTER.q, oninput: (e) => { FILTER.q = e.target.value; renderList(); } }),
      h("select", { "aria-label": "Site", onchange: (e) => { FILTER.site = e.target.value; renderList(); } }, h("option", { value: "" }, "All sites"),
        sites.map(([id, name]) => h("option", { value: id, selected: String(id) === FILTER.site }, name))),
      h("select", { "aria-label": "Health", onchange: (e) => { FILTER.health = e.target.value; renderList(); } },
        [["", "Any health"], ["critical", "Critical"], ["warning", "Warning"], ["ok", "OK"], ["unknown", "Unknown"]].map(([v, t]) => h("option", { value: v, selected: v === FILTER.health }, t)))),
    h("div", { id: "list", class: "grid cabs" }));
  renderList();
  if (focus === "q") { const q = $("#q"); q.focus(); q.setSelectionRange(q.value.length, q.value.length); }
}

async function load() { DATA = await api("GET", "/api/fleet"); render(); }
(async () => { await boot("fleet"); await load(); setInterval(() => { if (!document.hidden) load().catch(() => {}); }, 60000); })();
