"use strict";
// Sites, cabinets, groups, device settings and actions on one or many devices.
let SITES = [], CABS = [], GROUPS = [], ORG = null;

// Settings that can be pushed to a cabinet. A blank field means "inherit from the level above".
const FIELDS = [
  ["Reporting", [["report_minutes", "Report every (minutes)", "n"], ["command_poll_seconds", "Check for commands every (seconds, 0 = with the report)", "n"],
    ["live_poll_seconds", "Idle check so the Live page can start (seconds, 0 = off)", "n"]]],
  ["Live camera picture (off by default: a refreshed still leaves the box while someone watches the Live page)", [["live_picture.enabled", "Send a live picture", "b"], ["live_picture.interval_seconds", "New picture every (seconds)", "n"]]],
  ["Scheduled camera capture", [["capture.schedule.enabled", "Scheduled clips", "b"], ["capture.schedule.interval_minutes", "Every (minutes)", "n"],
    ["capture.schedule.duration_seconds", "Record for (seconds)", "n"], ["capture.schedule.offset_minutes", "Start offset (minutes)", "n"], ["capture.schedule.fps", "Frames per second", "n"]]],
  ["Capture triggers", [["capture.triggers.beep.enabled", "Beep trigger", "b"], ["capture.triggers.beep.min_beeps", "Beeps needed", "n"],
    ["capture.triggers.beep.window_seconds", "…within (seconds)", "n"], ["capture.triggers.beep.clip_seconds", "Clip length (seconds)", "n"],
    ["capture.triggers.loud_noise.enabled", "Loud-noise trigger", "b"], ["capture.triggers.loud_noise.rms_threshold", "Loudness threshold (RMS)", "n"],
    ["capture.triggers.door_open.enabled", "Door-opened trigger", "b"], ["capture.triggers.status_problem.enabled", "AED-status-problem trigger", "b"],
    ["capture.cooldown_seconds", "Pause between trigger clips (seconds)", "n"], ["capture.max_clips_per_day", "Most trigger clips per day", "n"], ["capture.fps", "Trigger clip frames per second", "n"]]],
  ["Cabinet monitor settings (override local values)", [["monitor.audio_snr", "Beep strength above noise (SNR)", "n"], ["monitor.audio_min_rms", "Beep minimum loudness (RMS)", "n"],
    ["monitor.audio_beeps_for_alert", "Beeps before the Pi alerts", "n"], ["monitor.door_open_alert_minutes", "Door open alert after (minutes)", "n"],
    ["monitor.climate_temp_high_warn", "Cabinet too hot (°C)", "n"], ["monitor.climate_temp_low_warn", "Cabinet too cold (°C)", "n"]]],
];
const getp = (o, p) => p.split(".").reduce((a, k) => (a == null ? a : a[k]), o);
function setp(o, p, v) { const ks = p.split("."); let a = o; ks.slice(0, -1).forEach((k) => { a = a[k] = a[k] || {}; }); a[ks[ks.length - 1]] = v; }

let UID = 0;
function configForm(override, inherited) {
  const inputs = [], root = h("div"), uid = ++UID;
  FIELDS.forEach(([title, fs]) => {
    root.append(h("h3", {}, title));
    const grid = h("div", { class: "form" });
    fs.forEach(([path, label, kind]) => {
      const cur = getp(override, path), inh = getp(inherited, path);
      const id = "f" + uid + "_" + path.replace(/\./g, "_");
      let inp;
      if (kind === "b") inp = h("select", { id }, [["", "Inherit" + (inh != null ? " (" + (inh ? "on" : "off") + ")" : "")], ["true", "On"], ["false", "Off"]].map(([v, t]) => h("option", { value: v, selected: String(cur) === v || (cur == null && v === "") }, t)));
      else inp = h("input", { id, type: "number", step: "any", value: cur == null ? "" : cur, placeholder: inh != null ? "inherit (" + inh + ")" : "not set" });
      inputs.push([path, kind, inp]);
      grid.append(h("div", {}, h("label", { for: id }, label), inp));
    });
    root.append(grid);
  });
  return { el: root, value() {
    const out = {};
    inputs.forEach(([p, k, i]) => { if (i.value === "") return; setp(out, p, k === "b" ? i.value === "true" : Number(i.value)); });
    return out;
  } };
}

