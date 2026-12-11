"use strict";
// Configuration: sites, cabinets, groups, organisation-wide device settings and commands to many devices.
// Tables list the items; adding and editing happen in dialogs.
let SITES = [], CABS = [], GROUPS = [], ORG = null, TABS = null;

// Settings that can be pushed to a cabinet. A blank field means "inherit from the level above".
const FIELDS = [
  ["Reporting", [["report_minutes", "Report every (minutes) when all is normal", "n"], ["urgent_push.enabled", "Send a fault at once (status change), without waiting for the next report", "b"],
    ["urgent_push.min_gap_seconds", "Shortest time between such immediate sends (seconds)", "n"], ["urgent_push.door", "Door opened/closed also sends at once", "b"], ["command_poll_seconds", "Check for commands every (seconds, 0 = with the report)", "n"],
    ["live_poll_seconds", "Quick check while someone has the cabinet open (seconds, 0 = off)", "n"]]],
  ["Live camera", [["live_picture.enabled", "Allow “View Live Camera” (pictures leave the cabinet only while someone watches, 30 s at a time)", "b"]]],
  ["Scheduled clips", [["capture.schedule.enabled", "Scheduled clips", "b"], ["capture.schedule.interval_minutes", "Every (minutes)", "n"],
    ["capture.schedule.duration_seconds", "Record for (seconds)", "n"], ["capture.schedule.offset_minutes", "Start offset (minutes)", "n"], ["capture.schedule.fps", "Frames per second", "n"]]],
  ["Clip triggers", [["capture.triggers.beep.enabled", "Beep trigger", "b"], ["capture.triggers.beep.min_beeps", "Beeps needed", "n"],
    ["capture.triggers.beep.window_seconds", "…within (seconds)", "n"], ["capture.triggers.beep.clip_seconds", "Clip length (seconds)", "n"],
    ["capture.triggers.loud_noise.enabled", "Loud-noise trigger", "b"], ["capture.triggers.loud_noise.rms_threshold", "Loudness threshold (RMS)", "n"],
    ["capture.triggers.door_open.enabled", "Door-opened trigger", "b"], ["capture.triggers.status_problem.enabled", "AED-status-problem trigger", "b"],
    ["capture.cooldown_seconds", "Pause between trigger clips (seconds)", "n"], ["capture.max_clips_per_day", "Most trigger clips per day", "n"], ["capture.fps", "Trigger clip frames per second", "n"]]],
  ["Monitor thresholds", [["monitor.audio_snr", "Beep strength above noise (SNR)", "n"], ["monitor.audio_min_rms", "Beep minimum loudness (RMS)", "n"],
    ["monitor.audio_beeps_for_alert", "Beeps before the Pi alerts", "n"], ["monitor.door_open_alert_minutes", "Door open alert after (minutes)", "n"],
    ["monitor.climate_temp_high_warn", "Cabinet too hot (°C)", "n"], ["monitor.climate_temp_low_warn", "Cabinet too cold (°C)", "n"]]],
];
const getp = (o, p) => p.split(".").reduce((a, k) => (a == null ? a : a[k]), o);
function setp(o, p, v) { const ks = p.split("."); let a = o; ks.slice(0, -1).forEach((k) => { a = a[k] = a[k] || {}; }); a[ks[ks.length - 1]] = v; }

let UID = 0;
function configForm(override, inherited) {
  const inputs = [], root = h("div", { class: "cfgform" }), uid = ++UID;
  FIELDS.forEach(([title, fs]) => {
    const grid = h("div", { class: "form two" });
    fs.forEach(([path, label, kind]) => {
      const cur = getp(override, path), inh = getp(inherited, path);
      const id = "f" + uid + "_" + path.replace(/\./g, "_");
      let inp;
      if (kind === "b") inp = h("select", { id }, [["", "Inherit" + (inh != null ? " (" + (inh ? "on" : "off") + ")" : "")], ["true", "On"], ["false", "Off"]].map(([v, t]) => h("option", { value: v, selected: String(cur) === v || (cur == null && v === "") }, t)));
      else inp = h("input", { id, type: "number", step: "any", value: cur == null ? "" : cur, placeholder: inh != null ? "Inherit (" + inh + ")" : "Not set" });
      inputs.push([path, kind, inp]);
      grid.append(h("div", { class: "field" }, h("label", { for: id }, label), inp));
    });
    root.append(h("fieldset", {}, h("legend", {}, title), grid));
  });
  // keep values the form does not show (for example the picture interval), so saving never drops them
  const hidden = JSON.parse(JSON.stringify(override || {}));
  return { el: root, value() {
    const out = JSON.parse(JSON.stringify(hidden));
    inputs.forEach(([p, k, i]) => {
      const ks = p.split("."); let a = out; for (const x of ks.slice(0, -1)) { if (a == null) break; a = a[x]; }
      if (a && typeof a === "object") delete a[ks[ks.length - 1]];
      if (i.value !== "") setp(out, p, k === "b" ? i.value === "true" : Number(i.value));
    });
    const prune = (o) => { Object.keys(o).forEach((x) => { if (o[x] && typeof o[x] === "object" && !Array.isArray(o[x])) { prune(o[x]); if (!Object.keys(o[x]).length) delete o[x]; } }); return o; };
    return prune(out);
  } };
}

