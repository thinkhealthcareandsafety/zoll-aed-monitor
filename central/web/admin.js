"use strict";
// Administration, reduced to the essentials: users, alert rules, notifications, data retention, platform health.
// The audit log is under Overview → User activity; changing your own password is in the user menu.
let TABS = null;
const ROLES = [["viewer", "Viewer"], ["operator", "Operator"], ["admin", "Administrator"]];
const field = (id, label, inp, hint) => h("div", { class: "field" }, h("label", { for: id }, label), inp, hint ? h("div", { class: "hint" }, hint) : null);

async function viewUsers(p) {
  const { users } = await api("GET", "/api/users");
  const add = () => {
    const e = h("input", { id: "n_email", type: "email", autocomplete: "off" }), pw = h("input", { id: "n_pw", type: "password", autocomplete: "new-password" });
    const r = h("select", { id: "n_role" }, ROLES.map(([v, t]) => h("option", { value: v }, t)));
    openDialog({ title: "Add user", body: h("div", { class: "form" }, field("n_email", "E-mail", e), field("n_pw", "Password", pw, "At least 12 characters. Ask the person to change it after the first login."), field("n_role", "Role", r)),
      actions: [{ label: "Cancel" }, { label: "Add user", kind: "primary", onClick: async () => { await api("POST", "/api/users", { email: e.value, password: pw.value, role: r.value }); toast("User added."); await show(); } }] });
  };
  p.append(block("Users", table(["E-mail", "Role", "Last login", "Status", ""], users.map((u) => [u.email,
    h("select", { "aria-label": "Role of " + u.email, onchange: guard(null, async (ev) => { await api("PUT", "/api/users/" + u.id, { role: ev.target.value }); toast("Role changed. " + u.email + " has to log in again."); }) },
      ROLES.map(([v, t]) => h("option", { value: v, selected: v === u.role }, t))),
    fmtTime(u.last_login), u.active ? badge("ok", "Active") : badge("offline", "Disabled"),
    h("div", { class: "rowact" }, h("button", { class: "sm", type: "button", onclick: guard(null, async () => {
      const pw = await promptDlg("Reset password", "New password for " + u.email, { type: "password", autocomplete: "new-password", hint: "At least 12 characters.", ok: "Reset password", required: true });
      if (pw) { await api("PUT", "/api/users/" + u.id, { password: pw }); toast("Password reset."); } }) }, "Reset password"),
      h("button", { class: "sm ghost", type: "button", onclick: guard(null, async () => {
        if (u.active && !(await confirmDlg("Disable " + u.email + "? They cannot log in until enabled again.", { ok: "Disable", danger: true }))) return;
        await api("PUT", "/api/users/" + u.id, { active: !u.active }); toast(u.active ? "User disabled." : "User enabled."); await show(); }) }, u.active ? "Disable" : "Enable"))])),
  { side: h("button", { class: "primary sm", type: "button", onclick: add }, icon("plus"), "Add user"),
    sub: "Viewer: looks only. Operator: also handles alerts, views the live camera and sends commands. Administrator: also changes settings and users." }));
}

async function viewRules(p) {
  const { rules, metrics } = await api("GET", "/api/alert-rules");
  const rows = rules.map((r) => Object.assign({}, r)), body = h("div");
  const draw = () => {
    clear(body).append(rows.length ? table(["Measure", "When it", "Limit", "Severity", "Applies to", "On", ""], rows.map((r, i) => [
      h("select", { "aria-label": "Measure", onchange: (e) => (r.metric = e.target.value) }, Object.entries(metrics).map(([k, v]) => h("option", { value: k, selected: k === r.metric }, v))),
      h("select", { "aria-label": "Condition", onchange: (e) => (r.op = e.target.value) }, [[">", "is above"], ["<", "is below"]].map(([v, t]) => h("option", { value: v, selected: v === r.op }, t))),
      h("input", { type: "number", step: "any", class: "narrow", value: r.threshold, "aria-label": "Limit", oninput: (e) => (r.threshold = Number(e.target.value)) }),
      h("select", { "aria-label": "Severity", onchange: (e) => (r.severity = e.target.value) }, [["warning", "Warning"], ["critical", "Critical"]].map(([v, t]) => h("option", { value: v, selected: v === r.severity }, t))),
      r.cabinet_id ? "Cabinet #" + r.cabinet_id : "All cabinets",
      h("input", { type: "checkbox", checked: !!r.enabled, "aria-label": "Rule on", onchange: (e) => (r.enabled = e.target.checked ? 1 : 0) }),
      h("button", { class: "sm ghost", type: "button", onclick: () => { rows.splice(i, 1); draw(); } }, "Remove")]), { resp: false }) : h("div", { class: "card" }, h("div", { class: "empty" }, "No rules. Add one.")));
  };
  draw();
  p.append(block("Alert rules", h("div", {}, body, h("div", { class: "formfoot" },
    h("button", { type: "button", onclick: () => { rows.push({ metric: Object.keys(metrics)[0], op: ">", threshold: 40, severity: "warning", cabinet_id: null, enabled: 1 }); draw(); } }, icon("plus"), "Add rule"),
    h("button", { class: "primary", type: "button", onclick: guard(null, async () => { await api("PUT", "/api/alert-rules", { rules: rows }); toast("Rules saved."); }) }, "Save rules"))),
  { sub: "A reading beyond its limit opens an alert, which closes by itself when readings are back in range. The AED status, missed reports and pad or battery expiry have built-in rules." }));
}

