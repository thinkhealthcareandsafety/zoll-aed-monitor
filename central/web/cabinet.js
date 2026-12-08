"use strict";
// One cabinet: header with the live-camera button and actions, then one tab at a time.
// Live sensor readings appear only here, in the "Live sensors" tab.
const ID = new URLSearchParams(location.search).get("id");
let D = null, HOURS = 48, LIVE_T = null, LEASE_T = null, TABS = null;
const PERIODS = [[24, "24 h"], [48, "2 days"], [168, "7 days"], [720, "30 days"], [8760, "1 year"]];
const ORDER = ["camera", "audio", "door", "climate", "call", "pi", "expiry"];
const kv = (rows) => h("dl", { class: "kv" }, rows.filter(Boolean).map(([k, v]) => [h("dt", {}, k), h("dd", {}, v == null || v === "" ? "–" : v)]));

async function runCmd(type, args, what) {
  await api("POST", "/api/commands", { type, args, targets: { cabinets: [Number(ID)] } });
  const c = D.config_effective;
  toast(what + " sent. The cabinet runs it at its next contact (within about " + (c.command_poll_seconds ? c.command_poll_seconds + " seconds" : c.report_minutes + " minutes") + ").");
}

// The cabinet listens for a while, finds the AED's chirp bursts by their rule and sets the beep detector itself.
function learnBeepDlg(c) {
  const f = [["minutes", "Listen for (minutes)", 120, 30, 240, "2 hours hears about 4 bursts. The monitor keeps working while it listens."],
    ["chirps", "Chirps in one burst", 6, 2, 20, ""], ["burst_seconds", "One burst lasts (seconds, first to last chirp)", 60, 2, 120, "6 chirps 10 s apart take about 50 s: use 60."],
    ["interval_minutes", "Time from one burst to the next (minutes)", 30, 5, 240, ""]];
  const inputs = {};
  const body = h("div", {}, h("p", {}, "Use this after the microphone has been moved. " + c.name + " listens without stopping, finds the AED's chirp bursts by the rule below, " +
      "measures the chirp and sets the beep detector by itself. The answer appears under Recent commands when it is finished."),
    f.map(([k, label, v, lo, hi, hint]) => { inputs[k] = h("input", { id: "lb-" + k, type: "number", min: lo, max: hi, step: "1", value: v });
      return h("div", { class: "field" }, h("label", { for: "lb-" + k }, label), inputs[k], h("div", { class: "hint" }, (hint ? hint + " " : "") + "Allowed " + lo + " to " + hi + ".")); }),
    h("p", { class: "small mut" }, "The settings are changed only when the bursts repeat on this rule and other sounds would not set the detector off. Otherwise the proposed settings are shown and nothing changes."));
  openDialog({ title: "Learn the AED beep", body, actions: [{ label: "Cancel" }, { label: "Start listening", kind: "primary", onClick: async () => {
    const args = {};
    for (const [k, , , lo, hi] of f) { const v = Number(inputs[k].value); if (!Number.isFinite(v) || v < lo || v > hi) { inputs[k].focus(); toast("Check: " + k.replace("_", " ") + " must be " + lo + " to " + hi + ".", "err"); return false; } args[k] = v; }
    await runCmd("learn_beep", args, "Beep learning (" + args.minutes + " min)");
    setTimeout(show, 300);
  } }] });
}

