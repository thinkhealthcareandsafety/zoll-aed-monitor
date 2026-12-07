"use strict";
// Administration: users and roles, alert thresholds, notifications and retention, audit log, own password.
const msg = h("div", { id: "msg", role: "status" });

async function usersPanel() {
  const { users } = await api("GET", "/api/users");
  const role = (u) => h("select", { "aria-label": "Role of " + u.email, onchange: guard(msg, async (e) => { await api("PUT", "/api/users/" + u.id, { role: e.target.value }); flash(msg, "Role changed. The user is logged out."); }) },
    ["viewer", "operator", "admin"].map((r) => h("option", { value: r, selected: r === u.role }, r)));
  const ne = h("input", { type: "email", id: "n_email", placeholder: "name@company.com" }), np = h("input", { type: "password", id: "n_pw", autocomplete: "new-password", placeholder: "at least 12 characters" });
  const nr = h("select", { id: "n_role" }, ["viewer", "operator", "admin"].map((r) => h("option", { value: r }, r)));
  return h("div", { class: "card" }, h("p", { class: "small mut" }, "Viewer: look only. Operator: also acknowledge/resolve alerts and send safe commands. Administrator: also change configuration, users and restart devices."),
    h("table", {}, h("thead", {}, h("tr", {}, ["E-mail", "Role", "Last login", "Active", ""].map((t) => h("th", {}, t)))),
      h("tbody", {}, users.map((u) => h("tr", {}, h("td", {}, u.email), h("td", {}, role(u)), h("td", {}, fmtTime(u.last_login)), h("td", {}, u.active ? "yes" : "no"),
        h("td", {}, h("button", { onclick: guard(msg, async () => { await api("PUT", "/api/users/" + u.id, { active: !u.active }); await show(); }) }, u.active ? "Disable" : "Enable"), " ",
          h("button", { onclick: guard(msg, async () => { const p = prompt("New password for " + u.email + " (12+ characters)"); if (p) { await api("PUT", "/api/users/" + u.id, { password: p }); flash(msg, "Password reset."); } }) }, "Reset password")))))),
    h("h3", {}, "Add a user"), h("div", { class: "toolbar" }, ne, np, nr,
      h("button", { class: "primary", onclick: guard(msg, async () => { await api("POST", "/api/users", { email: ne.value, password: np.value, role: nr.value }); await show(); flash($("#msg"), "User added."); }) }, "Add")));
}

async function rulesPanel() {
  const { rules, metrics } = await api("GET", "/api/alert-rules");
  const rows = rules.map((r) => ({ ...r }));
  const body = h("tbody");
  const draw = () => {
    clear(body);
    rows.forEach((r, i) => body.append(h("tr", {},
      h("td", {}, h("select", { "aria-label": "Measure", onchange: (e) => (r.metric = e.target.value) }, Object.entries(metrics).map(([k, v]) => h("option", { value: k, selected: k === r.metric }, v)))),
      h("td", {}, h("select", { "aria-label": "Condition", onchange: (e) => (r.op = e.target.value) }, [[">", "is above"], ["<", "is below"]].map(([v, t]) => h("option", { value: v, selected: v === r.op }, t)))),
      h("td", {}, h("input", { type: "number", step: "any", value: r.threshold, "aria-label": "Limit", oninput: (e) => (r.threshold = Number(e.target.value)) })),
      h("td", {}, h("select", { "aria-label": "Severity", onchange: (e) => (r.severity = e.target.value) }, ["warning", "critical"].map((v) => h("option", { value: v, selected: v === r.severity }, v)))),
      h("td", {}, r.cabinet_id ? "cabinet " + r.cabinet_id : "all cabinets"),
      h("td", {}, h("input", { type: "checkbox", checked: !!r.enabled, "aria-label": "Enabled", onchange: (e) => (r.enabled = e.target.checked ? 1 : 0) })),
      h("td", {}, h("button", { onclick: () => { rows.splice(i, 1); draw(); } }, "Remove")))));
  };
  draw();
  return h("div", { class: "card" }, h("p", { class: "small mut" }, "A reading over its limit opens an alert; it closes by itself when a report is back in range. The AED status, a missed report and pad/battery expiry have built-in rules."),
    h("table", {}, h("thead", {}, h("tr", {}, ["Measure", "When it", "Limit", "Level", "Applies to", "On", ""].map((t) => h("th", {}, t)))), body),
    h("div", { class: "toolbar" }, h("button", { onclick: () => { rows.push({ metric: "temp_max", op: ">", threshold: 40, severity: "warning", cabinet_id: null, enabled: 1 }); draw(); } }, "Add rule"),
      h("button", { class: "primary", onclick: guard(msg, async () => { await api("PUT", "/api/alert-rules", { rules: rows }); flash($("#msg"), "Rules saved."); }) }, "Save rules")));
}