// Settings are saved whole: start from what the server has and change only this form's part.
async function settingsForm(p, title, sub, build) {
  const o = await api("GET", "/api/org/settings"), s = JSON.parse(JSON.stringify(o.settings));
  const f = build(s, o);
  p.append(block(title, h("form", { class: "card", onsubmit: (e) => e.preventDefault() }, f.el,
    h("div", { class: "formfoot" }, h("button", { class: "primary", type: "submit", onclick: guard(null, async () => { f.apply(s); await api("PUT", "/api/org/settings", { settings: s }); toast("Saved."); }) }, "Save"))), { sub }));
}
function viewNotify(p) {
  return settingsForm(p, "Notifications", "Where alerts are sent.", (s, o) => {
    const n = s.notify;
    const url = h("input", { id: "w_url", type: "url", value: n.webhook_url || "", placeholder: "https://" }), mail = h("input", { id: "w_mail", value: n.emails.join(", ") });
    const sev = h("select", { id: "w_sev" }, [["info", "Info and above"], ["warning", "Warning and above"], ["critical", "Critical only"]].map(([v, t]) => h("option", { value: v, selected: v === n.min_severity }, t)));
    const rep = h("input", { id: "w_rep", type: "number", min: "0", value: n.repeat_hours }), grace = h("input", { id: "w_grace", type: "number", min: "0", max: "120", value: s.offline_grace_minutes });
    const rec = h("input", { id: "w_rec", type: "checkbox", checked: !!n.send_recovery });
    return { el: h("div", {}, h("div", { class: "form two" },
      field("w_mail", "E-mail recipients", mail, o.smtp_configured ? "Separate addresses with commas." : "E-mail needs the SMTP section in central_config.json on the server."),
      field("w_url", "Webhook address", url, "Receives each alert as JSON. Must start with https://."), field("w_sev", "Send alerts of", sev),
      field("w_rep", "Repeat unacknowledged critical alerts every (hours)", rep, "0 = never repeat."), field("w_grace", "Grace before a report counts as late (minutes)", grace)),
      h("label", { class: "check" }, rec, "Also notify when an alert clears"),
      h("div", { class: "formfoot" }, h("button", { type: "button", onclick: guard(null, async () => {
        const r = await api("POST", "/api/org/notify-test", { emails: mail.value.split(",").map((v) => v.trim()).filter(Boolean), webhook_url: url.value.trim() });
        if (r.errors.length) toast("Test failed: " + r.errors.join("; "), "err"); else toast("Test sent (" + r.sent.join(" and ") + "). Check the inbox, and Spam.");
      }) }, "Send test message (not saved)"))),
    apply: (x) => { Object.assign(x.notify, { webhook_url: url.value.trim(), emails: mail.value.split(",").map((v) => v.trim()).filter(Boolean), min_severity: sev.value,
      repeat_hours: Number(rep.value), send_recovery: rec.checked }); x.offline_grace_minutes = Number(grace.value); } };
  });
}
function viewRetention(p) {
  return settingsForm(p, "Data retention", "How long data is kept. 0 = keep forever.", (s) => {
    const R = s.retention_days, ins = {};
    const names = { readings: "Readings", events: "Events", clips: "Evidence clips", snapshots: "Status pictures", resolved_alerts: "Resolved alerts", commands: "Command history", audit: "Audit log" };
    const max = h("input", { id: "w_maxsnap", type: "number", min: "0", value: s.max_snapshots_per_cabinet });
    return { el: h("div", { class: "form three" }, Object.keys(R).map((k) => field("r_" + k, (names[k] || k) + " (days)", ins[k] = h("input", { id: "r_" + k, type: "number", min: "0", max: "3650", value: R[k] }))),
      field("w_maxsnap", "Most pictures kept per cabinet", max, "0 = no limit.")),
    apply: (x) => { Object.keys(ins).forEach((k) => { x.retention_days[k] = Number(ins[k].value); }); x.max_snapshots_per_cabinet = Number(max.value); } };
  });
}
async function viewHealth(p) {
  const d = await api("GET", "/api/platform/health"), mb = (b) => (b >= 1e9 ? (b / 1e9).toFixed(1) + " GB" : (b / 1e6).toFixed(1) + " MB");
  p.append(h("div", { class: "kpis" }, kpi("Scheduler", d.scheduler_ok ? "Running" : "Stopped", d.scheduler_ok ? "ok" : "critical", d.scheduler_ok ? null : "Last tick " + ago(d.scheduler_last_tick)),
    kpi("Disk free", mb(d.disk.free), d.disk.free / d.disk.total < 0.1 ? "warning" : "ok", "of " + mb(d.disk.total)),
    kpi("Notifications failed", d.notifications.failed, d.notifications.failed ? "warning" : "ok", d.notifications.pending + " waiting"),
    kpi("Commands waiting", d.pending_commands)),
  block("Details", h("div", { class: "card" }, h("dl", { class: "kv" }, [["Database version", d.schema_version], ["Cabinets / devices", d.cabinets + " / " + d.devices],
    ["Pictures stored", mb(d.storage.snapshots)], ["Clips stored", mb(d.storage.clips)]].map(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])))),
  backups(d.backups, mb));
}
function backups(b, mb) {
  const stale = !b.last || Date.now() / 1000 - b.last > (b.every_hours || 24) * 3600 * 1.5;
  return block("Database backups", h("div", {},
    h("div", { class: "card" }, h("dl", { class: "kv" }, [["Last backup", b.last ? fmtTime(b.last) + " · " + ago(b.last) : "none yet"],
      ["Automatic", b.every_hours ? "every " + b.every_hours + " hours, newest copies kept" : "off (backup_hours is 0 in the server settings)"], ["Folder on the server", h("span", { class: "mono" }, b.folder)]]
      .map(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])), stale ? h("div", { class: "msg warn" }, "No recent backup. Make one now.") : null),
    b.files.length ? table(["File", "Made", "Size"], b.files.map((f) => [h("span", { class: "mono" }, f.name), fmtTime(f.ts), mb(f.size)]), { resp: false }) : null),
  { side: h("button", { class: "primary sm", type: "button", onclick: guard(null, async () => { const r = await api("POST", "/api/platform/backup"); toast("Backup written: " + r.name); await show(); }) }, "Back up now"),
    sub: "A safe copy of the database, made while the server runs. Pictures and clips are separate files in the data folder: copy the whole folder to another disk now and then." });
}

async function show() {
  const p = clear($("#panel")), k = TABS.current();
  try {
    if (k === "users") await viewUsers(p); else if (k === "rules") await viewRules(p); else if (k === "notify") await viewNotify(p);
    else if (k === "retention") await viewRetention(p); else await viewHealth(p);
  } catch (e) { if (e.message !== "login") p.append(h("div", { class: "msg err", role: "alert" }, e.message)); }
}
(async () => {
  await boot("admin", "admin");
  TABS = tabbar([["users", "Users"], ["rules", "Alert rules"], ["notify", "Notifications"], ["retention", "Data retention"], ["platform", "Platform"]], show, { label: "Administration sections" });
  clear($("#main")).append(pageHead("Administration", { sub: "Users, alert rules, notifications and data retention. The activity log is under Overview → User activity." }), TABS.el, tabpanel("x"));
  await show();
})().catch((e) => { if (e.message !== "login" && e.message !== "role") clear($("#main")).append(h("div", { class: "msg err", role: "alert" }, e.message)); });