async function loadAll() {
  const r = await Promise.all([api("GET", "/api/sites"), api("GET", "/api/fleet"), api("GET", "/api/groups"), can("admin") ? api("GET", "/api/org/settings") : null]);
  SITES = r[0].sites; CABS = r[1].cabinets; GROUPS = r[2].groups; ORG = r[3];
}
const field = (id, label, inp, hint) => h("div", { class: "field" }, h("label", { for: id }, label), inp, hint ? h("div", { class: "hint" }, hint) : null);
const input = (id, val, type) => h("input", { id, type: type || "text", value: val == null ? "" : val });

// ---- sites
function editSite(site) {
  const name = input("s_name", site && site.name), addr = input("s_addr", site && site.address), tz = input("s_tz", site ? site.timezone : "UTC"), notes = h("textarea", { id: "s_notes" }, site ? site.notes || "" : "");
  const pos = input("s_pos", site && site.lat != null ? site.lat + ", " + site.lon : "");
  pos.setAttribute("placeholder", "18.5204, 73.8567"); pos.setAttribute("inputmode", "decimal");
  const cf = configForm(site ? site.config : {}, ORG ? ORG.default_config : {});
  openDialog({ title: site ? "Edit site" : "Add site", wide: true, body: h("div", {},
    h("div", { class: "form two" }, field("s_name", "Name", name), field("s_addr", "Address", addr), field("s_tz", "Time zone", tz, "For example Asia/Kolkata or Europe/London."),
      field("s_pos", "Map position (latitude, longitude)", pos, "In Google Maps, right-click the building and click the numbers to copy them. Leave empty to keep the site off the map."), field("s_notes", "Notes", notes)),
    h("details", { class: "more" }, h("summary", {}, "Device settings for every cabinet at this site"), cf.el)),
  actions: [{ label: "Cancel" }, { label: site ? "Save site" : "Add site", kind: "primary", onClick: async () => {
    const body = { name: name.value, address: addr.value, timezone: tz.value, notes: notes.value, config: cf.value(), lat: null, lon: null };
    const pv = pos.value.trim();
    if (pv) {
      const m = pv.match(/^\s*(-?\d+(?:\.\d+)?)\s*[,;\s]\s*(-?\d+(?:\.\d+)?)\s*$/);
      if (!m) { pos.focus(); throw new Error("Write the map position as two numbers, for example 18.5204, 73.8567."); }
      body.lat = Number(m[1]); body.lon = Number(m[2]);
    }
    if (site) await api("PUT", "/api/sites/" + site.id, body); else await api("POST", "/api/sites", body);
    toast("Site saved."); await show(); } }] });
}
function viewSites(p) {
  p.append(block("Sites", SITES.length ? table(["Site", "Address", "Time zone", "Cabinets", ""], SITES.map((s) => [h("a", { class: "strong", href: "/site?id=" + s.id }, s.name), s.address || "–", s.timezone,
    CABS.filter((c) => c.site_id === s.id).length, h("div", { class: "rowact" }, h("button", { class: "sm", type: "button", onclick: () => editSite(s) }, "Edit"),
      h("button", { class: "sm ghost", type: "button", onclick: guard(null, async () => {
        if (await confirmDlg("Delete the site " + s.name + "? A site that still has cabinets cannot be deleted.", { ok: "Delete site", danger: true })) { await api("DELETE", "/api/sites/" + s.id); toast("Site deleted."); await show(); } }) }, "Delete"))]))
    : h("div", { class: "card" }, h("div", { class: "empty" }, "No sites yet. Add the first one.")),
  { side: h("button", { class: "primary sm", type: "button", onclick: () => editSite(null) }, icon("plus"), "Add site") }));
}

