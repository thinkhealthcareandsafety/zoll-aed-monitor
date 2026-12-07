"use strict";
// One site: details, contacts, photo and floor plan, its cabinets, trends, alerts, events and the picture gallery.
const ID = new URLSearchParams(location.search).get("id");
let D = null, HOURS = 48, SNAPS = [], MORE = true, LB = null;
const PERIODS = [[24, "24 hours"], [48, "2 days"], [168, "7 days"], [720, "30 days"]];
const PAGE = 24;

function imageBox(kind, label, msg) {
  const have = D.images[kind];
  const box = h("div", { class: "card" }, h("h3", {}, label));
  if (have) box.append(h("img", { class: "siteimg", alt: label + " of " + D.site.name, src: "/api/sites/" + ID + "/image/" + kind + "?v=" + Math.round(have) }));
  else box.append(h("div", { class: "empty" }, "No " + label.toLowerCase() + " yet"));
  if (can("admin")) {
    const inp = h("input", { type: "file", accept: "image/jpeg,image/png", "aria-label": "Choose a " + label.toLowerCase() });
    box.append(h("div", { class: "toolbar" }, inp,
      h("button", { onclick: guard(msg, async () => {
        const f = inp.files[0]; if (!f) throw new Error("Choose a JPEG or PNG file first.");
        const r = await fetch("/api/sites/" + ID + "/image/" + kind, { method: "PUT", credentials: "same-origin", headers: { "X-CSRF-Token": S.csrf, "Content-Type": f.type }, body: f });
        const j = await r.json().catch(() => ({})); if (!r.ok) throw new Error(j.error || "Upload failed");
        await load();
      }) }, "Upload"),
      have ? h("button", { class: "danger", onclick: guard(msg, async () => { if (confirm("Remove this picture?")) { await api("DELETE", "/api/sites/" + ID + "/image/" + kind); await load(); } }) }, "Remove") : null));
  }
  return box;
}

function contactsCard(msg) {
  const save = async (list) => { await api("PUT", "/api/sites/" + ID, { contacts: list }); await load(); };
  const rows = D.contacts.map((c, i) => h("tr", {}, h("td", {}, c.name), h("td", {}, c.role), h("td", {}, c.phone ? h("a", { href: "tel:" + c.phone.replace(/[^0-9+]/g, "") }, c.phone) : ""),
    h("td", {}, c.email ? h("a", { href: "mailto:" + c.email }, c.email) : ""),
    h("td", {}, can("admin") ? h("button", { onclick: guard(msg, () => save(D.contacts.filter((_, j) => j !== i))) }, "Remove") : null)));
  const f = {};
  const add = can("admin") ? h("div", { class: "toolbar" }, ["name", "role", "phone", "email"].map((k) => (f[k] = h("input", { placeholder: k[0].toUpperCase() + k.slice(1), "aria-label": "Contact " + k }))),
    h("button", { onclick: guard(msg, () => save(D.contacts.concat([{ name: f.name.value, role: f.role.value, phone: f.phone.value, email: f.email.value }]))) }, "Add contact")) : null;
  return h("div", { class: "card" }, h("h3", {}, "Contacts"),
    rows.length ? h("table", {}, h("thead", {}, h("tr", {}, ["Name", "Role", "Phone", "E-mail", ""].map((t) => h("th", {}, t)))), h("tbody", {}, rows)) : h("div", { class: "empty" }, "No contacts yet"), add);
}

function cabTable() {
  return h("div", { class: "card" }, D.cabinets.length ? h("table", {}, h("thead", {}, h("tr", {}, ["Cabinet", "Connection", "AED status", "Cabinet air", "Door", "Pads", "Battery", "Alerts"].map((t) => h("th", {}, t)))),
    h("tbody", {}, D.cabinets.map((c) => h("tr", {}, h("td", {}, h("a", { href: "/cabinet?id=" + c.id }, c.name), c.location ? h("div", { class: "small mut" }, c.location) : null),
      h("td", {}, connBadge(c.connection)), h("td", {}, c.status ? badge(c.status_level === "ok" ? "ok" : c.status_level || "unknown", STATUS_TEXT[c.status] || c.status) : "–"),
      h("td", {}, c.temp == null ? "–" : num(c.temp) + " °C · " + num(c.humidity, 0) + " %"), h("td", {}, c.door || "–"),
      h("td", {}, c.pads_days == null ? "–" : c.pads_days >= 0 ? c.pads_days + " d" : "expired"), h("td", {}, c.battery_days == null ? "–" : c.battery_days >= 0 ? c.battery_days + " d" : "expired"),
      h("td", {}, c.open_alerts || "0"))))) : h("div", { class: "empty" }, "No cabinets at this site yet."));
}