// ---- header
function header() {
  const c = D.cabinet, s = D.state;
  const items = [];
  if (can("operator")) items.push({ label: "Take a picture now", icon: "image", onClick: guard(null, () => runCmd("take_snapshot", {}, "Picture request")) },
    { label: "Record a 30 s clip", icon: "camera", onClick: guard(null, () => runCmd("record_clip", { seconds: 30 }, "Clip request")) },
    { label: "Report now", icon: "pulse", onClick: guard(null, () => runCmd("sync_now", {}, "Report request")) },
    { label: "Send a test alert", icon: "bell", onClick: guard(null, () => runCmd("send_test_alert", {}, "Test alert")) });
  items.push({ label: "Download readings (CSV, 30 days)", icon: "download", onClick: () => { location.href = "/api/reports/readings.csv?cabinet_id=" + c.id + "&hours=720"; } });
  if (can("admin")) items.push({ label: "Edit settings", icon: "config", onClick: () => { location.href = "/config?cabinet=" + c.id; } },
    { label: "Learn the AED beep…", icon: "pulse", onClick: () => learnBeepDlg(c) },
    { label: "Update software", icon: "download", onClick: guard(null, async () => {
      if (await confirmDlg("Update the monitor software on " + c.name + " to the newest version? It restarts once (about a minute) and goes back by itself if the new version does not start.", { ok: "Update" }))
        await runCmd("update_software", {}, "Update"); }) },
    { label: "Go back to the previous software", icon: "x", onClick: guard(null, async () => {
      if (await confirmDlg("Go back to the software version " + c.name + " had before its last update?", { ok: "Go back", danger: true })) await runCmd("rollback_software", {}, "Go back"); }) },
    { label: "Restart the monitor", icon: "stop", danger: true, onClick: guard(null, async () => {
      if (await confirmDlg("Restart the monitor program on " + c.name + "? It is back within about a minute.", { ok: "Restart", danger: true })) await runCmd("restart_monitor", {}, "Restart");
    }) });
  const more = dropdown(h("button", { type: "button" }, "Actions", icon("down")), items);
  return pageHead(c.name, {
    crumbs: [h("a", { href: "/fleet" }, "Cabinets"), " / ", h("a", { href: "/site?id=" + c.site_id }, s.site)],
    sub: [c.location, c.aed_model ? c.aed_model + (c.aed_serial ? " · " + c.aed_serial : "") : ""].filter(Boolean).join(" · ") || null,
    badges: [badge(cabHealth(s), HEALTH[cabHealth(s)]), statusBadge(s), connBadge(s.connection), s.maintenance ? badge("info", "Maintenance mode") : null],
    actions: [can("operator") ? cameraButton(c, { primary: true }) : null, more] });
}

// ---- overview
function alertCard(a) {
  const act = can("operator") ? h("div", { class: "toolbar" },
    a.state === "open" ? h("button", { class: "sm", type: "button", onclick: guard(null, async () => {
      const n = await promptDlg("Acknowledge alert", "Note (optional)", { ok: "Acknowledge" }); if (n === null) return;
      await api("POST", "/api/alerts/" + a.id + "/acknowledge", { note: n }); toast("Alert acknowledged."); await reload(); }) }, "Acknowledge") : null,
    h("button", { class: "sm", type: "button", onclick: guard(null, async () => {
      const n = await promptDlg("Resolve alert", "How was it fixed? (optional)", { ok: "Resolve" }); if (n === null) return;
      await api("POST", "/api/alerts/" + a.id + "/resolve", { note: n }); toast("Alert resolved."); await reload(); }) }, "Resolve"),
    h("button", { class: "sm ghost", type: "button", onclick: guard(null, async () => { await api("POST", "/api/alerts/" + a.id + "/false-alarm", { value: true }); toast("Marked as a false alarm."); }) }, "False alarm")) : null;
  return h("div", { class: "card alert a-" + SEV(a.severity) }, h("div", { class: "badges" }, badge(SEV(a.severity), LEVEL_WORD[SEV(a.severity)]), badge(a.state === "open" ? "warning" : "info", a.state === "open" ? "Open" : "Acknowledged")),
    h("h3", {}, a.title), h("p", { class: "small mut" }, a.detail, " · opened " + fmtTime(a.opened_at)), act);
}
function viewOverview(p) {
  const c = D.cabinet, s = D.state;
  const exp = (d) => (d == null ? "–" : d >= 0 ? d + " days left" : "Expired");
  p.append(D.alerts.length ? block("Open alerts", h("div", { class: "grid" }, D.alerts.map(alertCard))) : "",
    h("div", { class: "grid two" },
      block("Status", h("div", { class: "card" }, kv([["AED status", statusBadge(s)], ["Detail", s.detail], ["Connection", connBadge(s.connection)],
        ["Last report", s.last_report_at ? ago(s.last_report_at) + " · " + fmtTime(s.last_report_at) : "never"],
        ["Cabinet air", s.temp != null ? num(s.temp) + " °C · " + num(s.humidity, 0) + " % humidity" : null], ["Door", s.door]]))),
      block("Cabinet", h("div", { class: "card" }, kv([["Site", h("a", { href: "/site?id=" + c.site_id }, s.site)], ["Location", c.location], ["AED model", c.aed_model], ["Serial number", c.aed_serial],
        ["Pads", (c.pads_expiry || "–") + " · " + exp(s.pads_days)], ["Battery", (c.battery_expiry || "–") + " · " + exp(s.battery_days)]])))));
}