// ---- cabinets
async function editCabinet(id) {
  if (!SITES.length) { toast("Add a site first.", "err"); return; }
  const d = id ? await api("GET", "/api/cabinets/" + id) : null, c = d ? d.cabinet : {};
  const maint = c.maintenance_until && c.maintenance_until * 1000 > Date.now();
  const site = h("select", { id: "c_site" }, SITES.map((s) => h("option", { value: s.id, selected: s.id === c.site_id }, s.name)));
  const ins = { name: input("c_name", c.name), loc: input("c_loc", c.location), model: input("c_model", c.aed_model), serial: input("c_serial", c.aed_serial),
    pads: input("c_pads", c.pads_expiry, "date"), batt: input("c_batt", c.battery_expiry, "date") };
  const mm = h("select", { id: "c_maint" }, [["keep", maint ? "On (keep as is)" : "Off (keep as is)"], ["off", "Switch off"], ["4", "On for 4 hours"], ["24", "On for 24 hours"], ["168", "On for 7 days"]].map(([v, t]) => h("option", { value: v }, t)));
  const cf = configForm(d ? d.config_override : {}, d ? d.config_effective : {});
  openDialog({ title: id ? "Edit cabinet · " + c.name : "Add cabinet", wide: true, body: h("div", {},
    h("div", { class: "form two" }, field("c_site", "Site", site), field("c_name", "Name", ins.name), field("c_loc", "Location in the building", ins.loc),
      field("c_model", "AED model", ins.model), field("c_serial", "AED serial number", ins.serial), field("c_pads", "Pads expiry", ins.pads), field("c_batt", "Battery expiry", ins.batt),
      field("c_maint", "Maintenance mode", mm, "No alerts are sent while maintenance mode is on.")),
    h("details", { class: "more", open: !!id }, h("summary", {}, "Device settings (only what differs from the site and organisation)"), cf.el)),
  actions: [{ label: "Cancel" }, { label: id ? "Save cabinet" : "Add cabinet", kind: "primary", onClick: async () => {
    const body = { name: ins.name.value, site_id: Number(site.value), location: ins.loc.value, aed_model: ins.model.value, aed_serial: ins.serial.value,
      pads_expiry: ins.pads.value, battery_expiry: ins.batt.value, config: cf.value() };
    if (mm.value === "off") body.maintenance_until = 0; else if (mm.value !== "keep") body.maintenance_until = Date.now() / 1000 + Number(mm.value) * 3600;
    if (id) await api("PUT", "/api/cabinets/" + id, body); else await api("POST", "/api/cabinets", body);
    toast("Saved. The cabinet picks up new settings at its next contact."); await show(); } }] });
}
async function enrol(c) {
  const r = await api("POST", "/api/cabinets/" + c.id + "/enrollment");
  openDialog({ title: "Enrolment code · " + c.name, body: h("div", {}, h("p", {}, "Shown once, valid for 24 hours."), h("p", { class: "code mono" }, r.token),
    h("p", { class: "small mut" }, "New Pi with the provisioning kit (on the Windows PC, in the provision folder), so the Pi links itself on its first start:"),
    h("pre", { class: "mono" }, ".\\aed-kit.ps1 copy -Token " + r.token + " -Site \"" + c.name + "\""),
    h("p", { class: "small mut" }, "Or on a Pi that is already running:"), h("pre", { class: "mono" }, "python3 aedmon.py --enroll https://" + location.host + " --token " + r.token)), actions: [{ label: "Done", kind: "primary" }] });
}
function viewCabinets(p) {
  p.append(block("Cabinets", CABS.length ? table(["Cabinet", "Site", "Connection", ""], CABS.map((c) => [h("a", { class: "strong", href: "/cabinet?id=" + c.id }, c.name), c.site, connBadge(c.connection),
    h("div", { class: "rowact" }, h("button", { class: "sm", type: "button", onclick: guard(null, () => editCabinet(c.id)) }, "Edit"),
      dropdown(h("button", { class: "sm ghost", type: "button", "aria-label": "More for " + c.name }, icon("more")), [
        { label: "Create enrolment code", icon: "key", onClick: guard(null, () => enrol(c)) },
        { label: "Revoke device", icon: "x", onClick: guard(null, async () => {
          if (await confirmDlg("Revoke the device key of " + c.name + "? The Pi stops reporting until it is enrolled again.", { ok: "Revoke", danger: true })) { await api("POST", "/api/cabinets/" + c.id + "/revoke-device"); toast("Device revoked."); } }) },
        { label: "Delete cabinet", icon: "x", danger: true, onClick: guard(null, async () => {
          if (await confirmDlg("Delete " + c.name + " and all its data? This cannot be undone.", { ok: "Delete cabinet", danger: true })) { await api("DELETE", "/api/cabinets/" + c.id); toast("Cabinet deleted."); await show(); } }) }]))]))
    : h("div", { class: "card" }, h("div", { class: "empty" }, SITES.length ? "No cabinets yet. Add the first one." : "Add a site first, then its cabinets.")),
  { side: h("button", { class: "primary sm", type: "button", disabled: !SITES.length, onclick: guard(null, () => editCabinet(null)) }, icon("plus"), "Add cabinet") }));
}