async function settingsPanel() {
  const o = await api("GET", "/api/org/settings"), s = o.settings, n = s.notify;
  const f = (id, label, val, type) => h("div", {}, h("label", { for: id }, label), h("input", { id, type: type || "number", value: val }));
  const R = s.retention_days;
  return h("div", { class: "card" }, h("h3", {}, "Notifications"),
    h("div", { class: "form" }, f("w_url", "Webhook (https://…, receives JSON for each alert)", n.webhook_url, "url"), f("w_mail", "E-mail recipients (comma separated)", n.emails.join(", "), "text"),
      h("div", {}, h("label", { for: "w_sev" }, "Notify from level"), h("select", { id: "w_sev" }, ["info", "warning", "critical"].map((v) => h("option", { value: v, selected: v === n.min_severity }, v)))),
      f("w_rep", "Repeat unacknowledged critical alerts every (hours, 0 = never)", n.repeat_hours), f("w_grace", "Report grace time before “late” (minutes)", s.offline_grace_minutes), f("w_maxsnap", "Most pictures kept per cabinet (0 = no limit)", s.max_snapshots_per_cabinet)),
    h("label", {}, h("input", { type: "checkbox", id: "w_rec", checked: n.send_recovery }), " Also notify when an alert clears"),
    o.smtp_configured ? null : h("p", { class: "small mut" }, "E-mail needs the SMTP section in the server's central_config.json (see docs/central-server.md)."),
    h("h3", {}, "Data retention (days, 0 = keep forever)"),
    h("div", { class: "form" }, [["readings", "Readings (30-minute history)"], ["events", "Events"], ["clips", "Evidence clips"], ["snapshots", "Status pictures"], ["resolved_alerts", "Resolved alerts"], ["commands", "Command history"], ["audit", "Audit log"]].map(([k, t]) => f("r_" + k, t, R[k]))),
    h("p", {}, h("button", { class: "primary", onclick: guard(msg, async () => {
      const ret = {}; Object.keys(R).forEach((k) => (ret[k] = Number($("#r_" + k).value)));
      await api("PUT", "/api/org/settings", { settings: { retention_days: ret, max_snapshots_per_cabinet: Number($("#w_maxsnap").value), offline_grace_minutes: Number($("#w_grace").value),
        notify: { webhook_url: $("#w_url").value.trim(), emails: $("#w_mail").value.split(",").map((x) => x.trim()).filter(Boolean), min_severity: $("#w_sev").value,
          repeat_hours: Number($("#w_rep").value), send_recovery: $("#w_rec").checked } } });
      flash($("#msg"), "Saved.");
    }) }, "Save settings")));
}

async function healthPanel() {
  const p = await api("GET", "/api/platform/health"), mb = (b) => (b / 1e6).toFixed(1) + " MB";
  return h("div", { class: "card" }, h("dl", { class: "kv" }, [
    ["Scheduler", p.scheduler_ok ? badge("ok", "Running") : badge("critical", "Not ticking (" + ago(p.scheduler_last_tick) + ")")],
    ["Database version", p.schema_version], ["Cabinets / devices", p.cabinets + " / " + p.devices],
    ["Disk free", mb(p.disk.free) + " of " + mb(p.disk.total)], ["Pictures / clips stored", mb(p.storage.snapshots) + " / " + mb(p.storage.clips)],
    ["Notifications waiting / failed", p.notifications.pending + " / " + p.notifications.failed], ["Commands waiting", p.pending_commands]].map(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])));
}

async function auditPanel() {
  const box = h("div", { class: "card" }), tb = h("tbody"), more = h("button", {}, "Load older entries");
  let last = null;
  const load = async () => {
    const d = await api("GET", "/api/audit?limit=50" + (last ? "&before=" + last : ""));
    d.entries.forEach((e) => { last = e.id; tb.append(h("tr", {}, h("td", {}, fmtTime(e.ts)), h("td", {}, e.actor), h("td", {}, e.action), h("td", {}, e.target_type ? e.target_type + (e.target_id ? " #" + e.target_id : "") : ""),
      h("td", {}, e.before || e.after ? h("details", {}, h("summary", {}, "changes"), h("pre", { class: "mono" }, "before: " + JSON.stringify(e.before, null, 1) + "\nafter:  " + JSON.stringify(e.after, null, 1))) : ""))); });
    more.disabled = d.entries.length < 50;
  };
  more.addEventListener("click", guard(msg, load));
  box.append(h("table", {}, h("thead", {}, h("tr", {}, ["Time", "Who", "Action", "Target", "Details"].map((t) => h("th", {}, t)))), tb), h("p", {}, more));
  await load();
  return box;
}

function passwordPanel() {
  const cur = h("input", { type: "password", autocomplete: "current-password", "aria-label": "Current password" }), nw = h("input", { type: "password", autocomplete: "new-password", "aria-label": "New password" });
  return h("div", { class: "card" }, h("div", { class: "toolbar" }, cur, nw, h("button", { onclick: guard(msg, async () => { await api("POST", "/api/password", { current: cur.value, new: nw.value }); cur.value = nw.value = ""; flash($("#msg"), "Password changed."); }) }, "Change my password")));
}

async function show() {
  const main = clear($("#main"));
  main.append(h("h1", {}, "Administration"), msg, h("h2", {}, "Users"), await usersPanel(), h("h2", {}, "Alert thresholds"), await rulesPanel(),
    h("h2", {}, "Notifications and data retention"), await settingsPanel(), h("h2", {}, "Platform health"), await healthPanel(), h("h2", {}, "Audit log"), await auditPanel(), h("h2", {}, "My password"), passwordPanel());
}
(async () => { await boot("admin", "admin"); await show(); })();
