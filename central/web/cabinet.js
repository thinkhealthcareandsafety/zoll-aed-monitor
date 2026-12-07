"use strict";
// One cabinet: current state, alerts, history charts, events, evidence clips, device and actions.
const ID = new URLSearchParams(location.search).get("id");
let HOURS = 48, D = null, R = null;
const PERIODS = [[24, "24 hours"], [48, "2 days"], [168, "7 days"], [720, "30 days"], [8760, "1 year"]];

function alertRow(a, msg) {
  const act = [];
  if (can("operator")) {
    if (a.state === "open") act.push(h("button", { onclick: guard(msg, async () => { await api("POST", "/api/alerts/" + a.id + "/acknowledge", { note: prompt("Note (optional)") || "" }); await load(); }) }, "Acknowledge"));
    act.push(h("button", { onclick: guard(msg, async () => { await api("POST", "/api/alerts/" + a.id + "/resolve", { note: prompt("How was it fixed? (optional)") || "" }); await load(); }) }, "Resolve"));
  }
  return h("tr", {}, h("td", {}, badge(SEV(a.severity), a.severity)), h("td", {}, h("strong", {}, a.title), h("div", { class: "small mut" }, a.detail)),
    h("td", {}, a.state), h("td", {}, fmtTime(a.opened_at)), h("td", {}, act));
}

async function runCmd(type, args, msg) {
  await api("POST", "/api/commands", { type, args, targets: { cabinets: [Number(ID)] } });
  flash(msg, "Sent. The cabinet runs it at its next contact" + (D.config_effective.command_poll_seconds ? " (within about " + D.config_effective.command_poll_seconds + " s)." : " (within " + D.config_effective.report_minutes + " minutes)."));
}

function charts(rows) {
  const c = D.config_effective, pct = rows.map((r) => ({ ...r, share: r.ready_share == null ? null : r.ready_share * 100 }));
  const one = (title, o) => h("div", { class: "card" }, h("h3", {}, title), lineChart(pct, { title, ...o }));
  return h("div", { class: "grid two" },
    one("Cabinet temperature (°C, average with lowest–highest range)", { key: "temp_avg", lo: "temp_min", hi: "temp_max", unit: "°", dec: 1, limit: 50 }),
    one("Cabinet humidity (%)", { key: "hum_avg", hi: "hum_max", unit: "%", dec: 0, min: 0, max: 100, limit: 95 }),
    one("AED ready (% of the period with a green status)", { key: "share", unit: "%", dec: 0, min: 0, max: 100 }),
    one("Beeps heard per report", { key: "beeps", dec: 0, min: 0, bars: true }),
    one("Wi-Fi signal (dBm)", { key: "wifi", dec: 0, unit: "" }),
    one("Pi temperature (°C)", { key: "cpu_temp", dec: 0, unit: "°", limit: 80 }));
}

function table(rows) {
  return h("details", {}, h("summary", {}, "Show the readings as a table"),
    h("div", { class: "card" }, h("table", {}, h("thead", {}, h("tr", {}, ["Time", "Status", "Ready %", "Temp °C", "Humidity %", "Beeps", "Door"].map((t) => h("th", {}, t)))),
      h("tbody", {}, rows.slice(-200).reverse().map((r) => h("tr", {}, h("td", {}, fmtTime(r.ts)), h("td", {}, STATUS_TEXT[r.status] || r.status || "–"),
        h("td", {}, r.ready_share == null ? "–" : num(r.ready_share * 100, 0)), h("td", {}, num(r.temp_avg)), h("td", {}, num(r.hum_avg, 0)), h("td", {}, nz(r.beeps, "–")), h("td", {}, r.door || "–")))))));
}