// ---- groups
function editGroup(g) {
  const name = input("g_name", g ? g.name : "");
  const boxes = CABS.map((c) => h("label", { class: "check" }, h("input", { type: "checkbox", value: c.id, checked: !!(g && g.cabinets.includes(c.id)) }), c.site + " / " + c.name));
  openDialog({ title: g ? "Edit group" : "Add group", body: h("div", {}, field("g_name", "Name", name), h("fieldset", {}, h("legend", {}, "Cabinets"), h("div", { class: "checks" }, boxes.length ? boxes : h("p", { class: "mut" }, "No cabinets yet.")))),
    actions: [{ label: "Cancel" }, { label: "Save group", kind: "primary", onClick: async () => {
      const ids = boxes.map((l) => l.querySelector("input")).filter((i) => i.checked).map((i) => Number(i.value));
      if (g) await api("PUT", "/api/groups/" + g.id, { name: name.value, cabinets: ids }); else await api("POST", "/api/groups", { name: name.value, cabinets: ids });
      toast("Group saved."); await show(); } }] });
}
function viewGroups(p) {
  p.append(block("Groups", GROUPS.length ? table(["Group", "Cabinets", ""], GROUPS.map((g) => [g.name, g.cabinets.length,
    h("div", { class: "rowact" }, h("button", { class: "sm", type: "button", onclick: () => editGroup(g) }, "Edit"),
      h("button", { class: "sm ghost", type: "button", onclick: guard(null, async () => { if (await confirmDlg("Delete the group " + g.name + "? The cabinets stay.", { ok: "Delete group", danger: true })) { await api("DELETE", "/api/groups/" + g.id); toast("Group deleted."); await show(); } }) }, "Delete"))]))
    : h("div", { class: "card" }, h("div", { class: "empty" }, "No groups yet. Groups let you send a command to several cabinets at once.")),
  { side: h("button", { class: "primary sm", type: "button", onclick: () => editGroup(null) }, icon("plus"), "Add group") }));
}