// ---- live sensors (only on this page)
function liveCard(c, blk) {
  const val = c.value == null ? "–" : String(c.value);
  return h("div", { class: "card lc h-" + c.level, role: "group", "aria-label": c.label + ": " + (c.text || val) },
    h("div", { class: "lc-top" }, h("span", { class: "lc-label" }, c.label), badge(c.level, c.level === "unknown" && !["No data", "No sensor", "Not set up"].includes(c.text) ? "Stale" : c.text)),
    h("div", { class: "lc-val" }, val, c.unit ? h("span", { class: "unit" }, " " + c.unit) : null),
    h("div", { class: "small mut" }, c.detail || " "),
    c.spark && c.spark.length > 1 ? sparkline(c.spark, c.level) : h("div", { class: "spark-gap" }),
    h("div", { class: "xs mut" }, blk.source === "live" ? "Updated " + secAgo(blk.age) : "From the last report, " + secAgo(blk.age)));
}
async function lease() { try { await api("POST", "/api/live/lease", { cabinet_id: Number(ID) }); } catch (e) { if (e.message === "login") throw e; } }
function viewLive(p) {
  const bar = h("div", { class: "livebar", role: "status" }, h("span", { class: "pulse idle", "aria-hidden": "true" }), h("span", { id: "livetext" }, "Asking the cabinet to send live readings…"));
  const grid = h("div", { class: "lcards" });
  p.append(bar, grid, h("p", { class: "small mut" }, "While this page is open the cabinet sends its sensor readings every few seconds. It joins within about a minute."));
  let fails = 0;
  const poll = async () => {
    if (document.hidden) return;
    try {
      const r = await api("GET", "/api/live?cabinet_id=" + ID), b = r.cabinets[0]; fails = 0;
      if (!b) return;
      const live = b.source === "live" && !b.stale;
      bar.querySelector(".pulse").classList.toggle("idle", !live);
      $("#livetext").textContent = live ? "Live · new readings every " + r.push_interval + " s" : b.stale ? "Not live · the values may be old" : "Waiting for live readings · showing the last report";
      clear(grid).append(...ORDER.map((k) => b.cards.find((c) => c.key === k)).filter(Boolean).map((c) => liveCard(c, b)));
    } catch (e) { if (e.message !== "login" && ++fails > 2) $("#livetext").textContent = "Connection to the platform lost: " + e.message; }
  };
  poll(); LIVE_T = setInterval(poll, 3000);
}

// ---- history
function viewHistory(p) {
  const charts = h("div"), tbl = h("div");
  const draw = async () => {
    const R = await api("GET", "/api/cabinets/" + ID + "/readings?hours=" + HOURS);
    const rows = R.rows.map((r) => Object.assign({}, r, { share: r.ready_share == null ? null : r.ready_share * 100 }));
    const one = (title, o) => h("div", { class: "card chartcard" }, h("h4", {}, title), lineChart(rows, Object.assign({ title }, o)));
    clear(charts).append(h("div", { class: "grid two" },
      one("Cabinet temperature (°C, average and range)", { key: "temp_avg", lo: "temp_min", hi: "temp_max", unit: "°", dec: 1, limit: 50 }),
      one("Cabinet humidity (%)", { key: "hum_avg", hi: "hum_max", unit: "%", dec: 0, min: 0, max: 100, limit: 95 }),
      one("AED ready (% of the time)", { key: "share", unit: "%", dec: 0, min: 0, max: 100 }),
      one("Beeps heard", { key: "beeps", dec: 0, min: 0, bars: true }),
      one("Wi-Fi signal (dBm)", { key: "wifi", dec: 0 }),
      one("Pi temperature (°C)", { key: "cpu_temp", dec: 0, unit: "°", limit: 80 })));
    clear(tbl).append(h("details", {}, h("summary", {}, "Show the readings as a table"),
      rows.length ? table(["Time", "Status", "Ready %", "Temp °C", "Humidity %", "Beeps", "Door"], rows.slice(-200).reverse().map((r) => [fmtTime(r.ts), STATUS_TEXT[r.status] || r.status || "–",
        r.share == null ? "–" : num(r.share, 0), num(r.temp_avg), num(r.hum_avg, 0), nz(r.beeps, "–"), r.door || "–"])) : h("div", { class: "empty" }, "No readings in this period")));
  };
  p.append(h("div", { class: "toolbar" }, seg(PERIODS, HOURS, (v) => { HOURS = v; draw().catch((e) => toast(e.message, "err")); }, "Period")), charts, tbl);
  return draw();
}

