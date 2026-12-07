"use strict";
// One site: summary on top, then tabs for overview (details, contacts, photo, floor plan), cabinets, trends, pictures and events.
const ID = new URLSearchParams(location.search).get("id");
let D = null, HOURS = 48, TABS = null;
const PERIODS = [[24, "24 h"], [48, "2 days"], [168, "7 days"], [720, "30 days"]];

function imageBox(kind, label) {
  const have = D.images[kind];
  const body = h("div", { class: "card" });
  if (have) body.append(h("img", { class: "siteimg", alt: label + " of " + D.site.name, src: "/api/sites/" + ID + "/image/" + kind + "?v=" + Math.round(have) }));
  else body.append(h("div", { class: "empty" }, "No " + label.toLowerCase() + " yet."));
  if (can("admin")) {
    const inp = h("input", { type: "file", accept: "image/jpeg,image/png", class: "visually-hidden", id: "f_" + kind });
    inp.addEventListener("change", guard(null, async () => {
      const f = inp.files[0]; if (!f) return;
      const r = await fetch("/api/sites/" + ID + "/image/" + kind, { method: "PUT", credentials: "same-origin", headers: { "X-CSRF-Token": S.csrf, "Content-Type": f.type }, body: f });
      const j = await r.json().catch(() => ({})); if (!r.ok) throw new Error(j.error || "Upload failed");
      toast(label + " uploaded."); await load();
    }));
    body.append(h("div", { class: "toolbar" }, inp, h("label", { class: "btn sm", for: "f_" + kind }, have ? "Replace" : "Upload"),
      have ? h("button", { class: "sm ghost", type: "button", onclick: guard(null, async () => {
        if (await confirmDlg("Remove the " + label.toLowerCase() + "?", { ok: "Remove", danger: true })) { await api("DELETE", "/api/sites/" + ID + "/image/" + kind); toast("Removed."); await load(); } }) }, "Remove") : null));
  }
  return block(label, body);
}

function contacts() {
  const save = async (list) => { await api("PUT", "/api/sites/" + ID, { contacts: list }); toast("Contacts saved."); await load(); };
  const addBtn = can("admin") ? h("button", { class: "sm", type: "button", onclick: () => {
    const f = {};
    const field = (k, label, type) => h("div", { class: "field" }, h("label", { for: "c_" + k }, label), f[k] = h("input", { id: "c_" + k, type: type || "text" }));
    openDialog({ title: "Add contact", body: h("div", { class: "form" }, field("name", "Name"), field("role", "Role"), field("phone", "Phone", "tel"), field("email", "E-mail", "email")),
      actions: [{ label: "Cancel" }, { label: "Add contact", kind: "primary", onClick: async () => {
        if (!f.name.value.trim()) { f.name.focus(); return false; }
        await save(D.contacts.concat([{ name: f.name.value, role: f.role.value, phone: f.phone.value, email: f.email.value }])); } }] });
  } }, icon("plus"), "Add contact") : null;
  return block("Contacts", D.contacts.length ? table(["Name", "Role", "Phone", "E-mail", ""], D.contacts.map((c, i) => [c.name, c.role || "–",
    c.phone ? h("a", { href: "tel:" + c.phone.replace(/[^0-9+]/g, "") }, c.phone) : "–", c.email ? h("a", { href: "mailto:" + c.email }, c.email) : "–",
    can("admin") ? h("button", { class: "sm ghost", type: "button", onclick: guard(null, async () => { if (await confirmDlg("Remove " + c.name + " from the contacts?", { ok: "Remove", danger: true })) await save(D.contacts.filter((_, j) => j !== i)); }) }, "Remove") : ""]))
    : h("div", { class: "card" }, h("div", { class: "empty" }, "No contacts yet.")), { side: addBtn });
}