async function render() {
  const msg = h("div", { role: "status" }), c = D.cabinet, s = D.state, dev = D.device;
  const [ev, cl] = await Promise.all([api("GET", "/api/cabinets/" + ID + "/events?limit=40"), api("GET", "/api/cabinets/" + ID + "/clips")]);
  const lvl = s.status_level === "ok" ? "ok" : s.status_level || "unknown";
  const tabs = h("div", { class: "tabs", role: "group", "aria-label": "Period" }, PERIODS.map(([hr, t]) =>
    h("button", { "aria-pressed": String(hr === HOURS), onclick: async () => { HOURS = hr; await reloadReadings(); } }, t)));
  const actions = can("operator") ? h("div", { class: "toolbar" },
    h("button", { onclick: guard(msg, () => runCmd("take_snapshot", {}, msg)) }, "Take snapshot"),
    h("button", { onclick: guard(msg, () => runCmd("record_clip", { seconds: 30 }, msg)) }, "Record 30 s clip"),
    h("button", { onclick: guard(msg, () => runCmd("sync_now", {}, msg)) }, "Report now"),
    h("button", { onclick: guard(msg, () => runCmd("send_test_alert", {}, msg)) }, "Send test alert"),
    can("admin") ? h("button", { class: "danger", onclick: guard(msg, async () => { if (confirm("Restart the monitor program on this cabinet?")) await runCmd("restart_monitor", {}, msg); }) }, "Restart monitor") : null) : null;
  clear($("#main")).append(
    h("p", { class: "small" }, h("a", { href: "/" }, "← Fleet")),
    h("h1", {}, c.name), h("p", { class: "sub" }, s.site + (c.location ? " · " + c.location : "") + (c.aed_model ? " · " + c.aed_model + (c.aed_serial ? " " + c.aed_serial : "") : "")),
    h("div", {}, connBadge(s.connection), " ", s.status ? badge(lvl, STATUS_TEXT[s.status] || s.status) : null, " ", s.maintenance ? badge("info", "Maintenance mode") : null),
    h("p", { class: "mut" }, "Last report " + (s.last_report_at ? ago(s.last_report_at) + " (" + fmtTime(s.last_report_at) + ")" : "never") + (s.detail ? " · " + s.detail : "")),
    msg, actions,
    D.alerts.length ? [h("h2", {}, "Open alerts"), h("div", { class: "card" }, h("table", {}, h("tbody", {}, D.alerts.map((a) => alertRow(a, msg)))))] : null,
    h("h2", {}, "History"), tabs, h("div", { id: "charts" }), h("div", { id: "tbl" }),
    h("h2", {}, "Recent events"),
    h("div", { class: "card" }, ev.events.length ? h("table", {}, h("tbody", {}, ev.events.map((e) => h("tr", {}, h("td", {}, fmtTime(e.ts)), h("td", {}, badge(e.level === "ok" ? "ok" : SEV(e.level), e.level)), h("td", {}, e.message))))) : h("div", { class: "empty" }, "No events yet")),
    h("h2", {}, "Evidence clips"),
    h("div", { class: "card" }, cl.clips.length ? h("table", {}, h("thead", {}, h("tr", {}, ["Started", "Reason", "Length", "Frames", "Size", ""].map((t) => h("th", {}, t)))),
      h("tbody", {}, cl.clips.map((k) => h("tr", {}, h("td", {}, fmtTime(k.started_at)), h("td", {}, k.reason), h("td", {}, Math.round(k.duration || 0) + " s"), h("td", {}, k.frames),
        h("td", {}, (k.size / 1e6).toFixed(1) + " MB"), h("td", {}, h("a", { href: "/api/clips/" + k.id + "/download", download: "" }, "Download (zip of JPEG frames)")))))) : h("div", { class: "empty" }, "No clips yet. Clips are recorded on a schedule and when a trigger fires.")),
    h("h2", {}, "Device and configuration"),
    h("div", { class: "grid two" },
      h("div", { class: "card" }, h("h3", {}, "Device"), dev ? h("dl", { class: "kv" }, [["Key", dev.key_prefix + "…"], ["Enrolled", fmtTime(dev.enrolled_at)], ["Software", dev.fw_version || "–"],
        ["Last address", dev.last_ip || "–"], ["Clock offset", Math.round(dev.clock_skew) + " s"], ["Configuration", D.config_applied ? "applied (v" + c.config_version + ")" : "waiting for the cabinet (v" + c.config_version + ")"]].map(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])) : h("p", { class: "mut" }, "No device enrolled yet. Create an enrolment code under Configuration.")),
      h("div", { class: "card" }, h("h3", {}, "Effective settings"), h("pre", { class: "mono" }, JSON.stringify(D.config_effective, null, 2)), can("admin") ? h("a", { href: "/config?cabinet=" + c.id }, "Edit in Configuration") : null)));
  await reloadReadings();
}

async function reloadReadings() {
  document.querySelectorAll(".tabs button").forEach((b, i) => b.setAttribute("aria-pressed", String(PERIODS[i][0] === HOURS)));
  R = await api("GET", "/api/cabinets/" + ID + "/readings?hours=" + HOURS);
  clear($("#charts")).append(charts(R.rows));
  clear($("#tbl")).append(table(R.rows));
}

async function load() { D = await api("GET", "/api/cabinets/" + ID); await render(); }
(async () => { await boot("fleet"); if (!ID) { location.href = "/"; return; } await load(); setInterval(() => { if (!document.hidden) load().catch(() => {}); }, 120000); })();