// ---- pictures and clips
async function viewPictures(p) {
  let list = [];
  const box = h("div"), more = h("button", { type: "button", hidden: true }, "Show older pictures");
  const load = async () => {
    const r = await api("GET", "/api/cabinets/" + ID + "/snapshots?limit=48" + (list.length ? "&before=" + list[list.length - 1].ts : ""));
    list = list.concat(r.snapshots); more.hidden = r.snapshots.length < 48;
    clear(box).append(gallery(list, "No pictures yet. One is taken each time the AED status changes."));
  };
  more.addEventListener("click", guard(null, load));
  const cl = await api("GET", "/api/cabinets/" + ID + "/clips");
  await load();
  p.append(block("Pictures", h("div", {}, box, h("p", {}, more)), { side: can("operator") ? h("button", { class: "sm", type: "button", onclick: guard(null, () => runCmd("take_snapshot", {}, "Picture request")) }, icon("image"), "Take a picture now") : null }),
    block("Evidence clips", cl.clips.length ? table(["Started", "Reason", "Length", "Size", ""], cl.clips.map((k) => [fmtTime(k.started_at), k.reason, Math.round(k.duration || 0) + " s",
      (k.size / 1e6).toFixed(1) + " MB", h("a", { class: "btn sm", href: "/api/clips/" + k.id + "/download", download: "" }, icon("download"), "Download")]))
      : h("div", { class: "card" }, h("div", { class: "empty" }, "No clips. Clips are off unless an administrator switches them on.")), { sub: "Clips are zip files of JPEG frames." }));
}

// ---- maintenance
const KINDS = [["visit", "Visit"], ["task", "Task to do"], ["note", "Note"], ["pads_replaced", "Pads replaced"], ["battery_replaced", "Battery replaced"], ["self_test", "Self-test checked"]];
const KIND = Object.fromEntries(KINDS);
async function viewMaintenance(p) {
  const mt = await api("GET", "/api/cabinets/" + ID + "/maintenance");
  let form = null;
  if (can("operator")) {
    const kind = h("select", { id: "m_kind" }, KINDS.map(([v, t]) => h("option", { value: v }, t)));
    const note = h("input", { id: "m_note", placeholder: "What was done or needs doing" }), due = h("input", { id: "m_due", type: "date" });
    const dueField = h("div", { class: "field", hidden: true }, h("label", { for: "m_due" }, "Due date"), due);
    kind.addEventListener("change", () => { dueField.hidden = kind.value !== "task"; });
    form = h("form", { class: "card form", onsubmit: (e) => e.preventDefault() },
      h("div", { class: "grid three" }, h("div", { class: "field" }, h("label", { for: "m_kind" }, "Kind"), kind), h("div", { class: "field" }, h("label", { for: "m_note" }, "Note"), note), dueField),
      h("div", { class: "formfoot" }, h("button", { class: "primary", type: "submit", onclick: guard(null, async () => {
        await api("POST", "/api/cabinets/" + ID + "/maintenance", { kind: kind.value, note: note.value, due_date: kind.value === "task" ? due.value : "" }); toast("Logged."); await show(); }) }, "Add to log")));
  }
  p.append(form ? block("Add an entry", form) : "",
    block("Log", mt.entries.length ? table(["Date", "Kind", "Note", "By", ""], mt.entries.map((m) => [fmtTime(m.ts), KIND[m.kind] || m.kind,
      h("div", {}, m.note || "–", m.due_date ? h("div", { class: "small mut" }, "Due " + m.due_date) : null), m.by || "–",
      m.kind === "task" ? (m.done ? badge("ok", "Done") : can("operator") ? h("button", { class: "sm", type: "button", onclick: guard(null, async () => { await api("POST", "/api/maintenance/" + m.id + "/done", {}); toast("Marked done."); await show(); }) }, "Mark done") : badge("warning", "To do")) : ""]))
      : h("div", { class: "card" }, h("div", { class: "empty" }, "Nothing logged yet."))));
}