async function loadAll() {
  [SITES, CABS, GROUPS, ORG] = await Promise.all([api("GET", "/api/sites"), api("GET", "/api/fleet"), api("GET", "/api/groups"), can("admin") ? api("GET", "/api/org/settings") : null]);
  SITES = SITES.sites; CABS = CABS.cabinets; GROUPS = GROUPS.groups;
}

function siteForm(site, msg) {
  const uid = "s" + ++UID, ins = {};
  const f = (key, label, val) => { ins[key] = h("input", { id: uid + key, value: val || "" }); return h("div", {}, h("label", { for: uid + key }, label), ins[key]); };
  const cf = configForm(site ? site.config : {}, ORG ? ORG.default_config : {});
  const box = h("div", { class: "card" }, h("h3", {}, site ? "Edit site: " + site.name : "New site"),
    h("div", { class: "form" }, f("name", "Name", site && site.name), f("addr", "Address", site && site.address), f("tz", "Time zone", site ? site.timezone : "UTC"), f("notes", "Notes", site && site.notes)),
    h("details", {}, h("summary", {}, "Device settings for every cabinet at this site"), cf.el),
    h("p", {}, h("button", { class: "primary", onclick: guard(msg, async () => {
      const body = { name: ins.name.value, address: ins.addr.value, timezone: ins.tz.value, notes: ins.notes.value, config: cf.value() };
      if (site) await api("PUT", "/api/sites/" + site.id, body); else await api("POST", "/api/sites", body);
      await show(); flash($("#msg"), "Saved.");
    }) }, "Save site"), " ", site ? h("button", { class: "danger", onclick: guard(msg, async () => { if (confirm("Delete this site?")) { await api("DELETE", "/api/sites/" + site.id); await show(); } }) }, "Delete") : null));
  return box;
}