// ---- commands to many devices (operators and administrators)
function viewCommands(p) {
  const picks = new Set();
  const groupSel = h("select", { id: "a_group" }, h("option", { value: "" }, "No group"), GROUPS.map((g) => h("option", { value: g.id }, g.name + " (" + g.cabinets.length + ")")));
  const siteSel = h("select", { id: "a_site" }, h("option", { value: "" }, "No site"), SITES.map((s) => h("option", { value: s.id }, s.name)));
  const send = (type, args, label) => h("button", { class: type === "restart_monitor" ? "danger" : "", type: "button", onclick: guard(null, async () => {
    const targets = { cabinets: [...picks] }; if (groupSel.value) targets.group_id = Number(groupSel.value); if (siteSel.value) targets.site_id = Number(siteSel.value);
    if (!picks.size && !groupSel.value && !siteSel.value) throw new Error("Choose at least one cabinet, a group or a site.");
    if (type === "restart_monitor" && !(await confirmDlg("Restart the monitor program on all chosen cabinets?", { ok: "Restart", danger: true }))) return;
    if (type === "update_software" && !(await confirmDlg("Update the software on all chosen cabinets? Each restarts once.", { ok: "Update" }))) return;
    const r = await api("POST", "/api/commands", { type, args, targets });
    toast(label + ": sent to " + r.cabinets.length + " cabinet(s). Each runs it at its next contact.");
  }) }, label);
  p.append(block("1. Choose cabinets", h("div", { class: "card" },
    h("div", { class: "form two" }, field("a_group", "A group", groupSel), field("a_site", "A site", siteSel)),
    h("fieldset", {}, h("legend", {}, "Or single cabinets"), h("div", { class: "checks" }, CABS.map((c) => h("label", { class: "check" },
      h("input", { type: "checkbox", onchange: (e) => (e.target.checked ? picks.add(c.id) : picks.delete(c.id)) }), c.site + " / " + c.name, " ", connBadge(c.connection)))))), { sub: "Commands wait up to 24 hours for a cabinet that is offline." }),
  block("2. Send a command", h("div", { class: "card" }, h("div", { class: "toolbar" }, send("take_snapshot", {}, "Take a picture"), send("record_clip", { seconds: 30 }, "Record 30 s clip"),
    send("sync_now", {}, "Report now"), send("send_test_alert", {}, "Send test alert"),
    can("admin") ? send("update_software", {}, "Update software") : null, can("admin") ? send("restart_monitor", {}, "Restart monitor") : null,
    can("admin") ? h("button", { type: "button", onclick: guard(null, async () => {
      const targets = { cabinets: [...picks] }; if (groupSel.value) targets.group_id = Number(groupSel.value); if (siteSel.value) targets.site_id = Number(siteSel.value);
      if (!picks.size && !groupSel.value && !siteSel.value) throw new Error("Choose at least one cabinet, a group or a site.");
      const url = await promptDlg("Move to a new server", "Address of the new AED Central", { placeholder: "https://aed.example.com", ok: "Move cabinets", required: true,
        hint: "Copy this server's data to the new server first. Each cabinet checks that the new server knows it before it switches; if not, it stays here and says why." });
      if (!url) return;
      const r = await api("POST", "/api/commands", { type: "change_server", args: { url: url.trim() }, targets });
      toast("Move sent to " + r.cabinets.length + " cabinet(s). Their answers appear on each cabinet's Device tab here.");
    }) }, "Move to a new server…") : null),
    can("admin") ? h("p", { class: "small mut" }, "Update software: each cabinet downloads the newest version, restarts once, and goes back by itself if the new version does not start. The answer of each cabinet is on its Device tab.") : null)));
}

// ---- organisation defaults
function viewDefaults(p) {
  const cf = configForm(ORG.default_config, ORG.config_defaults);
  p.append(block("Device settings for every cabinet", h("form", { class: "card", onsubmit: (e) => e.preventDefault() }, cf.el,
    h("div", { class: "formfoot" }, h("button", { class: "primary", type: "submit", onclick: guard(null, async () => { await api("PUT", "/api/org/settings", { default_config: cf.value() }); toast("Defaults saved."); await loadAll(); }) }, "Save defaults"))),
  { sub: "Sites and cabinets can override any of these. A blank field uses the built-in value." }));
}

async function show() {
  await loadAll();
  const p = clear($("#panel")), k = TABS.current();
  if (k === "sites") viewSites(p); else if (k === "cabinets") viewCabinets(p); else if (k === "groups") viewGroups(p); else if (k === "commands") viewCommands(p); else viewDefaults(p);
}
(async () => {
  await boot("config");
  const admin = can("admin");
  await loadAll();
  const tabs = admin ? [["sites", "Sites"], ["cabinets", "Cabinets"], ["groups", "Groups"], ["commands", "Commands"], ["defaults", "Default settings"]] : [["commands", "Commands"]];
  TABS = tabbar(tabs, () => show().catch((e) => toast(e.message, "err")), { label: "Configuration sections" });
  clear($("#main")).append(pageHead("Configuration", { sub: admin ? "Sites, cabinets, groups and the settings sent to the monitors." : "Send commands to one or many cabinets. Editing sites and cabinets needs the administrator role." }),
    TABS.el, tabpanel("x"));
  await show();
  const want = new URLSearchParams(location.search).get("cabinet");
  if (admin && want) { TABS.select("cabinets", true); await editCabinet(want); }
})().catch((e) => { if (e.message !== "login" && e.message !== "role") clear($("#main")).append(h("div", { class: "msg err", role: "alert" }, e.message)); });