// ---- device
const CMD_WORD = { sync_now: "Report now", take_snapshot: "Take a picture", record_clip: "Record a clip", send_test_alert: "Test alert", restart_monitor: "Restart",
  update_software: "Update software", rollback_software: "Go back to previous software", change_server: "Move to a new server", learn_beep: "Learn the AED beep" };
const CMD_STATE = { pending: ["info", "Waiting"], delivered: ["info", "Sent to the cabinet"], done: ["ok", "Done"], failed: ["critical", "Failed"], expired: ["offline", "Expired"] };
async function commandLog() {
  const r = await api("GET", "/api/commands?cabinet_id=" + ID);
  return block("Recent commands", r.commands.length ? table(["Sent", "Command", "State", "Answer from the cabinet"], r.commands.slice(0, 20).map((k) => [fmtTime(k.created_at), CMD_WORD[k.type] || k.type,
    k.type === "learn_beep" && k.state === "delivered" ? badge("info", "Listening…") : badge(CMD_STATE[k.state] ? CMD_STATE[k.state][0] : "unknown", CMD_STATE[k.state] ? CMD_STATE[k.state][1] : k.state), k.result || "–"]))
    : h("div", { class: "card" }, h("div", { class: "empty" }, "No commands sent yet.")), { sub: "Commands wait up to 24 hours for a cabinet that is offline." });
}
async function viewDevice(p) {
  const c = D.cabinet, dev = D.device;
  p.append(h("div", { class: "grid two" },
    block("Monitor device", h("div", { class: "card" }, dev ? kv([["Key", dev.key_prefix + "…"], ["Enrolled", fmtTime(dev.enrolled_at)], ["Software", dev.fw_version], ["Last address", dev.last_ip],
      ["Clock offset", Math.round(dev.clock_skew || 0) + " s"], ["Settings", D.config_applied ? badge("ok", "Applied (version " + c.config_version + ")") : badge("warning", "Waiting for the cabinet (version " + c.config_version + ")")]])
      : h("div", { class: "empty" }, "No device enrolled yet. An administrator creates an enrolment code under Configuration."))),
    block("Effective settings", h("div", { class: "card" }, h("pre", { class: "mono" }, JSON.stringify(D.config_effective, null, 2))),
      { side: can("admin") ? h("a", { href: "/config?cabinet=" + c.id }, "Edit →") : null })), await commandLog());
}

async function show() {
  clearInterval(LIVE_T); LIVE_T = null;
  const p = clear($("#panel")), k = TABS.current();
  try {
    if (k === "overview") viewOverview(p); else if (k === "live") viewLive(p); else if (k === "history") await viewHistory(p);
    else if (k === "events") p.append(eventsBrowser({ cabinetId: ID, since: 30 })); else if (k === "pictures") await viewPictures(p);
    else if (k === "maintenance") await viewMaintenance(p); else await viewDevice(p);
  } catch (e) { if (e.message !== "login") p.append(h("div", { class: "msg err", role: "alert" }, e.message)); }
}
async function reload() {
  D = await api("GET", "/api/cabinets/" + ID);
  $(".pagehead").replaceWith(header());
  if (TABS.current() === "overview" || TABS.current() === "device") await show();
}
(async () => {
  await boot("fleet");
  if (!ID) { location.href = "/fleet"; return; }
  D = await api("GET", "/api/cabinets/" + ID);
  document.title = D.cabinet.name + " · AED Central";
  TABS = tabbar([["overview", "Overview"], ["live", "Live sensors"], ["history", "History"], ["events", "Events"], ["pictures", "Pictures"], ["maintenance", "Maintenance"], ["device", "Device"]], show, { label: "Cabinet sections" });
  clear($("#main")).append(header(), TABS.el, tabpanel("x"));
  await show();
  // While the page is open the cabinet is kept in fast contact, so the live tab and the camera answer quickly.
  await lease(); LEASE_T = setInterval(() => { if (!document.hidden) lease(); }, 30000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) lease(); });
  setInterval(() => { if (!document.hidden && !CAM.dialog) reload().catch(() => {}); }, 120000);
})().catch((e) => { if (e.message !== "login") clear($("#main")).append(h("div", { class: "msg err", role: "alert" }, e.message)); });
