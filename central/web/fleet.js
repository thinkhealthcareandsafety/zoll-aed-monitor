"use strict";
// Cabinets: every cabinet of the organisation in one table, with filters and a live-camera button per cabinet.
let DATA = null;
const FILTER = { site: "", health: "", q: "" };

function visible() {
  const q = FILTER.q.toLowerCase();
  return DATA.cabinets.filter((x) => (!FILTER.site || String(x.site_id) === FILTER.site) && (!FILTER.health || cabHealth(x) === FILTER.health) &&
    (!q || (x.name + " " + x.site + " " + (x.location || "")).toLowerCase().includes(q)));
}

function renderList() {
  const box = clear($("#list")), l = visible();
  if (!l.length) { box.append(h("div", { class: "card" }, h("div", { class: "empty" }, DATA.cabinets.length ? "No cabinets match these filters." : "No cabinets yet. Add sites and cabinets under Configuration."))); return; }
  box.append(table(["Cabinet", "State", "AED status", "Last report", "Alerts", ""], l.map((c) => [
    h("div", { class: "namecell" }, h("a", { class: "strong", href: "/cabinet?id=" + c.id }, c.name), h("div", { class: "small mut" }, c.site + (c.location ? " · " + c.location : ""))),
    badge(cabHealth(c), HEALTH[cabHealth(c)]), statusBadge(c),
    h("div", {}, connBadge(c.connection), h("div", { class: "small mut", title: fmtTime(c.last_report_at) }, ago(c.last_report_at, DATA.now))),
    c.open_alerts ? badge("critical", String(c.open_alerts)) : h("span", { class: "mut" }, "0"),
    h("div", { class: "rowact" }, can("operator") ? cameraButton(c, { sm: true, short: true }) : null, h("a", { class: "btn sm", href: "/cabinet?id=" + c.id }, "Details"))])));
}

function render() {
  const c = DATA.counts, sites = [...new Map(DATA.cabinets.map((x) => [x.site_id, x.site])).entries()];
  clear($("#main")).append(pageHead("Cabinets", { sub: DATA.cabinets.length + " cabinets · updated " + fmtTime(DATA.now) }),
    h("div", { class: "kpis" }, kpi("Online", c.online, "ok"), kpi("Late or offline", c.late + c.offline, c.late + c.offline ? "offline" : "ok"),
      kpi("Need attention", c.problem, c.problem ? "critical" : "ok"), kpi("Not reporting yet", c.pending)),
    h("div", { class: "toolbar" },
      h("input", { id: "q", type: "search", placeholder: "Search cabinets", "aria-label": "Search cabinets", value: FILTER.q, oninput: (e) => { FILTER.q = e.target.value; renderList(); } }),
      h("select", { "aria-label": "Site", onchange: (e) => { FILTER.site = e.target.value; renderList(); } }, h("option", { value: "" }, "All sites"),
        sites.map(([id, name]) => h("option", { value: id, selected: String(id) === FILTER.site }, name))),
      h("select", { "aria-label": "State", onchange: (e) => { FILTER.health = e.target.value; renderList(); } },
        [["", "Any state"], ["critical", "Critical"], ["warning", "Warning"], ["ok", "Normal"], ["offline", "Offline"], ["unknown", "Unknown"]].map(([v, t]) => h("option", { value: v, selected: v === FILTER.health }, t)))),
    h("div", { id: "list" }));
  renderList();
}

async function refresh() {          // keep the filters and focus; only redraw the figures and rows
  DATA = await api("GET", "/api/fleet");
  const c = DATA.counts, k = document.querySelectorAll(".kpi .n");
  [c.online, c.late + c.offline, c.problem, c.pending].forEach((v, i) => { if (k[i]) k[i].textContent = v; });
  $(".pagehead .sub").textContent = DATA.cabinets.length + " cabinets · updated " + fmtTime(DATA.now);
  renderList();
}
(async () => {
  await boot("fleet");
  DATA = await api("GET", "/api/fleet"); render();
  setInterval(() => { if (!document.hidden && !CAM.dialog) refresh().catch(() => {}); }, 60000);
})().catch((e) => { if (e.message !== "login") clear($("#main")).append(h("div", { class: "msg err", role: "alert" }, e.message)); });