async function cabinetForm(id, msg) {
  const d = id ? await api("GET", "/api/cabinets/" + id) : null, c = d ? d.cabinet : {};
  const f = (i, label, val, type) => h("div", {}, h("label", { for: i }, label), h("input", { id: i, type: type || "text", value: val || "" }));
  const cf = configForm(d ? d.config_override : {}, d ? { ...d.config_effective, ...{} } : {});
  const maint = c.maintenance_until && c.maintenance_until * 1000 > Date.now();
  const tokenBox = h("div");
  return h("div", { class: "card" }, h("h3", {}, id ? "Edit cabinet: " + c.name : "New cabinet"),
    h("div", { class: "form" },
      h("div", {}, h("label", { for: "c_site" }, "Site"), h("select", { id: "c_site" }, SITES.map((s) => h("option", { value: s.id, selected: s.id === c.site_id }, s.name)))),
      f("c_name", "Name", c.name), f("c_loc", "Location in the building", c.location), f("c_model", "AED model", c.aed_model), f("c_serial", "AED serial", c.aed_serial),
      f("c_pads", "Pads expiry", c.pads_expiry, "date"), f("c_batt", "Battery expiry", c.battery_expiry, "date"),
      h("div", {}, h("label", { for: "c_maint" }, "Maintenance mode"), h("select", { id: "c_maint" }, [["keep", maint ? "On (keep)" : "Off (keep)"], ["off", "Switch off"], ["4", "On for 4 hours"], ["24", "On for 24 hours"], ["168", "On for 7 days"]].map(([v, t]) => h("option", { value: v }, t))))),
    h("details", { open: !!id }, h("summary", {}, "Device settings (only what differs from the site and organisation)"), cf.el),
    h("p", {}, h("button", { class: "primary", onclick: guard(msg, async () => {
      const body = { name: $("#c_name").value, site_id: Number($("#c_site").value), location: $("#c_loc").value, aed_model: $("#c_model").value, aed_serial: $("#c_serial").value,
        pads_expiry: $("#c_pads").value, battery_expiry: $("#c_batt").value, config: cf.value() };
      const m = $("#c_maint").value; if (m === "off") body.maintenance_until = 0; else if (m !== "keep") body.maintenance_until = Date.now() / 1000 + Number(m) * 3600;
      if (id) await api("PUT", "/api/cabinets/" + id, body); else await api("POST", "/api/cabinets", body);
      await show(); flash($("#msg"), "Saved. The cabinet picks up new settings at its next contact.");
    }) }, "Save cabinet"), " ",
      id ? [h("button", { onclick: guard(msg, async () => { const r = await api("POST", "/api/cabinets/" + id + "/enrollment"); clear(tokenBox).append(h("div", { class: "msg ok" },
        "Enrolment code (shown once, valid 24 hours): ", h("strong", { class: "mono" }, r.token), h("div", { class: "small" }, "On the Pi:  python3 aedmon.py --enroll https://" + location.host + " --token " + r.token))); }) }, "Create enrolment code"), " ",
        h("button", { onclick: guard(msg, async () => { if (confirm("Revoke this cabinet's device key? The Pi stops reporting until it is enrolled again.")) { await api("POST", "/api/cabinets/" + id + "/revoke-device"); flash($("#msg"), "Device revoked."); } }) }, "Revoke device"), " ",
        h("button", { class: "danger", onclick: guard(msg, async () => { if (confirm("Delete this cabinet and all its data?")) { await api("DELETE", "/api/cabinets/" + id); await show(); } }) }, "Delete")] : null),
    tokenBox);
}

function groupsPanel(msg) {
  const list = h("div", { class: "grid two" });
  const editor = (g) => {
    const boxes = CABS.map((c) => h("label", { class: "small" }, h("input", { type: "checkbox", value: c.id, checked: g && g.cabinets.includes(c.id) }), " " + c.site + " / " + c.name));
    const name = h("input", { id: "g_name", value: g ? g.name : "", "aria-label": "Group name" });
    return h("div", { class: "card" }, h("h3", {}, g ? "Group: " + g.name : "New group"), name, h("div", {}, boxes),
      h("p", {}, h("button", { class: "primary", onclick: guard(msg, async () => {
        const ids = boxes.map((l) => l.firstChild).filter((i) => i.checked).map((i) => Number(i.value));
        if (g) await api("PUT", "/api/groups/" + g.id, { name: name.value, cabinets: ids }); else await api("POST", "/api/groups", { name: name.value, cabinets: ids });
        await show(); flash($("#msg"), "Group saved.");
      }) }, "Save group"), " ", g ? h("button", { class: "danger", onclick: guard(msg, async () => { await api("DELETE", "/api/groups/" + g.id); await show(); }) }, "Delete") : null));
  };
  GROUPS.forEach((g) => list.append(editor(g)));
  list.append(editor(null));
  return list;
}