function viewOverview(p) {
  const s = D.site, placed = s.lat != null && s.lon != null;
  p.append(D.alerts.length ? block("Open alerts", table(["Severity", "Cabinet", "Alert", "Opened"], D.alerts.map((a) => [badge(SEV(a.severity), LEVEL_WORD[SEV(a.severity)]),
    h("a", { href: "/cabinet?id=" + a.cabinet_id }, a.cabinet), h("div", {}, h("strong", {}, a.title), h("div", { class: "small mut" }, a.detail)), fmtTime(a.opened_at)])), { side: h("a", { href: "/alerts" }, "All alerts →") }) : "",
    h("div", { class: "grid two" },
      block("Details", h("div", { class: "card" + (placed ? " flush" : "") }, placed ? h("div", { class: "sitemap", id: "sitemap", role: "img", "aria-label": "Map showing where " + s.name + " is" }) : null,
        h("dl", { class: "kv" + (placed ? " padded" : "") }, [["Address", s.address || "–"], ["Time zone", s.timezone],
          ["Map position", placed ? h("a", { href: "https://www.openstreetmap.org/?mlat=" + s.lat + "&mlon=" + s.lon + "#map=17/" + s.lat + "/" + s.lon, target: "_blank", rel: "noopener" }, s.lat + ", " + s.lon) : (can("admin") ? h("a", { href: "/config#sites" }, "Add one in Configuration") : "–")],
          ["Notes", s.notes || "–"]].map(([k, v]) => [h("dt", {}, k), h("dd", { class: k === "Notes" ? "pre" : "" }, v)])))),
      contacts()),
    h("div", { class: "grid two" }, imageBox("photo", "Site photo"), imageBox("floorplan", "Floor plan")));
  const el = $("#sitemap");
  if (el && typeof L !== "undefined") {
    const m = L.map(el, { scrollWheelZoom: false, zoomControl: true }).setView([s.lat, s.lon], 16);
    m.attributionControl.setPrefix('<a href="https://leafletjs.com">Leaflet</a>');
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, referrerPolicy: "strict-origin-when-cross-origin",
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors' }).addTo(m);
    const worst = D.cabinets.reduce((w, c) => { const r = { critical: 3, warning: 2, ok: 1 }; const hc = cabHealth(c); return (r[hc] || 0) > (r[w] || 0) ? hc : w; }, "unknown");
    L.marker([s.lat, s.lon], { title: s.name, keyboard: false, icon: L.divIcon({ className: "mk mk-" + (worst === "offline" ? "critical" : worst), iconSize: [22, 22] }) }).addTo(m);
  }
}
function viewCabinets(p) {
  p.append(D.cabinets.length ? table(["Cabinet", "State", "AED status", "Connection", "Pads", "Battery", ""], D.cabinets.map((c) => [
    h("div", {}, h("a", { class: "strong", href: "/cabinet?id=" + c.id }, c.name), c.location ? h("div", { class: "small mut" }, c.location) : null),
    badge(cabHealth(c), HEALTH[cabHealth(c)]), statusBadge(c), connBadge(c.connection),
    c.pads_days == null ? "–" : c.pads_days >= 0 ? c.pads_days + " days" : badge("critical", "Expired"), c.battery_days == null ? "–" : c.battery_days >= 0 ? c.battery_days + " days" : badge("critical", "Expired"),
    h("div", { class: "rowact" }, can("operator") ? cameraButton(c, { sm: true, short: true }) : null, h("a", { class: "btn sm", href: "/cabinet?id=" + c.id }, "Details"))]))
    : h("div", { class: "card" }, h("div", { class: "empty" }, "No cabinets at this site yet.")));
}
async function viewTrends(p) {
  const box = h("div");
  const draw = async () => {
    const t = (await api("GET", "/api/sites/" + ID + "?hours=" + HOURS)).trends;
    clear(box).append(h("div", { class: "grid two" },
      trendCard("AED ready (% of the time)", t.ready, { unit: "%", dec: 0, min: 0, max: 100 }),
      trendCard("Cabinet temperature (°C, average and range)", t.temp, { lo: "lo", hi: "hi", unit: "°", dec: 1, limit: 50 }),
      trendCard("Cabinet humidity (%)", t.hum, { unit: "%", dec: 0, min: 0, max: 100, limit: 95 }),
      trendCard("Beeps heard per hour", t.beeps, { dec: 0, min: 0, bars: true })));
  };
  p.append(h("div", { class: "toolbar" }, seg(PERIODS, HOURS, (v) => { HOURS = v; draw().catch((e) => toast(e.message, "err")); }, "Period")), box);
  await draw();
}
async function viewPictures(p) {
  let list = [];
  const box = h("div"), more = h("button", { type: "button", hidden: true }, "Show older pictures");
  const load = async () => {
    const r = await api("GET", "/api/sites/" + ID + "/snapshots?limit=48" + (list.length ? "&before=" + list[list.length - 1].ts : ""));
    list = list.concat(r.snapshots); more.hidden = r.snapshots.length < 48;
    clear(box).append(gallery(list, "No pictures yet. Each cabinet takes a picture when its AED status changes."));
  };
  more.addEventListener("click", guard(null, load));
  await load();
  p.append(h("p", { class: "sub" }, "A picture is taken each time an AED status changes, so you can see what the status light looked like."), box, h("p", {}, more));
}

async function show() {
  const p = clear($("#panel")), k = TABS.current();
  try {
    if (k === "overview") viewOverview(p); else if (k === "cabinets") viewCabinets(p); else if (k === "trends") await viewTrends(p);
    else if (k === "pictures") await viewPictures(p); else p.append(eventsBrowser({ siteId: ID, since: 30 }));
  } catch (e) { if (e.message !== "login") p.append(h("div", { class: "msg err", role: "alert" }, e.message)); }
}
function head() {
  const s = D.site, c = D.cabinets, off = c.filter((x) => x.connection === "offline" || x.connection === "late").length;
  const bad = c.filter((x) => x.health === "critical" || x.health === "warning").length;
  return [pageHead(s.name, { crumbs: [h("a", { href: "/" }, "Overview"), " / Sites"], sub: s.address || null,
    actions: can("admin") ? h("a", { class: "btn", href: "/config#sites" }, "Edit site") : null }),
  h("div", { class: "kpis" }, kpi("Cabinets", D.counts.cabinets), kpi("Need attention", bad, bad ? "critical" : "ok"), kpi("Late or offline", off, off ? "offline" : "ok"),
    kpi("Open alerts", D.alerts.length, D.alerts.length ? "warning" : "ok"), kpi("Pictures", D.counts.snapshots))];
}
async function load() {
  D = await api("GET", "/api/sites/" + ID + "?hours=" + HOURS);
  clear($("#head")).append(...head());
  if (TABS) await show();
}
(async () => {
  await boot("fleet");
  if (!ID) { location.href = "/"; return; }
  clear($("#main")).append(h("div", { id: "head" }));
  await load();
  document.title = D.site.name + " · AED Central";
  TABS = tabbar([["overview", "Overview"], ["cabinets", "Cabinets"], ["trends", "Trends"], ["pictures", "Pictures"], ["events", "Events"]], show, { label: "Site sections" });
  $("#main").append(TABS.el, tabpanel("x"));
  await show();
})().catch((e) => { if (e.message !== "login") clear($("#main")).append(h("div", { class: "msg err", role: "alert" }, e.message)); });