// ---- gallery with a viewer ----
function thumb(i) {
  const s = SNAPS[i];
  return h("button", { class: "thumb", onclick: () => openLB(i), "aria-label": "Open picture of " + s.cabinet + ", " + fmtTime(s.ts) },
    h("img", { loading: "lazy", alt: "", src: "/api/snapshots/" + s.id + "/image" }),
    h("span", { class: "cap" }, s.cabinet + " · " + fmtTime(s.ts)));
}
function openLB(i) {
  closeLB(true);
  const s = SNAPS[i], opener = document.activeElement;
  const close = h("button", { onclick: () => closeLB() }, "Close");
  const prev = h("button", { onclick: () => step(-1), disabled: i === 0 }, "← Newer"), next = h("button", { onclick: () => step(1), disabled: i === SNAPS.length - 1 }, "Older →");
  const step = (d) => { const j = i + d; if (j >= 0 && j < SNAPS.length) openLB(j); };
  const dlg = h("div", { class: "lightbox", role: "dialog", "aria-modal": "true", "aria-label": "Picture of " + s.cabinet },
    h("div", { class: "lb-in" }, h("img", { alt: "Picture from " + s.cabinet + " taken " + fmtTime(s.ts), src: "/api/snapshots/" + s.id + "/image" }),
      h("div", { class: "lb-cap" }, h("strong", {}, s.cabinet), " · " + fmtTime(s.ts), s.message ? h("div", {}, s.level ? badge(s.level === "ok" ? "ok" : SEV(s.level), s.level) : null, " ", s.message) : null),
      h("div", { class: "toolbar" }, prev, next, h("a", { class: "btn", href: "/api/snapshots/" + s.id + "/image", download: s.name }, "Download"), close)));
  const key = (e) => {
    if (e.key === "Escape") closeLB(); else if (e.key === "ArrowLeft") step(-1); else if (e.key === "ArrowRight") step(1);
    else if (e.key === "Tab") { const f = dlg.querySelectorAll("button:not([disabled]),a"); const a = f[0], z = f[f.length - 1];
      if (e.shiftKey && document.activeElement === a) { e.preventDefault(); z.focus(); } else if (!e.shiftKey && document.activeElement === z) { e.preventDefault(); a.focus(); } }
  };
  document.addEventListener("keydown", key);
  LB = { dlg, key, opener };
  document.body.append(dlg); close.focus();
}
function closeLB(keepFocus) {
  if (!LB) return;
  document.removeEventListener("keydown", LB.key); LB.dlg.remove();
  if (!keepFocus && LB.opener && LB.opener.focus) LB.opener.focus();
  LB = null;
}
async function loadSnaps(more) {
  const before = more && SNAPS.length ? "&before=" + SNAPS[SNAPS.length - 1].ts : "";
  const r = await api("GET", "/api/sites/" + ID + "/snapshots?limit=" + PAGE + before);
  SNAPS = more ? SNAPS.concat(r.snapshots) : r.snapshots; MORE = r.snapshots.length === PAGE;
  const g = $("#gallery"); clear(g);
  if (!SNAPS.length) g.append(h("div", { class: "empty" }, "No pictures yet. The cabinets upload one picture each time the AED status changes."));
  else g.append(h("div", { class: "gallery" }, SNAPS.map((_, i) => thumb(i))), MORE ? h("button", { onclick: () => loadSnaps(true) }, "Show older pictures") : null);
}

async function renderTrends() {
  const t = D.trends;
  clear($("#trends")).append(h("div", { class: "grid two" },
    trendCard("AED ready (% of the time)", t.ready, { unit: "%", dec: 0, min: 0, max: 100 }),
    trendCard("Cabinet temperature (°C)", t.temp, { lo: "lo", hi: "hi", unit: "°", dec: 1, limit: 50 }),
    trendCard("Cabinet humidity (%)", t.hum, { unit: "%", dec: 0, min: 0, max: 100, limit: 95 }),
    trendCard("Beeps heard per hour", t.beeps, { dec: 0, min: 0, bars: true })));
}

function render() {
  const msg = h("div", { role: "status" }), s = D.site;
  clear($("#main")).append(
    h("p", { class: "small" }, h("a", { href: "/" }, "← Dashboard")),
    h("h1", {}, s.name), h("p", { class: "sub" }, (s.address || "No address") + " · time zone " + s.timezone + " · " + D.counts.cabinets + " cabinets · " + D.counts.snapshots + " pictures"),
    s.notes ? h("div", { class: "card" }, h("h3", {}, "Notes"), h("p", { class: "pre" }, s.notes)) : null,
    msg,
    h("div", { class: "grid two" }, imageBox("photo", "Site photo", msg), imageBox("floorplan", "Floor plan", msg)),
    h("h2", {}, "Cabinets"), cabTable(),
    h("div", { class: "grid two" }, contactsCard(msg)),
    D.alerts.length ? [h("h2", {}, "Open alerts"), h("div", { class: "card" }, h("table", {}, h("tbody", {}, D.alerts.map((a) => h("tr", {},
      h("td", {}, badge(SEV(a.severity), a.severity)), h("td", {}, h("a", { href: "/cabinet?id=" + a.cabinet_id }, a.cabinet)), h("td", {}, h("strong", {}, a.title), h("div", { class: "small mut" }, a.detail)),
      h("td", {}, a.state), h("td", {}, fmtTime(a.opened_at)))))))] : null,
    h("h2", {}, "Trends at this site"), periodTabs(PERIODS, HOURS, async (hr) => { HOURS = hr; await load(); }), h("div", { id: "trends" }),
    h("h2", {}, "Pictures"), h("p", { class: "sub" }, "One picture is taken each time the AED status changes, so you can see what the status light looked like."), h("div", { id: "gallery" }),
    h("h2", {}, "Recent events"),
    h("div", { class: "card" }, D.events.length ? h("table", {}, h("tbody", {}, D.events.map((e) => h("tr", {}, h("td", {}, fmtTime(e.ts)), h("td", {}, badge(e.level === "ok" ? "ok" : SEV(e.level), e.level)),
      h("td", {}, h("a", { href: "/cabinet?id=" + e.cabinet_id }, e.cabinet)), h("td", {}, e.message))))) : h("div", { class: "empty" }, "No events yet")));
  renderTrends();
}

async function load() { D = await api("GET", "/api/sites/" + ID + "?hours=" + HOURS); render(); await loadSnaps(false); }
(async () => { await boot("dashboard"); if (!ID) { location.href = "/"; return; } await load(); })().catch((e) => { if (e.message !== "login") clear($("#main")).append(h("div", { class: "msg err", role: "alert" }, e.message)); });