function actionsPanel(msg) {
  const picks = new Set(), groupSel = h("select", { "aria-label": "Group", id: "a_group" }, h("option", { value: "" }, "(no group)"), GROUPS.map((g) => h("option", { value: g.id }, g.name + " (" + g.cabinets.length + ")")));
  const siteSel = h("select", { "aria-label": "Site", id: "a_site" }, h("option", { value: "" }, "(no site)"), SITES.map((s) => h("option", { value: s.id }, s.name)));
  const send = (type, args, label) => h("button", { class: type === "restart_monitor" ? "danger" : "", onclick: guard(msg, async () => {
    const targets = { cabinets: [...picks] }; if (groupSel.value) targets.group_id = Number(groupSel.value); if (siteSel.value) targets.site_id = Number(siteSel.value);
    if (type === "restart_monitor" && !confirm("Restart the monitor program on all selected cabinets?")) return;
    const r = await api("POST", "/api/commands", { type, args, targets });
    flash($("#msg"), label + ": queued for " + r.cabinets.length + " cabinet(s). Each runs it at its next contact.");
  }) }, label);
  return h("div", { class: "card" }, h("p", { class: "mut small" }, "Choose cabinets, a group, a site, or any mix. Commands wait up to 24 hours for an offline cabinet."),
    h("div", { class: "toolbar" }, groupSel, siteSel),
    h("table", { class: "sel" }, h("tbody", {}, CABS.map((c) => h("tr", {}, h("td", {}, h("input", { type: "checkbox", "aria-label": "Select " + c.name, onchange: (e) => (e.target.checked ? picks.add(c.id) : picks.delete(c.id)) })), h("td", {}, c.site + " / " + c.name), h("td", {}, connBadge(c.connection)))))),
    h("div", { class: "toolbar" }, send("take_snapshot", {}, "Take snapshot"), send("record_clip", { seconds: 30 }, "Record 30 s clip"), send("sync_now", {}, "Report now"),
      send("send_test_alert", {}, "Send test alert"), can("admin") ? send("restart_monitor", {}, "Restart monitor") : null));
}

async function show() {
  await loadAll();
  const msg = h("div", { id: "msg", role: "status" }), main = clear($("#main")), admin = can("admin");
  main.append(h("h1", {}, "Configuration"), h("p", { class: "sub" }, "Sites, cabinets, settings pushed to the Pi devices, and actions on one or many devices."), msg);
  main.append(h("h2", {}, "Actions on devices"), actionsPanel(msg));
  if (!admin) { main.append(h("p", { class: "mut" }, "Creating and editing sites, cabinets and settings needs the administrator role.")); return; }
  main.append(h("h2", {}, "Organisation defaults"));
  const cf = configForm(ORG.default_config, {});
  main.append(h("div", { class: "card" }, h("details", {}, h("summary", {}, "Device settings for every cabinet (sites and cabinets can override)"), cf.el),
    h("p", {}, h("button", { class: "primary", onclick: guard(msg, async () => { await api("PUT", "/api/org/settings", { default_config: cf.value() }); flash($("#msg"), "Saved."); }) }, "Save defaults"))));
  main.append(h("h2", {}, "Sites"));
  const sel = new URLSearchParams(location.search);
  main.append(h("div", { class: "grid two" }, SITES.map((s) => siteForm(s, msg)), siteForm(null, msg)));
  main.append(h("h2", {}, "Cabinets"));
  const cabBox = h("div"), tbl = h("div", { class: "card" }, h("table", {}, h("thead", {}, h("tr", {}, ["Site", "Cabinet", "Connection", ""].map((t) => h("th", {}, t)))),
    h("tbody", {}, CABS.map((c) => h("tr", {}, h("td", {}, c.site), h("td", {}, c.name), h("td", {}, connBadge(c.connection)),
      h("td", {}, h("button", { onclick: guard(msg, async () => { clear(cabBox).append(await cabinetForm(c.id, msg)); cabBox.scrollIntoView(); }) }, "Edit")))))),
    h("p", {}, h("button", { disabled: !SITES.length, onclick: guard(msg, async () => { clear(cabBox).append(await cabinetForm(null, msg)); cabBox.scrollIntoView(); }) }, "Add cabinet"), SITES.length ? "" : " Create a site first."));
  main.append(tbl, cabBox);
  if (sel.get("cabinet")) clear(cabBox).append(await cabinetForm(sel.get("cabinet"), msg));
  main.append(h("h2", {}, "Groups"), groupsPanel(msg));
}
(async () => { await boot("config"); await show(); })();
